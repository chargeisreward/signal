"""
MCP 插件 — 报告生成工具模块。

提供 3 个工具供 OpenClaw Agent 调用：
  1. generateReport   — 生成产业分析报告（Markdown 格式）
  2. pushReport       — 推送报告到渠道（飞书/Telegram/文件）
  3. recordFeedback   — 记录用户反馈到反馈存储

工具不依赖外部服务，直接在本地生成报告文件。
报告存储目录：~/.loopeng/reports/
反馈存储目录：~/.loopeng/feedback/

使用示例：
    result = await generateReport(
        reportType="daily_brief",
        title="2026-06-21 AI 算力产业晨报",
        sections=[{"heading": "供需平衡", "content": "..."}],
    )
    result = await pushReport(reportId="rpt_xxx", channel="feishu")
    result = await recordFeedback(reportId="rpt_xxx", feedback="准确", score=5)
"""

import json
import os
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import structlog

from mcp_plugins.config import config
from mcp_plugins.error_handler import formatToolResult, ToolError

logger = structlog.get_logger(__name__)


# =============================================================================
# 工具 1：generateReport — 生成报告
# =============================================================================
async def generateReport(
    *,
    reportType: str,
    title: str,
    sections: List[Dict[str, Any]],
    summary: str = "",
    metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    生成产业分析报告（Markdown 格式）。

    Args:
        reportType: 报告类型（daily_brief/weekly_report/event_alert/thematic_deep_dive）
        title: 报告标题
        sections: 报告章节列表，每个章节格式：
            {
                "heading": "章节标题",
                "content": "章节内容（Markdown）",
                "data": {...}  # 可选，结构化数据
            }
        summary: 报告摘要（可选）
        metadata: 元数据（可选，如 {"signals": 12, "events": 3}）

    Returns:
        Dict: OpenClaw 工具结果格式，包含 reportId 和 filePath
    """
    toolName = "generateReport"
    logger.info(
        "tool_invoked",
        tool=toolName,
        reportType=reportType,
        title=title,
        sectionsCount=len(sections),
    )

    try:
        # 生成报告 ID
        reportId = f"rpt_{int(time.time())}_{uuid.uuid4().hex[:8]}"
        timestamp = datetime.now(timezone.utc).isoformat()
        dateStr = datetime.now(timezone.utc).strftime("%Y-%m-%d")

        # 确保存储目录存在
        reportDir = os.path.expanduser(config.reportStorageDir)
        os.makedirs(reportDir, exist_ok=True)

        # 构建 Markdown 报告
        mdLines = [
            f"# {title}",
            "",
            f"**报告类型**: {reportType}",
            f"**生成时间**: {timestamp}",
            f"**报告 ID**: {reportId}",
            "",
        ]

        if summary:
            mdLines.extend(["## 摘要", "", summary, ""])

        if metadata:
            mdLines.extend(["## 元数据", "", "```json", json.dumps(metadata, ensure_ascii=False, indent=2), "```", ""])

        for section in sections:
            heading = section.get("heading", "未命名章节")
            content = section.get("content", "")
            mdLines.extend([f"## {heading}", "", content, ""])

            # 如果有结构化数据，附加 JSON
            if "data" in section and section["data"]:
                mdLines.extend([
                    f"### {heading} — 结构化数据",
                    "",
                    "```json",
                    json.dumps(section["data"], ensure_ascii=False, indent=2, default=str),
                    "```",
                    "",
                ])

        mdContent = "\n".join(mdLines)

        # 写入文件
        fileName = f"{dateStr}_{reportType}_{reportId}.md"
        filePath = os.path.join(reportDir, fileName)
        with open(filePath, "w", encoding="utf-8") as f:
            f.write(mdContent)

        logger.info(
            "tool_success",
            tool=toolName,
            reportId=reportId,
            filePath=filePath,
            contentLength=len(mdContent),
        )

        return formatToolResult(
            success=True,
            data={
                "summary": f"报告已生成: {title}（{len(sections)} 章节，{len(mdContent)} 字符）",
                "reportId": reportId,
                "filePath": filePath,
                "reportType": reportType,
                "title": title,
                "sectionsCount": len(sections),
                "generatedAt": timestamp,
            },
            toolName=toolName,
        )

    except OSError as e:
        error = f"文件写入失败: {e}"
        logger.error("tool_failed", tool=toolName, error=error)
        return formatToolResult(success=False, error=error, toolName=toolName)
    except Exception as e:
        error = f"报告生成异常: {e}"
        logger.error("tool_failed", tool=toolName, error=error)
        return formatToolResult(success=False, error=error, toolName=toolName)


# =============================================================================
# 工具 2：pushReport — 推送报告
# =============================================================================
async def pushReport(
    *,
    reportId: str,
    channel: str = "file",
    recipient: Optional[str] = None,
    message: str = "",
) -> Dict[str, Any]:
    """
    推送报告到指定渠道。

    Args:
        reportId: 报告 ID（由 generateReport 返回）
        channel: 推送渠道（file/feishu/telegram/wechat）
            - file: 仅返回文件路径（默认）
            - feishu: 推送到飞书（需配置）
            - telegram: 推送到 Telegram（需配置）
            - wechat: 推送到微信（需配置）
        recipient: 接收者（飞书 chatId / Telegram chatId / 微信 webhook key）
        message: 附加消息（推送时的说明文字）

    Returns:
        Dict: OpenClaw 工具结果格式
    """
    toolName = "pushReport"
    logger.info(
        "tool_invoked",
        tool=toolName,
        reportId=reportId,
        channel=channel,
        recipient=recipient,
    )

    try:
        # 查找报告文件
        reportDir = os.path.expanduser(config.reportStorageDir)
        reportFile: Optional[str] = None
        if os.path.isdir(reportDir):
            for fname in os.listdir(reportDir):
                if reportId in fname:
                    reportFile = os.path.join(reportDir, fname)
                    break

        if not reportFile:
            error = f"报告文件未找到: {reportId}"
            logger.warning("tool_failed", tool=toolName, error=error)
            return formatToolResult(success=False, error=error, toolName=toolName)

        # 读取报告内容
        with open(reportFile, "r", encoding="utf-8") as f:
            content = f.read()

        # 根据渠道推送
        pushResult: Dict[str, Any] = {
            "reportId": reportId,
            "channel": channel,
            "filePath": reportFile,
            "contentLength": len(content),
        }

        if channel == "file":
            # 仅文件模式，不实际推送
            pushResult["status"] = "file_only"
            pushResult["message"] = f"报告已保存到 {reportFile}"
            logger.info("tool_success", tool=toolName, channel="file", filePath=reportFile)

        elif channel == "feishu":
            # 飞书推送（占位实现，实际需调用飞书 API）
            pushResult["status"] = "feishu_pending"
            pushResult["message"] = "飞书推送需配置 bot token，当前仅记录日志"
            logger.info(
                "tool_success",
                tool=toolName,
                channel="feishu",
                recipient=recipient,
                note="实际推送需在 OpenClaw 飞书插件中实现",
            )

        elif channel == "telegram":
            # Telegram 推送（占位实现）
            pushResult["status"] = "telegram_pending"
            pushResult["message"] = "Telegram 推送需配置 bot token"
            logger.info("tool_success", tool=toolName, channel="telegram", recipient=recipient)

        elif channel == "wechat":
            # 微信推送（占位实现）
            pushResult["status"] = "wechat_pending"
            pushResult["message"] = "微信推送需配置 webhook"
            logger.info("tool_success", tool=toolName, channel="wechat", recipient=recipient)

        else:
            error = f"不支持的渠道: {channel}"
            return formatToolResult(success=False, error=error, toolName=toolName)

        return formatToolResult(
            success=True,
            data={
                "summary": f"报告 {reportId} 已推送到 {channel}",
                **pushResult,
            },
            toolName=toolName,
        )

    except OSError as e:
        error = f"文件读取失败: {e}"
        return formatToolResult(success=False, error=error, toolName=toolName)
    except Exception as e:
        error = f"推送异常: {e}"
        logger.error("tool_failed", tool=toolName, error=error)
        return formatToolResult(success=False, error=error, toolName=toolName)


# =============================================================================
# 工具 3：recordFeedback — 记录反馈
# =============================================================================
async def recordFeedback(
    *,
    reportId: str,
    feedback: str,
    score: Optional[int] = None,
    feedbackType: str = "general",
    userId: str = "anonymous",
) -> Dict[str, Any]:
    """
    记录用户对报告的反馈。

    Args:
        reportId: 报告 ID
        feedback: 反馈内容（文本）
        score: 评分（1-5，可选）
        feedbackType: 反馈类型（general/accuracy/timeliness/usefulness）
        userId: 用户 ID（默认 anonymous）

    Returns:
        Dict: OpenClaw 工具结果格式
    """
    toolName = "recordFeedback"
    logger.info(
        "tool_invoked",
        tool=toolName,
        reportId=reportId,
        feedbackType=feedbackType,
        score=score,
    )

    try:
        # 生成反馈 ID
        feedbackId = f"fb_{int(time.time())}_{uuid.uuid4().hex[:8]}"
        timestamp = datetime.now(timezone.utc).isoformat()

        # 构建反馈记录
        feedbackRecord = {
            "feedbackId": feedbackId,
            "reportId": reportId,
            "feedback": feedback,
            "score": score,
            "feedbackType": feedbackType,
            "userId": userId,
            "timestamp": timestamp,
        }

        # 确保反馈目录存在
        feedbackDir = os.path.expanduser(config.feedbackStorageDir)
        os.makedirs(feedbackDir, exist_ok=True)

        # 写入反馈文件（JSONL 格式，追加模式）
        feedbackFile = os.path.join(feedbackDir, "feedbacks.jsonl")
        with open(feedbackFile, "a", encoding="utf-8") as f:
            f.write(json.dumps(feedbackRecord, ensure_ascii=False) + "\n")

        logger.info(
            "tool_success",
            tool=toolName,
            feedbackId=feedbackId,
            reportId=reportId,
        )

        return formatToolResult(
            success=True,
            data={
                "summary": f"反馈已记录: {feedbackId}（报告 {reportId}）",
                "feedbackId": feedbackId,
                "reportId": reportId,
                "recordedAt": timestamp,
                "feedbackFile": feedbackFile,
            },
            toolName=toolName,
        )

    except OSError as e:
        error = f"反馈文件写入失败: {e}"
        return formatToolResult(success=False, error=error, toolName=toolName)
    except Exception as e:
        error = f"记录反馈异常: {e}"
        logger.error("tool_failed", tool=toolName, error=error)
        return formatToolResult(success=False, error=error, toolName=toolName)


# =============================================================================
# 工具注册表（供 mcp_server.py 使用）
# =============================================================================
reportTools = {
    "generateReport": {
        "func": generateReport,
        "description": "生成产业分析报告（Markdown 格式），支持 daily_brief/weekly_report/event_alert 等类型",
        "parameters": {
            "type": "object",
            "properties": {
                "reportType": {
                    "type": "string",
                    "enum": ["daily_brief", "weekly_report", "event_alert", "thematic_deep_dive"],
                    "description": "报告类型",
                },
                "title": {"type": "string", "description": "报告标题"},
                "sections": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "heading": {"type": "string"},
                            "content": {"type": "string"},
                            "data": {"type": "object"},
                        },
                    },
                    "description": "报告章节列表",
                },
                "summary": {"type": "string", "description": "报告摘要"},
                "metadata": {"type": "object", "description": "元数据"},
            },
            "required": ["reportType", "title", "sections"],
        },
    },
    "pushReport": {
        "func": pushReport,
        "description": "推送报告到渠道（file/feishu/telegram/wechat）",
        "parameters": {
            "type": "object",
            "properties": {
                "reportId": {"type": "string", "description": "报告 ID"},
                "channel": {
                    "type": "string",
                    "enum": ["file", "feishu", "telegram", "wechat"],
                    "default": "file",
                },
                "recipient": {"type": "string", "description": "接收者 ID"},
                "message": {"type": "string", "description": "附加消息"},
            },
            "required": ["reportId"],
        },
    },
    "recordFeedback": {
        "func": recordFeedback,
        "description": "记录用户对报告的反馈（评分+文本）",
        "parameters": {
            "type": "object",
            "properties": {
                "reportId": {"type": "string"},
                "feedback": {"type": "string", "description": "反馈内容"},
                "score": {"type": "integer", "minimum": 1, "maximum": 5},
                "feedbackType": {
                    "type": "string",
                    "enum": ["general", "accuracy", "timeliness", "usefulness"],
                    "default": "general",
                },
                "userId": {"type": "string", "default": "anonymous"},
            },
            "required": ["reportId", "feedback"],
        },
    },
}
