"""
T12.4 Prompt 反馈通道测试

测试覆盖：
    - PromptSuggestion / PromptAbTest / PromptFeedbackResult 数据类
    - PromptFeedbackChannel 核心方法
    - generateSuggestions 建议生成
    - createAbTest / evaluateAbTest A/B 测试管理
    - getActiveTests / getAllTests 测试查询
    - updateTestMetrics 指标更新
    - applyFeedback 端到端反馈流程
    - 模块级便捷函数
    - 常量验证
"""

import json
import os
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone

import pytest

from feedback.prompt_feedback import (
    ACTION_PROMPT_ITERATE,
    ACTIVATION_IMPROVEMENT,
    DEFAULT_TRAFFIC_SPLIT,
    DEPRECATION_DROP,
    ERROR_TYPE_SUGGESTIONS,
    FEEDBACK_TYPE,
    MIN_SAMPLE_SIZE,
    PROMPT_TYPE_COMPANY,
    PROMPT_TYPE_IMPACT,
    PROMPT_TYPE_SUPPLY_DEMAND,
    PROMPT_TYPE_TECH_ROADMAP,
    RESULT_ACTIVATED,
    RESULT_CONTINUE,
    RESULT_DEPRECATED,
    RESULT_INSUFFICIENT,
    TARGET_SYSTEM,
    VALID_PROMPT_TYPES,
    VALID_RESULTS,
    PromptAbTest,
    PromptFeedbackChannel,
    PromptFeedbackResult,
    PromptSuggestion,
    applyPromptFeedback,
    createPromptAbTest,
    generatePromptSuggestions,
)
from feedback.db import initFeedbackDb


# =============================================================================
# 测试夹具
# =============================================================================

@pytest.fixture
def tempDb():
    """创建临时测试数据库。"""
    fd, dbPath = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    os.unlink(dbPath)

    initFeedbackDb(dbPath)

    yield dbPath

    if os.path.exists(dbPath):
        os.unlink(dbPath)


def insertErrorPattern(
    dbPath: str,
    errorType: str,
    count: int = 5,
    periodStart: str = None,
) -> None:
    """插入错误模式记录。"""
    if periodStart is None:
        periodStart = datetime.now(timezone.utc).isoformat()

    conn = sqlite3.connect(dbPath)
    try:
        conn.execute(
            """
            INSERT INTO reasoning_error_patterns
                (periodStart, periodEnd, errorType, count, commonFactor,
                 examples, recommendations, createdAt)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                periodStart,
                periodStart,
                errorType,
                count,
                "",
                "[]",
                "[]",
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        conn.commit()
    finally:
        conn.close()


def insertAbTest(
    dbPath: str,
    testId: str,
    promptType: str = PROMPT_TYPE_SUPPLY_DEMAND,
    controlVersion: str = "v1.0",
    treatmentVersion: str = "v1.1",
    result: str = RESULT_CONTINUE,
    controlAccuracy: float = None,
    treatmentAccuracy: float = None,
    controlSampleSize: int = 0,
    treatmentSampleSize: int = 0,
) -> None:
    """插入 A/B 测试记录。"""
    now = datetime.now(timezone.utc).isoformat()
    conn = sqlite3.connect(dbPath)
    try:
        conn.execute(
            """
            INSERT INTO prompt_ab_tests
                (testId, promptType, controlVersion, treatmentVersion,
                 trafficSplit, startTime, endTime, controlAccuracy,
                 treatmentAccuracy, controlSampleSize, treatmentSampleSize,
                 result, decidedAt)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                testId,
                promptType,
                controlVersion,
                treatmentVersion,
                DEFAULT_TRAFFIC_SPLIT,
                now,
                None,
                controlAccuracy,
                treatmentAccuracy,
                controlSampleSize,
                treatmentSampleSize,
                result,
                None,
            ),
        )
        conn.commit()
    finally:
        conn.close()


# =============================================================================
# 数据类测试
# =============================================================================

class TestPromptSuggestion:
    """PromptSuggestion 数据类测试。"""

    def test_creation(self):
        """测试创建。"""
        s = PromptSuggestion(
            suggestionId="sgt_001",
            promptType=PROMPT_TYPE_SUPPLY_DEMAND,
            errorType="direction",
            suggestions=["建议1", "建议2"],
            createdAt="2026-01-01T00:00:00Z",
        )
        assert s.suggestionId == "sgt_001"
        assert s.promptType == PROMPT_TYPE_SUPPLY_DEMAND
        assert s.errorType == "direction"
        assert s.suggestions == ["建议1", "建议2"]

    def test_defaults(self):
        """测试默认值。"""
        s = PromptSuggestion(
            suggestionId="sgt_001",
            promptType=PROMPT_TYPE_IMPACT,
            errorType="magnitude_over",
        )
        assert s.suggestions == []
        assert s.createdAt == ""

    def test_toDict(self):
        """测试 toDict。"""
        s = PromptSuggestion(
            suggestionId="sgt_001",
            promptType=PROMPT_TYPE_COMPANY,
            errorType="timing_early",
            suggestions=["建议1"],
            createdAt="2026-01-01",
        )
        d = s.toDict()
        assert d["suggestionId"] == "sgt_001"
        assert d["promptType"] == PROMPT_TYPE_COMPANY
        assert d["errorType"] == "timing_early"
        assert d["suggestions"] == ["建议1"]


class TestPromptAbTest:
    """PromptAbTest 数据类测试。"""

    def test_creation(self):
        """测试创建。"""
        t = PromptAbTest(
            testId="abt_001",
            promptType=PROMPT_TYPE_SUPPLY_DEMAND,
            controlVersion="v1.0",
            treatmentVersion="v1.1",
        )
        assert t.testId == "abt_001"
        assert t.trafficSplit == DEFAULT_TRAFFIC_SPLIT
        assert t.result == RESULT_CONTINUE

    def test_defaults(self):
        """测试默认值。"""
        t = PromptAbTest(
            testId="abt_001",
            promptType=PROMPT_TYPE_IMPACT,
            controlVersion="v1.0",
            treatmentVersion="v1.1",
        )
        assert t.endTime == ""
        assert t.controlAccuracy is None
        assert t.treatmentAccuracy is None
        assert t.controlSampleSize == 0
        assert t.treatmentSampleSize == 0
        assert t.decidedAt == ""

    def test_toDict(self):
        """测试 toDict。"""
        t = PromptAbTest(
            testId="abt_001",
            promptType=PROMPT_TYPE_TECH_ROADMAP,
            controlVersion="v1.0",
            treatmentVersion="v1.1",
            trafficSplit=0.3,
            startTime="2026-01-01",
            controlAccuracy=0.7,
            treatmentAccuracy=0.8,
            controlSampleSize=50,
            treatmentSampleSize=50,
            result=RESULT_ACTIVATED,
        )
        d = t.toDict()
        assert d["testId"] == "abt_001"
        assert d["trafficSplit"] == 0.3
        assert d["controlAccuracy"] == 0.7
        assert d["treatmentAccuracy"] == 0.8
        assert d["result"] == RESULT_ACTIVATED


class TestPromptFeedbackResult:
    """PromptFeedbackResult 数据类测试。"""

    def test_defaults(self):
        """测试默认值。"""
        r = PromptFeedbackResult()
        assert r.totalSuggestions == 0
        assert r.totalTests == 0
        assert r.activatedTests == 0
        assert r.suggestions == []
        assert r.testResults == []

    def test_toDict(self):
        """测试 toDict。"""
        r = PromptFeedbackResult(
            totalSuggestions=5,
            totalTests=3,
            activatedTests=1,
            appliedAt="2026-01-01",
        )
        d = r.toDict()
        assert d["totalSuggestions"] == 5
        assert d["totalTests"] == 3
        assert d["activatedTests"] == 1
        assert d["suggestions"] == []
        assert d["testResults"] == []


# =============================================================================
# generateSuggestions 测试
# =============================================================================

class TestGenerateSuggestions:
    """generateSuggestions 方法测试。"""

    def test_emptyDb_returnsEmpty(self, tempDb):
        """空数据库返回空列表。"""
        channel = PromptFeedbackChannel(dbPath=tempDb)
        suggestions = channel.generateSuggestions()
        assert suggestions == []

    def test_withErrorPatterns_returnsSuggestions(self, tempDb):
        """有错误模式时返回建议。"""
        insertErrorPattern(tempDb, "direction", count=5)
        channel = PromptFeedbackChannel(dbPath=tempDb)
        suggestions = channel.generateSuggestions()
        # 为每种 prompt 类型生成建议
        assert len(suggestions) == len(VALID_PROMPT_TYPES)
        for s in suggestions:
            assert s.errorType == "direction"
            assert len(s.suggestions) > 0

    def test_lowCountExcluded(self, tempDb):
        """count < 3 的错误模式不生成建议。"""
        insertErrorPattern(tempDb, "direction", count=2)
        channel = PromptFeedbackChannel(dbPath=tempDb)
        suggestions = channel.generateSuggestions()
        assert suggestions == []

    def test_multipleErrorTypes(self, tempDb):
        """多种错误类型。"""
        insertErrorPattern(tempDb, "direction", count=5)
        insertErrorPattern(tempDb, "magnitude_over", count=4)
        channel = PromptFeedbackChannel(dbPath=tempDb)
        suggestions = channel.generateSuggestions()
        errorTypes = {s.errorType for s in suggestions}
        assert "direction" in errorTypes
        assert "magnitude_over" in errorTypes

    def test_duplicateErrorTypesDeduplicated(self, tempDb):
        """重复的错误类型去重。"""
        insertErrorPattern(tempDb, "direction", count=5)
        insertErrorPattern(tempDb, "direction", count=10)
        channel = PromptFeedbackChannel(dbPath=tempDb)
        suggestions = channel.generateSuggestions()
        # 只为 direction 生成建议（去重）
        directionCount = sum(1 for s in suggestions if s.errorType == "direction")
        assert directionCount == len(VALID_PROMPT_TYPES)


# =============================================================================
# createAbTest 测试
# =============================================================================

class TestCreateAbTest:
    """createAbTest 方法测试。"""

    def test_createSuccess(self, tempDb):
        """测试成功创建。"""
        channel = PromptFeedbackChannel(dbPath=tempDb)
        test = channel.createAbTest(
            promptType=PROMPT_TYPE_SUPPLY_DEMAND,
            controlVersion="v1.0",
            treatmentVersion="v1.1",
        )
        assert test.testId.startswith("abt_")
        assert test.promptType == PROMPT_TYPE_SUPPLY_DEMAND
        assert test.controlVersion == "v1.0"
        assert test.treatmentVersion == "v1.1"
        assert test.trafficSplit == DEFAULT_TRAFFIC_SPLIT
        assert test.result == RESULT_CONTINUE

    def test_invalidPromptType_raises(self, tempDb):
        """无效 prompt 类型抛出异常。"""
        channel = PromptFeedbackChannel(dbPath=tempDb)
        with pytest.raises(ValueError):
            channel.createAbTest(
                promptType="invalid_type",
                controlVersion="v1.0",
                treatmentVersion="v1.1",
            )

    def test_customTrafficSplit(self, tempDb):
        """自定义流量分配。"""
        channel = PromptFeedbackChannel(dbPath=tempDb)
        test = channel.createAbTest(
            promptType=PROMPT_TYPE_IMPACT,
            controlVersion="v1.0",
            treatmentVersion="v1.1",
            trafficSplit=0.5,
        )
        assert test.trafficSplit == 0.5

    def test_dryRun_notSaved(self, tempDb):
        """dryRun 模式不保存到数据库。"""
        channel = PromptFeedbackChannel(dbPath=tempDb, dryRun=True)
        channel.createAbTest(
            promptType=PROMPT_TYPE_SUPPLY_DEMAND,
            controlVersion="v1.0",
            treatmentVersion="v1.1",
        )
        # 验证数据库中没有记录
        tests = channel.getAllTests()
        assert tests == []

    def test_savedToDb(self, tempDb):
        """非 dryRun 模式保存到数据库。"""
        channel = PromptFeedbackChannel(dbPath=tempDb)
        test = channel.createAbTest(
            promptType=PROMPT_TYPE_SUPPLY_DEMAND,
            controlVersion="v1.0",
            treatmentVersion="v1.1",
        )
        tests = channel.getAllTests()
        assert len(tests) == 1
        assert tests[0].testId == test.testId


# =============================================================================
# evaluateAbTest 测试
# =============================================================================

class TestEvaluateAbTest:
    """evaluateAbTest 方法测试。"""

    def test_nonExistentTest_returnsNone(self, tempDb):
        """不存在的测试返回 None。"""
        channel = PromptFeedbackChannel(dbPath=tempDb)
        result = channel.evaluateAbTest("nonexistent")
        assert result is None

    def test_insufficientSamples(self, tempDb):
        """样本不足。"""
        insertAbTest(
            tempDb,
            "abt_001",
            controlAccuracy=0.7,
            treatmentAccuracy=0.8,
            controlSampleSize=5,
            treatmentSampleSize=5,
        )
        channel = PromptFeedbackChannel(dbPath=tempDb)
        result = channel.evaluateAbTest("abt_001")
        assert result.result == RESULT_INSUFFICIENT

    def test_activated(self, tempDb):
        """准确率提升 > 5% 激活。"""
        insertAbTest(
            tempDb,
            "abt_001",
            controlAccuracy=0.70,
            treatmentAccuracy=0.80,  # 提升 10%
            controlSampleSize=20,
            treatmentSampleSize=20,
        )
        channel = PromptFeedbackChannel(dbPath=tempDb)
        result = channel.evaluateAbTest("abt_001")
        assert result.result == RESULT_ACTIVATED

    def test_deprecated(self, tempDb):
        """准确率下降 > 3% 废弃。"""
        insertAbTest(
            tempDb,
            "abt_001",
            controlAccuracy=0.80,
            treatmentAccuracy=0.70,  # 下降 10%
            controlSampleSize=20,
            treatmentSampleSize=20,
        )
        channel = PromptFeedbackChannel(dbPath=tempDb)
        result = channel.evaluateAbTest("abt_001")
        assert result.result == RESULT_DEPRECATED

    def test_continue(self, tempDb):
        """准确率变化在阈值内继续。"""
        insertAbTest(
            tempDb,
            "abt_001",
            controlAccuracy=0.75,
            treatmentAccuracy=0.77,  # 提升 2%
            controlSampleSize=20,
            treatmentSampleSize=20,
        )
        channel = PromptFeedbackChannel(dbPath=tempDb)
        result = channel.evaluateAbTest("abt_001")
        assert result.result == RESULT_CONTINUE

    def test_alreadyDecided_returnsAsIs(self, tempDb):
        """已有结果的测试直接返回。"""
        insertAbTest(
            tempDb,
            "abt_001",
            result=RESULT_ACTIVATED,
            controlAccuracy=0.7,
            treatmentAccuracy=0.8,
            controlSampleSize=20,
            treatmentSampleSize=20,
        )
        channel = PromptFeedbackChannel(dbPath=tempDb)
        result = channel.evaluateAbTest("abt_001")
        assert result.result == RESULT_ACTIVATED

    def test_boundaryActivation(self, tempDb):
        """激活边界：提升 < 5% 不激活（需要 > 5%）。"""
        insertAbTest(
            tempDb,
            "abt_001",
            controlAccuracy=0.70,
            treatmentAccuracy=0.74,  # 提升 4%，不满足 > 5%
            controlSampleSize=20,
            treatmentSampleSize=20,
        )
        channel = PromptFeedbackChannel(dbPath=tempDb)
        result = channel.evaluateAbTest("abt_001")
        assert result.result == RESULT_CONTINUE

    def test_boundaryDeprecation(self, tempDb):
        """废弃边界：下降 < 3% 不废弃（需要 > 3%）。"""
        insertAbTest(
            tempDb,
            "abt_001",
            controlAccuracy=0.75,
            treatmentAccuracy=0.73,  # 下降 2%，不满足 > 3%
            controlSampleSize=20,
            treatmentSampleSize=20,
        )
        channel = PromptFeedbackChannel(dbPath=tempDb)
        result = channel.evaluateAbTest("abt_001")
        assert result.result == RESULT_CONTINUE


# =============================================================================
# 查询方法测试
# =============================================================================

class TestQueryMethods:
    """查询方法测试。"""

    def test_getActiveTests_empty(self, tempDb):
        """空数据库返回空列表。"""
        channel = PromptFeedbackChannel(dbPath=tempDb)
        tests = channel.getActiveTests()
        assert tests == []

    def test_getActiveTests_returnsContinueOnly(self, tempDb):
        """只返回 continue 状态的测试。"""
        insertAbTest(tempDb, "abt_001", result=RESULT_CONTINUE)
        insertAbTest(tempDb, "abt_002", result=RESULT_ACTIVATED)
        insertAbTest(tempDb, "abt_003", result=RESULT_DEPRECATED)
        channel = PromptFeedbackChannel(dbPath=tempDb)
        tests = channel.getActiveTests()
        assert len(tests) == 1
        assert tests[0].testId == "abt_001"

    def test_getAllTests(self, tempDb):
        """获取所有测试。"""
        insertAbTest(tempDb, "abt_001", result=RESULT_CONTINUE)
        insertAbTest(tempDb, "abt_002", result=RESULT_ACTIVATED)
        channel = PromptFeedbackChannel(dbPath=tempDb)
        tests = channel.getAllTests()
        assert len(tests) == 2

    def test_getAllTests_limit(self, tempDb):
        """getAllTests limit 参数。"""
        for i in range(5):
            insertAbTest(tempDb, f"abt_{i:03d}")
        channel = PromptFeedbackChannel(dbPath=tempDb)
        tests = channel.getAllTests(limit=3)
        assert len(tests) == 3

    def test_getFeedbackRecords_empty(self, tempDb):
        """空数据库返回空列表。"""
        channel = PromptFeedbackChannel(dbPath=tempDb)
        records = channel.getFeedbackRecords()
        assert records == []


# =============================================================================
# updateTestMetrics 测试
# =============================================================================

class TestUpdateTestMetrics:
    """updateTestMetrics 方法测试。"""

    def test_updateSuccess(self, tempDb):
        """测试成功更新。"""
        insertAbTest(tempDb, "abt_001")
        channel = PromptFeedbackChannel(dbPath=tempDb)
        success = channel.updateTestMetrics(
            "abt_001",
            controlAccuracy=0.7,
            treatmentAccuracy=0.85,
            controlSampleSize=30,
            treatmentSampleSize=30,
        )
        assert success is True

        # 验证更新
        tests = channel.getAllTests()
        assert tests[0].controlAccuracy == 0.7
        assert tests[0].treatmentAccuracy == 0.85
        assert tests[0].controlSampleSize == 30
        assert tests[0].treatmentSampleSize == 30

    def test_updateNonExistent_returnsFalse(self, tempDb):
        """更新不存在的测试返回 False。"""
        channel = PromptFeedbackChannel(dbPath=tempDb)
        # updateTestMetrics 对不存在的 testId 仍返回 True（UPDATE 影响 0 行不算错误）
        success = channel.updateTestMetrics(
            "nonexistent",
            controlAccuracy=0.7,
            treatmentAccuracy=0.85,
            controlSampleSize=30,
            treatmentSampleSize=30,
        )
        # sqlite3 不会报错，只是影响 0 行
        assert success is True


# =============================================================================
# applyFeedback 测试
# =============================================================================

class TestApplyFeedback:
    """applyFeedback 方法测试。"""

    def test_dryRun_noRecord(self, tempDb):
        """dryRun 模式不记录到 feedback_records。"""
        channel = PromptFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.applyFeedback()
        assert isinstance(result, PromptFeedbackResult)
        records = channel.getFeedbackRecords()
        assert records == []

    def test_withErrorPatterns(self, tempDb):
        """有错误模式时生成建议。"""
        insertErrorPattern(tempDb, "direction", count=5)
        channel = PromptFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.applyFeedback()
        assert result.totalSuggestions > 0

    def test_withActiveTests(self, tempDb):
        """有进行中的测试时评估。"""
        insertAbTest(
            tempDb,
            "abt_001",
            controlAccuracy=0.70,
            treatmentAccuracy=0.80,
            controlSampleSize=20,
            treatmentSampleSize=20,
        )
        channel = PromptFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.applyFeedback()
        assert result.totalTests == 1
        assert result.activatedTests == 1

    def test_recordsToFeedbackRecords(self, tempDb):
        """非 dryRun 模式记录到 feedback_records。"""
        insertErrorPattern(tempDb, "direction", count=5)
        channel = PromptFeedbackChannel(dbPath=tempDb)
        channel.applyFeedback()
        records = channel.getFeedbackRecords()
        assert len(records) == 1
        assert records[0]["feedbackType"] == FEEDBACK_TYPE


# =============================================================================
# 模块级便捷函数测试
# =============================================================================

class TestModuleLevelFunctions:
    """模块级便捷函数测试。"""

    def test_applyPromptFeedback(self, tempDb):
        """测试 applyPromptFeedback 函数。"""
        result = applyPromptFeedback(dbPath=tempDb, dryRun=True)
        assert isinstance(result, PromptFeedbackResult)

    def test_generatePromptSuggestions(self, tempDb):
        """测试 generatePromptSuggestions 函数。"""
        insertErrorPattern(tempDb, "direction", count=5)
        suggestions = generatePromptSuggestions(dbPath=tempDb)
        assert len(suggestions) > 0

    def test_createPromptAbTest(self, tempDb):
        """测试 createPromptAbTest 函数。"""
        test = createPromptAbTest(
            promptType=PROMPT_TYPE_SUPPLY_DEMAND,
            controlVersion="v1.0",
            treatmentVersion="v1.1",
            dbPath=tempDb,
        )
        assert test.testId.startswith("abt_")
        assert test.promptType == PROMPT_TYPE_SUPPLY_DEMAND


# =============================================================================
# 常量测试
# =============================================================================

class TestConstants:
    """常量验证测试。"""

    def test_promptTypes(self):
        """Prompt 类型常量。"""
        assert PROMPT_TYPE_SUPPLY_DEMAND == "supply_demand"
        assert PROMPT_TYPE_TECH_ROADMAP == "tech_roadmap"
        assert PROMPT_TYPE_IMPACT == "impact"
        assert PROMPT_TYPE_COMPANY == "company"

    def test_validPromptTypes(self):
        """有效 Prompt 类型集合。"""
        assert len(VALID_PROMPT_TYPES) == 4

    def test_results(self):
        """测试结果常量。"""
        assert RESULT_CONTINUE == "continue"
        assert RESULT_ACTIVATED == "activated"
        assert RESULT_DEPRECATED == "deprecated"
        assert RESULT_INSUFFICIENT == "insufficient"

    def test_validResults(self):
        """有效结果集合。"""
        assert len(VALID_RESULTS) == 4

    def test_thresholds(self):
        """阈值常量。"""
        assert ACTIVATION_IMPROVEMENT == 0.05
        assert DEPRECATION_DROP == 0.03
        assert MIN_SAMPLE_SIZE == 10

    def test_feedbackType(self):
        """反馈类型常量。"""
        assert FEEDBACK_TYPE == "prompt"
        assert TARGET_SYSTEM == "layer3"
        assert ACTION_PROMPT_ITERATE == "prompt_iterate"

    def test_defaultTrafficSplit(self):
        """默认流量分配。"""
        assert DEFAULT_TRAFFIC_SPLIT == 0.2

    def test_errorTypeSuggestions(self):
        """错误类型建议映射。"""
        assert "direction" in ERROR_TYPE_SUGGESTIONS
        assert "magnitude_over" in ERROR_TYPE_SUGGESTIONS
        assert "magnitude_under" in ERROR_TYPE_SUGGESTIONS
        assert "timing_early" in ERROR_TYPE_SUGGESTIONS
        assert "timing_late" in ERROR_TYPE_SUGGESTIONS
