"""
Layer 5 预测验证引擎 — T11.2 测试。

覆盖：
  - TestVerifierRegistry: 验证器注册表 CRUD + 分发
  - TestAccuracyCalculation: 准确度计算（方向/幅度/时点/综合/错误类型）
  - TestParseHelpers: 幅度区间解析 + 季度解析
  - TestPredictionVerifier: 主引擎（查询/验证/状态更新/完整流程）
  - TestDryRun: 干跑模式
  - TestModuleEntry: 模块级入口
"""

import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import pytest

from feedback.db import getFeedbackDb, initFeedbackDb
from feedback.verifiers import (
    BaseVerifier,
    VerificationResult,
    VerifierRegistry,
)
from feedback.verify_predictions import (
    ACCURACY_THRESHOLD,
    DEFAULT_MIN_AGE_DAYS,
    PredictionVerifier,
    calculateAccuracy,
    calculateMagnitudeAccuracy,
    calculateTimingAccuracy,
    identifyErrorType,
    parseMagnitudeRange,
    parseQuarter,
    verifyPredictions,
)


# =============================================================================
# 辅助函数
# =============================================================================
def insertTestReport(dbPath: str, reportId: str = "rpt_vp_001") -> None:
    """插入测试报告（满足 predictions 外键约束）。"""
    from report_engine.db import getDb, initDb

    initDb(dbPath)
    conn = getDb(dbPath)
    try:
        conn.execute(
            """
            INSERT OR IGNORE INTO reports
            (reportId, reportType, title, markdown, deltas, overallScore, overallConfidence, templateVersion, generatedAt)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (reportId, "daily", "Test Report", "# Test", "{}", 80.0, 0.7, "1.0", "2026-06-22T10:00:00Z"),
        )
        conn.commit()
    finally:
        conn.close()


def insertTestPrediction(
    dbPath: str,
    predictionId: str = "pred_vp_001",
    predictionType: str = "company_impact",
    direction: str = "up",
    prediction: str = "营收增长 10%-15%",
    predictedTiming: str = "2026 Q3",
    status: str = "pending",
    createdAt: Optional[str] = None,
    expiresAt: Optional[str] = None,
) -> None:
    """插入测试预测项。"""
    insertTestReport(dbPath, "rpt_vp_001")

    now = datetime.now(timezone.utc)
    createdAtIso = createdAt or (now - timedelta(days=30)).isoformat()
    expiresAtIso = expiresAt or (now + timedelta(days=60)).isoformat()

    conn = getFeedbackDb(dbPath)
    try:
        conn.execute(
            """
            INSERT OR REPLACE INTO predictions
            (predictionId, reportId, type, prediction, direction, predictedTiming, confidence,
             verificationMethod, status, expiresAt, createdAt)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                predictionId, "rpt_vp_001", predictionType, prediction, direction,
                predictedTiming, 0.85, "财报数据", status, expiresAtIso, createdAtIso,
            ),
        )
        conn.commit()
    finally:
        conn.close()


# =============================================================================
# Mock 验证器（用于测试）
# =============================================================================
class MockCompanyVerifier(BaseVerifier):
    """Mock 公司影响验证器。"""

    def __init__(self, outcomes: Optional[Dict[str, Dict[str, Any]]] = None):
        """
        Args:
            outcomes: predictionId → actualOutcome 映射（None 则返回默认结果）
        """
        self.outcomes = outcomes or {}

    @property
    def predictionType(self) -> str:
        return "company_impact"

    def verify(self, prediction: Dict[str, Any]) -> VerificationResult:
        """返回预设的实际结果。"""
        predictionId = prediction.get("predictionId", "unknown")
        outcome = self.outcomes.get(predictionId, {
            "direction": "up",
            "magnitude": 12.0,
            "timing": "2026 Q3",
            "source": "SEC EDGAR",
        })
        return VerificationResult(
            predictionId=predictionId,
            verified=True,
            actualOutcome=outcome,
            dataSource=outcome.get("source", "mock"),
        )


class MockSupplyVerifier(BaseVerifier):
    """Mock 供给约束验证器。"""

    @property
    def predictionType(self) -> str:
        return "supply_constraint"

    def verify(self, prediction: Dict[str, Any]) -> VerificationResult:
        return VerificationResult(
            predictionId=prediction.get("predictionId", "unknown"),
            verified=True,
            actualOutcome={
                "direction": "shortage",
                "magnitude": 0.9,
                "timing": "2026 Q3",
                "source": "TrendForce",
            },
            dataSource="TrendForce",
        )


class FailingVerifier(BaseVerifier):
    """总是抛异常的验证器。"""

    @property
    def predictionType(self) -> str:
        return "tech_shift"

    def verify(self, prediction: Dict[str, Any]) -> VerificationResult:
        raise RuntimeError("验证器模拟异常")


class UnavailableDataVerifier(BaseVerifier):
    """无法获取实际数据的验证器。"""

    @property
    def predictionType(self) -> str:
        return "price_change"

    def verify(self, prediction: Dict[str, Any]) -> VerificationResult:
        return VerificationResult(
            predictionId=prediction.get("predictionId", "unknown"),
            verified=False,
            status="pending",
            reason="数据源暂不可用",
        )


# =============================================================================
# 测试 1：验证器注册表
# =============================================================================
class TestVerifierRegistry:
    """测试验证器注册表。"""

    def test_registerAndGet(self):
        """测试注册和获取验证器。"""
        registry = VerifierRegistry()
        verifier = MockCompanyVerifier()
        registry.register(verifier)

        assert registry.get("company_impact") is verifier
        assert registry.has("company_impact")
        assert "company_impact" in registry.listTypes()

    def test_unregister(self):
        """测试注销验证器。"""
        registry = VerifierRegistry()
        registry.register(MockCompanyVerifier())

        removed = registry.unregister("company_impact")
        assert isinstance(removed, MockCompanyVerifier)
        assert not registry.has("company_impact")

        # 再次注销返回 None
        assert registry.unregister("company_impact") is None

    def test_getNonExistent(self):
        """测试获取不存在的验证器。"""
        registry = VerifierRegistry()
        assert registry.get("nonexistent") is None
        assert not registry.has("nonexistent")

    def test_verifyDispatch(self):
        """测试验证分发。"""
        registry = VerifierRegistry()
        registry.register(MockCompanyVerifier())

        prediction = {
            "predictionId": "pred_001",
            "type": "company_impact",
            "direction": "up",
            "prediction": "营收增长 10%-15%",
            "predictedTiming": "2026 Q3",
        }
        result = registry.verify(prediction)

        assert result is not None
        assert result.verified is True
        assert result.actualOutcome is not None

    def test_verifyNoMatcher(self):
        """测试无匹配验证器。"""
        registry = VerifierRegistry()
        prediction = {"predictionId": "pred_001", "type": "unknown_type"}
        result = registry.verify(prediction)
        assert result is None

    def test_verifyMissingType(self):
        """测试预测缺少 type 字段。"""
        registry = VerifierRegistry()
        registry.register(MockCompanyVerifier())
        prediction = {"predictionId": "pred_001"}
        result = registry.verify(prediction)
        assert result is None

    def test_registerMultipleTypes(self):
        """测试注册多种类型的验证器。"""
        registry = VerifierRegistry()
        registry.register(MockCompanyVerifier())
        registry.register(MockSupplyVerifier())

        assert len(registry.listTypes()) == 2
        assert registry.has("company_impact")
        assert registry.has("supply_constraint")


# =============================================================================
# 测试 2：准确度计算
# =============================================================================
class TestAccuracyCalculation:
    """测试准确度计算。"""

    def test_perfectMatch(self):
        """测试完美匹配（方向/幅度/时点全对）。"""
        prediction = {
            "direction": "up",
            "prediction": "营收增长 10%-15%",
            "predictedTiming": "2026 Q3",
        }
        actual = {
            "direction": "up",
            "magnitude": 12.0,
            "timing": "2026 Q3",
        }
        result = calculateAccuracy(prediction, actual)

        assert result["direction"] == 1.0
        assert result["magnitude"] == 1.0
        assert result["timing"] == 1.0
        assert result["composite"] == 1.0
        assert result["errorType"] == "none"

    def test_directionMismatch(self):
        """测试方向错误。"""
        prediction = {
            "direction": "up",
            "prediction": "营收增长 10%-15%",
            "predictedTiming": "2026 Q3",
        }
        actual = {
            "direction": "down",
            "magnitude": 12.0,
            "timing": "2026 Q3",
        }
        result = calculateAccuracy(prediction, actual)

        assert result["direction"] == 0.0
        assert result["errorType"] == "direction"
        # 方向错但幅度时点对 → 0*0.5 + 1*0.3 + 1*0.2 = 0.5
        assert result["composite"] == 0.5

    def test_magnitudeOutOfRange(self):
        """测试幅度超出预测区间。"""
        prediction = {
            "direction": "up",
            "prediction": "营收增长 10%-15%",
            "predictedTiming": "2026 Q3",
        }
        actual = {
            "direction": "up",
            "magnitude": 25.0,  # 远超 15%
            "timing": "2026 Q3",
        }
        result = calculateAccuracy(prediction, actual)

        assert result["direction"] == 1.0
        assert result["magnitude"] < 1.0
        assert result["timing"] == 1.0
        # 方向对(0.5) + 幅度低(0.3*x) + 时点对(0.2)
        assert result["composite"] < 1.0

    def test_timingOffByOneQuarter(self):
        """测试时点差一个季度。"""
        prediction = {
            "direction": "up",
            "prediction": "营收增长 10%-15%",
            "predictedTiming": "2026 Q3",
        }
        actual = {
            "direction": "up",
            "magnitude": 12.0,
            "timing": "2026 Q4",  # 差 1 季度
        }
        result = calculateAccuracy(prediction, actual)

        assert result["timing"] == 0.75  # 1 - 1*0.25
        # 方向(0.5) + 幅度(0.3) + 时点(0.75*0.2=0.15) = 0.95
        assert result["composite"] == 0.95

    def test_timingOffByTwoQuarters(self):
        """测试时点差两个季度。"""
        prediction = {
            "direction": "up",
            "prediction": "营收增长 10%-15%",
            "predictedTiming": "2026 Q3",
        }
        actual = {
            "direction": "up",
            "magnitude": 12.0,
            "timing": "2027 Q1",  # 差 2 季度
        }
        result = calculateAccuracy(prediction, actual)

        assert result["timing"] == 0.5  # 1 - 2*0.25

    def test_noActualMagnitude(self):
        """测试无实际幅度数据。"""
        prediction = {
            "direction": "up",
            "prediction": "营收增长 10%-15%",
            "predictedTiming": "2026 Q3",
        }
        actual = {
            "direction": "up",
            "magnitude": None,
            "timing": "2026 Q3",
        }
        result = calculateAccuracy(prediction, actual)

        assert result["magnitude"] == 0.5  # 中性分

    def test_weightsSumToOne(self):
        """测试权重和为 1。"""
        from feedback.verify_predictions import WEIGHT_DIRECTION, WEIGHT_MAGNITUDE, WEIGHT_TIMING

        assert WEIGHT_DIRECTION + WEIGHT_MAGNITUDE + WEIGHT_TIMING == 1.0


# =============================================================================
# 测试 3：辅助解析函数
# =============================================================================
class TestParseHelpers:
    """测试解析辅助函数。"""

    def test_parseMagnitudeRange_range(self):
        """测试解析幅度区间。"""
        low, high = parseMagnitudeRange("营收增长 10%-15%")
        assert low == 10.0
        assert high == 15.0

    def test_parseMagnitudeRange_toKeyword(self):
        """测试解析 'to' 连接的区间。"""
        low, high = parseMagnitudeRange("+10% to +15%")
        assert low == 10.0
        assert high == 15.0

    def test_parseMagnitudeRange_single(self):
        """测试解析单个百分比。"""
        low, high = parseMagnitudeRange("增长 12%")
        assert low == 12.0
        assert high == 12.0

    def test_parseMagnitudeRange_negative(self):
        """测试解析负数区间。"""
        low, high = parseMagnitudeRange("下降 5%-10%")
        assert low == -10.0
        assert high == -5.0

    def test_parseMagnitudeRange_noMatch(self):
        """测试无法解析。"""
        low, high = parseMagnitudeRange("无百分比数据")
        assert low is None
        assert high is None

    def test_parseMagnitudeRange_empty(self):
        """测试空字符串。"""
        low, high = parseMagnitudeRange("")
        assert low is None
        assert high is None

    def test_parseQuarter_standard(self):
        """测试标准季度格式。"""
        assert parseQuarter("2026 Q3") == 2026 * 4 + 3
        assert parseQuarter("2026Q3") == 2026 * 4 + 3
        assert parseQuarter("2026 q3") == 2026 * 4 + 3

    def test_parseQuarter_monthFormat(self):
        """测试月份格式转季度。"""
        assert parseQuarter("2026-07") == 2026 * 4 + 3  # 7月 → Q3
        assert parseQuarter("2026-01") == 2026 * 4 + 1  # 1月 → Q1
        assert parseQuarter("2026-12") == 2026 * 4 + 4  # 12月 → Q4

    def test_parseQuarter_invalid(self):
        """测试无效格式。"""
        assert parseQuarter("invalid") is None
        assert parseQuarter("") is None
        assert parseQuarter(None) is None

    def test_identifyErrorType_direction(self):
        """测试识别方向错误。"""
        assert identifyErrorType("up", "down", 1.0, 1.0) == "direction"

    def test_identifyErrorType_none(self):
        """测试无错误。"""
        assert identifyErrorType("up", "up", 1.0, 1.0) == "none"

    def test_identifyErrorType_magnitude(self):
        """测试幅度错误。"""
        assert identifyErrorType("up", "up", 0.4, 1.0) == "magnitude_under"
        assert identifyErrorType("up", "up", 0.2, 1.0) == "magnitude_over"

    def test_identifyErrorType_timing(self):
        """测试时点错误。"""
        assert identifyErrorType("up", "up", 1.0, 0.4) == "timing_late"
        assert identifyErrorType("up", "up", 1.0, 0.2) == "timing_early"


# =============================================================================
# 测试 4：预测验证引擎
# =============================================================================
class TestPredictionVerifier:
    """测试预测验证引擎。"""

    def test_findPendingPredictions(self, tmp_path):
        """测试查询待验证预测。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)

        # 插入 30 天前创建的 pending 预测
        insertTestPrediction(dbPath, "pred_001", createdAt=(datetime.now(timezone.utc) - timedelta(days=30)).isoformat())
        insertTestPrediction(dbPath, "pred_002", createdAt=(datetime.now(timezone.utc) - timedelta(days=20)).isoformat())

        # 插入 3 天前创建的 pending 预测（不满足最小年龄 7 天）
        insertTestPrediction(dbPath, "pred_003", createdAt=(datetime.now(timezone.utc) - timedelta(days=3)).isoformat())

        # 插入已验证的预测
        insertTestPrediction(dbPath, "pred_004", status="verified")

        registry = VerifierRegistry()
        verifier = PredictionVerifier(dbPath=dbPath, registry=registry)
        pending = verifier.findPendingPredictions(minAgeDays=7)

        ids = {p["predictionId"] for p in pending}
        assert "pred_001" in ids
        assert "pred_002" in ids
        assert "pred_003" not in ids  # 年龄不足
        assert "pred_004" not in ids  # 非 pending

    def test_findPendingPredictions_expired(self, tmp_path):
        """测试已过期的预测不进入验证队列。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)

        # 已过期的预测
        insertTestPrediction(
            dbPath, "pred_expired",
            createdAt=(datetime.now(timezone.utc) - timedelta(days=30)).isoformat(),
            expiresAt=(datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
        )

        registry = VerifierRegistry()
        verifier = PredictionVerifier(dbPath=dbPath, registry=registry)
        pending = verifier.findPendingPredictions(minAgeDays=7)

        assert len(pending) == 0

    def test_verifyPrediction_success(self, tmp_path):
        """测试成功验证预测。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)
        insertTestPrediction(dbPath, "pred_001", direction="up", prediction="营收增长 10%-15%")

        registry = VerifierRegistry()
        registry.register(MockCompanyVerifier({
            "pred_001": {"direction": "up", "magnitude": 12.0, "timing": "2026 Q3", "source": "SEC"},
        }))

        verifier = PredictionVerifier(dbPath=dbPath, registry=registry)
        prediction = verifier.findPendingPredictions()[0]
        result = verifier.verifyPrediction(prediction)

        assert result.verified is True
        assert result.status == "verified"  # 完美匹配 → accuracy=1.0 > 0.6
        assert result.accuracy == 1.0
        assert result.directionAccuracy == 1.0
        assert result.dataSource == "SEC"

    def test_verifyPrediction_falsified(self, tmp_path):
        """测试预测被证伪。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)
        insertTestPrediction(dbPath, "pred_001", direction="up", prediction="营收增长 10%-15%")

        registry = VerifierRegistry()
        registry.register(MockCompanyVerifier({
            "pred_001": {"direction": "down", "magnitude": -5.0, "timing": "2027 Q1", "source": "SEC"},
        }))

        verifier = PredictionVerifier(dbPath=dbPath, registry=registry)
        prediction = verifier.findPendingPredictions()[0]
        result = verifier.verifyPrediction(prediction)

        assert result.verified is True
        assert result.status == "falsified"  # 方向错 + 幅度差 + 时点差
        assert result.accuracy < ACCURACY_THRESHOLD
        assert result.errorType == "direction"

    def test_verifyPrediction_noVerifier(self, tmp_path):
        """测试无匹配验证器。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)
        insertTestPrediction(dbPath, "pred_001", predictionType="unknown_type")

        registry = VerifierRegistry()
        verifier = PredictionVerifier(dbPath=dbPath, registry=registry)
        prediction = verifier.findPendingPredictions()[0]
        result = verifier.verifyPrediction(prediction)

        assert result.verified is False
        assert result.status == "pending"
        assert "无匹配验证器" in (result.reason or "")

    def test_verifyPrediction_verifierException(self, tmp_path):
        """测试验证器抛异常。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)
        insertTestPrediction(dbPath, "pred_001", predictionType="tech_shift")

        registry = VerifierRegistry()
        registry.register(FailingVerifier())

        verifier = PredictionVerifier(dbPath=dbPath, registry=registry)
        prediction = verifier.findPendingPredictions()[0]
        result = verifier.verifyPrediction(prediction)

        assert result.verified is False
        assert result.status == "pending"
        assert "验证器异常" in (result.reason or "")

    def test_verifyPrediction_dataUnavailable(self, tmp_path):
        """测试数据源不可用。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)
        insertTestPrediction(dbPath, "pred_001", predictionType="price_change")

        registry = VerifierRegistry()
        registry.register(UnavailableDataVerifier())

        verifier = PredictionVerifier(dbPath=dbPath, registry=registry)
        prediction = verifier.findPendingPredictions()[0]
        result = verifier.verifyPrediction(prediction)

        assert result.verified is False
        assert result.status == "pending"
        assert "数据源暂不可用" in (result.reason or "")

    def test_verifyPrediction_expired(self, tmp_path):
        """测试已过期预测（findPendingPredictions 已过滤，但 verifyPrediction 也检查）。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)

        # 手动插入一个已过期但 status 仍为 pending 的预测（绕过 findPendingPredictions）
        insertTestReport(dbPath, "rpt_vp_001")
        conn = getFeedbackDb(dbPath)
        try:
            conn.execute(
                """
                INSERT INTO predictions
                (predictionId, reportId, type, prediction, direction, predictedTiming, confidence,
                 verificationMethod, status, expiresAt, createdAt)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "pred_expired_001", "rpt_vp_001", "company_impact", "测试", "up",
                    "2026 Q3", 0.8, "财报", "pending",
                    (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),  # 已过期
                    (datetime.now(timezone.utc) - timedelta(days=30)).isoformat(),
                ),
            )
            conn.commit()
        finally:
            conn.close()

        registry = VerifierRegistry()
        registry.register(MockCompanyVerifier())

        verifier = PredictionVerifier(dbPath=dbPath, registry=registry)
        # 直接调用 verifyPrediction（绕过 findPendingPredictions）
        prediction = {
            "predictionId": "pred_expired_001",
            "type": "company_impact",
            "direction": "up",
            "expiresAt": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
        }
        result = verifier.verifyPrediction(prediction)

        assert result.verified is False
        assert result.status == "expired"

    def test_updatePredictionStatus(self, tmp_path):
        """测试更新预测状态。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)
        insertTestPrediction(dbPath, "pred_001")

        registry = VerifierRegistry()
        verifier = PredictionVerifier(dbPath=dbPath, registry=registry)

        result = VerificationResult(
            predictionId="pred_001",
            verified=True,
            actualOutcome={"direction": "up", "magnitude": 12.0},
            accuracy=0.85,
            status="verified",
            verifiedAt=datetime.now(timezone.utc).isoformat(),
        )

        success = verifier.updatePredictionStatus("pred_001", result)
        assert success is True

        # 验证数据库已更新
        conn = getFeedbackDb(dbPath)
        try:
            row = conn.execute(
                "SELECT * FROM predictions WHERE predictionId = ?",
                ("pred_001",),
            ).fetchone()
            assert row["status"] == "verified"
            assert row["accuracyScore"] == 0.85
            assert row["verifiedAt"] is not None
        finally:
            conn.close()

    def test_runVerification_fullFlow(self, tmp_path):
        """测试完整验证流程。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)

        # 插入 3 个预测
        insertTestPrediction(dbPath, "pred_001", direction="up", prediction="营收增长 10%-15%")
        insertTestPrediction(dbPath, "pred_002", direction="down", prediction="营收下降 5%-10%")
        insertTestPrediction(dbPath, "pred_003", predictionType="tech_shift")

        registry = VerifierRegistry()
        registry.register(MockCompanyVerifier({
            "pred_001": {"direction": "up", "magnitude": 12.0, "timing": "2026 Q3"},  # verified
            "pred_002": {"direction": "up", "magnitude": 8.0, "timing": "2026 Q3"},   # falsified（方向错）
        }))
        registry.register(FailingVerifier())  # tech_shift 会抛异常

        verifier = PredictionVerifier(dbPath=dbPath, registry=registry)
        summary = verifier.runVerification()

        assert summary.total == 3
        assert summary.verified == 1  # pred_001
        assert summary.falsified == 1  # pred_002
        assert summary.errors == 1  # pred_003 (FailingVerifier)
        assert summary.durationSeconds > 0

        # 验证数据库状态已更新
        conn = getFeedbackDb(dbPath)
        try:
            row1 = conn.execute("SELECT status, accuracyScore FROM predictions WHERE predictionId = ?", ("pred_001",)).fetchone()
            assert row1["status"] == "verified"
            assert row1["accuracyScore"] is not None

            row2 = conn.execute("SELECT status, accuracyScore FROM predictions WHERE predictionId = ?", ("pred_002",)).fetchone()
            assert row2["status"] == "falsified"

            row3 = conn.execute("SELECT status FROM predictions WHERE predictionId = ?", ("pred_003",)).fetchone()
            assert row3["status"] == "pending"  # 异常不更新
        finally:
            conn.close()

    def test_runVerification_noPending(self, tmp_path):
        """测试无待验证预测。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)

        registry = VerifierRegistry()
        verifier = PredictionVerifier(dbPath=dbPath, registry=registry)
        summary = verifier.runVerification()

        assert summary.total == 0
        assert summary.verified == 0
        assert summary.durationSeconds > 0


# =============================================================================
# 测试 5：干跑模式
# =============================================================================
class TestDryRun:
    """测试干跑模式。"""

    def test_dryRun_doesNotUpdateDb(self, tmp_path):
        """测试干跑模式不更新数据库。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)
        insertTestPrediction(dbPath, "pred_001", direction="up", prediction="营收增长 10%-15%")

        registry = VerifierRegistry()
        registry.register(MockCompanyVerifier({
            "pred_001": {"direction": "up", "magnitude": 12.0, "timing": "2026 Q3"},
        }))

        verifier = PredictionVerifier(dbPath=dbPath, registry=registry)
        summary = verifier.runVerification(dryRun=True)

        assert summary.total == 1
        assert summary.verified == 1

        # 验证数据库未更新
        conn = getFeedbackDb(dbPath)
        try:
            row = conn.execute("SELECT status FROM predictions WHERE predictionId = ?", ("pred_001",)).fetchone()
            assert row["status"] == "pending"  # 仍为 pending
        finally:
            conn.close()

    def test_dryRun_stillCalculatesAccuracy(self, tmp_path):
        """测试干跑模式仍计算准确度。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)
        insertTestPrediction(dbPath, "pred_001", direction="up", prediction="营收增长 10%-15%")

        registry = VerifierRegistry()
        registry.register(MockCompanyVerifier({
            "pred_001": {"direction": "up", "magnitude": 12.0, "timing": "2026 Q3"},
        }))

        verifier = PredictionVerifier(dbPath=dbPath, registry=registry)
        summary = verifier.runVerification(dryRun=True)

        result = summary.results[0]
        assert result.accuracy == 1.0
        assert result.status == "verified"


# =============================================================================
# 测试 6：模块级入口
# =============================================================================
class TestModuleEntry:
    """测试模块级入口函数。"""

    def test_verifyPredictions_entry(self, tmp_path):
        """测试 verifyPredictions 模块入口。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)
        insertTestPrediction(dbPath, "pred_001", direction="up", prediction="营收增长 10%-15%")

        registry = VerifierRegistry()
        registry.register(MockCompanyVerifier({
            "pred_001": {"direction": "up", "magnitude": 12.0, "timing": "2026 Q3"},
        }))

        summary = verifyPredictions(dbPath=dbPath, registry=registry, dryRun=False)

        assert summary.total == 1
        assert summary.verified == 1

    def test_verifyPredictions_dryRunEntry(self, tmp_path):
        """测试 verifyPredictions 干跑入口。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)
        insertTestPrediction(dbPath, "pred_001")

        registry = VerifierRegistry()
        registry.register(MockCompanyVerifier())

        summary = verifyPredictions(dbPath=dbPath, registry=registry, dryRun=True)

        assert summary.total == 1
        # 数据库不应更新
        conn = getFeedbackDb(dbPath)
        try:
            row = conn.execute("SELECT status FROM predictions WHERE predictionId = ?", ("pred_001",)).fetchone()
            assert row["status"] == "pending"
        finally:
            conn.close()

    def test_verifyPredictions_autoInitDb(self, tmp_path):
        """测试 verifyPredictions 自动初始化数据库。"""
        dbPath = str(tmp_path / "new.db")
        # 不手动调用 initFeedbackDb，verifyPredictions 应自动初始化
        summary = verifyPredictions(dbPath=dbPath, dryRun=True)

        assert summary.total == 0
        # 数据库文件应已创建
        import os
        assert os.path.exists(dbPath)


# =============================================================================
# 测试 7：VerificationResult 数据类
# =============================================================================
class TestVerificationResult:
    """测试 VerificationResult 数据类。"""

    def test_toDict(self):
        """测试转换为字典。"""
        result = VerificationResult(
            predictionId="pred_001",
            verified=True,
            actualOutcome={"direction": "up"},
            accuracy=0.85,
            status="verified",
            dataSource="SEC EDGAR",
        )
        d = result.toDict()

        assert d["predictionId"] == "pred_001"
        assert d["verified"] is True
        assert d["accuracy"] == 0.85
        assert d["status"] == "verified"
        assert d["actualOutcome"] == {"direction": "up"}

    def test_defaults(self):
        """测试默认值。"""
        result = VerificationResult(predictionId="pred_001", verified=False)

        assert result.accuracy is None
        assert result.errorType == "none"
        assert result.status == "pending"
        assert result.actualOutcome is None
