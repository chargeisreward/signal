"""
Layer 3 推理 Loop — 子 Agent 基类。

提供所有子 Agent 的通用功能：
  - 加载 Prompt 模板
  - 准备推理输入（调用 MCP 工具获取 S3/KG 数据）
  - 调用 LLM 生成 delta
  - 验证 delta 符合 JSON Schema
  - 错误处理与日志

子类需实现：
  - prepareInput(triggerEvent) → 构建推理输入数据
  - run(triggerEvent) → 执行完整推理流程
"""

import json
import os
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Tuple

import httpx
import structlog

from reasoning.delta_schema import DeltaType, validateDelta
from reasoning.llm_client import LlmClient, getLlmClient

logger = structlog.get_logger(__name__)


# =============================================================================
# MCP 工具调用封装
# =============================================================================
async def callMcpTool(toolName: str, params: Dict[str, Any], mcpServerUrl: str = "http://localhost:8002") -> Dict[str, Any]:
    """
    调用 MCP 工具服务器。

    Args:
        toolName: 工具名称（如 querySignals）
        params: 工具参数
        mcpServerUrl: MCP 服务器地址

    Returns:
        Dict: 工具返回的数据（不含 metadata 包装）
    """
    url = f"{mcpServerUrl}/tools/{toolName}"
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(url, json=params)
            if resp.status_code == 200:
                result = resp.json()
                # MCP 工具返回 {content, metadata}，提取实际数据
                # content[0].text 是 JSON 字符串，需要解析
                if "content" in result and len(result["content"]) > 0:
                    text = result["content"][0]["text"]
                    # 尝试解析为 JSON
                    try:
                        return json.loads(text)
                    except json.JSONDecodeError:
                        return {"rawText": text}
                return result
            else:
                logger.warning(
                    "mcp_tool_error",
                    tool=toolName,
                    statusCode=resp.status_code,
                )
                return {"error": f"HTTP {resp.status_code}"}
    except Exception as e:
        logger.warning("mcp_tool_exception", tool=toolName, error=str(e))
        return {"error": str(e)}


# =============================================================================
# 基类定义
# =============================================================================
class BaseReasoningAgent(ABC):
    """
    推理子 Agent 基类。

    所有子 Agent 继承此类，实现 prepareInput 和 run 方法。
    """

    def __init__(
        self,
        *,
        agentName: str,
        deltaType: DeltaType,
        promptFile: str,
        llmClient: Optional[LlmClient] = None,
        mcpServerUrl: str = "http://localhost:8002",
    ):
        """
        初始化子 Agent。

        Args:
            agentName: Agent 名称（如 "supply_demand"）
            deltaType: 输出的 delta 类型
            promptFile: Prompt 模板文件路径
            llmClient: LLM 客户端（为 None 时使用全局实例）
            mcpServerUrl: MCP 工具服务器地址
        """
        self.agentName = agentName
        self.deltaType = deltaType
        self.promptFile = promptFile
        self.llmClient = llmClient or getLlmClient()
        self.mcpServerUrl = mcpServerUrl

        # 加载 Prompt 模板
        self.promptTemplate = self._loadPromptTemplate()

        logger.info(
            "agent_init",
            agentName=agentName,
            deltaType=deltaType.value,
            promptFile=promptFile,
        )

    # =========================================================================
    # Prompt 加载
    # =========================================================================
    def _loadPromptTemplate(self) -> str:
        """
        加载 Prompt 模板文件。

        Returns:
            str: Prompt 模板内容
        """
        if not os.path.exists(self.promptFile):
            logger.warning("prompt_file_not_found", path=self.promptFile)
            return ""

        with open(self.promptFile, "r", encoding="utf-8") as f:
            return f.read()

    # =========================================================================
    # 抽象方法（子类实现）
    # =========================================================================
    @abstractmethod
    async def prepareInput(self, triggerEvent: Dict[str, Any]) -> Dict[str, Any]:
        """
        准备推理输入数据（子类实现）。

        Args:
            triggerEvent: 触发事件

        Returns:
            Dict: 推理输入数据
        """
        pass

    @abstractmethod
    async def run(self, triggerEvent: Dict[str, Any], **kwargs) -> Dict[str, Any]:
        """
        执行完整推理流程（子类实现）。

        Args:
            triggerEvent: 触发事件
            **kwargs: 额外参数（如上游 delta）

        Returns:
            Dict: model_delta
        """
        pass

    # =========================================================================
    # 通用方法
    # =========================================================================
    def buildPrompt(self, input_data: Dict[str, Any]) -> str:
        """
        构建 LLM Prompt。

        将 Prompt 模板与输入数据合并。

        Args:
            input_data: 推理输入数据

        Returns:
            str: 完整 Prompt
        """
        # 将输入数据序列化为 JSON
        inputJson = json.dumps(input_data, ensure_ascii=False, indent=2)

        # 构建 Prompt
        prompt = f"""
{self.promptTemplate}

---

## 当前推理输入

{inputJson}

---

请基于以上输入，输出严格的 JSON 格式 delta。不要包含任何 JSON 之外的文本。
"""
        return prompt

    async def callLlmForDelta(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        调用 LLM 生成 delta。

        Args:
            input_data: 推理输入数据

        Returns:
            Dict: model_delta

        Raises:
            ValueError: delta 验证失败
            RuntimeError: LLM 调用失败
        """
        prompt = self.buildPrompt(input_data)
        sessionId = f"{self.agentName}_{int(datetime.now(timezone.utc).timestamp())}"

        logger.info(
            "agent_llm_call",
            agentName=self.agentName,
            sessionId=sessionId,
            promptLength=len(prompt),
        )

        # 调用 LLM
        delta = await self.llmClient.callLlmForJson(prompt, sessionId=sessionId)

        # 验证 delta
        isValid, error = validateDelta(delta, self.deltaType)
        if not isValid:
            logger.error(
                "agent_delta_invalid",
                agentName=self.agentName,
                error=error,
                deltaKeys=list(delta.keys()) if isinstance(delta, dict) else "not a dict",
            )
            # 返回带验证错误的 delta（不抛异常，让编排器决定如何处理）
            delta["_validationError"] = error
        else:
            logger.info(
                "agent_delta_valid",
                agentName=self.agentName,
                confidence=delta.get("confidence", 0),
            )

        return delta

    # =========================================================================
    # MCP 工具调用辅助方法
    # =========================================================================
    async def querySignals(self, **params) -> Dict[str, Any]:
        """查询 S3 信号。"""
        return await callMcpTool("querySignals", params, self.mcpServerUrl)

    async def queryEvents(self, **params) -> Dict[str, Any]:
        """查询 S3 事件。"""
        return await callMcpTool("queryEvents", params, self.mcpServerUrl)

    async def querySupplyChain(self, **params) -> Dict[str, Any]:
        """查询 KG 供应链。"""
        return await callMcpTool("querySupplyChain", params, self.mcpServerUrl)

    async def queryConstraints(self, **params) -> Dict[str, Any]:
        """查询 KG 约束链。"""
        return await callMcpTool("queryConstraints", params, self.mcpServerUrl)

    async def queryPath(self, **params) -> Dict[str, Any]:
        """查询 KG 传导路径。"""
        return await callMcpTool("queryPath", params, self.mcpServerUrl)

    async def queryRegionIndustry(self, **params) -> Dict[str, Any]:
        """查询 KG 区域产业。"""
        return await callMcpTool("queryRegionIndustry", params, self.mcpServerUrl)
