"""
T12.2 推理反馈通道测试

测试覆盖：
    - ErrorPattern / ReasoningFeedbackResult 数据类
    - ReasoningFeedbackChannel 核心方法
    - identifyReasoningErrors 错误模式识别
    - _classifyError 错误分类
    - _generateRecommendations 建议生成
    - getErrorPatterns / getRecommendations 查询
    - 模块级便捷函数
    - 常量验证
"""

import json
import os
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from feedback.core_reasoning_feedback import (
    ACTION_ERROR_IDENTIFY,
    DEFAULT_PERIOD_DAYS,
    ERROR_TYPE_DIRECTION,
    ERROR_TYPE_MAGNITUDE_OVER,
    ERROR_TYPE_MAGNITUDE_UNDER,
    ERROR_TYPE_TIMING_EARLY,
    ERROR_TYPE_TIMING_LATE,
    ERROR_TYPE_NONE,
    ERROR_TYPE_LABELS,
    FEEDBACK_TYPE,
    MAX_EXAMPLES_PER_PATTERN,
    TARGET_SYSTEM,
    VALID_ERROR_TYPES,
    ErrorPattern,
    ReasoningFeedbackChannel,
    ReasoningFeedbackResult,
    getReasoningErrorPatterns,
    getReasoningRecommendations,
    identifyReasoningErrors,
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


def insertPrediction(
    dbPath: str,
    predictionId: str,
    status: str = "verified",
    accuracyScore: float = 0.85,
    actualOutcome: dict = None,
    verifiedDaysAgo: int = 5,
    predType: str = "company_impact",
    direction: str = "up",
    predictedTiming: str = "2026 Q3",
) -> None:
    """插入测试预测项。"""
    now = datetime.now(timezone.utc)
    createdAt = (now - timedelta(days=verifiedDaysAgo + 5)).isoformat()
    verifiedAt = (now - timedelta(days=verifiedDaysAgo)).isoformat()
    expiresAt = (now + timedelta(days=90)).isoformat()

    if actualOutcome is None:
        actualOutcome = {"direction": "up", "magnitude": 12.0, "timing": "2026 Q3"}

    conn = sqlite3.connect(dbPath)
    try:
        conn.execute(
            "INSERT OR IGNORE INTO reports (reportId, title, markdown, deltas, generatedAt) "
            "VALUES ('rpt_001', '测试报告', '', '[]', ?)",
            (createdAt,),
        )

        conn.execute(
            """
            INSERT INTO predictions
                (predictionId, reportId, type, prediction, direction, predictedTiming,
                 confidence, verificationMethod, status, actualOutcome, accuracyScore,
                 verifiedAt, expiresAt, createdAt, sourceId)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                predictionId,
                "rpt_001",
                predType,
                f"测试预测 {predictionId}",
                direction,
                predictedTiming,
                0.8,
                "财报数据",
                status,
                json.dumps(actualOutcome, ensure_ascii=False),
                accuracyScore,
                verifiedAt,
                expiresAt,
                createdAt,
                "src_001",
            ),
        )
        conn.commit()
    finally:
        conn.close()


# =============================================================================
# 1. ErrorPattern 数据类测试
# =============================================================================

class TestErrorPattern:
    """ErrorPattern 数据类测试。"""

    def test_creation(self):
        """测试创建。"""
        pattern = ErrorPattern(errorType=ERROR_TYPE_DIRECTION)
        assert pattern.errorType == ERROR_TYPE_DIRECTION
        assert pattern.count == 0
        assert pattern.examples == []
        assert pattern.commonFactor == ""

    def test_addExample(self):
        """测试添加示例。"""
        pattern = ErrorPattern(errorType=ERROR_TYPE_DIRECTION)
        pattern.addExample({"predictionId": "pred_001"})
        assert len(pattern.examples) == 1
        assert pattern.examples[0]["predictionId"] == "pred_001"

    def test_addExample_maxLimit(self):
        """测试示例数量上限。"""
        pattern = ErrorPattern(errorType=ERROR_TYPE_DIRECTION)
        for i in range(MAX_EXAMPLES_PER_PATTERN + 5):
            pattern.addExample({"predictionId": f"pred_{i}"})
        assert len(pattern.examples) == MAX_EXAMPLES_PER_PATTERN

    def test_toDict(self):
        """测试转换为字典。"""
        pattern = ErrorPattern(
            errorType=ERROR_TYPE_DIRECTION,
            count=3,
            commonFactor="测试因素",
        )
        pattern.addExample({"predictionId": "pred_001"})

        d = pattern.toDict()
        assert d["errorType"] == ERROR_TYPE_DIRECTION
        assert d["label"] == "方向预测错误"
        assert d["count"] == 3
        assert d["commonFactor"] == "测试因素"
        assert len(d["examples"]) == 1


# =============================================================================
# 2. ReasoningFeedbackResult 数据类测试
# =============================================================================

class TestReasoningFeedbackResult:
    """ReasoningFeedbackResult 数据类测试。"""

    def test_defaultValues(self):
        """测试默认值。"""
        result = ReasoningFeedbackResult()
        assert result.totalPredictions == 0
        assert result.verifiedCount == 0
        assert result.falsifiedCount == 0
        assert result.expiredCount == 0
        assert result.overallAccuracy == 0.0
        assert result.errorPatterns == {}
        assert result.recommendations == []

    def test_getErrorCount(self):
        """测试获取错误数量。"""
        result = ReasoningFeedbackResult()
        result.errorPatterns[ERROR_TYPE_DIRECTION] = ErrorPattern(
            errorType=ERROR_TYPE_DIRECTION, count=5
        )
        assert result.getErrorCount(ERROR_TYPE_DIRECTION) == 5
        assert result.getErrorCount(ERROR_TYPE_TIMING_EARLY) == 0

    def test_toDict(self):
        """测试转换为字典。"""
        result = ReasoningFeedbackResult(
            totalPredictions=10,
            verifiedCount=7,
            falsifiedCount=3,
            overallAccuracy=0.7,
            periodStart="2026-06-01",
            periodEnd="2026-06-30",
        )
        result.errorPatterns[ERROR_TYPE_DIRECTION] = ErrorPattern(
            errorType=ERROR_TYPE_DIRECTION, count=3
        )
        result.recommendations = ["建议1", "建议2"]

        d = result.toDict()
        assert d["totalPredictions"] == 10
        assert d["verifiedCount"] == 7
        assert d["falsifiedCount"] == 3
        assert d["overallAccuracy"] == 0.7
        assert ERROR_TYPE_DIRECTION in d["errorPatterns"]
        assert d["recommendations"] == ["建议1", "建议2"]


# =============================================================================
# 3. _classifyError 错误分类测试
# =============================================================================

class TestClassifyError:
    """_classifyError 错误分类测试。"""

    def test_classify_direction(self, tempDb):
        """测试方向错误分类。"""
        insertPrediction(
            tempDb, "pred_001",
            status="falsified",
            accuracyScore=0.2,
            actualOutcome={"direction": "down", "errorType": "direction"},
        )

        channel = ReasoningFeedbackChannel(dbPath=tempDb, dryRun=True)
        conn = sqlite3.connect(tempDb)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                "SELECT * FROM predictions WHERE predictionId = ?", ("pred_001",)
            ).fetchone()
            errorType = channel._classifyError(row)
            assert errorType == ERROR_TYPE_DIRECTION
        finally:
            conn.close()

    def test_classify_magnitudeOver(self, tempDb):
        """测试幅度高估分类。"""
        insertPrediction(
            tempDb, "pred_001",
            status="falsified",
            accuracyScore=0.3,
            actualOutcome={"direction": "up", "errorType": "magnitude_over"},
        )

        channel = ReasoningFeedbackChannel(dbPath=tempDb, dryRun=True)
        conn = sqlite3.connect(tempDb)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                "SELECT * FROM predictions WHERE predictionId = ?", ("pred_001",)
            ).fetchone()
            errorType = channel._classifyError(row)
            assert errorType == ERROR_TYPE_MAGNITUDE_OVER
        finally:
            conn.close()

    def test_classify_magnitudeUnder(self, tempDb):
        """测试幅度低估分类。"""
        insertPrediction(
            tempDb, "pred_001",
            status="falsified",
            accuracyScore=0.4,
            actualOutcome={"direction": "up", "errorType": "magnitude_under"},
        )

        channel = ReasoningFeedbackChannel(dbPath=tempDb, dryRun=True)
        conn = sqlite3.connect(tempDb)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                "SELECT * FROM predictions WHERE predictionId = ?", ("pred_001",)
            ).fetchone()
            errorType = channel._classifyError(row)
            assert errorType == ERROR_TYPE_MAGNITUDE_UNDER
        finally:
            conn.close()

    def test_classify_timingEarly(self, tempDb):
        """测试时点过早分类。"""
        insertPrediction(
            tempDb, "pred_001",
            status="falsified",
            accuracyScore=0.2,
            actualOutcome={"direction": "up", "errorType": "timing_early"},
        )

        channel = ReasoningFeedbackChannel(dbPath=tempDb, dryRun=True)
        conn = sqlite3.connect(tempDb)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                "SELECT * FROM predictions WHERE predictionId = ?", ("pred_001",)
            ).fetchone()
            errorType = channel._classifyError(row)
            assert errorType == ERROR_TYPE_TIMING_EARLY
        finally:
            conn.close()

    def test_classify_timingLate(self, tempDb):
        """测试时点过晚分类。"""
        insertPrediction(
            tempDb, "pred_001",
            status="falsified",
            accuracyScore=0.4,
            actualOutcome={"direction": "up", "errorType": "timing_late"},
        )

        channel = ReasoningFeedbackChannel(dbPath=tempDb, dryRun=True)
        conn = sqlite3.connect(tempDb)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                "SELECT * FROM predictions WHERE predictionId = ?", ("pred_001",)
            ).fetchone()
            errorType = channel._classifyError(row)
            assert errorType == ERROR_TYPE_TIMING_LATE
        finally:
            conn.close()

    def test_classify_noErrorType_highAccuracy(self, tempDb):
        """测试无 errorType 但准确率高 → none。"""
        insertPrediction(
            tempDb, "pred_001",
            status="falsified",
            accuracyScore=0.6,
            actualOutcome={"direction": "up"},  # 无 errorType
        )

        channel = ReasoningFeedbackChannel(dbPath=tempDb, dryRun=True)
        conn = sqlite3.connect(tempDb)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                "SELECT * FROM predictions WHERE predictionId = ?", ("pred_001",)
            ).fetchone()
            errorType = channel._classifyError(row)
            assert errorType == ERROR_TYPE_NONE
        finally:
            conn.close()

    def test_classify_noErrorType_lowAccuracy(self, tempDb):
        """测试无 errorType 且准确率低 → direction（默认）。"""
        insertPrediction(
            tempDb, "pred_001",
            status="falsified",
            accuracyScore=0.2,
            actualOutcome={"direction": "up"},  # 无 errorType
        )

        channel = ReasoningFeedbackChannel(dbPath=tempDb, dryRun=True)
        conn = sqlite3.connect(tempDb)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                "SELECT * FROM predictions WHERE predictionId = ?", ("pred_001",)
            ).fetchone()
            errorType = channel._classifyError(row)
            assert errorType == ERROR_TYPE_DIRECTION
        finally:
            conn.close()

    def test_classify_invalidErrorType(self, tempDb):
        """测试无效 errorType → 根据准确率推断。"""
        insertPrediction(
            tempDb, "pred_001",
            status="falsified",
            accuracyScore=0.6,
            actualOutcome={"direction": "up", "errorType": "invalid_type"},
        )

        channel = ReasoningFeedbackChannel(dbPath=tempDb, dryRun=True)
        conn = sqlite3.connect(tempDb)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                "SELECT * FROM predictions WHERE predictionId = ?", ("pred_001",)
            ).fetchone()
            errorType = channel._classifyError(row)
            assert errorType == ERROR_TYPE_NONE
        finally:
            conn.close()


# =============================================================================
# 4. identifyReasoningErrors 错误模式识别测试
# =============================================================================

class TestIdentifyReasoningErrors:
    """identifyReasoningErrors 错误模式识别测试。"""

    def test_emptyDb(self, tempDb):
        """测试空数据库。"""
        channel = ReasoningFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.identifyReasoningErrors()

        assert result.totalPredictions == 0
        assert result.verifiedCount == 0
        assert result.falsifiedCount == 0
        assert result.overallAccuracy == 0.0

    def test_singleVerified(self, tempDb):
        """测试单条已验证预测。"""
        insertPrediction(tempDb, "pred_001", status="verified", accuracyScore=0.9)

        channel = ReasoningFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.identifyReasoningErrors()

        assert result.totalPredictions == 1
        assert result.verifiedCount == 1
        assert result.falsifiedCount == 0
        assert result.overallAccuracy == 1.0

    def test_singleFalsified(self, tempDb):
        """测试单条证伪预测。"""
        insertPrediction(
            tempDb, "pred_001",
            status="falsified",
            accuracyScore=0.2,
            actualOutcome={"direction": "down", "errorType": "direction"},
        )

        channel = ReasoningFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.identifyReasoningErrors()

        assert result.totalPredictions == 1
        assert result.falsifiedCount == 1
        assert result.overallAccuracy == 0.0
        assert result.getErrorCount(ERROR_TYPE_DIRECTION) == 1

    def test_mixedPredictions(self, tempDb):
        """测试混合预测（已验证 + 证伪）。"""
        # 3 verified + 2 falsified
        for i in range(3):
            insertPrediction(tempDb, f"pred_v{i}", status="verified", accuracyScore=0.9)
        for i in range(2):
            insertPrediction(
                tempDb, f"pred_f{i}",
                status="falsified",
                accuracyScore=0.2,
                actualOutcome={"direction": "down", "errorType": "direction"},
            )

        channel = ReasoningFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.identifyReasoningErrors()

        assert result.totalPredictions == 5
        assert result.verifiedCount == 3
        assert result.falsifiedCount == 2
        assert result.overallAccuracy == 0.6
        assert result.getErrorCount(ERROR_TYPE_DIRECTION) == 2

    def test_multipleErrorTypes(self, tempDb):
        """测试多种错误类型。"""
        insertPrediction(
            tempDb, "pred_001",
            status="falsified",
            accuracyScore=0.2,
            actualOutcome={"direction": "down", "errorType": "direction"},
        )
        insertPrediction(
            tempDb, "pred_002",
            status="falsified",
            accuracyScore=0.3,
            actualOutcome={"direction": "up", "errorType": "magnitude_over"},
        )
        insertPrediction(
            tempDb, "pred_003",
            status="falsified",
            accuracyScore=0.4,
            actualOutcome={"direction": "up", "errorType": "timing_late"},
        )

        channel = ReasoningFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.identifyReasoningErrors()

        assert result.getErrorCount(ERROR_TYPE_DIRECTION) == 1
        assert result.getErrorCount(ERROR_TYPE_MAGNITUDE_OVER) == 1
        assert result.getErrorCount(ERROR_TYPE_TIMING_LATE) == 1
        assert result.getErrorCount(ERROR_TYPE_MAGNITUDE_UNDER) == 0
        assert result.getErrorCount(ERROR_TYPE_TIMING_EARLY) == 0

    def test_dryRun_noRecords(self, tempDb):
        """测试干跑模式不写入记录。"""
        insertPrediction(
            tempDb, "pred_001",
            status="falsified",
            accuracyScore=0.2,
            actualOutcome={"direction": "down", "errorType": "direction"},
        )

        channel = ReasoningFeedbackChannel(dbPath=tempDb, dryRun=True)
        channel.identifyReasoningErrors()

        # 验证没有写入 reasoning_error_patterns
        conn = sqlite3.connect(tempDb)
        try:
            cursor = conn.execute("SELECT COUNT(*) FROM reasoning_error_patterns")
            assert cursor.fetchone()[0] == 0
            cursor = conn.execute("SELECT COUNT(*) FROM feedback_records")
            assert cursor.fetchone()[0] == 0
        finally:
            conn.close()

    def test_nonDryRun_writesRecords(self, tempDb):
        """测试非干跑模式写入记录。"""
        insertPrediction(
            tempDb, "pred_001",
            status="falsified",
            accuracyScore=0.2,
            actualOutcome={"direction": "down", "errorType": "direction"},
        )

        channel = ReasoningFeedbackChannel(dbPath=tempDb, dryRun=False)
        channel.identifyReasoningErrors()

        # 验证写入 reasoning_error_patterns
        conn = sqlite3.connect(tempDb)
        try:
            cursor = conn.execute("SELECT COUNT(*) FROM reasoning_error_patterns")
            assert cursor.fetchone()[0] >= 1
            cursor = conn.execute("SELECT COUNT(*) FROM feedback_records")
            assert cursor.fetchone()[0] >= 1
        finally:
            conn.close()

    def test_periodFilter(self, tempDb):
        """测试周期过滤。"""
        # 插入 40 天前的预测（超出默认 30 天周期）
        insertPrediction(
            tempDb, "pred_old",
            status="verified",
            accuracyScore=0.9,
            verifiedDaysAgo=40,
        )
        # 插入 5 天前的预测
        insertPrediction(
            tempDb, "pred_new",
            status="verified",
            accuracyScore=0.9,
            verifiedDaysAgo=5,
        )

        channel = ReasoningFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.identifyReasoningErrors()

        # 默认 30 天周期，只应看到 1 条
        assert result.totalPredictions == 1

    def test_expiredPredictions(self, tempDb):
        """测试过期预测。"""
        insertPrediction(tempDb, "pred_001", status="expired", accuracyScore=0.0)

        channel = ReasoningFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.identifyReasoningErrors()

        assert result.totalPredictions == 1
        assert result.expiredCount == 1


# =============================================================================
# 5. _generateRecommendations 建议生成测试
# =============================================================================

class TestGenerateRecommendations:
    """_generateRecommendations 建议生成测试。"""

    def test_directionErrors_recommendation(self):
        """测试方向错误建议。"""
        result = ReasoningFeedbackResult(
            totalPredictions=10,
            verifiedCount=5,
            falsifiedCount=5,
            overallAccuracy=0.5,
        )
        result.errorPatterns[ERROR_TYPE_DIRECTION] = ErrorPattern(
            errorType=ERROR_TYPE_DIRECTION, count=4
        )

        channel = ReasoningFeedbackChannel(dryRun=True)
        recs = channel._generateRecommendations(result)
        assert any("方向" in r for r in recs)

    def test_magnitudeOver_recommendation(self):
        """测试幅度高估建议。"""
        result = ReasoningFeedbackResult(
            totalPredictions=10,
            verifiedCount=5,
            falsifiedCount=5,
        )
        result.errorPatterns[ERROR_TYPE_MAGNITUDE_OVER] = ErrorPattern(
            errorType=ERROR_TYPE_MAGNITUDE_OVER, count=4
        )

        channel = ReasoningFeedbackChannel(dryRun=True)
        recs = channel._generateRecommendations(result)
        assert any("高估" in r for r in recs)

    def test_magnitudeUnder_recommendation(self):
        """测试幅度低估建议。"""
        result = ReasoningFeedbackResult(
            totalPredictions=10,
            verifiedCount=5,
            falsifiedCount=5,
        )
        result.errorPatterns[ERROR_TYPE_MAGNITUDE_UNDER] = ErrorPattern(
            errorType=ERROR_TYPE_MAGNITUDE_UNDER, count=4
        )

        channel = ReasoningFeedbackChannel(dryRun=True)
        recs = channel._generateRecommendations(result)
        assert any("低估" in r for r in recs)

    def test_timingEarly_recommendation(self):
        """测试时点过早建议。"""
        result = ReasoningFeedbackResult(
            totalPredictions=10,
            verifiedCount=5,
            falsifiedCount=5,
        )
        result.errorPatterns[ERROR_TYPE_TIMING_EARLY] = ErrorPattern(
            errorType=ERROR_TYPE_TIMING_EARLY, count=4
        )

        channel = ReasoningFeedbackChannel(dryRun=True)
        recs = channel._generateRecommendations(result)
        assert any("过早" in r for r in recs)

    def test_timingLate_recommendation(self):
        """测试时点过晚建议。"""
        result = ReasoningFeedbackResult(
            totalPredictions=10,
            verifiedCount=5,
            falsifiedCount=5,
        )
        result.errorPatterns[ERROR_TYPE_TIMING_LATE] = ErrorPattern(
            errorType=ERROR_TYPE_TIMING_LATE, count=4
        )

        channel = ReasoningFeedbackChannel(dryRun=True)
        recs = channel._generateRecommendations(result)
        assert any("过晚" in r for r in recs)

    def test_lowAccuracy_recommendation(self):
        """测试低准确率建议。"""
        result = ReasoningFeedbackResult(
            totalPredictions=20,
            verifiedCount=8,
            falsifiedCount=12,
            overallAccuracy=0.4,
        )

        channel = ReasoningFeedbackChannel(dryRun=True)
        recs = channel._generateRecommendations(result)
        assert any("50%" in r or "准确率" in r for r in recs)

    def test_noErrors_noRecommendations(self):
        """测试无错误时无建议。"""
        result = ReasoningFeedbackResult(
            totalPredictions=10,
            verifiedCount=10,
            falsifiedCount=0,
            overallAccuracy=1.0,
        )

        channel = ReasoningFeedbackChannel(dryRun=True)
        recs = channel._generateRecommendations(result)
        assert len(recs) == 0

    def test_falsifiedButNoPattern_defaultRecommendation(self):
        """测试有证伪但无高频错误 → 默认建议。"""
        result = ReasoningFeedbackResult(
            totalPredictions=10,
            verifiedCount=8,
            falsifiedCount=2,
            overallAccuracy=0.8,
        )
        result.errorPatterns[ERROR_TYPE_DIRECTION] = ErrorPattern(
            errorType=ERROR_TYPE_DIRECTION, count=1
        )

        channel = ReasoningFeedbackChannel(dryRun=True)
        recs = channel._generateRecommendations(result)
        # 有证伪但错误次数 < 3，应该有默认建议
        assert any("证伪" in r for r in recs)


# =============================================================================
# 6. _analyzeCommonFactors 共同因素分析测试
# =============================================================================

class TestAnalyzeCommonFactors:
    """_analyzeCommonFactors 共同因素分析测试。"""

    def test_commonFactor_generated(self):
        """测试共同因素生成。"""
        result = ReasoningFeedbackResult()
        pattern = ErrorPattern(errorType=ERROR_TYPE_DIRECTION, count=3)
        pattern.examples = [
            {"type": "company_impact", "predictionId": "pred_001"},
            {"type": "company_impact", "predictionId": "pred_002"},
            {"type": "supply_constraint", "predictionId": "pred_003"},
        ]
        result.errorPatterns[ERROR_TYPE_DIRECTION] = pattern

        channel = ReasoningFeedbackChannel(dryRun=True)
        channel._analyzeCommonFactors(result)

        assert "company_impact" in pattern.commonFactor
        assert "2/3" in pattern.commonFactor

    def test_noErrors_noCommonFactor(self):
        """测试无错误时无共同因素。"""
        result = ReasoningFeedbackResult()
        result.errorPatterns[ERROR_TYPE_DIRECTION] = ErrorPattern(
            errorType=ERROR_TYPE_DIRECTION, count=0
        )

        channel = ReasoningFeedbackChannel(dryRun=True)
        channel._analyzeCommonFactors(result)

        assert result.errorPatterns[ERROR_TYPE_DIRECTION].commonFactor == ""


# =============================================================================
# 7. getErrorPatterns / getRecommendations 查询测试
# =============================================================================

class TestQueryMethods:
    """getErrorPatterns / getRecommendations 查询测试。"""

    def test_getErrorPatterns_empty(self, tempDb):
        """测试空数据库查询。"""
        channel = ReasoningFeedbackChannel(dbPath=tempDb, dryRun=True)
        patterns = channel.getErrorPatterns()
        assert patterns == []

    def test_getErrorPatterns_afterIdentify(self, tempDb):
        """测试识别后查询错误模式。"""
        insertPrediction(
            tempDb, "pred_001",
            status="falsified",
            accuracyScore=0.2,
            actualOutcome={"direction": "down", "errorType": "direction"},
        )

        channel = ReasoningFeedbackChannel(dbPath=tempDb, dryRun=False)
        channel.identifyReasoningErrors()

        patterns = channel.getErrorPatterns()
        assert len(patterns) >= 1
        assert any(p["errorType"] == ERROR_TYPE_DIRECTION for p in patterns)

    def test_getErrorPatterns_withPeriodFilter(self, tempDb):
        """测试按周期过滤。"""
        insertPrediction(
            tempDb, "pred_001",
            status="falsified",
            accuracyScore=0.2,
            actualOutcome={"direction": "down", "errorType": "direction"},
        )

        channel = ReasoningFeedbackChannel(dbPath=tempDb, dryRun=False)
        channel.identifyReasoningErrors()

        # 用未来日期过滤，应该返回空
        future = (datetime.now(timezone.utc) + timedelta(days=10)).isoformat()
        patterns = channel.getErrorPatterns(periodStart=future)
        assert len(patterns) == 0

    def test_getRecommendations_empty(self, tempDb):
        """测试空数据库查询建议。"""
        channel = ReasoningFeedbackChannel(dbPath=tempDb, dryRun=True)
        recs = channel.getRecommendations()
        assert recs == []

    def test_getRecommendations_afterIdentify(self, tempDb):
        """测试识别后查询建议。"""
        # 插入足够多的错误以触发建议
        for i in range(4):
            insertPrediction(
                tempDb, f"pred_{i}",
                status="falsified",
                accuracyScore=0.2,
                actualOutcome={"direction": "down", "errorType": "direction"},
            )

        channel = ReasoningFeedbackChannel(dbPath=tempDb, dryRun=False)
        channel.identifyReasoningErrors()

        recs = channel.getRecommendations()
        assert len(recs) >= 1


# =============================================================================
# 8. 模块级便捷函数测试
# =============================================================================

class TestModuleLevelFunctions:
    """模块级便捷函数测试。"""

    def test_identifyReasoningErrors_moduleLevel(self, tempDb):
        """测试模块级 identifyReasoningErrors。"""
        insertPrediction(tempDb, "pred_001", status="verified", accuracyScore=0.9)

        result = identifyReasoningErrors(dbPath=tempDb, dryRun=True)
        assert result.totalPredictions == 1
        assert result.verifiedCount == 1

    def test_getReasoningErrorPatterns_moduleLevel(self, tempDb):
        """测试模块级 getReasoningErrorPatterns。"""
        patterns = getReasoningErrorPatterns(dbPath=tempDb)
        assert patterns == []

    def test_getReasoningRecommendations_moduleLevel(self, tempDb):
        """测试模块级 getReasoningRecommendations。"""
        recs = getReasoningRecommendations(dbPath=tempDb)
        assert recs == []


# =============================================================================
# 9. 常量测试
# =============================================================================

class TestConstants:
    """常量测试。"""

    def test_errorTypes(self):
        """测试错误类型常量。"""
        assert ERROR_TYPE_DIRECTION == "direction"
        assert ERROR_TYPE_MAGNITUDE_OVER == "magnitude_over"
        assert ERROR_TYPE_MAGNITUDE_UNDER == "magnitude_under"
        assert ERROR_TYPE_TIMING_EARLY == "timing_early"
        assert ERROR_TYPE_TIMING_LATE == "timing_late"
        assert ERROR_TYPE_NONE == "none"

    def test_validErrorTypes(self):
        """测试有效错误类型集合。"""
        assert ERROR_TYPE_DIRECTION in VALID_ERROR_TYPES
        assert ERROR_TYPE_MAGNITUDE_OVER in VALID_ERROR_TYPES
        assert ERROR_TYPE_MAGNITUDE_UNDER in VALID_ERROR_TYPES
        assert ERROR_TYPE_TIMING_EARLY in VALID_ERROR_TYPES
        assert ERROR_TYPE_TIMING_LATE in VALID_ERROR_TYPES
        assert ERROR_TYPE_NONE not in VALID_ERROR_TYPES
        assert len(VALID_ERROR_TYPES) == 5

    def test_errorTypeLabels(self):
        """测试错误类型标签。"""
        assert ERROR_TYPE_LABELS[ERROR_TYPE_DIRECTION] == "方向预测错误"
        assert ERROR_TYPE_LABELS[ERROR_TYPE_MAGNITUDE_OVER] == "幅度高估"
        assert ERROR_TYPE_LABELS[ERROR_TYPE_MAGNITUDE_UNDER] == "幅度低估"
        assert ERROR_TYPE_LABELS[ERROR_TYPE_TIMING_EARLY] == "时点过早"
        assert ERROR_TYPE_LABELS[ERROR_TYPE_TIMING_LATE] == "时点过晚"

    def test_feedbackType(self):
        """测试反馈类型常量。"""
        assert FEEDBACK_TYPE == "reasoning"
        assert TARGET_SYSTEM == "layer3"
        assert ACTION_ERROR_IDENTIFY == "error_identify"

    def test_defaultPeriodDays(self):
        """测试默认周期。"""
        assert DEFAULT_PERIOD_DAYS == 30

    def test_maxExamples(self):
        """测试最大示例数量。"""
        assert MAX_EXAMPLES_PER_PATTERN == 5
