"""
Layer 5 预测验证器 — 技术切换验证器（T11.5）。

职责：
  - 验证 tech_shift 类型的预测项
  - 查询公司公告 / SemiAnalysis / TrendForce 数据获取实际技术切换状态
  - 将实际结果转换为 direction/magnitude/timing 供准确度计算

数据源：
  - 公司公告（公司 IR 页面）
  - SemiAnalysis（订阅 API）
  - TrendForce（https://www.trendforce.com/）
  - Mock 数据源（测试用）

验证字段：
  - 量产时间（Mass Production Timing）
  - 良率（Yield Rate）
  - 渗透率（Penetration Rate）
  - 切换状态（Status: completed / in_progress / delayed / cancelled）

使用示例：
    from feedback.verifiers.tech_verifier import TechVerifier, MockTechDataAdapter, TechShiftData

    # 使用 Mock 数据源
    mockAdapter = MockTechDataAdapter({
        ("HBM", "HBM3", "HBM3e"): TechShiftData(
            category="HBM", fromTech="HBM3", toTech="HBM3e",
            period="2026 Q3", status="completed", massProductionDate="2026-06-01",
            yieldRate=0.85, penetrationRate=0.30, source="SemiAnalysis",
        ),
    })
    verifier = TechVerifier(dataAdapter=mockAdapter)
    result = verifier.verify(prediction)
"""

import re
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import structlog

from feedback.verifiers.base import BaseVerifier, VerificationResult

logger = structlog.get_logger(__name__)


# =============================================================================
# 常量
# =============================================================================
# 技术切换状态映射（统一不同来源的状态表达）
TECH_STATUS_ALIASES = {
    # 已完成/量产
    "completed": "completed",
    "mass_production": "completed",
    "mass production": "completed",
    "量产": "completed",
    "已量产": "completed",
    "in_production": "completed",
    "shipped": "completed",
    "出货": "completed",
    # 进行中
    "in_progress": "in_progress",
    "in progress": "in_progress",
    "进行中": "in_progress",
    "sampling": "in_progress",
    "样品": "in_progress",
    "taping_out": "in_progress",
    "tape_out": "in_progress",
    "流片": "in_progress",
    # 延迟
    "delayed": "delayed",
    "延迟": "delayed",
    "推迟": "delayed",
    "postponed": "delayed",
    # 取消
    "cancelled": "cancelled",
    "取消": "cancelled",
    "canceled": "cancelled",
    "abandoned": "cancelled",
    "放弃": "cancelled",
}

# 状态到方向的映射
# 预测方向为 "transition"，实际方向匹配规则：
#   - completed / in_progress → "transition"（切换已发生或正在发生）
#   - delayed / cancelled → "flat"（切换未发生）
STATUS_TO_DIRECTION = {
    "completed": "transition",
    "in_progress": "transition",
    "delayed": "flat",
    "cancelled": "flat",
}

# 已知技术类别映射
TECH_CATEGORY_MAP = {
    "HBM": "HBM",
    "HBM3": "HBM",
    "HBM3e": "HBM",
    "HBM4": "HBM",
    "高带宽内存": "HBM",
    "CoWoS": "Advanced Packaging",
    "CoWoS-L": "Advanced Packaging",
    "CoWoS-S": "Advanced Packaging",
    "InFO": "Advanced Packaging",
    "先进封装": "Advanced Packaging",
    "Advanced Packaging": "Advanced Packaging",
    "3nm": "Process Node",
    "5nm": "Process Node",
    "2nm": "Process Node",
    "N3": "Process Node",
    "N5": "Process Node",
    "制程": "Process Node",
    "Process Node": "Process Node",
    "DDR5": "Memory",
    "DDR4": "Memory",
    "DRAM": "Memory",
    "NAND": "Memory",
    "Memory": "Memory",
    "存储": "Memory",
    "GPU": "GPU",
    "AI Accelerator": "AI Accelerator",
    "AI加速器": "AI Accelerator",
}


# =============================================================================
# 数据类
# =============================================================================
@dataclass
class TechShiftData:
    """
    技术切换数据。

    Attributes:
        category: 技术类别（如 "HBM" / "Advanced Packaging" / "Process Node"）
        fromTech: 源技术（如 "HBM3"）
        toTech: 目标技术（如 "HBM3e"）
        period: 数据期间（如 "2026 Q3"）
        status: 切换状态（completed / in_progress / delayed / cancelled）
        massProductionDate: 量产日期（ISO-8601，可选）
        yieldRate: 良率（0-1，如 0.85 表示 85%）
        penetrationRate: 渗透率（0-1，如 0.30 表示 30%）
        direction: 切换方向（transition / flat）
        source: 数据来源（如 "SemiAnalysis" / "公司公告"）
        reportDate: 数据发布日期（ISO-8601）
        notes: 备注
    """

    category: str
    fromTech: str
    toTech: str
    period: str
    status: Optional[str] = None
    massProductionDate: Optional[str] = None
    yieldRate: Optional[float] = None
    penetrationRate: Optional[float] = None
    direction: Optional[str] = None
    source: str = "unknown"
    reportDate: Optional[str] = None
    notes: Optional[str] = None

    def toDict(self) -> Dict[str, Any]:
        """转换为字典。"""
        return asdict(self)

    def key(self) -> Tuple[str, str, str]:
        """返回唯一键（category, fromTech, toTech）。"""
        return (self.category, self.fromTech, self.toTech)


# =============================================================================
# 技术数据源适配器抽象基类
# =============================================================================
class TechDataAdapter(ABC):
    """
    技术切换数据源适配器抽象基类。

    子类需实现：
      - getTechShiftData(category, fromTech, toTech, period) -> Optional[TechShiftData]

    已知实现：
      - MockTechDataAdapter: Mock 数据源（测试用）
      - SemiAnalysisAdapter: SemiAnalysis 数据源（实际使用，需订阅）
    """

    @abstractmethod
    def getTechShiftData(
        self,
        category: str,
        fromTech: str,
        toTech: str,
        period: Optional[str] = None,
    ) -> Optional[TechShiftData]:
        """
        获取指定技术切换的数据。

        Args:
            category: 技术类别（如 "HBM"）
            fromTech: 源技术（如 "HBM3"）
            toTech: 目标技术（如 "HBM3e"）
            period: 数据期间（如 "2026 Q3"，None 则返回最新一期）

        Returns:
            TechShiftData 或 None（数据不可用）
        """
        raise NotImplementedError

    def isAvailable(self) -> bool:
        """数据源是否可用（子类可重写以检查依赖库/网络）。"""
        return True


# =============================================================================
# Mock 技术数据源（测试用）
# =============================================================================
class MockTechDataAdapter(TechDataAdapter):
    """
    Mock 技术切换数据源 — 用于测试和开发。

    使用预设的技术切换数据返回结果。
    """

    def __init__(self, data: Optional[Dict[Tuple[str, str, str], TechShiftData]] = None):
        """
        Args:
            data: (category, fromTech, toTech) → TechShiftData 映射
        """
        self.data = data or {}

    def getTechShiftData(
        self,
        category: str,
        fromTech: str,
        toTech: str,
        period: Optional[str] = None,
    ) -> Optional[TechShiftData]:
        """返回预设的技术切换数据。"""
        key = (category, fromTech, toTech)
        techData = self.data.get(key)
        if techData is None:
            logger.info("mock_adapter_no_data", category=category, fromTech=fromTech, toTech=toTech)
            return None
        return techData

    def isAvailable(self) -> bool:
        """Mock 数据源始终可用。"""
        return True


# =============================================================================
# SemiAnalysis 技术数据源（实际使用，需订阅 API）
# =============================================================================
class SemiAnalysisAdapter(TechDataAdapter):
    """
    SemiAnalysis 技术切换数据源 — 通过 SemiAnalysis API 获取技术切换数据。

    依赖：SemiAnalysis 订阅 API key（需配置）
    注意：SemiAnalysis 数据为付费订阅，此处为框架实现。
    """

    def __init__(self, apiKey: Optional[str] = None):
        """
        Args:
            apiKey: SemiAnalysis API key（None 则从环境变量 SEMIANALYSIS_API_KEY 读取）
        """
        import os

        self.apiKey = apiKey or os.environ.get("SEMIANALYSIS_API_KEY")
        self._available = self.apiKey is not None
        if not self._available:
            logger.warning("semianalysis_api_key_not_set")

    def isAvailable(self) -> bool:
        """检查 API key 是否已配置。"""
        return self._available

    def getTechShiftData(
        self,
        category: str,
        fromTech: str,
        toTech: str,
        period: Optional[str] = None,
    ) -> Optional[TechShiftData]:
        """
        通过 SemiAnalysis API 获取技术切换数据。

        Args:
            category: 技术类别
            fromTech: 源技术
            toTech: 目标技术
            period: 数据期间

        Returns:
            TechShiftData 或 None
        """
        if not self.isAvailable():
            logger.warning("semianalysis_unavailable")
            return None

        # TODO: 实际 SemiAnalysis API 调用
        # 此处为框架实现，实际使用时需对接 SemiAnalysis API
        logger.info(
            "semianalysis_fetch_placeholder",
            category=category, fromTech=fromTech, toTech=toTech, period=period,
        )
        return None


# =============================================================================
# 技术切换验证器
# =============================================================================
class TechVerifier(BaseVerifier):
    """
    技术切换验证器 — 验证 tech_shift 类型的预测。

    流程：
      1. 从预测项中提取技术切换信息（category / fromTech / toTech）
      2. 从预测文本中提取预测期间
      3. 通过数据源适配器查询技术切换数据
      4. 将技术数据转换为 actualOutcome（direction/magnitude/timing）
      5. 返回 VerificationResult

    配置：
      - dataAdapter: 技术数据源适配器（默认 MockTechDataAdapter）
    """

    def __init__(
        self,
        dataAdapter: Optional[TechDataAdapter] = None,
        **kwargs,
    ):
        """
        初始化技术切换验证器。

        Args:
            dataAdapter: 技术数据源适配器（None 则使用 MockTechDataAdapter）
        """
        self.dataAdapter = dataAdapter or MockTechDataAdapter()

    @property
    def predictionType(self) -> str:
        """返回预测类型。"""
        return "tech_shift"

    def canVerify(self, prediction: Dict[str, Any]) -> bool:
        """
        判断是否能验证此预测。

        条件：
          - type == "tech_shift"
          - 数据源可用
          - 能从预测项中提取技术切换信息

        Args:
            prediction: 预测项字典

        Returns:
            bool: 是否可验证
        """
        if prediction.get("type") != self.predictionType:
            return False
        if not self.dataAdapter.isAvailable():
            return False
        techInfo = self.extractTechShift(prediction)
        return techInfo is not None

    def verify(self, prediction: Dict[str, Any]) -> VerificationResult:
        """
        验证技术切换预测。

        Args:
            prediction: 预测项字典

        Returns:
            VerificationResult: 验证结果
        """
        predictionId = prediction.get("predictionId", "unknown")
        predictionText = prediction.get("prediction", "")
        predictedTiming = prediction.get("predictedTiming", "")
        nowIso = datetime.now(timezone.utc).isoformat()

        # Step 1: 提取技术切换信息
        techInfo = self.extractTechShift(prediction)
        if not techInfo:
            return VerificationResult(
                predictionId=predictionId,
                verified=False,
                status="pending",
                reason=f"无法从预测项提取技术切换信息: {predictionText}",
                verifiedAt=nowIso,
            )

        category, fromTech, toTech = techInfo

        # Step 2: 查询技术切换数据
        if not self.dataAdapter.isAvailable():
            return VerificationResult(
                predictionId=predictionId,
                verified=False,
                status="pending",
                reason="技术数据源不可用",
                verifiedAt=nowIso,
            )

        techData = self.dataAdapter.getTechShiftData(category, fromTech, toTech, period=predictedTiming)
        if techData is None:
            return VerificationResult(
                predictionId=predictionId,
                verified=False,
                status="pending",
                reason=f"未找到 {category}: {fromTech} → {toTech} 的技术切换数据",
                verifiedAt=nowIso,
            )

        # Step 3: 转换为 actualOutcome
        actualOutcome = self._buildActualOutcome(techData, prediction)

        # Step 4: 返回验证结果
        return VerificationResult(
            predictionId=predictionId,
            verified=True,
            actualOutcome=actualOutcome,
            dataSource=techData.source,
            verifiedAt=nowIso,
        )

    # -------------------------------------------------------------------------
    # 辅助方法
    # -------------------------------------------------------------------------
    def extractTechShift(self, prediction: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
        """
        从预测项中提取技术切换信息。

        优先从 metadata 提取，其次从预测文本解析。

        Args:
            prediction: 预测项字典

        Returns:
            tuple: (category, fromTech, toTech) 或 None
        """
        # 优先从 metadata 提取
        metadata = prediction.get("metadata") or {}
        if isinstance(metadata, dict):
            category = metadata.get("category")
            fromTech = metadata.get("from")
            toTech = metadata.get("to")
            if category and fromTech and toTech:
                return (self.normalizeCategory(category), fromTech, toTech)

        # 从预测文本解析
        text = prediction.get("prediction", "")
        return self._extractTechShiftFromText(text)

    def _extractTechShiftFromText(self, text: str) -> Optional[Tuple[str, str, str]]:
        """
        从预测文本中解析技术切换信息。

        支持格式：
          - "HBM: HBM3 → HBM3e"
          - "HBM: HBM3 -> HBM3e"
          - "先进封装: CoWoS-S → CoWoS-L"

        Args:
            text: 预测文本

        Returns:
            tuple: (category, fromTech, toTech) 或 None
        """
        if not text:
            return None

        # 匹配 "category: from → to" 或 "category: from -> to"
        # 支持多种箭头符号：→ ➜ -> =>
        # 使用非捕获分组（alternation）以支持 unicode 箭头单独出现
        match = re.match(
            r"^\s*([^:：]+?)\s*[:：]\s*(.+?)\s*(?:→|➜|->|=>)\s*(.+?)\s*$",
            text,
        )
        if match:
            categoryRaw = match.group(1).strip()
            fromTech = match.group(2).strip()
            toTech = match.group(3).strip()
            category = self.normalizeCategory(categoryRaw)
            return (category, fromTech, toTech)

        return None

    def normalizeCategory(self, category: str) -> str:
        """
        归一化技术类别名。

        Args:
            category: 类别名（如 "HBM" / "高带宽内存" / "先进封装"）

        Returns:
            str: 标准化类别名
        """
        return TECH_CATEGORY_MAP.get(category, category)

    def normalizeStatus(self, status: Optional[str]) -> str:
        """
        归一化技术切换状态。

        Args:
            status: 状态词（如 "量产" / "completed" / "延迟"）

        Returns:
            str: 归一化后的状态（completed / in_progress / delayed / cancelled）
        """
        if not status:
            return "in_progress"  # 默认进行中
        return TECH_STATUS_ALIASES.get(status, status.lower())

    def _buildActualOutcome(
        self,
        techData: TechShiftData,
        prediction: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        将技术切换数据转换为 actualOutcome。

        Args:
            techData: 技术切换数据
            prediction: 预测项

        Returns:
            dict: actualOutcome（含 direction/magnitude/timing/source）
        """
        # 方向：从状态推断
        direction = self._inferDirection(techData)

        # 幅度：渗透率优先，其次良率
        magnitude = self._calculateMagnitude(techData)

        # 时点：量产日期优先，其次数据期间
        timing = techData.massProductionDate or techData.period

        return {
            "direction": direction,
            "magnitude": magnitude,
            "timing": timing,
            "source": techData.source,
            "category": techData.category,
            "fromTech": techData.fromTech,
            "toTech": techData.toTech,
            "status": self.normalizeStatus(techData.status),
            "yieldRate": techData.yieldRate,
            "penetrationRate": techData.penetrationRate,
            "massProductionDate": techData.massProductionDate,
            "reportDate": techData.reportDate,
        }

    def _inferDirection(self, techData: TechShiftData) -> str:
        """
        从技术切换数据推断实际方向。

        规则：
          - completed / in_progress → "transition"（切换已发生或正在发生）
          - delayed / cancelled → "flat"（切换未发生）
          - 无状态 → "flat"

        Args:
            techData: 技术切换数据

        Returns:
            str: 方向（transition / flat）
        """
        # 优先从 direction 字段推断
        if techData.direction:
            return techData.direction

        # 从 status 推断
        if techData.status:
            normalizedStatus = self.normalizeStatus(techData.status)
            return STATUS_TO_DIRECTION.get(normalizedStatus, "flat")

        return "flat"

    def _calculateMagnitude(self, techData: TechShiftData) -> float:
        """
        计算技术切换幅度。

        规则：
          - 有渗透率：返回渗透率（0-100）
          - 无渗透率有良率：返回良率（0-100）
          - 都无：返回 0.0

        Args:
            techData: 技术切换数据

        Returns:
            float: 幅度（0-100）
        """
        if techData.penetrationRate is not None:
            return round(techData.penetrationRate * 100, 2)
        if techData.yieldRate is not None:
            return round(techData.yieldRate * 100, 2)
        return 0.0


# =============================================================================
# 模块级工厂函数
# =============================================================================
def createTechVerifier(
    useSemiAnalysis: bool = False,
    dataAdapter: Optional[TechDataAdapter] = None,
    **kwargs,
) -> TechVerifier:
    """
    创建技术切换验证器。

    Args:
        useSemiAnalysis: 是否使用 SemiAnalysis 数据源（False 使用 Mock）
        dataAdapter: 自定义数据源适配器（优先于 useSemiAnalysis）
        **kwargs: 传递给 TechVerifier 的参数

    Returns:
        TechVerifier: 验证器实例
    """
    if dataAdapter is not None:
        adapter = dataAdapter
    elif useSemiAnalysis:
        adapter = SemiAnalysisAdapter()
        if not adapter.isAvailable():
            logger.warning("semianalysis_unavailable_fallback_to_mock")
            adapter = MockTechDataAdapter()
    else:
        adapter = MockTechDataAdapter()

    return TechVerifier(dataAdapter=adapter, **kwargs)
