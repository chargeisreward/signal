"""
Layer 5 准确度计算引擎 — T11.6 测试。

覆盖：
  - TestAccuracyResult: AccuracyResult 数据类
  - TestAccuracyCalculator: 计算器主流程（方向/幅度/时点/综合/错误类型/状态判定）
  - TestDirectionNormalization: 方向归一化
  - TestMagnitudeAccuracy: 幅度准确度计算
  - TestTimingAccuracy: 时点准确度计算
  - TestErrorTypeIdentification: 错误类型识别
  - TestParseHelpers: 解析辅助函数（parseMagnitudeRange / parseQuarter）
  - TestModuleLevelFunctions: 模块级便捷函数
  - TestCustomWeights: 自定义权重配置
  - TestConstants: 常量配置
"""

from typing import Any, Dict, Optional

import pytest

from feedback.accuracy_calculator import (
    DEFAULT_ACCURACY_THRESHOLD,
    DEFAULT_WEIGHT_DIRECTION,
    DEFAULT_WEIGHT_MAGNITUDE,
    DEFAULT_WEIGHT_TIMING,
    DIRECTION_ALIASES,
    MAGNITUDE_DEVIATION_SCALE,
    TIMING_PENALTY_PER_QUARTER,
    AccuracyCalculator,
    AccuracyResult,
    calculateAccuracy,
    calculateMagnitudeAccuracy,
    calculateTimingAccuracy,
    determineStatus,
    getDefaultCalculator,
    identifyErrorType,
    parseMagnitudeRange,
    parseQuarter,
)


# =============================================================================
# 辅助函数
# =============================================================================
def makePrediction(
    direction: str = "up",
    prediction: str = "营收增长 10%-15%",
    predictedTiming: str = "2026 Q3",
) -> Dict[str, Any]:
    """创建测试预测项。"""
    return {
        "direction": direction,
        "prediction": prediction,
        "predictedTiming": predictedTiming,
    }


def makeActualOutcome(
    direction: str = "up",
    magnitude: Optional[float] = 12.0,
    timing: str = "2026 Q3",
) -> Dict[str, Any]:
    """创建测试实际结果。"""
    return {
        "direction": direction,
        "magnitude": magnitude,
        "timing": timing,
    }


# =============================================================================
# 测试 1：AccuracyResult 数据类
# =============================================================================
class TestAccuracyResult:
    """测试 AccuracyResult 数据类。"""

    def test_create(self):
        """测试创建结果。"""
        result = AccuracyResult(
            composite=0.85,
            direction=1.0,
            magnitude=0.8,
            timing=0.75,
            errorType="none",
            directionMatch=True,
            magnitudeInRange=False,
            timingDiffQuarters=1,
        )
        assert result.composite == 0.85
        assert result.direction == 1.0
        assert result.errorType == "none"
        assert result.directionMatch is True

    def test_defaults(self):
        """测试默认值。"""
        result = AccuracyResult(
            composite=0.5,
            direction=0.5,
            magnitude=0.5,
            timing=0.5,
            errorType="none",
            directionMatch=False,
            magnitudeInRange=False,
            timingDiffQuarters=None,
        )
        assert result.predictedDirection is None
        assert result.actualDirection is None
        assert result.predictedMagnitudeRange is None
        assert result.actualMagnitude is None

    def test_toDict(self):
        """测试转字典。"""
        result = AccuracyResult(
            composite=0.85,
            direction=1.0,
            magnitude=0.8,
            timing=0.75,
            errorType="none",
            directionMatch=True,
            magnitudeInRange=True,
            timingDiffQuarters=0,
            predictedMagnitudeRange=(10.0, 15.0),
        )
        d = result.toDict()
        assert d["composite"] == 0.85
        assert d["direction"] == 1.0
        assert d["predictedMagnitudeRange"] == [10.0, 15.0]


# =============================================================================
# 测试 2：AccuracyCalculator 计算器
# =============================================================================
class TestAccuracyCalculator:
    """测试准确度计算器。"""

    def setup_method(self):
        """每个测试前创建计算器。"""
        self.calculator = AccuracyCalculator()

    def test_calculate_perfectMatch(self):
        """测试完美匹配。"""
        result = self.calculator.calculate(
            makePrediction(),
            makeActualOutcome(magnitude=12.0, timing="2026 Q3"),
        )
        assert result.composite == 1.0
        assert result.direction == 1.0
        assert result.magnitude == 1.0
        assert result.timing == 1.0
        assert result.errorType == "none"
        assert result.directionMatch is True
        assert result.magnitudeInRange is True
        assert result.timingDiffQuarters == 0

    def test_calculate_directionMismatch(self):
        """测试方向错误。"""
        result = self.calculator.calculate(
            makePrediction(direction="up"),
            makeActualOutcome(direction="down", magnitude=12.0, timing="2026 Q3"),
        )
        assert result.direction == 0.0
        assert result.directionMatch is False
        assert result.errorType == "direction"
        # 0*0.5 + 1*0.3 + 1*0.2 = 0.5
        assert result.composite == 0.5

    def test_calculate_magnitudeOutOfRange(self):
        """测试幅度超出区间。"""
        result = self.calculator.calculate(
            makePrediction(),
            makeActualOutcome(magnitude=25.0, timing="2026 Q3"),
        )
        assert result.direction == 1.0
        assert result.magnitude < 1.0
        assert result.magnitudeInRange is False
        assert result.composite < 1.0

    def test_calculate_timingOffByOneQuarter(self):
        """测试时点差一个季度。"""
        result = self.calculator.calculate(
            makePrediction(predictedTiming="2026 Q3"),
            makeActualOutcome(magnitude=12.0, timing="2026 Q4"),
        )
        assert result.timing == 0.75  # 1 - 1*0.25
        assert result.timingDiffQuarters == 1
        # 1*0.5 + 1*0.3 + 0.75*0.2 = 0.95
        assert result.composite == 0.95

    def test_calculate_timingOffByTwoQuarters(self):
        """测试时点差两个季度。"""
        result = self.calculator.calculate(
            makePrediction(predictedTiming="2026 Q3"),
            makeActualOutcome(magnitude=12.0, timing="2027 Q1"),
        )
        assert result.timing == 0.5  # 1 - 2*0.25
        assert result.timingDiffQuarters == 2

    def test_calculate_noActualMagnitude(self):
        """测试无实际幅度。"""
        result = self.calculator.calculate(
            makePrediction(),
            makeActualOutcome(magnitude=None, timing="2026 Q3"),
        )
        assert result.magnitude == 0.5  # 中性分
        assert result.magnitudeInRange is False

    def test_calculate_noTiming(self):
        """测试无时点信息。"""
        result = self.calculator.calculate(
            makePrediction(predictedTiming=""),
            makeActualOutcome(magnitude=12.0, timing=""),
        )
        assert result.timing == 0.5  # 中性分
        assert result.timingDiffQuarters is None

    def test_calculate_resultFields(self):
        """测试结果字段完整性。"""
        result = self.calculator.calculate(
            makePrediction(direction="up", prediction="增长 10%-15%"),
            makeActualOutcome(direction="up", magnitude=12.0, timing="2026 Q3"),
        )
        assert result.predictedDirection == "up"
        assert result.actualDirection == "up"
        assert result.predictedMagnitudeRange == (10.0, 15.0)
        assert result.actualMagnitude == 12.0

    def test_determineStatus_verified(self):
        """测试状态判定 - verified。"""
        assert self.calculator.determineStatus(0.7) == "verified"
        assert self.calculator.determineStatus(0.61) == "verified"
        assert self.calculator.determineStatus(1.0) == "verified"

    def test_determineStatus_falsified(self):
        """测试状态判定 - falsified。"""
        assert self.calculator.determineStatus(0.6) == "falsified"
        assert self.calculator.determineStatus(0.5) == "falsified"
        assert self.calculator.determineStatus(0.0) == "falsified"


# =============================================================================
# 测试 3：方向归一化
# =============================================================================
class TestDirectionNormalization:
    """测试方向归一化。"""

    def setup_method(self):
        """每个测试前创建计算器。"""
        self.calculator = AccuracyCalculator()

    def test_normalize_up(self):
        """测试 up 方向归一化。"""
        assert self.calculator.normalizeDirection("up") == "up"
        assert self.calculator.normalizeDirection("positive") == "up"
        assert self.calculator.normalizeDirection("增长") == "up"
        assert self.calculator.normalizeDirection("上升") == "up"

    def test_normalize_down(self):
        """测试 down 方向归一化。"""
        assert self.calculator.normalizeDirection("down") == "down"
        assert self.calculator.normalizeDirection("negative") == "down"
        assert self.calculator.normalizeDirection("下降") == "down"
        assert self.calculator.normalizeDirection("下跌") == "down"

    def test_normalize_flat(self):
        """测试 flat 方向归一化。"""
        assert self.calculator.normalizeDirection("flat") == "flat"
        assert self.calculator.normalizeDirection("stable") == "flat"
        assert self.calculator.normalizeDirection("持平") == "flat"

    def test_normalize_transition(self):
        """测试 transition 方向归一化。"""
        assert self.calculator.normalizeDirection("transition") == "transition"
        assert self.calculator.normalizeDirection("切换") == "transition"

    def test_normalize_shortage(self):
        """测试 shortage 方向归一化。"""
        assert self.calculator.normalizeDirection("shortage") == "shortage"
        assert self.calculator.normalizeDirection("紧缺") == "shortage"

    def test_normalize_none(self):
        """测试空值。"""
        assert self.calculator.normalizeDirection(None) is None
        assert self.calculator.normalizeDirection("") is None

    def test_normalize_unknown(self):
        """测试未知方向（原样返回）。"""
        assert self.calculator.normalizeDirection("unknown") == "unknown"

    def test_directionAccuracy_withAliases(self):
        """测试方向别名匹配。"""
        # up vs positive → 都归一化为 up → 匹配
        accuracy, match, _, _ = self.calculator.calculateDirectionAccuracy("up", "positive")
        assert accuracy == 1.0
        assert match is True

        # 增长 vs up → 都归一化为 up → 匹配
        accuracy, match, _, _ = self.calculator.calculateDirectionAccuracy("增长", "up")
        assert accuracy == 1.0
        assert match is True

        # 下降 vs down → 都归一化为 down → 匹配
        accuracy, match, _, _ = self.calculator.calculateDirectionAccuracy("下降", "down")
        assert accuracy == 1.0
        assert match is True


# =============================================================================
# 测试 4：幅度准确度
# =============================================================================
class TestMagnitudeAccuracy:
    """测试幅度准确度计算。"""

    def setup_method(self):
        """每个测试前创建计算器。"""
        self.calculator = AccuracyCalculator()

    def test_inRange(self):
        """测试实际值在区间内。"""
        accuracy, inRange, _ = self.calculator.calculateMagnitudeAccuracy(
            "增长 10%-15%", 12.0
        )
        assert accuracy == 1.0
        assert inRange is True

    def test_atBoundary(self):
        """测试实际值在边界上。"""
        accuracy, inRange, _ = self.calculator.calculateMagnitudeAccuracy(
            "增长 10%-15%", 10.0
        )
        assert accuracy == 1.0
        assert inRange is True

        accuracy, inRange, _ = self.calculator.calculateMagnitudeAccuracy(
            "增长 10%-15%", 15.0
        )
        assert accuracy == 1.0
        assert inRange is True

    def test_outOfRange(self):
        """测试实际值超出区间。"""
        accuracy, inRange, _ = self.calculator.calculateMagnitudeAccuracy(
            "增长 10%-15%", 25.0
        )
        assert accuracy < 1.0
        assert inRange is False

    def test_noActualMagnitude(self):
        """测试无实际幅度。"""
        accuracy, inRange, _ = self.calculator.calculateMagnitudeAccuracy(
            "增长 10%-15%", None
        )
        assert accuracy == 0.5
        assert inRange is False

    def test_unparseablePrediction(self):
        """测试无法解析的预测文本。"""
        accuracy, inRange, _ = self.calculator.calculateMagnitudeAccuracy(
            "无百分比数据", 12.0
        )
        assert accuracy == 0.5
        assert inRange is False

    def test_negativeRange(self):
        """测试负数区间（下降）。"""
        accuracy, inRange, _ = self.calculator.calculateMagnitudeAccuracy(
            "下降 5%-10%", -7.0
        )
        assert accuracy == 1.0
        assert inRange is True

    def test_predRangeReturned(self):
        """测试返回预测区间。"""
        _, _, predRange = self.calculator.calculateMagnitudeAccuracy(
            "增长 10%-15%", 12.0
        )
        assert predRange == (10.0, 15.0)


# =============================================================================
# 测试 5：时点准确度
# =============================================================================
class TestTimingAccuracy:
    """测试时点准确度计算。"""

    def setup_method(self):
        """每个测试前创建计算器。"""
        self.calculator = AccuracyCalculator()

    def test_sameQuarter(self):
        """测试同一季度。"""
        accuracy, diff = self.calculator.calculateTimingAccuracy(
            "2026 Q3", "2026 Q3"
        )
        assert accuracy == 1.0
        assert diff == 0

    def test_offByOneQuarter(self):
        """测试差一个季度。"""
        accuracy, diff = self.calculator.calculateTimingAccuracy(
            "2026 Q3", "2026 Q4"
        )
        assert accuracy == 0.75
        assert diff == 1

    def test_offByTwoQuarters(self):
        """测试差两个季度。"""
        accuracy, diff = self.calculator.calculateTimingAccuracy(
            "2026 Q3", "2027 Q1"
        )
        assert accuracy == 0.5
        assert diff == 2

    def test_offByFourQuarters(self):
        """测试差四个季度（一年）。"""
        accuracy, diff = self.calculator.calculateTimingAccuracy(
            "2026 Q3", "2027 Q3"
        )
        assert accuracy == 0.0
        assert diff == 4

    def test_noTiming(self):
        """测试无时点信息。"""
        accuracy, diff = self.calculator.calculateTimingAccuracy(None, "2026 Q3")
        assert accuracy == 0.5
        assert diff is None

        accuracy, diff = self.calculator.calculateTimingAccuracy("2026 Q3", None)
        assert accuracy == 0.5
        assert diff is None

    def test_monthFormat(self):
        """测试月份格式。"""
        accuracy, diff = self.calculator.calculateTimingAccuracy(
            "2026-07", "2026-09"  # Q3 vs Q3
        )
        assert accuracy == 1.0
        assert diff == 0

    def test_unparseable(self):
        """测试无法解析的时点。"""
        accuracy, diff = self.calculator.calculateTimingAccuracy(
            "invalid", "2026 Q3"
        )
        assert accuracy == 0.5
        assert diff is None


# =============================================================================
# 测试 6：错误类型识别
# =============================================================================
class TestErrorTypeIdentification:
    """测试错误类型识别。"""

    def setup_method(self):
        """每个测试前创建计算器。"""
        self.calculator = AccuracyCalculator()

    def test_direction(self):
        """测试方向错误。"""
        result = self.calculator.identifyErrorType(
            predDirection="up",
            actualDirection="down",
            directionMatch=False,
            magnitudeAccuracy=1.0,
            timingAccuracy=1.0,
        )
        assert result == "direction"

    def test_none(self):
        """测试无错误。"""
        result = self.calculator.identifyErrorType(
            predDirection="up",
            actualDirection="up",
            directionMatch=True,
            magnitudeAccuracy=1.0,
            timingAccuracy=1.0,
        )
        assert result == "none"

    def test_magnitude_over_withRange(self):
        """测试幅度过高（有区间信息）。"""
        result = self.calculator.identifyErrorType(
            predDirection="up",
            actualDirection="up",
            directionMatch=True,
            magnitudeAccuracy=0.4,
            timingAccuracy=1.0,
            actualMagnitude=25.0,
            predRange=(10.0, 15.0),
        )
        assert result == "magnitude_over"

    def test_magnitude_under_withRange(self):
        """测试幅度过低（有区间信息）。"""
        result = self.calculator.identifyErrorType(
            predDirection="up",
            actualDirection="up",
            directionMatch=True,
            magnitudeAccuracy=0.4,
            timingAccuracy=1.0,
            actualMagnitude=5.0,
            predRange=(10.0, 15.0),
        )
        assert result == "magnitude_under"

    def test_magnitude_over_noRange(self):
        """测试幅度过高（无区间信息，按准确度判断）。"""
        result = self.calculator.identifyErrorType(
            predDirection="up",
            actualDirection="up",
            directionMatch=True,
            magnitudeAccuracy=0.2,  # < 0.3
            timingAccuracy=1.0,
        )
        assert result == "magnitude_over"

    def test_magnitude_under_noRange(self):
        """测试幅度过低（无区间信息，按准确度判断）。"""
        result = self.calculator.identifyErrorType(
            predDirection="up",
            actualDirection="up",
            directionMatch=True,
            magnitudeAccuracy=0.4,  # 0.3-0.5
            timingAccuracy=1.0,
        )
        assert result == "magnitude_under"

    def test_timing_early(self):
        """测试时点严重偏差。"""
        result = self.calculator.identifyErrorType(
            predDirection="up",
            actualDirection="up",
            directionMatch=True,
            magnitudeAccuracy=1.0,
            timingAccuracy=0.2,  # < 0.3
            timingDiff=3,
        )
        assert result == "timing_early"

    def test_timing_late(self):
        """测试时点轻微偏差。"""
        result = self.calculator.identifyErrorType(
            predDirection="up",
            actualDirection="up",
            directionMatch=True,
            magnitudeAccuracy=1.0,
            timingAccuracy=0.4,  # 0.3-0.5
            timingDiff=2,
        )
        assert result == "timing_late"

    def test_priority_directionOverMagnitude(self):
        """测试优先级：方向 > 幅度。"""
        result = self.calculator.identifyErrorType(
            predDirection="up",
            actualDirection="down",
            directionMatch=False,
            magnitudeAccuracy=0.2,  # 幅度也错
            timingAccuracy=1.0,
        )
        assert result == "direction"  # 方向优先

    def test_priority_magnitudeOverTiming(self):
        """测试优先级：幅度 > 时点。"""
        result = self.calculator.identifyErrorType(
            predDirection="up",
            actualDirection="up",
            directionMatch=True,
            magnitudeAccuracy=0.2,  # 幅度错
            timingAccuracy=0.2,  # 时点也错
        )
        assert result == "magnitude_over"  # 幅度优先


# =============================================================================
# 测试 7：解析辅助函数
# =============================================================================
class TestParseHelpers:
    """测试解析辅助函数。"""

    def test_parseMagnitudeRange_range(self):
        """测试解析幅度区间。"""
        assert parseMagnitudeRange("营收增长 10%-15%") == (10.0, 15.0)

    def test_parseMagnitudeRange_toKeyword(self):
        """测试 to 关键字。"""
        assert parseMagnitudeRange("+10% to +15%") == (10.0, 15.0)

    def test_parseMagnitudeRange_single(self):
        """测试单个百分比。"""
        assert parseMagnitudeRange("增长 12%") == (12.0, 12.0)

    def test_parseMagnitudeRange_negative(self):
        """测试负数区间。"""
        assert parseMagnitudeRange("下降 5%-10%") == (-10.0, -5.0)

    def test_parseMagnitudeRange_noMatch(self):
        """测试无匹配。"""
        low, high = parseMagnitudeRange("无百分比数据")
        assert low is None
        assert high is None

    def test_parseMagnitudeRange_empty(self):
        """测试空字符串。"""
        assert parseMagnitudeRange("") == (None, None)

    def test_parseQuarter_standard(self):
        """测试标准季度格式。"""
        assert parseQuarter("2026 Q3") == 2026 * 4 + 3
        assert parseQuarter("2026Q3") == 2026 * 4 + 3
        assert parseQuarter("2026 q3") == 2026 * 4 + 3

    def test_parseQuarter_monthFormat(self):
        """测试月份格式。"""
        assert parseQuarter("2026-07") == 2026 * 4 + 3  # Q3
        assert parseQuarter("2026-01") == 2026 * 4 + 1  # Q1
        assert parseQuarter("2026-12") == 2026 * 4 + 4  # Q4

    def test_parseQuarter_invalid(self):
        """测试无效格式。"""
        assert parseQuarter("invalid") is None
        assert parseQuarter("") is None
        assert parseQuarter(None) is None


# =============================================================================
# 测试 8：模块级便捷函数
# =============================================================================
class TestModuleLevelFunctions:
    """测试模块级便捷函数。"""

    def test_calculateAccuracy(self):
        """测试模块级 calculateAccuracy。"""
        result = calculateAccuracy(makePrediction(), makeActualOutcome())
        assert result["composite"] == 1.0
        assert result["direction"] == 1.0
        assert result["magnitude"] == 1.0
        assert result["timing"] == 1.0
        assert result["errorType"] == "none"

    def test_calculateAccuracy_directionMismatch(self):
        """测试模块级 calculateAccuracy 方向错误。"""
        result = calculateAccuracy(
            makePrediction(direction="up"),
            makeActualOutcome(direction="down"),
        )
        assert result["direction"] == 0.0
        assert result["errorType"] == "direction"

    def test_calculateMagnitudeAccuracy(self):
        """测试模块级 calculateMagnitudeAccuracy。"""
        assert calculateMagnitudeAccuracy("增长 10%-15%", 12.0) == 1.0
        assert calculateMagnitudeAccuracy("增长 10%-15%", 25.0) < 1.0
        assert calculateMagnitudeAccuracy("增长 10%-15%", None) == 0.5

    def test_calculateTimingAccuracy(self):
        """测试模块级 calculateTimingAccuracy。"""
        assert calculateTimingAccuracy("2026 Q3", "2026 Q3") == 1.0
        assert calculateTimingAccuracy("2026 Q3", "2026 Q4") == 0.75
        assert calculateTimingAccuracy("2026 Q3", None) == 0.5

    def test_identifyErrorType(self):
        """测试模块级 identifyErrorType。"""
        assert identifyErrorType("up", "down", 1.0, 1.0) == "direction"
        assert identifyErrorType("up", "up", 1.0, 1.0) == "none"
        assert identifyErrorType("up", "up", 0.4, 1.0) == "magnitude_under"
        assert identifyErrorType("up", "up", 0.2, 1.0) == "magnitude_over"
        assert identifyErrorType("up", "up", 1.0, 0.4) == "timing_late"
        assert identifyErrorType("up", "up", 1.0, 0.2) == "timing_early"

    def test_determineStatus(self):
        """测试模块级 determineStatus。"""
        assert determineStatus(0.7) == "verified"
        assert determineStatus(0.6) == "falsified"
        assert determineStatus(0.5) == "falsified"

    def test_getDefaultCalculator(self):
        """测试获取默认计算器。"""
        calc1 = getDefaultCalculator()
        calc2 = getDefaultCalculator()
        assert calc1 is calc2  # 单例
        assert isinstance(calc1, AccuracyCalculator)


# =============================================================================
# 测试 9：自定义权重
# =============================================================================
class TestCustomWeights:
    """测试自定义权重配置。"""

    def test_customWeights(self):
        """测试自定义权重。"""
        calculator = AccuracyCalculator(
            weightDirection=0.6,
            weightMagnitude=0.2,
            weightTiming=0.2,
        )
        # 方向错 → 0*0.6 + 1*0.2 + 1*0.2 = 0.4
        result = calculator.calculate(
            makePrediction(direction="up"),
            makeActualOutcome(direction="down", magnitude=12.0, timing="2026 Q3"),
        )
        assert result.composite == 0.4

    def test_customThreshold(self):
        """测试自定义阈值。"""
        calculator = AccuracyCalculator(threshold=0.8)
        assert calculator.determineStatus(0.7) == "falsified"
        assert calculator.determineStatus(0.85) == "verified"

    def test_nonNormalizedWeights(self):
        """测试非归一化权重（权重和不为 1）。"""
        calculator = AccuracyCalculator(
            weightDirection=2.0,
            weightMagnitude=1.0,
            weightTiming=1.0,
        )
        # 完美匹配 → (1*2 + 1*1 + 1*1) / 4 = 1.0
        result = calculator.calculate(makePrediction(), makeActualOutcome())
        assert result.composite == 1.0

    def test_negativeWeight_raises(self):
        """测试负权重报错。"""
        with pytest.raises(ValueError):
            AccuracyCalculator(weightDirection=-0.1)

    def test_invalidThreshold_raises(self):
        """测试无效阈值报错。"""
        with pytest.raises(ValueError):
            AccuracyCalculator(threshold=0.0)
        with pytest.raises(ValueError):
            AccuracyCalculator(threshold=1.0)
        with pytest.raises(ValueError):
            AccuracyCalculator(threshold=1.5)

    def test_zeroWeightSum_raises(self):
        """测试权重和为零报错。"""
        with pytest.raises(ValueError):
            AccuracyCalculator(
                weightDirection=0,
                weightMagnitude=0,
                weightTiming=0,
            )


# =============================================================================
# 测试 10：常量验证
# =============================================================================
class TestConstants:
    """测试常量配置。"""

    def test_defaultWeights(self):
        """测试默认权重。"""
        assert DEFAULT_WEIGHT_DIRECTION == 0.5
        assert DEFAULT_WEIGHT_MAGNITUDE == 0.3
        assert DEFAULT_WEIGHT_TIMING == 0.2

    def test_defaultWeightsSumToOne(self):
        """测试默认权重和为 1。"""
        assert DEFAULT_WEIGHT_DIRECTION + DEFAULT_WEIGHT_MAGNITUDE + DEFAULT_WEIGHT_TIMING == 1.0

    def test_defaultThreshold(self):
        """测试默认阈值。"""
        assert DEFAULT_ACCURACY_THRESHOLD == 0.6

    def test_timingPenalty(self):
        """测试时点惩罚常量。"""
        assert TIMING_PENALTY_PER_QUARTER == 0.25

    def test_magnitudeDeviationScale(self):
        """测试幅度偏离尺度常量。"""
        assert MAGNITUDE_DEVIATION_SCALE == 100.0

    def test_directionAliases_hasAllDirections(self):
        """测试方向别名表包含所有方向。"""
        assert "up" in DIRECTION_ALIASES
        assert "positive" in DIRECTION_ALIASES
        assert "增长" in DIRECTION_ALIASES
        assert "down" in DIRECTION_ALIASES
        assert "下降" in DIRECTION_ALIASES
        assert "flat" in DIRECTION_ALIASES
        assert "持平" in DIRECTION_ALIASES
        assert "transition" in DIRECTION_ALIASES
        assert "shortage" in DIRECTION_ALIASES
        assert "oversupply" in DIRECTION_ALIASES
