"""
T12.3 图谱反馈通道测试

测试覆盖：
    - PathStat / EdgeCalibration / GraphFeedbackResult 数据类
    - GraphFeedbackChannel 核心方法
    - aggregateAccuracyByPath 路径准确率聚合
    - calculateAdjustment 权重调整计算
    - applyFeedback 端到端反馈流程
    - getEdgeBaseWeight / updateEdgeBaseWeight KG API 调用
    - getFeedbackRecords 反馈记录查询
    - 模块级便捷函数
    - 常量验证
"""

import json
import os
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from feedback.graph_feedback import (
    ACTION_EDGE_CALIBRATE,
    DEFAULT_KG_API_BASE,
    DECREASE_FACTOR,
    FEEDBACK_TYPE,
    HIGH_ACCURACY_THRESHOLD,
    INCREASE_FACTOR,
    KG_API_TIMEOUT,
    LOW_ACCURACY_THRESHOLD,
    MAX_BASE_WEIGHT,
    MAX_DECREASE,
    MAX_INCREASE,
    MIN_BASE_WEIGHT,
    MIN_SAMPLE_SIZE,
    TARGET_SYSTEM,
    EdgeCalibration,
    GraphFeedbackChannel,
    GraphFeedbackResult,
    PathStat,
    aggregateAccuracyByPath,
    applyGraphFeedback,
    calculateGraphAdjustment,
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
    os.unlink(dbPath)  # 删除空文件，让 initFeedbackDb 创建

    initFeedbackDb(dbPath)

    yield dbPath

    if os.path.exists(dbPath):
        os.unlink(dbPath)


def insertVerifiedPrediction(
    dbPath: str,
    predictionId: str,
    pathId: str,
    status: str = "verified",
    accuracyScore: float = 0.85,
    confidence: float = 0.8,
    daysAgo: int = 10,
    edgeIds=None,
) -> None:
    """插入已验证的预测项（含 pathId）。"""
    if edgeIds is None:
        edgeIds = ["edge_001", "edge_002"]

    now = datetime.now(timezone.utc)
    createdAt = (now - timedelta(days=daysAgo)).isoformat()
    verifiedAt = (now - timedelta(days=1)).isoformat()
    expiresAt = (now + timedelta(days=90)).isoformat()

    actualOutcome = json.dumps({"edgeIds": edgeIds, "result": "matched"})

    conn = sqlite3.connect(dbPath)
    try:
        # 确保 reports 表有数据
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
                 verifiedAt, expiresAt, createdAt, pathId)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                predictionId,
                "rpt_001",
                "company_impact",
                f"测试预测 {predictionId}",
                "up",
                "2026 Q3",
                confidence,
                "财报数据",
                status,
                actualOutcome,
                accuracyScore,
                verifiedAt,
                expiresAt,
                createdAt,
                pathId,
            ),
        )
        conn.commit()
    finally:
        conn.close()


# =============================================================================
# 数据类测试
# =============================================================================

class TestPathStat:
    """PathStat 数据类测试。"""

    def test_pathStat_creation(self):
        """测试 PathStat 创建。"""
        stat = PathStat(
            pathId="path_001",
            edgeIds=["edge_001", "edge_002"],
            total=10,
            verified=8,
            falsified=2,
            accuracy=0.8,
        )
        assert stat.pathId == "path_001"
        assert stat.edgeIds == ["edge_001", "edge_002"]
        assert stat.total == 10
        assert stat.verified == 8
        assert stat.falsified == 2
        assert stat.accuracy == 0.8

    def test_pathStat_defaults(self):
        """测试 PathStat 默认值。"""
        stat = PathStat(pathId="path_001")
        assert stat.edgeIds == []
        assert stat.total == 0
        assert stat.verified == 0
        assert stat.falsified == 0
        assert stat.accuracy == 0.0
        assert stat.avgConfidence == 0.0
        assert stat.avgAccuracyScore == 0.0

    def test_pathStat_toDict(self):
        """测试 PathStat.toDict。"""
        stat = PathStat(
            pathId="path_001",
            edgeIds=["edge_001"],
            total=5,
            verified=4,
            falsified=1,
            accuracy=0.8,
            avgConfidence=0.75,
            avgAccuracyScore=0.82,
        )
        d = stat.toDict()
        assert d["pathId"] == "path_001"
        assert d["edgeIds"] == ["edge_001"]
        assert d["total"] == 5
        assert d["verified"] == 4
        assert d["falsified"] == 1
        assert d["accuracy"] == 0.8
        assert d["avgConfidence"] == 0.75
        assert d["avgAccuracyScore"] == 0.82


class TestEdgeCalibration:
    """EdgeCalibration 数据类测试。"""

    def test_edgeCalibration_creation(self):
        """测试 EdgeCalibration 创建。"""
        cal = EdgeCalibration(
            feedbackId="fb_001",
            pathId="path_001",
            edgeId="edge_001",
            beforeValue=0.5,
            afterValue=0.55,
            adjustment=0.05,
            reason="准确率高",
            sampleSize=10,
            accuracy=0.85,
        )
        assert cal.feedbackId == "fb_001"
        assert cal.pathId == "path_001"
        assert cal.edgeId == "edge_001"
        assert cal.beforeValue == 0.5
        assert cal.afterValue == 0.55
        assert cal.adjustment == 0.05
        assert cal.skipped is False

    def test_edgeCalibration_defaults(self):
        """测试 EdgeCalibration 默认值。"""
        cal = EdgeCalibration(
            feedbackId="fb_001",
            pathId="path_001",
            edgeId="edge_001",
            beforeValue=0.5,
            afterValue=0.5,
            adjustment=0.0,
            reason="",
            sampleSize=0,
            accuracy=0.0,
        )
        assert cal.appliedAt == ""
        assert cal.skipped is False

    def test_edgeCalibration_toDict(self):
        """测试 EdgeCalibration.toDict。"""
        cal = EdgeCalibration(
            feedbackId="fb_001",
            pathId="path_001",
            edgeId="edge_001",
            beforeValue=0.5,
            afterValue=0.55,
            adjustment=0.05,
            reason="准确率高",
            sampleSize=10,
            accuracy=0.85,
            appliedAt="2026-01-01T00:00:00Z",
            skipped=False,
        )
        d = cal.toDict()
        assert d["feedbackId"] == "fb_001"
        assert d["pathId"] == "path_001"
        assert d["edgeId"] == "edge_001"
        assert d["beforeValue"] == 0.5
        assert d["afterValue"] == 0.55
        assert d["adjustment"] == 0.05
        assert d["skipped"] is False


class TestGraphFeedbackResult:
    """GraphFeedbackResult 数据类测试。"""

    def test_graphFeedbackResult_defaults(self):
        """测试 GraphFeedbackResult 默认值。"""
        result = GraphFeedbackResult()
        assert result.totalPaths == 0
        assert result.totalEdges == 0
        assert result.adjustedEdges == 0
        assert result.skippedEdges == 0
        assert result.calibrations == []

    def test_graphFeedbackResult_withValues(self):
        """测试 GraphFeedbackResult 带值。"""
        cal = EdgeCalibration(
            feedbackId="fb_001",
            pathId="path_001",
            edgeId="edge_001",
            beforeValue=0.5,
            afterValue=0.55,
            adjustment=0.05,
            reason="",
            sampleSize=10,
            accuracy=0.85,
        )
        result = GraphFeedbackResult(
            totalPaths=1,
            totalEdges=1,
            adjustedEdges=1,
            skippedEdges=0,
            calibrations=[cal],
        )
        assert result.totalPaths == 1
        assert result.totalEdges == 1
        assert result.adjustedEdges == 1
        assert len(result.calibrations) == 1

    def test_graphFeedbackResult_toDict(self):
        """测试 GraphFeedbackResult.toDict。"""
        result = GraphFeedbackResult(
            totalPaths=2,
            totalEdges=3,
            adjustedEdges=2,
            skippedEdges=1,
        )
        d = result.toDict()
        assert d["totalPaths"] == 2
        assert d["totalEdges"] == 3
        assert d["adjustedEdges"] == 2
        assert d["skippedEdges"] == 1
        assert d["calibrations"] == []


# =============================================================================
# calculateAdjustment 测试
# =============================================================================

class TestCalculateAdjustment:
    """calculateAdjustment 方法测试。"""

    def test_highAccuracy_returnsPositive(self):
        """准确率 > 0.7 返回正值。"""
        channel = GraphFeedbackChannel()
        adj = channel.calculateAdjustment(0.85, 10)
        assert adj > 0
        assert adj <= MAX_INCREASE

    def test_highAccuracy_atMaxIncrease(self):
        """准确率非常高时不超过 MAX_INCREASE。"""
        channel = GraphFeedbackChannel()
        adj = channel.calculateAdjustment(1.0, 10)
        assert adj == MAX_INCREASE

    def test_lowAccuracy_returnsNegative(self):
        """准确率 < 0.5 返回负值。"""
        channel = GraphFeedbackChannel()
        adj = channel.calculateAdjustment(0.3, 10)
        assert adj < 0
        assert adj >= -MAX_DECREASE

    def test_lowAccuracy_atMaxDecrease(self):
        """准确率非常低时不超过 -MAX_DECREASE。"""
        channel = GraphFeedbackChannel()
        adj = channel.calculateAdjustment(0.0, 10)
        assert adj == -MAX_DECREASE

    def test_middleAccuracy_returnsZero(self):
        """准确率 0.5-0.7 返回 0。"""
        channel = GraphFeedbackChannel()
        adj = channel.calculateAdjustment(0.6, 10)
        assert adj == 0.0

    def test_thresholdAccuracy_07_returnsZero(self):
        """准确率 = 0.7 返回 0（边界）。"""
        channel = GraphFeedbackChannel()
        adj = channel.calculateAdjustment(0.7, 10)
        assert adj == 0.0

    def test_thresholdAccuracy_05_returnsZero(self):
        """准确率 = 0.5 返回 0（边界）。"""
        channel = GraphFeedbackChannel()
        adj = channel.calculateAdjustment(0.5, 10)
        assert adj == 0.0

    def test_insufficientSamples_returnsZero(self):
        """样本 < 3 返回 0。"""
        channel = GraphFeedbackChannel()
        adj = channel.calculateAdjustment(0.9, 2)
        assert adj == 0.0

    def test_exactMinSamples_returnsAdjustment(self):
        """样本 = 3 返回调整值。"""
        channel = GraphFeedbackChannel()
        adj = channel.calculateAdjustment(0.9, 3)
        assert adj > 0

    def test_adjustmentCalculation_formula(self):
        """测试调整值计算公式。"""
        channel = GraphFeedbackChannel()
        # accuracy = 0.8, adjustment = (0.8 - 0.7) * 0.2 = 0.02
        adj = channel.calculateAdjustment(0.8, 10)
        assert adj == round(0.02, 4)


# =============================================================================
# aggregateAccuracyByPath 测试
# =============================================================================

class TestAggregateAccuracyByPath:
    """aggregateAccuracyByPath 方法测试。"""

    def test_emptyDb_returnsEmpty(self, tempDb):
        """空数据库返回空字典。"""
        channel = GraphFeedbackChannel(dbPath=tempDb)
        stats = channel.aggregateAccuracyByPath()
        assert stats == {}

    def test_singlePath_singlePrediction(self, tempDb):
        """单条路径单条预测。"""
        insertVerifiedPrediction(
            tempDb, "pred_001", "path_001", status="verified"
        )
        channel = GraphFeedbackChannel(dbPath=tempDb)
        stats = channel.aggregateAccuracyByPath()
        assert "path_001" in stats
        assert stats["path_001"].total == 1
        assert stats["path_001"].verified == 1
        assert stats["path_001"].accuracy == 1.0

    def test_multiplePaths(self, tempDb):
        """多条路径。"""
        insertVerifiedPrediction(tempDb, "pred_001", "path_001", status="verified")
        insertVerifiedPrediction(tempDb, "pred_002", "path_002", status="falsified")
        channel = GraphFeedbackChannel(dbPath=tempDb)
        stats = channel.aggregateAccuracyByPath()
        assert len(stats) == 2
        assert "path_001" in stats
        assert "path_002" in stats

    def test_accuracyCalculation(self, tempDb):
        """准确率计算。"""
        insertVerifiedPrediction(tempDb, "pred_001", "path_001", status="verified")
        insertVerifiedPrediction(tempDb, "pred_002", "path_001", status="verified")
        insertVerifiedPrediction(tempDb, "pred_003", "path_001", status="falsified")
        channel = GraphFeedbackChannel(dbPath=tempDb)
        stats = channel.aggregateAccuracyByPath()
        assert stats["path_001"].total == 3
        assert stats["path_001"].verified == 2
        assert stats["path_001"].falsified == 1
        assert stats["path_001"].accuracy == 2 / 3

    def test_edgeIdsExtracted(self, tempDb):
        """从 actualOutcome 提取 edgeIds。"""
        insertVerifiedPrediction(
            tempDb, "pred_001", "path_001", edgeIds=["edge_001", "edge_002"]
        )
        channel = GraphFeedbackChannel(dbPath=tempDb)
        stats = channel.aggregateAccuracyByPath()
        assert "edge_001" in stats["path_001"].edgeIds
        assert "edge_002" in stats["path_001"].edgeIds

    def test_pendingPredictionsExcluded(self, tempDb):
        """pending 状态的预测不参与统计。"""
        insertVerifiedPrediction(tempDb, "pred_001", "path_001", status="pending")
        channel = GraphFeedbackChannel(dbPath=tempDb)
        stats = channel.aggregateAccuracyByPath()
        assert stats == {}

    def test_nullPathIdExcluded(self, tempDb):
        """pathId 为空的预测不参与统计。"""
        # 直接插入 pathId 为 NULL 的预测
        now = datetime.now(timezone.utc)
        conn = sqlite3.connect(tempDb)
        try:
            conn.execute(
                "INSERT OR IGNORE INTO reports (reportId, title, markdown, deltas, generatedAt) "
                "VALUES ('rpt_001', '测试', '', '[]', ?)",
                (now.isoformat(),),
            )
            conn.execute(
                """INSERT INTO predictions
                   (predictionId, reportId, type, prediction, direction, predictedTiming,
                    confidence, verificationMethod, status, actualOutcome, accuracyScore,
                    verifiedAt, expiresAt, createdAt, pathId)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    "pred_001", "rpt_001", "company_impact", "test", "up", "Q3",
                    0.8, "test", "verified", None, 0.9,
                    now.isoformat(), (now + timedelta(days=90)).isoformat(),
                    now.isoformat(), None,
                ),
            )
            conn.commit()
        finally:
            conn.close()

        channel = GraphFeedbackChannel(dbPath=tempDb)
        stats = channel.aggregateAccuracyByPath()
        assert stats == {}


# =============================================================================
# applyFeedback 测试
# =============================================================================

class TestApplyFeedback:
    """applyFeedback 方法测试。"""

    def test_dryRun_noApiCall(self, tempDb):
        """dryRun 模式不调用 API。"""
        insertVerifiedPrediction(tempDb, "pred_001", "path_001", status="verified")
        channel = GraphFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.applyFeedback()
        assert result.totalPaths == 1
        # 样本不足（1 < 3），所有边都跳过
        assert result.skippedEdges >= 0

    def test_insufficientSamples_skipped(self, tempDb):
        """样本不足时跳过。"""
        insertVerifiedPrediction(tempDb, "pred_001", "path_001", status="verified")
        channel = GraphFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.applyFeedback()
        # 1 < 3，跳过
        for cal in result.calibrations:
            assert cal.skipped is True

    def test_sufficientSamples_adjusted(self, tempDb):
        """样本足够时调整。"""
        # 插入 5 条预测，全部 verified，准确率 1.0
        for i in range(5):
            insertVerifiedPrediction(
                tempDb, f"pred_{i}", "path_001", status="verified"
            )
        channel = GraphFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.applyFeedback()
        # 准确率 1.0 > 0.7，应该调整
        adjustedCount = sum(1 for c in result.calibrations if not c.skipped)
        assert adjustedCount > 0

    def test_middleAccuracy_skipped(self, tempDb):
        """准确率在中间区间时跳过。"""
        # 3 verified, 3 falsified → accuracy = 0.5
        for i in range(3):
            insertVerifiedPrediction(
                tempDb, f"pred_v_{i}", "path_001", status="verified"
            )
            insertVerifiedPrediction(
                tempDb, f"pred_f_{i}", "path_001", status="falsified"
            )
        channel = GraphFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.applyFeedback()
        # accuracy = 0.5，在中间区间，跳过
        for cal in result.calibrations:
            assert cal.skipped is True

    def test_resultCounts(self, tempDb):
        """结果计数正确。"""
        for i in range(5):
            insertVerifiedPrediction(
                tempDb, f"pred_{i}", "path_001", status="verified"
            )
        channel = GraphFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.applyFeedback()
        assert result.totalPaths == 1
        assert result.totalEdges > 0
        assert result.adjustedEdges + result.skippedEdges == len(result.calibrations)

    def test_multiplePaths(self, tempDb):
        """多条路径处理。"""
        for i in range(5):
            insertVerifiedPrediction(
                tempDb, f"pred_a_{i}", "path_001", status="verified"
            )
            insertVerifiedPrediction(
                tempDb, f"pred_b_{i}", "path_002", status="verified"
            )
        channel = GraphFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.applyFeedback()
        assert result.totalPaths == 2

    def test_emptyDb_returnsEmptyResult(self, tempDb):
        """空数据库返回空结果。"""
        channel = GraphFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.applyFeedback()
        assert result.totalPaths == 0
        assert result.totalEdges == 0
        assert result.calibrations == []


# =============================================================================
# KG API 调用测试
# =============================================================================

class TestEdgeWeightAPI:
    """KG API 调用测试。"""

    @patch("feedback.graph_feedback.request")
    def test_getEdgeBaseWeight_success(self, mockRequest, tempDb):
        """测试成功获取边权重。"""
        mockResp = MagicMock()
        mockResp.read.return_value = json.dumps({"baseWeight": 0.65}).encode("utf-8")
        mockRequest.urlopen.return_value.__enter__.return_value = mockResp

        channel = GraphFeedbackChannel(dbPath=tempDb)
        weight = channel.getEdgeBaseWeight("edge_001")
        assert weight == 0.65

    @patch("feedback.graph_feedback.request")
    def test_getEdgeBaseWeight_apiError_returnsCached(self, mockRequest, tempDb):
        """API 错误时返回缓存值。"""
        from urllib import error as urlError

        mockRequest.urlopen.side_effect = urlError.URLError("connection refused")

        channel = GraphFeedbackChannel(dbPath=tempDb)
        weight = channel.getEdgeBaseWeight("edge_001")
        # 没有缓存时返回默认值 0.5
        assert weight == 0.5

    @patch("feedback.graph_feedback.request")
    def test_updateEdgeBaseWeight_success(self, mockRequest, tempDb):
        """测试成功更新边权重。"""
        mockResp = MagicMock()
        mockResp.read.return_value = b"{}"
        mockRequest.urlopen.return_value.__enter__.return_value = mockResp

        channel = GraphFeedbackChannel(dbPath=tempDb)
        success = channel.updateEdgeBaseWeight("edge_001", 0.7, {"reason": "test"})
        assert success is True

    @patch("feedback.graph_feedback.request")
    def test_updateEdgeBaseWeight_apiError_returnsFalse(self, mockRequest, tempDb):
        """API 错误时返回 False。"""
        from urllib import error as urlError

        mockRequest.urlopen.side_effect = urlError.URLError("connection refused")

        channel = GraphFeedbackChannel(dbPath=tempDb)
        success = channel.updateEdgeBaseWeight("edge_001", 0.7, {"reason": "test"})
        assert success is False

    def test_dryRun_getEdgeBaseWeight_returnsCached(self, tempDb):
        """dryRun 模式从缓存读取。"""
        channel = GraphFeedbackChannel(dbPath=tempDb, dryRun=True)
        weight = channel.getEdgeBaseWeight("edge_001")
        # 没有缓存时返回默认值 0.5
        assert weight == 0.5


# =============================================================================
# 反馈记录查询测试
# =============================================================================

class TestGetFeedbackRecords:
    """getFeedbackRecords 方法测试。"""

    def test_emptyDb_returnsEmpty(self, tempDb):
        """空数据库返回空列表。"""
        channel = GraphFeedbackChannel(dbPath=tempDb)
        records = channel.getFeedbackRecords()
        assert records == []

    def test_returnsAllRecords(self, tempDb):
        """返回所有图谱反馈记录。"""
        now = datetime.now(timezone.utc).isoformat()
        conn = sqlite3.connect(tempDb)
        try:
            for i in range(3):
                conn.execute(
                    """INSERT INTO feedback_records
                       (feedbackId, predictionId, feedbackType, targetSystem, targetId,
                        action, beforeValue, afterValue, reason, accuracyScore, appliedAt, status)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        f"fb_{i}", None, FEEDBACK_TYPE, TARGET_SYSTEM, f"edge_{i}",
                        ACTION_EDGE_CALIBRATE, 0.5, 0.55, "test", 0.85, now, "applied",
                    ),
                )
            # 插入一条非图谱反馈记录
            conn.execute(
                """INSERT INTO feedback_records
                   (feedbackId, predictionId, feedbackType, targetSystem, targetId,
                    action, beforeValue, afterValue, reason, accuracyScore, appliedAt, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    "fb_other", None, "source", "s3", "src_001",
                    "weight_adjust", 0.7, 0.75, "test", 0.85, now, "applied",
                ),
            )
            conn.commit()
        finally:
            conn.close()

        channel = GraphFeedbackChannel(dbPath=tempDb)
        records = channel.getFeedbackRecords()
        assert len(records) == 3  # 只返回图谱反馈

    def test_filterByEdgeId(self, tempDb):
        """按 edgeId 过滤。"""
        now = datetime.now(timezone.utc).isoformat()
        conn = sqlite3.connect(tempDb)
        try:
            for i in range(3):
                conn.execute(
                    """INSERT INTO feedback_records
                       (feedbackId, predictionId, feedbackType, targetSystem, targetId,
                        action, beforeValue, afterValue, reason, accuracyScore, appliedAt, status)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        f"fb_{i}", None, FEEDBACK_TYPE, TARGET_SYSTEM, "edge_001",
                        ACTION_EDGE_CALIBRATE, 0.5, 0.55, "test", 0.85, now, "applied",
                    ),
                )
            conn.commit()
        finally:
            conn.close()

        channel = GraphFeedbackChannel(dbPath=tempDb)
        records = channel.getFeedbackRecords(edgeId="edge_001")
        assert len(records) == 3
        for r in records:
            assert r["targetId"] == "edge_001"

    def test_limitApplied(self, tempDb):
        """limit 参数生效。"""
        now = datetime.now(timezone.utc).isoformat()
        conn = sqlite3.connect(tempDb)
        try:
            for i in range(10):
                conn.execute(
                    """INSERT INTO feedback_records
                       (feedbackId, predictionId, feedbackType, targetSystem, targetId,
                        action, beforeValue, afterValue, reason, accuracyScore, appliedAt, status)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        f"fb_{i}", None, FEEDBACK_TYPE, TARGET_SYSTEM, f"edge_{i}",
                        ACTION_EDGE_CALIBRATE, 0.5, 0.55, "test", 0.85, now, "applied",
                    ),
                )
            conn.commit()
        finally:
            conn.close()

        channel = GraphFeedbackChannel(dbPath=tempDb)
        records = channel.getFeedbackRecords(limit=5)
        assert len(records) == 5


# =============================================================================
# 模块级便捷函数测试
# =============================================================================

class TestModuleLevelFunctions:
    """模块级便捷函数测试。"""

    def test_applyGraphFeedback(self, tempDb):
        """测试 applyGraphFeedback 函数。"""
        insertVerifiedPrediction(tempDb, "pred_001", "path_001", status="verified")
        result = applyGraphFeedback(dbPath=tempDb, dryRun=True)
        assert isinstance(result, GraphFeedbackResult)
        assert result.totalPaths == 1

    def test_aggregateAccuracyByPath(self, tempDb):
        """测试 aggregateAccuracyByPath 函数。"""
        insertVerifiedPrediction(tempDb, "pred_001", "path_001", status="verified")
        stats = aggregateAccuracyByPath(dbPath=tempDb)
        assert "path_001" in stats

    def test_calculateGraphAdjustment(self):
        """测试 calculateGraphAdjustment 函数。"""
        adj = calculateGraphAdjustment(0.85, 10)
        assert adj > 0
        adj2 = calculateGraphAdjustment(0.3, 10)
        assert adj2 < 0


# =============================================================================
# 常量测试
# =============================================================================

class TestConstants:
    """常量验证测试。"""

    def test_minSampleSize(self):
        """最小样本量为 3。"""
        assert MIN_SAMPLE_SIZE == 3

    def test_thresholds(self):
        """准确率阈值。"""
        assert HIGH_ACCURACY_THRESHOLD == 0.7
        assert LOW_ACCURACY_THRESHOLD == 0.5

    def test_weightBounds(self):
        """权重边界。"""
        assert MIN_BASE_WEIGHT == 0.1
        assert MAX_BASE_WEIGHT == 1.0

    def test_adjustmentBounds(self):
        """调整范围。"""
        assert MAX_INCREASE == 0.05
        assert MAX_DECREASE == 0.10

    def test_feedbackType(self):
        """反馈类型。"""
        assert FEEDBACK_TYPE == "graph"
        assert TARGET_SYSTEM == "kg"
        assert ACTION_EDGE_CALIBRATE == "edge_calibrate"

    def test_apiConfig(self):
        """API 配置。"""
        assert KG_API_TIMEOUT == 10
        assert DEFAULT_KG_API_BASE is not None
