"""
Layer 3 推理 Loop — 主 Agent 编排逻辑。

职责：
  - 编排 4 个子 Agent 的执行顺序
  - 并行执行 A（供需平衡）/ B（技术路线）/ D（公司映射）
  - 串行执行 C（影响传导，依赖 A+B）
  - 汇总 4 个 delta
  - 调用报告撰写 Agent 生成最终报告

执行流程：
    事件触发
        │
        ├──▶ [并行] 子 Agent A: 供需平衡推理
        ├──▶ [并行] 子 Agent B: 技术路线推理
        └──▶ [并行] 子 Agent D: 公司映射推理
                    │
                    ▼ (等待 A+B 完成)
              [串行] 子 Agent C: 影响传导推理
                    │
                    ▼
              汇总 4 个 delta
                    │
                    ▼
              子 Agent E: 报告撰写
                    │
                    ▼
              推送报告 + 记录反馈

使用示例：
    from reasoning.orchestrator import Orchestrator

    orchestrator = Orchestrator()
    result = await orchestrator.run(triggerEvent)
    print(result["report"]["reportId"])
"""

import asyncio
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import structlog

from reasoning.agents.supply_demand_agent import SupplyDemandAgent
from reasoning.agents.tech_roadmap_agent import TechRoadmapAgent
from reasoning.agents.impact_agent import ImpactPropagationAgent
from reasoning.agents.company_agent import CompanyMappingAgent
from reasoning.agents.report_writer_agent import ReportWriterAgent
from reasoning.llm_client import LlmClient

logger = structlog.get_logger(__name__)


# =============================================================================
# 编排结果数据类
# =============================================================================
class OrchestrationResult:
    """编排结果。"""

    def __init__(self):
        """初始化编排结果。"""
        self.triggerEvent: Dict[str, Any] = {}
        self.startTime: float = 0.0
        self.endTime: float = 0.0
        self.elapsedSeconds: float = 0.0

        # 4 个 delta
        self.supplyDemandDelta: Optional[Dict[str, Any]] = None
        self.techRoadmapDelta: Optional[Dict[str, Any]] = None
        self.impactPropagationDelta: Optional[Dict[str, Any]] = None
        self.companyImpactDelta: Optional[Dict[str, Any]] = None

        # 报告
        self.report: Optional[Dict[str, Any]] = None

        # 错误
        self.errors: List[str] = []

    def toDict(self) -> Dict[str, Any]:
        """转换为字典。"""
        return {
            "triggerEvent": self.triggerEvent,
            "startTime": datetime.fromtimestamp(self.startTime, tz=timezone.utc).isoformat(),
            "endTime": datetime.fromtimestamp(self.endTime, tz=timezone.utc).isoformat(),
            "elapsedSeconds": round(self.elapsedSeconds, 2),
            "deltas": {
                "supplyDemand": self.supplyDemandDelta,
                "techRoadmap": self.techRoadmapDelta,
                "impactPropagation": self.impactPropagationDelta,
                "companyImpact": self.companyImpactDelta,
            },
            "report": self.report,
            "errors": self.errors,
            "success": len(self.errors) == 0,
        }


# =============================================================================
# 主编排器
# =============================================================================
class Orchestrator:
    """
    主 Agent 编排器。

    编排 4 个子 Agent 的执行，汇总结果并生成报告。
    """

    def __init__(
        self,
        *,
        llmClient: Optional[LlmClient] = None,
        mcpServerUrl: str = "http://localhost:8002",
        enableReport: bool = True,
    ):
        """
        初始化编排器。

        Args:
            llmClient: LLM 客户端（为 None 时使用全局实例）
            mcpServerUrl: MCP 工具服务器地址
            enableReport: 是否启用报告生成
        """
        self.llmClient = llmClient or LlmClient()
        self.mcpServerUrl = mcpServerUrl
        self.enableReport = enableReport

        # 初始化子 Agent
        agent_kwargs = {
            "llmClient": self.llmClient,
            "mcpServerUrl": mcpServerUrl,
        }
        self.supplyDemandAgent = SupplyDemandAgent(**agent_kwargs)
        self.techRoadmapAgent = TechRoadmapAgent(**agent_kwargs)
        self.impactAgent = ImpactPropagationAgent(**agent_kwargs)
        self.companyAgent = CompanyMappingAgent(**agent_kwargs)
        self.reportWriterAgent = ReportWriterAgent(**agent_kwargs)

        logger.info(
            "orchestrator_init",
            mcpServerUrl=mcpServerUrl,
            enableReport=enableReport,
        )

    # =========================================================================
    # 主执行流程
    # =========================================================================
    async def run(self, triggerEvent: Dict[str, Any]) -> OrchestrationResult:
        """
        执行完整的推理 Loop。

        Args:
            triggerEvent: 触发事件，格式：
                {
                    "eventId": "evt_xxx",
                    "metric": "HBM4 mass production",
                    "direction": "expansion",
                    "eventScore": 85.0
                }

        Returns:
            OrchestrationResult: 编排结果，包含 4 个 delta 和报告
        """
        result = OrchestrationResult()
        result.triggerEvent = triggerEvent
        result.startTime = time.time()

        eventId = triggerEvent.get("eventId", "unknown")
        logger.info(
            "orchestration_start",
            eventId=eventId,
            metric=triggerEvent.get("metric"),
            eventScore=triggerEvent.get("eventScore"),
        )

        # =====================================================================
        # Phase 1: 并行执行 A（供需平衡）/ B（技术路线）/ D（公司映射）
        # =====================================================================
        logger.info("orchestration_phase1_parallel", eventId=eventId, agents=["A", "B", "D"])

        try:
            # 并行启动 A/B/D
            taskA = self.supplyDemandAgent.run(triggerEvent)
            taskB = self.techRoadmapAgent.run(triggerEvent)
            taskD = self.companyAgent.run(triggerEvent)

            # 等待 A/B/D 完成
            deltaA, deltaB, deltaD = await asyncio.gather(
                taskA, taskB, taskD, return_exceptions=True,
            )

            # 处理异常
            if isinstance(deltaA, Exception):
                logger.error("agent_a_failed", error=str(deltaA))
                result.errors.append(f"供需平衡推理失败: {deltaA}")
                deltaA = None
            if isinstance(deltaB, Exception):
                logger.error("agent_b_failed", error=str(deltaB))
                result.errors.append(f"技术路线推理失败: {deltaB}")
                deltaB = None
            if isinstance(deltaD, Exception):
                logger.error("agent_d_failed", error=str(deltaD))
                result.errors.append(f"公司映射推理失败: {deltaD}")
                deltaD = None

            result.supplyDemandDelta = deltaA
            result.techRoadmapDelta = deltaB
            result.companyImpactDelta = deltaD

            logger.info(
                "orchestration_phase1_done",
                eventId=eventId,
                aSuccess=deltaA is not None,
                bSuccess=deltaB is not None,
                dSuccess=deltaD is not None,
            )

        except Exception as e:
            logger.error("orchestration_phase1_exception", error=str(e))
            result.errors.append(f"Phase 1 异常: {e}")

        # =====================================================================
        # Phase 2: 串行执行 C（影响传导，依赖 A+B）
        # =====================================================================
        if deltaA is not None and deltaB is not None:
            logger.info("orchestration_phase2_serial", eventId=eventId, agent="C")

            try:
                deltaC = await self.impactAgent.run(
                    triggerEvent,
                    supplyDemandDelta=deltaA,
                    techRoadmapDelta=deltaB,
                )
                result.impactPropagationDelta = deltaC
                logger.info("orchestration_phase2_done", eventId=eventId, cSuccess=True)
            except Exception as e:
                logger.error("agent_c_failed", error=str(e))
                result.errors.append(f"影响传导推理失败: {e}")
        else:
            logger.warning(
                "orchestration_phase2_skipped",
                eventId=eventId,
                reason="A 或 B 失败，跳过 C",
            )
            result.errors.append("影响传导推理跳过（依赖 A+B 未完成）")

        # =====================================================================
        # Phase 3: 报告撰写（依赖 A+B+C+D）
        # =====================================================================
        if self.enableReport and result.supplyDemandDelta is not None:
            logger.info("orchestration_phase3_report", eventId=eventId)

            try:
                report = await self.reportWriterAgent.run(
                    triggerEvent,
                    supplyDemandDelta=result.supplyDemandDelta,
                    techRoadmapDelta=result.techRoadmapDelta,
                    impactPropagationDelta=result.impactPropagationDelta,
                    companyImpactDelta=result.companyImpactDelta,
                )
                result.report = report
                logger.info("orchestration_phase3_done", eventId=eventId, reportGenerated=True)
            except Exception as e:
                logger.error("report_writer_failed", error=str(e))
                result.errors.append(f"报告撰写失败: {e}")
        else:
            logger.info("orchestration_phase3_skipped", eventId=eventId)

        # =====================================================================
        # 完成
        # =====================================================================
        result.endTime = time.time()
        result.elapsedSeconds = result.endTime - result.startTime

        logger.info(
            "orchestration_done",
            eventId=eventId,
            elapsedSeconds=round(result.elapsedSeconds, 2),
            errorCount=len(result.errors),
            success=len(result.errors) == 0,
        )

        return result

    # =========================================================================
    # 辅助方法
    # =========================================================================
    async def runWithMockDeltas(self, triggerEvent: Dict[str, Any]) -> OrchestrationResult:
        """
        使用示例 delta 运行编排（跳过 LLM 调用，用于测试）。

        Args:
            triggerEvent: 触发事件

        Returns:
            OrchestrationResult: 编排结果（使用 SAMPLE_DELTAS）
        """
        from reasoning.delta_schema import SAMPLE_DELTAS, DeltaType

        result = OrchestrationResult()
        result.triggerEvent = triggerEvent
        result.startTime = time.time()

        # 使用示例 delta
        result.supplyDemandDelta = SAMPLE_DELTAS[DeltaType.SUPPLY_DEMAND].copy()
        result.techRoadmapDelta = SAMPLE_DELTAS[DeltaType.TECH_ROADMAP].copy()
        result.impactPropagationDelta = SAMPLE_DELTAS[DeltaType.IMPACT_PROPAGATION].copy()
        result.companyImpactDelta = SAMPLE_DELTAS[DeltaType.COMPANY_IMPACT].copy()

        # 生成报告
        if self.enableReport:
            try:
                report = await self.reportWriterAgent.runWithMock(
                    triggerEvent,
                    result.supplyDemandDelta,
                    result.techRoadmapDelta,
                    result.impactPropagationDelta,
                    result.companyImpactDelta,
                )
                result.report = report
            except Exception as e:
                result.errors.append(f"报告撰写失败: {e}")

        result.endTime = time.time()
        result.elapsedSeconds = result.endTime - result.startTime

        return result
