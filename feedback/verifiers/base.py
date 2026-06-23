"""
Layer 5 预测验证器 — 抽象基类、注册表与数据类。

职责：
  - 定义验证器统一接口（BaseVerifier）
  - 提供按预测类型分发的注册表（VerifierRegistry）
  - 定义验证结果数据类（VerificationResult）

T11.3-T11.5 的具体验证器（company_verifier / supply_verifier / tech_verifier）
将继承 BaseVerifier 并实现 verify() 方法。
"""

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Optional

import structlog

logger = structlog.get_logger(__name__)


# =============================================================================
# 数据类
# =============================================================================
@dataclass
class VerificationResult:
    """
    预测验证结果。

    Attributes:
        predictionId: 预测项 ID
        verified: 是否成功验证（True=已获取实际结果并计算准确度；False=无法验证）
        actualOutcome: 实际结果（含 direction/magnitude/timing 等字段）
        accuracy: 综合准确度（0-1，None 表示未计算）
        directionAccuracy: 方向准确度（0 或 1）
        magnitudeAccuracy: 幅度准确度（0-1）
        timingAccuracy: 时点准确度（0-1）
        errorType: 错误类型（direction/magnitude_over/magnitude_under/timing_early/timing_late/none）
        status: 验证后的状态（verified/falsified/expired/pending）
        reason: 验证说明（如数据源不可用、样本不足等）
        verifiedAt: 验证时间（ISO-8601）
        dataSource: 实际结果数据来源（如 "SEC EDGAR" / "TrendForce"）
    """

    predictionId: str
    verified: bool
    actualOutcome: Optional[Dict[str, Any]] = None
    accuracy: Optional[float] = None
    directionAccuracy: Optional[float] = None
    magnitudeAccuracy: Optional[float] = None
    timingAccuracy: Optional[float] = None
    errorType: str = "none"
    status: str = "pending"
    reason: Optional[str] = None
    verifiedAt: Optional[str] = None
    dataSource: Optional[str] = None

    def toDict(self) -> Dict[str, Any]:
        """转换为字典（便于序列化）。"""
        return asdict(self)


# =============================================================================
# 验证器抽象基类
# =============================================================================
class BaseVerifier(ABC):
    """
    预测验证器抽象基类。

    子类需实现：
      - predictionType: 返回该验证器处理的预测类型
      - verify(prediction): 查询实际数据并返回 VerificationResult

    预测类型对照：
      - company_impact: 公司影响验证器（T11.3）
      - supply_constraint: 供给约束验证器（T11.4）
      - tech_shift: 技术切换验证器（T11.5）
      - price_change: 价格变化验证器（待实现）
    """

    @property
    @abstractmethod
    def predictionType(self) -> str:
        """返回该验证器处理的预测类型。"""
        raise NotImplementedError

    @abstractmethod
    def verify(self, prediction: Dict[str, Any]) -> VerificationResult:
        """
        验证单个预测项。

        Args:
            prediction: 预测项字典（含 predictionId/type/prediction/direction/predictedTiming/confidence/expiresAt 等）

        Returns:
            VerificationResult: 验证结果
        """
        raise NotImplementedError

    def canVerify(self, prediction: Dict[str, Any]) -> bool:
        """
        判断该验证器是否能处理此预测。

        默认实现：检查 prediction["type"] == self.predictionType。
        子类可重写以添加更复杂的条件（如数据源可用性检查）。

        Args:
            prediction: 预测项字典

        Returns:
            bool: 是否可验证
        """
        return prediction.get("type") == self.predictionType


# =============================================================================
# 验证器注册表
# =============================================================================
class VerifierRegistry:
    """
    验证器注册表 — 按预测类型分发到对应验证器。

    使用示例：
        registry = VerifierRegistry()
        registry.register(CompanyVerifier())
        registry.register(SupplyVerifier())

        result = registry.verify(prediction)
    """

    def __init__(self):
        """初始化空注册表。"""
        self._verifiers: Dict[str, BaseVerifier] = {}

    def register(self, verifier: BaseVerifier) -> None:
        """
        注册验证器。

        Args:
            verifier: 验证器实例

        Raises:
            ValueError: 已注册同类型的验证器
        """
        ptype = verifier.predictionType
        if ptype in self._verifiers:
            logger.warning(
                "verifier_already_registered",
                predictionType=ptype,
                oldVerifier=type(self._verifiers[ptype]).__name__,
                newVerifier=type(verifier).__name__,
            )
        self._verifiers[ptype] = verifier
        logger.info(
            "verifier_registered",
            predictionType=ptype,
            verifier=type(verifier).__name__,
        )

    def unregister(self, predictionType: str) -> Optional[BaseVerifier]:
        """
        注销验证器。

        Args:
            predictionType: 预测类型

        Returns:
            被移除的验证器（未找到返回 None）
        """
        return self._verifiers.pop(predictionType, None)

    def get(self, predictionType: str) -> Optional[BaseVerifier]:
        """
        获取指定类型的验证器。

        Args:
            predictionType: 预测类型

        Returns:
            验证器实例（未注册返回 None）
        """
        return self._verifiers.get(predictionType)

    def has(self, predictionType: str) -> bool:
        """是否已注册指定类型的验证器。"""
        return predictionType in self._verifiers

    def listTypes(self) -> list:
        """列出所有已注册的预测类型。"""
        return list(self._verifiers.keys())

    def verify(self, prediction: Dict[str, Any]) -> Optional[VerificationResult]:
        """
        分发预测到对应验证器。

        Args:
            prediction: 预测项字典

        Returns:
            VerificationResult（无匹配验证器返回 None）
        """
        ptype = prediction.get("type")
        if not ptype:
            logger.warning("prediction_missing_type", predictionId=prediction.get("predictionId"))
            return None

        verifier = self._verifiers.get(ptype)
        if verifier is None:
            logger.info(
                "no_verifier_for_type",
                predictionType=ptype,
                predictionId=prediction.get("predictionId"),
            )
            return None

        if not verifier.canVerify(prediction):
            logger.info(
                "verifier_cannot_verify",
                predictionType=ptype,
                predictionId=prediction.get("predictionId"),
            )
            return None

        return verifier.verify(prediction)


# =============================================================================
# 全局注册表（单例）
# =============================================================================
_globalRegistry: Optional[VerifierRegistry] = None


def getGlobalRegistry() -> VerifierRegistry:
    """
    获取全局验证器注册表（懒加载单例）。

    Returns:
        VerifierRegistry: 全局注册表实例
    """
    global _globalRegistry
    if _globalRegistry is None:
        _globalRegistry = VerifierRegistry()
    return _globalRegistry
