"""
Layer 4 报告引擎 — Telegram 渠道适配器。

职责：
  - 将 Markdown 报告格式化为 Telegram MarkdownV2 消息
  - 按 4096 字符限制分段，添加分段标识（1/N, 2/N...）
  - 通过 HTTP API 发送到 Telegram Bot

格式化规则：
  - 转义 MarkdownV2 特殊字符：_ * [ ] ( ) ~ ` > # + - = | { } . !
  - Markdown 表格转为等宽文本（```代码块```）
  - 保留章节标题（## → 加粗）
  - 超长内容按段落边界切分，每段 ≤ 4096 字符

发送方式：
  - 调用 Telegram Bot API: POST https://api.telegram.org/bot{token}/sendMessage
  - 支持多个 chatId（批量发送）
  - 失败时返回 errorMessage
"""

from typing import Any, Dict, List

import structlog

from report_engine.channels.channel_base import (
    ChannelAdapter,
    DeliveryResult,
    FormattedMessage,
)

logger = structlog.get_logger(__name__)


# Telegram 消息长度上限（MarkdownV2 模式）
TELEGRAM_MAX_LENGTH = 4096
# 预留分段标识空间（如 " (1/3)"）
SEGMENT_TAG_RESERVE = 32


class TelegramAdapter(ChannelAdapter):
    """Telegram 渠道适配器。"""

    @property
    def channelType(self) -> str:
        """返回渠道类型标识。"""
        return "telegram"

    async def _formatImpl(
        self, report: Dict[str, Any], reportContext: Dict[str, Any]
    ) -> FormattedMessage:
        """
        格式化报告为 Telegram MarkdownV2 消息。

        Args:
            report: 报告对象（含 markdown/title/reportId）
            reportContext: 报告上下文

        Returns:
            FormattedMessage: 含 segments（分段列表）的消息
        """
        markdown = report.get("markdown", "")
        title = report.get("title", "AI 产业分析报告")
        reportId = report.get("reportId", "")

        # 1. 转换为 Telegram MarkdownV2 格式
        converted = self._convertToMarkdownV2(markdown, title, reportId)

        # 2. 按段落边界分段
        segments = self._splitIntoSegments(converted, TELEGRAM_MAX_LENGTH - SEGMENT_TAG_RESERVE)

        # 3. 添加分段标识
        totalSegments = len(segments)
        if totalSegments > 1:
            taggedSegments = []
            for idx, seg in enumerate(segments, start=1):
                taggedSegments.append(f"{seg}\n\n_{idx}/{totalSegments}_")
            segments = taggedSegments

        logger.info(
            "telegram_format_ok",
            reportId=reportId,
            totalLength=len(converted),
            segmentsCount=totalSegments,
        )

        return FormattedMessage(
            channelType=self.channelType,
            content=segments[0] if segments else "",
            segments=segments,
            metadata={
                "reportId": reportId,
                "title": title,
                "totalSegments": totalSegments,
                "format": "markdown_v2",
            },
        )

    async def _sendImpl(
        self, message: FormattedMessage, recipient: Dict[str, Any]
    ) -> DeliveryResult:
        """
        通过 Telegram Bot API 发送消息。

        Args:
            message: 格式化后的消息（含 segments）
            recipient: 接收者信息（chatId 必填）

        Returns:
            DeliveryResult: 推送结果
        """
        chatId = recipient.get("chatId") or recipient.get("recipientId")
        if not chatId:
            return DeliveryResult(
                success=False,
                channelType=self.channelType,
                errorMessage="缺少 chatId",
            )

        # 从配置获取 Bot Token
        token = self._getBotToken()
        if not token:
            return DeliveryResult(
                success=False,
                channelType=self.channelType,
                recipientId=str(chatId),
                errorMessage="未配置 Telegram Bot Token（TELEGRAM_BOT_TOKEN 环境变量或 config.credentials.token）",
            )

        # 发送所有分段
        segments = message.segments or [message.content]
        sentMessageIds: List[str] = []
        lastError = None

        for idx, seg in enumerate(segments, start=1):
            try:
                response = await self._callTelegramApi(
                    token=token,
                    chatId=chatId,
                    text=seg,
                )
                if response.get("ok"):
                    result = response.get("result", {})
                    messageId = result.get("message_id")
                    if messageId:
                        sentMessageIds.append(str(messageId))
                else:
                    lastError = response.get("description", "Telegram API 返回错误")
                    logger.warning(
                        "telegram_send_segment_failed",
                        chatId=chatId,
                        segmentIdx=idx,
                        error=lastError,
                    )
            except Exception as e:
                lastError = str(e)
                logger.warning(
                    "telegram_send_segment_exception",
                    chatId=chatId,
                    segmentIdx=idx,
                    error=lastError,
                )

        success = len(sentMessageIds) > 0
        return DeliveryResult(
            success=success,
            channelType=self.channelType,
            recipientId=str(chatId),
            messageId=",".join(sentMessageIds) if sentMessageIds else None,
            errorMessage=lastError if not success else None,
            responsePayload={"sentMessageIds": sentMessageIds, "totalSegments": len(segments)},
        )

    # =========================================================================
    # 内部辅助方法
    # =========================================================================
    def _convertToMarkdownV2(self, markdown: str, title: str, reportId: str) -> str:
        """
        将标准 Markdown 转换为 Telegram MarkdownV2 格式。

        Args:
            markdown: 原始 Markdown 文本
            title: 报告标题
            reportId: 报告 ID

        Returns:
            str: MarkdownV2 格式文本
        """
        lines = markdown.split("\n")
        convertedLines: List[str] = []

        # 添加标题头
        convertedLines.append(f"*{self._escapeMarkdownV2(title)}*")
        convertedLines.append("")

        inCodeBlock = False
        inTable = False
        tableBuffer: List[str] = []

        for line in lines:
            stripped = line.strip()

            # 处理代码块
            if stripped.startswith("```"):
                if inCodeBlock:
                    convertedLines.append("```")
                    inCodeBlock = False
                else:
                    self._flushTable(tableBuffer, convertedLines)
                    convertedLines.append("```")
                    inCodeBlock = True
                continue

            if inCodeBlock:
                convertedLines.append(line)
                continue

            # 处理表格
            if stripped.startswith("|") and stripped.endswith("|"):
                tableBuffer.append(line)
                inTable = True
                continue
            else:
                if inTable:
                    self._flushTable(tableBuffer, convertedLines)
                    inTable = False

            # 处理章节标题
            if stripped.startswith("## "):
                heading = stripped[3:].strip()
                convertedLines.append(f"*{self._escapeMarkdownV2(heading)}*")
                convertedLines.append("")
            elif stripped.startswith("# "):
                # 跳过一级标题（已用 title 替代）
                continue
            elif stripped.startswith("- ") or stripped.startswith("* "):
                # 列表项
                item = stripped[2:].strip()
                convertedLines.append(f"• {self._escapeMarkdownV2(item)}")
            elif stripped:
                convertedLines.append(self._escapeMarkdownV2(stripped))
            else:
                convertedLines.append("")

        # 刷新剩余表格
        if inTable:
            self._flushTable(tableBuffer, convertedLines)

        # 添加报告元数据
        convertedLines.append("")
        convertedLines.append(f"_reportId: {self._escapeMarkdownV2(reportId)}_")

        return "\n".join(convertedLines)

    def _escapeMarkdownV2(self, text: str) -> str:
        """
        转义 MarkdownV2 特殊字符。

        Args:
            text: 原始文本

        Returns:
            str: 转义后的文本
        """
        specialChars = ["_", "*", "[", "]", "(", ")", "~", "`", ">", "#", "+", "-", "=", "|", "{", "}", ".", "!"]
        escaped = text
        for char in specialChars:
            escaped = escaped.replace(char, f"\\{char}")
        return escaped

    def _flushTable(self, tableBuffer: List[str], convertedLines: List[str]) -> None:
        """
        将缓冲的表格行转为代码块并输出。

        Args:
            tableBuffer: 表格行缓冲
            convertedLines: 输出行列表
        """
        if not tableBuffer:
            return
        convertedLines.append("```")
        for row in tableBuffer:
            convertedLines.append(row)
        convertedLines.append("```")
        convertedLines.append("")
        tableBuffer.clear()

    def _splitIntoSegments(self, text: str, maxLength: int) -> List[str]:
        """
        按段落边界将长文本切分为多个段。

        Args:
            text: 待切分文本
            maxLength: 每段最大长度

        Returns:
            List[str]: 段列表
        """
        if len(text) <= maxLength:
            return [text]

        segments: List[str] = []
        paragraphs = text.split("\n\n")
        currentSegment = ""

        for para in paragraphs:
            # 如果单段超过最大长度，按行切分
            if len(para) > maxLength:
                if currentSegment:
                    segments.append(currentSegment)
                    currentSegment = ""
                # 按行切分超长段落
                lines = para.split("\n")
                for line in lines:
                    if len(currentSegment) + len(line) + 1 > maxLength:
                        if currentSegment:
                            segments.append(currentSegment)
                        currentSegment = line
                    else:
                        currentSegment = (currentSegment + "\n" + line) if currentSegment else line
                continue

            if len(currentSegment) + len(para) + 2 > maxLength:
                if currentSegment:
                    segments.append(currentSegment)
                currentSegment = para
            else:
                currentSegment = (currentSegment + "\n\n" + para) if currentSegment else para

        if currentSegment:
            segments.append(currentSegment)

        return segments

    def _getBotToken(self) -> str:
        """
        获取 Telegram Bot Token。

        Returns:
            str: Bot Token（未配置返回空字符串）
        """
        # 优先从 config.credentials 获取
        if self.config and self.config.credentials:
            token = self.config.credentials.get("token") or self.config.credentials.get("botToken")
            if token:
                return token
        # 从环境变量获取
        import os
        return os.environ.get("TELEGRAM_BOT_TOKEN", "")

    async def _callTelegramApi(self, token: str, chatId: str, text: str) -> Dict[str, Any]:
        """
        调用 Telegram Bot API sendMessage。

        Args:
            token: Bot Token
            chatId: 目标 chat ID
            text: 消息文本

        Returns:
            Dict: API 响应
        """
        import aiohttp

        url = f"https://api.telegram.org/bot{token}/sendMessage"
        payload = {
            "chat_id": chatId,
            "text": text,
            "parse_mode": "MarkdownV2",
            "disable_web_page_preview": True,
        }

        async with aiohttp.ClientSession() as session:
            async with session.post(url, json=payload, timeout=aiohttp.ClientTimeout(total=30)) as resp:
                return await resp.json()
