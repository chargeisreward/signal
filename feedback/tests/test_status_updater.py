"""
Layer 5 预测状态更新器 — T11.7 测试。

覆盖：
  - TestStatusUpdateResult: StatusUpdateResult 数据类
  - TestStatusConstants: 常量验证
  - TestIsValidTransition: 状态转换合法性验证
  - TestPredictionStatusUpdater: 更新器主流程
  - TestUpdateFromVerificationResult: 从 VerificationResult 更新
  - TestBatchUpdate: 批量更新
  - TestMarkExpired: 过期标记
  - TestQueryMethods: 查询方法
  - TestModuleLevelFunctions: 模块级便捷函数
  - TestErrorHandling: 错误处理
"""

import json
import os
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

import pytest

from feedback.status_updater import (
    PREDICTION_STATUS_EXPIRED,
    PREDICTION_STATUS_FALSIFIED,
    PREDICTION_STATUS_PENDING,
    PREDICTION_STATUS_VERIFIED,
    TERMINAL_STATUSES,
    VALID_STATUSES,
    VALID_TRANSITIONS,
    InvalidTransitionError,
    PredictionNotFoundError,
    PredictionStatusUpdater,
    StatusUpdateError,
    StatusUpdateResult,
    getPredictionStatusCounts,
    isValidTransition,
    markExpiredPredictions,
    updatePredictionStatus,
)
from feedback.verifiers import VerificationResult


# =============================================================================
# 测试辅助函数
# =============================================================================
def createTestDb(dbPath: str) -> None:
    """创建测试数据库并初始化 predictions 表。"""
    conn = sqlite3.connect(dbPath)
    try:
        conn.executescript(
            """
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

            CREATE TABLE IF NOT EXISTS reports (
                reportId TEXT PRIMARY KEY,
                title TEXT NOT NULL
            );

            INSERT INTO reports (reportId, title) VALUES ('rpt_001', '测试报告');
            """
        )
        conn.commit()
    finally:
        conn.close()


def insertPrediction(
    dbPath: str,
    predictionId: str = "pred_001",
    status: str = "pending",
    type: str = "company_impact",
    direction: str = "up",
    expiresAt: Optional[str] = None,
    createdAt: Optional[str] = None,
    accuracyScore: Optional[float] = None,
    actualOutcome: Optional[str] = None,
    verifiedAt: Optional[str] = None,
) -> None:
    """插入测试预测项。"""
    now = datetime.now(timezone.utc)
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
                predictionId,
                "rpt_001",
                type,
                f"测试预测 {predictionId}",
                direction,
                "2026 Q3",
                0.8,
                "财报数据",
                status,
                actualOutcome,
                accuracyScore,
                verifiedAt,
                expiresAt or (now + timedelta(days=90)).isoformat(),
                createdAt or now.isoformat(),
            ),
        )
        conn.commit()
    finally:
        conn.close()


def makeVerificationResult(
    predictionId: str = "pred_001",
    verified: bool = True,
    status: str = "verified",
    accuracy: float = 0.85,
    actualOutcome: Optional[Dict[str, Any]] = None,
    verifiedAt: Optional[str] = None,
) -> VerificationResult:
    """创建测试 VerificationResult。"""
    return VerificationResult(
        predictionId=predictionId,
        verified=verified,
        actualOutcome=actualOutcome or {"direction": "up", "magnitude": 12.0},
        accuracy=accuracy,
        directionAccuracy=1.0,
        magnitudeAccuracy=0.8,
        timingAccuracy=0.75,
        errorType="none",
        status=status,
        reason="测试验证",
        verifiedAt=verifiedAt or datetime.now(timezone.utc).isoformat(),
        dataSource="mock",
    )


@pytest.fixture
def tempDb(tmp_path) -> str:
    """创建临时测试数据库。"""
    dbPath = str(tmp_path / "test_status.db")
    createTestDb(dbPath)
    return dbPath


@pytest.fixture
def updater(tempDb) -> PredictionStatusUpdater:
    """创建使用临时数据库的更新器。"""
    return PredictionStatusUpdater(dbPath=tempDb)


# =============================================================================
# 测试 1：StatusUpdateResult 数据类
# =============================================================================
class TestStatusUpdateResult:
    """测试 StatusUpdateResult 数据类。"""

    def test_create_success(self):
        """测试成功结果。"""
        result = StatusUpdateResult(
            predictionId="pred_001",
            oldStatus="pending",
            newStatus="verified",
            success=True,
            accuracyScore=0.85,
            verifiedAt="2026-06-22T00:00:00+00:00",
        )
        assert result.predictionId == "pred_001"
        assert result.oldStatus == "pending"
        assert result.newStatus == "verified"
        assert result.success is True
        assert result.accuracyScore == 0.85
        assert result.error is None

    def test_create_failure(self):
        """测试失败结果。"""
        result = StatusUpdateResult(
            predictionId="pred_001",
            oldStatus="verified",
            newStatus="pending",
            success=False,
            error="非法状态转换",
        )
        assert result.success is False
        assert result.error == "非法状态转换"

    def test_toDict(self):
        """测试转字典。"""
        result = StatusUpdateResult(
            predictionId="pred_001",
            oldStatus="pending",
            newStatus="verified",
            success=True,
            accuracyScore=0.85,
        )
        d = result.toDict()
        assert d["predictionId"] == "pred_001"
        assert d["success"] is True
        assert d["accuracyScore"] == 0.85


# =============================================================================
# 测试 2：常量验证
# =============================================================================
class TestStatusConstants:
    """测试状态常量。"""

    def test_statusValues(self):
        """测试状态值。"""
        assert PREDICTION_STATUS_PENDING == "pending"
        assert PREDICTION_STATUS_VERIFIED == "verified"
        assert PREDICTION_STATUS_FALSIFIED == "falsified"
        assert PREDICTION_STATUS_EXPIRED == "expired"

    def test_validStatuses(self):
        """测试合法状态集合。"""
        assert PREDICTION_STATUS_PENDING in VALID_STATUSES
        assert PREDICTION_STATUS_VERIFIED in VALID_STATUSES
        assert PREDICTION_STATUS_FALSIFIED in VALID_STATUSES
        assert PREDICTION_STATUS_EXPIRED in VALID_STATUSES
        assert len(VALID_STATUSES) == 4

    def test_terminalStatuses(self):
        """测试终态集合。"""
        assert PREDICTION_STATUS_VERIFIED in TERMINAL_STATUSES
        assert PREDICTION_STATUS_FALSIFIED in TERMINAL_STATUSES
        assert PREDICTION_STATUS_EXPIRED in TERMINAL_STATUSES
        assert PREDICTION_STATUS_PENDING not in TERMINAL_STATUSES

    def test_validTransitions(self):
        """测试状态转换映射。"""
        # pending 可以转到所有终态
        assert PREDICTION_STATUS_VERIFIED in VALID_TRANSITIONS[PREDICTION_STATUS_PENDING]
        assert PREDICTION_STATUS_FALSIFIED in VALID_TRANSITIONS[PREDICTION_STATUS_PENDING]
        assert PREDICTION_STATUS_EXPIRED in VALID_TRANSITIONS[PREDICTION_STATUS_PENDING]

        # 终态不能转换
        assert len(VALID_TRANSITIONS[PREDICTION_STATUS_VERIFIED]) == 0
        assert len(VALID_TRANSITIONS[PREDICTION_STATUS_FALSIFIED]) == 0
        assert len(VALID_TRANSITIONS[PREDICTION_STATUS_EXPIRED]) == 0


# =============================================================================
# 测试 3：状态转换合法性
# =============================================================================
class TestIsValidTransition:
    """测试状态转换合法性。"""

    def test_pendingToVerified(self):
        """测试 pending → verified。"""
        assert isValidTransition("pending", "verified") is True

    def test_pendingToFalsified(self):
        """测试 pending → falsified。"""
        assert isValidTransition("pending", "falsified") is True

    def test_pendingToExpired(self):
        """测试 pending → expired。"""
        assert isValidTransition("pending", "expired") is True

    def test_verifiedToPending(self):
        """测试 verified → pending（非法）。"""
        assert isValidTransition("verified", "pending") is False

    def test_verifiedToFalsified(self):
        """测试 verified → falsified（非法）。"""
        assert isValidTransition("verified", "falsified") is False

    def test_falsifiedToVerified(self):
        """测试 falsified → verified（非法）。"""
        assert isValidTransition("falsified", "verified") is False

    def test_expiredToVerified(self):
        """测试 expired → verified（非法）。"""
        assert isValidTransition("expired", "verified") is False

    def test_sameStatus(self):
        """测试相同状态（合法，但无实际变更）。"""
        assert isValidTransition("pending", "pending") is True
        assert isValidTransition("verified", "verified") is True

    def test_unknownStatus(self):
        """测试未知状态。"""
        assert isValidTransition("unknown", "verified") is False


# =============================================================================
# 测试 4：更新器主流程
# =============================================================================
class TestPredictionStatusUpdater:
    """测试预测状态更新器。"""

    def test_updateStatus_pendingToVerified(self, tempDb, updater):
        """测试 pending → verified。"""
        insertPrediction(tempDb, "pred_001", status="pending")
        result = updater.updateStatus(
            "pred_001", "verified", accuracyScore=0.85
        )
        assert result.success is True
        assert result.oldStatus == "pending"
        assert result.newStatus == "verified"
        assert result.accuracyScore == 0.85

        # 验证数据库已更新
        status = updater.getPredictionStatus("pred_001")
        assert status["status"] == "verified"
        assert status["accuracyScore"] == 0.85

    def test_updateStatus_pendingToFalsified(self, tempDb, updater):
        """测试 pending → falsified。"""
        insertPrediction(tempDb, "pred_001", status="pending")
        result = updater.updateStatus(
            "pred_001", "falsified", accuracyScore=0.3
        )
        assert result.success is True
        assert result.newStatus == "falsified"

    def test_updateStatus_pendingToExpired(self, tempDb, updater):
        """测试 pending → expired。"""
        insertPrediction(tempDb, "pred_001", status="pending")
        result = updater.updateStatus("pred_001", "expired")
        assert result.success is True
        assert result.newStatus == "expired"

    def test_updateStatus_verifiedToPending_invalid(self, tempDb, updater):
        """测试 verified → pending（非法）。"""
        insertPrediction(tempDb, "pred_001", status="verified", accuracyScore=0.85)
        result = updater.updateStatus("pred_001", "pending")
        assert result.success is False
        assert "非法状态转换" in result.error

    def test_updateStatus_falsifiedToVerified_invalid(self, tempDb, updater):
        """测试 falsified → verified（非法）。"""
        insertPrediction(tempDb, "pred_001", status="falsified", accuracyScore=0.3)
        result = updater.updateStatus("pred_001", "verified", accuracyScore=0.9)
        assert result.success is False
        assert "非法状态转换" in result.error

    def test_updateStatus_notFound(self, updater):
        """测试预测项不存在。"""
        result = updater.updateStatus("nonexistent", "verified")
        assert result.success is False
        assert "不存在" in result.error

    def test_updateStatus_invalidStatus(self, tempDb, updater):
        """测试无效状态。"""
        insertPrediction(tempDb, "pred_001", status="pending")
        result = updater.updateStatus("pred_001", "invalid_status")
        assert result.success is False
        assert "无效状态" in result.error

    def test_updateStatus_sameStatus(self, tempDb, updater):
        """测试相同状态。"""
        insertPrediction(tempDb, "pred_001", status="pending")
        result = updater.updateStatus("pred_001", "pending")
        assert result.success is True
        assert result.oldStatus == "pending"
        assert result.newStatus == "pending"

    def test_updateStatus_withActualOutcome(self, tempDb, updater):
        """测试带实际结果的更新。"""
        insertPrediction(tempDb, "pred_001", status="pending")
        outcome = {"direction": "up", "magnitude": 12.0}
        result = updater.updateStatus(
            "pred_001", "verified",
            accuracyScore=0.85,
            actualOutcome=outcome,
        )
        assert result.success is True

        # 验证实际结果已存储
        status = updater.getPredictionStatus("pred_001")
        assert status["actualOutcome"] == outcome

    def test_updateStatus_dryRun(self, tempDb, updater):
        """测试干跑模式。"""
        insertPrediction(tempDb, "pred_001", status="pending")
        result = updater.updateStatus(
            "pred_001", "verified",
            accuracyScore=0.85,
            dryRun=True,
        )
        assert result.success is True
        assert result.newStatus == "verified"

        # 验证数据库未更新
        status = updater.getPredictionStatus("pred_001")
        assert status["status"] == "pending"

    def test_updateStatus_customVerifiedAt(self, tempDb, updater):
        """测试自定义验证时间。"""
        insertPrediction(tempDb, "pred_001", status="pending")
        customTime = "2026-06-22T10:00:00+00:00"
        result = updater.updateStatus(
            "pred_001", "verified",
            verifiedAt=customTime,
        )
        assert result.success is True
        assert result.verifiedAt == customTime

        status = updater.getPredictionStatus("pred_001")
        assert status["verifiedAt"] == customTime


# =============================================================================
# 测试 5：从 VerificationResult 更新
# =============================================================================
class TestUpdateFromVerificationResult:
    """测试从 VerificationResult 更新。"""

    def test_verified(self, tempDb, updater):
        """测试验证通过。"""
        insertPrediction(tempDb, "pred_001", status="pending")
        verResult = makeVerificationResult(
            "pred_001", verified=True, status="verified", accuracy=0.85
        )
        result = updater.updateFromVerificationResult("pred_001", verResult)
        assert result.success is True
        assert result.newStatus == "verified"
        assert result.accuracyScore == 0.85

    def test_falsified(self, tempDb, updater):
        """测试验证失败。"""
        insertPrediction(tempDb, "pred_001", status="pending")
        verResult = makeVerificationResult(
            "pred_001", verified=False, status="falsified", accuracy=0.3
        )
        result = updater.updateFromVerificationResult("pred_001", verResult)
        assert result.success is True
        assert result.newStatus == "falsified"

    def test_expired(self, tempDb, updater):
        """测试过期。"""
        insertPrediction(tempDb, "pred_001", status="pending")
        verResult = makeVerificationResult(
            "pred_001", verified=False, status="expired", accuracy=0.0
        )
        result = updater.updateFromVerificationResult("pred_001", verResult)
        assert result.success is True
        assert result.newStatus == "expired"

    def test_pending_noUpdate(self, tempDb, updater):
        """测试 pending 状态不更新。"""
        insertPrediction(tempDb, "pred_001", status="pending")
        verResult = makeVerificationResult(
            "pred_001", verified=False, status="pending", accuracy=0.0
        )
        result = updater.updateFromVerificationResult("pred_001", verResult)
        assert result.success is True
        assert result.newStatus == "pending"
        assert "pending" in result.error

    def test_dryRun(self, tempDb, updater):
        """测试干跑模式。"""
        insertPrediction(tempDb, "pred_001", status="pending")
        verResult = makeVerificationResult("pred_001", status="verified", accuracy=0.85)
        result = updater.updateFromVerificationResult(
            "pred_001", verResult, dryRun=True
        )
        assert result.success is True
        # 数据库未更新
        status = updater.getPredictionStatus("pred_001")
        assert status["status"] == "pending"


# =============================================================================
# 测试 6：批量更新
# =============================================================================
class TestBatchUpdate:
    """测试批量更新。"""

    def test_batchUpdate_allSuccess(self, tempDb, updater):
        """测试全部成功的批量更新。"""
        insertPrediction(tempDb, "pred_001", status="pending")
        insertPrediction(tempDb, "pred_002", status="pending")
        insertPrediction(tempDb, "pred_003", status="pending")

        updates = [
            {"predictionId": "pred_001", "newStatus": "verified", "accuracyScore": 0.85},
            {"predictionId": "pred_002", "newStatus": "falsified", "accuracyScore": 0.3},
            {"predictionId": "pred_003", "newStatus": "expired"},
        ]
        results = updater.batchUpdate(updates)
        assert len(results) == 3
        assert all(r.success for r in results)
        assert results[0].newStatus == "verified"
        assert results[1].newStatus == "falsified"
        assert results[2].newStatus == "expired"

    def test_batchUpdate_partialFailure(self, tempDb, updater):
        """测试部分失败的批量更新。"""
        insertPrediction(tempDb, "pred_001", status="pending")
        insertPrediction(tempDb, "pred_002", status="verified", accuracyScore=0.9)

        updates = [
            {"predictionId": "pred_001", "newStatus": "verified", "accuracyScore": 0.85},
            {"predictionId": "pred_002", "newStatus": "falsified", "accuracyScore": 0.3},  # 非法转换
        ]
        results = updater.batchUpdate(updates)
        assert len(results) == 2
        assert results[0].success is True
        assert results[1].success is False

    def test_batchUpdate_empty(self, updater):
        """测试空列表。"""
        results = updater.batchUpdate([])
        assert results == []

    def test_batchUpdate_dryRun(self, tempDb, updater):
        """测试干跑模式。"""
        insertPrediction(tempDb, "pred_001", status="pending")
        updates = [
            {"predictionId": "pred_001", "newStatus": "verified", "accuracyScore": 0.85},
        ]
        results = updater.batchUpdate(updates, dryRun=True)
        assert results[0].success is True
        # 数据库未更新
        status = updater.getPredictionStatus("pred_001")
        assert status["status"] == "pending"

    def test_batchUpdateFromResults(self, tempDb, updater):
        """测试从 VerificationResult 列表批量更新。"""
        insertPrediction(tempDb, "pred_001", status="pending")
        insertPrediction(tempDb, "pred_002", status="pending")

        verResults = [
            ("pred_001", makeVerificationResult("pred_001", status="verified", accuracy=0.85)),
            ("pred_002", makeVerificationResult("pred_002", status="falsified", accuracy=0.3)),
        ]
        results = updater.batchUpdateFromResults(verResults)
        assert len(results) == 2
        assert results[0].success is True
        assert results[0].newStatus == "verified"
        assert results[1].newStatus == "falsified"


# =============================================================================
# 测试 7：过期标记
# =============================================================================
class TestMarkExpired:
    """测试过期标记。"""

    def test_markExpired_single(self, tempDb, updater):
        """测试标记单个过期预测。"""
        pastTime = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        insertPrediction(tempDb, "pred_001", status="pending", expiresAt=pastTime)

        results = updater.markExpired()
        assert len(results) == 1
        assert results[0].success is True
        assert results[0].newStatus == "expired"

        status = updater.getPredictionStatus("pred_001")
        assert status["status"] == "expired"

    def test_markExpired_multiple(self, tempDb, updater):
        """测试标记多个过期预测。"""
        pastTime1 = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        pastTime2 = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
        futureTime = (datetime.now(timezone.utc) + timedelta(days=90)).isoformat()

        insertPrediction(tempDb, "pred_001", status="pending", expiresAt=pastTime1)
        insertPrediction(tempDb, "pred_002", status="pending", expiresAt=pastTime2)
        insertPrediction(tempDb, "pred_003", status="pending", expiresAt=futureTime)

        results = updater.markExpired()
        assert len(results) == 2
        assert all(r.success for r in results)

    def test_markExpired_none(self, tempDb, updater):
        """测试无过期预测。"""
        futureTime = (datetime.now(timezone.utc) + timedelta(days=90)).isoformat()
        insertPrediction(tempDb, "pred_001", status="pending", expiresAt=futureTime)

        results = updater.markExpired()
        assert len(results) == 0

    def test_markExpired_skipsVerified(self, tempDb, updater):
        """测试不标记已验证的预测。"""
        pastTime = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        insertPrediction(tempDb, "pred_001", status="verified", expiresAt=pastTime, accuracyScore=0.85)

        results = updater.markExpired()
        assert len(results) == 0  # 已验证的不标记为过期

    def test_markExpired_customNow(self, tempDb, updater):
        """测试自定义当前时间。"""
        # expiresAt 在未来，但 now 设得更远
        futureTime = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
        insertPrediction(tempDb, "pred_001", status="pending", expiresAt=futureTime)

        # now 设为 60 天后
        farFuture = datetime.now(timezone.utc) + timedelta(days=60)
        results = updater.markExpired(now=farFuture)
        assert len(results) == 1

    def test_markExpired_dryRun(self, tempDb, updater):
        """测试干跑模式。"""
        pastTime = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        insertPrediction(tempDb, "pred_001", status="pending", expiresAt=pastTime)

        results = updater.markExpired(dryRun=True)
        assert len(results) == 1
        assert results[0].success is True

        # 数据库未更新
        status = updater.getPredictionStatus("pred_001")
        assert status["status"] == "pending"


# =============================================================================
# 测试 8：查询方法
# =============================================================================
class TestQueryMethods:
    """测试查询方法。"""

    def test_getPredictionStatus_exists(self, tempDb, updater):
        """测试查询存在的预测。"""
        insertPrediction(tempDb, "pred_001", status="pending")
        status = updater.getPredictionStatus("pred_001")
        assert status is not None
        assert status["predictionId"] == "pred_001"
        assert status["status"] == "pending"

    def test_getPredictionStatus_notExists(self, updater):
        """测试查询不存在的预测。"""
        status = updater.getPredictionStatus("nonexistent")
        assert status is None

    def test_getPredictionStatus_withOutcome(self, tempDb, updater):
        """测试查询带实际结果的预测。"""
        outcome = {"direction": "up", "magnitude": 12.0}
        insertPrediction(
            tempDb, "pred_001", status="verified",
            accuracyScore=0.85,
            actualOutcome=json.dumps(outcome),
        )
        status = updater.getPredictionStatus("pred_001")
        assert status["actualOutcome"] == outcome
        assert status["accuracyScore"] == 0.85

    def test_getPendingPredictions(self, tempDb, updater):
        """测试获取待验证预测。"""
        insertPrediction(tempDb, "pred_001", status="pending")
        insertPrediction(tempDb, "pred_002", status="pending")
        insertPrediction(tempDb, "pred_003", status="verified", accuracyScore=0.85)

        pending = updater.getPendingPredictions()
        assert len(pending) == 2
        assert all(p["status"] == "pending" for p in pending)

    def test_getPendingPredictions_empty(self, tempDb, updater):
        """测试无待验证预测。"""
        pending = updater.getPendingPredictions()
        assert pending == []

    def test_getStatusCounts(self, tempDb, updater):
        """测试状态计数。"""
        insertPrediction(tempDb, "pred_001", status="pending")
        insertPrediction(tempDb, "pred_002", status="pending")
        insertPrediction(tempDb, "pred_003", status="verified", accuracyScore=0.85)
        insertPrediction(tempDb, "pred_004", status="falsified", accuracyScore=0.3)
        insertPrediction(tempDb, "pred_005", status="expired")

        counts = updater.getStatusCounts()
        assert counts["pending"] == 2
        assert counts["verified"] == 1
        assert counts["falsified"] == 1
        assert counts["expired"] == 1

    def test_getStatusCounts_empty(self, tempDb, updater):
        """测试空数据库状态计数。"""
        counts = updater.getStatusCounts()
        assert counts["pending"] == 0
        assert counts["verified"] == 0
        assert counts["falsified"] == 0
        assert counts["expired"] == 0

    def test_getAccuracyStats(self, tempDb, updater):
        """测试准确度统计。"""
        insertPrediction(tempDb, "pred_001", status="verified", accuracyScore=0.9, type="company_impact")
        insertPrediction(tempDb, "pred_002", status="verified", accuracyScore=0.7, type="company_impact")
        insertPrediction(tempDb, "pred_003", status="falsified", accuracyScore=0.3, type="supply_constraint")

        stats = updater.getAccuracyStats()
        assert stats["total"] == 3
        assert stats["verified"] == 2
        assert stats["falsified"] == 1
        assert stats["avgAccuracy"] == round((0.9 + 0.7 + 0.3) / 3, 4)
        assert "company_impact" in stats["accuracyByType"]
        assert "supply_constraint" in stats["accuracyByType"]
        assert stats["accuracyByType"]["company_impact"]["count"] == 2
        assert stats["accuracyByType"]["company_impact"]["verified"] == 2


# =============================================================================
# 测试 9：模块级便捷函数
# =============================================================================
class TestModuleLevelFunctions:
    """测试模块级便捷函数。"""

    def test_updatePredictionStatus(self, tempDb):
        """测试模块级 updatePredictionStatus。"""
        insertPrediction(tempDb, "pred_001", status="pending")
        result = updatePredictionStatus(
            "pred_001", "verified",
            accuracyScore=0.85,
            dbPath=tempDb,
        )
        assert result.success is True
        assert result.newStatus == "verified"

    def test_markExpiredPredictions(self, tempDb):
        """测试模块级 markExpiredPredictions。"""
        pastTime = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        insertPrediction(tempDb, "pred_001", status="pending", expiresAt=pastTime)
        results = markExpiredPredictions(dbPath=tempDb)
        assert len(results) == 1
        assert results[0].success is True

    def test_getPredictionStatusCounts(self, tempDb):
        """测试模块级 getPredictionStatusCounts。"""
        insertPrediction(tempDb, "pred_001", status="pending")
        insertPrediction(tempDb, "pred_002", status="verified", accuracyScore=0.85)
        counts = getPredictionStatusCounts(dbPath=tempDb)
        assert counts["pending"] == 1
        assert counts["verified"] == 1

    def test_isValidTransition(self):
        """测试模块级 isValidTransition。"""
        assert isValidTransition("pending", "verified") is True
        assert isValidTransition("verified", "pending") is False


# =============================================================================
# 测试 10：错误处理
# =============================================================================
class TestErrorHandling:
    """测试错误处理。"""

    def test_databaseError_handled(self, tempDb, updater):
        """测试数据库错误被捕获。"""
        insertPrediction(tempDb, "pred_001", status="pending")
        # 使用不存在的数据库路径触发错误
        badUpdater = PredictionStatusUpdater(dbPath="/nonexistent/path/db.sqlite")
        result = badUpdater.updateStatus("pred_001", "verified")
        assert result.success is False
        assert result.error is not None

    def test_invalidStatusValue(self, tempDb, updater):
        """测试无效状态值。"""
        insertPrediction(tempDb, "pred_001", status="pending")
        result = updater.updateStatus("pred_001", "invalid")
        assert result.success is False
        assert "无效状态" in result.error

    def test_terminalToTerminal_invalid(self, tempDb, updater):
        """测试终态到终态（非法）。"""
        insertPrediction(tempDb, "pred_001", status="verified", accuracyScore=0.85)
        result = updater.updateStatus("pred_001", "falsified", accuracyScore=0.3)
        assert result.success is False
        assert "非法状态转换" in result.error

    def test_actualOutcome_jsonSerialized(self, tempDb, updater):
        """测试实际结果 JSON 序列化。"""
        insertPrediction(tempDb, "pred_001", status="pending")
        outcome = {"direction": "up", "magnitude": 12.5, "timing": "2026 Q3"}
        result = updater.updateStatus(
            "pred_001", "verified",
            accuracyScore=0.85,
            actualOutcome=outcome,
        )
        assert result.success is True

        # 验证 JSON 正确序列化和反序列化
        status = updater.getPredictionStatus("pred_001")
        assert status["actualOutcome"] == outcome
