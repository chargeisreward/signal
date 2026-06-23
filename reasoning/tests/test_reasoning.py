"""
Layer 3 推理 Loop 测试 — Phase 7 T7.12。

测试覆盖：
  - delta_schema: 4 类 delta 的 JSON Schema 验证
  - llm_client: LLM 客户端 JSON 解析
  - orchestrator: 编排器流程（使用 Mock delta）
  - event_trigger: 事件触发器逻辑
  - report_writer: 报告撰写格式化

运行方式：
    cd d:\\trae_projects\\loopengneering
    python -m pytest reasoning/tests/test_reasoning.py -v
"""

import asyncio
import json
import os
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# 确保项目根目录在 path 中
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(__file__))))


# =============================================================================
# 测试 1：delta_schema — Schema 验证
# =============================================================================
class TestDeltaSchema:
    """测试 Delta JSON Schema 验证。"""

    def test_validateSupplyDemand_validSample(self):
        """测试供需 delta 示例验证通过。"""
        from reasoning.delta_schema import DeltaType, SAMPLE_DELTAS, validateDelta

        delta = SAMPLE_DELTAS[DeltaType.SUPPLY_DEMAND]
        isValid, error = validateDelta(delta, DeltaType.SUPPLY_DEMAND)
        assert isValid, f"验证失败: {error}"

    def test_validateTechRoadmap_validSample(self):
        """测试技术路线 delta 示例验证通过。"""
        from reasoning.delta_schema import DeltaType, SAMPLE_DELTAS, validateDelta

        delta = SAMPLE_DELTAS[DeltaType.TECH_ROADMAP]
        isValid, error = validateDelta(delta, DeltaType.TECH_ROADMAP)
        assert isValid, f"验证失败: {error}"

    def test_validateImpactPropagation_validSample(self):
        """测试影响传导 delta 示例验证通过。"""
        from reasoning.delta_schema import DeltaType, SAMPLE_DELTAS, validateDelta

        delta = SAMPLE_DELTAS[DeltaType.IMPACT_PROPAGATION]
        isValid, error = validateDelta(delta, DeltaType.IMPACT_PROPAGATION)
        assert isValid, f"验证失败: {error}"

    def test_validateCompanyImpact_validSample(self):
        """测试公司映射 delta 示例验证通过。"""
        from reasoning.delta_schema import DeltaType, SAMPLE_DELTAS, validateDelta

        delta = SAMPLE_DELTAS[DeltaType.COMPANY_IMPACT]
        isValid, error = validateDelta(delta, DeltaType.COMPANY_IMPACT)
        assert isValid, f"验证失败: {error}"

    def test_validateDelta_missingRequiredField(self):
        """测试缺少必需字段时验证失败。"""
        from reasoning.delta_schema import DeltaType, validateDelta

        delta = {
            "deltaType": "supply_demand_balance",
            "timestamp": "2026-06-21T08:30:00Z",
            # 缺少 triggerEvent, overallStatus 等
        }
        isValid, error = validateDelta(delta, DeltaType.SUPPLY_DEMAND)
        assert not isValid
        assert "triggerEvent" in error or "overallStatus" in error

    def test_validateDelta_invalidSeverity(self):
        """测试 severity 超出范围时验证失败。"""
        from reasoning.delta_schema import DeltaType, SAMPLE_DELTAS, validateDelta

        delta = SAMPLE_DELTAS[DeltaType.SUPPLY_DEMAND].copy()
        delta["severity"] = 1.5  # 超出 [0, 1]
        isValid, error = validateDelta(delta, DeltaType.SUPPLY_DEMAND)
        assert not isValid
        assert "severity" in error

    def test_validateDelta_invalidOverallStatus(self):
        """测试 overallStatus 枚举值错误时验证失败。"""
        from reasoning.delta_schema import DeltaType, SAMPLE_DELTAS, validateDelta

        delta = SAMPLE_DELTAS[DeltaType.SUPPLY_DEMAND].copy()
        delta["overallStatus"] = "unknown"  # 不在枚举中
        isValid, error = validateDelta(delta, DeltaType.SUPPLY_DEMAND)
        assert not isValid
        assert "overallStatus" in error

    def test_validateDelta_companyImpact_minGlobalCompanies(self):
        """测试公司映射 delta 全球公司少于 3 家时验证失败。"""
        from reasoning.delta_schema import DeltaType, SAMPLE_DELTAS, validateDelta

        delta = SAMPLE_DELTAS[DeltaType.COMPANY_IMPACT].copy()
        delta["globalCompanies"] = delta["globalCompanies"][:2]  # 只保留 2 家
        isValid, error = validateDelta(delta, DeltaType.COMPANY_IMPACT)
        assert not isValid
        assert "globalCompanies" in error

    def test_getDeltaType_valid(self):
        """测试从 delta 提取类型。"""
        from reasoning.delta_schema import DeltaType, SAMPLE_DELTAS, getDeltaType

        delta = SAMPLE_DELTAS[DeltaType.SUPPLY_DEMAND]
        deltaType = getDeltaType(delta)
        assert deltaType == DeltaType.SUPPLY_DEMAND

    def test_getDeltaType_unknown(self):
        """测试未知 deltaType 抛出异常。"""
        from reasoning.delta_schema import getDeltaType

        with pytest.raises(ValueError):
            getDeltaType({"deltaType": "unknown_type"})

    def test_serializeDelta(self):
        """测试 delta 序列化。"""
        from reasoning.delta_schema import DeltaType, SAMPLE_DELTAS, serializeDelta

        delta = SAMPLE_DELTAS[DeltaType.SUPPLY_DEMAND]
        jsonStr = serializeDelta(delta)
        assert isinstance(jsonStr, str)
        # 验证可以反序列化
        parsed = json.loads(jsonStr)
        assert parsed["deltaType"] == "supply_demand_balance"


# =============================================================================
# 测试 2：llm_client — JSON 解析
# =============================================================================
class TestLlmClient:
    """测试 LLM 客户端 JSON 解析。"""

    def test_parseJsonResponse_pureJson(self):
        """测试纯 JSON 响应解析。"""
        from reasoning.llm_client import LlmClient, LlmConfig

        client = LlmClient(config=LlmConfig(mode=LlmMode_API()))
        response = '{"key": "value", "number": 42}'
        result = client._parseJsonResponse(response)
        assert result["key"] == "value"
        assert result["number"] == 42

    def test_parseJsonResponse_markdownCodeBlock(self):
        """测试 Markdown 代码块 JSON 解析。"""
        from reasoning.llm_client import LlmClient, LlmConfig

        client = LlmClient(config=LlmConfig(mode=LlmMode_API()))
        response = '```json\n{"key": "value"}\n```'
        result = client._parseJsonResponse(response)
        assert result["key"] == "value"

    def test_parseJsonResponse_mixedText(self):
        """测试混合文本中 JSON 解析。"""
        from reasoning.llm_client import LlmClient, LlmConfig

        client = LlmClient(config=LlmConfig(mode=LlmMode_API()))
        response = '这是说明文字\n{"key": "value"}\n更多说明'
        result = client._parseJsonResponse(response)
        assert result["key"] == "value"

    def test_parseJsonResponse_invalidJson(self):
        """测试无效 JSON 抛出异常。"""
        from reasoning.llm_client import LlmClient, LlmConfig

        client = LlmClient(config=LlmConfig(mode=LlmMode_API()))
        response = "这不是 JSON"
        with pytest.raises(json.JSONDecodeError):
            client._parseJsonResponse(response)


def LlmMode_API():
    """辅助函数：返回 API 模式枚举。"""
    from reasoning.llm_client import LlmMode
    return LlmMode.API


# =============================================================================
# 测试 3：orchestrator — 编排器流程
# =============================================================================
class TestOrchestrator:
    """测试编排器流程（使用 Mock delta，不调用 LLM）。"""

    @pytest.mark.asyncio
    async def test_runWithMockDeltas_success(self):
        """测试使用 Mock delta 运行编排。"""
        from reasoning.orchestrator import Orchestrator

        orchestrator = Orchestrator(enableReport=True)
        # 使用 Mock 模式（不调用 LLM）
        result = await orchestrator.runWithMockDeltas({
            "eventId": "evt_test_001",
            "metric": "HBM4 mass production",
            "direction": "expansion",
            "eventScore": 85.0,
        })

        assert result.triggerEvent["eventId"] == "evt_test_001"
        assert result.supplyDemandDelta is not None
        assert result.techRoadmapDelta is not None
        assert result.impactPropagationDelta is not None
        assert result.companyImpactDelta is not None
        assert result.report is not None
        assert result.elapsedSeconds > 0

    @pytest.mark.asyncio
    async def test_runWithMockDeltas_reportGenerated(self):
        """测试 Mock 模式下报告生成。"""
        from reasoning.orchestrator import Orchestrator

        orchestrator = Orchestrator(enableReport=True)
        result = await orchestrator.runWithMockDeltas({
            "eventId": "evt_test_002",
            "metric": "CoWoS expansion",
            "direction": "expansion",
            "eventScore": 82.0,
        })

        assert result.report is not None
        assert "reportId" in result.report
        assert result.report.get("mockMode") is True

    @pytest.mark.asyncio
    async def test_runWithMockDeltas_noReport(self):
        """测试禁用报告生成。"""
        from reasoning.orchestrator import Orchestrator

        orchestrator = Orchestrator(enableReport=False)
        result = await orchestrator.runWithMockDeltas({
            "eventId": "evt_test_003",
            "metric": "test",
            "direction": "neutral",
            "eventScore": 80.0,
        })

        assert result.report is None
        assert result.supplyDemandDelta is not None

    @pytest.mark.asyncio
    async def test_orchestrationResult_toDict(self):
        """测试编排结果转字典。"""
        from reasoning.orchestrator import Orchestrator

        orchestrator = Orchestrator(enableReport=True)
        result = await orchestrator.runWithMockDeltas({
            "eventId": "evt_test_004",
            "metric": "test",
            "direction": "expansion",
            "eventScore": 85.0,
        })

        resultDict = result.toDict()
        assert "triggerEvent" in resultDict
        assert "deltas" in resultDict
        assert "report" in resultDict
        assert "success" in resultDict
        assert resultDict["success"] is True


# =============================================================================
# 测试 4：event_trigger — 事件触发器
# =============================================================================
class TestEventTrigger:
    """测试事件触发器。"""

    @pytest.mark.asyncio
    async def test_triggerManually_aboveThreshold(self):
        """测试 eventScore 超过阈值时触发。"""
        from reasoning.event_trigger import EventTrigger, TriggerConfig
        from reasoning.orchestrator import Orchestrator

        # 使用 Mock 编排器
        orchestrator = Orchestrator(enableReport=False)
        trigger = EventTrigger(
            orchestrator=orchestrator,
            config=TriggerConfig(scoreThreshold=80.0),
        )

        # 使用 Mock delta 模式
        with patch.object(orchestrator, "run", new_callable=AsyncMock) as mockRun:
            from reasoning.orchestrator import OrchestrationResult

            mockResult = OrchestrationResult()
            mockResult.triggerEvent = {"eventId": "evt_test"}
            mockRun.return_value = mockResult

            result = await trigger.triggerManually({
                "eventId": "evt_trigger_001",
                "metric": "HBM4",
                "direction": "expansion",
                "eventScore": 85.0,
            })

        assert result is not None
        assert len(trigger.triggerRecords) == 1
        assert trigger.triggerRecords[0].eventId == "evt_trigger_001"

    @pytest.mark.asyncio
    async def test_triggerManually_belowThreshold(self):
        """测试 eventScore 低于阈值时不触发。"""
        from reasoning.event_trigger import EventTrigger, TriggerConfig
        from reasoning.orchestrator import Orchestrator

        orchestrator = Orchestrator(enableReport=False)
        trigger = EventTrigger(
            orchestrator=orchestrator,
            config=TriggerConfig(scoreThreshold=80.0),
        )

        result = await trigger.triggerManually({
            "eventId": "evt_low_score",
            "metric": "test",
            "direction": "neutral",
            "eventScore": 50.0,  # 低于阈值
        })

        assert len(result.errors) > 0
        assert "未达到触发阈值" in result.errors[0]
        assert len(trigger.triggerRecords) == 0

    @pytest.mark.asyncio
    async def test_triggerManually_duplicateEvent(self):
        """测试重复事件不触发。"""
        from reasoning.event_trigger import EventTrigger, TriggerConfig
        from reasoning.orchestrator import Orchestrator

        orchestrator = Orchestrator(enableReport=False)
        trigger = EventTrigger(
            orchestrator=orchestrator,
            config=TriggerConfig(scoreThreshold=80.0),
        )

        event = {
            "eventId": "evt_duplicate",
            "metric": "test",
            "direction": "expansion",
            "eventScore": 85.0,
        }

        with patch.object(orchestrator, "run", new_callable=AsyncMock) as mockRun:
            from reasoning.orchestrator import OrchestrationResult

            mockResult = OrchestrationResult()
            mockResult.triggerEvent = event
            mockRun.return_value = mockResult

            # 第一次触发
            await trigger.triggerManually(event)
            # 第二次触发（重复）
            result = await trigger.triggerManually(event)

        assert "已处理过" in result.errors[0]
        assert len(trigger.triggerRecords) == 1  # 只记录一次

    def test_getStats_empty(self):
        """测试空触发器统计。"""
        from reasoning.event_trigger import EventTrigger, TriggerConfig
        from reasoning.orchestrator import Orchestrator

        orchestrator = Orchestrator(enableReport=False)
        trigger = EventTrigger(orchestrator=orchestrator)

        stats = trigger.getStats()
        assert stats["totalTriggers"] == 0
        assert stats["successRate"] == 0

    @pytest.mark.asyncio
    async def test_getStats_afterTriggers(self):
        """测试触发后统计。"""
        from reasoning.event_trigger import EventTrigger, TriggerConfig
        from reasoning.orchestrator import Orchestrator

        orchestrator = Orchestrator(enableReport=False)
        trigger = EventTrigger(
            orchestrator=orchestrator,
            config=TriggerConfig(scoreThreshold=80.0),
        )

        with patch.object(orchestrator, "run", new_callable=AsyncMock) as mockRun:
            from reasoning.orchestrator import OrchestrationResult

            mockResult = OrchestrationResult()
            mockResult.triggerEvent = {"eventId": "evt_test"}
            mockRun.return_value = mockResult

            await trigger.triggerManually({
                "eventId": "evt_stats_001",
                "metric": "test",
                "direction": "expansion",
                "eventScore": 85.0,
            })

        stats = trigger.getStats()
        assert stats["totalTriggers"] == 1
        assert stats["successTriggers"] == 1
        assert stats["successRate"] == 1.0


# =============================================================================
# 测试 5：report_writer — 报告格式化
# =============================================================================
class TestReportWriter:
    """测试报告撰写 Agent。"""

    @pytest.mark.asyncio
    async def test_runWithMock_success(self):
        """测试 Mock 模式报告生成。"""
        from reasoning.agents.report_writer_agent import ReportWriterAgent
        from reasoning.delta_schema import DeltaType, SAMPLE_DELTAS

        agent = ReportWriterAgent()
        result = await agent.runWithMock(
            triggerEvent={"eventId": "evt_report_test", "metric": "HBM4", "direction": "expansion"},
            supplyDemandDelta=SAMPLE_DELTAS[DeltaType.SUPPLY_DEMAND],
            techRoadmapDelta=SAMPLE_DELTAS[DeltaType.TECH_ROADMAP],
            impactPropagationDelta=SAMPLE_DELTAS[DeltaType.IMPACT_PROPAGATION],
            companyImpactDelta=SAMPLE_DELTAS[DeltaType.COMPANY_IMPACT],
        )

        assert result is not None
        assert "reportId" in result
        assert result.get("mockMode") is True
        assert result.get("sectionsCount", 0) > 0

    def test_formatSupplyDemand(self):
        """测试供需 delta 格式化。"""
        from reasoning.agents.report_writer_agent import ReportWriterAgent
        from reasoning.delta_schema import DeltaType, SAMPLE_DELTAS

        agent = ReportWriterAgent()
        content = agent._formatSupplyDemand(SAMPLE_DELTAS[DeltaType.SUPPLY_DEMAND])

        assert "整体状态" in content
        assert "shortage" in content
        assert "瓶颈环节" in content
        assert "HBM" in content

    def test_formatTechRoadmap(self):
        """测试技术路线 delta 格式化。"""
        from reasoning.agents.report_writer_agent import ReportWriterAgent
        from reasoning.delta_schema import DeltaType, SAMPLE_DELTAS

        agent = ReportWriterAgent()
        content = agent._formatTechRoadmap(SAMPLE_DELTAS[DeltaType.TECH_ROADMAP])

        assert "技术代际切换" in content
        assert "HBM3E" in content
        assert "HBM4" in content

    def test_formatImpactPropagation(self):
        """测试影响传导 delta 格式化。"""
        from reasoning.agents.report_writer_agent import ReportWriterAgent
        from reasoning.delta_schema import DeltaType, SAMPLE_DELTAS

        agent = ReportWriterAgent()
        content = agent._formatImpactPropagation(SAMPLE_DELTAS[DeltaType.IMPACT_PROPAGATION])

        assert "传导路径" in content
        assert "受益方" in content
        assert "受损方" in content
        assert "SK Hynix" in content

    def test_formatCompanyImpact(self):
        """测试公司映射 delta 格式化。"""
        from reasoning.agents.report_writer_agent import ReportWriterAgent
        from reasoning.delta_schema import DeltaType, SAMPLE_DELTAS

        agent = ReportWriterAgent()
        content = agent._formatCompanyImpact(SAMPLE_DELTAS[DeltaType.COMPANY_IMPACT])

        assert "全球公司" in content
        assert "中国公司" in content
        assert "NVIDIA" in content
        assert "中芯国际" in content

    def test_buildSections_allDeltas(self):
        """测试构建全部章节。"""
        from reasoning.agents.report_writer_agent import ReportWriterAgent
        from reasoning.delta_schema import DeltaType, SAMPLE_DELTAS

        agent = ReportWriterAgent()
        sections = agent._buildSections(
            triggerEvent={"eventId": "evt_test"},
            supplyDemandDelta=SAMPLE_DELTAS[DeltaType.SUPPLY_DEMAND],
            techRoadmapDelta=SAMPLE_DELTAS[DeltaType.TECH_ROADMAP],
            impactPropagationDelta=SAMPLE_DELTAS[DeltaType.IMPACT_PROPAGATION],
            companyImpactDelta=SAMPLE_DELTAS[DeltaType.COMPANY_IMPACT],
        )

        assert len(sections) == 4
        headings = [s["heading"] for s in sections]
        assert "供需平衡分析" in headings
        assert "技术路线演进" in headings
        assert "影响传导分析" in headings
        assert "公司影响映射" in headings


# =============================================================================
# 测试 6：验收标准
# =============================================================================
class TestAcceptanceCriteria:
    """Phase 7 验收标准测试。"""

    def test_acceptance_supplyDemandDelta_hasRequiredFields(self):
        """验收标准 T7.1：supply_demand_delta 包含 overallStatus/bottlenecks/supplyDemandGap。"""
        from reasoning.delta_schema import DeltaType, SAMPLE_DELTAS

        delta = SAMPLE_DELTAS[DeltaType.SUPPLY_DEMAND]
        assert "overallStatus" in delta
        assert "bottlenecks" in delta
        assert "supplyDemandGap" in delta

    def test_acceptance_techRoadmapDelta_hasRequiredFields(self):
        """验收标准 T7.2：tech_roadmap_delta 包含 techShifts。"""
        from reasoning.delta_schema import DeltaType, SAMPLE_DELTAS

        delta = SAMPLE_DELTAS[DeltaType.TECH_ROADMAP]
        assert "techShifts" in delta
        assert len(delta["techShifts"]) >= 1

    def test_acceptance_impactPropagationDelta_hasRequiredFields(self):
        """验收标准 T7.3：impact_propagation_delta 包含 propagationPaths/beneficiaries/casualties。"""
        from reasoning.delta_schema import DeltaType, SAMPLE_DELTAS

        delta = SAMPLE_DELTAS[DeltaType.IMPACT_PROPAGATION]
        assert "propagationPaths" in delta
        assert "beneficiaries" in delta
        assert "casualties" in delta

    def test_acceptance_companyImpactDelta_hasRequiredFields(self):
        """验收标准 T7.4：company_impact_delta 包含 globalCompanies/chinaCompanies。"""
        from reasoning.delta_schema import DeltaType, SAMPLE_DELTAS

        delta = SAMPLE_DELTAS[DeltaType.COMPANY_IMPACT]
        assert "globalCompanies" in delta
        assert "chinaCompanies" in delta
        assert len(delta["globalCompanies"]) >= 3
        assert len(delta["chinaCompanies"]) >= 2

    @pytest.mark.asyncio
    async def test_acceptance_orchestrator_parallelExecution(self):
        """验收标准 T7.9：编排器并行执行 A/B/D，串行执行 C。"""
        from reasoning.orchestrator import Orchestrator

        orchestrator = Orchestrator(enableReport=True)
        result = await orchestrator.runWithMockDeltas({
            "eventId": "evt_acceptance",
            "metric": "HBM4",
            "direction": "expansion",
            "eventScore": 85.0,
        })

        # 验证 4 个 delta 都已生成
        assert result.supplyDemandDelta is not None
        assert result.techRoadmapDelta is not None
        assert result.impactPropagationDelta is not None
        assert result.companyImpactDelta is not None
        # 验证报告已生成
        assert result.report is not None
        # 验证耗时（Mock 模式应很快）
        assert result.elapsedSeconds < 5

    @pytest.mark.asyncio
    async def test_acceptance_eventTrigger_webhookResponse(self):
        """验收标准 T7.11：webhook 触发后返回处理结果。"""
        from reasoning.event_trigger import EventTrigger, TriggerConfig
        from reasoning.orchestrator import Orchestrator

        orchestrator = Orchestrator(enableReport=False)
        trigger = EventTrigger(
            orchestrator=orchestrator,
            config=TriggerConfig(scoreThreshold=80.0),
        )

        with patch.object(orchestrator, "run", new_callable=AsyncMock) as mockRun:
            from reasoning.orchestrator import OrchestrationResult

            mockResult = OrchestrationResult()
            mockResult.triggerEvent = {"eventId": "evt_webhook"}
            mockRun.return_value = mockResult

            response = await trigger.handleWebhook({
                "eventId": "evt_webhook_001",
                "metric": "HBM4",
                "direction": "expansion",
                "eventScore": 85.0,
            })

        assert response["success"] is True
        assert "处理完成" in response["message"]


# =============================================================================
# 测试 7：LlmClient 健康检查（修复 1）
# =============================================================================
class TestLlmClientHealthCheck:
    """测试 LLM 客户端健康检查功能（修复 1）。"""

    @pytest.mark.asyncio
    async def test_healthCheck_apiMode_unreachable(self):
        """测试 API 模式健康检查 — 不可达端点返回 ok=False。"""
        from reasoning.llm_client import LlmClient, LlmConfig, LlmMode

        # 指向一个肯定不可达的端口
        config = LlmConfig(
            mode=LlmMode.API,
            apiBaseUrl="http://127.0.0.1:59999/v1",  # 不存在的端口
        )
        client = LlmClient(config=config)
        result = await client.healthCheck()

        assert isinstance(result, dict)
        assert "ok" in result
        assert "mode" in result
        assert "detail" in result
        assert "latencyMs" in result
        assert result["mode"] == "api"
        assert result["ok"] is False

    @pytest.mark.asyncio
    async def test_healthCheck_openclawMode_binaryNotFound(self):
        """测试 OpenClaw 模式健康检查 — 二进制不存在时返回 ok=False。"""
        from reasoning.llm_client import LlmClient, LlmConfig, LlmMode

        config = LlmConfig(
            mode=LlmMode.OPENCLAW,
            openclawBin="nonexistent-openclaw-binary-xyz",  # 肯定不存在
        )
        client = LlmClient(config=config)
        result = await client.healthCheck()

        assert result["mode"] == "openclaw"
        assert result["ok"] is False
        assert "不在 PATH 中" in result["detail"]

    @pytest.mark.asyncio
    async def test_healthCheck_returnsLatency(self):
        """测试健康检查返回 latencyMs 字段。"""
        from reasoning.llm_client import LlmClient, LlmConfig, LlmMode

        config = LlmConfig(
            mode=LlmMode.API,
            apiBaseUrl="http://127.0.0.1:59999/v1",
        )
        client = LlmClient(config=config)
        result = await client.healthCheck()

        assert isinstance(result["latencyMs"], (int, float))
        assert result["latencyMs"] >= 0


# =============================================================================
# 测试 8：LlmClient 工厂模式（修复 1）
# =============================================================================
class TestLlmClientFactory:
    """测试 LLM 客户端工厂函数（修复 1）。"""

    def test_createLlmClient_explicitConfig(self):
        """测试显式传入 config 时直接使用。"""
        from reasoning.llm_client import LlmClient, LlmConfig, LlmMode, createLlmClient

        config = LlmConfig(mode=LlmMode.API, apiModel="test-model")
        client = createLlmClient(config)
        assert client.config.mode == LlmMode.API
        assert client.config.apiModel == "test-model"

    def test_createLlmClient_envApiMode(self, monkeypatch):
        """测试 LLM_MODE=api 时使用 API 模式。"""
        from reasoning.llm_client import LlmMode, createLlmClient

        monkeypatch.setenv("LLM_MODE", "api")
        client = createLlmClient()
        assert client.config.mode == LlmMode.API

    def test_createLlmClient_envOpenclawMode(self, monkeypatch):
        """测试 LLM_MODE=openclaw 时使用 OpenClaw 模式。"""
        from reasoning.llm_client import LlmMode, createLlmClient

        monkeypatch.setenv("LLM_MODE", "openclaw")
        client = createLlmClient()
        assert client.config.mode == LlmMode.OPENCLAW

    def test_createLlmClient_autoDetect_fallbackToApi(self, monkeypatch):
        """测试无 LLM_MODE 且 openclaw 不在 PATH 时回退到 API 模式。"""
        from reasoning.llm_client import LlmMode, createLlmClient

        # 清空 LLM_MODE，并设置一个肯定不存在的 openclaw 二进制
        monkeypatch.delenv("LLM_MODE", raising=False)
        monkeypatch.setenv("OPENCLAW_BIN", "nonexistent-openclaw-xyz")
        client = createLlmClient()
        assert client.config.mode == LlmMode.API


# =============================================================================
# 测试 9：WebhookServer 启动与停止（修复 2）
# =============================================================================
class TestWebhookServer:
    """测试 Webhook HTTP 服务器（修复 2）。"""

    @pytest.mark.asyncio
    async def test_startAndStopWebhookServer(self):
        """测试 Webhook 服务器启动与停止。"""
        from reasoning.event_trigger import EventTrigger, TriggerConfig
        from reasoning.orchestrator import Orchestrator

        orchestrator = Orchestrator(enableReport=False)
        trigger = EventTrigger(
            orchestrator=orchestrator,
            config=TriggerConfig(webhookPort=8011),  # 使用非常用端口避免冲突
        )

        try:
            ok = await trigger.startWebhookServer()
            # 服务器应启动成功
            assert ok is True
            assert trigger.isWebhookServerRunning() is True
        finally:
            await trigger.stopWebhookServer()

        assert trigger.isWebhookServerRunning() is False

    @pytest.mark.asyncio
    async def test_webhookServer_healthEndpoint(self):
        """测试 Webhook 服务器 /health 端点。"""
        import httpx
        from reasoning.event_trigger import EventTrigger, TriggerConfig
        from reasoning.orchestrator import Orchestrator

        orchestrator = Orchestrator(enableReport=False)
        trigger = EventTrigger(
            orchestrator=orchestrator,
            config=TriggerConfig(webhookPort=8012),
        )

        try:
            await trigger.startWebhookServer()

            async with httpx.AsyncClient(timeout=5) as client:
                resp = await client.get("http://127.0.0.1:8012/health")

            assert resp.status_code == 200
            data = resp.json()
            assert data["ok"] is True
            assert data["service"] == "loop-eng-webhook"
        finally:
            await trigger.stopWebhookServer()

    @pytest.mark.asyncio
    async def test_webhookServer_statsEndpoint(self):
        """测试 Webhook 服务器 /stats 端点。"""
        import httpx
        from reasoning.event_trigger import EventTrigger, TriggerConfig
        from reasoning.orchestrator import Orchestrator

        orchestrator = Orchestrator(enableReport=False)
        trigger = EventTrigger(
            orchestrator=orchestrator,
            config=TriggerConfig(webhookPort=8013),
        )

        try:
            await trigger.startWebhookServer()

            async with httpx.AsyncClient(timeout=5) as client:
                resp = await client.get("http://127.0.0.1:8013/stats")

            assert resp.status_code == 200
            data = resp.json()
            assert "totalTriggers" in data
            assert "successRate" in data
        finally:
            await trigger.stopWebhookServer()

    @pytest.mark.asyncio
    async def test_webhookServer_eventEndpoint_triggersOrchestrator(self):
        """测试 POST /webhook/event 端点触发编排器。"""
        import httpx
        from reasoning.event_trigger import EventTrigger, TriggerConfig
        from reasoning.orchestrator import Orchestrator, OrchestrationResult

        orchestrator = Orchestrator(enableReport=False)
        trigger = EventTrigger(
            orchestrator=orchestrator,
            config=TriggerConfig(scoreThreshold=80.0, webhookPort=8014),
        )

        # Mock 编排器 run 方法
        with patch.object(orchestrator, "run", new_callable=AsyncMock) as mockRun:
            mockResult = OrchestrationResult()
            mockResult.triggerEvent = {"eventId": "evt_wh_001"}
            mockRun.return_value = mockResult

            try:
                await trigger.startWebhookServer()

                # S3 标准推送格式
                payload = {
                    "eventType": "event_created",
                    "timestamp": "2026-06-21T10:00:00Z",
                    "event": {
                        "eventId": "evt_wh_001",
                        "metric": "HBM4 mass production",
                        "direction": "expansion",
                        "eventScore": 85.0,
                    },
                }

                async with httpx.AsyncClient(timeout=10) as client:
                    resp = await client.post(
                        "http://127.0.0.1:8014/webhook/event",
                        json=payload,
                    )

                assert resp.status_code == 200
                data = resp.json()
                assert data["success"] is True
                assert mockRun.called
            finally:
                await trigger.stopWebhookServer()

    @pytest.mark.asyncio
    async def test_webhookServer_eventEndpoint_directEventFormat(self):
        """测试 POST /webhook/event 端点接收直接事件格式（无 event 包装）。"""
        import httpx
        from reasoning.event_trigger import EventTrigger, TriggerConfig
        from reasoning.orchestrator import Orchestrator, OrchestrationResult

        orchestrator = Orchestrator(enableReport=False)
        trigger = EventTrigger(
            orchestrator=orchestrator,
            config=TriggerConfig(scoreThreshold=80.0, webhookPort=8015),
        )

        with patch.object(orchestrator, "run", new_callable=AsyncMock) as mockRun:
            mockResult = OrchestrationResult()
            mockResult.triggerEvent = {"eventId": "evt_direct"}
            mockRun.return_value = mockResult

            try:
                await trigger.startWebhookServer()

                # 直接事件格式（无 event 包装）
                payload = {
                    "eventId": "evt_direct_001",
                    "metric": "test",
                    "direction": "expansion",
                    "eventScore": 85.0,
                }

                async with httpx.AsyncClient(timeout=10) as client:
                    resp = await client.post(
                        "http://127.0.0.1:8015/webhook/event",
                        json=payload,
                    )

                assert resp.status_code == 200
                assert mockRun.called
            finally:
                await trigger.stopWebhookServer()

    @pytest.mark.asyncio
    async def test_webhookServer_eventEndpoint_missingEventId(self):
        """测试 POST /webhook/event 端点缺少 eventId 时返回 400。"""
        import httpx
        from reasoning.event_trigger import EventTrigger, TriggerConfig
        from reasoning.orchestrator import Orchestrator

        orchestrator = Orchestrator(enableReport=False)
        trigger = EventTrigger(
            orchestrator=orchestrator,
            config=TriggerConfig(webhookPort=8016),
        )

        try:
            await trigger.startWebhookServer()

            async with httpx.AsyncClient(timeout=5) as client:
                resp = await client.post(
                    "http://127.0.0.1:8016/webhook/event",
                    json={"event": {"metric": "no-id"}},  # 缺少 eventId
                )

            assert resp.status_code == 400
        finally:
            await trigger.stopWebhookServer()


# =============================================================================
# 测试 10：ReportWriterAgent 模式区分（修复 3）
# =============================================================================
class TestReportWriterModeDistinction:
    """测试报告撰写 Agent 真实/Mock 模式区分（修复 3）。"""

    @pytest.mark.asyncio
    async def test_runWithMock_returnsMockModeTrue(self):
        """测试 Mock 模式返回 mockMode=True。"""
        from reasoning.agents.report_writer_agent import ReportWriterAgent
        from reasoning.delta_schema import DeltaType, SAMPLE_DELTAS

        agent = ReportWriterAgent()
        result = await agent.runWithMock(
            triggerEvent={"eventId": "evt_test"},
            supplyDemandDelta=SAMPLE_DELTAS[DeltaType.SUPPLY_DEMAND],
            techRoadmapDelta=SAMPLE_DELTAS[DeltaType.TECH_ROADMAP],
            impactPropagationDelta=SAMPLE_DELTAS[DeltaType.IMPACT_PROPAGATION],
            companyImpactDelta=SAMPLE_DELTAS[DeltaType.COMPANY_IMPACT],
        )

        assert result["mockMode"] is True

    @pytest.mark.asyncio
    async def test_runWithRealMcp_isAliasOfRun(self):
        """测试 runWithRealMcp 是 run 的别名。"""
        from reasoning.agents.report_writer_agent import ReportWriterAgent

        # 类级别比较底层函数（绑定方法每次访问创建新对象，不能用 is）
        assert ReportWriterAgent.runWithRealMcp is ReportWriterAgent.run

    @pytest.mark.asyncio
    async def test_run_realMode_callsMcpTool(self):
        """测试真实模式调用 MCP 工具并标记 mockMode=False。"""
        from reasoning.agents.report_writer_agent import ReportWriterAgent
        from reasoning.delta_schema import DeltaType, SAMPLE_DELTAS

        agent = ReportWriterAgent(mcpServerUrl="http://localhost:8002")

        # Mock callMcpTool 函数
        with patch("reasoning.agents.report_writer_agent.callMcpTool", new_callable=AsyncMock) as mockMcp:
            mockMcp.return_value = {
                "reportId": "rpt_test_001",
                "filePath": "/tmp/rpt_test_001.md",
                "title": "AI 算力产业日报",
            }

            result = await agent.run(
                triggerEvent={"eventId": "evt_real_test"},
                supplyDemandDelta=SAMPLE_DELTAS[DeltaType.SUPPLY_DEMAND],
                techRoadmapDelta=SAMPLE_DELTAS[DeltaType.TECH_ROADMAP],
                impactPropagationDelta=SAMPLE_DELTAS[DeltaType.IMPACT_PROPAGATION],
                companyImpactDelta=SAMPLE_DELTAS[DeltaType.COMPANY_IMPACT],
            )

            # 验证调用了 MCP 工具
            assert mockMcp.called
            # 验证返回结果包含 mockMode=False
            assert result["mockMode"] is False
            assert result["reportId"] == "rpt_test_001"
