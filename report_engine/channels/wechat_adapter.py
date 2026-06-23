"""
Layer 4 报告引擎 — 微信公众号渠道适配器。

职责：
  - 将 Markdown 报告转为微信公众号 HTML 格式
  - 生成摘要（前 120 字）与正文分离
  - 通过微信公众号 API 推送（草稿箱/模板消息）

格式化规则：
  - Markdown 标题 → HTML <h2>/<h3>
  - Markdown 加粗 → HTML <strong>
  - Markdown 列表 → HTML <ul><li>
  - Markdown 表格 → HTML <table>
  - 代码块 → HTML <pre><code>
  - 摘要：取首段或前 120 字
"""

from typing import Any, Dict, List

import structlog

from report_engine.channels.channel_base import (
    ChannelAdapter,
    DeliveryResult,
    FormattedMessage,
)

logger = structlog.get_logger(__name__)


# 微信摘要最大长度
WECHAT_SUMMARY_MAX_LENGTH = 120


class WeChatAdapter(ChannelAdapter):
    """微信公众号渠道适配器。"""

    @property
    def channelType(self) -> str:
        """返回渠道类型标识。"""
        return "wechat"

    async def _formatImpl(
        self, report: Dict[str, Any], reportContext: Dict[str, Any]
    ) -> FormattedMessage:
        """
        格式化报告为微信公众号 HTML 消息。

        Args:
            report: 报告对象
            reportContext: 报告上下文

        Returns:
            FormattedMessage: content 为 HTML 字符串，metadata 含 summary
        """
        markdown = report.get("markdown", "")
        title = report.get("title", "AI 产业分析报告")
        reportId = report.get("reportId", "")

        # 1. Markdown → HTML
        htmlBody = self._markdownToHtml(markdown)

        # 2. 生成摘要
        summary = self._extractSummary(markdown)

        # 3. 组装完整 HTML
        fullHtml = self._wrapHtml(title, htmlBody, reportId)

        logger.info(
            "wechat_format_ok",
            reportId=reportId,
            htmlLength=len(fullHtml),
            summaryLength=len(summary),
        )

        return FormattedMessage(
            channelType=self.channelType,
            content=fullHtml,
            segments=[fullHtml],
            metadata={
                "reportId": reportId,
                "title": title,
                "summary": summary,
                "format": "html",
                "htmlLength": len(fullHtml),
            },
        )

    async def _sendImpl(
        self, message: FormattedMessage, recipient: Dict[str, Any]
    ) -> DeliveryResult:
        """
        通过微信公众号 API 推送。

        Args:
            message: 格式化后的消息
            recipient: 接收者信息（openId/appId/secret）

        Returns:
            DeliveryResult: 推送结果
        """
        openId = recipient.get("openId") or recipient.get("recipientId")
        if not openId:
            return DeliveryResult(
                success=False,
                channelType=self.channelType,
                errorMessage="缺少 openId",
            )

        # 获取 access_token
        accessToken = await self._getAccessToken()
        if not accessToken:
            return DeliveryResult(
                success=False,
                channelType=self.channelType,
                recipientId=openId,
                errorMessage="无法获取微信 access_token（未配置 appId/appSecret）",
            )

        # 发送模板消息（摘要 + 链接到完整报告）
        try:
            response = await self._sendTemplateMessage(
                accessToken=accessToken,
                openId=openId,
                title=message.metadata.get("title", ""),
                summary=message.metadata.get("summary", ""),
                reportId=message.metadata.get("reportId", ""),
            )

            if response.get("errcode", 0) == 0:
                messageId = response.get("msgid", "")
                logger.info(
                    "wechat_send_ok",
                    openId=openId,
                    messageId=messageId,
                )
                return DeliveryResult(
                    success=True,
                    channelType=self.channelType,
                    recipientId=openId,
                    messageId=str(messageId),
                    responsePayload=response,
                )

            errorMessage = f"errcode={response.get('errcode')}, errmsg={response.get('errmsg')}"
            logger.warning(
                "wechat_send_failed",
                openId=openId,
                error=errorMessage,
            )
            return DeliveryResult(
                success=False,
                channelType=self.channelType,
                recipientId=openId,
                errorMessage=errorMessage,
                responsePayload=response,
            )
        except Exception as e:
            return DeliveryResult(
                success=False,
                channelType=self.channelType,
                recipientId=openId,
                errorMessage=str(e),
            )

    # =========================================================================
    # 内部辅助方法
    # =========================================================================
    def _markdownToHtml(self, markdown: str) -> str:
        """
        将 Markdown 转换为微信公众号 HTML。

        Args:
            markdown: 原始 Markdown 文本

        Returns:
            str: HTML 字符串
        """
        lines = markdown.split("\n")
        htmlLines: List[str] = []
        inCodeBlock = False
        inTable = False
        tableRows: List[List[str]] = []

        for line in lines:
            stripped = line.strip()

            # 代码块
            if stripped.startswith("```"):
                if inCodeBlock:
                    htmlLines.append("</code></pre>")
                    inCodeBlock = False
                else:
                    self._flushTable(tableRows, htmlLines)
                    htmlLines.append('<pre><code style="background:#f6f8fa;padding:12px;">')
                    inCodeBlock = True
                continue

            if inCodeBlock:
                htmlLines.append(self._escapeHtml(line))
                continue

            # 表格
            if stripped.startswith("|") and stripped.endswith("|"):
                # 跳过分隔行 |---|---|
                if stripped.replace("|", "").replace("-", "").replace(":", "").strip() == "":
                    continue
                cells = [c.strip() for c in stripped.strip("|").split("|")]
                tableRows.append(cells)
                inTable = True
                continue
            else:
                if inTable:
                    self._flushTable(tableRows, htmlLines)
                    inTable = False

            # 标题
            if stripped.startswith("### "):
                heading = stripped[4:].strip()
                htmlLines.append(f"<h3>{self._escapeHtml(heading)}</h3>")
            elif stripped.startswith("## "):
                heading = stripped[3:].strip()
                htmlLines.append(f"<h2>{self._escapeHtml(heading)}</h2>")
            elif stripped.startswith("# "):
                # 一级标题跳过（已用 title）
                continue
            elif stripped.startswith("- ") or stripped.startswith("* "):
                item = stripped[2:].strip()
                # 处理加粗
                item = self._inlineFormat(item)
                htmlLines.append(f"<ul><li>{item}</li></ul>")
            elif stripped:
                formatted = self._inlineFormat(stripped)
                htmlLines.append(f"<p>{formatted}</p>")
            # 空行跳过

        if inTable:
            self._flushTable(tableRows, htmlLines)

        return "\n".join(htmlLines)

    def _inlineFormat(self, text: str) -> str:
        """
        处理行内格式（加粗/代码/链接）。

        Args:
            text: 原始文本

        Returns:
            str: HTML 文本
        """
        import re

        # 转义 HTML
        text = self._escapeHtml(text)

        # 加粗 **text** → <strong>text</strong>
        text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
        # 行内代码 `text` → <code>text</code>
        text = re.sub(r"`(.+?)`", r"<code>\1</code>", text)
        # 链接 [text](url) → <a href="url">text</a>
        text = re.sub(r"\[(.+?)\]\((.+?)\)", r'<a href="\2">\1</a>', text)

        return text

    def _escapeHtml(self, text: str) -> str:
        """
        转义 HTML 特殊字符。

        Args:
            text: 原始文本

        Returns:
            str: 转义后的文本
        """
        return (
            text.replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;")
            .replace("'", "&#39;")
        )

    def _flushTable(self, tableRows: List[List[str]], htmlLines: List[str]) -> None:
        """
        将缓冲的表格行转为 HTML 表格并输出。

        Args:
            tableRows: 表格行缓冲
            htmlLines: 输出行列表
        """
        if not tableRows:
            return

        htmlLines.append('<table border="1" cellpadding="6" cellspacing="0" style="border-collapse:collapse;">')
        for idx, row in enumerate(tableRows):
            tag = "th" if idx == 0 else "td"
            cells = "".join(f"<{tag}>{self._escapeHtml(c)}</{tag}>" for c in row)
            htmlLines.append(f"<tr>{cells}</tr>")
        htmlLines.append("</table>")
        tableRows.clear()

    def _extractSummary(self, markdown: str) -> str:
        """
        从 Markdown 提取摘要（前 120 字）。

        Args:
            markdown: 原始 Markdown

        Returns:
            str: 摘要文本
        """
        # 找第一个非空非标题段落
        paragraphs = markdown.split("\n\n")
        for para in paragraphs:
            stripped = para.strip()
            if not stripped:
                continue
            if stripped.startswith("#"):
                continue
            if stripped.startswith("|"):
                continue
            if stripped.startswith("```"):
                continue
            # 去除 Markdown 标记
            import re
            plainText = re.sub(r"[*_`#\[\]()]|!\[.*?\]\(.*?\)", "", stripped)
            plainText = re.sub(r"\[(.+?)\]\(.*?\)", r"\1", plainText)
            plainText = plainText.strip()
            if plainText:
                return plainText[:WECHAT_SUMMARY_MAX_LENGTH] + ("..." if len(plainText) > WECHAT_SUMMARY_MAX_LENGTH else "")

        return "AI 产业分析报告"

    def _wrapHtml(self, title: str, body: str, reportId: str) -> str:
        """
        包装完整 HTML 文档。

        Args:
            title: 标题
            body: 正文 HTML
            reportId: 报告 ID

        Returns:
            str: 完整 HTML
        """
        return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{self._escapeHtml(title)}</title>
<style>
body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; line-height: 1.6; color: #333; max-width: 680px; margin: 0 auto; padding: 20px; }}
h2 {{ color: #1a73e8; border-bottom: 2px solid #e8eaed; padding-bottom: 8px; }}
h3 {{ color: #202124; }}
table {{ width: 100%; margin: 16px 0; }}
th {{ background: #f1f3f4; }}
pre {{ overflow-x: auto; }}
.footer {{ margin-top: 32px; padding-top: 16px; border-top: 1px solid #e8eaed; font-size: 12px; color: #9aa0a6; }}
</style>
</head>
<body>
<h1>{self._escapeHtml(title)}</h1>
{body}
<div class="footer">reportId: {self._escapeHtml(reportId)}</div>
</body>
</html>"""

    async def _getAccessToken(self) -> str:
        """
        获取微信 access_token。

        Returns:
            str: access_token（未配置返回空字符串）
        """
        import os

        appId = (
            (self.config.credentials.get("appId") if self.config and self.config.credentials else None)
            or os.environ.get("WECHAT_APP_ID", "")
        )
        appSecret = (
            (self.config.credentials.get("appSecret") if self.config and self.config.credentials else None)
            or os.environ.get("WECHAT_APP_SECRET", "")
        )

        if not appId or not appSecret:
            return ""

        try:
            import aiohttp

            url = f"https://api.weixin.qq.com/cgi-bin/token?grant_type=client_credential&appid={appId}&secret={appSecret}"
            async with aiohttp.ClientSession() as session:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    data = await resp.json()
                    return data.get("access_token", "")
        except Exception as e:
            logger.warning("wechat_get_token_failed", error=str(e))
            return ""

    async def _sendTemplateMessage(
        self, accessToken: str, openId: str, title: str, summary: str, reportId: str
    ) -> Dict[str, Any]:
        """
        发送微信模板消息。

        Args:
            accessToken: 微信 access_token
            openId: 用户 openId
            title: 报告标题
            summary: 报告摘要
            reportId: 报告 ID

        Returns:
            Dict: API 响应
        """
        import aiohttp

        url = f"https://api.weixin.qq.com/cgi-bin/message/template/send?access_token={accessToken}"
        payload = {
            "touser": openId,
            "template_id": self._getOption("templateId", ""),
            "data": {
                "title": {"value": title, "color": "#1a73e8"},
                "summary": {"value": summary, "color": "#333333"},
                "reportId": {"value": reportId, "color": "#9aa0a6"},
            },
        }

        async with aiohttp.ClientSession() as session:
            async with session.post(url, json=payload, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                return await resp.json()

    def _getOption(self, key: str, defaultValue: Any) -> Any:
        """从 config.options 获取配置项。"""
        if self.config and self.config.options:
            return self.config.options.get(key, defaultValue)
        return defaultValue
