"""
定时反馈任务

按计划执行反馈通道任务：

每周任务（周一）：
    - 10:00 信源反馈（→ S3）
    - 11:00 图谱反馈（→ KG）

每月任务（第一个周二）：
    - 9:00 错误模式识别（→ Layer 3 推理反馈）
    - 10:00 Prompt 迭代（→ Layer 3 Prompt 反馈）

使用方式：
    1. 由外部调度器（cron / APScheduler / Kubernetes CronJob）定时调用
    2. 调用 runScheduledTasks() 自动判断并执行到期任务
    3. 也可单独调用 runWeeklyTasks() / runMonthlyTasks()
"""

import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from feedback.db import getFeedbackDb
from feedback.feedback_dispatcher import (
    FeedbackDispatcher,
    DispatchResult,
    CHANNEL_SOURCE,
    CHANNEL_GRAPH,
    CHANNEL_REASONING,
    CHANNEL_PROMPT,
)
from feedback.feedback_logger import FeedbackLogger, FeedbackRecord

import structlog

logger = structlog.get_logger(__name__)


# =============================================================================
# 常量
# =============================================================================

# 星期常量（Python datetime.weekday()：0=周一, 1=周二, ...）
MONDAY = 0
TUESDAY = 1

# 每周任务时间（周一）
WEEKLY_SOURCE_TIME = (10, 0)  # 10:00 信源反馈
WEEKLY_GRAPH_TIME = (11, 0)  # 11:00 图谱反馈

# 每月任务时间（第一个周二）
MONTHLY_REASONING_TIME = (9, 0)  # 9:00 错误模式识别
MONTHLY_PROMPT_TIME = (10, 0)  # 10:00 Prompt 迭代

# 任务状态
TASK_STATUS_SUCCESS = "success"
TASK_STATUS_FAILED = "failed"
TASK_STATUS_SKIPPED = "skipped"

# 任务类型
TASK_WEEKLY_SOURCE = "weekly_source"
TASK_WEEKLY_GRAPH = "weekly_graph"
TASK_MONTHLY_REASONING = "monthly_reasoning"
TASK_MONTHLY_PROMPT = "monthly_prompt"


# =============================================================================
# 数据类
# =============================================================================

@dataclass
class ScheduledTask:
    """定时任务定义。"""

    taskType: str
    channel: str
    scheduledTime: str  # ISO-8601
    description: str = ""

    def toDict(self) -> Dict[str, Any]:
        """转换为字典。"""
        return {
            "taskType": self.taskType,
            "channel": self.channel,
            "scheduledTime": self.scheduledTime,
            "description": self.description,
        }


@dataclass
class TaskExecution:
    """任务执行记录。"""

    taskType: str
    status: str
    executedAt: str
    result: Optional[Dict[str, Any]] = None
    error: str = ""

    def toDict(self) -> Dict[str, Any]:
        """转换为字典。"""
        return {
            "taskType": self.taskType,
            "status": self.status,
            "executedAt": self.executedAt,
            "result": self.result,
            "error": self.error,
        }


@dataclass
class SchedulerResult:
    """调度结果。"""

    executedAt: str = ""
    executions: List[TaskExecution] = field(default_factory=list)
    totalTasks: int = 0
    successTasks: int = 0
    failedTasks: int = 0
    skippedTasks: int = 0

    def toDict(self) -> Dict[str, Any]:
        """转换为字典。"""
        return {
            "executedAt": self.executedAt,
            "executions": [e.toDict() for e in self.executions],
            "totalTasks": self.totalTasks,
            "successTasks": self.successTasks,
            "failedTasks": self.failedTasks,
            "skippedTasks": self.skippedTasks,
        }


# =============================================================================
# 核心类
# =============================================================================

class FeedbackScheduler:
    """定时反馈任务调度器。

    按计划执行反馈通道任务。

    Attributes:
        dbPath: 数据库路径
        dryRun: 干跑模式
    """

    def __init__(
        self,
        dbPath: Optional[str] = None,
        dryRun: bool = False,
    ) -> None:
        """初始化定时反馈任务调度器。

        Args:
            dbPath: 数据库路径
            dryRun: 干跑模式
        """
        self.dbPath = dbPath
        self.dryRun = dryRun

    # =========================================================================
    # 公开方法
    # =========================================================================

    def runScheduledTasks(self, now: Optional[datetime] = None) -> SchedulerResult:
        """运行所有到期的定时任务（主入口）。

        自动判断当前时间应该执行哪些任务。

        Args:
            now: 当前时间（默认使用 datetime.now(timezone.utc)）

        Returns:
            SchedulerResult: 调度结果
        """
        if now is None:
            now = datetime.now(timezone.utc)

        nowIso = now.isoformat()
        logger.info("scheduler_started", now=nowIso, dryRun=self.dryRun)

        result = SchedulerResult(executedAt=nowIso)

        # 检查每周任务（周一）
        if self.shouldRunWeekly(now):
            weeklyResult = self.runWeeklyTasks(now)
            result.executions.extend(weeklyResult.executions)

        # 检查每月任务（第一个周二）
        if self.shouldRunMonthly(now):
            monthlyResult = self.runMonthlyTasks(now)
            result.executions.extend(monthlyResult.executions)

        # 汇总统计
        result.totalTasks = len(result.executions)
        for execution in result.executions:
            if execution.status == TASK_STATUS_SUCCESS:
                result.successTasks += 1
            elif execution.status == TASK_STATUS_FAILED:
                result.failedTasks += 1
            else:
                result.skippedTasks += 1

        logger.info(
            "scheduler_completed",
            totalTasks=result.totalTasks,
            successTasks=result.successTasks,
            failedTasks=result.failedTasks,
            skippedTasks=result.skippedTasks,
        )

        return result

    def runWeeklyTasks(self, now: Optional[datetime] = None) -> SchedulerResult:
        """运行每周反馈任务。

        Args:
            now: 当前时间

        Returns:
            SchedulerResult: 调度结果
        """
        if now is None:
            now = datetime.now(timezone.utc)

        nowIso = now.isoformat()
        result = SchedulerResult(executedAt=nowIso)

        # 信源反馈
        sourceExecution = self._executeTask(TASK_WEEKLY_SOURCE, CHANNEL_SOURCE, now)
        result.executions.append(sourceExecution)

        # 图谱反馈
        graphExecution = self._executeTask(TASK_WEEKLY_GRAPH, CHANNEL_GRAPH, now)
        result.executions.append(graphExecution)

        result.totalTasks = len(result.executions)
        for execution in result.executions:
            if execution.status == TASK_STATUS_SUCCESS:
                result.successTasks += 1
            elif execution.status == TASK_STATUS_FAILED:
                result.failedTasks += 1
            else:
                result.skippedTasks += 1

        return result

    def runMonthlyTasks(self, now: Optional[datetime] = None) -> SchedulerResult:
        """运行每月反馈任务。

        Args:
            now: 当前时间

        Returns:
            SchedulerResult: 调度结果
        """
        if now is None:
            now = datetime.now(timezone.utc)

        nowIso = now.isoformat()
        result = SchedulerResult(executedAt=nowIso)

        # 推理反馈（错误模式识别）
        reasoningExecution = self._executeTask(
            TASK_MONTHLY_REASONING, CHANNEL_REASONING, now
        )
        result.executions.append(reasoningExecution)

        # Prompt 反馈
        promptExecution = self._executeTask(TASK_MONTHLY_PROMPT, CHANNEL_PROMPT, now)
        result.executions.append(promptExecution)

        result.totalTasks = len(result.executions)
        for execution in result.executions:
            if execution.status == TASK_STATUS_SUCCESS:
                result.successTasks += 1
            elif execution.status == TASK_STATUS_FAILED:
                result.failedTasks += 1
            else:
                result.skippedTasks += 1

        return result

    def shouldRunWeekly(self, now: datetime) -> bool:
        """判断是否应该运行每周任务。

        每周一运行。

        Args:
            now: 当前时间

        Returns:
            bool: 是否应该运行
        """
        return now.weekday() == MONDAY

    def shouldRunMonthly(self, now: datetime) -> bool:
        """判断是否应该运行每月任务。

        每月第一个周二运行。

        Args:
            now: 当前时间

        Returns:
            bool: 是否应该运行
        """
        # 必须是周二
        if now.weekday() != TUESDAY:
            return False
        # 必须是第一个周二（day <= 7）
        return now.day <= 7

    def getScheduledTasks(self, now: Optional[datetime] = None) -> List[ScheduledTask]:
        """获取当前应该执行的任务列表。

        Args:
            now: 当前时间

        Returns:
            List[ScheduledTask]: 任务列表
        """
        if now is None:
            now = datetime.now(timezone.utc)

        tasks: List[ScheduledTask] = []

        if self.shouldRunWeekly(now):
            tasks.append(ScheduledTask(
                taskType=TASK_WEEKLY_SOURCE,
                channel=CHANNEL_SOURCE,
                scheduledTime=now.replace(
                    hour=WEEKLY_SOURCE_TIME[0],
                    minute=WEEKLY_SOURCE_TIME[1],
                    second=0,
                    microsecond=0,
                ).isoformat(),
                description="每周信源反馈",
            ))
            tasks.append(ScheduledTask(
                taskType=TASK_WEEKLY_GRAPH,
                channel=CHANNEL_GRAPH,
                scheduledTime=now.replace(
                    hour=WEEKLY_GRAPH_TIME[0],
                    minute=WEEKLY_GRAPH_TIME[1],
                    second=0,
                    microsecond=0,
                ).isoformat(),
                description="每周图谱反馈",
            ))

        if self.shouldRunMonthly(now):
            tasks.append(ScheduledTask(
                taskType=TASK_MONTHLY_REASONING,
                channel=CHANNEL_REASONING,
                scheduledTime=now.replace(
                    hour=MONTHLY_REASONING_TIME[0],
                    minute=MONTHLY_REASONING_TIME[1],
                    second=0,
                    microsecond=0,
                ).isoformat(),
                description="每月错误模式识别",
            ))
            tasks.append(ScheduledTask(
                taskType=TASK_MONTHLY_PROMPT,
                channel=CHANNEL_PROMPT,
                scheduledTime=now.replace(
                    hour=MONTHLY_PROMPT_TIME[0],
                    minute=MONTHLY_PROMPT_TIME[1],
                    second=0,
                    microsecond=0,
                ).isoformat(),
                description="每月 Prompt 迭代",
            ))

        return tasks

    def getNextRunTime(
        self,
        taskType: str,
        now: Optional[datetime] = None,
    ) -> Optional[datetime]:
        """获取下次运行时间。

        Args:
            taskType: 任务类型
            now: 当前时间

        Returns:
            Optional[datetime]: 下次运行时间，如果任务类型无效返回 None
        """
        if now is None:
            now = datetime.now(timezone.utc)

        if taskType in (TASK_WEEKLY_SOURCE, TASK_WEEKLY_GRAPH):
            # 下一个周一
            daysUntilMonday = (MONDAY - now.weekday()) % 7
            if daysUntilMonday == 0 and now.weekday() == MONDAY:
                # 今天是周一，检查时间是否已过
                if taskType == TASK_WEEKLY_SOURCE:
                    hour, minute = WEEKLY_SOURCE_TIME
                else:
                    hour, minute = WEEKLY_GRAPH_TIME
                scheduledToday = now.replace(
                    hour=hour, minute=minute, second=0, microsecond=0
                )
                if now <= scheduledToday:
                    return scheduledToday
                daysUntilMonday = 7

            nextRun = now + timedelta(days=daysUntilMonday)
            if taskType == TASK_WEEKLY_SOURCE:
                hour, minute = WEEKLY_SOURCE_TIME
            else:
                hour, minute = WEEKLY_GRAPH_TIME
            return nextRun.replace(
                hour=hour, minute=minute, second=0, microsecond=0
            )

        if taskType in (TASK_MONTHLY_REASONING, TASK_MONTHLY_PROMPT):
            # 下一个月的第一个周二
            if taskType == TASK_MONTHLY_REASONING:
                hour, minute = MONTHLY_REASONING_TIME
            else:
                hour, minute = MONTHLY_PROMPT_TIME

            # 从下个月 1 号开始找第一个周二
            if now.month == 12:
                nextMonth = now.replace(
                    year=now.year + 1, month=1, day=1,
                    hour=hour, minute=minute, second=0, microsecond=0,
                )
            else:
                nextMonth = now.replace(
                    month=now.month + 1, day=1,
                    hour=hour, minute=minute, second=0, microsecond=0,
                )

            # 找第一个周二
            while nextMonth.weekday() != TUESDAY:
                nextMonth += timedelta(days=1)

            # 检查本月是否还有第一个周二
            if now.day <= 7 and now.weekday() <= TUESDAY:
                firstTuesdayThisMonth = now.replace(day=1)
                while firstTuesdayThisMonth.weekday() != TUESDAY:
                    firstTuesdayThisMonth += timedelta(days=1)
                scheduledThisMonth = firstTuesdayThisMonth.replace(
                    hour=hour, minute=minute, second=0, microsecond=0
                )
                if now <= scheduledThisMonth:
                    return scheduledThisMonth

            return nextMonth

        return None

    def getExecutionHistory(self, limit: int = 50) -> List[Dict[str, Any]]:
        """获取任务执行历史。

        从 feedback_records 表查询所有反馈记录作为执行历史。

        Args:
            limit: 返回条数上限

        Returns:
            List[Dict[str, Any]]: 执行历史列表
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            cursor = conn.execute(
                """
                SELECT * FROM feedback_records
                ORDER BY appliedAt DESC
                LIMIT ?
                """,
                (limit,),
            )
            return [dict(row) for row in cursor.fetchall()]
        finally:
            conn.close()

    # =========================================================================
    # 内部方法
    # =========================================================================

    def _executeTask(
        self,
        taskType: str,
        channel: str,
        now: datetime,
    ) -> TaskExecution:
        """执行单个定时任务。

        Args:
            taskType: 任务类型
            channel: 通道名称
            now: 当前时间

        Returns:
            TaskExecution: 任务执行记录
        """
        nowIso = now.isoformat()

        try:
            dispatcher = FeedbackDispatcher(
                dbPath=self.dbPath,
                dryRun=self.dryRun,
                channels=[channel],
            )
            dispatchResult = dispatcher.dispatch()

            if dispatchResult.successChannels > 0:
                return TaskExecution(
                    taskType=taskType,
                    status=TASK_STATUS_SUCCESS,
                    executedAt=nowIso,
                    result=dispatchResult.toDict(),
                )
            else:
                return TaskExecution(
                    taskType=taskType,
                    status=TASK_STATUS_FAILED,
                    executedAt=nowIso,
                    error="所有通道执行失败",
                )
        except Exception as e:
            logger.error(
                "task_execution_failed",
                taskType=taskType,
                error=str(e),
            )
            return TaskExecution(
                taskType=taskType,
                status=TASK_STATUS_FAILED,
                executedAt=nowIso,
                error=str(e),
            )


# =============================================================================
# 模块级便捷函数
# =============================================================================

def runScheduledFeedbackTasks(
    dbPath: Optional[str] = None,
    dryRun: bool = False,
    now: Optional[datetime] = None,
) -> SchedulerResult:
    """运行定时反馈任务（模块级便捷函数）。

    Args:
        dbPath: 数据库路径
        dryRun: 干跑模式
        now: 当前时间

    Returns:
        SchedulerResult: 调度结果
    """
    scheduler = FeedbackScheduler(dbPath=dbPath, dryRun=dryRun)
    return scheduler.runScheduledTasks(now)


def runWeeklyFeedbackTasks(
    dbPath: Optional[str] = None,
    dryRun: bool = False,
    now: Optional[datetime] = None,
) -> SchedulerResult:
    """运行每周反馈任务（模块级便捷函数）。

    Args:
        dbPath: 数据库路径
        dryRun: 干跑模式
        now: 当前时间

    Returns:
        SchedulerResult: 调度结果
    """
    scheduler = FeedbackScheduler(dbPath=dbPath, dryRun=dryRun)
    return scheduler.runWeeklyTasks(now)


def runMonthlyFeedbackTasks(
    dbPath: Optional[str] = None,
    dryRun: bool = False,
    now: Optional[datetime] = None,
) -> SchedulerResult:
    """运行每月反馈任务（模块级便捷函数）。

    Args:
        dbPath: 数据库路径
        dryRun: 干跑模式
        now: 当前时间

    Returns:
        SchedulerResult: 调度结果
    """
    scheduler = FeedbackScheduler(dbPath=dbPath, dryRun=dryRun)
    return scheduler.runMonthlyTasks(now)


# =============================================================================
# 命令行入口
# =============================================================================

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="定时反馈任务调度器")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="干跑模式（不实际执行反馈通道）",
    )
    parser.add_argument(
        "--force-weekly",
        action="store_true",
        help="强制运行每周任务（忽略星期判断）",
    )
    parser.add_argument(
        "--force-monthly",
        action="store_true",
        help="强制运行每月任务（忽略日期判断）",
    )
    args = parser.parse_args()

    scheduler = FeedbackScheduler(dryRun=args.dry_run)

    if args.force_weekly:
        result = scheduler.runWeeklyTasks()
    elif args.force_monthly:
        result = scheduler.runMonthlyTasks()
    else:
        result = scheduler.runScheduledTasks()

    print(
        f"调度完成: 总任务={result.totalTasks}, "
        f"成功={result.successTasks}, 失败={result.failedTasks}, "
        f"跳过={result.skippedTasks}"
    )
    for execution in result.executions:
        status = execution.status
        print(f"  - {execution.taskType}: {status}")
        if execution.error:
            print(f"    错误: {execution.error}")
