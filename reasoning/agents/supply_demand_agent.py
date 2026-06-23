"""
Layer 3 推理 Loop — 子 Agent A：供需平衡推理。

职责：
  - 查询 S3 供给侧/需求侧信号
  - 查询 KG 约束链
  - 调用 LLM 推理供需平衡状态
  - 输出 supply_demand_delta JSON

依赖：
  - MCP 工具：querySignals / queryConstraints
  - LLM 客户端
  - Prompt 模板：reasoning/prompts/supply_demand.md
"""

from typing import Any, Dict

import structlog

from reasoning.base_agent import BaseReasoningAgent
from reasoning.delta_schema import DeltaType

logger = structlog.get_logger(__name__)


class SupplyDemandAgent(BaseReasoningAgent):
    """供需平衡推理子 Agent（子 Agent A）。"""

    def __init__(self, **kwargs):
        """初始化供需平衡推理 Agent。"""
        import os

        promptFile = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "prompts", "supply_demand.md",
        )
        super().__init__(
            agentName="supply_demand",
            deltaType=DeltaType.SUPPLY_DEMAND,
            promptFile=promptFile,
            **kwargs,
        )

    async def prepareInput(self, triggerEvent: Dict[str, Any]) -> Dict[str, Any]:
        """
        准备供需平衡推理输入。

        Args:
            triggerEvent: 触发事件

        Returns:
            Dict: 推理输入数据，包含：
                - triggerEvent: 触发事件
                - supplySignals: 供给侧信号
                - demandSignals: 需求侧信号
                - constraintChain: 约束链
        """
        logger.info(
            "agent_prepare_input",
            agentName=self.agentName,
            eventId=triggerEvent.get("eventId"),
        )

        # 并行查询供给侧和需求侧信号
        supplyResult = await self.querySignals(
            signalType="supply",
            minScore=70,
            pageSize=20,
        )
        demandResult = await self.querySignals(
            signalType="demand",
            minScore=70,
            pageSize=20,
        )

        # 查询约束链（基于触发事件的 metric）
        metric = triggerEvent.get("metric", "")
        # 尝试从 metric 中提取产品 ID（简化处理）
        productId = f"prod_{metric.lower().replace(' ', '_')}" if metric else "prod_hbm"
        constraintResult = await self.queryConstraints(
            productId=productId,
            maxHops=3,
        )

        # 构建输入数据
        input_data = {
            "triggerEvent": triggerEvent,
            "supplySignals": supplyResult.get("signals", supplyResult.get("error", [])),
            "demandSignals": demandResult.get("signals", demandResult.get("error", [])),
            "constraintChain": constraintResult.get("constraints", constraintResult.get("error", [])),
        }

        logger.info(
            "agent_input_prepared",
            agentName=self.agentName,
            supplyCount=len(input_data["supplySignals"]) if isinstance(input_data["supplySignals"], list) else 0,
            demandCount=len(input_data["demandSignals"]) if isinstance(input_data["demandSignals"], list) else 0,
            constraintCount=len(input_data["constraintChain"]) if isinstance(input_data["constraintChain"], list) else 0,
        )

        return input_data

    async def run(self, triggerEvent: Dict[str, Any], **kwargs) -> Dict[str, Any]:
        """
        执行供需平衡推理。

        Args:
            triggerEvent: 触发事件
            **kwargs: 额外参数（忽略）

        Returns:
            Dict: supply_demand_delta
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
            overallStatus=delta.get("overallStatus"),
            confidence=delta.get("confidence"),
        )

        return delta
