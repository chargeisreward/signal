"""
MCP 插件 — KG 查询工具模块。

提供 4 个工具供 OpenClaw Agent 调用：
  1. querySupplyChain     — 查询公司/产品供应链上下游
  2. queryConstraints     — 查询产品约束链（瓶颈/产能/技术节点）
  3. queryPath            — 查询传导路径（from → to）
  4. queryRegionIndustry  — 查询区域产业链

工具通过 HTTP 调用 KG Service REST API（默认 http://localhost:8000）。
返回 OpenClaw 兼容格式：{"content": [{"type": "text", "text": "..."}], "metadata": {...}}

使用示例：
    result = await querySupplyChain(companyId="co_nvidia", depth=2)
    result = await queryConstraints(productId="prod_hbm3e")
    result = await queryPath(fromNode="prod_hbm", toNode="prod_token", maxHops=4)
    result = await queryRegionIndustry(regionCode="kr")
"""

import json
from typing import Any, Dict, Optional, Tuple

import httpx
import structlog

from mcp_plugins.config import config
from mcp_plugins.error_handler import (
    ToolError,
    formatToolResult,
    safeHttpCall,
)

logger = structlog.get_logger(__name__)


# =============================================================================
# HTTP 调用封装
# =============================================================================
async def _kgGet(path: str, params: Optional[Dict[str, Any]] = None) -> Tuple[int, str]:
    """
    发送 GET 请求到 KG Service。

    Args:
        path: API 路径（如 /api/v1/graph/path）
        params: 查询参数

    Returns:
        Tuple[int, str]: (状态码, 响应体)
    """
    url = f"{config.kgBaseUrl}{path}"
    try:
        async with httpx.AsyncClient(timeout=config.httpTimeout) as client:
            resp = await client.get(url, params=params)
            return resp.status_code, resp.text
    except Exception as e:
        return 0, str(e)


# =============================================================================
# 工具 1：querySupplyChain — 查询供应链
# =============================================================================
async def querySupplyChain(
    *,
    companyId: Optional[str] = None,
    productId: Optional[str] = None,
    depth: int = 2,
    direction: str = "upstream",
) -> Dict[str, Any]:
    """
    查询公司或产品的供应链上下游。

    必须提供 companyId 或 productId 之一。

    Args:
        companyId: 公司节点 ID（如 co_nvidia, co_tsmc）
        productId: 产品节点 ID（如 prod_hbm3e, prod_cowos）
        depth: 查询深度（1-3 跳，默认 2）
        direction: 方向（upstream=上游供应商, downstream=下游客户, both=双向）

    Returns:
        Dict: OpenClaw 工具结果格式
    """
    toolName = "querySupplyChain"

    # 参数校验
    if not companyId and not productId:
        error = "必须提供 companyId 或 productId 之一"
        logger.warning("tool_invalid_args", tool=toolName, error=error)
        return formatToolResult(success=False, error=error, toolName=toolName)

    logger.info(
        "tool_invoked",
        tool=toolName,
        companyId=companyId,
        productId=productId,
        depth=depth,
        direction=direction,
    )

    try:
        if companyId:
            path = f"/api/v1/graph/company/{companyId}/supply-chain"
        else:
            path = f"/api/v1/graph/product/{productId}/supply-chain"

        statusCode, body = await safeHttpCall(
            _kgGet,
            path,
            params={"depth": depth, "direction": direction},
            toolName=toolName,
            maxRetries=config.maxRetries,
        )

        if statusCode == 200:
            data = json.loads(body)
            target = companyId or productId
            summary = f"查询到 {target} 的 {direction} 供应链（{data.get('count', 0)} 条）"
            logger.info("tool_success", tool=toolName, count=data.get("count", 0))
            return formatToolResult(
                success=True,
                data={"summary": summary, "supplyChain": data.get("items", []), "count": data.get("count", 0)},
                toolName=toolName,
            )
        elif statusCode == 404:
            error = f"节点不存在: {companyId or productId}"
            logger.warning("tool_failed", tool=toolName, error=error)
            return formatToolResult(success=False, error=error, toolName=toolName)
        else:
            error = f"KG API 返回 HTTP {statusCode}"
            logger.error("tool_failed", tool=toolName, statusCode=statusCode)
            return formatToolResult(success=False, error=error, toolName=toolName)

    except json.JSONDecodeError as e:
        error = f"响应 JSON 解析失败: {e}"
        return formatToolResult(success=False, error=error, toolName=toolName)
    except ToolError as e:
        return formatToolResult(success=False, error=str(e), toolName=toolName)


# =============================================================================
# 工具 2：queryConstraints — 查询约束链
# =============================================================================
async def queryConstraints(
    *,
    productId: str,
    maxHops: int = 3,
) -> Dict[str, Any]:
    """
    查询产品的约束链（瓶颈/产能/技术节点约束）。

    Args:
        productId: 产品节点 ID（如 prod_hbm3e, prod_cowos, prod_a100）
        maxHops: 最大查询跳数（1-5，默认 3）

    Returns:
        Dict: OpenClaw 工具结果格式
    """
    toolName = "queryConstraints"
    logger.info("tool_invoked", tool=toolName, productId=productId, maxHops=maxHops)

    try:
        statusCode, body = await safeHttpCall(
            _kgGet,
            f"/api/v1/graph/product/{productId}/constraints",
            params={"maxHops": maxHops},
            toolName=toolName,
            maxRetries=config.maxRetries,
        )

        if statusCode == 200:
            data = json.loads(body)
            summary = f"查询到 {productId} 的约束链（{data.get('count', 0)} 条约束）"
            logger.info("tool_success", tool=toolName, count=data.get("count", 0))
            return formatToolResult(
                success=True,
                data={"summary": summary, "constraints": data.get("items", []), "count": data.get("count", 0)},
                toolName=toolName,
            )
        elif statusCode == 404:
            error = f"产品不存在: {productId}"
            return formatToolResult(success=False, error=error, toolName=toolName)
        else:
            error = f"KG API 返回 HTTP {statusCode}"
            return formatToolResult(success=False, error=error, toolName=toolName)

    except json.JSONDecodeError as e:
        error = f"响应 JSON 解析失败: {e}"
        return formatToolResult(success=False, error=error, toolName=toolName)
    except ToolError as e:
        return formatToolResult(success=False, error=str(e), toolName=toolName)


# =============================================================================
# 工具 3：queryPath — 查询传导路径
# =============================================================================
async def queryPath(
    *,
    fromNode: str,
    toNode: str,
    maxHops: int = 4,
    minWeight: float = 0.0,
) -> Dict[str, Any]:
    """
    查询两个节点之间的传导路径。

    Args:
        fromNode: 起始节点 ID（如 prod_hbm, co_samsung）
        toNode: 目标节点 ID（如 prod_token, co_nvidia）
        maxHops: 最大跳数（1-6，默认 4）
        minWeight: 最小边权重（0.0-1.0，默认 0.0）

    Returns:
        Dict: OpenClaw 工具结果格式
    """
    toolName = "queryPath"
    logger.info(
        "tool_invoked",
        tool=toolName,
        fromNode=fromNode,
        toNode=toNode,
        maxHops=maxHops,
        minWeight=minWeight,
    )

    try:
        statusCode, body = await safeHttpCall(
            _kgGet,
            "/api/v1/graph/path",
            params={
                "from": fromNode,
                "to": toNode,
                "maxHops": maxHops,
                "minWeight": minWeight,
            },
            toolName=toolName,
            maxRetries=config.maxRetries,
        )

        if statusCode == 200:
            data = json.loads(body)
            pathCount = len(data.get("paths", []))
            summary = f"查询到 {fromNode} → {toNode} 的 {pathCount} 条传导路径"
            logger.info("tool_success", tool=toolName, pathCount=pathCount)
            return formatToolResult(
                success=True,
                data={"summary": summary, "paths": data.get("paths", []), "count": pathCount},
                toolName=toolName,
            )
        elif statusCode == 404:
            error = f"节点不存在: {fromNode} 或 {toNode}"
            return formatToolResult(success=False, error=error, toolName=toolName)
        else:
            error = f"KG API 返回 HTTP {statusCode}"
            return formatToolResult(success=False, error=error, toolName=toolName)

    except json.JSONDecodeError as e:
        error = f"响应 JSON 解析失败: {e}"
        return formatToolResult(success=False, error=error, toolName=toolName)
    except ToolError as e:
        return formatToolResult(success=False, error=str(e), toolName=toolName)


# =============================================================================
# 工具 4：queryRegionIndustry — 查询区域产业链
# =============================================================================
async def queryRegionIndustry(
    *,
    regionCode: str,
    depth: int = 2,
) -> Dict[str, Any]:
    """
    查询特定区域的产业链结构。

    Args:
        regionCode: 区域代码（如 cn=中国, tw=台湾, kr=韩国, jp=日本, us=美国）
        depth: 查询深度（1-3，默认 2）

    Returns:
        Dict: OpenClaw 工具结果格式
    """
    toolName = "queryRegionIndustry"
    logger.info("tool_invoked", tool=toolName, regionCode=regionCode, depth=depth)

    try:
        statusCode, body = await safeHttpCall(
            _kgGet,
            f"/api/v1/graph/region/{regionCode}",
            params={"depth": depth},
            toolName=toolName,
            maxRetries=config.maxRetries,
        )

        if statusCode == 200:
            data = json.loads(body)
            companyCount = len(data.get("companies", []))
            productCount = len(data.get("products", []))
            summary = f"区域 {regionCode}: {companyCount} 家公司, {productCount} 个产品"
            logger.info(
                "tool_success",
                tool=toolName,
                regionCode=regionCode,
                companies=companyCount,
                products=productCount,
            )
            return formatToolResult(
                success=True,
                data={
                    "summary": summary,
                    "region": regionCode,
                    "companies": data.get("companies", []),
                    "products": data.get("products", []),
                    "edges": data.get("edges", []),
                },
                toolName=toolName,
            )
        elif statusCode == 404:
            error = f"区域不存在: {regionCode}"
            return formatToolResult(success=False, error=error, toolName=toolName)
        else:
            error = f"KG API 返回 HTTP {statusCode}"
            return formatToolResult(success=False, error=error, toolName=toolName)

    except json.JSONDecodeError as e:
        error = f"响应 JSON 解析失败: {e}"
        return formatToolResult(success=False, error=error, toolName=toolName)
    except ToolError as e:
        return formatToolResult(success=False, error=str(e), toolName=toolName)


# =============================================================================
# 工具注册表（供 mcp_server.py 使用）
# =============================================================================
kgTools = {
    "querySupplyChain": {
        "func": querySupplyChain,
        "description": "查询公司或产品的供应链上下游（支持 companyId 或 productId，depth 1-3 跳）",
        "parameters": {
            "type": "object",
            "properties": {
                "companyId": {"type": "string", "description": "公司节点 ID（如 co_nvidia）"},
                "productId": {"type": "string", "description": "产品节点 ID（如 prod_hbm3e）"},
                "depth": {"type": "integer", "minimum": 1, "maximum": 3, "default": 2},
                "direction": {"type": "string", "enum": ["upstream", "downstream", "both"], "default": "upstream"},
            },
            "required": [],
        },
    },
    "queryConstraints": {
        "func": queryConstraints,
        "description": "查询产品约束链（瓶颈/产能/技术节点约束）",
        "parameters": {
            "type": "object",
            "properties": {
                "productId": {"type": "string", "description": "产品节点 ID（如 prod_hbm3e）"},
                "maxHops": {"type": "integer", "minimum": 1, "maximum": 5, "default": 3},
            },
            "required": ["productId"],
        },
    },
    "queryPath": {
        "func": queryPath,
        "description": "查询两个节点之间的传导路径（如 HBM → Token）",
        "parameters": {
            "type": "object",
            "properties": {
                "fromNode": {"type": "string", "description": "起始节点 ID"},
                "toNode": {"type": "string", "description": "目标节点 ID"},
                "maxHops": {"type": "integer", "minimum": 1, "maximum": 6, "default": 4},
                "minWeight": {"type": "number", "minimum": 0.0, "maximum": 1.0, "default": 0.0},
            },
            "required": ["fromNode", "toNode"],
        },
    },
    "queryRegionIndustry": {
        "func": queryRegionIndustry,
        "description": "查询区域产业链结构（cn/tw/kr/jp/us 等）",
        "parameters": {
            "type": "object",
            "properties": {
                "regionCode": {"type": "string", "description": "区域代码（cn/tw/kr/jp/us）"},
                "depth": {"type": "integer", "minimum": 1, "maximum": 3, "default": 2},
            },
            "required": ["regionCode"],
        },
    },
}
