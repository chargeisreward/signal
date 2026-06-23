"""
Layer 3 推理 Loop — 事件驱动触发模块。

职责：
  - 监听 S3 webhook（重大事件推送）
  - 轮询 S3 事件（定时检查新事件）
  - 当 eventScore > 阈值时触发 Orchestrator
  - 记录触发日志

支持两种触发模式：
  1. webhook 模式：S3 推送 webhook 后立即触发（通过 WebhookServer 启动 HTTP 服务）
  2. poll 模式：定时轮询 S3 事件列表

使用示例：
    from reasoning.event_trigger import EventTrigger
    from reasoning.orchestrator import Orchestrator

    orchestrator = Orchestrator()
    trigger = EventTrigger(orchestrator=orchestrator)

    # 手动触发
    result = await trigger.triggerManually(event)

    # 启动 webhook 服务器（端口 8003）
    await trigger.startWebhookServer()

    # 启动轮询
    await trigger.startPolling(intervalSeconds=300)
"""

import asyncio
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

import httpx
import structlog

from reasoning.orchestrator import Orchestrator, OrchestrationResult

logger = structlog.get_logger(__name__)


# =============================================================================
# 配置
# =============================================================================
@dataclass
class TriggerConfig:
    """事件触发配置。"""

    # 触发阈值（eventScore > 此值才触发）
    scoreThreshold: float = 80.0

    # S3 服务地址（用于轮询）
    s3BaseUrl: str = "http://localhost:8001"

    # 轮询间隔（秒）
    pollIntervalSeconds: int = 300

    # 已处理事件 ID 缓存大小
    processedEventCacheSize: int = 100

    # webhook 服务器端口
    webhookPort: int = 8003


# =============================================================================
# 触发记录
# =============================================================================
@dataclass
class TriggerRecord:
    """触发记录。"""

    eventId: str
    eventScore: float
    triggeredAt: str
    orchestrationSuccess: bool
    elapsedSeconds: float
    error: str = ""


# =============================================================================
# 事件触发器
# =============================================================================
class EventTrigger:
    """
    事件驱动触发器。

    监听 S3 事件，当 eventScore > 阈值时触发推理 Loop。
    """

    def __init__(
        self,
        *,
        orchestrator: Orchestrator,
        config: Optional[TriggerConfig] = None,
    ):
        """
        初始化事件触发器。

        Args:
            orchestrator: 编排器实例
            config: 配置对象
        """
        self.orchestrator = orchestrator
        self.config = config or TriggerConfig()

        # 已处理事件 ID 缓存（避免重复触发）
        self.processedEventIds: List[str] = []

        # 触发记录
        self.triggerRecords: List[TriggerRecord] = []

        # 轮询任务
        self._pollTask: Optional[asyncio.Task] = None

        # Webhook 服务器（懒加载，调用 startWebhookServer 时创建）
        self._webhookServer = None

        logger.info(
            "event_trigger_init",
            scoreThreshold=self.config.scoreThreshold,
            pollInterval=self.config.pollIntervalSeconds,
            webhookPort=self.config.webhookPort,
        )

    # =========================================================================
    # 手动触发
    # =========================================================================
    async def triggerManually(self, event: Dict[str, Any]) -> OrchestrationResult:
        """
        手动触发推理 Loop。

        Args:
            event: 触发事件，格式：
                {
                    "eventId": "evt_xxx",
                    "metric": "HBM4 mass production",
                    "direction": "expansion",
                    "eventScore": 85.0
                }

        Returns:
            OrchestrationResult: 编排结果
        """
        eventId = event.get("eventId", "unknown")
        eventScore = event.get("eventScore", 0)

        logger.info(
            "trigger_manual",
            eventId=eventId,
            eventScore=eventScore,
            threshold=self.config.scoreThreshold,
        )

        # 检查是否达到触发阈值
        if eventScore < self.config.scoreThreshold:
            logger.info(
                "trigger_skipped",
                eventId=eventId,
                reason=f"eventScore {eventScore} < threshold {self.config.scoreThreshold}",
            )
            result = OrchestrationResult()
            result.triggerEvent = event
            result.errors.append(f"eventScore {eventScore} 未达到触发阈值 {self.config.scoreThreshold}")
            return result

        # 检查是否已处理
        if eventId in self.processedEventIds:
            logger.info("trigger_skipped", eventId=eventId, reason="已处理过")
            result = OrchestrationResult()
            result.triggerEvent = event
            result.errors.append(f"事件 {eventId} 已处理过")
            return result

        # 记录开始时间
        startTime = time.time()

        # 执行编排
        try:
            result = await self.orchestrator.run(event)
            success = len(result.errors) == 0
            error = "; ".join(result.errors) if result.errors else ""
        except Exception as e:
            logger.error("trigger_exception", eventId=eventId, error=str(e))
            result = OrchestrationResult()
            result.triggerEvent = event
            result.errors.append(f"编排异常: {e}")
            success = False
            error = str(e)

        # 记录触发结果
        elapsed = time.time() - startTime
        record = TriggerRecord(
            eventId=eventId,
            eventScore=eventScore,
            triggeredAt=datetime.now(timezone.utc).isoformat(),
            orchestrationSuccess=success,
            elapsedSeconds=elapsed,
            error=error,
        )
        self.triggerRecords.append(record)

        # 缓存已处理事件 ID
        self.processedEventIds.append(eventId)
        if len(self.processedEventIds) > self.config.processedEventCacheSize:
            self.processedEventIds = self.processedEventIds[-self.config.processedEventCacheSize :]

        logger.info(
            "trigger_done",
            eventId=eventId,
            success=success,
            elapsedSeconds=round(elapsed, 2),
        )

        return result

    # =========================================================================
    # 轮询模式
    # =========================================================================
    async def startPolling(self, intervalSeconds: Optional[int] = None):
        """
        启动轮询模式（定时检查 S3 新事件）。

        Args:
            intervalSeconds: 轮询间隔（秒），为 None 时使用配置值
        """
        interval = intervalSeconds or self.config.pollIntervalSeconds
        logger.info("polling_start", intervalSeconds=interval)

        while True:
            try:
                await self._pollOnce()
            except Exception as e:
                logger.error("polling_error", error=str(e))

            await asyncio.sleep(interval)

    async def _pollOnce(self):
        """执行一次轮询。"""
        # 查询 S3 最新事件
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.get(
                    f"{self.config.s3BaseUrl}/api/v1/events",
                    params={"status": "emerging", "pageSize": 10, "page": 1},
                )

            if resp.status_code != 200:
                logger.warning("poll_http_error", statusCode=resp.status_code)
                return

            data = resp.json()
            events = data.get("items", [])

            for event in events:
                eventId = event.get("eventId", "")
                eventScore = event.get("eventScore", 0)

                # 检查是否需要触发
                if eventId and eventId not in self.processedEventIds:
                    if eventScore >= self.config.scoreThreshold:
                        logger.info(
                            "poll_trigger_found",
                            eventId=eventId,
                            eventScore=eventScore,
                        )
                        await self.triggerManually(event)

        except Exception as e:
            logger.error("poll_exception", error=str(e))

    # =========================================================================
    # Webhook 模式
    # =========================================================================
    async def handleWebhook(self, event: Dict[str, Any]) -> Dict[str, Any]:
        """
        处理 S3 webhook 推送的事件。

        Args:
            event: S3 推送的事件

        Returns:
            Dict: 处理结果，包含 success 和 message
        """
        logger.info(
            "webhook_received",
            eventId=event.get("eventId"),
            eventScore=event.get("eventScore"),
        )

        try:
            result = await self.triggerManually(event)
            return {
                "success": len(result.errors) == 0,
                "message": f"事件 {event.get('eventId')} 处理完成",
                "elapsedSeconds": result.elapsedSeconds,
                "errors": result.errors,
            }
        except Exception as e:
            return {
                "success": False,
                "message": f"处理失败: {e}",
                "errors": [str(e)],
            }

    # =========================================================================
    # 统计与查询
    # =========================================================================
    def getStats(self) -> Dict[str, Any]:
        """
        获取触发器统计信息。

        Returns:
            Dict: 统计信息
        """
        totalTriggers = len(self.triggerRecords)
        successTriggers = sum(1 for r in self.triggerRecords if r.orchestrationSuccess)
        avgElapsed = (
            sum(r.elapsedSeconds for r in self.triggerRecords) / totalTriggers
            if totalTriggers > 0
            else 0
        )

        return {
            "totalTriggers": totalTriggers,
            "successTriggers": successTriggers,
            "failedTriggers": totalTriggers - successTriggers,
            "successRate": successTriggers / totalTriggers if totalTriggers > 0 else 0,
            "avgElapsedSeconds": round(avgElapsed, 2),
            "processedEventCount": len(self.processedEventIds),
            "scoreThreshold": self.config.scoreThreshold,
        }

    def getRecentRecords(self, count: int = 10) -> List[Dict[str, Any]]:
        """
        获取最近的触发记录。

        Args:
            count: 返回记录数

        Returns:
            List[Dict]: 触发记录列表
        """
        recent = self.triggerRecords[-count:]
        return [
            {
                "eventId": r.eventId,
                "eventScore": r.eventScore,
                "triggeredAt": r.triggeredAt,
                "success": r.orchestrationSuccess,
                "elapsedSeconds": r.elapsedSeconds,
                "error": r.error,
            }
            for r in recent
        ]

    # =========================================================================
    # Webhook 服务器管理
    # =========================================================================
    async def startWebhookServer(self, *, host: str = "0.0.0.0") -> bool:
        """
        启动 Webhook HTTP 服务器（非阻塞，后台运行）。

        服务器启动后，S3 可向 http://<host>:<port>/webhook/event 推送事件。

        Args:
            host: 监听地址（默认 0.0.0.0，允许外部访问）

        Returns:
            bool: 是否启动成功

        Raises:
            RuntimeError: 服务器已在运行
        """
        # 延迟导入避免循环依赖
        from reasoning.webhook_server import WebhookServer

        if self._webhookServer is not None and self._webhookServer.isRunning():
            raise RuntimeError("Webhook 服务器已在运行")

        self._webhookServer = WebhookServer(
            trigger=self,
            host=host,
            port=self.config.webhookPort,
        )

        try:
            await self._webhookServer.start()
            ready = await self._webhookServer.waitUntilReady(timeout=5.0)
            if ready:
                logger.info(
                    "webhook_server_ready",
                    host=host,
                    port=self.config.webhookPort,
                )
            else:
                logger.warning(
                    "webhook_server_not_ready",
                    host=host,
                    port=self.config.webhookPort,
                )
            return ready
        except Exception as e:
            logger.error("webhook_server_start_failed", error=str(e))
            self._webhookServer = None
            return False

    async def stopWebhookServer(self) -> None:
        """
        停止 Webhook HTTP 服务器（优雅关闭）。
        """
        if self._webhookServer is None:
            return

        await self._webhookServer.stop()
        self._webhookServer = None
        logger.info("webhook_server_stopped_by_trigger")

    def isWebhookServerRunning(self) -> bool:
        """
        检查 Webhook 服务器是否正在运行。

        Returns:
            bool: 是否运行中
        """
        return (
            self._webhookServer is not None
            and self._webhookServer.isRunning()
        )
