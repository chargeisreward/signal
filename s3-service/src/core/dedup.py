"""
S3 Service — 信号去重模块

职责：在信号写入数据库前进行语义去重，避免相同事件被多次记录。

设计要点：
  1. 语义去重：使用 pgvector 计算余弦相似度，相似度 > 阈值视为重复
  2. 默认阈值：0.92（可通过环境变量 DEDUP_SIMILARITY_THRESHOLD 调整）
  3. 文本拼接：company + metric + direction + signalType 拼接后生成 embedding
  4. 二次过滤：可选的 metric/company 精确匹配，提升去重精度
  5. Mock 兼容：无 API Key 时使用 mock embedding，仍可测试去重逻辑

去重流程：
  1. 将 ExtractedSignal 转换为待 embedding 的文本
  2. 调用 embeddingClient 生成 1536 维向量
  3. 查询数据库中相似度 >= 阈值的信号
  4. 如果找到重复：返回 DedupResult(isDuplicate=True)
  5. 如果无重复：写入新信号（含 embedding），返回 DedupResult(isDuplicate=False)
"""

import time
from datetime import datetime
from typing import Optional, List, Dict, Any

from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.core.embeddingClient import embeddingClient
from src.crud.signal import signalCrud
from src.schemas.signal import ExtractedSignal
from src.schemas.dedup import DedupResult, BatchDedupResult, DedupStats
from src.db.models import Signal

import structlog

logger = structlog.get_logger(__name__)


# 默认去重相似度阈值
DEFAULT_THRESHOLD = 0.92


def _getThreshold() -> float:
    """
    获取去重相似度阈值。

    优先从环境变量 DEDUP_SIMILARITY_THRESHOLD 读取，否则使用默认值 0.92。

    Returns:
        float: 相似度阈值（0-1）
    """
    import os
    val = os.environ.get("DEDUP_SIMILARITY_THRESHOLD")
    if val:
        try:
            return float(val)
        except ValueError:
            pass
    return DEFAULT_THRESHOLD


def buildEmbeddingText(signal: ExtractedSignal) -> str:
    """
    将 ExtractedSignal 转换为用于生成 embedding 的文本。

    拼接策略：
      - 公司名（如有）
      - 指标/事件描述（核心信息）
      - 方向（expansion/contraction 等）
      - 信号类型（supply/demand 等）
      - 区域（如有）
      - 值/幅度（如有）

    这样拼接保证：
      1. 相同事件不同来源的信号生成相近向量
      2. 不同事件的信号向量差异较大
      3. 方向相反的信号（如扩张 vs 收缩）向量有差异

    Args:
        signal: 待向量化的信号

    Returns:
        str: 拼接后的文本
    """
    parts: List[str] = []

    if signal.company and signal.company != "Unknown":
        parts.append(signal.company)

    parts.append(signal.metric)
    parts.append(signal.direction)
    parts.append(signal.signalType)

    if signal.region:
        parts.append(signal.region)

    if signal.value:
        parts.append(signal.value)

    if signal.magnitude:
        parts.append(signal.magnitude)

    # 加入 entities 和 tags（增加语义丰富度）
    if signal.entities:
        parts.extend(signal.entities[:3])  # 最多取前 3 个
    if signal.tags:
        parts.extend(signal.tags[:3])

    return " ".join(parts)


class DedupEngine:
    """
    信号去重引擎。

    在信号写入数据库前进行语义去重，避免相同事件被多次记录。
    """

    def __init__(self, threshold: Optional[float] = None):
        """
        初始化去重引擎。

        Args:
            threshold: 相似度阈值，None 时使用默认值或环境变量
        """
        self.threshold = threshold if threshold is not None else _getThreshold()
        self.mockMode = embeddingClient.isMockMode()

        logger.info(
            "dedup_engine_init",
            threshold=self.threshold,
            mockMode=self.mockMode,
            embeddingModel=embeddingClient.getModel(),
        )

    async def checkAndInsert(
        self,
        db: AsyncSession,
        *,
        signal: ExtractedSignal,
        sourceId: str,
        rawItemId: Optional[str] = None,
    ) -> DedupResult:
        """
        检查信号是否重复，如不重复则写入数据库。

        去重流程：
          1. 生成 embedding
          2. 查询相似信号
          3. 如有重复：返回重复结果（不写入）
          4. 如无重复：写入新信号（含 embedding）

        Args:
            db: 异步数据库会话
            signal: 待检查的信号
            sourceId: 信源 ID
            rawItemId: 关联的 RawItem ID

        Returns:
            DedupResult: 去重结果
        """
        startTime = time.time()

        # 1. 生成 embedding
        text = buildEmbeddingText(signal)
        try:
            embResponse = await embeddingClient.embed(text)
            embedding = embResponse.embedding
        except Exception as e:
            logger.error(
                "dedup_embedding_failed",
                error=str(e),
                text=text[:100],
            )
            return DedupResult(
                isDuplicate=False,
                similarity=0.0,
                reason=f"embedding_generation_failed: {str(e)}",
            )

        # 2. 查询相似信号
        try:
            similarSignals = await signalCrud.findSimilar(
                db,
                embedding,
                threshold=self.threshold,
                limit=5,
                metric=signal.metric,
                company=signal.company if signal.company and signal.company != "Unknown" else None,
            )
        except Exception as e:
            logger.error(
                "dedup_search_failed",
                error=str(e),
                metric=signal.metric,
            )
            # 搜索失败时回滚事务，避免后续操作卡在失败状态
            try:
                await db.rollback()
            except Exception:
                pass
            # 降级为不重复（避免阻断流程）
            similarSignals = []

        # 3. 判定是否重复
        if similarSignals:
            dupSignal, similarity = similarSignals[0]
            durationMs = int((time.time() - startTime) * 1000)
            logger.info(
                "dedup_duplicate_found",
                metric=signal.metric,
                company=signal.company,
                similarity=similarity,
                duplicateOf=dupSignal.signalId,
                durationMs=durationMs,
            )
            return DedupResult(
                isDuplicate=True,
                similarity=similarity,
                duplicateOf=dupSignal.signalId,
                reason=f"duplicate of signal {dupSignal.signalId[:8]} (similarity={similarity:.4f})",
            )

        # 4. 无重复，写入新信号
        meta: Dict[str, Any] = {
            "value": signal.value,
            "magnitude": signal.magnitude,
            "companyTicker": signal.companyTicker,
            "entities": signal.entities,
            "tags": signal.tags,
            "dedupThreshold": self.threshold,
            "embeddingModel": embeddingClient.getModel(),
        }

        try:
            newSignal = await signalCrud.createWithEmbedding(
                db,
                sourceId=sourceId,
                rawItemId=rawItemId,
                company=signal.company,
                metric=signal.metric,
                direction=signal.direction,
                signalType=signal.signalType,
                confidence=signal.confidence,
                timestamp=signal.timestamp,
                region=signal.region,
                meta=meta,
                embedding=embedding,
            )

            durationMs = int((time.time() - startTime) * 1000)
            logger.info(
                "dedup_inserted",
                signalId=newSignal.signalId,
                metric=signal.metric,
                company=signal.company,
                durationMs=durationMs,
            )

            return DedupResult(
                isDuplicate=False,
                similarity=0.0,
                newSignalId=newSignal.signalId,
                reason="no duplicate found, inserted as new signal",
            )
        except Exception as e:
            logger.error(
                "dedup_insert_failed",
                error=str(e),
                metric=signal.metric,
            )
            # 写入失败时回滚事务
            try:
                await db.rollback()
            except Exception:
                pass
            return DedupResult(
                isDuplicate=False,
                similarity=0.0,
                reason=f"insert_failed: {str(e)}",
            )

    async def batchCheckAndInsert(
        self,
        db: AsyncSession,
        *,
        signals: List[ExtractedSignal],
        sourceId: str,
        rawItemId: Optional[str] = None,
    ) -> BatchDedupResult:
        """
        批量去重并写入。

        对每条信号依次执行 checkAndInsert，汇总统计结果。

        Args:
            db: 异步数据库会话
            signals: 待去重的信号列表
            sourceId: 信源 ID
            rawItemId: 关联的 RawItem ID

        Returns:
            BatchDedupResult: 批量去重结果
        """
        details: List[DedupResult] = []
        inserted = 0
        duplicates = 0
        errors = 0

        for signal in signals:
            try:
                result = await self.checkAndInsert(
                    db,
                    signal=signal,
                    sourceId=sourceId,
                    rawItemId=rawItemId,
                )
                details.append(result)

                if result.isDuplicate:
                    duplicates += 1
                elif result.newSignalId:
                    inserted += 1
                else:
                    errors += 1
            except Exception as e:
                errors += 1
                details.append(DedupResult(
                    isDuplicate=False,
                    similarity=0.0,
                    reason=f"error: {str(e)}",
                ))
                logger.error(
                    "dedup_batch_item_error",
                    metric=signal.metric,
                    error=str(e),
                )

        logger.info(
            "dedup_batch_done",
            total=len(signals),
            inserted=inserted,
            duplicates=duplicates,
            errors=errors,
            threshold=self.threshold,
        )

        return BatchDedupResult(
            total=len(signals),
            inserted=inserted,
            duplicates=duplicates,
            errors=errors,
            threshold=self.threshold,
            details=details,
        )

    async def getStats(self, db: AsyncSession) -> DedupStats:
        """
        获取去重统计信息。

        Args:
            db: 异步数据库会话

        Returns:
            DedupStats: 去重统计
        """
        from sqlalchemy import select, func
        from src.db.models import Signal

        # 信号总数
        totalResult = await db.execute(select(func.count()).select_from(Signal))
        totalSignals = totalResult.scalar_one()

        # 有 embedding 的信号数
        withEmbResult = await db.execute(
            select(func.count()).select_from(Signal).where(Signal.embedding.isnot(None))
        )
        signalsWithEmbedding = withEmbResult.scalar_one()

        # 重复率（简化估算：有 embedding 的信号中，被标记为重复的比例）
        # 实际重复率需要日志统计，这里用 0 占位
        duplicateRate = 0.0

        return DedupStats(
            totalSignals=totalSignals,
            signalsWithEmbedding=signalsWithEmbedding,
            duplicateRate=duplicateRate,
            threshold=self.threshold,
            mockMode=self.mockMode,
            embeddingModel=embeddingClient.getModel(),
        )


# 全局去重引擎单例
dedupEngine = DedupEngine()
