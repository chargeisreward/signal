"""
Layer 4 报告引擎 — 渠道适配器模块。

职责：
  - 定义渠道适配器统一接口（format + send）
  - 管理 6 个渠道适配器（Telegram/微信/飞书/Webhook/Email/Dashboard）
  - 提供适配器注册表与工厂方法

渠道适配器接口：
    class ChannelAdapter:
        async def format(self, report, reportContext) -> FormattedMessage
        async def send(self, message, recipient) -> DeliveryResult

使用示例：
    from report_engine.channels import getAdapter

    adapter = getAdapter("telegram")
    message = await adapter.format(report, context)
    result = await adapter.send(message, {"chatId": "123456"})
"""

from report_engine.channels.channel_base import (
    ChannelAdapter,
    FormattedMessage,
    DeliveryResult,
    ChannelConfig,
)
from report_engine.channels.telegram_adapter import TelegramAdapter
from report_engine.channels.wechat_adapter import WeChatAdapter
from report_engine.channels.feishu_adapter import FeishuAdapter
from report_engine.channels.webhook_adapter import WebhookAdapter
from report_engine.channels.email_adapter import EmailAdapter
from report_engine.channels.dashboard_adapter import DashboardAdapter
from report_engine.channels.serverfan_adapter import ServerFanAdapter

# =============================================================================
# 适配器注册表
# =============================================================================
_ADAPTERS = {
    "telegram": TelegramAdapter,
    "wechat": WeChatAdapter,
    "feishu": FeishuAdapter,
    "webhook": WebhookAdapter,
    "email": EmailAdapter,
    "dashboard": DashboardAdapter,
    "serverfan": ServerFanAdapter,
}


def getAdapter(channelType: str, config: ChannelConfig = None) -> ChannelAdapter:
    """
    获取渠道适配器实例。

    Args:
        channelType: 渠道类型（telegram/wechat/feishu/webhook/email/dashboard）
        config: 渠道配置

    Returns:
        ChannelAdapter: 适配器实例

    Raises:
        ValueError: 不支持的渠道类型
    """
    adapterClass = _ADAPTERS.get(channelType)
    if adapterClass is None:
        raise ValueError(
            f"不支持的渠道类型: {channelType}，支持: {list(_ADAPTERS.keys())}"
        )
    return adapterClass(config)


def listChannels() -> list:
    """列出所有支持的渠道类型。"""
    return list(_ADAPTERS.keys())
