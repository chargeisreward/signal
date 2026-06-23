"""
S3 Service — Extract Agent（信号提取 Agent）

职责：用 LLM 从 RawItem 文本中提取结构化信号（Signal）。

设计要点：
  1. 分层路由（成本控制）：
     - Tier 3 弱信号 → small 模型（gpt-4o-mini）
     - Tier 1/2 一手/专业信源 → medium 模型（gpt-4o）
  2. 结构化 JSON 输出：LLM 返回符合 schema 的 JSON，含 6 个核心字段
  3. Mock 模式：无 API Key 时使用基于关键词的规则提取，用于测试
  4. 批量处理：支持从数据库读取未处理的 RawItem 批量提取

输出 Signal 对象的 6 个核心字段：
  - company: 相关公司
  - metric: 指标/事件描述
  - direction: 方向 (expansion/contraction/neutral/unclear)
  - confidence: LLM 置信度 (0-1)
  - signalType: 信号类型 (supply/demand/tech/pricing/policy/financial)
  - timestamp: 信号发生时间
"""

import json
import time
import re
from datetime import datetime
from typing import Optional, List, Dict, Any

from sqlalchemy.ext.asyncio import AsyncSession

from src.core.llmClient import llmClient, ModelTier, LLMResponse
from src.core.dedup import dedupEngine
from src.crud.signal import signalCrud
from src.crud.source import sourceCrud
from src.schemas.signal import ExtractedSignal, ExtractResult, BatchExtractResult
from src.schemas.dedup import BatchDedupResult
from src.db.models import RawItem, Source

import structlog

logger = structlog.get_logger(__name__)


# =============================================================================
# Prompt 模板
# =============================================================================
EXTRACTION_PROMPT_V1 = """You are an AI industry signal extraction assistant. Your task is to extract structured signals from the given text about the AI/compute/semiconductor industry.

For each signal found, output a JSON object with these fields:
- company: Company name (e.g., "NVIDIA", "SK Hynix", "TSMC", "中芯国际"). Use "Unknown" if not clear.
- metric: The specific metric or event (e.g., "HBM3E mass production timeline", "CoWoS capacity expansion")
- direction: One of "expansion" (increase/growth/progress), "contraction" (decrease/decline/delay), "neutral" (no change/status quo), "unclear" (ambiguous)
- confidence: Your confidence score (0.0-1.0) on whether this is a real, correctly-extracted signal
- signalType: One of "supply" (supply chain/capacity/production), "demand" (market demand/orders), "tech" (technology breakthrough/roadmap), "pricing" (price change), "policy" (regulation/policy), "financial" (earnings/revenue/financial metrics)
- timestamp: The date/time the signal refers to (ISO 8601 format, e.g., "2026-06-21T00:00:00Z"). Use the publication date if the signal time is not explicit.
- value: Optional. Specific value or description (e.g., "2026 Q3 mass production", "capacity +30%")
- magnitude: Optional. One of "low", "medium", "high" - the impact magnitude
- region: Optional. Region code: US/CN/TW/KR/JP/EU/GLOBAL
- companyTicker: Optional. Stock ticker (e.g., "NVDA", "000660.KS")
- entities: Optional. List of key entities mentioned
- tags: Optional. List of topic tags

Rules:
1. Only extract signals related to AI compute / semiconductor / datacenter industry
2. One signal per distinct metric/event - do not duplicate
3. If no relevant signal found, return {"signals": []}
4. Be conservative with confidence - use 0.9+ only for explicit, factual statements
5. Use "unclear" direction only when the text is genuinely ambiguous

Output format (strict JSON, no markdown):
{"signals": [{...}, ...]}

---
Source: {sourceName} (Tier {tier})
Title: {title}
Published: {publishedAt}

Text:
{text}
"""

# Prompt 版本标识，便于回归测试
PROMPT_VERSION = "v1.0"


# =============================================================================
# Mock 模式的关键词规则
# =============================================================================
# 公司关键词映射
COMPANY_KEYWORDS: Dict[str, List[str]] = {
    "NVIDIA": ["nvidia", "nvda", "geforce", "h100", "h200", "b100", "b200", "blackwell", "hopper"],
    "AMD": ["amd", "mi300", "mi400", "instinct"],
    "TSMC": ["tsmc", "taiwan semiconductor"],
    "SK Hynix": ["sk hynix", "skhynix"],
    "Micron": ["micron"],
    "Samsung": ["samsung"],
    "Intel": ["intel"],
    "ASML": ["asml"],
    "中芯国际": ["中芯国际", "smic"],
    "华为": ["huawei", "华为"],
    "Google": ["google", "deepmind", "gemini"],
    "Microsoft": ["microsoft", "azure"],
    "Meta": ["meta", "llama"],
    "OpenAI": ["openai", "gpt-4", "gpt-5"],
    "Anthropic": ["anthropic", "claude"],
}

# 指标关键词映射
METRIC_KEYWORDS: List[Dict[str, Any]] = [
    {"keywords": ["hbm", "hbm3", "hbm3e", "hbm4"], "metric": "HBM memory production/supply", "signalType": "supply"},
    {"keywords": ["cowos", "cowo-s", "chip on wafer"], "metric": "CoWoS packaging capacity", "signalType": "supply"},
    {"keywords": ["mass production", "量产", "volume production"], "metric": "Mass production timeline", "signalType": "supply"},
    {"keywords": ["capacity", "产能", "扩产"], "metric": "Manufacturing capacity", "signalType": "supply"},
    {"keywords": ["shortage", "短缺", "supply constraint"], "metric": "Supply shortage", "signalType": "supply", "direction": "contraction"},
    {"keywords": ["surplus", "oversupply", "过剩"], "metric": "Supply surplus", "signalType": "supply", "direction": "expansion"},
    {"keywords": ["demand", "需求", "orders"], "metric": "Market demand", "signalType": "demand"},
    {"keywords": ["price", "pricing", "价格", "涨价", "降价"], "metric": "Pricing", "signalType": "pricing"},
    {"keywords": ["roadmap", "路线图", "timeline"], "metric": "Technology roadmap", "signalType": "tech"},
    {"keywords": ["breakthrough", "突破", "innovation"], "metric": "Technology breakthrough", "signalType": "tech"},
    {"keywords": ["node", "nm", "制程", "工艺"], "metric": "Process node advancement", "signalType": "tech"},
    {"keywords": ["revenue", "营收", "earnings", "guidance"], "metric": "Financial performance", "signalType": "financial"},
    {"keywords": ["capex", "capital expenditure", "资本开支"], "metric": "Capital expenditure", "signalType": "financial"},
    {"keywords": ["export", "sanction", "禁令", "出口管制"], "metric": "Export control / sanctions", "signalType": "policy"},
    {"keywords": ["datacenter", "数据中心", "hyperscaler"], "metric": "Datacenter demand", "signalType": "demand"},
]


class ExtractAgent:
    """
    信号提取 Agent。

    从 RawItem 文本中提取结构化信号，支持 LLM 提取和 mock 模式。
    """

    def __init__(self):
        """初始化 Extract Agent。"""
        self.promptVersion = PROMPT_VERSION

    async def extract(
        self,
        *,
        text: str,
        sourceId: str,
        tier: int = 2,
        title: Optional[str] = None,
        publishedAt: Optional[datetime] = None,
        rawItemId: Optional[str] = None,
    ) -> ExtractResult:
        """
        从文本中提取结构化信号。

        Args:
            text: 待提取的原始文本
            sourceId: 信源 ID
            tier: 信源层级（1/2/3），决定 LLM 路由
            title: 原始内容标题
            publishedAt: 原始内容发布时间
            rawItemId: 关联的 RawItem ID

        Returns:
            ExtractResult: 提取结果
        """
        startTime = time.time()

        # 获取信源信息
        # 注意：sourceName 在 DB 中查询，这里简化处理
        sourceName = sourceId
        # 如果有 DB session，可以查询；这里先简化

        # 选择模型层级
        modelTier = ModelTier.SMALL if tier == 3 else ModelTier.MEDIUM

        # 提取信号
        if llmClient.isMockMode():
            signals = self._mockExtract(text, publishedAt)
            extractionModel = f"{llmClient.getModel(modelTier)} (mock)"
        else:
            signals = await self._llmExtract(
                text=text,
                sourceName=sourceName,
                tier=tier,
                title=title,
                publishedAt=publishedAt,
                modelTier=modelTier,
            )
            extractionModel = llmClient.getModel(modelTier)

        durationMs = int((time.time() - startTime) * 1000)

        logger.info(
            "extract_done",
            sourceId=sourceId,
            rawItemId=rawItemId,
            signalCount=len(signals),
            model=extractionModel,
            mock=llmClient.isMockMode(),
            durationMs=durationMs,
        )

        return ExtractResult(
            rawItemId=rawItemId,
            sourceId=sourceId,
            signals=signals,
            signalCount=len(signals),
            extractionModel=extractionModel,
            extractionPrompt=self.promptVersion,
            durationMs=durationMs,
        )

    async def extractAndSave(
        self,
        db: AsyncSession,
        *,
        rawItemId: str,
        text: str,
        sourceId: str,
        tier: int = 2,
        title: Optional[str] = None,
        publishedAt: Optional[datetime] = None,
        useDedup: bool = True,
    ) -> ExtractResult:
        """
        从文本提取信号并写入数据库。

        当 useDedup=True 时，启用语义去重：
          - 对每条提取的信号生成 embedding
          - 查询数据库中相似度 >= 阈值（默认 0.92）的信号
          - 重复信号跳过写入，记录到 dedupStats
          - 非重复信号写入并保存 embedding

        Args:
            db: 异步数据库会话
            rawItemId: RawItem ID
            text: 待提取的原始文本
            sourceId: 信源 ID
            tier: 信源层级
            title: 原始内容标题
            publishedAt: 原始内容发布时间
            useDedup: 是否启用语义去重（默认 True）

        Returns:
            ExtractResult: 提取结果（含去重统计）
        """
        # 提取信号
        result = await self.extract(
            text=text,
            sourceId=sourceId,
            tier=tier,
            title=title,
            publishedAt=publishedAt,
            rawItemId=rawItemId,
        )

        # 写入数据库（含去重）
        if useDedup and result.signals:
            # 启用去重：批量检查并写入
            dedupResult = await dedupEngine.batchCheckAndInsert(
                db,
                signals=result.signals,
                sourceId=sourceId,
                rawItemId=rawItemId,
            )
            # 将去重统计附加到 result
            result.dedupStats = {
                "total": dedupResult.total,
                "inserted": dedupResult.inserted,
                "duplicates": dedupResult.duplicates,
                "errors": dedupResult.errors,
                "threshold": dedupResult.threshold,
            }
            logger.info(
                "extract_and_save_with_dedup",
                rawItemId=rawItemId,
                sourceId=sourceId,
                extracted=result.signalCount,
                inserted=dedupResult.inserted,
                duplicates=dedupResult.duplicates,
            )
        else:
            # 不去重：直接写入
            for sig in result.signals:
                meta: Dict[str, Any] = {
                    "extractionModel": result.extractionModel,
                    "extractionPrompt": result.extractionPrompt,
                    "value": sig.value,
                    "magnitude": sig.magnitude,
                    "companyTicker": sig.companyTicker,
                    "entities": sig.entities,
                    "tags": sig.tags,
                }
                await signalCrud.create(
                    db,
                    sourceId=sourceId,
                    rawItemId=rawItemId,
                    company=sig.company,
                    metric=sig.metric,
                    direction=sig.direction,
                    signalType=sig.signalType,
                    confidence=sig.confidence,
                    timestamp=sig.timestamp,
                    region=sig.region,
                    meta=meta,
                )

        # 标记 RawItem 已处理
        await signalCrud.markProcessed(db, rawItemId)

        logger.info(
            "extract_and_save_done",
            rawItemId=rawItemId,
            sourceId=sourceId,
            signalCount=result.signalCount,
            useDedup=useDedup,
        )

        return result

    async def extractFromRawItem(
        self,
        db: AsyncSession,
        rawItem: RawItem,
        *,
        tier: int = 2,
    ) -> ExtractResult:
        """
        从 RawItem 对象提取信号并写入数据库。

        Args:
            db: 异步数据库会话
            rawItem: RawItem 对象
            tier: 信源层级

        Returns:
            ExtractResult: 提取结果
        """
        return await self.extractAndSave(
            db,
            rawItemId=rawItem.rawItemId,
            text=rawItem.content,
            sourceId=rawItem.sourceId,
            tier=tier,
            title=rawItem.title,
            publishedAt=rawItem.publishedAt,
        )

    async def batchExtract(
        self,
        db: AsyncSession,
        *,
        sourceId: Optional[str] = None,
        limit: int = 10,
    ) -> BatchExtractResult:
        """
        批量提取：从数据库获取未处理的 RawItem，逐个提取信号。

        Args:
            db: 异步数据库会话
            sourceId: 指定信源 ID（可选）
            limit: 单次处理上限

        Returns:
            BatchExtractResult: 批量提取结果
        """
        # 获取未处理的 RawItem
        rawItems = await signalCrud.getUnprocessedRawItems(
            db,
            sourceId=sourceId,
            limit=limit,
        )

        logger.info(
            "batch_extract_start",
            sourceId=sourceId,
            rawItemCount=len(rawItems),
            limit=limit,
        )

        details: List[ExtractResult] = []
        totalSignals = 0
        errors = 0

        for rawItem in rawItems:
            try:
                # 获取信源层级
                source = await sourceCrud.getById(db, rawItem.sourceId)
                tier = source.tier if source else 2

                result = await self.extractFromRawItem(db, rawItem, tier=tier)
                details.append(result)
                totalSignals += result.signalCount
            except Exception as e:
                errors += 1
                logger.error(
                    "batch_extract_item_error",
                    rawItemId=rawItem.rawItemId,
                    error=str(e),
                )
                details.append(ExtractResult(
                    rawItemId=rawItem.rawItemId,
                    sourceId=rawItem.sourceId,
                    signals=[],
                    signalCount=0,
                    extractionModel="error",
                    extractionPrompt=self.promptVersion,
                    error=str(e),
                ))

        logger.info(
            "batch_extract_done",
            processed=len(rawItems),
            totalSignals=totalSignals,
            errors=errors,
        )

        return BatchExtractResult(
            processed=len(rawItems),
            totalSignals=totalSignals,
            errors=errors,
            details=details,
        )

    async def _llmExtract(
        self,
        *,
        text: str,
        sourceName: str,
        tier: int,
        title: Optional[str],
        publishedAt: Optional[datetime],
        modelTier: ModelTier,
    ) -> List[ExtractedSignal]:
        """
        使用 LLM 提取信号。

        Args:
            text: 原始文本
            sourceName: 信源名称
            tier: 信源层级
            title: 标题
            publishedAt: 发布时间
            modelTier: 模型层级

        Returns:
            List[ExtractedSignal]: 提取的信号列表
        """
        # 构建 prompt
        prompt = EXTRACTION_PROMPT_V1.format(
            sourceName=sourceName,
            tier=tier,
            title=title or "(no title)",
            publishedAt=publishedAt.isoformat() if publishedAt else "unknown",
            text=text[:4000],  # 截断，避免超出 token 限制
        )

        # 调用 LLM
        response = await llmClient.chat(
            messages=[{"role": "user", "content": prompt}],
            tier=modelTier,
            temperature=0.1,
            maxTokens=2000,
            responseFormat={"type": "json_object"},
        )

        # 解析响应
        data = response.parseJson()
        if data is None or not isinstance(data, dict):
            logger.warning(
                "llm_extract_parse_failed",
                content=response.content[:200],
            )
            return []

        signalsData = data.get("signals", [])
        if not isinstance(signalsData, list):
            return []

        # 转换为 ExtractedSignal
        signals: List[ExtractedSignal] = []
        for sigData in signalsData:
            try:
                sig = ExtractedSignal.model_validate(sigData)
                signals.append(sig)
            except Exception as e:
                logger.warning(
                    "signal_validation_failed",
                    data=sigData,
                    error=str(e),
                )

        return signals

    def _mockExtract(
        self,
        text: str,
        publishedAt: Optional[datetime] = None,
    ) -> List[ExtractedSignal]:
        """
        Mock 模式：基于关键词规则提取信号。

        当未配置 OPENAI_API_KEY 时使用，用于开发和测试。
        通过关键词匹配识别公司和指标，生成模拟信号。

        Args:
            text: 原始文本
            publishedAt: 发布时间

        Returns:
            List[ExtractedSignal]: 提取的信号列表
        """
        textLower = text.lower()
        timestamp = publishedAt or datetime.utcnow()
        signals: List[ExtractedSignal] = []

        # 检测涉及的公司
        detectedCompanies: List[str] = []
        for company, keywords in COMPANY_KEYWORDS.items():
            for kw in keywords:
                if kw in textLower:
                    detectedCompanies.append(company)
                    break

        # 检测指标
        for metricInfo in METRIC_KEYWORDS:
            for kw in metricInfo["keywords"]:
                if kw in textLower:
                    # 确定方向
                    direction = metricInfo.get("direction", "unclear")
                    if "expansion" in textLower or "增长" in text or "increase" in textLower or "growth" in textLower:
                        direction = "expansion"
                    elif "contraction" in textLower or "下降" in text or "decrease" in textLower or "decline" in textLower:
                        direction = "contraction"
                    elif "delay" in textLower or "推迟" in text:
                        direction = "contraction"

                    # 如果没有检测到公司，使用 Unknown
                    companies = detectedCompanies if detectedCompanies else ["Unknown"]

                    for company in companies:
                        sig = ExtractedSignal(
                            company=company,
                            metric=metricInfo["metric"],
                            direction=direction,
                            confidence=0.6,  # mock 模式固定中等置信度
                            signalType=metricInfo["signalType"],
                            timestamp=timestamp,
                            tags=[kw],
                        )
                        signals.append(sig)
                    break  # 每个指标只匹配一次

        return signals


# 全局 Extract Agent 单例
extractAgent = ExtractAgent()
