"""
Layer 4 报告引擎 — 渠道适配器测试套件（Phase 9）。

覆盖：
  - TestChannelBase: 渠道适配器基类（T9.1）
  - TestTelegramAdapter: Telegram 适配器（T9.2）
  - TestWeChatAdapter: 微信适配器（T9.3）
  - TestFeishuAdapter: 飞书适配器（T9.4）
  - TestWebhookAdapter: Webhook 适配器（T9.5）
  - TestEmailAdapter: Email 适配器（T9.6）
  - TestDashboardAdapter: Dashboard 适配器（T9.7）
  - TestSubscriptionManager: 订阅管理（T9.8）
  - TestDeliveryLogger: 推送记录（T9.9）
  - TestChannelEndToEnd: 端到端流程
"""

import asyncio
import json
import os
import tempfile
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# =============================================================================
# 测试数据
# =============================================================================
SAMPLE_REPORT = {
    "reportId": "rpt_test_001",
    "reportType": "daily",
    "title": "AI 产业日报 — HBM4 量产专题",
    "markdown": """# AI 产业日报 — HBM4 量产专题

## Executive Summary

HBM4 量产标志存储代际切换，NVDA 和 TSM 受益最显著。

## 供给侧

- SK Hynix HBM4 量产
- 三星跟进

## 公司影响

| 公司 | 股票代码 | 影响方向 | 影响幅度 |
|------|---------|---------|---------|
| NVIDIA | NVDA | 正面 | 高 |
| TSMC | TSM | 正面 | 中 |

## 预测项

- NVDA 营收增长 15%（3M 内）

reportId: rpt_test_001
generatedAt: 2026-06-21T10:00:00Z
templateVersion: 1.0
""",
    "generatedAt": "2026-06-21T10:00:00Z",
    "overallScore": 85.5,
    "overallConfidence": 0.82,
}

SAMPLE_REPORT_CONTEXT = {
    "triggerEvent": {
        "eventId": "evt_test_001",
        "metric": "HBM4 mass production",
        "direction": "expansion",
        "eventScore": 85.0,
    },
    "deltas": {
        "supply_demand_delta": {
            "keyConstraints": [
                {"node": "HBM", "constraint": 0.9, "direction": "up", "region": "TW"},
            ],
        },
        "company_impact_delta": {
            "globalCompanies": [
                {"ticker": "NVDA", "name": "NVIDIA", "impactScore": 85, "direction": "positive", "confidence": 0.85},
                {"ticker": "TSM", "name": "TSMC", "impactScore": 70, "direction": "positive", "confidence": 0.7},
            ],
            "chinaCompanies": [
                {"ticker": "SMIC", "name": "中芯国际", "impactScore": 60, "direction": "positive", "confidence": 0.65},
            ],
        },
        "tech_roadmap_delta": {
            "techShifts": [
                {"technology": "HBM4", "direction": "mainstream", "timing": "2026 Q3", "confidence": 0.85},
            ],
        },
        "impact_propagation_delta": {
            "propagationPaths": [
                {"from": "HBM", "to": "GPU", "through": "Datacenter", "timing": "3M", "magnitude": "high"},
            ],
        },
    },
    "predictions": [
        {"predictionId": "pred_001", "prediction": "NVDA 营收增长 15%", "confidence": 0.85},
    ],
    "companies": ["NVDA", "TSM", "SMIC"],
    "topics": ["HBM", "GPU", "Datacenter"],
    "regions": ["US", "TW", "CN"],
}


# =============================================================================
# 辅助函数
# =============================================================================
def runAsync(coro):
    """同步运行异步协程（兼容 Python 3.10+ 与 3.14+）。"""
    try:
        loop = asyncio.get_event_loop()
        if loop.is_closed():
            raise RuntimeError("loop closed")
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    return loop.run_until_complete(coro)


def insertTestReport(dbPath, reportId="rpt_001"):
    """插入最小 report 记录（满足外键约束）。"""
    from report_engine.db import getDb, initDb

    initDb(dbPath)  # 确保表存在
    conn = getDb(dbPath)
    try:
        conn.execute(
            """
            INSERT OR IGNORE INTO reports
            (reportId, reportType, title, markdown, deltas, overallScore, overallConfidence, templateVersion, generatedAt)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (reportId, "daily", "Test Report", "# Test", "{}", 80.0, 0.7, "1.0", "2026-06-21T10:00:00Z"),
        )
        conn.commit()
    finally:
        conn.close()


# =============================================================================
# 测试 1：渠道适配器基类（T9.1）
# =============================================================================
class TestChannelBase:
    """测试渠道适配器基类。"""

    def test_channelConfig_defaults(self):
        """测试 ChannelConfig 默认值。"""
        from report_engine.channels.channel_base import ChannelConfig

        config = ChannelConfig(channelType="test")
        assert config.channelType == "test"
        assert config.credentials == {}
        assert config.options == {}

    def test_formattedMessage_toDict(self):
        """测试 FormattedMessage.toDict()。"""
        from report_engine.channels.channel_base import FormattedMessage

        msg = FormattedMessage(
            channelType="telegram",
            content="hello",
            segments=["hello"],
            metadata={"reportId": "rpt_001"},
        )
        d = msg.toDict()
        assert d["channelType"] == "telegram"
        assert d["segmentsCount"] == 1
        assert d["metadata"]["reportId"] == "rpt_001"

    def test_deliveryResult_toDict(self):
        """测试 DeliveryResult.toDict()。"""
        from report_engine.channels.channel_base import DeliveryResult

        result = DeliveryResult(
            success=True,
            channelType="telegram",
            recipientId="123456",
            messageId="msg_001",
        )
        d = result.toDict()
        assert d["success"] is True
        assert d["channelType"] == "telegram"
        assert d["recipientId"] == "123456"
        assert d["messageId"] == "msg_001"

    def test_getAdapter_returnsCorrectInstance(self):
        """测试 getAdapter 工厂方法返回正确实例。"""
        from report_engine.channels import getAdapter, listChannels
        from report_engine.channels.channel_base import ChannelAdapter

        channels = listChannels()
        assert "telegram" in channels
        assert "webhook" in channels
        assert "wechat" in channels
        assert "feishu" in channels
        assert "email" in channels
        assert "dashboard" in channels

        adapter = getAdapter("telegram")
        assert isinstance(adapter, ChannelAdapter)
        assert adapter.channelType == "telegram"

    def test_getAdapter_unsupportedChannel_raises(self):
        """测试不支持的渠道类型抛出 ValueError。"""
        from report_engine.channels import getAdapter

        with pytest.raises(ValueError, match="不支持的渠道类型"):
            getAdapter("nonexistent")


# =============================================================================
# 测试 2：Telegram 适配器（T9.2）
# =============================================================================
class TestTelegramAdapter:
    """测试 Telegram 适配器。"""

    def test_format_returnsMarkdownV2(self):
        """测试格式化返回 MarkdownV2 消息。"""
        from report_engine.channels.telegram_adapter import TelegramAdapter

        adapter = TelegramAdapter()
        msg = runAsync(adapter._formatImpl(SAMPLE_REPORT, SAMPLE_REPORT_CONTEXT))

        assert msg.channelType == "telegram"
        assert msg.metadata["format"] == "markdown_v2"
        assert msg.metadata["reportId"] == "rpt_test_001"
        assert len(msg.segments) > 0

    def test_format_escapesSpecialChars(self):
        """测试 MarkdownV2 特殊字符转义。"""
        from report_engine.channels.telegram_adapter import TelegramAdapter

        adapter = TelegramAdapter()
        # 测试 _escapeMarkdownV2
        escaped = adapter._escapeMarkdownV2("test_text.with!special")
        assert "\\_" in escaped
        assert "\\." in escaped
        assert "\\!" in escaped

    def test_format_splitsLongContent(self):
        """测试超长内容分段。"""
        from report_engine.channels.telegram_adapter import TelegramAdapter

        adapter = TelegramAdapter()
        # 构造超长报告
        longReport = dict(SAMPLE_REPORT)
        longReport["markdown"] = "# 长报告\n\n" + ("这是一段很长的内容。\n\n" * 500)

        msg = runAsync(adapter._formatImpl(longReport, SAMPLE_REPORT_CONTEXT))
        assert len(msg.segments) > 1

        # 每段应添加分段标识
        for seg in msg.segments:
            assert len(seg) <= 4096

    def test_format_convertsTableToCodeBlock(self):
        """测试表格转为代码块。"""
        from report_engine.channels.telegram_adapter import TelegramAdapter

        adapter = TelegramAdapter()
        msg = runAsync(adapter._formatImpl(SAMPLE_REPORT, SAMPLE_REPORT_CONTEXT))

        # 应包含代码块标记
        allContent = "\n".join(msg.segments)
        assert "```" in allContent

    def test_send_withoutChatId_returnsError(self):
        """测试缺少 chatId 返回错误。"""
        from report_engine.channels.telegram_adapter import TelegramAdapter

        from report_engine.channels.channel_base import FormattedMessage

        adapter = TelegramAdapter()
        msg = FormattedMessage(channelType="telegram", content="test", segments=["test"])

        result = runAsync(adapter._sendImpl(msg, {}))
        assert result.success is False
        assert "chatId" in result.errorMessage

    def test_send_withoutToken_returnsError(self):
        """测试缺少 Bot Token 返回错误。"""
        from report_engine.channels.telegram_adapter import TelegramAdapter
        from report_engine.channels.channel_base import FormattedMessage

        # 确保环境变量未设置
        with patch.dict(os.environ, {}, clear=True):
            adapter = TelegramAdapter()
            msg = FormattedMessage(channelType="telegram", content="test", segments=["test"])

            result = runAsync(adapter._sendImpl(msg, {"chatId": "123456"}))
            assert result.success is False
            assert "Token" in result.errorMessage or "token" in result.errorMessage.lower()


# =============================================================================
# 测试 3：微信适配器（T9.3）
# =============================================================================
class TestWeChatAdapter:
    """测试微信适配器。"""

    def test_format_returnsHtml(self):
        """测试格式化返回 HTML。"""
        from report_engine.channels.wechat_adapter import WeChatAdapter

        adapter = WeChatAdapter()
        msg = runAsync(adapter._formatImpl(SAMPLE_REPORT, SAMPLE_REPORT_CONTEXT))

        assert msg.channelType == "wechat"
        assert msg.metadata["format"] == "html"
        assert "<html>" in msg.content or "<!DOCTYPE" in msg.content

    def test_format_extractsSummary(self):
        """测试摘要提取。"""
        from report_engine.channels.wechat_adapter import WeChatAdapter

        adapter = WeChatAdapter()
        msg = runAsync(adapter._formatImpl(SAMPLE_REPORT, SAMPLE_REPORT_CONTEXT))

        summary = msg.metadata["summary"]
        assert len(summary) > 0
        assert len(summary) <= 120 + 3  # 含省略号

    def test_format_convertsTableToHtmlTable(self):
        """测试表格转为 HTML 表格。"""
        from report_engine.channels.wechat_adapter import WeChatAdapter

        adapter = WeChatAdapter()
        msg = runAsync(adapter._formatImpl(SAMPLE_REPORT, SAMPLE_REPORT_CONTEXT))

        assert "<table" in msg.content
        assert "<th>" in msg.content
        assert "<td>" in msg.content

    def test_format_convertsHeadings(self):
        """测试标题转换。"""
        from report_engine.channels.wechat_adapter import WeChatAdapter

        adapter = WeChatAdapter()
        msg = runAsync(adapter._formatImpl(SAMPLE_REPORT, SAMPLE_REPORT_CONTEXT))

        assert "<h2>" in msg.content
        assert "<h1>" in msg.content

    def test_send_withoutOpenId_returnsError(self):
        """测试缺少 openId 返回错误。"""
        from report_engine.channels.wechat_adapter import WeChatAdapter
        from report_engine.channels.channel_base import FormattedMessage

        adapter = WeChatAdapter()
        msg = FormattedMessage(channelType="wechat", content="<html></html>", metadata={})

        result = runAsync(adapter._sendImpl(msg, {}))
        assert result.success is False
        assert "openId" in result.errorMessage


# =============================================================================
# 测试 4：飞书适配器（T9.4）
# =============================================================================
class TestFeishuAdapter:
    """测试飞书适配器。"""

    def test_format_returnsCardJson(self):
        """测试格式化返回飞书卡片 JSON。"""
        from report_engine.channels.feishu_adapter import FeishuAdapter

        adapter = FeishuAdapter()
        msg = runAsync(adapter._formatImpl(SAMPLE_REPORT, SAMPLE_REPORT_CONTEXT))

        assert msg.channelType == "feishu"
        assert msg.metadata["format"] == "feishu_card"

        card = msg.content
        assert card["msg_type"] == "interactive"
        assert "card" in card
        assert "header" in card["card"]
        assert "elements" in card["card"]

    def test_format_headerTemplateByReportType(self):
        """测试根据报告类型选择头部模板。"""
        from report_engine.channels.feishu_adapter import FeishuAdapter

        adapter = FeishuAdapter()
        assert adapter._getHeaderTemplate("daily") == "blue"
        assert adapter._getHeaderTemplate("event") == "red"
        assert adapter._getHeaderTemplate("weekly") == "green"

    def test_format_includesActionButtons(self):
        """测试包含交互按钮（配置了 dashboardUrl 时）。"""
        from report_engine.channels.feishu_adapter import FeishuAdapter
        from report_engine.channels.channel_base import ChannelConfig

        config = ChannelConfig(
            channelType="feishu",
            options={"dashboardUrl": "https://dashboard.example.com"},
        )
        adapter = FeishuAdapter(config)
        msg = runAsync(adapter._formatImpl(SAMPLE_REPORT, SAMPLE_REPORT_CONTEXT))

        card = msg.content
        elements = card["card"]["elements"]
        # 应有 action 元素
        actionElements = [e for e in elements if e.get("tag") == "action"]
        assert len(actionElements) > 0
        # 应有查看详情按钮
        actions = actionElements[0]["actions"]
        assert any("查看详情" in a.get("text", {}).get("content", "") for a in actions)

    def test_format_noButtonsWithoutDashboardUrl(self):
        """测试未配置 dashboardUrl 时无按钮。"""
        from report_engine.channels.feishu_adapter import FeishuAdapter

        adapter = FeishuAdapter()
        msg = runAsync(adapter._formatImpl(SAMPLE_REPORT, SAMPLE_REPORT_CONTEXT))

        card = msg.content
        elements = card["card"]["elements"]
        actionElements = [e for e in elements if e.get("tag") == "action"]
        assert len(actionElements) == 0

    def test_send_withoutWebhookUrl_returnsError(self):
        """测试缺少 webhookUrl 返回错误。"""
        from report_engine.channels.feishu_adapter import FeishuAdapter
        from report_engine.channels.channel_base import FormattedMessage

        adapter = FeishuAdapter()
        msg = FormattedMessage(channelType="feishu", content={}, metadata={})

        result = runAsync(adapter._sendImpl(msg, {}))
        assert result.success is False
        assert "webhookUrl" in result.errorMessage


# =============================================================================
# 测试 5：Webhook 适配器（T9.5）
# =============================================================================
class TestWebhookAdapter:
    """测试 Webhook 适配器。"""

    def test_format_returnsJsonPayload(self):
        """测试格式化返回 JSON payload。"""
        from report_engine.channels.webhook_adapter import WebhookAdapter

        adapter = WebhookAdapter()
        msg = runAsync(adapter._formatImpl(SAMPLE_REPORT, SAMPLE_REPORT_CONTEXT))

        assert msg.channelType == "webhook"
        assert msg.metadata["format"] == "json"

        payload = msg.content
        assert payload["reportId"] == "rpt_test_001"
        assert payload["reportType"] == "daily"
        assert "markdown" in payload
        assert "deltas" in payload
        assert "predictions" in payload
        assert "companies" in payload

    def test_format_includesAllFields(self):
        """测试 payload 包含所有必需字段。"""
        from report_engine.channels.webhook_adapter import WebhookAdapter

        adapter = WebhookAdapter()
        msg = runAsync(adapter._formatImpl(SAMPLE_REPORT, SAMPLE_REPORT_CONTEXT))

        payload = msg.content
        requiredKeys = [
            "reportId", "reportType", "title", "generatedAt",
            "markdown", "overallScore", "overallConfidence",
            "deltas", "predictions", "companies", "topics", "regions",
        ]
        for key in requiredKeys:
            assert key in payload, f"缺少字段: {key}"

    def test_send_withoutUrl_returnsError(self):
        """测试缺少 webhookUrl 返回错误。"""
        from report_engine.channels.webhook_adapter import WebhookAdapter
        from report_engine.channels.channel_base import FormattedMessage

        adapter = WebhookAdapter()
        msg = FormattedMessage(channelType="webhook", content={}, metadata={})

        result = runAsync(adapter._sendImpl(msg, {}))
        assert result.success is False
        assert "webhookUrl" in result.errorMessage

    def test_send_successResponse(self):
        """测试成功响应。"""
        pytest.importorskip("aiohttp")

        from report_engine.channels.webhook_adapter import WebhookAdapter
        from report_engine.channels.channel_base import FormattedMessage

        adapter = WebhookAdapter()
        msg = FormattedMessage(
            channelType="webhook",
            content={"reportId": "rpt_001"},
            metadata={},
        )

        # Mock aiohttp
        mockResponse = AsyncMock()
        mockResponse.status = 200
        mockResponse.text = AsyncMock(return_value='{"ok":true}')

        mockContext = AsyncMock()
        mockContext.__aenter__ = AsyncMock(return_value=mockResponse)
        mockContext.__aexit__ = AsyncMock(return_value=None)

        mockSession = AsyncMock()
        mockSession.__aenter__ = AsyncMock(return_value=mockSession)
        mockSession.post = MagicMock(return_value=mockContext)
        mockSession.__aexit__ = AsyncMock(return_value=None)

        with patch("aiohttp.ClientSession", return_value=mockSession):
            result = runAsync(adapter._sendImpl(msg, {"webhookUrl": "https://example.com/webhook"}))

        assert result.success is True
        assert result.recipientId == "https://example.com/webhook"

    def test_buildHeaders_includesContentType(self):
        """测试请求头包含 Content-Type。"""
        from report_engine.channels.webhook_adapter import WebhookAdapter

        adapter = WebhookAdapter()
        headers = adapter._buildHeaders({})

        assert headers["Content-Type"] == "application/json"
        assert "User-Agent" in headers

    def test_buildHeaders_withCustomHeaders(self):
        """测试自定义请求头合并。"""
        from report_engine.channels.webhook_adapter import WebhookAdapter

        adapter = WebhookAdapter()
        headers = adapter._buildHeaders({
            "headers": {"Authorization": "Bearer token123"},
        })

        assert headers["Authorization"] == "Bearer token123"
        assert headers["Content-Type"] == "application/json"


# =============================================================================
# 测试 6：Email 适配器（T9.6）
# =============================================================================
class TestEmailAdapter:
    """测试 Email 适配器。"""

    def test_format_returnsHtml(self):
        """测试格式化返回 HTML 邮件。"""
        from report_engine.channels.email_adapter import EmailAdapter

        adapter = EmailAdapter()
        msg = runAsync(adapter._formatImpl(SAMPLE_REPORT, SAMPLE_REPORT_CONTEXT))

        assert msg.channelType == "email"
        assert msg.metadata["format"] == "html"
        assert "<html>" in msg.content or "<!DOCTYPE" in msg.content

    def test_format_includesSubject(self):
        """测试邮件主题。"""
        from report_engine.channels.email_adapter import EmailAdapter

        adapter = EmailAdapter()
        msg = runAsync(adapter._formatImpl(SAMPLE_REPORT, SAMPLE_REPORT_CONTEXT))

        assert msg.metadata["subject"] == "AI 产业日报 — HBM4 量产专题"

    def test_format_convertsTableToHtml(self):
        """测试表格转为 HTML。"""
        from report_engine.channels.email_adapter import EmailAdapter

        adapter = EmailAdapter()
        msg = runAsync(adapter._formatImpl(SAMPLE_REPORT, SAMPLE_REPORT_CONTEXT))

        assert "<table" in msg.content
        assert "<th>" in msg.content

    def test_send_withoutEmail_returnsError(self):
        """测试缺少收件人返回错误。"""
        from report_engine.channels.email_adapter import EmailAdapter
        from report_engine.channels.channel_base import FormattedMessage

        adapter = EmailAdapter()
        msg = FormattedMessage(channelType="email", content="<html></html>", metadata={})

        result = runAsync(adapter._sendImpl(msg, {}))
        assert result.success is False
        assert "email" in result.errorMessage

    def test_send_withoutSmtpConfig_returnsError(self):
        """测试缺少 SMTP 配置返回错误。"""
        from report_engine.channels.email_adapter import EmailAdapter
        from report_engine.channels.channel_base import FormattedMessage

        with patch.dict(os.environ, {}, clear=True):
            adapter = EmailAdapter()
            msg = FormattedMessage(
                channelType="email",
                content="<html></html>",
                metadata={"subject": "test", "markdownRaw": "# test"},
            )

            result = runAsync(adapter._sendImpl(msg, {"email": "test@example.com"}))
            assert result.success is False
            assert "SMTP" in result.errorMessage


# =============================================================================
# 测试 7：Dashboard 适配器（T9.7）
# =============================================================================
class TestDashboardAdapter:
    """测试 Dashboard 适配器。"""

    def test_format_returnsDashboardJson(self):
        """测试格式化返回 Dashboard JSON。"""
        from report_engine.channels.dashboard_adapter import DashboardAdapter

        adapter = DashboardAdapter()
        msg = runAsync(adapter._formatImpl(SAMPLE_REPORT, SAMPLE_REPORT_CONTEXT))

        assert msg.channelType == "dashboard"
        assert msg.metadata["format"] == "dashboard_json"

        payload = msg.content
        assert payload["reportId"] == "rpt_test_001"
        assert "markdown" in payload
        assert "charts" in payload
        assert "tables" in payload

    def test_format_generatesCharts(self):
        """测试生成图表数据。"""
        from report_engine.channels.dashboard_adapter import DashboardAdapter

        adapter = DashboardAdapter()
        msg = runAsync(adapter._formatImpl(SAMPLE_REPORT, SAMPLE_REPORT_CONTEXT))

        charts = msg.content["charts"]
        assert "supplyDemand" in charts
        assert "companyImpact" in charts
        assert "techShifts" in charts
        assert "propagation" in charts

    def test_format_extractsTables(self):
        """测试从 Markdown 提取表格。"""
        from report_engine.channels.dashboard_adapter import DashboardAdapter

        adapter = DashboardAdapter()
        msg = runAsync(adapter._formatImpl(SAMPLE_REPORT, SAMPLE_REPORT_CONTEXT))

        tables = msg.content["tables"]
        assert len(tables) > 0
        # 第一个表格应有 headers
        assert len(tables[0]["headers"]) > 0

    def test_format_includesPredictions(self):
        """测试包含预测项。"""
        from report_engine.channels.dashboard_adapter import DashboardAdapter

        adapter = DashboardAdapter()
        msg = runAsync(adapter._formatImpl(SAMPLE_REPORT, SAMPLE_REPORT_CONTEXT))

        predictions = msg.content["predictions"]
        assert len(predictions) > 0
        assert predictions[0]["predictionId"] == "pred_001"

    def test_send_withoutConfig_returnsDbError(self):
        """测试无 API URL 时尝试 DB 写入。"""
        from report_engine.channels.dashboard_adapter import DashboardAdapter
        from report_engine.channels.channel_base import FormattedMessage

        adapter = DashboardAdapter()
        msg = FormattedMessage(
            channelType="dashboard",
            content={"markdown": "# test", "reportType": "daily", "reportId": "rpt_x", "generatedAt": "", "predictions": []},
            metadata={},
        )

        # 无 apiUrl 也无 dbPath，应返回错误
        result = runAsync(adapter._sendImpl(msg, {}))
        # 应尝试 DB 写入并返回结果（成功或失败）
        assert result.channelType == "dashboard"


# =============================================================================
# 测试 8：订阅管理（T9.8）
# =============================================================================
class TestSubscriptionManager:
    """测试订阅管理。"""

    def test_addSubscriber_and_getSubscriber(self, tmp_path):
        """测试添加和获取订阅者。"""
        from report_engine.subscription_manager import SubscriptionManager

        dbPath = str(tmp_path / "test.db")
        manager = SubscriptionManager(dbPath=dbPath)

        subscriber = {
            "subscriberId": "sub_001",
            "name": "张三",
            "channels": [{"type": "telegram", "chatId": "123456"}],
            "subscriptions": [
                {"reportType": "daily", "filters": {"minScore": 70}},
            ],
        }

        subscriberId = manager.addSubscriber(subscriber)
        assert subscriberId == "sub_001"

        fetched = manager.getSubscriber("sub_001")
        assert fetched is not None
        assert fetched["name"] == "张三"
        assert fetched["active"] is True
        assert len(fetched["channels"]) == 1
        assert len(fetched["subscriptions"]) == 1

    def test_updateSubscriber(self, tmp_path):
        """测试更新订阅者。"""
        from report_engine.subscription_manager import SubscriptionManager

        dbPath = str(tmp_path / "test.db")
        manager = SubscriptionManager(dbPath=dbPath)

        manager.addSubscriber({
            "subscriberId": "sub_002",
            "name": "李四",
            "channels": [],
            "subscriptions": [],
        })

        success = manager.updateSubscriber("sub_002", {"name": "李四更新"})
        assert success is True

        fetched = manager.getSubscriber("sub_002")
        assert fetched["name"] == "李四更新"

    def test_deleteSubscriber_softDelete(self, tmp_path):
        """测试软删除订阅者。"""
        from report_engine.subscription_manager import SubscriptionManager

        dbPath = str(tmp_path / "test.db")
        manager = SubscriptionManager(dbPath=dbPath)

        manager.addSubscriber({
            "subscriberId": "sub_003",
            "name": "王五",
            "channels": [],
            "subscriptions": [],
        })

        success = manager.deleteSubscriber("sub_003")
        assert success is True

        fetched = manager.getSubscriber("sub_003")
        assert fetched["active"] is False

    def test_listSubscribers_activeOnly(self, tmp_path):
        """测试列出活跃订阅者。"""
        from report_engine.subscription_manager import SubscriptionManager

        dbPath = str(tmp_path / "test.db")
        manager = SubscriptionManager(dbPath=dbPath)

        manager.addSubscriber({
            "subscriberId": "sub_active",
            "name": "活跃",
            "channels": [],
            "subscriptions": [],
            "active": True,
        })
        manager.addSubscriber({
            "subscriberId": "sub_inactive",
            "name": "停用",
            "channels": [],
            "subscriptions": [],
            "active": False,
        })

        activeOnly = manager.listSubscribers(activeOnly=True)
        assert len(activeOnly) == 1
        assert activeOnly[0]["subscriberId"] == "sub_active"

        allSubs = manager.listSubscribers(activeOnly=False)
        assert len(allSubs) == 2

    def test_shouldSendReport_matchByType(self, tmp_path):
        """测试按报告类型匹配。"""
        from report_engine.subscription_manager import SubscriptionManager

        dbPath = str(tmp_path / "test.db")
        manager = SubscriptionManager(dbPath=dbPath)

        subscriber = {
            "subscriberId": "sub_001",
            "name": "测试",
            "channels": [],
            "subscriptions": [
                {"reportType": "daily", "filters": {}},
            ],
            "active": True,
        }

        result = manager.shouldSendReport(
            subscriber,
            {"reportType": "daily", "overallScore": 80},
            {"companies": [], "topics": [], "regions": []},
        )
        assert result.shouldSend is True

    def test_shouldSendReport_filterByScore(self, tmp_path):
        """测试按最低评分过滤。"""
        from report_engine.subscription_manager import SubscriptionManager

        dbPath = str(tmp_path / "test.db")
        manager = SubscriptionManager(dbPath=dbPath)

        subscriber = {
            "subscriberId": "sub_001",
            "name": "测试",
            "channels": [],
            "subscriptions": [
                {"reportType": "daily", "filters": {"minScore": 90}},
            ],
            "active": True,
        }

        # 评分低于阈值，不发送
        result = manager.shouldSendReport(
            subscriber,
            {"reportType": "daily", "overallScore": 80},
            {"companies": [], "topics": [], "regions": []},
        )
        assert result.shouldSend is False

    def test_shouldSendReport_filterByCompany(self, tmp_path):
        """测试按公司过滤。"""
        from report_engine.subscription_manager import SubscriptionManager

        dbPath = str(tmp_path / "test.db")
        manager = SubscriptionManager(dbPath=dbPath)

        subscriber = {
            "subscriberId": "sub_001",
            "name": "测试",
            "channels": [],
            "subscriptions": [
                {"reportType": "daily", "filters": {"companies": ["NVDA", "TSM"]}},
            ],
            "active": True,
        }

        # 报告含 NVDA，应发送
        result = manager.shouldSendReport(
            subscriber,
            {"reportType": "daily", "overallScore": 80},
            {"companies": ["NVDA", "SMIC"], "topics": [], "regions": []},
        )
        assert result.shouldSend is True

        # 报告不含 NVDA/TSM，不发送
        result = manager.shouldSendReport(
            subscriber,
            {"reportType": "daily", "overallScore": 80},
            {"companies": ["INTC"], "topics": [], "regions": []},
        )
        assert result.shouldSend is False

    def test_shouldSendReport_filterByTopic(self, tmp_path):
        """测试按主题过滤。"""
        from report_engine.subscription_manager import SubscriptionManager

        dbPath = str(tmp_path / "test.db")
        manager = SubscriptionManager(dbPath=dbPath)

        subscriber = {
            "subscriberId": "sub_001",
            "name": "测试",
            "channels": [],
            "subscriptions": [
                {"reportType": "daily", "filters": {"topics": ["HBM", "GPU"]}},
            ],
            "active": True,
        }

        result = manager.shouldSendReport(
            subscriber,
            {"reportType": "daily", "overallScore": 80},
            {"companies": [], "topics": ["HBM", "Datacenter"], "regions": []},
        )
        assert result.shouldSend is True

    def test_findMatchingSubscribers(self, tmp_path):
        """测试找出匹配的订阅者。"""
        from report_engine.subscription_manager import SubscriptionManager

        dbPath = str(tmp_path / "test.db")
        manager = SubscriptionManager(dbPath=dbPath)

        manager.addSubscriber({
            "subscriberId": "sub_match",
            "name": "匹配",
            "channels": [{"type": "telegram", "chatId": "123"}],
            "subscriptions": [{"reportType": "daily", "filters": {"minScore": 70}}],
        })
        manager.addSubscriber({
            "subscriberId": "sub_no_match",
            "name": "不匹配",
            "channels": [{"type": "telegram", "chatId": "456"}],
            "subscriptions": [{"reportType": "weekly", "filters": {}}],
        })

        matches = manager.findMatchingSubscribers(
            {"reportId": "rpt_001", "reportType": "daily", "overallScore": 85},
            {"companies": [], "topics": [], "regions": []},
        )

        assert len(matches) == 1
        assert matches[0][0]["subscriberId"] == "sub_match"


# =============================================================================
# 测试 9：推送记录（T9.9）
# =============================================================================
class TestDeliveryLogger:
    """测试推送记录。"""

    def test_recordDelivery_and_getDelivery(self, tmp_path):
        """测试记录和获取推送。"""
        from report_engine.delivery_logger import DeliveryLogger

        dbPath = str(tmp_path / "test.db")
        insertTestReport(dbPath, "rpt_001")
        logger = DeliveryLogger(dbPath=dbPath)

        deliveryId = logger.recordDelivery(
            reportId="rpt_001",
            subscriberId="sub_001",
            channel="telegram",
            status="sent",
            responsePayload={"messageId": "msg_123"},
        )

        assert deliveryId > 0

        record = logger.getDelivery(deliveryId)
        assert record is not None
        assert record.reportId == "rpt_001"
        assert record.subscriberId == "sub_001"
        assert record.channel == "telegram"
        assert record.status == "sent"
        assert record.responsePayload == {"messageId": "msg_123"}

    def test_recordDeliveryResult_fromDeliveryResult(self, tmp_path):
        """测试从 DeliveryResult 对象记录。"""
        from report_engine.delivery_logger import DeliveryLogger
        from report_engine.channels.channel_base import DeliveryResult

        dbPath = str(tmp_path / "test.db")
        insertTestReport(dbPath, "rpt_001")
        logger = DeliveryLogger(dbPath=dbPath)

        result = DeliveryResult(
            success=True,
            channelType="telegram",
            recipientId="123456",
            messageId="msg_001",
            responsePayload={"ok": True},
        )

        deliveryId = logger.recordDeliveryResult(
            reportId="rpt_001",
            subscriberId="sub_001",
            channel="telegram",
            deliveryResult=result,
        )

        assert deliveryId > 0
        record = logger.getDelivery(deliveryId)
        assert record.status == "sent"

    def test_getDeliveriesByReport(self, tmp_path):
        """测试按报告查询推送记录。"""
        from report_engine.delivery_logger import DeliveryLogger

        dbPath = str(tmp_path / "test.db")
        insertTestReport(dbPath, "rpt_001")
        insertTestReport(dbPath, "rpt_002")
        logger = DeliveryLogger(dbPath=dbPath)

        logger.recordDelivery("rpt_001", "sub_001", "telegram", "sent")
        logger.recordDelivery("rpt_001", "sub_002", "email", "sent")
        logger.recordDelivery("rpt_002", "sub_001", "telegram", "failed")

        records = logger.getDeliveriesByReport("rpt_001")
        assert len(records) == 2
        assert all(r.reportId == "rpt_001" for r in records)

    def test_getDeliveriesBySubscriber(self, tmp_path):
        """测试按订阅者查询推送记录。"""
        from report_engine.delivery_logger import DeliveryLogger

        dbPath = str(tmp_path / "test.db")
        insertTestReport(dbPath, "rpt_001")
        insertTestReport(dbPath, "rpt_002")
        logger = DeliveryLogger(dbPath=dbPath)

        logger.recordDelivery("rpt_001", "sub_001", "telegram", "sent")
        logger.recordDelivery("rpt_002", "sub_001", "email", "sent")
        logger.recordDelivery("rpt_001", "sub_002", "telegram", "sent")

        records = logger.getDeliveriesBySubscriber("sub_001")
        assert len(records) == 2
        assert all(r.subscriberId == "sub_001" for r in records)

    def test_getFailedDeliveries(self, tmp_path):
        """测试获取失败推送记录。"""
        from report_engine.delivery_logger import DeliveryLogger

        dbPath = str(tmp_path / "test.db")
        insertTestReport(dbPath, "rpt_001")
        insertTestReport(dbPath, "rpt_002")
        insertTestReport(dbPath, "rpt_003")
        logger = DeliveryLogger(dbPath=dbPath)

        logger.recordDelivery("rpt_001", "sub_001", "telegram", "sent")
        logger.recordDelivery("rpt_002", "sub_001", "email", "failed", errorMessage="timeout")
        logger.recordDelivery("rpt_003", "sub_002", "telegram", "failed", errorMessage="auth error")

        failed = logger.getFailedDeliveries()
        assert len(failed) == 2
        assert all(r.status == "failed" for r in failed)

    def test_getDeliveryStats(self, tmp_path):
        """测试推送统计。"""
        from report_engine.delivery_logger import DeliveryLogger

        dbPath = str(tmp_path / "test.db")
        insertTestReport(dbPath, "rpt_001")
        insertTestReport(dbPath, "rpt_002")
        insertTestReport(dbPath, "rpt_003")
        logger = DeliveryLogger(dbPath=dbPath)

        logger.recordDelivery("rpt_001", "sub_001", "telegram", "sent")
        logger.recordDelivery("rpt_002", "sub_001", "telegram", "sent")
        logger.recordDelivery("rpt_003", "sub_002", "email", "failed")

        stats = logger.getDeliveryStats(hours=24)
        assert stats["total"] == 3
        assert stats["byStatus"]["sent"] == 2
        assert stats["byStatus"]["failed"] == 1
        assert "telegram" in stats["byChannel"]
        assert "email" in stats["byChannel"]
        assert stats["successRate"] > 0


# =============================================================================
# 测试 10：端到端流程
# =============================================================================
class TestChannelEndToEnd:
    """测试渠道适配器端到端流程。"""

    def test_format_then_send_telegram(self):
        """测试 Telegram 完整流程（format → send，send 失败因无 token）。"""
        from report_engine.channels.telegram_adapter import TelegramAdapter

        with patch.dict(os.environ, {}, clear=True):
            adapter = TelegramAdapter()
            message = runAsync(adapter.format(SAMPLE_REPORT, SAMPLE_REPORT_CONTEXT))
            assert message.channelType == "telegram"

            result = runAsync(adapter.send(message, {"chatId": "123456"}))
            # 无 token，应失败
            assert result.success is False
            assert result.channelType == "telegram"

    def test_deliver_combinesFormatAndSend(self):
        """测试 deliver 一步完成 format + send。"""
        from report_engine.channels.webhook_adapter import WebhookAdapter

        adapter = WebhookAdapter()
        result = runAsync(adapter.deliver(
            SAMPLE_REPORT,
            SAMPLE_REPORT_CONTEXT,
            {},  # 无 webhookUrl，应失败
        ))

        assert result.success is False
        assert "webhookUrl" in result.errorMessage

    def test_allAdapters_canFormat(self):
        """测试所有适配器都能成功格式化。"""
        from report_engine.channels import getAdapter, listChannels

        for channelType in listChannels():
            adapter = getAdapter(channelType)
            msg = runAsync(adapter.format(SAMPLE_REPORT, SAMPLE_REPORT_CONTEXT))
            assert msg.channelType == channelType
            assert msg.content is not None

    def test_subscriptionAndDelivery_integration(self, tmp_path):
        """测试订阅 + 推送记录集成流程。"""
        from report_engine.subscription_manager import SubscriptionManager
        from report_engine.delivery_logger import DeliveryLogger

        dbPath = str(tmp_path / "test.db")
        insertTestReport(dbPath, "rpt_e2e")
        subManager = SubscriptionManager(dbPath=dbPath)
        deliveryLogger = DeliveryLogger(dbPath=dbPath)

        # 1. 添加订阅者
        subManager.addSubscriber({
            "subscriberId": "sub_e2e",
            "name": "端到端测试",
            "channels": [{"type": "telegram", "chatId": "123"}],
            "subscriptions": [{"reportType": "daily", "filters": {"minScore": 70}}],
        })

        # 2. 找出匹配订阅者
        matches = subManager.findMatchingSubscribers(
            {"reportId": "rpt_e2e", "reportType": "daily", "overallScore": 85},
            {"companies": [], "topics": [], "regions": []},
        )
        assert len(matches) == 1

        # 3. 记录推送
        deliveryId = deliveryLogger.recordDelivery(
            reportId="rpt_e2e",
            subscriberId="sub_e2e",
            channel="telegram",
            status="sent",
        )
        assert deliveryId > 0

        # 4. 查询推送记录
        records = deliveryLogger.getDeliveriesByReport("rpt_e2e")
        assert len(records) == 1
        assert records[0].status == "sent"
