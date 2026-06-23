"""
S3 Service — Webhook 推送接口

职责：事件状态变更时，将事件信息推送到下游系统（OpenClaw / KG / Report Generator）。

推送场景：
  - 事件创建（event_created）
  - 事件状态变更（event_transitioned）
  - 新冲突检测（conflict_detected）
  - 假设解决（hypothesis_resolved）
  - 事件过期（event_expired）

推送目标：
  - OpenClaw Reasoning Loop: 触发推理循环
  - KG Service: 更新知识图谱节点
  - Report Generator: 触发报告生成

设计要点：
  - 异步推送，不阻塞主流程
  - 失败重试（最多 3 次，指数退避）
  - 推送记录持久化（可选，存入 webhook_logs 表）
  - 支持多个订阅者（同一事件推送到多个 URL）
"""

import asyncio
import json
import time
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any
from enum import Enum

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.db.models import SignalEvent
from src.crud.event import eventCrud

import structlog

logger = structlog.get_logger(__name__)


# =============================================================================
# 事件类型枚举
# =============================================================================
class WebhookEventType(str, Enum):
    """Webhook 事件类型枚举。"""

    EVENT_CREATED = "event_created"
    EVENT_TRANSITIONED = "event_transitioned"
    CONFLICT_DETECTED = "conflict_detected"
    HYPOTHESIS_RESOLVED = "hypothesis_resolved"
    EVENT_EXPIRED = "event_expired"


# =============================================================================
# 默认参数
# =============================================================================
DEFAULT_TIMEOUT_SECONDS = 10            # HTTP 请求超时
DEFAULT_MAX_RETRIES = 3                 # 最大重试次数
DEFAULT_RETRY_BASE_DELAY = 1.0          # 重试基础延迟（秒，指数退避）
DEFAULT_BATCH_LIMIT = 50                # 批量推送上限


class WebhookSubscriber:
    """
    Webhook 订阅者配置。

    一个订阅者对应一个推送目标 URL。
    """

    def __init__(
        self,
        *,
        name: str,
        url: str,
        events: List[str],
        secret: Optional[str] = None,
        headers: Optional[Dict[str, str]] = None,
    ):
        """
        初始化订阅者。

        Args:
            name: 订阅者名称
            url: 推送目标 URL
            events: 订阅的事件类型列表
            secret: 签名密钥（用于 HMAC 校验，可选）
            headers: 自定义 HTTP 头（可选）
        """
        self.name = name
        self.url = url
        self.events = set(events)
        self.secret = secret
        self.headers = headers or {}


class WebhookSender:
    """
    Webhook 推送器。

    事件状态变更时将事件信息推送到订阅的下游系统。
    """

    def __init__(
        self,
        *,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        maxRetries: int = DEFAULT_MAX_RETRIES,
        retryBaseDelay: float = DEFAULT_RETRY_BASE_DELAY,
    ):
        """
        初始化 Webhook 推送器。

        Args:
            timeout: HTTP 请求超时（秒）
            maxRetries: 最大重试次数
            retryBaseDelay: 重试基础延迟（秒）
        """
        self.timeout = timeout
        self.maxRetries = maxRetries
        self.retryBaseDelay = retryBaseDelay

        # 订阅者列表
        self._subscribers: List[WebhookSubscriber] = []

        # 从环境变量加载默认订阅者
        self._loadDefaultSubscribers()

        logger.info(
            "webhook_sender_init",
            subscriberCount=len(self._subscribers),
            timeout=timeout,
            maxRetries=maxRetries,
        )

    # =========================================================================
    # 订阅者管理
    # =========================================================================
    def addSubscriber(self, subscriber: WebhookSubscriber) -> None:
        """
        添加订阅者。

        Args:
            subscriber: 订阅者配置
        """
        self._subscribers.append(subscriber)
        logger.info(
            "webhook_subscriber_added",
            name=subscriber.name,
            url=subscriber.url,
            events=list(subscriber.events),
        )

    def removeSubscriber(self, name: str) -> bool:
        """
        移除订阅者。

        Args:
            name: 订阅者名称

        Returns:
            bool: True 表示移除成功
        """
        originalCount = len(self._subscribers)
        self._subscribers = [s for s in self._subscribers if s.name != name]
        removed = len(self._subscribers) < originalCount

        if removed:
            logger.info("webhook_subscriber_removed", name=name)

        return removed

    def listSubscribers(self) -> List[Dict[str, Any]]:
        """
        列出所有订阅者。

        Returns:
            List[Dict[str, Any]]: 订阅者列表
        """
        return [
            {
                "name": s.name,
                "url": s.url,
                "events": list(s.events),
                "hasSecret": s.secret is not None,
            }
            for s in self._subscribers
        ]

    def _loadDefaultSubscribers(self) -> None:
        """
        从环境变量加载默认订阅者。

        支持的环境变量：
          - WEBHOOK_OPENCLAW_URL: OpenClaw 推送 URL
          - WEBHOOK_KG_URL: KG Service 推送 URL
          - WEBHOOK_REPORT_URL: Report Generator 推送 URL
        """
        import os

        subscribersConfig = [
            ("openclaw", "WEBHOOK_OPENCLAW_URL", "OpenClaw Reasoning Loop"),
            ("kg", "WEBHOOK_KG_URL", "Knowledge Graph Service"),
            ("report", "WEBHOOK_REPORT_URL", "Report Generator"),
        ]

        allEvents = [e.value for e in WebhookEventType]

        for name, envVar, description in subscribersConfig:
            url = os.environ.get(envVar)
            if url:
                secret = os.environ.get(f"{envVar}_SECRET")
                self.addSubscriber(WebhookSubscriber(
                    name=name,
                    url=url,
                    events=allEvents,
                    secret=secret,
                ))

    # =========================================================================
    # 推送接口
    # =========================================================================
    async def notifyEventTransition(
        self,
        eventId: str,
        oldStatus: str,
        newStatus: str,
        context: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        通知事件状态变更。

        此方法作为 eventStateMachine 的回调注册。

        Args:
            eventId: 事件 ID
            oldStatus: 旧状态
            newStatus: 新状态
            context: 上下文信息

        Returns:
            Dict[str, Any]: 推送结果
        """
        # 确定事件类型
        if newStatus == "resolved":
            eventType = WebhookEventType.HYPOTHESIS_RESOLVED.value
        elif newStatus == "expired":
            eventType = WebhookEventType.EVENT_EXPIRED.value
        else:
            eventType = WebhookEventType.EVENT_TRANSITIONED.value

        payload = {
            "eventType": eventType,
            "eventId": eventId,
            "oldStatus": oldStatus,
            "newStatus": newStatus,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "context": context,
        }

        return await self._broadcast(eventType, payload)

    async def notifyEventCreated(
        self,
        eventId: str,
        eventData: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        通知新事件创建。

        Args:
            eventId: 事件 ID
            eventData: 事件数据

        Returns:
            Dict[str, Any]: 推送结果
        """
        payload = {
            "eventType": WebhookEventType.EVENT_CREATED.value,
            "eventId": eventId,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "event": eventData,
        }

        return await self._broadcast(WebhookEventType.EVENT_CREATED.value, payload)

    async def notifyConflictDetected(
        self,
        conflictData: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        通知新冲突检测。

        Args:
            conflictData: 冲突数据

        Returns:
            Dict[str, Any]: 推送结果
        """
        payload = {
            "eventType": WebhookEventType.CONFLICT_DETECTED.value,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "conflict": conflictData,
        }

        return await self._broadcast(WebhookEventType.CONFLICT_DETECTED.value, payload)

    # =========================================================================
    # 内部推送逻辑
    # =========================================================================
    async def _broadcast(
        self,
        eventType: str,
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        向所有订阅该事件类型的订阅者推送。

        Args:
            eventType: 事件类型
            payload: 推送内容

        Returns:
            Dict[str, Any]: 推送结果汇总
        """
        # 筛选订阅者
        targetSubscribers = [s for s in self._subscribers if eventType in s.events]

        if not targetSubscribers:
            logger.debug("webhook_no_subscribers", eventType=eventType)
            return {
                "eventType": eventType,
                "totalSubscribers": 0,
                "success": 0,
                "failed": 0,
                "results": [],
            }

        # 并发推送
        tasks = [
            self._sendWithRetry(subscriber, eventType, payload)
            for subscriber in targetSubscribers
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        # 汇总结果
        success = 0
        failed = 0
        resultDetails = []

        for i, result in enumerate(results):
            subscriber = targetSubscribers[i]
            if isinstance(result, Exception):
                failed += 1
                resultDetails.append({
                    "subscriber": subscriber.name,
                    "url": subscriber.url,
                    "success": False,
                    "error": str(result),
                })
            else:
                if result["success"]:
                    success += 1
                else:
                    failed += 1
                resultDetails.append({
                    "subscriber": subscriber.name,
                    "url": subscriber.url,
                    "success": result["success"],
                    "statusCode": result.get("statusCode"),
                    "attempts": result.get("attempts", 1),
                    "error": result.get("error"),
                })

        logger.info(
            "webhook_broadcast_done",
            eventType=eventType,
            total=len(targetSubscribers),
            success=success,
            failed=failed,
        )

        return {
            "eventType": eventType,
            "totalSubscribers": len(targetSubscribers),
            "success": success,
            "failed": failed,
            "results": resultDetails,
        }

    async def _sendWithRetry(
        self,
        subscriber: WebhookSubscriber,
        eventType: str,
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        带重试的 HTTP 推送。

        失败时按指数退避重试。

        Args:
            subscriber: 订阅者
            eventType: 事件类型
            payload: 推送内容

        Returns:
            Dict[str, Any]: 推送结果
        """
        lastError = None
        attempts = 0

        for attempt in range(1, self.maxRetries + 1):
            attempts = attempt
            try:
                result = await self._sendOnce(subscriber, eventType, payload)
                if result["success"]:
                    return {
                        "success": True,
                        "statusCode": result["statusCode"],
                        "attempts": attempts,
                    }

                lastError = result.get("error", f"HTTP {result['statusCode']}")

                # 4xx 错误不重试（客户端错误）
                statusCode = result.get("statusCode", 0)
                if 400 <= statusCode < 500:
                    return {
                        "success": False,
                        "statusCode": statusCode,
                        "attempts": attempts,
                        "error": lastError,
                    }

            except Exception as e:
                lastError = str(e)

            # 指数退避
            if attempt < self.maxRetries:
                delay = self.retryBaseDelay * (2 ** (attempt - 1))
                await asyncio.sleep(delay)

        return {
            "success": False,
            "attempts": attempts,
            "error": lastError,
        }

    async def _sendOnce(
        self,
        subscriber: WebhookSubscriber,
        eventType: str,
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        单次 HTTP 推送。

        Args:
            subscriber: 订阅者
            eventType: 事件类型
            payload: 推送内容

        Returns:
            Dict[str, Any]: 推送结果
        """
        # 构建请求头
        headers = {
            "Content-Type": "application/json",
            "X-Webhook-Event": eventType,
            "X-Webhook-Timestamp": str(int(time.time())),
        }
        headers.update(subscriber.headers)

        # 签名（如果配置了 secret）
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        if subscriber.secret:
            signature = self._signPayload(body, subscriber.secret)
            headers["X-Webhook-Signature"] = signature

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(
                    subscriber.url,
                    content=body,
                    headers=headers,
                )

                success = 200 <= response.status_code < 300

                if not success:
                    logger.warning(
                        "webhook_send_failed",
                        subscriber=subscriber.name,
                        url=subscriber.url,
                        statusCode=response.status_code,
                        responseBody=response.text[:200],
                    )

                return {
                    "success": success,
                    "statusCode": response.status_code,
                }

        except httpx.TimeoutException:
            logger.warning(
                "webhook_timeout",
                subscriber=subscriber.name,
                url=subscriber.url,
            )
            return {"success": False, "error": "timeout"}

        except httpx.ConnectError as e:
            logger.warning(
                "webhook_connect_error",
                subscriber=subscriber.name,
                url=subscriber.url,
                error=str(e),
            )
            return {"success": False, "error": f"connect_error: {str(e)}"}

        except Exception as e:
            logger.warning(
                "webhook_send_error",
                subscriber=subscriber.name,
                url=subscriber.url,
                error=str(e),
            )
            return {"success": False, "error": str(e)}

    def _signPayload(self, body: bytes, secret: str) -> str:
        """
        对推送内容进行 HMAC-SHA256 签名。

        Args:
            body: 请求体字节
            secret: 签名密钥

        Returns:
            str: 签名值（hex 编码）
        """
        import hmac
        import hashlib

        return hmac.new(
            secret.encode("utf-8"),
            body,
            hashlib.sha256,
        ).hexdigest()

    # =========================================================================
    # 测试接口
    # =========================================================================
    async def testSubscriber(
        self,
        name: str,
    ) -> Dict[str, Any]:
        """
        测试订阅者连通性。

        发送一个 ping 事件到订阅者 URL。

        Args:
            name: 订阅者名称

        Returns:
            Dict[str, Any]: 测试结果
        """
        subscriber = next((s for s in self._subscribers if s.name == name), None)
        if subscriber is None:
            return {"name": name, "error": "subscriber_not_found"}

        payload = {
            "eventType": "ping",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "message": "connectivity test",
        }

        try:
            result = await self._sendOnce(subscriber, "ping", payload)
            return {
                "name": name,
                "url": subscriber.url,
                "success": result["success"],
                "statusCode": result.get("statusCode"),
                "error": result.get("error"),
            }
        except Exception as e:
            return {
                "name": name,
                "url": subscriber.url,
                "success": False,
                "error": str(e),
            }


# 全局 Webhook 推送器单例
webhookSender = WebhookSender()
