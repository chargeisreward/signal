"""
T12.8 反馈通道端到端集成测试

测试 4 个反馈通道的端到端集成：
    - 信源反馈通道（→ S3）
    - 推理反馈通道（→ Layer 3）
    - 图谱反馈通道（→ KG）
    - Prompt 反馈通道（→ Layer 3）

测试场景：
    - 完整反馈闭环：验证 → 分发 → 反馈 → 记录
    - 多通道协同工作
    - 反馈分发器集成
    - 定时调度器集成
    - 反馈记录归档集成
"""

import json
import os
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone

import pytest

from feedback.db import initFeedbackDb, getFeedbackDb
from feedback.source_feedback import SourceFeedbackChannel
from feedback.core_reasoning_feedback import ReasoningFeedbackChannel
from feedback.graph_feedback import GraphFeedbackChannel
from feedback.prompt_feedback import PromptFeedbackChannel
from feedback.feedback_dispatcher import (
    FeedbackDispatcher,
    CHANNEL_SOURCE,
    CHANNEL_REASONING,
    CHANNEL_GRAPH,
    CHANNEL_PROMPT,
    STATUS_SUCCESS,
)
from feedback.feedback_logger import FeedbackLogger, STATUS_APPLIED
from feedback.feedback_scheduler import (
    FeedbackScheduler,
    TASK_WEEKLY_SOURCE,
    TASK_WEEKLY_GRAPH,
)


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


def insertVerifiedPrediction(
    dbPath: str,
    predictionId: str,
    sourceId: str = "src_001",
    pathId: str = "path_001",
    status: str = "verified",
    accuracyScore: float = 0.85,
    confidence: float = 0.8,
    daysAgo: int = 10,
    errorType: str = "direction",
    edgeIds=None,
) -> None:
    """插入已验证的预测项。"""
    if edgeIds is None:
        edgeIds = ["edge_001", "edge_002"]

    now = datetime.now(timezone.utc)
    createdAt = (now - timedelta(days=daysAgo)).isoformat()
    verifiedAt = (now - timedelta(days=1)).isoformat()
    expiresAt = (now + timedelta(days=90)).isoformat()

    actualOutcome = json.dumps({
        "edgeIds": edgeIds,
        "errorType": errorType,
        "result": "matched" if status == "verified" else "mismatch",
    })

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
                 verifiedAt, expiresAt, createdAt, sourceId, pathId)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                sourceId,
                pathId,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def insertErrorPattern(
    dbPath: str,
    errorType: str,
    count: int = 5,
) -> None:
    """插入错误模式记录。"""
    now = datetime.now(timezone.utc).isoformat()
    conn = sqlite3.connect(dbPath)
    try:
        conn.execute(
            """
            INSERT INTO reasoning_error_patterns
                (periodStart, periodEnd, errorType, count, commonFactor,
                 examples, recommendations, createdAt)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (now, now, errorType, count, "", "[]", "[]", now),
        )
        conn.commit()
    finally:
        conn.close()


# =============================================================================
# 单通道端到端测试
# =============================================================================

class TestSourceFeedbackE2E:
    """信源反馈通道端到端测试。"""

    def test_fullLoop_dryRun(self, tempDb):
        """完整闭环：验证 → 信源反馈（dryRun）。"""
        # 1. 插入已验证预测
        for i in range(5):
            insertVerifiedPrediction(
                tempDb, f"pred_{i}", sourceId="src_001", status="verified"
            )

        # 2. 执行信源反馈
        channel = SourceFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.applyFeedback()

        # 3. 验证结果
        assert result.totalSources == 1
        assert result.adjustedSources + result.skippedSources == 1

    def test_highAccuracy_adjustsWeight(self, tempDb):
        """高准确率调整权重。"""
        for i in range(10):
            insertVerifiedPrediction(
                tempDb, f"pred_{i}", sourceId="src_001", status="verified"
            )

        channel = SourceFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.applyFeedback()

        # 准确率 1.0 > 0.7，应该调整
        assert result.adjustedSources == 1
        action = result.actions[0]
        assert action.adjustment > 0

    def test_lowAccuracy_adjustsWeight(self, tempDb):
        """低准确率调整权重。"""
        for i in range(10):
            insertVerifiedPrediction(
                tempDb, f"pred_{i}", sourceId="src_001", status="falsified"
            )

        channel = SourceFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.applyFeedback()

        # 准确率 0.0 < 0.5，应该调整
        assert result.adjustedSources == 1
        action = result.actions[0]
        assert action.adjustment < 0


class TestReasoningFeedbackE2E:
    """推理反馈通道端到端测试。"""

    def test_fullLoop_dryRun(self, tempDb):
        """完整闭环：验证 → 推理反馈（dryRun）。"""
        for i in range(5):
            insertVerifiedPrediction(
                tempDb, f"pred_{i}", status="falsified", errorType="direction"
            )

        channel = ReasoningFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.identifyReasoningErrors()

        assert result.totalPredictions > 0
        assert result.falsifiedCount > 0

    def test_errorPatternIdentified(self, tempDb):
        """错误模式被识别。"""
        for i in range(5):
            insertVerifiedPrediction(
                tempDb, f"pred_{i}", status="falsified", errorType="direction"
            )

        channel = ReasoningFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.identifyReasoningErrors()

        # 应该识别出 direction 错误
        assert "direction" in result.errorPatterns


class TestGraphFeedbackE2E:
    """图谱反馈通道端到端测试。"""

    def test_fullLoop_dryRun(self, tempDb):
        """完整闭环：验证 → 图谱反馈（dryRun）。"""
        for i in range(5):
            insertVerifiedPrediction(
                tempDb, f"pred_{i}", pathId="path_001", status="verified"
            )

        channel = GraphFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.applyFeedback()

        assert result.totalPaths == 1
        assert result.totalEdges > 0

    def test_highAccuracy_adjustsEdgeWeight(self, tempDb):
        """高准确率调整边权重。"""
        for i in range(5):
            insertVerifiedPrediction(
                tempDb, f"pred_{i}", pathId="path_001", status="verified"
            )

        channel = GraphFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.applyFeedback()

        # 准确率 1.0 > 0.7，应该有调整
        adjustedCount = sum(1 for c in result.calibrations if not c.skipped)
        assert adjustedCount > 0


class TestPromptFeedbackE2E:
    """Prompt 反馈通道端到端测试。"""

    def test_fullLoop_dryRun(self, tempDb):
        """完整闭环：错误模式 → Prompt 建议（dryRun）。"""
        insertErrorPattern(tempDb, "direction", count=5)

        channel = PromptFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.applyFeedback()

        assert result.totalSuggestions > 0

    def test_suggestionsGenerated(self, tempDb):
        """建议被生成。"""
        insertErrorPattern(tempDb, "direction", count=5)
        insertErrorPattern(tempDb, "magnitude_over", count=4)

        channel = PromptFeedbackChannel(dbPath=tempDb, dryRun=True)
        result = channel.applyFeedback()

        # 应该为多种 prompt 类型生成建议
        assert result.totalSuggestions > 0


# =============================================================================
# 多通道集成测试
# =============================================================================

class TestMultiChannelIntegration:
    """多通道集成测试。"""

    def test_dispatcher_allChannels(self, tempDb):
        """分发器执行所有通道。"""
        # 插入数据
        for i in range(5):
            insertVerifiedPrediction(tempDb, f"pred_{i}")
        insertErrorPattern(tempDb, "direction", count=5)

        dispatcher = FeedbackDispatcher(dbPath=tempDb, dryRun=True)
        result = dispatcher.dispatch()

        assert result.totalChannels == 4
        assert result.successChannels == 4
        assert result.failedChannels == 0

    def test_dispatcher_specificChannels(self, tempDb):
        """分发器执行指定通道。"""
        for i in range(5):
            insertVerifiedPrediction(tempDb, f"pred_{i}")

        dispatcher = FeedbackDispatcher(
            dbPath=tempDb,
            dryRun=True,
            channels=[CHANNEL_SOURCE, CHANNEL_GRAPH],
        )
        result = dispatcher.dispatch()

        assert result.totalChannels == 2
        assert result.successChannels == 2

    def test_dispatcher_recordsToDb(self, tempDb):
        """分发器非 dryRun 模式记录到数据库。"""
        for i in range(5):
            insertVerifiedPrediction(tempDb, f"pred_{i}")
        insertErrorPattern(tempDb, "direction", count=5)

        dispatcher = FeedbackDispatcher(dbPath=tempDb, dryRun=False)
        dispatcher.dispatch()

        # 验证 feedback_records 表有记录
        logger = FeedbackLogger(dbPath=tempDb)
        records = logger.getRecords()
        assert len(records) > 0

    def test_allChannels_produceResults(self, tempDb):
        """所有通道都产生结果。"""
        for i in range(5):
            insertVerifiedPrediction(tempDb, f"pred_{i}")
        insertErrorPattern(tempDb, "direction", count=5)

        dispatcher = FeedbackDispatcher(dbPath=tempDb, dryRun=True)
        result = dispatcher.dispatch()

        for cr in result.channels:
            assert cr.status == STATUS_SUCCESS
            assert cr.result is not None


# =============================================================================
# 调度器集成测试
# =============================================================================

class TestSchedulerIntegration:
    """调度器集成测试。"""

    def test_weeklyTasks_execution(self, tempDb):
        """每周任务执行。"""
        for i in range(5):
            insertVerifiedPrediction(tempDb, f"pred_{i}")

        scheduler = FeedbackScheduler(dbPath=tempDb, dryRun=True)
        result = scheduler.runWeeklyTasks()

        assert result.totalTasks == 2
        assert result.successTasks == 2

    def test_monthlyTasks_execution(self, tempDb):
        """每月任务执行。"""
        insertErrorPattern(tempDb, "direction", count=5)

        scheduler = FeedbackScheduler(dbPath=tempDb, dryRun=True)
        result = scheduler.runMonthlyTasks()

        assert result.totalTasks == 2
        assert result.successTasks == 2

    def test_scheduledTasks_monday(self, tempDb):
        """周一自动执行每周任务。"""
        for i in range(5):
            insertVerifiedPrediction(tempDb, f"pred_{i}")

        # 2026-06-01 是周一
        monday = datetime(2026, 6, 1, 10, 0, 0, tzinfo=timezone.utc)
        scheduler = FeedbackScheduler(dbPath=tempDb, dryRun=True)
        result = scheduler.runScheduledTasks(monday)

        assert result.totalTasks == 2
        assert result.successTasks == 2

    def test_scheduledTasks_firstTuesday(self, tempDb):
        """第一个周二自动执行每月任务。"""
        insertErrorPattern(tempDb, "direction", count=5)

        # 2026-06-02 是第一个周二
        firstTuesday = datetime(2026, 6, 2, 9, 0, 0, tzinfo=timezone.utc)
        scheduler = FeedbackScheduler(dbPath=tempDb, dryRun=True)
        result = scheduler.runScheduledTasks(firstTuesday)

        assert result.totalTasks == 2
        assert result.successTasks == 2

    def test_scheduledTasks_wednesday_noTasks(self, tempDb):
        """周三不执行任何任务。"""
        wednesday = datetime(2026, 6, 3, 10, 0, 0, tzinfo=timezone.utc)
        scheduler = FeedbackScheduler(dbPath=tempDb, dryRun=True)
        result = scheduler.runScheduledTasks(wednesday)

        assert result.totalTasks == 0


# =============================================================================
# 反馈记录归档集成测试
# =============================================================================

class TestFeedbackLoggerIntegration:
    """反馈记录归档集成测试。"""

    def test_logAndQuery(self, tempDb):
        """记录和查询。"""
        logger = FeedbackLogger(dbPath=tempDb)

        # 创建并记录反馈
        record = logger.createRecord(
            feedbackType="source",
            targetSystem="s3",
            action="weight_adjust",
            reason="测试",
            targetId="src_001",
        )
        success = logger.logFeedback(record)
        assert success is True

        # 查询记录
        records = logger.getRecords(feedbackType="source")
        assert len(records) == 1
        assert records[0]["targetId"] == "src_001"

    def test_statsAfterDispatch(self, tempDb):
        """分发后统计。"""
        for i in range(5):
            insertVerifiedPrediction(tempDb, f"pred_{i}")
        insertErrorPattern(tempDb, "direction", count=5)

        # 执行分发（非 dryRun）
        dispatcher = FeedbackDispatcher(dbPath=tempDb, dryRun=False)
        dispatcher.dispatch()

        # 获取统计
        logger = FeedbackLogger(dbPath=tempDb)
        stats = logger.getStats()

        assert stats.totalRecords > 0
        assert len(stats.byType) > 0
        assert len(stats.bySystem) > 0

    def test_archiveOldRecords(self, tempDb):
        """归档旧记录。"""
        logger = FeedbackLogger(dbPath=tempDb)

        # 插入旧记录
        now = datetime.now(timezone.utc)
        oldDate = (now - timedelta(days=100)).isoformat()
        conn = sqlite3.connect(tempDb)
        try:
            conn.execute(
                """INSERT INTO feedback_records
                   (feedbackId, predictionId, feedbackType, targetSystem, targetId,
                    action, beforeValue, afterValue, reason, accuracyScore, appliedAt, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    "fb_old", None, "source", "s3", "src_001",
                    "weight_adjust", 0.7, 0.75, "test", 0.85, oldDate, STATUS_APPLIED,
                ),
            )
            conn.commit()
        finally:
            conn.close()

        # 归档
        result = logger.archiveOldRecords(days=90)
        assert result.totalArchived == 1

        # 验证状态
        record = logger.getRecordById("fb_old")
        assert record["status"] == "archived"


# =============================================================================
# 完整闭环测试
# =============================================================================

class TestFullFeedbackLoop:
    """完整反馈闭环测试。"""

    def test_endToEnd_dryRun(self, tempDb):
        """端到端 dryRun 模式。"""
        # 1. 准备数据
        for i in range(10):
            insertVerifiedPrediction(
                tempDb,
                f"pred_{i}",
                sourceId="src_001",
                pathId="path_001",
                status="verified",
                errorType="direction",
            )
        insertErrorPattern(tempDb, "direction", count=5)

        # 2. 执行完整反馈闭环
        dispatcher = FeedbackDispatcher(dbPath=tempDb, dryRun=True)
        result = dispatcher.dispatch()

        # 3. 验证所有通道成功
        assert result.successChannels == 4
        assert result.failedChannels == 0

        # 4. 验证各通道结果
        for cr in result.channels:
            assert cr.status == STATUS_SUCCESS
            assert cr.result is not None

    def test_endToEnd_withDbWrite(self, tempDb):
        """端到端带数据库写入。"""
        # 1. 准备数据
        for i in range(10):
            insertVerifiedPrediction(
                tempDb,
                f"pred_{i}",
                sourceId="src_001",
                pathId="path_001",
                status="verified",
            )
        insertErrorPattern(tempDb, "direction", count=5)

        # 2. 执行完整反馈闭环（非 dryRun）
        dispatcher = FeedbackDispatcher(dbPath=tempDb, dryRun=False)
        dispatcher.dispatch()

        # 3. 验证 feedback_records 表有记录
        logger = FeedbackLogger(dbPath=tempDb)
        records = logger.getRecords()
        assert len(records) > 0

        # 4. 验证统计
        stats = logger.getStats()
        assert stats.totalRecords > 0

    def test_endToEnd_schedulerIntegration(self, tempDb):
        """端到端调度器集成。"""
        # 1. 准备数据
        for i in range(10):
            insertVerifiedPrediction(
                tempDb,
                f"pred_{i}",
                sourceId="src_001",
                pathId="path_001",
                status="verified",
            )
        insertErrorPattern(tempDb, "direction", count=5)

        # 2. 模拟周一调度
        monday = datetime(2026, 6, 1, 10, 0, 0, tzinfo=timezone.utc)
        scheduler = FeedbackScheduler(dbPath=tempDb, dryRun=True)
        result = scheduler.runScheduledTasks(monday)

        # 3. 验证每周任务执行
        assert result.totalTasks == 2
        assert result.successTasks == 2

        # 4. 模拟第一个周二调度
        firstTuesday = datetime(2026, 6, 2, 9, 0, 0, tzinfo=timezone.utc)
        result = scheduler.runScheduledTasks(firstTuesday)

        # 5. 验证每月任务执行
        assert result.totalTasks == 2
        assert result.successTasks == 2

    def test_endToEnd_archiveIntegration(self, tempDb):
        """端到端归档集成。"""
        # 1. 执行反馈（非 dryRun）
        for i in range(10):
            insertVerifiedPrediction(
                tempDb,
                f"pred_{i}",
                sourceId="src_001",
                pathId="path_001",
                status="verified",
            )
        insertErrorPattern(tempDb, "direction", count=5)

        dispatcher = FeedbackDispatcher(dbPath=tempDb, dryRun=False)
        dispatcher.dispatch()

        # 2. 获取统计
        logger = FeedbackLogger(dbPath=tempDb)
        statsBefore = logger.getStats()
        assert statsBefore.totalRecords > 0

        # 3. 归档（不会归档新记录）
        archiveResult = logger.archiveOldRecords(days=90)
        assert archiveResult.totalArchived == 0  # 新记录不会被归档

        # 4. 验证记录仍然存在
        statsAfter = logger.getStats()
        assert statsAfter.totalRecords == statsBefore.totalRecords
