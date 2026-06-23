"""
T12.1 信源反馈通道测试

测试覆盖：
    - SourceStat / FeedbackAction / SourceFeedbackResult 数据类
    - SourceFeedbackChannel 核心方法
    - aggregateAccuracyBySource 信源准确率聚合
    - calculateAdjustment 权重调整计算
    - applyFeedback 端到端反馈流程
    - getSourceAuthority / updateSourceAuthority S3 API 调用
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

from feedback.source_feedback import (
    ACTION_WEIGHT_ADJUST,
    DEFAULT_S3_API_BASE,
    DECREASE_FACTOR,
    FEEDBACK_TYPE,
    HIGH_ACCURACY_THRESHOLD,
    INCREASE_FACTOR,
    LOW_ACCURACY_THRESHOLD,
    MAX_DECREASE,
    MAX_INCREASE,
    MAX_AUTHORITY,
    MIN_AUTHORITY,
    MIN_SAMPLE_SIZE,
    S3_API_TIMEOUT,
    TARGET_SYSTEM,
    FeedbackAction,
    SourceFeedbackChannel,
    SourceFeedbackResult,
    SourceStat,
    aggregateAccuracyBySource,
    applySourceFeedback,
    calculateSourceAdjustment,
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
    sourceId: str,
    status: str = "verified",
    accuracyScore: float = 0.85,
    confidence: float = 0.8,
    daysAgo: int = 10,
) -> None:
    """插入已验证的预测项（含 sourceId）。"""
    now = datetime.now(timezone.utc)
    createdAt = (now - timedelta(days=daysAgo)).isoformat()
    verifiedAt = (now - timedelta(days=1)).isoformat()
    expiresAt = (now + timedelta(days=90)).isoformat()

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
                 verifiedAt, expiresAt, createdAt, sourceId)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                predictionId,
                "rpt_001",
                "company_impact",
                "测试预测",
                "up",
                "2026 Q3",
                confidence,
                "财报数据",
                status,
                json.dumps({"direction": "up", "magnitude": 12.0}),
                accuracyScore,
                verifiedAt,
                expiresAt,
                createdAt,
                sourceId,
            ),
        )
        conn.commit()
    finally:
        conn.close()


# =============================================================================
# 1. SourceStat 数据类测试
# =============================================================================

class TestSourceStat:
    """SourceStat 数据类测试。"""

    def test_sourceStat_creation(self):
        """测试 SourceStat 创建。"""
        stat = SourceStat(
            sourceId="src_001",
            total=10,
            verified=8,
            falsified=2,
            accuracy=0.8,
        )
        assert stat.sourceId == "src_001"
        assert stat.total == 10
        assert stat.verified == 8
        assert stat.falsified == 2
        assert stat.accuracy == 0.8
        assert stat.avgConfidence == 0.0
        assert stat.avgAccuracyScore == 0.0

    def test_sourceStat_toDict(self):
        """测试 SourceStat.toDict。"""
        stat = SourceStat(
            sourceId="src_001",
            total=10,
            verified=8,
            falsified=2,
            accuracy=0.8,
            avgConfidence=0.75,
            avgAccuracyScore=0.82,
        )
        d = stat.toDict()
        assert d["sourceId"] == "src_001"
        assert d["total"] == 10
        assert d["verified"] == 8
        assert d["falsified"] == 2
        assert d["accuracy"] == 0.8
        assert d["avgConfidence"] == 0.75
        assert d["avgAccuracyScore"] == 0.82

    def test_sourceStat_defaultValues(self):
        """测试 SourceStat 默认值。"""
        stat = SourceStat(
            sourceId="src_001",
            total=0,
            verified=0,
            falsified=0,
            accuracy=0.0,
        )
        assert stat.avgConfidence == 0.0
        assert stat.avgAccuracyScore == 0.0


# =============================================================================
# 2. FeedbackAction 数据类测试
# =============================================================================

class TestFeedbackAction:
    """FeedbackAction 数据类测试。"""

    def test_feedbackAction_creation(self):
        """测试 FeedbackAction 创建。"""
        action = FeedbackAction(
            feedbackId="fb_001",
            sourceId="src_001",
            beforeValue=0.7,
            afterValue=0.75,
            adjustment=0.05,
            reason="历史准确率 0.85",
            sampleSize=10,
            accuracy=0.85,
        )
        assert action.feedbackId == "fb_001"
        assert action.sourceId == "src_001"
        assert action.beforeValue == 0.7
        assert action.afterValue == 0.75
        assert action.adjustment == 0.05
        assert action.skipped is False

    def test_feedbackAction_toDict(self):
        """测试 FeedbackAction.toDict。"""
        action = FeedbackAction(
            feedbackId="fb_001",
            sourceId="src_001",
            beforeValue=0.7,
            afterValue=0.75,
            adjustment=0.05,
            reason="历史准确率 0.85",
            sampleSize=10,
            accuracy=0.85,
            appliedAt="2026-06-22T10:00:00+00:00",
            skipped=False,
        )
        d = action.toDict()
        assert d["feedbackId"] == "fb_001"
        assert d["sourceId"] == "src_001"
        assert d["beforeValue"] == 0.7
        assert d["afterValue"] == 0.75
        assert d["adjustment"] == 0.05
        assert d["skipped"] is False

    def test_feedbackAction_skipped(self):
        """测试 FeedbackAction 跳过标记。"""
        action = FeedbackAction(
            feedbackId="fb_002",
            sourceId="src_002",
            beforeValue=0.7,
            afterValue=0.7,
            adjustment=0.0,
            reason="样本量不足",
            sampleSize=3,
            accuracy=0.5,
            skipped=True,
        )
        assert action.skipped is True
        assert action.adjustment == 0.0


# =============================================================================
# 3. SourceFeedbackResult 数据类测试
# =============================================================================

class TestSourceFeedbackResult:
    """SourceFeedbackResult 数据类测试。"""

    def test_result_defaultValues(self):
        """测试 SourceFeedbackResult 默认值。"""
        result = SourceFeedbackResult()
        assert result.totalSources == 0
        assert result.adjustedSources == 0
        assert result.skippedSources == 0
        assert result.actions == []

    def test_result_withActions(self):
        """测试 SourceFeedbackResult 带动作。"""
        action = FeedbackAction(
            feedbackId="fb_001",
            sourceId="src_001",
            beforeValue=0.7,
            afterValue=0.75,
            adjustment=0.05,
            reason="历史准确率 0.85",
            sampleSize=10,
            accuracy=0.85,
        )
        result = SourceFeedbackResult(
            totalSources=1,
            adjustedSources=1,
            skippedSources=0,
            actions=[action],
        )
        assert result.totalSources == 1
        assert result.adjustedSources == 1
        assert len(result.actions) == 1

    def test_result_toDict(self):
        """测试 SourceFeedbackResult.toDict。"""
        result = SourceFeedbackResult(
            totalSources=3,
            adjustedSources=2,
            skippedSources=1,
        )
        d = result.toDict()
        assert d["totalSources"] == 3
        assert d["adjustedSources"] == 2
        assert d["skippedSources"] == 1
        assert d["actions"] == []


# =============================================================================
# 4. calculateAdjustment 权重调整计算测试
# =============================================================================

class TestCalculateAdjustment:
    """calculateAdjustment 权重调整计算测试。"""

    def test_highAccuracy_increase(self):
        """测试高准确率提升权重。"""
        channel = SourceFeedbackChannel(dryRun=True)
        # 准确率 0.8 > 0.7，样本 10 ≥ 5
        adjustment = channel.calculateAdjustment(0.8, 10)
        # (0.8 - 0.7) * 0.3 = 0.03
        assert adjustment == pytest.approx(0.03, abs=0.001)
        assert adjustment > 0

    def test_highAccuracy_maxIncrease(self):
        """测试高准确率最大提升。"""
        channel = SourceFeedbackChannel(dryRun=True)
        # 准确率 1.0，(1.0 - 0.7) * 0.3 = 0.09 < 0.1
        adjustment = channel.calculateAdjustment(1.0, 10)
        assert adjustment == pytest.approx(0.09, abs=0.001)
        assert adjustment <= MAX_INCREASE

    def test_highAccuracy_cappedAtMax(self):
        """测试高准确率上限。"""
        channel = SourceFeedbackChannel(dryRun=True)
        # 准确率 1.0，但 INCREASE_FACTOR 设大 → 确保不超过 MAX_INCREASE
        # (1.0 - 0.7) * 0.3 = 0.09 < 0.1，所以不会被 cap
        adjustment = channel.calculateAdjustment(1.0, 100)
        assert adjustment <= MAX_INCREASE

    def test_lowAccuracy_decrease(self):
        """测试低准确率降低权重。"""
        channel = SourceFeedbackChannel(dryRun=True)
        # 准确率 0.3 < 0.5，样本 10 ≥ 5
        adjustment = channel.calculateAdjustment(0.3, 10)
        # (0.5 - 0.3) * 0.4 = 0.08，取负 = -0.08
        assert adjustment == pytest.approx(-0.08, abs=0.001)
        assert adjustment < 0

    def test_lowAccuracy_maxDecrease(self):
        """测试低准确率最大降低。"""
        channel = SourceFeedbackChannel(dryRun=True)
        # 准确率 0.0，(0.5 - 0.0) * 0.4 = 0.2 = MAX_DECREASE
        adjustment = channel.calculateAdjustment(0.0, 10)
        assert adjustment == pytest.approx(-MAX_DECREASE, abs=0.001)
        assert adjustment >= -MAX_DECREASE

    def test_mediumAccuracy_noChange(self):
        """测试中等准确率不调整。"""
        channel = SourceFeedbackChannel(dryRun=True)
        # 准确率 0.6 在 0.5-0.7 之间
        adjustment = channel.calculateAdjustment(0.6, 10)
        assert adjustment == 0.0

    def test_insufficientSamples_noChange(self):
        """测试样本不足不调整。"""
        channel = SourceFeedbackChannel(dryRun=True)
        # 样本 4 < 5
        adjustment = channel.calculateAdjustment(0.9, 4)
        assert adjustment == 0.0

    def test_boundary_highThreshold(self):
        """测试高准确率边界值。"""
        channel = SourceFeedbackChannel(dryRun=True)
        # 准确率刚好 0.7，不大于 0.7，不调整
        adjustment = channel.calculateAdjustment(0.7, 10)
        assert adjustment == 0.0

    def test_boundary_lowThreshold(self):
        """测试低准确率边界值。"""
        channel = SourceFeedbackChannel(dryRun=True)
        # 准确率刚好 0.5，不小于 0.5，不调整
        adjustment = channel.calculateAdjustment(0.5, 10)
        assert adjustment == 0.0

    def test_boundary_minSampleSize(self):
        """测试最小样本量边界值。"""
        channel = SourceFeedbackChannel(dryRun=True)
        # 样本刚好 5，应调整
        adjustment = channel.calculateAdjustment(0.8, 5)
        assert adjustment > 0


# =============================================================================
# 5. aggregateAccuracyBySource 信源准确率聚合测试
# =============================================================================

class TestAggregateAccuracyBySource:
    """aggregateAccuracyBySource 信源准确率聚合测试。"""

    def test_emptyDb_returnsEmpty(self, tempDb):
        """测试空数据库返回空。"""
        channel = SourceFeedbackChannel(dbPath=tempDb, dryRun=True)
        stats = channel.aggregateAccuracyBySource()
        assert stats == {}

    def test_singleSource_singlePrediction(self, tempDb):
        """测试单个信源单条预测。"""
        insertVerifiedPrediction(tempDb, "pred_001", "src_001", status="verified")
        channel = SourceFeedbackChannel(dbPath=tempDb, dryRun=True)
        stats = channel.aggregateAccuracyBySource()
        assert "src_001" in stats
        assert stats["src_001"].total == 1
        assert stats["src_001"].verified == 1
        assert stats["src_001"].falsified == 0
        assert stats["src_001"].accuracy == 1.0

    def test_multipleSources(self, tempDb):
        """测试多个信源。"""
        insertVerifiedPrediction(tempDb, "pred_001", "src_001", status="verified")
        insertVerifiedPrediction(tempDb, "pred_002", "src_001", status="falsified", accuracyScore=0.3)
        insertVerifiedPrediction(tempDb, "pred_003", "src_002", status="verified")
        insertVerifiedPrediction(tempDb, "pred_004", "src_002", status="verified")

        channel = SourceFeedbackChannel(dbPath=tempDb, dryRun=True)
        stats = channel.aggregateAccuracyBySource()

        assert len(stats) == 2
        assert stats["src_001"].total == 2
        assert stats["src_001"].verified == 1
        assert stats["src_001"].falsified == 1
        assert stats["src_001"].accuracy == 0.5

        assert stats["src_002"].total == 2
        assert stats["src_002"].verified == 2
        assert stats["src_002"].accuracy == 1.0

    def test_pendingPredictions_excluded(self, tempDb):
        """测试 pending 预测被排除。"""
        insertVerifiedPrediction(tempDb, "pred_001", "src_001", status="verified")
        # 插入 pending 预测
        insertVerifiedPrediction(tempDb, "pred_002", "src_001", status="pending")

        channel = SourceFeedbackChannel(dbPath=tempDb, dryRun=True)
        stats = channel.aggregateAccuracyBySource()

        assert "src_001" in stats
        assert stats["src_001"].total == 1  # 只算 verified/falsified

    def test_noSourceId_excluded(self, tempDb):
        """测试无 sourceId 的预测被排除。"""
        insertVerifiedPrediction(tempDb, "pred_001", "src_001", status="verified")
        # 插入无 sourceId 的预测
        conn = sqlite3.connect(tempDb)
        try:
            conn.execute(
                "INSERT INTO predictions (predictionId, reportId, type, prediction, "
                "direction, predictedTiming, confidence, status, expiresAt, createdAt, sourceId) "
                "VALUES ('pred_002', 'rpt_001', 'company_impact', 'test', 'up', '2026 Q3', "
                "0.8, 'verified', '2026-12-31', '2026-06-01', NULL)"
            )
            conn.commit()
        finally:
            conn.close()

        channel = SourceFeedbackChannel(dbPath=tempDb, dryRun=True)
        stats = channel.aggregateAccuracyBySource()

        assert "src_001" in stats
        assert stats["src_001"].total == 1

    def test_avgConfidence_calculated(self, tempDb):
        """测试平均置信度计算。"""
        insertVerifiedPrediction(tempDb, "pred_001", "src_001", confidence=0.8)
        insertVerifiedPrediction(tempDb, "pred_002", "src_001", confidence=0.6)

        channel = SourceFeedbackChannel(dbPath=tempDb, dryRun=True)
        stats = channel.aggregateAccuracyBySource()

        assert stats["src_001"].avgConfidence == pytest.approx(0.7, abs=0.01)

    def test_avgAccuracyScore_calculated(self, tempDb):
        """测试平均准确度计算。"""
        insertVerifiedPrediction(tempDb, "pred_001", "src_001", accuracyScore=0.9)
        insertVerifiedPrediction(tempDb, "pred_002", "src_001", status="falsified", accuracyScore=0.3)

        channel = SourceFeedbackChannel(dbPath=tempDb, dryRun=True)
        stats = channel.aggregateAccuracyBySource()

        assert stats["src_001"].avgAccuracyScore == pytest.approx(0.6, abs=0.01)


# =============================================================================
# 6. applyFeedback 端到端反馈测试
# =============================================================================

class TestApplyFeedback:
    """applyFeedback 端到端反馈测试。"""

    def test_dryRun_noRecords(self, tempDb):
        """测试干跑模式不写入记录。"""
        insertVerifiedPrediction(tempDb, "pred_001", "src_001", status="verified")
        insertVerifiedPrediction(tempDb, "pred_002", "src_001", status="verified")
        insertVerifiedPrediction(tempDb, "pred_003", "src_001", status="verified")
        insertVerifiedPrediction(tempDb, "pred_004", "src_001", status="verified")
        insertVerifiedPrediction(tempDb, "pred_005", "src_001", status="verified")

        channel = SourceFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.applyFeedback()

        assert result.totalSources == 1
        assert result.adjustedSources == 1
        assert result.skippedSources == 0

        # 验证没有写入 feedback_records
        conn = sqlite3.connect(tempDb)
        try:
            cursor = conn.execute("SELECT COUNT(*) FROM feedback_records")
            assert cursor.fetchone()[0] == 0
        finally:
            conn.close()

    def test_dryRun_highAccuracy_increase(self, tempDb):
        """测试干跑模式高准确率提升权重。"""
        # 5 条 verified 预测，准确率 1.0
        for i in range(5):
            insertVerifiedPrediction(
                tempDb, f"pred_{i:03d}", "src_001",
                status="verified", accuracyScore=1.0,
            )

        channel = SourceFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.applyFeedback()

        assert result.totalSources == 1
        assert result.adjustedSources == 1
        action = result.actions[0]
        assert action.adjustment > 0
        assert action.afterValue > action.beforeValue
        assert action.skipped is False

    def test_dryRun_lowAccuracy_decrease(self, tempDb):
        """测试干跑模式低准确率降低权重。"""
        # 5 条 falsified 预测，准确率 0.0
        for i in range(5):
            insertVerifiedPrediction(
                tempDb, f"pred_{i:03d}", "src_001",
                status="falsified", accuracyScore=0.0,
            )

        channel = SourceFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.applyFeedback()

        assert result.totalSources == 1
        assert result.adjustedSources == 1
        action = result.actions[0]
        assert action.adjustment < 0
        assert action.afterValue < action.beforeValue

    def test_dryRun_mediumAccuracy_skipped(self, tempDb):
        """测试干跑模式中等准确率跳过。"""
        # 3 verified + 3 falsified = 准确率 0.5
        for i in range(3):
            insertVerifiedPrediction(tempDb, f"pred_v{i}", "src_001", status="verified")
        for i in range(3):
            insertVerifiedPrediction(tempDb, f"pred_f{i}", "src_001", status="falsified", accuracyScore=0.3)

        channel = SourceFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.applyFeedback()

        assert result.totalSources == 1
        assert result.skippedSources == 1
        action = result.actions[0]
        assert action.adjustment == 0.0
        assert action.skipped is True

    def test_dryRun_insufficientSamples_skipped(self, tempDb):
        """测试干跑模式样本不足跳过。"""
        # 只有 3 条预测（< 5）
        for i in range(3):
            insertVerifiedPrediction(tempDb, f"pred_{i}", "src_001", status="verified")

        channel = SourceFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.applyFeedback()

        assert result.totalSources == 1
        assert result.skippedSources == 1
        action = result.actions[0]
        assert action.skipped is True
        assert "样本量不足" in action.reason

    def test_multipleSources_mixed(self, tempDb):
        """测试多信源混合结果。"""
        # src_001: 5 verified → 高准确率 → 提升
        for i in range(5):
            insertVerifiedPrediction(tempDb, f"pred_a{i}", "src_001", status="verified")
        # src_002: 5 falsified → 低准确率 → 降低
        for i in range(5):
            insertVerifiedPrediction(tempDb, f"pred_b{i}", "src_002", status="falsified", accuracyScore=0.2)
        # src_003: 3 verified → 样本不足 → 跳过
        for i in range(3):
            insertVerifiedPrediction(tempDb, f"pred_c{i}", "src_003", status="verified")

        channel = SourceFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.applyFeedback()

        assert result.totalSources == 3
        assert result.adjustedSources == 2  # src_001 和 src_002
        assert result.skippedSources == 1   # src_003

    def test_applyFeedback_writesRecords(self, tempDb):
        """测试非干跑模式写入反馈记录。"""
        for i in range(5):
            insertVerifiedPrediction(tempDb, f"pred_{i}", "src_001", status="verified")

        channel = SourceFeedbackChannel(dbPath=tempDb, dryRun=False)
        # mock S3 API 调用
        with patch.object(channel, "getSourceAuthority", return_value=0.7), \
             patch.object(channel, "updateSourceAuthority", return_value=True):
            result = channel.applyFeedback()

        assert result.adjustedSources == 1

        # 验证写入 feedback_records
        conn = sqlite3.connect(tempDb)
        try:
            cursor = conn.execute("SELECT COUNT(*) FROM feedback_records")
            assert cursor.fetchone()[0] == 1
        finally:
            conn.close()


# =============================================================================
# 7. getSourceAuthority / updateSourceAuthority API 测试
# =============================================================================

class TestSourceAuthorityAPI:
    """getSourceAuthority / updateSourceAuthority API 测试。"""

    def test_getSourceAuthority_dryRun_returnsDefault(self, tempDb):
        """测试干跑模式获取默认权重。"""
        channel = SourceFeedbackChannel(dbPath=tempDb, dryRun=True)
        authority = channel.getSourceAuthority("src_001")
        assert authority == 0.7  # 默认值

    def test_getSourceAuthority_dryRun_returnsCached(self, tempDb):
        """测试干跑模式获取缓存权重。"""
        # 先写入一条 feedback_record
        conn = sqlite3.connect(tempDb)
        try:
            conn.execute(
                "INSERT INTO feedback_records (feedbackId, feedbackType, targetSystem, "
                "targetId, action, beforeValue, afterValue, reason, accuracyScore, "
                "appliedAt, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("fb_001", FEEDBACK_TYPE, TARGET_SYSTEM, "src_001",
                 ACTION_WEIGHT_ADJUST, 0.7, 0.85, "test", 0.8,
                 datetime.now(timezone.utc).isoformat(), "applied"),
            )
            conn.commit()
        finally:
            conn.close()

        channel = SourceFeedbackChannel(dbPath=tempDb, dryRun=True)
        authority = channel.getSourceAuthority("src_001")
        assert authority == 0.85

    def test_getSourceAuthority_apiError_returnsCached(self, tempDb):
        """测试 API 错误时返回缓存值。"""
        channel = SourceFeedbackChannel(dbPath=tempDb, dryRun=False, s3ApiBase="http://invalid:9999")
        authority = channel.getSourceAuthority("src_001")
        # API 不可用，返回默认值 0.7
        assert authority == 0.7

    def test_updateSourceAuthority_dryRun_returnsTrue(self, tempDb):
        """测试干跑模式更新返回 True。"""
        channel = SourceFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.updateSourceAuthority("src_001", 0.85, {"reason": "test"})
        assert result is True

    def test_updateSourceAuthority_apiError_returnsFalse(self, tempDb):
        """测试 API 错误时更新返回 False。"""
        channel = SourceFeedbackChannel(dbPath=tempDb, dryRun=False, s3ApiBase="http://invalid:9999")
        result = channel.updateSourceAuthority("src_001", 0.85, {"reason": "test"})
        assert result is False


# =============================================================================
# 8. getFeedbackRecords 反馈记录查询测试
# =============================================================================

class TestGetFeedbackRecords:
    """getFeedbackRecords 反馈记录查询测试。"""

    def test_emptyDb_returnsEmpty(self, tempDb):
        """测试空数据库返回空。"""
        channel = SourceFeedbackChannel(dbPath=tempDb, dryRun=True)
        records = channel.getFeedbackRecords()
        assert records == []

    def test_getAllRecords(self, tempDb):
        """测试获取所有记录。"""
        now = datetime.now(timezone.utc).isoformat()
        conn = sqlite3.connect(tempDb)
        try:
            for i in range(3):
                conn.execute(
                    "INSERT INTO feedback_records (feedbackId, feedbackType, targetSystem, "
                    "targetId, action, beforeValue, afterValue, reason, accuracyScore, "
                    "appliedAt, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (f"fb_{i}", FEEDBACK_TYPE, TARGET_SYSTEM, f"src_{i}",
                     ACTION_WEIGHT_ADJUST, 0.7, 0.8, "test", 0.85, now, "applied"),
                )
            conn.commit()
        finally:
            conn.close()

        channel = SourceFeedbackChannel(dbPath=tempDb, dryRun=True)
        records = channel.getFeedbackRecords()
        assert len(records) == 3

    def test_getRecordsBySourceId(self, tempDb):
        """测试按信源 ID 过滤。"""
        now = datetime.now(timezone.utc).isoformat()
        conn = sqlite3.connect(tempDb)
        try:
            conn.execute(
                "INSERT INTO feedback_records (feedbackId, feedbackType, targetSystem, "
                "targetId, action, beforeValue, afterValue, reason, accuracyScore, "
                "appliedAt, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("fb_001", FEEDBACK_TYPE, TARGET_SYSTEM, "src_001",
                 ACTION_WEIGHT_ADJUST, 0.7, 0.8, "test", 0.85, now, "applied"),
            )
            conn.execute(
                "INSERT INTO feedback_records (feedbackId, feedbackType, targetSystem, "
                "targetId, action, beforeValue, afterValue, reason, accuracyScore, "
                "appliedAt, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("fb_002", FEEDBACK_TYPE, TARGET_SYSTEM, "src_002",
                 ACTION_WEIGHT_ADJUST, 0.7, 0.6, "test", 0.4, now, "applied"),
            )
            conn.commit()
        finally:
            conn.close()

        channel = SourceFeedbackChannel(dbPath=tempDb, dryRun=True)
        records = channel.getFeedbackRecords(sourceId="src_001")
        assert len(records) == 1
        assert records[0]["targetId"] == "src_001"

    def test_limitApplied(self, tempDb):
        """测试 limit 参数。"""
        now = datetime.now(timezone.utc).isoformat()
        conn = sqlite3.connect(tempDb)
        try:
            for i in range(10):
                conn.execute(
                    "INSERT INTO feedback_records (feedbackId, feedbackType, targetSystem, "
                    "targetId, action, beforeValue, afterValue, reason, accuracyScore, "
                    "appliedAt, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (f"fb_{i}", FEEDBACK_TYPE, TARGET_SYSTEM, "src_001",
                     ACTION_WEIGHT_ADJUST, 0.7, 0.8, "test", 0.85, now, "applied"),
                )
            conn.commit()
        finally:
            conn.close()

        channel = SourceFeedbackChannel(dbPath=tempDb, dryRun=True)
        records = channel.getFeedbackRecords(limit=5)
        assert len(records) == 5


# =============================================================================
# 9. 模块级便捷函数测试
# =============================================================================

class TestModuleLevelFunctions:
    """模块级便捷函数测试。"""

    def test_applySourceFeedback_dryRun(self, tempDb):
        """测试模块级 applySourceFeedback。"""
        for i in range(5):
            insertVerifiedPrediction(tempDb, f"pred_{i}", "src_001", status="verified")

        result = applySourceFeedback(dbPath=tempDb, dryRun=True)
        assert result.totalSources == 1
        assert result.adjustedSources == 1

    def test_aggregateAccuracyBySource_moduleLevel(self, tempDb):
        """测试模块级 aggregateAccuracyBySource。"""
        insertVerifiedPrediction(tempDb, "pred_001", "src_001", status="verified")
        stats = aggregateAccuracyBySource(dbPath=tempDb)
        assert "src_001" in stats
        assert stats["src_001"].total == 1

    def test_calculateSourceAdjustment_moduleLevel(self):
        """测试模块级 calculateSourceAdjustment。"""
        # 高准确率
        assert calculateSourceAdjustment(0.9, 10) > 0
        # 低准确率
        assert calculateSourceAdjustment(0.3, 10) < 0
        # 中等准确率
        assert calculateSourceAdjustment(0.6, 10) == 0.0
        # 样本不足
        assert calculateSourceAdjustment(0.9, 3) == 0.0


# =============================================================================
# 10. 常量测试
# =============================================================================

class TestConstants:
    """常量测试。"""

    def test_minSampleSize(self):
        """测试最小样本量。"""
        assert MIN_SAMPLE_SIZE == 5

    def test_accuracyThresholds(self):
        """测试准确率阈值。"""
        assert HIGH_ACCURACY_THRESHOLD == 0.7
        assert LOW_ACCURACY_THRESHOLD == 0.5

    def test_adjustmentLimits(self):
        """测试调整范围。"""
        assert MAX_INCREASE == 0.1
        assert MAX_DECREASE == 0.2
        assert MIN_AUTHORITY == 0.1
        assert MAX_AUTHORITY == 1.0

    def test_adjustmentFactors(self):
        """测试调整系数。"""
        assert INCREASE_FACTOR == 0.3
        assert DECREASE_FACTOR == 0.4

    def test_feedbackType(self):
        """测试反馈类型常量。"""
        assert FEEDBACK_TYPE == "source"
        assert TARGET_SYSTEM == "s3"
        assert ACTION_WEIGHT_ADJUST == "weight_adjust"

    def test_s3ApiConfig(self):
        """测试 S3 API 配置。"""
        assert DEFAULT_S3_API_BASE.startswith("http")
        assert S3_API_TIMEOUT > 0
