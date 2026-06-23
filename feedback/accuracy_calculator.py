"""
Layer 5 准确度计算引擎（T11.6）。

职责：
  - 计算预测准确度（方向 / 幅度 / 时点 三维加权）
  - 提供可配置的权重和阈值
  - 识别错误类型（direction / magnitude_over / magnitude_under / timing_early / timing_late / none）
  - 根据准确度判定预测状态（verified / falsified）

权重默认值：
  - 方向准确度：0.5（最重要）
  - 幅度准确度：0.3
  - 时点准确度：0.2

状态判定阈值：
  - composite > 0.6 → verified
  - composite <= 0.6 → falsified

使用示例：
    from feedback.accuracy_calculator import AccuracyCalculator

    calculator = AccuracyCalculator()  # 使用默认权重
    result = calculator.calculate(prediction, actualOutcome)
    print(result.composite)  # 综合准确度
    print(result.errorType)  # 错误类型
    print(calculator.determineStatus(result.composite))  # verified / falsified

    # 自定义权重
    customCalculator = AccuracyCalculator(
        weightDirection=0.6,
        weightMagnitude=0.2,
        weightTiming=0.2,
    )
"""

import re
from dataclasses import asdict, dataclass
from typing import Any, Dict, Optional, Tuple

import structlog

logger = structlog.get_logger(__name__)


# =============================================================================
# 常量
# =============================================================================
# 默认权重（方向 0.5 + 幅度 0.3 + 时点 0.2 = 1.0）
DEFAULT_WEIGHT_DIRECTION = 0.5
DEFAULT_WEIGHT_MAGNITUDE = 0.3
DEFAULT_WEIGHT_TIMING = 0.2

# 默认准确度阈值
DEFAULT_ACCURACY_THRESHOLD = 0.6

# 时点准确度：每差 1 季度扣减的分值
TIMING_PENALTY_PER_QUARTER = 0.25

# 幅度准确度：偏离 100% 时归零
MAGNITUDE_DEVIATION_SCALE = 100.0

# 方向别名表（归一化用）
DIRECTION_ALIASES = {
    # 上升
    "up": "up",
    "positive": "up",
    "增长": "up",
    "上升": "up",
    "上涨": "up",
    "提高": "up",
    "transition": "transition",
    "切换": "transition",
    "转型": "transition",
    # 下降
    "down": "down",
    "negative": "down",
    "下降": "down",
    "下跌": "down",
    "减少": "down",
    "下滑": "down",
    # 持平
    "flat": "flat",
    "stable": "flat",
    "持平": "flat",
    "平稳": "flat",
    "不变": "flat",
    # 约束状态（供给验证器用）
    "shortage": "shortage",
    "紧缺": "shortage",
    "短缺": "shortage",
    "oversupply": "oversupply",
    "过剩": "oversupply",
    "供过于求": "oversupply",
    "balanced": "balanced",
    "平衡": "balanced",
}


# =============================================================================
# 数据类
# =============================================================================
@dataclass
class AccuracyResult:
    """
    准确度计算结果。

    Attributes:
        composite: 综合准确度（0-1，加权平均）
        direction: 方向准确度（0 或 1）
        magnitude: 幅度准确度（0-1）
        timing: 时点准确度（0-1）
        errorType: 错误类型（direction/magnitude_over/magnitude_under/timing_early/timing_late/none）
        directionMatch: 方向是否匹配
        magnitudeInRange: 实际幅度是否落在预测区间内
        timingDiffQuarters: 时点差异（季度数，None 表示无法计算）
        predictedDirection: 预测方向（归一化后）
        actualDirection: 实际方向（归一化后）
        predictedMagnitudeRange: 预测幅度区间 (low, high)
        actualMagnitude: 实际幅度
    """

    composite: float
    direction: float
    magnitude: float
    timing: float
    errorType: str
    directionMatch: bool
    magnitudeInRange: bool
    timingDiffQuarters: Optional[int]
    predictedDirection: Optional[str] = None
    actualDirection: Optional[str] = None
    predictedMagnitudeRange: Optional[Tuple[Optional[float], Optional[float]]] = None
    actualMagnitude: Optional[float] = None

    def toDict(self) -> Dict[str, Any]:
        """转换为字典（兼容 verify_predictions.py 的返回格式）。"""
        d = asdict(self)
        # 将 tuple 转为 list 以便 JSON 序列化
        if self.predictedMagnitudeRange is not None:
            d["predictedMagnitudeRange"] = list(self.predictedMagnitudeRange)
        return d


# =============================================================================
# 准确度计算器
# =============================================================================
class AccuracyCalculator:
    """
    准确度计算器 — 方向 / 幅度 / 时点 三维加权。

    权重可配置，默认：方向 0.5 + 幅度 0.3 + 时点 0.2。
    """

    def __init__(
        self,
        weightDirection: float = DEFAULT_WEIGHT_DIRECTION,
        weightMagnitude: float = DEFAULT_WEIGHT_MAGNITUDE,
        weightTiming: float = DEFAULT_WEIGHT_TIMING,
        threshold: float = DEFAULT_ACCURACY_THRESHOLD,
    ):
        """
        初始化准确度计算器。

        Args:
            weightDirection: 方向权重（默认 0.5）
            weightMagnitude: 幅度权重（默认 0.3）
            weightTiming: 时点权重（默认 0.2）
            threshold: verified/falsified 判定阈值（默认 0.6）

        Raises:
            ValueError: 权重不为正数或阈值不在 (0, 1) 区间
        """
        if weightDirection < 0 or weightMagnitude < 0 or weightTiming < 0:
            raise ValueError("权重不能为负数")
        if not 0 < threshold < 1:
            raise ValueError("阈值必须在 (0, 1) 区间内")

        self.weightDirection = weightDirection
        self.weightMagnitude = weightMagnitude
        self.weightTiming = weightTiming
        self.threshold = threshold

        # 权重总和归一化（允许权重和不等于 1.0）
        weightSum = weightDirection + weightMagnitude + weightTiming
        if weightSum <= 0:
            raise ValueError("权重总和必须大于 0")
        self._weightSum = weightSum

    # -------------------------------------------------------------------------
    # 主计算方法
    # -------------------------------------------------------------------------
    def calculate(
        self,
        prediction: Dict[str, Any],
        actualOutcome: Dict[str, Any],
    ) -> AccuracyResult:
        """
        计算预测准确度（方向 + 幅度 + 时点三维加权）。

        Args:
            prediction: 预测项（含 direction/prediction/predictedTiming）
            actualOutcome: 实际结果（含 direction/magnitude/timing）

        Returns:
            AccuracyResult: 准确度计算结果
        """
        # 1. 方向准确度
        predDirection = prediction.get("direction")
        actualDirection = actualOutcome.get("direction")
        directionAccuracy, directionMatch, predNormalized, actualNormalized = (
            self.calculateDirectionAccuracy(predDirection, actualDirection)
        )

        # 2. 幅度准确度
        predictedText = prediction.get("prediction", "")
        actualMagnitude = actualOutcome.get("magnitude")
        magnitudeAccuracy, magnitudeInRange, predRange = self.calculateMagnitudeAccuracy(
            predictedText, actualMagnitude
        )

        # 3. 时点准确度
        predictedTiming = prediction.get("predictedTiming")
        actualTiming = actualOutcome.get("timing")
        timingAccuracy, timingDiff = self.calculateTimingAccuracy(
            predictedTiming, actualTiming
        )

        # 综合准确度（归一化加权）
        composite = (
            directionAccuracy * self.weightDirection
            + magnitudeAccuracy * self.weightMagnitude
            + timingAccuracy * self.weightTiming
        ) / self._weightSum

        # 识别错误类型
        errorType = self.identifyErrorType(
            predDirection=predNormalized,
            actualDirection=actualNormalized,
            directionMatch=directionMatch,
            magnitudeAccuracy=magnitudeAccuracy,
            timingAccuracy=timingAccuracy,
            actualMagnitude=actualMagnitude,
            predRange=predRange,
            timingDiff=timingDiff,
        )

        return AccuracyResult(
            composite=round(composite, 4),
            direction=directionAccuracy,
            magnitude=round(magnitudeAccuracy, 4),
            timing=round(timingAccuracy, 4),
            errorType=errorType,
            directionMatch=directionMatch,
            magnitudeInRange=magnitudeInRange,
            timingDiffQuarters=timingDiff,
            predictedDirection=predNormalized,
            actualDirection=actualNormalized,
            predictedMagnitudeRange=predRange,
            actualMagnitude=actualMagnitude,
        )

    # -------------------------------------------------------------------------
    # 方向准确度
    # -------------------------------------------------------------------------
    def calculateDirectionAccuracy(
        self,
        predDirection: Optional[str],
        actualDirection: Optional[str],
    ) -> Tuple[float, bool, Optional[str], Optional[str]]:
        """
        计算方向准确度。

        方向归一化后比较：up/positive/增长 → up；down/negative/下降 → down 等。

        Args:
            predDirection: 预测方向
            actualDirection: 实际方向

        Returns:
            tuple: (准确度 0/1, 是否匹配, 归一化后的预测方向, 归一化后的实际方向)
        """
        predNormalized = self.normalizeDirection(predDirection)
        actualNormalized = self.normalizeDirection(actualDirection)

        if predNormalized is None or actualNormalized is None:
            return 0.0, False, predNormalized, actualNormalized

        if predNormalized == actualNormalized:
            return 1.0, True, predNormalized, actualNormalized

        return 0.0, False, predNormalized, actualNormalized

    # -------------------------------------------------------------------------
    # 幅度准确度
    # -------------------------------------------------------------------------
    def calculateMagnitudeAccuracy(
        self,
        predictedText: str,
        actualMagnitude: Optional[float],
    ) -> Tuple[float, bool, Tuple[Optional[float], Optional[float]]]:
        """
        计算幅度准确度。

        若实际值落在预测区间内 → 1.0；否则按偏离程度衰减。

        Args:
            predictedText: 预测文本（如 "营收增长 10%-15%"）
            actualMagnitude: 实际幅度（百分比数值，如 12.0）

        Returns:
            tuple: (准确度 0-1, 是否在区间内, 预测区间 (low, high))
        """
        predLow, predHigh = parseMagnitudeRange(predictedText)
        predRange = (predLow, predHigh)

        if actualMagnitude is None:
            return 0.5, False, predRange  # 无实际数据时给中性分

        if predLow is None or predHigh is None:
            return 0.5, False, predRange  # 无法解析预测区间时给中性分

        # 实际值在区间内 → 1.0
        if predLow <= actualMagnitude <= predHigh:
            return 1.0, True, predRange

        # 按偏离程度衰减
        deviation = min(abs(actualMagnitude - predLow), abs(actualMagnitude - predHigh))
        accuracy = max(0.0, 1.0 - deviation / MAGNITUDE_DEVIATION_SCALE)
        return accuracy, False, predRange

    # -------------------------------------------------------------------------
    # 时点准确度
    # -------------------------------------------------------------------------
    def calculateTimingAccuracy(
        self,
        predictedTiming: Optional[str],
        actualTiming: Optional[str],
    ) -> Tuple[float, Optional[int]]:
        """
        计算时点准确度。

        0 季度差 = 1.0，每差 1 季度扣 0.25。

        Args:
            predictedTiming: 预测时点（如 "2026 Q3"）
            actualTiming: 实际时点（如 "2026 Q4"）

        Returns:
            tuple: (准确度 0-1, 季度差异（None 表示无法计算）)
        """
        if not predictedTiming or not actualTiming:
            return 0.5, None  # 无时点信息时给中性分

        predQuarter = parseQuarter(predictedTiming)
        actualQuarter = parseQuarter(actualTiming)
        if predQuarter is None or actualQuarter is None:
            return 0.5, None

        quarterDiff = abs(predQuarter - actualQuarter)
        accuracy = max(0.0, 1.0 - quarterDiff * TIMING_PENALTY_PER_QUARTER)
        return accuracy, quarterDiff

    # -------------------------------------------------------------------------
    # 错误类型识别
    # -------------------------------------------------------------------------
    def identifyErrorType(
        self,
        predDirection: Optional[str],
        actualDirection: Optional[str],
        directionMatch: bool,
        magnitudeAccuracy: float,
        timingAccuracy: float,
        actualMagnitude: Optional[float] = None,
        predRange: Optional[Tuple[Optional[float], Optional[float]]] = None,
        timingDiff: Optional[int] = None,
    ) -> str:
        """
        识别错误类型。

        优先级：方向错误 > 幅度错误 > 时点错误 > 无错误

        Args:
            predDirection: 预测方向（归一化后）
            actualDirection: 实际方向（归一化后）
            directionMatch: 方向是否匹配
            magnitudeAccuracy: 幅度准确度
            timingAccuracy: 时点准确度
            actualMagnitude: 实际幅度（用于判断 over/under）
            predRange: 预测幅度区间（用于判断 over/under）
            timingDiff: 时点差异（用于判断 early/late）

        Returns:
            str: 错误类型（direction/magnitude_over/magnitude_under/timing_early/timing_late/none）
        """
        # 方向错误（最高优先级）
        if predDirection and actualDirection and not directionMatch:
            return "direction"

        # 幅度错误
        if magnitudeAccuracy < 0.5:
            # 判断 over（实际值高于预测上限）还是 under（低于下限）
            if (
                actualMagnitude is not None
                and predRange is not None
                and predRange[1] is not None
                and actualMagnitude > predRange[1]
            ):
                return "magnitude_over"
            if (
                actualMagnitude is not None
                and predRange is not None
                and predRange[0] is not None
                and actualMagnitude < predRange[0]
            ):
                return "magnitude_under"
            # 无法判断 over/under 时按准确度阈值
            return "magnitude_over" if magnitudeAccuracy < 0.3 else "magnitude_under"

        # 时点错误
        if timingAccuracy < 0.5:
            # 判断 early（实际早于预测）还是 late（实际晚于预测）
            # 注意：timingDiff 为绝对值，无法判断实际方向
            # 启发式：准确度 < 0.3 视为严重偏差（timing_early），0.3-0.5 视为轻微偏差（timing_late）
            if timingDiff is not None and timingDiff > 0:
                return "timing_early" if timingAccuracy < 0.3 else "timing_late"
            return "timing_early" if timingAccuracy < 0.3 else "timing_late"

        return "none"

    # -------------------------------------------------------------------------
    # 状态判定
    # -------------------------------------------------------------------------
    def determineStatus(self, compositeAccuracy: float) -> str:
        """
        根据综合准确度判定预测状态。

        Args:
            compositeAccuracy: 综合准确度

        Returns:
            str: "verified"（> 阈值）或 "falsified"（<= 阈值）
        """
        return "verified" if compositeAccuracy > self.threshold else "falsified"

    # -------------------------------------------------------------------------
    # 方向归一化
    # -------------------------------------------------------------------------
    def normalizeDirection(self, direction: Optional[str]) -> Optional[str]:
        """
        归一化方向词。

        up/positive/增长 → up
        down/negative/下降 → down
        flat/stable/持平 → flat

        Args:
            direction: 方向词

        Returns:
            str: 归一化后的方向词，None 表示输入为空
        """
        if not direction:
            return None
        return DIRECTION_ALIASES.get(direction, direction)


# =============================================================================
# 解析辅助函数
# =============================================================================
def parseMagnitudeRange(text: str) -> Tuple[Optional[float], Optional[float]]:
    """
    从预测文本解析幅度区间。

    支持格式：
      - "增长 10%-15%" → (10.0, 15.0)
      - "+10% to +15%" → (10.0, 15.0)
      - "下降 5%-10%" → (-10.0, -5.0)（下降/减少 转为负数）
      - "10%" → (10.0, 10.0)

    Args:
        text: 预测文本

    Returns:
        tuple: (low, high) 或 (None, None)
    """
    if not text:
        return None, None

    # 检测是否为下降/减少（转为负数）
    isNegative = bool(re.search(r"下降|减少|下滑|降低|跌", text))

    # 匹配 "X%-Y%" 或 "X% to Y%"（支持 + 号前缀）
    rangeMatch = re.search(
        r"([+-]?\d+(?:\.\d+)?)\s*%?\s*(?:[-~到至]|to)\s*([+-]?\d+(?:\.\d+)?)\s*%",
        text,
        re.IGNORECASE,
    )
    if rangeMatch:
        low = float(rangeMatch.group(1))
        high = float(rangeMatch.group(2))
        if isNegative:
            low, high = -abs(low), -abs(high)
        return min(low, high), max(low, high)

    # 匹配单个 "X%"
    singleMatch = re.search(r"([+-]?\d+(?:\.\d+)?)\s*%", text)
    if singleMatch:
        val = float(singleMatch.group(1))
        if isNegative:
            val = -abs(val)
        return val, val

    return None, None


def parseQuarter(timing: str) -> Optional[int]:
    """
    将时点字符串解析为季度序号。

    支持格式：
      - "2026 Q3" / "2026Q3" / "2026 q3"
      - "2026-07"（月份转季度）

    Args:
        timing: 时点字符串

    Returns:
        int: 季度序号（如 2026*4+3=8107），解析失败返回 None
    """
    if not timing:
        return None

    # 匹配 "YYYY Q[1-4]"
    qMatch = re.search(r"(\d{4})\s*[Qq]([1-4])", timing)
    if qMatch:
        year = int(qMatch.group(1))
        quarter = int(qMatch.group(2))
        return year * 4 + quarter

    # 匹配 "YYYY-MM"
    mMatch = re.search(r"(\d{4})-(\d{1,2})", timing)
    if mMatch:
        year = int(mMatch.group(1))
        month = int(mMatch.group(2))
        quarter = (month - 1) // 3 + 1
        return year * 4 + quarter

    return None


# =============================================================================
# 模块级便捷函数（向后兼容 verify_predictions.py）
# =============================================================================
# 全局默认计算器实例（懒加载）
_defaultCalculator: Optional[AccuracyCalculator] = None


def getDefaultCalculator() -> AccuracyCalculator:
    """获取全局默认计算器实例（懒加载）。"""
    global _defaultCalculator
    if _defaultCalculator is None:
        _defaultCalculator = AccuracyCalculator()
    return _defaultCalculator


def calculateAccuracy(
    prediction: Dict[str, Any],
    actualOutcome: Dict[str, Any],
) -> Dict[str, Any]:
    """
    计算预测准确度（模块级便捷函数，向后兼容 verify_predictions.py）。

    权重：方向 0.5 + 幅度 0.3 + 时点 0.2

    Args:
        prediction: 预测项（含 direction/prediction/predictedTiming）
        actualOutcome: 实际结果（含 direction/magnitude/timing）

    Returns:
        dict: {
            "composite": 综合准确度 0-1,
            "direction": 方向准确度 0 或 1,
            "magnitude": 幅度准确度 0-1,
            "timing": 时点准确度 0-1,
            "errorType": 错误类型
        }
    """
    calculator = getDefaultCalculator()
    result = calculator.calculate(prediction, actualOutcome)
    return {
        "composite": result.composite,
        "direction": result.direction,
        "magnitude": result.magnitude,
        "timing": result.timing,
        "errorType": result.errorType,
    }


def calculateMagnitudeAccuracy(predictedText: str, actualMagnitude: Optional[float]) -> float:
    """
    计算幅度准确度（模块级便捷函数，向后兼容 verify_predictions.py）。

    Args:
        predictedText: 预测文本
        actualMagnitude: 实际幅度

    Returns:
        float: 准确度 0-1
    """
    calculator = getDefaultCalculator()
    accuracy, _, _ = calculator.calculateMagnitudeAccuracy(predictedText, actualMagnitude)
    return accuracy


def calculateTimingAccuracy(
    predictedTiming: Optional[str],
    actualTiming: Optional[str],
) -> float:
    """
    计算时点准确度（模块级便捷函数，向后兼容 verify_predictions.py）。

    Args:
        predictedTiming: 预测时点
        actualTiming: 实际时点

    Returns:
        float: 准确度 0-1
    """
    calculator = getDefaultCalculator()
    accuracy, _ = calculator.calculateTimingAccuracy(predictedTiming, actualTiming)
    return accuracy


def identifyErrorType(
    predDirection: Optional[str],
    actualDirection: Optional[str],
    magnitudeAccuracy: float,
    timingAccuracy: float,
) -> str:
    """
    识别错误类型（模块级便捷函数，向后兼容 verify_predictions.py）。

    Args:
        predDirection: 预测方向
        actualDirection: 实际方向
        magnitudeAccuracy: 幅度准确度
        timingAccuracy: 时点准确度

    Returns:
        str: 错误类型
    """
    calculator = getDefaultCalculator()
    # 归一化方向
    predNormalized = calculator.normalizeDirection(predDirection)
    actualNormalized = calculator.normalizeDirection(actualDirection)
    directionMatch = predNormalized is not None and actualNormalized is not None and predNormalized == actualNormalized
    return calculator.identifyErrorType(
        predDirection=predNormalized,
        actualDirection=actualNormalized,
        directionMatch=directionMatch,
        magnitudeAccuracy=magnitudeAccuracy,
        timingAccuracy=timingAccuracy,
    )


def determineStatus(compositeAccuracy: float) -> str:
    """
    根据综合准确度判定预测状态（模块级便捷函数）。

    Args:
        compositeAccuracy: 综合准确度

    Returns:
        str: "verified" 或 "falsified"
    """
    return getDefaultCalculator().determineStatus(compositeAccuracy)
