"""
Layer 5 预测验证端到端集成测试（T11.9）。

覆盖完整验证流程：
  1. 创建预测项 → 数据库
  2. 注册验证器 → VerifierRegistry
  3. 运行验证引擎 → PredictionVerifier.runVerification()
  4. 状态更新 → PredictionStatusUpdater
  5. 统计刷新 → AccuracyStatsRefresher
  6. 统计查询 → 验证结果正确

测试类：
  - TestEndToEndVerification: 端到端验证流程
  - TestFullPipelineIntegration: 完整管道集成
  - TestDryRunIntegration: 干跑模式集成
  - TestMultiTypeVerification: 多类型混合验证
  - TestStatsAfterVerification: 验证后统计刷新
"""

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import pytest

from feedback.accuracy_calculator import AccuracyCalculator
from feedback.accuracy_stats import AccuracyStatsRefresher
from feedback.status_updater import (
    PREDICTION_STATUS_EXPIRED,
    PREDICTION_STATUS_FALSIFIED,
    PREDICTION_STATUS_PENDING,
    PREDICTION_STATUS_VERIFIED,
    PredictionStatusUpdater,
)
from feedback.verifiers import (
    BaseVerifier,
    VerificationResult,
    VerifierRegistry,
)
from feedback.verify_predictions import (
    DEFAULT_MIN_AGE_DAYS,
    PredictionVerifier,
    VerificationSummary,
    verifyPredictions,
)


# =============================================================================
# 测试辅助
# =============================================================================
def createTestDb(dbPath: str) -> None:
    """创建测试数据库（包含完整 reports 表结构以兼容 report_engine schema）。"""
    conn = sqlite3.connect(dbPath)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS reports (
                reportId           TEXT PRIMARY KEY,
                reportType         TEXT NOT NULL DEFAULT 'daily',
                title              TEXT NOT NULL,
                markdown           TEXT NOT NULL DEFAULT '',
                html               TEXT,
                triggerEventId     TEXT,
                deltas             TEXT NOT NULL DEFAULT '[]',
                overallScore       REAL NOT NULL DEFAULT 0.0,
                overallConfidence  REAL NOT NULL DEFAULT 0.0,
                templateVersion    TEXT NOT NULL DEFAULT '1.0',
                generatedAt        TEXT NOT NULL,
                generatedBy        TEXT NOT NULL DEFAULT 'system',
                status             TEXT NOT NULL DEFAULT 'published'
            );
            INSERT INTO reports (reportId, title, markdown, deltas, generatedAt)
            VALUES ('rpt_001', '测试报告', '', '[]', '2026-06-01T00:00:00+00:00');

            CREATE TABLE IF NOT EXISTS predictions (
                predictionId       TEXT PRIMARY KEY,
                reportId           TEXT NOT NULL,
                type               TEXT NOT NULL,
                prediction         TEXT NOT NULL,
                direction          TEXT,
                predictedTiming    TEXT,
                confidence         REAL NOT NULL,
                verificationMethod TEXT,
                status             TEXT NOT NULL DEFAULT 'pending',
                actualOutcome      TEXT,
                accuracyScore      REAL,
                verifiedAt         TEXT,
                expiresAt          TEXT NOT NULL,
                createdAt          TEXT NOT NULL,
                FOREIGN KEY (reportId) REFERENCES reports(reportId)
            );
            """
        )
        conn.commit()
    finally:
        conn.close()


def insertPrediction(
    dbPath: str,
    predictionId: str,
    type: str = "company_impact",
    prediction: str = "NVIDIA 营收增长 10%-15%",
    direction: str = "up",
    predictedTiming: str = "2026 Q3",
    confidence: float = 0.8,
    status: str = "pending",
    createdAt: Optional[str] = None,
    expiresAt: Optional[str] = None,
    daysAgo: int = 10,
) -> None:
    """插入测试预测项。

    Args:
        daysAgo: 创建时间距今天数（默认 10 天，超过 minAgeDays=7）
    """
    now = datetime.now(timezone.utc)
    if createdAt is None:
        createdAt = (now - timedelta(days=daysAgo)).isoformat()
    if expiresAt is None:
        expiresAt = (now + timedelta(days=90)).isoformat()

    conn = sqlite3.connect(dbPath)
    try:
        conn.execute(
            """
            INSERT INTO predictions (
                predictionId, reportId, type, prediction, direction,
                predictedTiming, confidence, verificationMethod,
                status, actualOutcome, accuracyScore, verifiedAt,
                expiresAt, createdAt
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                predictionId, "rpt_001", type, prediction, direction,
                predictedTiming, confidence, "财报数据",
                status, None, None, None,
                expiresAt, createdAt,
            ),
        )
        conn.commit()
    finally:
        conn.close()


class MockCompanyVerifier(BaseVerifier):
    """Mock 公司影响验证器。"""

    @property
    def predictionType(self) -> str:
        return "company_impact"

    def verify(self, prediction: Dict[str, Any]) -> VerificationResult:
        predId = prediction.get("predictionId", "unknown")
        return VerificationResult(
            predictionId=predId,
            verified=True,
            actualOutcome={"direction": "up", "magnitude": 12.0, "timing": "2026 Q3"},
            accuracy=0.85,
            directionAccuracy=1.0,
            magnitudeAccuracy=0.8,
            timingAccuracy=1.0,
            errorType="none",
            status="verified",
            reason="Mock 验证通过",
            verifiedAt=datetime.now(timezone.utc).isoformat(),
            dataSource="mock",
        )

    def canVerify(self, prediction: Dict[str, Any]) -> bool:
        return prediction.get("type") == "company_impact"


class MockSupplyVerifier(BaseVerifier):
    """Mock 供给约束验证器。"""

    @property
    def predictionType(self) -> str:
        return "supply_constraint"

    def verify(self, prediction: Dict[str, Any]) -> VerificationResult:
        predId = prediction.get("predictionId", "unknown")
        return VerificationResult(
            predictionId=predId,
            verified=False,
            actualOutcome={"direction": "oversupply", "magnitude": -5.0, "timing": "2026 Q3"},
            accuracy=0.3,
            directionAccuracy=0.0,
            magnitudeAccuracy=0.4,
            timingAccuracy=1.0,
            errorType="direction",
            status="falsified",
            reason="Mock 验证失败",
            verifiedAt=datetime.now(timezone.utc).isoformat(),
            dataSource="mock",
        )

    def canVerify(self, prediction: Dict[str, Any]) -> bool:
        return prediction.get("type") == "supply_constraint"


class MockTechVerifier(BaseVerifier):
    """Mock 技术切换验证器。"""

    @property
    def predictionType(self) -> str:
        return "tech_shift"

    def verify(self, prediction: Dict[str, Any]) -> VerificationResult:
        predId = prediction.get("predictionId", "unknown")
        return VerificationResult(
            predictionId=predId,
            verified=True,
            actualOutcome={"direction": "transition", "magnitude": 50.0, "timing": "2026 Q3"},
            accuracy=0.9,
            directionAccuracy=1.0,
            magnitudeAccuracy=1.0,
            timingAccuracy=0.75,
            errorType="none",
            status="verified",
            reason="Mock 技术切换验证通过",
            verifiedAt=datetime.now(timezone.utc).isoformat(),
            dataSource="mock",
        )

    def canVerify(self, prediction: Dict[str, Any]) -> bool:
        return prediction.get("type") == "tech_shift"


def createRegistry() -> VerifierRegistry:
    """创建包含所有 Mock 验证器的注册表。"""
    registry = VerifierRegistry()
    registry.register(MockCompanyVerifier())
    registry.register(MockSupplyVerifier())
    registry.register(MockTechVerifier())
    return registry


@pytest.fixture
def tempDb(tmp_path) -> str:
    """创建临时测试数据库。"""
    dbPath = str(tmp_path / "test_integration.db")
    createTestDb(dbPath)
    return dbPath


@pytest.fixture
def registry() -> VerifierRegistry:
    """创建验证器注册表。"""
    return createRegistry()


@pytest.fixture
def verifier(tempDb, registry) -> PredictionVerifier:
    """创建预测验证引擎。"""
    return PredictionVerifier(dbPath=tempDb, registry=registry)


@pytest.fixture
def statusUpdater(tempDb) -> PredictionStatusUpdater:
    """创建状态更新器。"""
    return PredictionStatusUpdater(dbPath=tempDb)


@pytest.fixture
def statsRefresher(tempDb) -> AccuracyStatsRefresher:
    """创建统计刷新器。"""
    r = AccuracyStatsRefresher(dbPath=tempDb)
    r.initStatsTables()
    return r


# =============================================================================
# 测试 1：端到端验证流程
# =============================================================================
class TestEndToEndVerification:
    """端到端验证流程测试。"""

    def test_singlePrediction_verified(self, tempDb, verifier, statusUpdater):
        """测试单条预测验证通过。"""
        insertPrediction(tempDb, "pred_001", type="company_impact")

        # 运行验证
        summary = verifier.runVerification(minAgeDays=7)

        assert summary.total == 1
        assert summary.verified == 1
        assert summary.falsified == 0

        # 验证状态已更新
        status = statusUpdater.getPredictionStatus("pred_001")
        assert status["status"] == "verified"
        # verifyPrediction 会重新计算准确度（方向+幅度+时点都匹配 → 1.0）
        assert status["accuracyScore"] == 1.0
        assert status["actualOutcome"] is not None
        assert status["verifiedAt"] is not None

    def test_singlePrediction_falsified(self, tempDb, verifier, statusUpdater):
        """测试单条预测验证失败。"""
        insertPrediction(
            tempDb, "pred_001",
            type="supply_constraint",
            prediction="HBM 供给紧缺",
            direction="shortage",
        )

        summary = verifier.runVerification(minAgeDays=7)

        assert summary.total == 1
        assert summary.falsified == 1

        status = statusUpdater.getPredictionStatus("pred_001")
        assert status["status"] == "falsified"
        # MockSupplyVerifier 返回 verified=False，verifyPrediction 直接使用 Mock 的 accuracy=0.3
        assert status["accuracyScore"] == 0.3

    def test_multiplePredictions_mixedResults(self, tempDb, verifier, statusUpdater):
        """测试多条预测混合结果。"""
        insertPrediction(tempDb, "pred_001", type="company_impact")
        insertPrediction(
            tempDb, "pred_002",
            type="supply_constraint",
            prediction="HBM 供给紧缺",
            direction="shortage",
        )
        insertPrediction(
            tempDb, "pred_003",
            type="tech_shift",
            prediction="HBM: HBM3 → HBM3e",
            direction="transition",
        )

        summary = verifier.runVerification(minAgeDays=7)

        assert summary.total == 3
        assert summary.verified == 2  # company_impact + tech_shift
        assert summary.falsified == 1  # supply_constraint

    def test_verificationUpdatesActualOutcome(self, tempDb, verifier, statusUpdater):
        """测试验证更新实际结果。"""
        insertPrediction(tempDb, "pred_001", type="company_impact")

        verifier.runVerification(minAgeDays=7)

        status = statusUpdater.getPredictionStatus("pred_001")
        outcome = status["actualOutcome"]
        assert outcome is not None
        assert "direction" in outcome
        assert "magnitude" in outcome

    def test_verificationUpdatesAccuracyScore(self, tempDb, verifier, statusUpdater):
        """测试验证更新准确度分数。"""
        insertPrediction(tempDb, "pred_001", type="company_impact")

        verifier.runVerification(minAgeDays=7)

        status = statusUpdater.getPredictionStatus("pred_001")
        assert status["accuracyScore"] is not None
        assert 0 <= status["accuracyScore"] <= 1.0


# =============================================================================
# 测试 2：完整管道集成
# =============================================================================
class TestFullPipelineIntegration:
    """完整管道集成测试：验证 → 状态更新 → 统计刷新。"""

    def test_pipeline_verifyUpdateRefresh(self, tempDb, verifier, statusUpdater, statsRefresher):
        """测试完整管道：验证 → 更新 → 刷新统计。"""
        # 1. 创建预测（daysAgo=0 确保在当前周内，便于 weekly 统计）
        insertPrediction(tempDb, "pred_001", type="company_impact", daysAgo=0)
        insertPrediction(
            tempDb, "pred_002",
            type="supply_constraint",
            prediction="HBM 供给紧缺",
            direction="shortage",
            daysAgo=0,
        )

        # 2. 运行验证
        summary = verifier.runVerification(minAgeDays=0)
        assert summary.total == 2
        assert summary.verified == 1
        assert summary.falsified == 1

        # 3. 验证状态更新
        status1 = statusUpdater.getPredictionStatus("pred_001")
        status2 = statusUpdater.getPredictionStatus("pred_002")
        assert status1["status"] == "verified"
        assert status2["status"] == "falsified"

        # 4. 刷新统计
        count = statsRefresher.refreshPredictionStats()
        assert count >= 1  # 至少 1 种类型

        # 5. 查询统计
        stats = statsRefresher.getPredictionStats(period="weekly")
        assert len(stats) > 0

        # 验证统计包含正确数据
        companyStats = [s for s in stats if s["predictionType"] == "company_impact"]
        assert len(companyStats) == 1
        assert companyStats[0]["verifiedCount"] == 1

    def test_pipeline_withErrorTypeStats(self, tempDb, verifier, statsRefresher):
        """测试管道包含错误类型统计。"""
        insertPrediction(tempDb, "pred_001", type="company_impact", daysAgo=0)
        insertPrediction(
            tempDb, "pred_002",
            type="supply_constraint",
            prediction="HBM 供给紧缺",
            direction="shortage",
            daysAgo=0,
        )

        # 验证
        verifier.runVerification(minAgeDays=0)

        # 刷新错误类型统计
        count = statsRefresher.refreshErrorTypeStats()
        assert count >= 1

        # 查询错误类型统计
        errorStats = statsRefresher.getErrorTypeStats(period="weekly")
        assert len(errorStats) > 0

        # 应该有 "none"（company_impact 验证通过）和 "direction"（supply_constraint 验证失败）
        errorTypes = {s["errorType"] for s in errorStats}
        assert "none" in errorTypes
        assert "direction" in errorTypes

    def test_pipeline_statusCounts(self, tempDb, verifier, statusUpdater):
        """测试管道后的状态计数。"""
        insertPrediction(tempDb, "pred_001", type="company_impact")
        insertPrediction(
            tempDb, "pred_002",
            type="supply_constraint",
            prediction="HBM 供给紧缺",
            direction="shortage",
        )
        insertPrediction(tempDb, "pred_003", type="company_impact")

        verifier.runVerification(minAgeDays=7)

        counts = statusUpdater.getStatusCounts()
        assert counts["verified"] == 2  # pred_001 + pred_003
        assert counts["falsified"] == 1  # pred_002
        assert counts["pending"] == 0

    def test_pipeline_accuracyStats(self, tempDb, verifier, statusUpdater):
        """测试管道后的准确度统计。"""
        insertPrediction(tempDb, "pred_001", type="company_impact")
        insertPrediction(
            tempDb, "pred_002",
            type="supply_constraint",
            prediction="HBM 供给紧缺",
            direction="shortage",
        )

        verifier.runVerification(minAgeDays=7)

        stats = statusUpdater.getAccuracyStats()
        assert stats["total"] == 2
        assert stats["verified"] == 1
        assert stats["falsified"] == 1
        assert 0 < stats["avgAccuracy"] < 1.0


# =============================================================================
# 测试 3：干跑模式集成
# =============================================================================
class TestDryRunIntegration:
    """干跑模式集成测试。"""

    def test_dryRun_noDatabaseUpdate(self, tempDb, verifier, statusUpdater):
        """测试干跑模式不更新数据库。"""
        insertPrediction(tempDb, "pred_001", type="company_impact")

        summary = verifier.runVerification(minAgeDays=7, dryRun=True)

        assert summary.total == 1
        assert summary.verified == 1

        # 数据库不应更新
        status = statusUpdater.getPredictionStatus("pred_001")
        assert status["status"] == "pending"
        assert status["accuracyScore"] is None

    def test_dryRun_calculatesAccuracy(self, tempDb, verifier):
        """测试干跑模式仍计算准确度。"""
        insertPrediction(tempDb, "pred_001", type="company_impact")

        summary = verifier.runVerification(minAgeDays=7, dryRun=True)

        assert len(summary.results) == 1
        result = summary.results[0]
        assert result.accuracy > 0
        assert result.status == "verified"

    def test_dryRun_multiplePredictions(self, tempDb, verifier, statusUpdater):
        """测试干跑模式多条预测。"""
        insertPrediction(tempDb, "pred_001", type="company_impact")
        insertPrediction(
            tempDb, "pred_002",
            type="supply_constraint",
            prediction="HBM 供给紧缺",
            direction="shortage",
        )

        summary = verifier.runVerification(minAgeDays=7, dryRun=True)

        assert summary.total == 2
        # 数据库不应更新
        for predId in ["pred_001", "pred_002"]:
            status = statusUpdater.getPredictionStatus(predId)
            assert status["status"] == "pending"


# =============================================================================
# 测试 4：多类型混合验证
# =============================================================================
class TestMultiTypeVerification:
    """多类型混合验证测试。"""

    def test_allThreeTypes(self, tempDb, verifier, statusUpdater):
        """测试三种类型同时验证。"""
        insertPrediction(tempDb, "pred_001", type="company_impact")
        insertPrediction(
            tempDb, "pred_002",
            type="supply_constraint",
            prediction="HBM 供给紧缺",
            direction="shortage",
        )
        insertPrediction(
            tempDb, "pred_003",
            type="tech_shift",
            prediction="HBM: HBM3 → HBM3e",
            direction="transition",
        )

        summary = verifier.runVerification(minAgeDays=7)

        assert summary.total == 3
        assert summary.verified == 2  # company_impact + tech_shift
        assert summary.falsified == 1  # supply_constraint

        # 验证各类型状态
        assert statusUpdater.getPredictionStatus("pred_001")["status"] == "verified"
        assert statusUpdater.getPredictionStatus("pred_002")["status"] == "falsified"
        assert statusUpdater.getPredictionStatus("pred_003")["status"] == "verified"

    def test_multipleSameType(self, tempDb, verifier, statusUpdater):
        """测试同类型多条预测。"""
        insertPrediction(tempDb, "pred_001", type="company_impact", prediction="NVIDIA 增长")
        insertPrediction(tempDb, "pred_002", type="company_impact", prediction="AMD 增长")
        insertPrediction(tempDb, "pred_003", type="company_impact", prediction="Intel 增长")

        summary = verifier.runVerification(minAgeDays=7)

        assert summary.total == 3
        assert summary.verified == 3

        for predId in ["pred_001", "pred_002", "pred_003"]:
            status = statusUpdater.getPredictionStatus(predId)
            assert status["status"] == "verified"

    def test_minAgeFilter(self, tempDb, verifier, statusUpdater):
        """测试最小年龄过滤。"""
        now = datetime.now(timezone.utc)
        # pred_001: 10 天前创建（超过 7 天）
        insertPrediction(
            tempDb, "pred_001", type="company_impact",
            createdAt=(now - timedelta(days=10)).isoformat(),
        )
        # pred_002: 3 天前创建（未超过 7 天）
        insertPrediction(
            tempDb, "pred_002", type="company_impact",
            createdAt=(now - timedelta(days=3)).isoformat(),
        )

        summary = verifier.runVerification(minAgeDays=7)

        assert summary.total == 1  # 只有 pred_001
        assert statusUpdater.getPredictionStatus("pred_001")["status"] == "verified"
        assert statusUpdater.getPredictionStatus("pred_002")["status"] == "pending"

    def test_expiredPredictionSkipped(self, tempDb, verifier, statusUpdater):
        """测试过期预测被跳过。"""
        now = datetime.now(timezone.utc)
        # pred_001: 已过期
        insertPrediction(
            tempDb, "pred_001", type="company_impact",
            expiresAt=(now - timedelta(days=1)).isoformat(),
            createdAt=(now - timedelta(days=10)).isoformat(),
        )
        # pred_002: 未过期
        insertPrediction(tempDb, "pred_002", type="company_impact")

        summary = verifier.runVerification(minAgeDays=7)

        # 过期预测应被标记为 expired 或跳过
        assert summary.total >= 1
        # pred_002 应该被验证
        assert statusUpdater.getPredictionStatus("pred_002")["status"] == "verified"


# =============================================================================
# 测试 5：验证后统计刷新
# =============================================================================
class TestStatsAfterVerification:
    """验证后统计刷新测试。"""

    def test_refreshAfterVerification(self, tempDb, verifier, statsRefresher):
        """测试验证后刷新统计。"""
        insertPrediction(tempDb, "pred_001", type="company_impact", daysAgo=0)
        insertPrediction(
            tempDb, "pred_002",
            type="supply_constraint",
            prediction="HBM 供给紧缺",
            direction="shortage",
            daysAgo=0,
        )
        insertPrediction(
            tempDb, "pred_003",
            type="tech_shift",
            prediction="HBM: HBM3 → HBM3e",
            direction="transition",
            daysAgo=0,
        )

        # 验证
        verifier.runVerification(minAgeDays=0)

        # 刷新统计
        count = statsRefresher.refreshPredictionStats()
        assert count == 3  # 3 种类型

        # 查询各类型统计
        companyStats = statsRefresher.getPredictionStats("company_impact", "weekly")
        assert len(companyStats) == 1
        assert companyStats[0]["verifiedCount"] == 1
        assert companyStats[0]["falsifiedCount"] == 0
        assert companyStats[0]["accuracyRate"] == 1.0

        supplyStats = statsRefresher.getPredictionStats("supply_constraint", "weekly")
        assert len(supplyStats) == 1
        assert supplyStats[0]["verifiedCount"] == 0
        assert supplyStats[0]["falsifiedCount"] == 1
        assert supplyStats[0]["accuracyRate"] == 0.0

        techStats = statsRefresher.getPredictionStats("tech_shift", "weekly")
        assert len(techStats) == 1
        assert techStats[0]["verifiedCount"] == 1

    def test_latestAccuracyRate(self, tempDb, verifier, statsRefresher):
        """测试获取最新准确率。"""
        insertPrediction(tempDb, "pred_001", type="company_impact", daysAgo=0)
        insertPrediction(tempDb, "pred_002", type="company_impact", daysAgo=0)

        verifier.runVerification(minAgeDays=0)
        statsRefresher.refreshPredictionStats()

        rate = statsRefresher.getLatestAccuracyRate("company_impact", "weekly")
        assert rate is not None
        assert rate == 1.0  # 2/2 验证通过

    def test_refreshAll_afterVerification(self, tempDb, verifier, statsRefresher):
        """测试验证后刷新所有统计。"""
        insertPrediction(tempDb, "pred_001", type="company_impact", daysAgo=0)
        insertPrediction(
            tempDb, "pred_002",
            type="supply_constraint",
            prediction="HBM 供给紧缺",
            direction="shortage",
            daysAgo=0,
        )

        verifier.runVerification(minAgeDays=0)

        results = statsRefresher.refreshAll()
        assert results["weeklyPrediction"] >= 1
        assert results["weeklyErrorType"] >= 1
        assert results["monthlyPrediction"] >= 1
        assert results["monthlyErrorType"] >= 1

    def test_errorTypeStats_afterVerification(self, tempDb, verifier, statsRefresher):
        """测试验证后错误类型统计。"""
        insertPrediction(tempDb, "pred_001", type="company_impact", daysAgo=0)  # verified, errorType=none
        insertPrediction(
            tempDb, "pred_002",
            type="supply_constraint",
            prediction="HBM 供给紧缺",
            direction="shortage",
            daysAgo=0,
        )  # falsified, errorType=direction

        verifier.runVerification(minAgeDays=0)
        statsRefresher.refreshErrorTypeStats()

        stats = statsRefresher.getErrorTypeStats("weekly")
        errorTypes = {s["errorType"] for s in stats}
        assert "none" in errorTypes
        assert "direction" in errorTypes

    def test_refreshLog_afterRefresh(self, tempDb, verifier, statsRefresher):
        """测试刷新日志记录。"""
        insertPrediction(tempDb, "pred_001", type="company_impact")

        verifier.runVerification(minAgeDays=7)
        statsRefresher.refreshPredictionStats()

        logs = statsRefresher.getRefreshLog()
        assert len(logs) >= 1
        assert logs[0]["status"] == "success"


# =============================================================================
# 测试 6：模块级入口集成
# =============================================================================
class TestModuleEntryIntegration:
    """模块级入口集成测试。"""

    def test_verifyPredictions_moduleLevel(self, tempDb, registry):
        """测试模块级 verifyPredictions 入口。"""
        insertPrediction(tempDb, "pred_001", type="company_impact")

        summary = verifyPredictions(
            dbPath=tempDb,
            registry=registry,
            minAgeDays=7,
        )

        assert summary.total == 1
        assert summary.verified == 1

    def test_verifyPredictions_dryRun_moduleLevel(self, tempDb, registry):
        """测试模块级干跑模式。"""
        insertPrediction(tempDb, "pred_001", type="company_impact")

        summary = verifyPredictions(
            dbPath=tempDb,
            registry=registry,
            minAgeDays=7,
            dryRun=True,
        )

        assert summary.total == 1
        assert summary.verified == 1

        # 数据库不应更新
        conn = sqlite3.connect(tempDb)
        try:
            cursor = conn.execute(
                "SELECT status FROM predictions WHERE predictionId = ?", ("pred_001",)
            )
            assert cursor.fetchone()[0] == "pending"
        finally:
            conn.close()

    def test_summary_toDict(self, tempDb, verifier):
        """测试汇总转字典。"""
        insertPrediction(tempDb, "pred_001", type="company_impact")

        summary = verifier.runVerification(minAgeDays=7)
        d = summary.toDict()

        assert d["total"] == 1
        assert d["verified"] == 1
        assert len(d["results"]) == 1
        assert "startedAt" in d
        assert "finishedAt" in d
