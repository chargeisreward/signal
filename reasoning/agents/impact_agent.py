"""
Layer 3 推理 Loop — 子 Agent C：影响传导推理。

职责：
  - 查询 KG 传导路径
  - 接收上游供需平衡（A）和技术路线（B）的 delta
  - 调用 LLM 推理影响传导
  - 输出 impact_propagation_delta JSON

依赖：
  - MCP 工具：queryPath / queryConstraints
  - 上游 delta：supplyDemandDelta + techRoadmapDelta
  - LLM 客户端
  - Prompt 模板：reasoning/prompts/impact_propagation.md

注意：本 Agent 依赖 A+B 的结果，必须在 A+B 完成后执行。
"""

from typing import Any, Dict

import structlog

from reasoning.base_agent import BaseReasoningAgent
from reasoning.delta_schema import DeltaType

logger = structlog.get_logger(__name__)


class ImpactPropagationAgent(BaseReasoningAgent):
    """影响传导推理子 Agent（子 Agent C，依赖 A+B）。"""

    def __init__(self, **kwargs):
        """初始化影响传导推理 Agent。"""
        import os

        promptFile = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "prompts", "impact_propagation.md",
        )
        super().__init__(
            agentName="impact_propagation",
            deltaType=DeltaType.IMPACT_PROPAGATION,
            promptFile=promptFile,
            **kwargs,
        )

    async def prepareInput(
        self,
        triggerEvent: Dict[str, Any],
        supplyDemandDelta: Dict[str, Any],
        techRoadmapDelta: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        准备影响传导推理输入。

        Args:
            triggerEvent: 触发事件
            supplyDemandDelta: 供需平衡 delta（来自子 Agent A）
            techRoadmapDelta: 技术路线 delta（来自子 Agent B）

        Returns:
            Dict: 推理输入数据，包含：
                - triggerEvent: 触发事件
                - propagationPaths: 传导路径
                - supplyDemandDelta: 供需平衡 delta
                - techRoadmapDelta: 技术路线 delta
        """
        logger.info(
            "agent_prepare_input",
            agentName=self.agentName,
            eventId=triggerEvent.get("eventId"),
        )

        # 查询传导路径（基于触发事件的 metric）
        metric = triggerEvent.get("metric", "")
        # 尝试查询从触发节点到终端的传导路径
        fromNode = f"prod_{metric.lower().replace(' ', '_')}" if metric else "prod_hbm"
        pathResult = await self.queryPath(
            fromNode=fromNode,
            toNode="prod_token",
            maxHops=5,
        )

        # 构建输入数据
        input_data = {
            "triggerEvent": triggerEvent,
            "propagationPaths": pathResult.get("paths", pathResult.get("error", [])),
            "supplyDemandDelta": {
                "overallStatus": supplyDemandDelta.get("overallStatus"),
                "severity": supplyDemandDelta.get("severity"),
                "bottlenecks": supplyDemandDelta.get("bottlenecks", []),
            },
            "techRoadmapDelta": {
                "techShifts": techRoadmapDelta.get("techShifts", []),
                "architectureShifts": techRoadmapDelta.get("architectureShifts", []),
            },
        }

        logger.info(
            "agent_input_prepared",
            agentName=self.agentName,
            pathCount=len(input_data["propagationPaths"]) if isinstance(input_data["propagationPaths"], list) else 0,
        )

        return input_data

    async def run(
        self,
        triggerEvent: Dict[str, Any],
        *,
        supplyDemandDelta: Dict[str, Any],
        techRoadmapDelta: Dict[str, Any],
        **kwargs,
    ) -> Dict[str, Any]:
        """
        执行影响传导推理。

        Args:
            triggerEvent: 触发事件
            supplyDemandDelta: 供需平衡 delta（必需）
            techRoadmapDelta: 技术路线 delta（必需）
            **kwargs: 额外参数（忽略）

        Returns:
            Dict: impact_propagation_delta
        """
        logger.info(
            "agent_run_start",
            agentName=self.agentName,
            eventId=triggerEvent.get("eventId"),
        )

        # Step 1: 准备输入（需要上游 delta）
        input_data = await self.prepareInput(
            triggerEvent,
            supplyDemandDelta,
            techRoadmapDelta,
        )

        # Step 2: 调用 LLM 生成 delta
        delta = await self.callLlmForDelta(input_data)

        logger.info(
            "agent_run_done",
            agentName=self.agentName,
            pathCount=len(delta.get("propagationPaths", [])),
            beneficiaryCount=len(delta.get("beneficiaries", [])),
            casualtyCount=len(delta.get("casualties", [])),
            confidence=delta.get("confidence"),
        )

        return delta
