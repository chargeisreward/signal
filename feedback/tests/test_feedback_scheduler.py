"""
T12.7 定时反馈任务测试

测试覆盖：
    - ScheduledTask / TaskExecution / SchedulerResult 数据类
    - FeedbackScheduler 核心方法
    - runScheduledTasks 自动判断到期任务
    - runWeeklyTasks / runMonthlyTasks 周期任务
    - shouldRunWeekly / shouldRunMonthly 判断逻辑
    - getScheduledTasks 获取任务列表
    - getNextRunTime 下次运行时间
    - getExecutionHistory 执行历史
    - 模块级便捷函数
    - 常量验证
"""

import os
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone

import pytest

from feedback.feedback_scheduler import (
    MONDAY,
    MONTHLY_PROMPT_TIME,
    MONTHLY_REASONING_TIME,
    TASK_MONTHLY_PROMPT,
    TASK_MONTHLY_REASONING,
    TASK_WEEKLY_GRAPH,
    TASK_WEEKLY_SOURCE,
    TASK_STATUS_FAILED,
    TASK_STATUS_SKIPPED,
    TASK_STATUS_SUCCESS,
    TUESDAY,
    WEEKLY_GRAPH_TIME,
    WEEKLY_SOURCE_TIME,
    FeedbackScheduler,
    ScheduledTask,
    SchedulerResult,
    TaskExecution,
    runMonthlyFeedbackTasks,
    runScheduledFeedbackTasks,
    runWeeklyFeedbackTasks,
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


@pytest.fixture
def scheduler(tempDb):
    """创建 FeedbackScheduler 实例（dryRun 模式）。"""
    return FeedbackScheduler(dbPath=tempDb, dryRun=True)


# =============================================================================
# 数据类测试
# =============================================================================

class TestScheduledTask:
    """ScheduledTask 数据类测试。"""

    def test_creation(self):
        """测试创建。"""
        t = ScheduledTask(
            taskType=TASK_WEEKLY_SOURCE,
            channel="source",
            scheduledTime="2026-01-01T10:00:00Z",
            description="每周信源反馈",
        )
        assert t.taskType == TASK_WEEKLY_SOURCE
        assert t.channel == "source"
        assert t.description == "每周信源反馈"

    def test_defaults(self):
        """测试默认值。"""
        t = ScheduledTask(
            taskType=TASK_WEEKLY_GRAPH,
            channel="graph",
            scheduledTime="2026-01-01",
        )
        assert t.description == ""

    def test_toDict(self):
        """测试 toDict。"""
        t = ScheduledTask(
            taskType=TASK_MONTHLY_REASONING,
            channel="reasoning",
            scheduledTime="2026-01-01",
        )
        d = t.toDict()
        assert d["taskType"] == TASK_MONTHLY_REASONING
        assert d["channel"] == "reasoning"


class TestTaskExecution:
    """TaskExecution 数据类测试。"""

    def test_creation(self):
        """测试创建。"""
        e = TaskExecution(
            taskType=TASK_WEEKLY_SOURCE,
            status=TASK_STATUS_SUCCESS,
            executedAt="2026-01-01",
        )
        assert e.taskType == TASK_WEEKLY_SOURCE
        assert e.status == TASK_STATUS_SUCCESS
        assert e.result is None
        assert e.error == ""

    def test_toDict(self):
        """测试 toDict。"""
        e = TaskExecution(
            taskType=TASK_WEEKLY_GRAPH,
            status=TASK_STATUS_FAILED,
            executedAt="2026-01-01",
            error="connection error",
        )
        d = e.toDict()
        assert d["taskType"] == TASK_WEEKLY_GRAPH
        assert d["status"] == TASK_STATUS_FAILED
        assert d["error"] == "connection error"


class TestSchedulerResult:
    """SchedulerResult 数据类测试。"""

    def test_defaults(self):
        """测试默认值。"""
        r = SchedulerResult()
        assert r.executedAt == ""
        assert r.executions == []
        assert r.totalTasks == 0
        assert r.successTasks == 0

    def test_toDict(self):
        """测试 toDict。"""
        r = SchedulerResult(
            executedAt="2026-01-01",
            totalTasks=2,
            successTasks=2,
        )
        d = r.toDict()
        assert d["executedAt"] == "2026-01-01"
        assert d["totalTasks"] == 2
        assert d["successTasks"] == 2


# =============================================================================
# shouldRunWeekly / shouldRunMonthly 测试
# =============================================================================

class TestShouldRun:
    """shouldRunWeekly 和 shouldRunMonthly 方法测试。"""

    def test_shouldRunWeekly_monday(self, scheduler):
        """周一应该运行每周任务。"""
        monday = datetime(2026, 6, 1, 10, 0, 0, tzinfo=timezone.utc)  # 2026-06-01 是周一
        assert scheduler.shouldRunWeekly(monday) is True

    def test_shouldRunWeekly_tuesday(self, scheduler):
        """周二不应该运行每周任务。"""
        tuesday = datetime(2026, 6, 2, 10, 0, 0, tzinfo=timezone.utc)  # 2026-06-02 是周二
        assert scheduler.shouldRunWeekly(tuesday) is False

    def test_shouldRunWeekly_sunday(self, scheduler):
        """周日不应该运行每周任务。"""
        sunday = datetime(2026, 6, 7, 10, 0, 0, tzinfo=timezone.utc)  # 2026-06-07 是周日
        assert scheduler.shouldRunWeekly(sunday) is False

    def test_shouldRunMonthly_firstTuesday(self, scheduler):
        """每月第一个周二应该运行每月任务。"""
        # 2026-06-02 是第一个周二
        firstTuesday = datetime(2026, 6, 2, 9, 0, 0, tzinfo=timezone.utc)
        assert scheduler.shouldRunMonthly(firstTuesday) is True

    def test_shouldRunMonthly_secondTuesday(self, scheduler):
        """每月第二个周二不应该运行每月任务。"""
        # 2026-06-09 是第二个周二
        secondTuesday = datetime(2026, 6, 9, 9, 0, 0, tzinfo=timezone.utc)
        assert scheduler.shouldRunMonthly(secondTuesday) is False

    def test_shouldRunMonthly_monday(self, scheduler):
        """周一不应该运行每月任务。"""
        monday = datetime(2026, 6, 1, 9, 0, 0, tzinfo=timezone.utc)
        assert scheduler.shouldRunMonthly(monday) is False

    def test_shouldRunMonthly_wednesday(self, scheduler):
        """周三不应该运行每月任务。"""
        wednesday = datetime(2026, 6, 4, 9, 0, 0, tzinfo=timezone.utc)
        assert scheduler.shouldRunMonthly(wednesday) is False


# =============================================================================
# getScheduledTasks 测试
# =============================================================================

class TestGetScheduledTasks:
    """getScheduledTasks 方法测试。"""

    def test_monday_returnsWeeklyTasks(self, scheduler):
        """周一返回每周任务。"""
        monday = datetime(2026, 6, 1, 10, 0, 0, tzinfo=timezone.utc)
        tasks = scheduler.getScheduledTasks(monday)
        assert len(tasks) == 2
        taskTypes = {t.taskType for t in tasks}
        assert TASK_WEEKLY_SOURCE in taskTypes
        assert TASK_WEEKLY_GRAPH in taskTypes

    def test_firstTuesday_returnsMonthlyTasks(self, scheduler):
        """第一个周二返回每月任务。"""
        firstTuesday = datetime(2026, 6, 2, 9, 0, 0, tzinfo=timezone.utc)
        tasks = scheduler.getScheduledTasks(firstTuesday)
        assert len(tasks) == 2
        taskTypes = {t.taskType for t in tasks}
        assert TASK_MONTHLY_REASONING in taskTypes
        assert TASK_MONTHLY_PROMPT in taskTypes

    def test_wednesday_returnsEmpty(self, scheduler):
        """周三返回空列表。"""
        wednesday = datetime(2026, 6, 3, 10, 0, 0, tzinfo=timezone.utc)
        tasks = scheduler.getScheduledTasks(wednesday)
        assert tasks == []

    def test_taskHasScheduledTime(self, scheduler):
        """任务有调度时间。"""
        monday = datetime(2026, 6, 1, 10, 0, 0, tzinfo=timezone.utc)
        tasks = scheduler.getScheduledTasks(monday)
        for task in tasks:
            assert task.scheduledTime != ""


# =============================================================================
# runWeeklyTasks 测试
# =============================================================================

class TestRunWeeklyTasks:
    """runWeeklyTasks 方法测试。"""

    def test_runWeeklyTasks_dryRun(self, scheduler):
        """dryRun 模式运行每周任务。"""
        now = datetime.now(timezone.utc)
        result = scheduler.runWeeklyTasks(now)
        assert result.totalTasks == 2
        assert result.successTasks == 2  # dryRun 模式下应该成功

    def test_runWeeklyTasks_executions(self, scheduler):
        """每周任务有两个执行记录。"""
        now = datetime.now(timezone.utc)
        result = scheduler.runWeeklyTasks(now)
        assert len(result.executions) == 2
        taskTypes = {e.taskType for e in result.executions}
        assert TASK_WEEKLY_SOURCE in taskTypes
        assert TASK_WEEKLY_GRAPH in taskTypes

    def test_runWeeklyTasks_status(self, scheduler):
        """每周任务状态为成功。"""
        now = datetime.now(timezone.utc)
        result = scheduler.runWeeklyTasks(now)
        for execution in result.executions:
            assert execution.status == TASK_STATUS_SUCCESS


# =============================================================================
# runMonthlyTasks 测试
# =============================================================================

class TestRunMonthlyTasks:
    """runMonthlyTasks 方法测试。"""

    def test_runMonthlyTasks_dryRun(self, scheduler):
        """dryRun 模式运行每月任务。"""
        now = datetime.now(timezone.utc)
        result = scheduler.runMonthlyTasks(now)
        assert result.totalTasks == 2
        assert result.successTasks == 2

    def test_runMonthlyTasks_executions(self, scheduler):
        """每月任务有两个执行记录。"""
        now = datetime.now(timezone.utc)
        result = scheduler.runMonthlyTasks(now)
        assert len(result.executions) == 2
        taskTypes = {e.taskType for e in result.executions}
        assert TASK_MONTHLY_REASONING in taskTypes
        assert TASK_MONTHLY_PROMPT in taskTypes


# =============================================================================
# runScheduledTasks 测试
# =============================================================================

class TestRunScheduledTasks:
    """runScheduledTasks 方法测试。"""

    def test_monday_runsWeeklyTasks(self, scheduler):
        """周一运行每周任务。"""
        monday = datetime(2026, 6, 1, 10, 0, 0, tzinfo=timezone.utc)
        result = scheduler.runScheduledTasks(monday)
        assert result.totalTasks == 2

    def test_firstTuesday_runsMonthlyTasks(self, scheduler):
        """第一个周二运行每月任务。"""
        firstTuesday = datetime(2026, 6, 2, 9, 0, 0, tzinfo=timezone.utc)
        result = scheduler.runScheduledTasks(firstTuesday)
        assert result.totalTasks == 2

    def test_wednesday_runsNothing(self, scheduler):
        """周三不运行任何任务。"""
        wednesday = datetime(2026, 6, 3, 10, 0, 0, tzinfo=timezone.utc)
        result = scheduler.runScheduledTasks(wednesday)
        assert result.totalTasks == 0

    def test_resultHasExecutedAt(self, scheduler):
        """结果有执行时间。"""
        now = datetime.now(timezone.utc)
        result = scheduler.runScheduledTasks(now)
        assert result.executedAt != ""


# =============================================================================
# getNextRunTime 测试
# =============================================================================

class TestGetNextRunTime:
    """getNextRunTime 方法测试。"""

    def test_weeklySource_nextRun(self, scheduler):
        """测试每周信源任务下次运行时间。"""
        # 2026-06-03 是周三
        wednesday = datetime(2026, 6, 3, 10, 0, 0, tzinfo=timezone.utc)
        nextRun = scheduler.getNextRunTime(TASK_WEEKLY_SOURCE, wednesday)
        assert nextRun is not None
        assert nextRun.weekday() == MONDAY

    def test_weeklyGraph_nextRun(self, scheduler):
        """测试每周图谱任务下次运行时间。"""
        wednesday = datetime(2026, 6, 3, 10, 0, 0, tzinfo=timezone.utc)
        nextRun = scheduler.getNextRunTime(TASK_WEEKLY_GRAPH, wednesday)
        assert nextRun is not None
        assert nextRun.weekday() == MONDAY

    def test_monthlyReasoning_nextRun(self, scheduler):
        """测试每月推理任务下次运行时间。"""
        wednesday = datetime(2026, 6, 3, 10, 0, 0, tzinfo=timezone.utc)
        nextRun = scheduler.getNextRunTime(TASK_MONTHLY_REASONING, wednesday)
        assert nextRun is not None
        assert nextRun.weekday() == TUESDAY
        assert nextRun.day <= 7

    def test_monthlyPrompt_nextRun(self, scheduler):
        """测试每月 Prompt 任务下次运行时间。"""
        wednesday = datetime(2026, 6, 3, 10, 0, 0, tzinfo=timezone.utc)
        nextRun = scheduler.getNextRunTime(TASK_MONTHLY_PROMPT, wednesday)
        assert nextRun is not None
        assert nextRun.weekday() == TUESDAY

    def test_invalidTaskType_returnsNone(self, scheduler):
        """无效任务类型返回 None。"""
        now = datetime.now(timezone.utc)
        nextRun = scheduler.getNextRunTime("invalid_task", now)
        assert nextRun is None


# =============================================================================
# getExecutionHistory 测试
# =============================================================================

class TestGetExecutionHistory:
    """getExecutionHistory 方法测试。"""

    def test_emptyDb(self, scheduler, tempDb):
        """空数据库返回空列表。"""
        history = scheduler.getExecutionHistory()
        assert history == []

    def test_returnsRecords(self, scheduler, tempDb):
        """返回执行历史。"""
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

        history = scheduler.getExecutionHistory()
        assert len(history) == 1

    def test_limit(self, scheduler, tempDb):
        """limit 参数。"""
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

        history = scheduler.getExecutionHistory(limit=5)
        assert len(history) == 5


# =============================================================================
# 模块级便捷函数测试
# =============================================================================

class TestModuleLevelFunctions:
    """模块级便捷函数测试。"""

    def test_runScheduledFeedbackTasks(self, tempDb):
        """测试 runScheduledFeedbackTasks 函数。"""
        wednesday = datetime(2026, 6, 3, 10, 0, 0, tzinfo=timezone.utc)
        result = runScheduledFeedbackTasks(dbPath=tempDb, dryRun=True, now=wednesday)
        assert isinstance(result, SchedulerResult)

    def test_runWeeklyFeedbackTasks(self, tempDb):
        """测试 runWeeklyFeedbackTasks 函数。"""
        now = datetime.now(timezone.utc)
        result = runWeeklyFeedbackTasks(dbPath=tempDb, dryRun=True, now=now)
        assert isinstance(result, SchedulerResult)
        assert result.totalTasks == 2

    def test_runMonthlyFeedbackTasks(self, tempDb):
        """测试 runMonthlyFeedbackTasks 函数。"""
        now = datetime.now(timezone.utc)
        result = runMonthlyFeedbackTasks(dbPath=tempDb, dryRun=True, now=now)
        assert isinstance(result, SchedulerResult)
        assert result.totalTasks == 2


# =============================================================================
# 常量测试
# =============================================================================

class TestConstants:
    """常量验证测试。"""

    def test_weekdayConstants(self):
        """星期常量。"""
        assert MONDAY == 0
        assert TUESDAY == 1

    def test_weeklyTimes(self):
        """每周任务时间。"""
        assert WEEKLY_SOURCE_TIME == (10, 0)
        assert WEEKLY_GRAPH_TIME == (11, 0)

    def test_monthlyTimes(self):
        """每月任务时间。"""
        assert MONTHLY_REASONING_TIME == (9, 0)
        assert MONTHLY_PROMPT_TIME == (10, 0)

    def test_taskTypes(self):
        """任务类型常量。"""
        assert TASK_WEEKLY_SOURCE == "weekly_source"
        assert TASK_WEEKLY_GRAPH == "weekly_graph"
        assert TASK_MONTHLY_REASONING == "monthly_reasoning"
        assert TASK_MONTHLY_PROMPT == "monthly_prompt"

    def test_taskStatuses(self):
        """任务状态常量。"""
        assert TASK_STATUS_SUCCESS == "success"
        assert TASK_STATUS_FAILED == "failed"
        assert TASK_STATUS_SKIPPED == "skipped"
