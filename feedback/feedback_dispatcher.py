"""
反馈分发器

将预测验证结果分发到 4 个反馈通道（信源/推理/图谱/Prompt），协调各通道的执行。

数据流：
    1. 接收验证完成的预测结果
    2. 分发到 4 个反馈通道：
       - 信源反馈通道（→ S3）：调整信源权重
       - 推理反馈通道（→ Layer 3）：识别错误模式
       - 图谱反馈通道（→ KG）：校准边权重
       - Prompt 反馈通道（→ Layer 3）：迭代 prompt
    3. 汇总各通道执行结果
    4. 记录分发历史
"""

import os
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from feedback.db import getFeedbackDb
from feedback.source_feedback import SourceFeedbackChannel, SourceFeedbackResult
from feedback.core_reasoning_feedback import (
    ReasoningFeedbackChannel,
    ReasoningFeedbackResult,
)
from feedback.graph_feedback import GraphFeedbackChannel, GraphFeedbackResult
from feedback.prompt_feedback import PromptFeedbackChannel, PromptFeedbackResult

import structlog

logger = structlog.get_logger(__name__)


# =============================================================================
# 常量
# =============================================================================

# 通道名称
CHANNEL_SOURCE = "source"
CHANNEL_REASONING = "reasoning"
CHANNEL_GRAPH = "graph"
CHANNEL_PROMPT = "prompt"

ALL_CHANNELS = {
    CHANNEL_SOURCE,
    CHANNEL_REASONING,
    CHANNEL_GRAPH,
    CHANNEL_PROMPT,
}

# 通道状态
STATUS_SUCCESS = "success"
STATUS_FAILED = "failed"
STATUS_SKIPPED = "skipped"


# =============================================================================
# 数据类
# =============================================================================

@dataclass
class ChannelResult:
    """单个通道执行结果。"""

    channel: str
    status: str
    result: Optional[Any] = None
    error: str = ""
    executedAt: str = ""

    def toDict(self) -> Dict[str, Any]:
        """转换为字典。"""
        resultDict = None
        if self.result is not None and hasattr(self.result, "toDict"):
            resultDict = self.result.toDict()
        return {
            "channel": self.channel,
            "status": self.status,
            "result": resultDict,
            "error": self.error,
            "executedAt": self.executedAt,
        }


@dataclass
class DispatchResult:
    """分发结果。"""

    dispatchId: str
    executedAt: str = ""
    channels: List[ChannelResult] = field(default_factory=list)
    totalChannels: int = 0
    successChannels: int = 0
    failedChannels: int = 0
    skippedChannels: int = 0

    def toDict(self) -> Dict[str, Any]:
        """转换为字典。"""
        return {
            "dispatchId": self.dispatchId,
            "executedAt": self.executedAt,
            "channels": [c.toDict() for c in self.channels],
            "totalChannels": self.totalChannels,
            "successChannels": self.successChannels,
            "failedChannels": self.failedChannels,
            "skippedChannels": self.skippedChannels,
        }


# =============================================================================
# 核心类
# =============================================================================

class FeedbackDispatcher:
    """反馈分发器。

    将验证结果分发到 4 个反馈通道，协调各通道的执行。

    Attributes:
        dbPath: 数据库路径
        dryRun: 干跑模式
        channels: 要执行的通道列表（默认全部）
    """

    def __init__(
        self,
        dbPath: Optional[str] = None,
        dryRun: bool = False,
        channels: Optional[List[str]] = None,
    ) -> None:
        """初始化反馈分发器。

        Args:
            dbPath: 数据库路径
            dryRun: 干跑模式
            channels: 要执行的通道列表（默认全部）
        """
        self.dbPath = dbPath
        self.dryRun = dryRun
        self.channels = channels if channels is not None else list(ALL_CHANNELS)

    # =========================================================================
    # 公开方法
    # =========================================================================

    def dispatch(self) -> DispatchResult:
        """分发反馈到所有通道（主入口）。

        Returns:
            DispatchResult: 分发结果
        """
        dispatchId = f"disp_{uuid.uuid4().hex[:12]}"
        nowIso = datetime.now(timezone.utc).isoformat()

        logger.info(
            "dispatch_started",
            dispatchId=dispatchId,
            channels=self.channels,
            dryRun=self.dryRun,
        )

        result = DispatchResult(
            dispatchId=dispatchId,
            executedAt=nowIso,
            totalChannels=len(self.channels),
        )

        # 按顺序执行各通道
        for channelName in self.channels:
            channelResult = self._executeChannel(channelName)
            result.channels.append(channelResult)

            if channelResult.status == STATUS_SUCCESS:
                result.successChannels += 1
            elif channelResult.status == STATUS_FAILED:
                result.failedChannels += 1
            else:
                result.skippedChannels += 1

        logger.info(
            "dispatch_completed",
            dispatchId=dispatchId,
            totalChannels=result.totalChannels,
            successChannels=result.successChannels,
            failedChannels=result.failedChannels,
            skippedChannels=result.skippedChannels,
        )

        return result

    def dispatchToSource(self) -> ChannelResult:
        """分发到信源反馈通道。

        Returns:
            ChannelResult: 通道执行结果
        """
        return self._executeChannel(CHANNEL_SOURCE)

    def dispatchToReasoning(self) -> ChannelResult:
        """分发到推理反馈通道。

        Returns:
            ChannelResult: 通道执行结果
        """
        return self._executeChannel(CHANNEL_REASONING)

    def dispatchToGraph(self) -> ChannelResult:
        """分发到图谱反馈通道。

        Returns:
            ChannelResult: 通道执行结果
        """
        return self._executeChannel(CHANNEL_GRAPH)

    def dispatchToPrompt(self) -> ChannelResult:
        """分发到 Prompt 反馈通道。

        Returns:
            ChannelResult: 通道执行结果
        """
        return self._executeChannel(CHANNEL_PROMPT)

    def getDispatchHistory(self, limit: int = 50) -> List[Dict[str, Any]]:
        """获取分发历史。

        从 feedback_records 表中查询所有类型的反馈记录。

        Args:
            limit: 返回条数上限

        Returns:
            List[Dict[str, Any]]: 反馈记录列表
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

    def _executeChannel(self, channelName: str) -> ChannelResult:
        """执行单个通道。

        Args:
            channelName: 通道名称

        Returns:
            ChannelResult: 通道执行结果
        """
        nowIso = datetime.now(timezone.utc).isoformat()

        if channelName not in ALL_CHANNELS:
            return ChannelResult(
                channel=channelName,
                status=STATUS_SKIPPED,
                error=f"未知通道: {channelName}",
                executedAt=nowIso,
            )

        try:
            if channelName == CHANNEL_SOURCE:
                result = self._runSourceChannel()
            elif channelName == CHANNEL_REASONING:
                result = self._runReasoningChannel()
            elif channelName == CHANNEL_GRAPH:
                result = self._runGraphChannel()
            elif channelName == CHANNEL_PROMPT:
                result = self._runPromptChannel()
            else:
                return ChannelResult(
                    channel=channelName,
                    status=STATUS_SKIPPED,
                    error=f"通道未实现: {channelName}",
                    executedAt=nowIso,
                )

            return ChannelResult(
                channel=channelName,
                status=STATUS_SUCCESS,
                result=result,
                executedAt=nowIso,
            )
        except Exception as e:
            logger.error(
                "channel_execution_failed",
                channel=channelName,
                error=str(e),
            )
            return ChannelResult(
                channel=channelName,
                status=STATUS_FAILED,
                error=str(e),
                executedAt=nowIso,
            )

    def _runSourceChannel(self) -> SourceFeedbackResult:
        """执行信源反馈通道。

        Returns:
            SourceFeedbackResult: 信源反馈结果
        """
        channel = SourceFeedbackChannel(
            dbPath=self.dbPath,
            dryRun=self.dryRun,
        )
        return channel.applyFeedback()

    def _runReasoningChannel(self) -> ReasoningFeedbackResult:
        """执行推理反馈通道。

        Returns:
            ReasoningFeedbackResult: 推理反馈结果
        """
        channel = ReasoningFeedbackChannel(
            dbPath=self.dbPath,
            dryRun=self.dryRun,
        )
        return channel.identifyReasoningErrors()

    def _runGraphChannel(self) -> GraphFeedbackResult:
        """执行图谱反馈通道。

        Returns:
            GraphFeedbackResult: 图谱反馈结果
        """
        channel = GraphFeedbackChannel(
            dbPath=self.dbPath,
            dryRun=self.dryRun,
        )
        return channel.applyFeedback()

    def _runPromptChannel(self) -> PromptFeedbackResult:
        """执行 Prompt 反馈通道。

        Returns:
            PromptFeedbackResult: Prompt 反馈结果
        """
        channel = PromptFeedbackChannel(
            dbPath=self.dbPath,
            dryRun=self.dryRun,
        )
        return channel.applyFeedback()


# =============================================================================
# 模块级便捷函数
# =============================================================================

def dispatchFeedback(
    dbPath: Optional[str] = None,
    dryRun: bool = False,
    channels: Optional[List[str]] = None,
) -> DispatchResult:
    """分发反馈到所有通道（模块级便捷函数）。

    Args:
        dbPath: 数据库路径
        dryRun: 干跑模式
        channels: 要执行的通道列表（默认全部）

    Returns:
        DispatchResult: 分发结果
    """
    dispatcher = FeedbackDispatcher(
        dbPath=dbPath,
        dryRun=dryRun,
        channels=channels,
    )
    return dispatcher.dispatch()


def dispatchToSource(dbPath: Optional[str] = None, dryRun: bool = False) -> ChannelResult:
    """分发到信源反馈通道（模块级便捷函数）。

    Args:
        dbPath: 数据库路径
        dryRun: 干跑模式

    Returns:
        ChannelResult: 通道执行结果
    """
    dispatcher = FeedbackDispatcher(dbPath=dbPath, dryRun=dryRun, channels=[CHANNEL_SOURCE])
    return dispatcher.dispatchToSource()


def dispatchToReasoning(dbPath: Optional[str] = None, dryRun: bool = False) -> ChannelResult:
    """分发到推理反馈通道（模块级便捷函数）。

    Args:
        dbPath: 数据库路径
        dryRun: 干跑模式

    Returns:
        ChannelResult: 通道执行结果
    """
    dispatcher = FeedbackDispatcher(dbPath=dbPath, dryRun=dryRun, channels=[CHANNEL_REASONING])
    return dispatcher.dispatchToReasoning()


def dispatchToGraph(dbPath: Optional[str] = None, dryRun: bool = False) -> ChannelResult:
    """分发到图谱反馈通道（模块级便捷函数）。

    Args:
        dbPath: 数据库路径
        dryRun: 干跑模式

    Returns:
        ChannelResult: 通道执行结果
    """
    dispatcher = FeedbackDispatcher(dbPath=dbPath, dryRun=dryRun, channels=[CHANNEL_GRAPH])
    return dispatcher.dispatchToGraph()


def dispatchToPrompt(dbPath: Optional[str] = None, dryRun: bool = False) -> ChannelResult:
    """分发到 Prompt 反馈通道（模块级便捷函数）。

    Args:
        dbPath: 数据库路径
        dryRun: 干跑模式

    Returns:
        ChannelResult: 通道执行结果
    """
    dispatcher = FeedbackDispatcher(dbPath=dbPath, dryRun=dryRun, channels=[CHANNEL_PROMPT])
    return dispatcher.dispatchToPrompt()
