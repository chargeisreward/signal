"""
Layer 3 推理 Loop — 子 Agent D：公司映射推理。

职责：
  - 查询 KG 公司供应链
  - 接收上游影响传导 delta（可选，用于增强推理）
  - 调用 LLM 推理公司影响映射
  - 输出 company_impact_delta JSON

依赖：
  - MCP 工具：querySupplyChain
  - LLM 客户端
  - Prompt 模板：reasoning/prompts/company_mapping.md

注意：本 Agent 可与 A/B 并行执行（不依赖 A+B 结果）。
"""

from typing import Any, Dict

import structlog

from reasoning.base_agent import BaseReasoningAgent
from reasoning.delta_schema import DeltaType

logger = structlog.get_logger(__name__)


class CompanyMappingAgent(BaseReasoningAgent):
    """公司映射推理子 Agent（子 Agent D）。"""

    # 默认公司池
    DEFAULT_GLOBAL_COMPANIES = [
        "NVDA", "AMD", "TSMC", "ASML", "Broadcom", "MSFT", "GOOGL", "META",
        "SK Hynix", "Samsung", "Micron",
    ]
    DEFAULT_CHINA_COMPANIES = [
        "中芯国际", "海光信息", "寒武纪", "工业富联", "中际旭创",
    ]

    def __init__(self, **kwargs):
        """初始化公司映射推理 Agent。"""
        import os

        promptFile = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "prompts", "company_mapping.md",
        )
        super().__init__(
            agentName="company_mapping",
            deltaType=DeltaType.COMPANY_IMPACT,
            promptFile=promptFile,
            **kwargs,
        )

    async def prepareInput(
        self,
        triggerEvent: Dict[str, Any],
        impactPropagationDelta: Dict[str, Any] = None,
    ) -> Dict[str, Any]:
        """
        准备公司映射推理输入。

        Args:
            triggerEvent: 触发事件
            impactPropagationDelta: 影响传导 delta（可选，增强推理）

        Returns:
            Dict: 推理输入数据，包含：
                - triggerEvent: 触发事件
                - propagationDelta: 影响传导 delta（简化版）
                - companyUniverse: 公司池
        """
        logger.info(
            "agent_prepare_input",
            agentName=self.agentName,
            eventId=triggerEvent.get("eventId"),
        )

        # 构建公司池
        companyUniverse = {
            "global": self.DEFAULT_GLOBAL_COMPANIES,
            "china": self.DEFAULT_CHINA_COMPANIES,
        }

        # 构建影响传导 delta 简化版（如果有）
        propagationDelta = None
        if impactPropagationDelta:
            propagationDelta = {
                "beneficiaries": impactPropagationDelta.get("beneficiaries", []),
                "casualties": impactPropagationDelta.get("casualties", []),
            }

        # 构建输入数据
        input_data = {
            "triggerEvent": triggerEvent.get("eventId", ""),
            "propagationDelta": propagationDelta or {
                "beneficiaries": [],
                "casualties": [],
            },
            "companyUniverse": companyUniverse,
        }

        logger.info(
            "agent_input_prepared",
            agentName=self.agentName,
            globalCompanyCount=len(companyUniverse["global"]),
            chinaCompanyCount=len(companyUniverse["china"]),
        )

        return input_data

    async def run(
        self,
        triggerEvent: Dict[str, Any],
        *,
        impactPropagationDelta: Dict[str, Any] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """
        执行公司映射推理。

        Args:
            triggerEvent: 触发事件
            impactPropagationDelta: 影响传导 delta（可选）
            **kwargs: 额外参数（忽略）

        Returns:
            Dict: company_impact_delta
        """
        logger.info(
            "agent_run_start",
            agentName=self.agentName,
            eventId=triggerEvent.get("eventId"),
        )

        # Step 1: 准备输入
        input_data = await self.prepareInput(triggerEvent, impactPropagationDelta)

        # Step 2: 调用 LLM 生成 delta
        delta = await self.callLlmForDelta(input_data)

        logger.info(
            "agent_run_done",
            agentName=self.agentName,
            globalCompanyCount=len(delta.get("globalCompanies", [])),
            chinaCompanyCount=len(delta.get("chinaCompanies", [])),
            confidence=delta.get("confidence"),
        )

        return delta
