"""
MCP 插件 — S3 查询工具模块。

提供 3 个工具供 OpenClaw Agent 调用：
  1. querySignals    — 查询信号列表（支持 minScore / signalType / company 等过滤）
  2. queryEvents     — 查询事件列表（支持 status / metric / minScore 过滤）
  3. queryConflicts  — 查询冲突列表（支持 resolved / conflictType / minSeverity 过滤）

工具通过 HTTP 调用 S3 Service REST API（默认 http://localhost:8001）。
返回 OpenClaw 兼容格式：{"content": [{"type": "text", "text": "..."}], "metadata": {...}}

使用示例：
    result = await querySignals(minScore=70, limit=20)
    result = await queryEvents(status="contested")
    result = await queryConflicts(resolved=False)
"""

import json
from typing import Any, Dict, Optional, Tuple

import httpx
import structlog

from mcp_plugins.config import config
from mcp_plugins.error_handler import (
    NonRetryableError,
    ToolError,
    formatToolResult,
    safeHttpCall,
)

logger = structlog.get_logger(__name__)


# =============================================================================
# HTTP 调用封装
# =============================================================================
async def _s3Get(path: str, params: Optional[Dict[str, Any]] = None) -> Tuple[int, str]:
    """
    发送 GET 请求到 S3 Service。

    Args:
        path: API 路径（如 /api/v1/signals）
        params: 查询参数

    Returns:
        Tuple[int, str]: (状态码, 响应体)
    """
    url = f"{config.s3BaseUrl}{path}"
    try:
        async with httpx.AsyncClient(timeout=config.httpTimeout) as client:
            resp = await client.get(url, params=params)
            return resp.status_code, resp.text
    except Exception as e:
        return 0, str(e)


# =============================================================================
# 工具 1：querySignals — 查询信号列表
# =============================================================================
async def querySignals(
    *,
    minScore: Optional[float] = None,
    signalType: Optional[str] = None,
    company: Optional[str] = None,
    direction: Optional[str] = None,
    region: Optional[str] = None,
    minConfidence: Optional[float] = None,
    page: int = 1,
    pageSize: int = 20,
) -> Dict[str, Any]:
    """
    查询 S3 信号列表（支持多维度过滤）。

    Args:
        minScore: 最低综合评分（0-100，关联 signal_scores 表）
        signalType: 信号类型（supply/demand/tech/pricing/policy/financial）
        company: 公司名（模糊匹配）
        direction: 方向（expansion/contraction/neutral/unclear）
        region: 区域
        minConfidence: 最低置信度（0.0-1.0）
        page: 页码
        pageSize: 每页大小（1-100）

    Returns:
        Dict: OpenClaw 工具结果格式
            {
                "content": [{"type": "text", "text": "..."}],
                "metadata": {"success": bool, "tool": "querySignals", ...}
            }

    Raises:
        ToolError: API 调用失败
    """
    toolName = "querySignals"
    logger.info(
        "tool_invoked",
        tool=toolName,
        minScore=minScore,
        signalType=signalType,
        company=company,
    )

    # 构建查询参数（仅包含非 None 值）
    params: Dict[str, Any] = {"page": page, "pageSize": pageSize}
    if minScore is not None:
        params["minScore"] = minScore
    if signalType is not None:
        params["signalType"] = signalType
    if company is not None:
        params["company"] = company
    if direction is not None:
        params["direction"] = direction
    if region is not None:
        params["region"] = region
    if minConfidence is not None:
        params["minConfidence"] = minConfidence

    try:
        statusCode, body = await safeHttpCall(
            _s3Get,
            "/api/v1/signals",
            params=params,
            toolName=toolName,
            maxRetries=config.maxRetries,
        )

        if statusCode == 200:
            data = json.loads(body)
            # 提取关键字段供 Agent 快速理解
            summary = (
                f"查询到 {data.get('total', 0)} 条信号"
                f"（当前页 {len(data.get('items', []))} 条）"
            )
            logger.info(
                "tool_success",
                tool=toolName,
                total=data.get("total", 0),
                returned=len(data.get("items", [])),
            )
            return formatToolResult(
                success=True,
                data={"summary": summary, "signals": data.get("items", []), "total": data.get("total", 0)},
                toolName=toolName,
            )
        else:
            error = f"S3 API 返回 HTTP {statusCode}"
            logger.error("tool_failed", tool=toolName, statusCode=statusCode, body=body[:200])
            return formatToolResult(success=False, error=error, toolName=toolName)

    except json.JSONDecodeError as e:
        error = f"响应 JSON 解析失败: {e}"
        logger.error("tool_failed", tool=toolName, error=error)
        return formatToolResult(success=False, error=error, toolName=toolName)
    except ToolError as e:
        logger.error("tool_failed", tool=toolName, error=str(e))
        return formatToolResult(success=False, error=str(e), toolName=toolName)


# =============================================================================
# 工具 2：queryEvents — 查询事件列表
# =============================================================================
async def queryEvents(
    *,
    status: Optional[str] = None,
    metric: Optional[str] = None,
    direction: Optional[str] = None,
    minScore: Optional[float] = None,
    page: int = 1,
    pageSize: int = 20,
) -> Dict[str, Any]:
    """
    查询 S3 事件列表（信号聚类后的事件）。

    Args:
        status: 事件状态（emerging/contested/resolved/expired）
        metric: 指标名（模糊匹配，如 "HBM 产能"）
        direction: 主导方向（expansion/contraction/neutral/mixed）
        minScore: 最低事件分数
        page: 页码
        pageSize: 每页大小

    Returns:
        Dict: OpenClaw 工具结果格式
    """
    toolName = "queryEvents"
    logger.info(
        "tool_invoked",
        tool=toolName,
        status=status,
        metric=metric,
        minScore=minScore,
    )

    params: Dict[str, Any] = {"page": page, "pageSize": pageSize}
    if status is not None:
        params["status"] = status
    if metric is not None:
        params["metric"] = metric
    if direction is not None:
        params["direction"] = direction
    if minScore is not None:
        params["minScore"] = minScore

    try:
        statusCode, body = await safeHttpCall(
            _s3Get,
            "/api/v1/events",
            params=params,
            toolName=toolName,
            maxRetries=config.maxRetries,
        )

        if statusCode == 200:
            data = json.loads(body)
            summary = (
                f"查询到 {data.get('total', 0)} 个事件"
                f"（当前页 {len(data.get('items', []))} 个）"
            )
            logger.info(
                "tool_success",
                tool=toolName,
                total=data.get("total", 0),
                returned=len(data.get("items", [])),
            )
            return formatToolResult(
                success=True,
                data={"summary": summary, "events": data.get("items", []), "total": data.get("total", 0)},
                toolName=toolName,
            )
        else:
            error = f"S3 API 返回 HTTP {statusCode}"
            logger.error("tool_failed", tool=toolName, statusCode=statusCode)
            return formatToolResult(success=False, error=error, toolName=toolName)

    except json.JSONDecodeError as e:
        error = f"响应 JSON 解析失败: {e}"
        return formatToolResult(success=False, error=error, toolName=toolName)
    except ToolError as e:
        return formatToolResult(success=False, error=str(e), toolName=toolName)


# =============================================================================
# 工具 3：queryConflicts — 查询冲突列表
# =============================================================================
async def queryConflicts(
    *,
    resolved: Optional[bool] = None,
    conflictType: Optional[str] = None,
    metric: Optional[str] = None,
    minSeverity: Optional[float] = None,
    page: int = 1,
    pageSize: int = 20,
) -> Dict[str, Any]:
    """
    查询 S3 冲突列表（信号间冲突）。

    Args:
        resolved: 解决状态（True=已解决, False=未解决, None=全部）
        conflictType: 冲突类型（direction/magnitude/timing）
        metric: 指标名（模糊匹配）
        minSeverity: 最低严重度（0.0-1.0）
        page: 页码
        pageSize: 每页大小

    Returns:
        Dict: OpenClaw 工具结果格式
    """
    toolName = "queryConflicts"
    logger.info(
        "tool_invoked",
        tool=toolName,
        resolved=resolved,
        conflictType=conflictType,
        minSeverity=minSeverity,
    )

    params: Dict[str, Any] = {"page": page, "pageSize": pageSize}
    if resolved is not None:
        params["resolved"] = str(resolved).lower()
    if conflictType is not None:
        params["conflictType"] = conflictType
    if metric is not None:
        params["metric"] = metric
    if minSeverity is not None:
        params["minSeverity"] = minSeverity

    try:
        statusCode, body = await safeHttpCall(
            _s3Get,
            "/api/v1/conflicts",
            params=params,
            toolName=toolName,
            maxRetries=config.maxRetries,
        )

        if statusCode == 200:
            data = json.loads(body)
            summary = (
                f"查询到 {data.get('total', 0)} 个冲突"
                f"（当前页 {len(data.get('items', []))} 个）"
            )
            logger.info(
                "tool_success",
                tool=toolName,
                total=data.get("total", 0),
                returned=len(data.get("items", [])),
            )
            return formatToolResult(
                success=True,
                data={"summary": summary, "conflicts": data.get("items", []), "total": data.get("total", 0)},
                toolName=toolName,
            )
        else:
            error = f"S3 API 返回 HTTP {statusCode}"
            logger.error("tool_failed", tool=toolName, statusCode=statusCode)
            return formatToolResult(success=False, error=error, toolName=toolName)

    except json.JSONDecodeError as e:
        error = f"响应 JSON 解析失败: {e}"
        return formatToolResult(success=False, error=error, toolName=toolName)
    except ToolError as e:
        return formatToolResult(success=False, error=str(e), toolName=toolName)


# =============================================================================
# 工具注册表（供 mcp_server.py 使用）
# =============================================================================
s3Tools = {
    "querySignals": {
        "func": querySignals,
        "description": "查询 S3 信号列表（支持 minScore/signalType/company/direction/region 等过滤）",
        "parameters": {
            "type": "object",
            "properties": {
                "minScore": {"type": "number", "description": "最低综合评分（0-100）"},
                "signalType": {"type": "string", "enum": ["supply", "demand", "tech", "pricing", "policy", "financial"]},
                "company": {"type": "string", "description": "公司名（模糊匹配）"},
                "direction": {"type": "string", "enum": ["expansion", "contraction", "neutral", "unclear"]},
                "region": {"type": "string"},
                "minConfidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                "page": {"type": "integer", "minimum": 1, "default": 1},
                "pageSize": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
            },
        },
    },
    "queryEvents": {
        "func": queryEvents,
        "description": "查询 S3 事件列表（信号聚类后的事件，支持 status/metric/direction/minScore 过滤）",
        "parameters": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": ["emerging", "contested", "resolved", "expired"]},
                "metric": {"type": "string", "description": "指标名（模糊匹配）"},
                "direction": {"type": "string", "enum": ["expansion", "contraction", "neutral", "mixed"]},
                "minScore": {"type": "number"},
                "page": {"type": "integer", "minimum": 1, "default": 1},
                "pageSize": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
            },
        },
    },
    "queryConflicts": {
        "func": queryConflicts,
        "description": "查询 S3 冲突列表（信号间冲突，支持 resolved/conflictType/minSeverity 过滤）",
        "parameters": {
            "type": "object",
            "properties": {
                "resolved": {"type": "boolean", "description": "解决状态"},
                "conflictType": {"type": "string", "enum": ["direction", "magnitude", "timing"]},
                "metric": {"type": "string"},
                "minSeverity": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                "page": {"type": "integer", "minimum": 1, "default": 1},
                "pageSize": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
            },
        },
    },
}
