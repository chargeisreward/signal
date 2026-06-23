"""
Layer 4 报告引擎 — 渠道适配器基类。

定义所有渠道适配器的统一接口：
  - format(): 将 Markdown 报告转为渠道特定格式
  - send(): 发送格式化后的消息到渠道

子类需实现：
  - _formatImpl(): 渠道特定的格式化逻辑
  - _sendImpl(): 渠道特定的发送逻辑
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import structlog

logger = structlog.get_logger(__name__)


# =============================================================================
# 数据类
# =============================================================================
@dataclass
class ChannelConfig:
    """渠道配置。"""

    channelType: str  # telegram/wechat/feishu/webhook/email/dashboard
    credentials: Dict[str, Any] = field(default_factory=dict)  # API token/chatId 等
    options: Dict[str, Any] = field(default_factory=dict)  # 渠道特定选项


@dataclass
class FormattedMessage:
    """格式化后的消息。"""

    channelType: str
    content: Any  # 格式化后的内容（str/dict/list）
    segments: List[Any] = field(default_factory=list)  # 分段后的消息（如 Telegram 超长分段）
    metadata: Dict[str, Any] = field(default_factory=dict)  # 附加元数据

    def toDict(self) -> Dict[str, Any]:
        """转为字典。"""
        return {
            "channelType": self.channelType,
            "content": self.content,
            "segmentsCount": len(self.segments),
            "metadata": self.metadata,
        }


@dataclass
class DeliveryResult:
    """推送结果。"""

    success: bool
    channelType: str
    recipientId: str = ""
    messageId: Optional[str] = None
    errorMessage: Optional[str] = None
    sentAt: Optional[str] = None
    responsePayload: Optional[Dict[str, Any]] = None

    def toDict(self) -> Dict[str, Any]:
        """转为字典。"""
        return {
            "success": self.success,
            "channelType": self.channelType,
            "recipientId": self.recipientId,
            "messageId": self.messageId,
            "errorMessage": self.errorMessage,
            "sentAt": self.sentAt,
        }


# =============================================================================
# 渠道适配器抽象基类
# =============================================================================
class ChannelAdapter(ABC):
    """渠道适配器抽象基类。"""

    def __init__(self, config: Optional[ChannelConfig] = None):
        """
        初始化适配器。

        Args:
            config: 渠道配置
        """
        self.config = config or ChannelConfig(channelType=self.channelType)
        logger.info("channel_adapter_init", channelType=self.channelType)

    # =========================================================================
    # 子类必须实现的属性与方法
    # =========================================================================
    @property
    @abstractmethod
    def channelType(self) -> str:
        """渠道类型标识。"""
        pass

    @abstractmethod
    async def _formatImpl(self, report: Dict[str, Any], reportContext: Dict[str, Any]) -> FormattedMessage:
        """
        渠道特定的格式化逻辑（子类实现）。

        Args:
            report: 报告对象（含 markdown/title/reportId 等）
            reportContext: 报告上下文（含 deltas/companies/topics 等）

        Returns:
            FormattedMessage: 格式化后的消息
        """
        pass

    @abstractmethod
    async def _sendImpl(self, message: FormattedMessage, recipient: Dict[str, Any]) -> DeliveryResult:
        """
        渠道特定的发送逻辑（子类实现）。

        Args:
            message: 格式化后的消息
            recipient: 接收者信息（chatId/email/webhookUrl 等）

        Returns:
            DeliveryResult: 推送结果
        """
        pass

    # =========================================================================
    # 公开接口
    # =========================================================================
    async def format(self, report: Dict[str, Any], reportContext: Dict[str, Any]) -> FormattedMessage:
        """
        格式化报告为渠道特定格式。

        Args:
            report: 报告对象
            reportContext: 报告上下文

        Returns:
            FormattedMessage: 格式化后的消息
        """
        try:
            message = await self._formatImpl(report, reportContext)
            logger.info(
                "channel_format_ok",
                channelType=self.channelType,
                reportId=report.get("reportId"),
                segmentsCount=len(message.segments),
            )
            return message
        except Exception as e:
            logger.error(
                "channel_format_failed",
                channelType=self.channelType,
                reportId=report.get("reportId"),
                error=str(e),
            )
            raise

    async def send(self, message: FormattedMessage, recipient: Dict[str, Any]) -> DeliveryResult:
        """
        发送消息到渠道。

        Args:
            message: 格式化后的消息
            recipient: 接收者信息

        Returns:
            DeliveryResult: 推送结果
        """
        try:
            result = await self._sendImpl(message, recipient)
            logger.info(
                "channel_send_ok",
                channelType=self.channelType,
                recipientId=result.recipientId,
                success=result.success,
            )
            return result
        except Exception as e:
            logger.error(
                "channel_send_failed",
                channelType=self.channelType,
                error=str(e),
            )
            return DeliveryResult(
                success=False,
                channelType=self.channelType,
                errorMessage=str(e),
            )

    # =========================================================================
    # 便捷方法：format + send 一步完成
    # =========================================================================
    async def deliver(
        self,
        report: Dict[str, Any],
        reportContext: Dict[str, Any],
        recipient: Dict[str, Any],
    ) -> DeliveryResult:
        """
        一步完成格式化与发送。

        Args:
            report: 报告对象
            reportContext: 报告上下文
            recipient: 接收者信息

        Returns:
            DeliveryResult: 推送结果
        """
        message = await self.format(report, reportContext)
        return await self.send(message, recipient)
