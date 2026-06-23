"""
Layer 4 报告引擎 — Webhook 渠道适配器。

职责：
  - 将报告格式化为 JSON payload（含完整报告 + 结构化数据）
  - POST 到订阅者的 webhook URL
  - 支持重试与超时控制
  - 支持自定义请求头（如签名认证）

JSON Payload 结构：
    {
        "reportId": "rpt_...",
        "reportType": "daily/event/weekly",
        "title": "...",
        "generatedAt": "2026-06-21T...",
        "markdown": "...",
        "overallScore": 85.5,
        "overallConfidence": 0.82,
        "deltas": {...},
        "predictions": [...],
        "companies": ["NVDA", "TSM"],
        "topics": ["HBM", "GPU"]
    }
"""

from typing import Any, Dict, List

import structlog

from report_engine.channels.channel_base import (
    ChannelAdapter,
    DeliveryResult,
    FormattedMessage,
)

logger = structlog.get_logger(__name__)


# 默认请求超时（秒）
DEFAULT_TIMEOUT_SECONDS = 30
# 默认重试次数
DEFAULT_MAX_RETRIES = 2


class WebhookAdapter(ChannelAdapter):
    """Webhook 渠道适配器（供外部系统集成）。"""

    @property
    def channelType(self) -> str:
        """返回渠道类型标识。"""
        return "webhook"

    async def _formatImpl(
        self, report: Dict[str, Any], reportContext: Dict[str, Any]
    ) -> FormattedMessage:
        """
        格式化报告为 JSON payload。

        Args:
            report: 报告对象
            reportContext: 报告上下文（含 deltas/predictions/companies/topics）

        Returns:
            FormattedMessage: content 为完整 JSON payload 字典
        """
        payload = {
            "reportId": report.get("reportId", ""),
            "reportType": report.get("reportType", ""),
            "title": report.get("title", ""),
            "generatedAt": report.get("generatedAt", ""),
            "markdown": report.get("markdown", ""),
            "overallScore": report.get("overallScore", 0),
            "overallConfidence": report.get("overallConfidence", 0),
            "deltas": reportContext.get("deltas", {}),
            "predictions": reportContext.get("predictions", []),
            "companies": reportContext.get("companies", []),
            "topics": reportContext.get("topics", []),
            "regions": reportContext.get("regions", []),
            "triggerEvent": reportContext.get("triggerEvent", {}),
        }

        logger.info(
            "webhook_format_ok",
            reportId=payload["reportId"],
            payloadSize=len(str(payload)),
        )

        return FormattedMessage(
            channelType=self.channelType,
            content=payload,
            segments=[payload],
            metadata={
                "reportId": payload["reportId"],
                "format": "json",
                "payloadKeys": list(payload.keys()),
            },
        )

    async def _sendImpl(
        self, message: FormattedMessage, recipient: Dict[str, Any]
    ) -> DeliveryResult:
        """
        POST JSON payload 到订阅者的 webhook URL。

        Args:
            message: 格式化后的消息（content 为 JSON payload）
            recipient: 接收者信息（webhookUrl 必填）

        Returns:
            DeliveryResult: 推送结果
        """
        webhookUrl = recipient.get("webhookUrl") or recipient.get("url")
        if not webhookUrl:
            return DeliveryResult(
                success=False,
                channelType=self.channelType,
                errorMessage="缺少 webhookUrl",
            )

        # 从 recipient 或 config 获取请求头
        headers = self._buildHeaders(recipient)

        # 从 config 获取超时与重试配置
        timeoutSeconds = self._getOption("timeoutSeconds", DEFAULT_TIMEOUT_SECONDS)
        maxRetries = self._getOption("maxRetries", DEFAULT_MAX_RETRIES)

        payload = message.content
        lastError = None
        responseStatus = None
        responseBody = None

        for attempt in range(maxRetries + 1):
            try:
                responseStatus, responseBody = await self._postJson(
                    webhookUrl, payload, headers, timeoutSeconds
                )

                # 2xx 视为成功
                if 200 <= responseStatus < 300:
                    logger.info(
                        "webhook_send_ok",
                        webhookUrl=webhookUrl,
                        status=responseStatus,
                        attempt=attempt + 1,
                    )
                    return DeliveryResult(
                        success=True,
                        channelType=self.channelType,
                        recipientId=webhookUrl,
                        messageId=str(responseStatus),
                        responsePayload={
                            "status": responseStatus,
                            "body": responseBody,
                            "attempts": attempt + 1,
                        },
                    )

                # 4xx 客户端错误，不重试
                if 400 <= responseStatus < 500:
                    lastError = f"HTTP {responseStatus}: {responseBody}"
                    logger.warning(
                        "webhook_client_error",
                        webhookUrl=webhookUrl,
                        status=responseStatus,
                        body=responseBody,
                    )
                    break

                # 5xx 服务端错误，重试
                lastError = f"HTTP {responseStatus}: {responseBody}"
                logger.warning(
                    "webhook_server_error",
                    webhookUrl=webhookUrl,
                    status=responseStatus,
                    attempt=attempt + 1,
                )
            except Exception as e:
                lastError = str(e)
                logger.warning(
                    "webhook_send_exception",
                    webhookUrl=webhookUrl,
                    attempt=attempt + 1,
                    error=lastError,
                )

        return DeliveryResult(
            success=False,
            channelType=self.channelType,
            recipientId=webhookUrl,
            errorMessage=lastError,
            responsePayload={
                "status": responseStatus,
                "attempts": maxRetries + 1,
            },
        )

    # =========================================================================
    # 内部辅助方法
    # =========================================================================
    def _buildHeaders(self, recipient: Dict[str, Any]) -> Dict[str, str]:
        """
        构建请求头。

        Args:
            recipient: 接收者信息（可能含 headers/secret）

        Returns:
            Dict: 请求头字典
        """
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "LoopEngineering-ReportEngine/1.0",
        }

        # 合并 recipient 中的自定义 headers
        customHeaders = recipient.get("headers", {})
        headers.update(customHeaders)

        # 支持签名认证（HMAC-SHA256）
        secret = recipient.get("secret") or self._getOption("secret", "")
        if secret:
            import hashlib
            import hmac
            import json

            payloadStr = json.dumps(recipient.get("payload", {}), sort_keys=True)
            signature = hmac.new(
                secret.encode("utf-8"),
                payloadStr.encode("utf-8"),
                hashlib.sha256,
            ).hexdigest()
            headers["X-Webhook-Signature"] = signature

        return headers

    def _getOption(self, key: str, defaultValue: Any) -> Any:
        """
        从 config.options 获取配置项。

        Args:
            key: 配置键
            defaultValue: 默认值

        Returns:
            Any: 配置值
        """
        if self.config and self.config.options:
            return self.config.options.get(key, defaultValue)
        return defaultValue

    async def _postJson(
        self,
        url: str,
        payload: Dict[str, Any],
        headers: Dict[str, str],
        timeoutSeconds: int,
    ) -> tuple:
        """
        发送 POST JSON 请求。

        Args:
            url: 目标 URL
            payload: JSON payload
            headers: 请求头
            timeoutSeconds: 超时秒数

        Returns:
            tuple: (status_code, response_body)
        """
        import aiohttp

        async with aiohttp.ClientSession() as session:
            async with session.post(
                url,
                json=payload,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=timeoutSeconds),
            ) as resp:
                body = await resp.text()
                return resp.status, body
