"""
Layer 3 推理 Loop — 子 Agent B：技术路线推理。

职责：
  - 查询 S3 技术信号
  - 查询 KG 技术节点链
  - 调用 LLM 推理技术路线演进
  - 输出 tech_roadmap_delta JSON

依赖：
  - MCP 工具：querySignals
  - LLM 客户端
  - Prompt 模板：reasoning/prompts/tech_roadmap.md
"""

from typing import Any, Dict

import structlog

from reasoning.base_agent import BaseReasoningAgent
from reasoning.delta_schema import DeltaType

logger = structlog.get_logger(__name__)


class TechRoadmapAgent(BaseReasoningAgent):
    """技术路线推理子 Agent（子 Agent B）。"""

    def __init__(self, **kwargs):
        """初始化技术路线推理 Agent。"""
        import os

        promptFile = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "prompts", "tech_roadmap.md",
        )
        super().__init__(
            agentName="tech_roadmap",
            deltaType=DeltaType.TECH_ROADMAP,
            promptFile=promptFile,
            **kwargs,
        )

    async def prepareInput(self, triggerEvent: Dict[str, Any]) -> Dict[str, Any]:
        """
        准备技术路线推理输入。

        Args:
            triggerEvent: 触发事件

        Returns:
            Dict: 推理输入数据，包含：
                - triggerEvent: 触发事件
                - techSignals: 技术信号
                - techGraph: 技术图谱
        """
        logger.info(
            "agent_prepare_input",
            agentName=self.agentName,
            eventId=triggerEvent.get("eventId"),
        )

        # 查询技术信号
        techResult = await self.querySignals(
            signalType="tech",
            minScore=70,
            pageSize=20,
        )

        # 构建技术图谱（简化处理，实际应从 KG 查询）
        # 这里使用预定义的技术图谱结构
        techGraph = {
            "hbm": ["HBM2E", "HBM3", "HBM3E", "HBM4"],
            "packaging": ["CoWoS", "InFO", "EMIB", "XDFOI"],
            "process": ["7nm", "5nm", "3nm", "2nm"],
            "gpu": ["Hopper", "Blackwell", "Rubin"],
        }

        # 构建输入数据
        input_data = {
            "triggerEvent": triggerEvent,
            "techSignals": techResult.get("signals", techResult.get("error", [])),
            "techGraph": techGraph,
        }

        logger.info(
            "agent_input_prepared",
            agentName=self.agentName,
            techSignalCount=len(input_data["techSignals"]) if isinstance(input_data["techSignals"], list) else 0,
        )

        return input_data

    async def run(self, triggerEvent: Dict[str, Any], **kwargs) -> Dict[str, Any]:
        """
        执行技术路线推理。

        Args:
            triggerEvent: 触发事件
            **kwargs: 额外参数（忽略）

        Returns:
            Dict: tech_roadmap_delta
        """
        logger.info(
            "agent_run_start",
            agentName=self.agentName,
            eventId=triggerEvent.get("eventId"),
        )

        # Step 1: 准备输入
        input_data = await self.prepareInput(triggerEvent)

        # Step 2: 调用 LLM 生成 delta
        delta = await self.callLlmForDelta(input_data)

        logger.info(
            "agent_run_done",
            agentName=self.agentName,
            techShiftCount=len(delta.get("techShifts", [])),
            confidence=delta.get("confidence"),
        )

        return delta
