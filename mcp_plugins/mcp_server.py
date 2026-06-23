"""
MCP 工具服务器 — FastAPI 应用入口。

将 10 个 MCP 工具暴露为 HTTP API，供 OpenClaw TypeScript 插件调用。

启动命令：
    uvicorn mcp_plugins.mcp_server:app --host 0.0.0.0 --port 8002 --reload

API 端点：
    GET  /health              — 健康检查
    GET  /tools               — 列出所有工具
    GET  /tools/{toolName}    — 获取工具详情
    POST /tools/{toolName}    — 调用工具

工具列表（10 个）：
    S3 工具: querySignals / queryEvents / queryConflicts
    KG 工具: querySupplyChain / queryConstraints / queryPath / queryRegionIndustry
    报告工具: generateReport / pushReport / recordFeedback

调用示例：
    POST /tools/querySignals
    {
        "minScore": 70,
        "signalType": "supply",
        "pageSize": 10
    }
"""

from datetime import datetime, timezone
from typing import Any, Dict

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

import structlog

from mcp_plugins.config import config
from mcp_plugins.s3_tools import s3Tools
from mcp_plugins.kg_tools import kgTools
from mcp_plugins.report_tools import reportTools


# =============================================================================
# 日志配置
# =============================================================================
structlog.configure(
    processors=[
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.add_log_level,
        structlog.processors.JSONRenderer(),
    ],
)
logger = structlog.get_logger(__name__)


# =============================================================================
# 合并工具注册表
# =============================================================================
allTools: Dict[str, Dict[str, Any]] = {}
allTools.update(s3Tools)
allTools.update(kgTools)
allTools.update(reportTools)

logger.info(
    "tools_registered",
    s3Tools=list(s3Tools.keys()),
    kgTools=list(kgTools.keys()),
    reportTools=list(reportTools.keys()),
    total=len(allTools),
)


# =============================================================================
# 请求/响应模型
# =============================================================================
class ToolInvokeRequest(BaseModel):
    """工具调用请求体。"""

    # 动态参数，根据工具不同而不同
    # 这里使用 dict 接收所有参数，由工具函数自行校验
    pass


# =============================================================================
# 创建 FastAPI 应用
# =============================================================================
app = FastAPI(
    title="MCP 工具服务器 — Loop Engineering 产业版",
    description=(
        "为 OpenClaw Agent 提供 10 个产业分析工具：\n\n"
        "- **S3 工具**（3 个）：querySignals / queryEvents / queryConflicts\n"
        "- **KG 工具**（4 个）：querySupplyChain / queryConstraints / queryPath / queryRegionIndustry\n"
        "- **报告工具**（3 个）：generateReport / pushReport / recordFeedback\n\n"
        "由 OpenClaw TypeScript 插件通过 HTTP 调用。"
    ),
    version="0.1.0",
)

# CORS 中间件
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# =============================================================================
# 根路由
# =============================================================================
@app.get("/", tags=["root"])
async def root():
    """
    根路由 — 返回服务基本信息。
    """
    return {
        "service": "mcp-tool-server",
        "version": "0.1.0",
        "description": "Loop Engineering MCP 工具服务器",
        "toolsCount": len(allTools),
        "tools": list(allTools.keys()),
        "docs": "/docs",
        "health": "/health",
    }


# =============================================================================
# 健康检查
# =============================================================================
@app.get("/health", tags=["health"])
async def health():
    """
    健康检查接口。

    Returns:
        dict: 健康状态 + 工具数量 + 依赖服务状态
    """
    return {
        "status": "ok",
        "service": "mcp-tool-server",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "toolsCount": len(allTools),
        "config": {
            "s3BaseUrl": config.s3BaseUrl,
            "kgBaseUrl": config.kgBaseUrl,
            "mcpServerPort": config.mcpServerPort,
            "maxRetries": config.maxRetries,
        },
    }


# =============================================================================
# 工具列表
# =============================================================================
@app.get("/tools", tags=["tools"])
async def listTools():
    """
    列出所有可用工具。

    Returns:
        dict: 工具列表（含名称、描述、参数 schema）
    """
    tools = []
    for name, spec in allTools.items():
        tools.append({
            "name": name,
            "description": spec["description"],
            "parameters": spec["parameters"],
        })
    return {
        "total": len(tools),
        "tools": tools,
    }


# =============================================================================
# 工具详情
# =============================================================================
@app.get("/tools/{toolName}", tags=["tools"])
async def getTool(toolName: str):
    """
    获取单个工具的详情（描述 + 参数 schema）。

    Args:
        toolName: 工具名称

    Returns:
        dict: 工具详情
    """
    if toolName not in allTools:
        raise HTTPException(status_code=404, detail=f"工具不存在: {toolName}")

    spec = allTools[toolName]
    return {
        "name": toolName,
        "description": spec["description"],
        "parameters": spec["parameters"],
    }


# =============================================================================
# 工具调用
# =============================================================================
@app.post("/tools/{toolName}", tags=["tools"])
async def invokeTool(toolName: str, payload: Dict[str, Any] = None):
    """
    调用指定工具。

    Args:
        toolName: 工具名称
        payload: 工具参数（JSON body，键值对）

    Returns:
        dict: 工具执行结果（OpenClaw 兼容格式）
            {
                "content": [{"type": "text", "text": "..."}],
                "metadata": {"success": bool, "tool": str, ...}
            }

    示例：
        POST /tools/querySignals
        {
            "minScore": 70,
            "signalType": "supply"
        }
    """
    if payload is None:
        payload = {}

    if toolName not in allTools:
        raise HTTPException(status_code=404, detail=f"工具不存在: {toolName}")

    spec = allTools[toolName]
    func = spec["func"]

    logger.info(
        "tool_invoke",
        tool=toolName,
        params=payload,
    )

    try:
        # 调用工具函数（所有工具都是 async 函数，接受关键字参数）
        result = await func(**payload)
        logger.info(
            "tool_invoke_done",
            tool=toolName,
            success=result.get("metadata", {}).get("success", False),
        )
        return result
    except TypeError as e:
        # 参数错误
        error = f"参数错误: {e}"
        logger.error("tool_invoke_error", tool=toolName, error=error)
        raise HTTPException(status_code=400, detail=error)
    except Exception as e:
        logger.error(
            "tool_invoke_exception",
            tool=toolName,
            error=str(e),
            exc_info=True,
        )
        raise HTTPException(status_code=500, detail=f"工具执行异常: {e}")


# =============================================================================
# 主入口
# =============================================================================
if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "mcp_plugins.mcp_server:app",
        host="0.0.0.0",
        port=config.mcpServerPort,
        reload=True,
    )
