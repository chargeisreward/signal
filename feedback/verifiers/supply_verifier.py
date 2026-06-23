"""
Layer 5 预测验证器 — 供给约束验证器（T11.4）。

职责：
  - 验证 supply_constraint 类型的预测项
  - 查询 TrendForce / SEMI / SemiAnalysis 数据获取实际供给状态
  - 将实际结果转换为 direction/magnitude/timing 供准确度计算

数据源：
  - TrendForce（https://www.trendforce.com/，订阅 API）
  - SEMI（https://www.semi.org/，行业统计）
  - SemiAnalysis（订阅 API）
  - Mock 数据源（测试用）

验证字段：
  - 产能（Capacity）
  - 出货量（Shipment）
  - 约束状态（Constraint Status: shortage / oversupply / balanced）
  - 产能利用率（Utilization Rate）

使用示例：
    from feedback.verifiers.supply_verifier import SupplyVerifier, MockSupplyDataAdapter, SupplyData

    # 使用 Mock 数据源
    mockAdapter = MockSupplyDataAdapter({
        "HBM": SupplyData(node="HBM", period="2026 Q3", constraintStatus="shortage", utilization=0.95, ...),
    })
    verifier = SupplyVerifier(dataAdapter=mockAdapter)
    result = verifier.verify(prediction)
"""

import re
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import structlog

from feedback.verifiers.base import BaseVerifier, VerificationResult

logger = structlog.get_logger(__name__)


# =============================================================================
# 常量
# =============================================================================
# 已知供给节点映射（节点名 → 标准化节点名）
SUPPLY_NODE_MAP = {
    # HBM 相关
    "HBM": "HBM",
    "HBM3": "HBM3",
    "HBM3e": "HBM3e",
    "HBM4": "HBM4",
    "高带宽内存": "HBM",
    # 先进封装
    "CoWoS": "CoWoS",
    "CoWoS-L": "CoWoS-L",
    "CoWoS-S": "CoWoS-S",
    "InFO": "InFO",
    "先进封装": "Advanced Packaging",
    "Advanced Packaging": "Advanced Packaging",
    # 制程节点
    "7nm": "7nm",
    "5nm": "5nm",
    "3nm": "3nm",
    "2nm": "2nm",
    "N3": "3nm",
    "N5": "5nm",
    "N7": "7nm",
    # 晶圆代工
    "Foundry": "Foundry",
    "晶圆代工": "Foundry",
    # DRAM / NAND
    "DRAM": "DRAM",
    "NAND": "NAND",
    "DDR5": "DDR5",
    "DDR4": "DDR4",
    # 其他
    "GPU": "GPU",
    "ABF载板": "ABF Substrate",
    "ABF Substrate": "ABF Substrate",
    "硅片": "Silicon Wafer",
    "Silicon Wafer": "Silicon Wafer",
}

# 约束状态映射（统一不同来源的状态表达）
CONSTRAINT_STATUS_ALIASES = {
    "shortage": "shortage",
    "紧缺": "shortage",
    "短缺": "shortage",
    "供不应求": "shortage",
    "tight": "shortage",
    "紧张": "shortage",
    "oversupply": "oversupply",
    "过剩": "oversupply",
    "供过于求": "oversupply",
    "glut": "oversupply",
    "过剩": "oversupply",
    "balanced": "balanced",
    "平衡": "balanced",
    "均衡": "balanced",
    "normal": "balanced",
    "正常": "balanced",
    "flat": "balanced",
}

# 方向映射（约束状态 → 方向）
CONSTRAINT_TO_DIRECTION = {
    "shortage": "shortage",
    "oversupply": "oversupply",
    "balanced": "flat",
}

# 产能利用率阈值
UTILIZATION_SHORTAGE_THRESHOLD = 0.90  # 利用率 > 90% → shortage
UTILIZATION_OVERSUPPLY_THRESHOLD = 0.70  # 利用率 < 70% → oversupply


# =============================================================================
# 数据类
# =============================================================================
@dataclass
class SupplyData:
    """
    供给数据。

    Attributes:
        node: 供给节点名（如 "HBM" / "CoWoS" / "3nm"）
        period: 数据期间（如 "2026 Q3" / "2026-09"）
        constraintStatus: 约束状态（shortage / oversupply / balanced）
        utilization: 产能利用率（0-1，如 0.95 表示 95%）
        capacity: 产能（单位：万片/月，可选）
        shipment: 出货量（单位：万片/月，可选）
        direction: 供给方向（shortage / oversupply / flat）
        source: 数据来源（如 "TrendForce" / "SEMI"）
        reportDate: 数据发布日期（ISO-8601）
        yoyGrowth: 同比增长率（百分比，可选）
        momGrowth: 环比增长率（百分比，可选）
    """

    node: str
    period: str
    constraintStatus: Optional[str] = None
    utilization: Optional[float] = None
    capacity: Optional[float] = None
    shipment: Optional[float] = None
    direction: Optional[str] = None
    source: str = "unknown"
    reportDate: Optional[str] = None
    yoyGrowth: Optional[float] = None
    momGrowth: Optional[float] = None

    def toDict(self) -> Dict[str, Any]:
        """转换为字典。"""
        return asdict(self)


# =============================================================================
# 供给数据源适配器抽象基类
# =============================================================================
class SupplyDataAdapter(ABC):
    """
    供给数据源适配器抽象基类。

    子类需实现：
      - getSupplyData(node, period) -> Optional[SupplyData]

    已知实现：
      - MockSupplyDataAdapter: Mock 数据源（测试用）
      - TrendForceAdapter: TrendForce 数据源（实际使用，需订阅）
    """

    @abstractmethod
    def getSupplyData(self, node: str, period: Optional[str] = None) -> Optional[SupplyData]:
        """
        获取指定节点的供给数据。

        Args:
            node: 供给节点名（如 "HBM" / "CoWoS"）
            period: 数据期间（如 "2026 Q3"，None 则返回最新一期）

        Returns:
            SupplyData 或 None（数据不可用）
        """
        raise NotImplementedError

    def isAvailable(self) -> bool:
        """数据源是否可用（子类可重写以检查依赖库/网络）。"""
        return True


# =============================================================================
# Mock 供给数据源（测试用）
# =============================================================================
class MockSupplyDataAdapter(SupplyDataAdapter):
    """
    Mock 供给数据源 — 用于测试和开发。

    使用预设的供给数据返回结果。
    """

    def __init__(self, data: Optional[Dict[str, SupplyData]] = None):
        """
        Args:
            data: node → SupplyData 映射（None 则返回空）
        """
        self.data = data or {}

    def getSupplyData(self, node: str, period: Optional[str] = None) -> Optional[SupplyData]:
        """返回预设的供给数据。"""
        supplyData = self.data.get(node)
        if supplyData is None:
            logger.info("mock_adapter_no_data", node=node)
            return None
        return supplyData

    def isAvailable(self) -> bool:
        """Mock 数据源始终可用。"""
        return True


# =============================================================================
# TrendForce 供给数据源（实际使用，需订阅 API）
# =============================================================================
class TrendForceAdapter(SupplyDataAdapter):
    """
    TrendForce 供给数据源 — 通过 TrendForce API 获取供给数据。

    依赖：TrendForce 订阅 API key（需配置）
    注意：TrendForce 数据为付费订阅，此处为框架实现。
    """

    def __init__(self, apiKey: Optional[str] = None):
        """
        Args:
            apiKey: TrendForce API key（None 则从环境变量 TRENDFORCE_API_KEY 读取）
        """
        import os

        self.apiKey = apiKey or os.environ.get("TRENDFORCE_API_KEY")
        self._available = self.apiKey is not None
        if not self._available:
            logger.warning("trendforce_api_key_not_set")

    def isAvailable(self) -> bool:
        """检查 API key 是否已配置。"""
        return self._available

    def getSupplyData(self, node: str, period: Optional[str] = None) -> Optional[SupplyData]:
        """
        通过 TrendForce API 获取供给数据。

        Args:
            node: 供给节点名
            period: 数据期间

        Returns:
            SupplyData 或 None
        """
        if not self.isAvailable():
            logger.warning("trendforce_unavailable")
            return None

        # TODO: 实际 TrendForce API 调用
        # 此处为框架实现，实际使用时需对接 TrendForce API
        logger.info("trendforce_fetch_placeholder", node=node, period=period)
        return None


# =============================================================================
# 供给约束验证器
# =============================================================================
class SupplyVerifier(BaseVerifier):
    """
    供给约束验证器 — 验证 supply_constraint 类型的预测。

    流程：
      1. 从预测文本中提取供给节点（node）
      2. 从预测文本中提取预测期间
      3. 通过数据源适配器查询供给数据
      4. 将供给数据转换为 actualOutcome（direction/magnitude/timing）
      5. 返回 VerificationResult

    配置：
      - dataAdapter: 供给数据源适配器（默认 MockSupplyDataAdapter）
    """

    def __init__(
        self,
        dataAdapter: Optional[SupplyDataAdapter] = None,
        **kwargs,
    ):
        """
        初始化供给约束验证器。

        Args:
            dataAdapter: 供给数据源适配器（None 则使用 MockSupplyDataAdapter）
        """
        self.dataAdapter = dataAdapter or MockSupplyDataAdapter()

    @property
    def predictionType(self) -> str:
        """返回预测类型。"""
        return "supply_constraint"

    def canVerify(self, prediction: Dict[str, Any]) -> bool:
        """
        判断是否能验证此预测。

        条件：
          - type == "supply_constraint"
          - 数据源可用
          - 能从预测文本或 metadata 中提取 node

        Args:
            prediction: 预测项字典

        Returns:
            bool: 是否可验证
        """
        if prediction.get("type") != self.predictionType:
            return False
        if not self.dataAdapter.isAvailable():
            return False
        node = self.extractNode(prediction)
        return node is not None

    def verify(self, prediction: Dict[str, Any]) -> VerificationResult:
        """
        验证供给约束预测。

        Args:
            prediction: 预测项字典

        Returns:
            VerificationResult: 验证结果
        """
        predictionId = prediction.get("predictionId", "unknown")
        predictionText = prediction.get("prediction", "")
        predictedTiming = prediction.get("predictedTiming", "")
        nowIso = datetime.now(timezone.utc).isoformat()

        # Step 1: 提取供给节点
        node = self.extractNode(prediction)
        if not node:
            return VerificationResult(
                predictionId=predictionId,
                verified=False,
                status="pending",
                reason=f"无法从预测文本提取供给节点: {predictionText}",
                verifiedAt=nowIso,
            )

        # Step 2: 查询供给数据
        if not self.dataAdapter.isAvailable():
            return VerificationResult(
                predictionId=predictionId,
                verified=False,
                status="pending",
                reason="供给数据源不可用",
                verifiedAt=nowIso,
            )

        supplyData = self.dataAdapter.getSupplyData(node, period=predictedTiming)
        if supplyData is None:
            return VerificationResult(
                predictionId=predictionId,
                verified=False,
                status="pending",
                reason=f"未找到 {node} 的供给数据",
                verifiedAt=nowIso,
            )

        # Step 3: 转换为 actualOutcome
        actualOutcome = self._buildActualOutcome(supplyData, prediction)

        # Step 4: 返回验证结果
        return VerificationResult(
            predictionId=predictionId,
            verified=True,
            actualOutcome=actualOutcome,
            dataSource=supplyData.source,
            verifiedAt=nowIso,
        )

    # -------------------------------------------------------------------------
    # 辅助方法
    # -------------------------------------------------------------------------
    def extractNode(self, prediction: Dict[str, Any]) -> Optional[str]:
        """
        从预测项中提取供给节点。

        优先从 metadata.node 提取，其次从预测文本提取。

        Args:
            prediction: 预测项字典

        Returns:
            str: 标准化节点名 或 None
        """
        # 优先从 metadata 提取
        metadata = prediction.get("metadata") or {}
        if isinstance(metadata, dict):
            node = metadata.get("node")
            if node:
                return self.normalizeNode(node)

        # 从预测文本提取
        text = prediction.get("prediction", "")
        return self._extractNodeFromText(text)

    def _extractNodeFromText(self, text: str) -> Optional[str]:
        """
        从预测文本中提取供给节点。

        Args:
            text: 预测文本

        Returns:
            str: 标准化节点名 或 None
        """
        if not text:
            return None

        # 按节点名长度降序排列，避免 "HBM" 先于 "HBM3e" 被匹配
        sortedNodes = sorted(SUPPLY_NODE_MAP.keys(), key=len, reverse=True)

        # 先尝试匹配已知节点名
        for nodeName in sortedNodes:
            if nodeName in text:
                return SUPPLY_NODE_MAP[nodeName]

        return None

    def normalizeNode(self, node: str) -> str:
        """
        归一化节点名。

        Args:
            node: 节点名（如 "HBM3e" / "高带宽内存"）

        Returns:
            str: 标准化节点名
        """
        return SUPPLY_NODE_MAP.get(node, node)

    def _buildActualOutcome(
        self,
        supplyData: SupplyData,
        prediction: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        将供给数据转换为 actualOutcome。

        Args:
            supplyData: 供给数据
            prediction: 预测项

        Returns:
            dict: actualOutcome（含 direction/magnitude/timing/source）
        """
        # 方向：从 constraintStatus 或 utilization 推断
        direction = self._inferDirection(supplyData)

        # 幅度：产能利用率偏离度（0.85 为基准）
        magnitude = self._calculateMagnitude(supplyData)

        # 时点：数据期间
        timing = supplyData.period

        return {
            "direction": direction,
            "magnitude": magnitude,
            "timing": timing,
            "source": supplyData.source,
            "node": supplyData.node,
            "constraintStatus": supplyData.constraintStatus,
            "utilization": supplyData.utilization,
            "capacity": supplyData.capacity,
            "shipment": supplyData.shipment,
            "reportDate": supplyData.reportDate,
        }

    def _inferDirection(self, supplyData: SupplyData) -> str:
        """
        从供给数据推断实际方向。

        优先级：
          1. constraintStatus（如果有）
          2. utilization（如果有）
          3. direction（如果有）
          4. 默认 flat

        Args:
            supplyData: 供给数据

        Returns:
            str: 方向（shortage / oversupply / flat）
        """
        # 1. 从 constraintStatus 推断
        if supplyData.constraintStatus:
            normalized = self.normalizeConstraintStatus(supplyData.constraintStatus)
            if normalized in CONSTRAINT_TO_DIRECTION:
                return CONSTRAINT_TO_DIRECTION[normalized]

        # 2. 从 utilization 推断
        if supplyData.utilization is not None:
            if supplyData.utilization >= UTILIZATION_SHORTAGE_THRESHOLD:
                return "shortage"
            elif supplyData.utilization <= UTILIZATION_OVERSUPPLY_THRESHOLD:
                return "oversupply"
            else:
                return "flat"

        # 3. 从 direction 推断
        if supplyData.direction:
            normalized = self.normalizeConstraintStatus(supplyData.direction)
            if normalized in CONSTRAINT_TO_DIRECTION:
                return CONSTRAINT_TO_DIRECTION[normalized]

        return "flat"

    def _calculateMagnitude(self, supplyData: SupplyData) -> float:
        """
        计算供给约束幅度。

        规则：
          - 有 utilization：偏离 0.85 的程度（正值表示紧缺，负值表示过剩）
          - 无 utilization：返回 0.0

        Args:
            supplyData: 供给数据

        Returns:
            float: 幅度（-1 到 1，正值=紧缺，负值=过剩）
        """
        if supplyData.utilization is None:
            return 0.0

        # 基准利用率 0.85，偏离度作为幅度
        baseline = 0.85
        magnitude = (supplyData.utilization - baseline) * 100  # 转为百分比
        return round(magnitude, 2)

    def normalizeConstraintStatus(self, status: Optional[str]) -> str:
        """
        归一化约束状态表达。

        Args:
            status: 约束状态词（如 "紧缺" / "shortage" / "tight"）

        Returns:
            str: 归一化后的状态（shortage / oversupply / balanced）
        """
        if not status:
            return "balanced"
        return CONSTRAINT_STATUS_ALIASES.get(status, status.lower())


# =============================================================================
# 模块级工厂函数
# =============================================================================
def createSupplyVerifier(
    useTrendForce: bool = False,
    dataAdapter: Optional[SupplyDataAdapter] = None,
    **kwargs,
) -> SupplyVerifier:
    """
    创建供给约束验证器。

    Args:
        useTrendForce: 是否使用 TrendForce 数据源（False 使用 Mock）
        dataAdapter: 自定义数据源适配器（优先于 useTrendForce）
        **kwargs: 传递给 SupplyVerifier 的参数

    Returns:
        SupplyVerifier: 验证器实例
    """
    if dataAdapter is not None:
        adapter = dataAdapter
    elif useTrendForce:
        adapter = TrendForceAdapter()
        if not adapter.isAvailable():
            logger.warning("trendforce_unavailable_fallback_to_mock")
            adapter = MockSupplyDataAdapter()
    else:
        adapter = MockSupplyDataAdapter()

    return SupplyVerifier(dataAdapter=adapter, **kwargs)
