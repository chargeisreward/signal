"""
T12.5 反馈分发器测试

测试覆盖：
    - ChannelResult / DispatchResult 数据类
    - FeedbackDispatcher 核心方法
    - dispatch 全通道分发
    - dispatchToSource / dispatchToReasoning / dispatchToGraph / dispatchToPrompt 单通道分发
    - getDispatchHistory 历史查询
    - 模块级便捷函数
    - 常量验证
"""

import json
import os
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone

import pytest

from feedback.feedback_dispatcher import (
    CHANNEL_GRAPH,
    CHANNEL_PROMPT,
    CHANNEL_REASONING,
    CHANNEL_SOURCE,
    STATUS_FAILED,
    STATUS_SKIPPED,
    STATUS_SUCCESS,
    ALL_CHANNELS,
    ChannelResult,
    DispatchResult,
    FeedbackDispatcher,
    dispatchFeedback,
    dispatchToGraph,
    dispatchToPrompt,
    dispatchToReasoning,
    dispatchToSource,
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


def insertVerifiedPrediction(
    dbPath: str,
    predictionId: str,
    sourceId: str = "src_001",
    pathId: str = "path_001",
    status: str = "verified",
    accuracyScore: float = 0.85,
    confidence: float = 0.8,
    daysAgo: int = 10,
) -> None:
    """插入已验证的预测项。"""
    now = datetime.now(timezone.utc)
    createdAt = (now - timedelta(days=daysAgo)).isoformat()
    verifiedAt = (now - timedelta(days=1)).isoformat()
    expiresAt = (now + timedelta(days=90)).isoformat()

    actualOutcome = json.dumps({
        "edgeIds": ["edge_001"],
        "errorType": "direction",
        "result": "matched",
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


# =============================================================================
# 数据类测试
# =============================================================================

class TestChannelResult:
    """ChannelResult 数据类测试。"""

    def test_creation(self):
        """测试创建。"""
        cr = ChannelResult(
            channel=CHANNEL_SOURCE,
            status=STATUS_SUCCESS,
            executedAt="2026-01-01",
        )
        assert cr.channel == CHANNEL_SOURCE
        assert cr.status == STATUS_SUCCESS
        assert cr.result is None
        assert cr.error == ""

    def test_defaults(self):
        """测试默认值。"""
        cr = ChannelResult(channel=CHANNEL_SOURCE, status=STATUS_SUCCESS)
        assert cr.result is None
        assert cr.error == ""
        assert cr.executedAt == ""

    def test_toDict(self):
        """测试 toDict。"""
        cr = ChannelResult(
            channel=CHANNEL_GRAPH,
            status=STATUS_FAILED,
            error="connection error",
            executedAt="2026-01-01",
        )
        d = cr.toDict()
        assert d["channel"] == CHANNEL_GRAPH
        assert d["status"] == STATUS_FAILED
        assert d["error"] == "connection error"
        assert d["result"] is None


class TestDispatchResult:
    """DispatchResult 数据类测试。"""

    def test_defaults(self):
        """测试默认值。"""
        dr = DispatchResult(dispatchId="disp_001")
        assert dr.dispatchId == "disp_001"
        assert dr.channels == []
        assert dr.totalChannels == 0
        assert dr.successChannels == 0
        assert dr.failedChannels == 0
        assert dr.skippedChannels == 0

    def test_withValues(self):
        """测试带值。"""
        cr = ChannelResult(channel=CHANNEL_SOURCE, status=STATUS_SUCCESS)
        dr = DispatchResult(
            dispatchId="disp_001",
            executedAt="2026-01-01",
            channels=[cr],
            totalChannels=1,
            successChannels=1,
        )
        assert dr.totalChannels == 1
        assert dr.successChannels == 1
        assert len(dr.channels) == 1

    def test_toDict(self):
        """测试 toDict。"""
        dr = DispatchResult(
            dispatchId="disp_001",
            executedAt="2026-01-01",
            totalChannels=4,
            successChannels=3,
            failedChannels=1,
        )
        d = dr.toDict()
        assert d["dispatchId"] == "disp_001"
        assert d["totalChannels"] == 4
        assert d["successChannels"] == 3
        assert d["failedChannels"] == 1
        assert d["channels"] == []


# =============================================================================
# dispatch 测试
# =============================================================================

class TestDispatch:
    """dispatch 方法测试。"""

    def test_emptyDb_dryRun(self, tempDb):
        """空数据库 dryRun 模式。"""
        dispatcher = FeedbackDispatcher(dbPath=tempDb, dryRun=True)
        result = dispatcher.dispatch()
        assert result.dispatchId.startswith("disp_")
        assert result.totalChannels == 4
        assert result.successChannels == 4  # 空数据库各通道都能成功执行
        assert result.failedChannels == 0

    def test_allChannelsExecuted(self, tempDb):
        """所有通道都被执行。"""
        dispatcher = FeedbackDispatcher(dbPath=tempDb, dryRun=True)
        result = dispatcher.dispatch()
        executedChannels = {cr.channel for cr in result.channels}
        assert executedChannels == ALL_CHANNELS

    def test_specificChannels(self, tempDb):
        """只执行指定通道。"""
        dispatcher = FeedbackDispatcher(
            dbPath=tempDb,
            dryRun=True,
            channels=[CHANNEL_SOURCE, CHANNEL_GRAPH],
        )
        result = dispatcher.dispatch()
        assert result.totalChannels == 2
        executedChannels = {cr.channel for cr in result.channels}
        assert executedChannels == {CHANNEL_SOURCE, CHANNEL_GRAPH}

    def test_withData_dryRun(self, tempDb):
        """有数据时 dryRun 模式。"""
        for i in range(5):
            insertVerifiedPrediction(tempDb, f"pred_{i}")
        dispatcher = FeedbackDispatcher(dbPath=tempDb, dryRun=True)
        result = dispatcher.dispatch()
        assert result.successChannels == 4

    def test_channelStatusSuccess(self, tempDb):
        """通道状态为成功。"""
        dispatcher = FeedbackDispatcher(dbPath=tempDb, dryRun=True)
        result = dispatcher.dispatch()
        for cr in result.channels:
            assert cr.status == STATUS_SUCCESS

    def test_executedAt_set(self, tempDb):
        """executedAt 被设置。"""
        dispatcher = FeedbackDispatcher(dbPath=tempDb, dryRun=True)
        result = dispatcher.dispatch()
        assert result.executedAt != ""
        for cr in result.channels:
            assert cr.executedAt != ""

    def test_dispatchId_unique(self, tempDb):
        """dispatchId 唯一。"""
        dispatcher = FeedbackDispatcher(dbPath=tempDb, dryRun=True)
        result1 = dispatcher.dispatch()
        result2 = dispatcher.dispatch()
        assert result1.dispatchId != result2.dispatchId


# =============================================================================
# 单通道分发测试
# =============================================================================

class TestSingleChannelDispatch:
    """单通道分发测试。"""

    def test_dispatchToSource(self, tempDb):
        """测试分发到信源通道。"""
        dispatcher = FeedbackDispatcher(
            dbPath=tempDb,
            dryRun=True,
            channels=[CHANNEL_SOURCE],
        )
        result = dispatcher.dispatchToSource()
        assert result.channel == CHANNEL_SOURCE
        assert result.status == STATUS_SUCCESS

    def test_dispatchToReasoning(self, tempDb):
        """测试分发到推理通道。"""
        dispatcher = FeedbackDispatcher(
            dbPath=tempDb,
            dryRun=True,
            channels=[CHANNEL_REASONING],
        )
        result = dispatcher.dispatchToReasoning()
        assert result.channel == CHANNEL_REASONING
        assert result.status == STATUS_SUCCESS

    def test_dispatchToGraph(self, tempDb):
        """测试分发到图谱通道。"""
        dispatcher = FeedbackDispatcher(
            dbPath=tempDb,
            dryRun=True,
            channels=[CHANNEL_GRAPH],
        )
        result = dispatcher.dispatchToGraph()
        assert result.channel == CHANNEL_GRAPH
        assert result.status == STATUS_SUCCESS

    def test_dispatchToPrompt(self, tempDb):
        """测试分发到 Prompt 通道。"""
        dispatcher = FeedbackDispatcher(
            dbPath=tempDb,
            dryRun=True,
            channels=[CHANNEL_PROMPT],
        )
        result = dispatcher.dispatchToPrompt()
        assert result.channel == CHANNEL_PROMPT
        assert result.status == STATUS_SUCCESS

    def test_dispatchToSource_returnsResult(self, tempDb):
        """信源通道返回结果对象。"""
        insertVerifiedPrediction(tempDb, "pred_001")
        dispatcher = FeedbackDispatcher(
            dbPath=tempDb,
            dryRun=True,
            channels=[CHANNEL_SOURCE],
        )
        result = dispatcher.dispatchToSource()
        assert result.result is not None
        assert hasattr(result.result, "totalSources")


# =============================================================================
# getDispatchHistory 测试
# =============================================================================

class TestGetDispatchHistory:
    """getDispatchHistory 方法测试。"""

    def test_emptyDb_returnsEmpty(self, tempDb):
        """空数据库返回空列表。"""
        dispatcher = FeedbackDispatcher(dbPath=tempDb)
        history = dispatcher.getDispatchHistory()
        assert history == []

    def test_returnsRecords(self, tempDb):
        """返回反馈记录。"""
        now = datetime.now(timezone.utc).isoformat()
        conn = sqlite3.connect(tempDb)
        try:
            conn.execute(
                """INSERT INTO feedback_records
                   (feedbackId, predictionId, feedbackType, targetSystem, targetId,
                    action, beforeValue, afterValue, reason, accuracyScore, appliedAt, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    "fb_001", None, "source", "s3", "src_001",
                    "weight_adjust", 0.7, 0.75, "test", 0.85, now, "applied",
                ),
            )
            conn.commit()
        finally:
            conn.close()

        dispatcher = FeedbackDispatcher(dbPath=tempDb)
        history = dispatcher.getDispatchHistory()
        assert len(history) == 1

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
                        f"fb_{i}", None, "source", "s3", f"src_{i}",
                        "weight_adjust", 0.7, 0.75, "test", 0.85, now, "applied",
                    ),
                )
            conn.commit()
        finally:
            conn.close()

        dispatcher = FeedbackDispatcher(dbPath=tempDb)
        history = dispatcher.getDispatchHistory(limit=5)
        assert len(history) == 5


# =============================================================================
# 模块级便捷函数测试
# =============================================================================

class TestModuleLevelFunctions:
    """模块级便捷函数测试。"""

    def test_dispatchFeedback(self, tempDb):
        """测试 dispatchFeedback 函数。"""
        result = dispatchFeedback(dbPath=tempDb, dryRun=True)
        assert isinstance(result, DispatchResult)
        assert result.totalChannels == 4

    def test_dispatchFeedback_specificChannels(self, tempDb):
        """测试指定通道。"""
        result = dispatchFeedback(
            dbPath=tempDb,
            dryRun=True,
            channels=[CHANNEL_SOURCE],
        )
        assert result.totalChannels == 1

    def test_dispatchToSource(self, tempDb):
        """测试 dispatchToSource 函数。"""
        result = dispatchToSource(dbPath=tempDb, dryRun=True)
        assert isinstance(result, ChannelResult)
        assert result.channel == CHANNEL_SOURCE

    def test_dispatchToReasoning(self, tempDb):
        """测试 dispatchToReasoning 函数。"""
        result = dispatchToReasoning(dbPath=tempDb, dryRun=True)
        assert isinstance(result, ChannelResult)
        assert result.channel == CHANNEL_REASONING

    def test_dispatchToGraph(self, tempDb):
        """测试 dispatchToGraph 函数。"""
        result = dispatchToGraph(dbPath=tempDb, dryRun=True)
        assert isinstance(result, ChannelResult)
        assert result.channel == CHANNEL_GRAPH

    def test_dispatchToPrompt(self, tempDb):
        """测试 dispatchToPrompt 函数。"""
        result = dispatchToPrompt(dbPath=tempDb, dryRun=True)
        assert isinstance(result, ChannelResult)
        assert result.channel == CHANNEL_PROMPT


# =============================================================================
# 常量测试
# =============================================================================

class TestConstants:
    """常量验证测试。"""

    def test_channelNames(self):
        """通道名称常量。"""
        assert CHANNEL_SOURCE == "source"
        assert CHANNEL_REASONING == "reasoning"
        assert CHANNEL_GRAPH == "graph"
        assert CHANNEL_PROMPT == "prompt"

    def test_allChannels(self):
        """所有通道集合。"""
        assert len(ALL_CHANNELS) == 4
        assert CHANNEL_SOURCE in ALL_CHANNELS
        assert CHANNEL_REASONING in ALL_CHANNELS
        assert CHANNEL_GRAPH in ALL_CHANNELS
        assert CHANNEL_PROMPT in ALL_CHANNELS

    def test_statusValues(self):
        """状态常量。"""
        assert STATUS_SUCCESS == "success"
        assert STATUS_FAILED == "failed"
        assert STATUS_SKIPPED == "skipped"
