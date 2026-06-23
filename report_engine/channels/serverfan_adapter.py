"""
Layer 4 报告引擎 — Server饭（ServerFan）渠道适配器。

Server饭是一个微信推送服务，通过 API 将消息推送到个人微信。
官网：https://letserver.run/
API 文档：https://letserver.run/ref/

使用方式：
    1. 微信搜索「LetServerRun」服务号关注
    2. 在服务号发送 `token` 命令获取 User Token
    3. 配置环境变量 SERVERFAN_TOKEN 或通过 ChannelConfig 传入

API 调用：
    POST https://api.letserver.run/message/info
    Headers: Authorization: Bearer <token>
    Body: {"message": "...", "source": "...", "color": "#000000"}
"""

import os
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import httpx
import structlog

from report_engine.channels.channel_base import (
    ChannelAdapter,
    ChannelConfig,
    DeliveryResult,
    FormattedMessage,
)

logger = structlog.get_logger(__name__)


# =============================================================================
# 常量
# =============================================================================
SERVERFAN_API_BASE = "https://api.letserver.run"
SERVERFAN_INFO_ENDPOINT = "/message/info"
SERVERFAN_WARN_ENDPOINT = "/message/warn"
SERVERFAN_TEXT_ENDPOINT = "/message/text"
SERVERFAN_TIMEOUT = 10.0
MAX_MESSAGE_LENGTH = 4000  # Server饭单条消息建议长度上限


# =============================================================================
# ServerFan 适配器
# =============================================================================
class ServerFanAdapter(ChannelAdapter):
    """Server饭（ServerFan）渠道适配器。"""

    def __init__(self, config: Optional[ChannelConfig] = None):
        """初始化 ServerFan 适配器。

        Args:
            config: 渠道配置，credentials 中可包含 token
        """
        super().__init__(config)
        self._token = self._resolveToken()

    @property
    def channelType(self) -> str:
        """渠道类型标识。"""
        return "serverfan"

    def _resolveToken(self) -> str:
        """解析 ServerFan Token（优先配置传入，其次环境变量）。"""
        token = ""
        if self.config and self.config.credentials:
            token = self.config.credentials.get("token", "")
        if not token:
            token = os.environ.get("SERVERFAN_TOKEN", "")
        if not token:
            logger.warning("serverfan_token_missing")
        return token

    async def _formatImpl(self, report: Dict[str, Any], reportContext: Dict[str, Any]) -> FormattedMessage:
        """将报告格式化为 ServerFan 消息。

        Server饭支持 Markdown 格式，但建议保持简洁。

        Args:
            report: 报告对象（含 markdown/title/reportId 等）
            reportContext: 报告上下文

        Returns:
            FormattedMessage: 格式化后的消息
        """
        title = report.get("title", "AI算力产业日报")
        reportType = report.get("reportType", "daily_brief")
        markdown = report.get("markdown", "")

        # 构建消息内容
        header = f"📊 {title}\n"
        header += f"类型: {reportType}\n"
        header += f"时间: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}\n"
        header += "=" * 40 + "\n\n"

        # 截断过长内容
        body = markdown[:MAX_MESSAGE_LENGTH - len(header)]
        if len(markdown) > MAX_MESSAGE_LENGTH - len(header):
            body += "\n\n... (内容已截断，完整报告请访问 Dashboard)"

        content = header + body

        return FormattedMessage(
            channelType=self.channelType,
            content=content,
            metadata={
                "title": title,
                "reportType": reportType,
                "reportId": report.get("reportId", ""),
            },
        )

    async def _sendImpl(self, message: FormattedMessage, recipient: Dict[str, Any]) -> DeliveryResult:
        """发送消息到 ServerFan。

        Args:
            message: 格式化后的消息
            recipient: 接收者信息（可包含 token 覆盖默认配置）

        Returns:
            DeliveryResult: 推送结果
        """
        token = recipient.get("token", self._token)
        if not token:
            return DeliveryResult(
                success=False,
                channelType=self.channelType,
                errorMessage="ServerFan Token 未配置，请设置 SERVERFAN_TOKEN 环境变量",
            )

        source = recipient.get("source", "Loop Engineering")
        color = recipient.get("color", "#3693ff")

        payload = {
            "message": message.content,
            "source": source,
            "color": color,
        }

        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }

        try:
            async with httpx.AsyncClient(timeout=SERVERFAN_TIMEOUT) as client:
                response = await client.post(
                    f"{SERVERFAN_API_BASE}{SERVERFAN_INFO_ENDPOINT}",
                    json=payload,
                    headers=headers,
                )

                if response.status_code in (200, 201):
                    logger.info(
                        "serverfan_send_ok",
                        title=message.metadata.get("title"),
                        reportId=message.metadata.get("reportId"),
                    )
                    return DeliveryResult(
                        success=True,
                        channelType=self.channelType,
                        recipientId=token[:8] + "...",
                        sentAt=datetime.now(timezone.utc).isoformat(),
                        responsePayload=response.json() if response.text else None,
                    )
                else:
                    errorBody = response.text
                    logger.error(
                        "serverfan_send_failed",
                        statusCode=response.status_code,
                        error=errorBody,
                    )
                    return DeliveryResult(
                        success=False,
                        channelType=self.channelType,
                        errorMessage=f"HTTP {response.status_code}: {errorBody}",
                        responsePayload={"statusCode": response.status_code, "body": errorBody},
                    )

        except httpx.TimeoutException:
            logger.error("serverfan_timeout")
            return DeliveryResult(
                success=False,
                channelType=self.channelType,
                errorMessage="请求超时",
            )
        except Exception as e:
            logger.error("serverfan_error", error=str(e))
            return DeliveryResult(
                success=False,
                channelType=self.channelType,
                errorMessage=str(e),
            )


# =============================================================================
# 便捷函数
# =============================================================================
async def sendServerFanMessage(
    token: str,
    message: str,
    source: str = "Loop Engineering",
    color: str = "#3693ff",
) -> DeliveryResult:
    """便捷函数：直接发送 ServerFan 消息。

    Args:
        token: ServerFan User Token
        message: 消息内容
        source: 消息来源
        color: 消息颜色（十六进制）

    Returns:
        DeliveryResult: 推送结果
    """
    adapter = ServerFanAdapter()
    formatted = FormattedMessage(
        channelType="serverfan",
        content=message,
        metadata={"source": source, "color": color},
    )
    return await adapter._sendImpl(formatted, {"token": token, "source": source, "color": color})
