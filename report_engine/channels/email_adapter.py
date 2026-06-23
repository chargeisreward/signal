"""
Layer 4 报告引擎 — Email 渠道适配器。

职责：
  - 将 Markdown 报告转为 HTML 邮件
  - 通过 SMTP 发送邮件
  - 支持附件（PDF/Markdown 原文）

格式化规则：
  - Markdown → 完整 HTML 文档（含内联 CSS）
  - 邮件主题：报告标题
  - 邮件正文：HTML 格式
  - 附件：可选 Markdown 原文
"""

import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formatdate
from typing import Any, Dict, List

import structlog

from report_engine.channels.channel_base import (
    ChannelAdapter,
    DeliveryResult,
    FormattedMessage,
)

logger = structlog.get_logger(__name__)


class EmailAdapter(ChannelAdapter):
    """Email 渠道适配器。"""

    @property
    def channelType(self) -> str:
        """返回渠道类型标识。"""
        return "email"

    async def _formatImpl(
        self, report: Dict[str, Any], reportContext: Dict[str, Any]
    ) -> FormattedMessage:
        """
        格式化报告为 HTML 邮件。

        Args:
            report: 报告对象
            reportContext: 报告上下文

        Returns:
            FormattedMessage: content 为 HTML 字符串
        """
        markdown = report.get("markdown", "")
        title = report.get("title", "AI 产业分析报告")
        reportId = report.get("reportId", "")

        # 1. Markdown → HTML
        htmlBody = self._markdownToHtml(markdown)

        # 2. 包装完整 HTML 邮件
        fullHtml = self._wrapEmailHtml(title, htmlBody, reportId)

        logger.info(
            "email_format_ok",
            reportId=reportId,
            htmlLength=len(fullHtml),
        )

        return FormattedMessage(
            channelType=self.channelType,
            content=fullHtml,
            segments=[fullHtml],
            metadata={
                "reportId": reportId,
                "title": title,
                "subject": title,
                "format": "html",
                "markdownRaw": markdown,  # 保留原文用于附件
            },
        )

    async def _sendImpl(
        self, message: FormattedMessage, recipient: Dict[str, Any]
    ) -> DeliveryResult:
        """
        通过 SMTP 发送邮件。

        Args:
            message: 格式化后的消息
            recipient: 接收者信息（email 必填）

        Returns:
            DeliveryResult: 推送结果
        """
        toEmail = recipient.get("email") or recipient.get("recipientId")
        if not toEmail:
            return DeliveryResult(
                success=False,
                channelType=self.channelType,
                errorMessage="缺少收件人 email",
            )

        # 获取 SMTP 配置
        smtpConfig = self._getSmtpConfig()
        if not smtpConfig["host"]:
            return DeliveryResult(
                success=False,
                channelType=self.channelType,
                recipientId=toEmail,
                errorMessage="未配置 SMTP 服务器（SMTP_HOST 环境变量或 config.options.smtpHost）",
            )

        subject = message.metadata.get("subject", "AI 产业分析报告")
        htmlContent = message.content
        markdownRaw = message.metadata.get("markdownRaw", "")

        try:
            # 构建邮件
            msg = self._buildEmail(
                fromEmail=smtpConfig["fromEmail"],
                toEmail=toEmail,
                subject=subject,
                htmlContent=htmlContent,
                markdownRaw=markdownRaw,
                reportId=message.metadata.get("reportId", ""),
            )

            # 发送
            with smtplib.SMTP(smtpConfig["host"], smtpConfig["port"]) as server:
                if smtpConfig["useTls"]:
                    server.starttls()
                if smtpConfig["username"] and smtpConfig["password"]:
                    server.login(smtpConfig["username"], smtpConfig["password"])
                server.sendmail(smtpConfig["fromEmail"], [toEmail], msg.as_string())

            logger.info(
                "email_send_ok",
                toEmail=toEmail,
                subject=subject,
            )
            return DeliveryResult(
                success=True,
                channelType=self.channelType,
                recipientId=toEmail,
                messageId=message.metadata.get("reportId", ""),
                responsePayload={"subject": subject, "to": toEmail},
            )
        except Exception as e:
            logger.warning(
                "email_send_failed",
                toEmail=toEmail,
                error=str(e),
            )
            return DeliveryResult(
                success=False,
                channelType=self.channelType,
                recipientId=toEmail,
                errorMessage=str(e),
            )

    # =========================================================================
    # 内部辅助方法
    # =========================================================================
    def _markdownToHtml(self, markdown: str) -> str:
        """
        将 Markdown 转换为 HTML（邮件正文）。

        Args:
            markdown: 原始 Markdown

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

            if stripped.startswith("```"):
                if inCodeBlock:
                    htmlLines.append("</code></pre>")
                    inCodeBlock = False
                else:
                    self._flushTable(tableRows, htmlLines)
                    htmlLines.append('<pre style="background:#f6f8fa;padding:12px;overflow-x:auto;"><code>')
                    inCodeBlock = True
                continue

            if inCodeBlock:
                htmlLines.append(self._escapeHtml(line))
                continue

            if stripped.startswith("|") and stripped.endswith("|"):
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

            if stripped.startswith("### "):
                heading = stripped[4:].strip()
                htmlLines.append(f"<h3>{self._escapeHtml(heading)}</h3>")
            elif stripped.startswith("## "):
                heading = stripped[3:].strip()
                htmlLines.append(f"<h2>{self._escapeHtml(heading)}</h2>")
            elif stripped.startswith("# "):
                continue
            elif stripped.startswith("- ") or stripped.startswith("* "):
                item = self._inlineFormat(stripped[2:].strip())
                htmlLines.append(f"<ul><li>{item}</li></ul>")
            elif stripped:
                htmlLines.append(f"<p>{self._inlineFormat(stripped)}</p>")

        if inTable:
            self._flushTable(tableRows, htmlLines)

        return "\n".join(htmlLines)

    def _inlineFormat(self, text: str) -> str:
        """处理行内格式。"""
        import re

        text = self._escapeHtml(text)
        text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
        text = re.sub(r"`(.+?)`", r"<code>\1</code>", text)
        text = re.sub(r"\[(.+?)\]\((.+?)\)", r'<a href="\2">\1</a>', text)
        return text

    def _escapeHtml(self, text: str) -> str:
        """转义 HTML 特殊字符。"""
        return (
            text.replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;")
            .replace("'", "&#39;")
        )

    def _flushTable(self, tableRows: List[List[str]], htmlLines: List[str]) -> None:
        """将表格行转为 HTML 表格。"""
        if not tableRows:
            return
        htmlLines.append('<table border="1" cellpadding="6" cellspacing="0" style="border-collapse:collapse;width:100%;">')
        for idx, row in enumerate(tableRows):
            tag = "th" if idx == 0 else "td"
            cells = "".join(f"<{tag}>{self._escapeHtml(c)}</{tag}>" for c in row)
            htmlLines.append(f"<tr>{cells}</tr>")
        htmlLines.append("</table>")
        tableRows.clear()

    def _wrapEmailHtml(self, title: str, body: str, reportId: str) -> str:
        """包装完整 HTML 邮件。"""
        return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{self._escapeHtml(title)}</title>
<style>
body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; line-height: 1.6; color: #333; max-width: 680px; margin: 0 auto; padding: 20px; }}
h1 {{ color: #1a73e8; }}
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

    def _buildEmail(
        self,
        fromEmail: str,
        toEmail: str,
        subject: str,
        htmlContent: str,
        markdownRaw: str,
        reportId: str,
    ) -> MIMEMultipart:
        """
        构建 MIME 邮件（含 HTML 正文 + Markdown 附件）。

        Args:
            fromEmail: 发件人
            toEmail: 收件人
            subject: 主题
            htmlContent: HTML 正文
            markdownRaw: Markdown 原文（用于附件）
            reportId: 报告 ID

        Returns:
            MIMEMultipart: MIME 邮件对象
        """
        msg = MIMEMultipart("alternative")
        msg["From"] = fromEmail
        msg["To"] = toEmail
        msg["Subject"] = subject
        msg["Date"] = formatdate(localtime=True)

        # 纯文本备选
        textPart = MIMEText(markdownRaw, "plain", "utf-8")
        msg.attach(textPart)

        # HTML 正文
        htmlPart = MIMEText(htmlContent, "html", "utf-8")
        msg.attach(htmlPart)

        return msg

    def _getSmtpConfig(self) -> Dict[str, Any]:
        """
        获取 SMTP 配置。

        Returns:
            Dict: SMTP 配置字典
        """
        import os

        return {
            "host": (
                (self.config.options.get("smtpHost") if self.config and self.config.options else None)
                or os.environ.get("SMTP_HOST", "")
            ),
            "port": int(
                (self.config.options.get("smtpPort") if self.config and self.config.options else None)
                or os.environ.get("SMTP_PORT", "587")
            ),
            "username": (
                (self.config.credentials.get("username") if self.config and self.config.credentials else None)
                or os.environ.get("SMTP_USERNAME", "")
            ),
            "password": (
                (self.config.credentials.get("password") if self.config and self.config.credentials else None)
                or os.environ.get("SMTP_PASSWORD", "")
            ),
            "fromEmail": (
                (self.config.options.get("fromEmail") if self.config and self.config.options else None)
                or os.environ.get("SMTP_FROM_EMAIL", "noreply@loopeng.ai")
            ),
            "useTls": (
                (self.config.options.get("useTls") if self.config and self.config.options else None)
                if (self.config and self.config.options and "useTls" in self.config.options)
                else os.environ.get("SMTP_USE_TLS", "true").lower() == "true"
            ),
        }
