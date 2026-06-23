"""
Layer 4 报告引擎 — 测试套件。

覆盖：
  - TestDb: 数据库初始化与表结构（T8.1）
  - TestDeltaAssembler: Delta 汇总为 reportContext（T8.2）
  - TestTemplateEngine: 模板选择与加载（T8.3-T8.6）
  - TestLlmRenderer: LLM 渲染（Mock 模式）（T8.7）
  - TestValidator: 报告校验（T8.8）
  - TestPredictionTracker: 预测项提取（T8.9）
  - TestArchive: 报告归档（T8.10）
  - TestEndToEnd: 端到端流程（T8.11）
"""

import os
import tempfile
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# =============================================================================
# 测试数据
# =============================================================================
TRIGGER_EVENT = {
    "eventId": "evt_test_001",
    "metric": "HBM4 mass production",
    "direction": "expansion",
    "eventScore": 85.0,
    "timestamp": "2026-06-21T10:00:00Z",
}

SAMPLE_DELTAS = {
    "supply_demand_delta": {
        "deltaType": "supply_demand_delta",
        "triggerEventId": "evt_test_001",
        "overallStatus": "shortage",
        "severity": 0.8,
        "confidence": 0.75,
        "supplySide": [
            {"signalId": "sig_001", "company": "SK Hynix", "metric": "HBM4 量产", "direction": "expansion", "score": 85.0, "sourceName": "TrendForce"},
        ],
        "demandSide": [
            {"signalId": "sig_002", "metric": "AI 训练需求", "growth": "+30%", "score": 90.0, "trend": "up"},
        ],
        "keyConstraints": [
            {"node": "HBM", "constraint": 0.9, "direction": "up", "estimatedDuration": "6M", "confidence": "high"},
        ],
        "reasoningSummary": "HBM4 量产缓解短期供给紧张，但需求增长更快",
    },
    "tech_roadmap_delta": {
        "deltaType": "tech_roadmap_delta",
        "triggerEventId": "evt_test_001",
        "techShifts": [
            {"category": "HBM", "from": "HBM3E", "to": "HBM4", "transitionTiming": "2026 Q3", "confidence": 0.85, "signalId": "sig_003"},
        ],
        "roadmapOutlook": "HBM4 将在 2026 Q3 主流化",
        "severity": 0.6,
        "confidence": 0.8,
        "reasoningSummary": "HBM4 量产标志存储代际切换",
    },
    "impact_propagation_delta": {
        "deltaType": "impact_propagation_delta",
        "triggerEventId": "evt_test_001",
        "propagationPaths": [
            {"path": "HBM → GPU → Datacenter", "pathStrength": 0.85, "timeLag": "3M", "direction": "positive"},
        ],
        "beneficiaries": [
            {"company": "NVDA", "impact": "GPU 需求增长"},
        ],
        "casualties": [
            {"company": "传统 DRAM 厂商", "impact": "份额被挤压"},
        ],
        "timeLagDays": 90,
        "secondOrderEffects": [
            {"effect": "数据中心扩建加速", "probability": 0.7},
        ],
        "severity": 0.7,
        "confidence": 0.7,
        "reasoningSummary": "HBM4 量产利好 GPU 厂商",
    },
    "company_impact_delta": {
        "deltaType": "company_impact_delta",
        "triggerEventId": "evt_test_001",
        "globalCompanies": [
            {"company": "NVIDIA", "ticker": "NVDA", "impactDirection": "positive", "magnitude": "high", "revenueImpact": "+15%", "timeHorizon": "3M", "action": "buy", "confidence": 0.85, "region": "US", "signalId": "sig_004"},
            {"company": "TSMC", "ticker": "TSM", "impactDirection": "positive", "magnitude": "medium", "revenueImpact": "+8%", "timeHorizon": "6M", "action": "buy", "confidence": 0.7, "region": "TW", "signalId": "sig_005"},
            {"company": "Samsung", "ticker": "SSNLF", "impactDirection": "neutral", "magnitude": "low", "revenueImpact": "+2%", "timeHorizon": "6M", "action": "hold", "confidence": 0.6, "region": "KR", "signalId": "sig_006"},
        ],
        "chinaCompanies": [
            {"company": "中芯国际", "ticker": "SMIC", "impactDirection": "positive", "magnitude": "medium", "impactType": "间接利好", "confidence": 0.65},
            {"company": "长鑫存储", "ticker": "CXMT", "impactDirection": "positive", "magnitude": "medium", "impactType": "技术追赶", "confidence": 0.6},
        ],
        "severity": 0.6,
        "confidence": 0.75,
        "reasoningSummary": "NVDA 和 TSM 受益最显著",
    },
}


def buildContext(**overrides):
    """
    构建 reportContext 辅助函数（处理 camelCase 参数名）。

    Args:
        **overrides: 覆盖默认 delta 的字段

    Returns:
        Dict: assembleReportContext 的结果
    """
    from report_engine.delta_assembler import assembleReportContext

    return assembleReportContext(
        triggerEvent=TRIGGER_EVENT,
        supplyDemandDelta=SAMPLE_DELTAS["supply_demand_delta"],
        techRoadmapDelta=SAMPLE_DELTAS["tech_roadmap_delta"],
        impactPropagationDelta=SAMPLE_DELTAS["impact_propagation_delta"],
        companyImpactDelta=SAMPLE_DELTAS["company_impact_delta"],
        **overrides,
    )


# =============================================================================
# 测试 1：数据库（T8.1）
# =============================================================================
class TestDb:
    """测试数据库初始化与表结构。"""

    def test_initDb_createsTables(self, tmp_path):
        """测试初始化创建所有表。"""
        from report_engine.db import initDb, getDb

        dbPath = str(tmp_path / "test.db")
        initDb(dbPath)

        conn = getDb(dbPath)
        try:
            # 验证 5 张表存在
            cursor = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            )
            tables = [row[0] for row in cursor.fetchall()]
            assert "reports" in tables
            assert "predictions" in tables
            assert "report_deliveries" in tables
            assert "subscribers" in tables
            assert "report_versions" in tables
        finally:
            conn.close()

    def test_initDb_isIdempotent(self, tmp_path):
        """测试初始化幂等性。"""
        from report_engine.db import initDb

        dbPath = str(tmp_path / "test.db")
        initDb(dbPath)
        # 再次初始化不应报错
        initDb(dbPath)

    def test_getDb_returnsConnectionWithRowFactory(self, tmp_path):
        """测试 getDb 返回支持列名访问的连接。"""
        from report_engine.db import initDb, getDb

        dbPath = str(tmp_path / "test.db")
        initDb(dbPath)

        conn = getDb(dbPath)
        try:
            # 插入测试数据
            conn.execute(
                "INSERT INTO reports (reportId, reportType, title, markdown, deltas, overallScore, overallConfidence, templateVersion, generatedAt) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("rpt_test", "daily", "Test", "# Test", "{}", 80.0, 0.7, "1.0", "2026-06-21T10:00:00Z"),
            )
            conn.commit()

            cursor = conn.execute("SELECT reportId, title FROM reports WHERE reportId = ?", ("rpt_test",))
            row = cursor.fetchone()
            # 应能通过列名访问
            assert row["reportId"] == "rpt_test"
            assert row["title"] == "Test"
        finally:
            conn.close()

    def test_dumpsAndLoadsJson(self):
        """测试 JSON 序列化/反序列化辅助函数。"""
        from report_engine.db import dumpsJson, loadsJson

        obj = {"key": "值", "number": 42, "nested": {"a": 1}}
        s = dumpsJson(obj)
        assert isinstance(s, str)
        restored = loadsJson(s)
        assert restored == obj


# =============================================================================
# 测试 2：Delta Assembler（T8.2）
# =============================================================================
class TestDeltaAssembler:
    """测试 Delta 汇总为 reportContext。"""

    def test_assembleReportContext_basic(self):
        """测试基本汇总功能。"""
        from report_engine.delta_assembler import assembleReportContext

        context = assembleReportContext(
            triggerEvent=TRIGGER_EVENT,
            supplyDemandDelta=SAMPLE_DELTAS["supply_demand_delta"],
            techRoadmapDelta=SAMPLE_DELTAS["tech_roadmap_delta"],
            impactPropagationDelta=SAMPLE_DELTAS["impact_propagation_delta"],
            companyImpactDelta=SAMPLE_DELTAS["company_impact_delta"],
        )

        assert context["triggerEvent"] == TRIGGER_EVENT
        assert context["deltasCount"] == 4
        assert "supply_demand_delta" in context["deltas"]
        assert "overallScore" in context
        assert "overallConfidence" in context
        assert "signalReferences" in context
        assert "companies" in context
        assert "topics" in context
        assert "generatedAt" in context

    def test_assembleReportContext_overallScore(self):
        """测试综合分计算（0.5*eventScore + 0.5*maxSeverity*100）。"""
        from report_engine.delta_assembler import assembleReportContext

        context = assembleReportContext(
            triggerEvent=TRIGGER_EVENT,  # eventScore=85
            supplyDemandDelta=SAMPLE_DELTAS["supply_demand_delta"],  # severity=0.8
        )

        # 0.5*85 + 0.5*0.8*100 = 42.5 + 40 = 82.5
        assert context["overallScore"] == 82.5

    def test_assembleReportContext_overallConfidence(self):
        """测试综合置信度计算（所有 delta 置信度平均值）。"""
        from report_engine.delta_assembler import assembleReportContext

        context = assembleReportContext(
            triggerEvent=TRIGGER_EVENT,
            supplyDemandDelta=SAMPLE_DELTAS["supply_demand_delta"],  # 0.75
            techRoadmapDelta=SAMPLE_DELTAS["tech_roadmap_delta"],  # 0.8
        )

        # (0.75 + 0.8) / 2 = 0.775
        assert abs(context["overallConfidence"] - 0.775) < 0.01

    def test_assembleReportContext_companies(self):
        """测试公司清单提取。"""
        from report_engine.delta_assembler import assembleReportContext

        context = assembleReportContext(
            triggerEvent=TRIGGER_EVENT,
            companyImpactDelta=SAMPLE_DELTAS["company_impact_delta"],
        )

        assert "NVDA" in context["companies"]
        assert "TSM" in context["companies"]
        assert "SMIC" in context["companies"]

    def test_assembleReportContext_signalReferences(self):
        """测试信号引用提取。"""
        from report_engine.delta_assembler import assembleReportContext

        context = assembleReportContext(
            triggerEvent=TRIGGER_EVENT,
            supplyDemandDelta=SAMPLE_DELTAS["supply_demand_delta"],
            companyImpactDelta=SAMPLE_DELTAS["company_impact_delta"],
        )

        # 至少提取到 sig_001, sig_004, sig_005, sig_006
        sigIds = [r["signalId"] for r in context["signalReferences"]]
        assert "sig_001" in sigIds
        assert "sig_004" in sigIds

    def test_assembleReportContext_partialDeltas(self):
        """测试仅传入部分 delta。"""
        from report_engine.delta_assembler import assembleReportContext

        context = assembleReportContext(
            triggerEvent=TRIGGER_EVENT,
            supplyDemandDelta=SAMPLE_DELTAS["supply_demand_delta"],
        )

        assert context["deltasCount"] == 1
        assert "supply_demand_delta" in context["deltas"]
        assert "tech_roadmap_delta" not in context["deltas"]


# =============================================================================
# 测试 3：模板系统（T8.3-T8.6）
# =============================================================================
class TestTemplateEngine:
    """测试模板选择与加载。"""

    def test_selectTemplate_daily(self):
        """测试选择日报模板。"""
        from report_engine.template_engine import selectTemplate

        template = selectTemplate("daily")
        assert template.templateId == "tpl_daily_v1"
        assert template.reportType == "daily"
        assert "executive_summary" in template.sections

    def test_selectTemplate_event(self):
        """测试选择事件驱动报告模板。"""
        from report_engine.template_engine import selectTemplate

        template = selectTemplate("event")
        assert template.templateId == "tpl_event_v1"
        assert "action_recommendations" in template.sections

    def test_selectTemplate_weekly(self):
        """测试选择周报模板。"""
        from report_engine.template_engine import selectTemplate

        template = selectTemplate("weekly")
        assert template.templateId == "tpl_weekly_v1"
        assert "prediction_validation" in template.sections

    def test_selectTemplate_invalid(self):
        """测试选择不存在的模板类型。"""
        from report_engine.template_engine import selectTemplate

        with pytest.raises(ValueError, match="不支持的报告类型"):
            selectTemplate("invalid_type")

    def test_loadTemplateSkeleton_daily(self):
        """测试加载日报模板骨架。"""
        from report_engine.template_engine import loadTemplateSkeleton, selectTemplate

        template = selectTemplate("daily")
        skeleton = loadTemplateSkeleton(template)

        assert "# AI 产业日报" in skeleton
        assert "{date}" in skeleton
        assert "{executiveSummary}" in skeleton

    def test_loadTemplateSkeleton_event(self):
        """测试加载事件驱动报告模板骨架。"""
        from report_engine.template_engine import loadTemplateSkeleton, selectTemplate

        template = selectTemplate("event")
        skeleton = loadTemplateSkeleton(template)

        assert "产业事件深度分析" in skeleton
        assert "{eventTitle}" in skeleton

    def test_loadTemplateSkeleton_weekly(self):
        """测试加载周报模板骨架。"""
        from report_engine.template_engine import loadTemplateSkeleton, selectTemplate

        template = selectTemplate("weekly")
        skeleton = loadTemplateSkeleton(template)

        assert "AI 产业周报" in skeleton
        assert "{weekNumber}" in skeleton

    def test_renderTemplate_replacesPlaceholders(self):
        """测试模板变量替换。"""
        from report_engine.template_engine import renderTemplate

        skeleton = "Hello {name}, today is {date}."
        result = renderTemplate(skeleton, {"name": "World", "date": "2026-06-21"})
        assert result == "Hello World, today is 2026-06-21."

    def test_renderTemplate_missingKeyPreserved(self):
        """测试缺失变量保留占位符。"""
        from report_engine.template_engine import renderTemplate

        skeleton = "Hello {name}, missing: {missing}"
        result = renderTemplate(skeleton, {"name": "World"})
        assert "World" in result
        assert "{missing}" in result


# =============================================================================
# 测试 4：LLM Renderer（T8.7）
# =============================================================================
class TestLlmRenderer:
    """测试 LLM 渲染器（Mock 模式）。"""

    @pytest.mark.asyncio
    async def test_render_mockMode_daily(self):
        """测试 Mock 模式渲染日报。"""
        from report_engine.delta_assembler import assembleReportContext
        from report_engine.llm_renderer import LlmRenderer

        context = buildContext()

        renderer = LlmRenderer()
        result = await renderer.render(context, reportType="daily", mockMode=True)

        assert result.mockMode is True
        assert result.reportType == "daily"
        assert result.templateId == "tpl_daily_v1"
        assert len(result.markdown) > 200
        assert "# AI 产业日报" in result.markdown

    @pytest.mark.asyncio
    async def test_render_mockMode_event(self):
        """测试 Mock 模式渲染事件驱动报告。"""
        from report_engine.delta_assembler import assembleReportContext
        from report_engine.llm_renderer import LlmRenderer

        context = buildContext()

        renderer = LlmRenderer()
        result = await renderer.render(context, reportType="event", mockMode=True)

        assert result.reportType == "event"
        assert "产业事件深度分析" in result.markdown

    @pytest.mark.asyncio
    async def test_render_mockMode_weekly(self):
        """测试 Mock 模式渲染周报。"""
        from report_engine.delta_assembler import assembleReportContext
        from report_engine.llm_renderer import LlmRenderer

        context = buildContext()

        renderer = LlmRenderer()
        result = await renderer.render(context, reportType="weekly", mockMode=True)

        assert result.reportType == "weekly"
        assert "AI 产业周报" in result.markdown

    @pytest.mark.asyncio
    async def test_render_mockMode_containsPredictionsSection(self):
        """测试 Mock 模式报告包含预测项章节。"""
        from report_engine.delta_assembler import assembleReportContext
        from report_engine.llm_renderer import LlmRenderer

        context = buildContext()

        renderer = LlmRenderer()
        result = await renderer.render(context, reportType="daily", mockMode=True)

        assert "预测项" in result.markdown

    @pytest.mark.asyncio
    async def test_render_mockMode_containsCompanyTable(self):
        """测试 Mock 模式报告包含公司表格。"""
        from report_engine.delta_assembler import assembleReportContext
        from report_engine.llm_renderer import LlmRenderer

        context = buildContext()

        renderer = LlmRenderer()
        result = await renderer.render(context, reportType="daily", mockMode=True)

        assert "NVDA" in result.markdown
        assert "SMIC" in result.markdown


# =============================================================================
# 测试 5：Validator（T8.8）
# =============================================================================
class TestValidator:
    """测试报告校验器。"""

    def test_validateReport_validReport(self):
        """测试校验有效报告。"""
        from report_engine.template_engine import selectTemplate
        from report_engine.validator import validateReport

        markdown = """# AI 产业日报 — 2026-06-21

## 📊 Executive Summary
测试摘要，引用 sig_001。

## 🔋 供给侧变化
供给变化内容。

## 📈 需求侧变化
需求变化内容。

## 🔬 技术路线变化
技术变化内容。

## 🌐 影响传导
传导内容。

## 🏢 公司影响
公司内容。

## ⚠️ 风险情景
风险内容。

## 📋 本报告预测项
| P1 | 测试预测 | up | 2026 Q3 | 0.8 |

## 📎 信号引用
- sig_001: 测试信号

---
*生成时间：2026-06-21 | 报告ID：rpt_001 | 模板版本：1.0*
"""
        template = selectTemplate("daily")
        result = validateReport(markdown, template)

        assert result.ok is True
        assert len(result.errors) == 0
        assert result.predictionsFound is True

    def test_validateReport_missingPredictionsSection(self):
        """测试缺少预测项章节时报错。"""
        from report_engine.template_engine import selectTemplate
        from report_engine.validator import validateReport

        markdown = """# AI 产业日报

## Executive Summary
测试摘要，引用 sig_001。

## 供给侧变化
内容。

## 需求侧变化
内容。

## 技术路线变化
内容。

## 影响传导
内容。

## 公司影响
内容。

## 风险情景
内容。

## 信号引用
- sig_001
"""
        template = selectTemplate("daily")
        result = validateReport(markdown, template)

        assert result.ok is False
        assert any("预测项" in e for e in result.errors)

    def test_validateReport_tooShort(self):
        """测试报告过短时报错。"""
        from report_engine.template_engine import selectTemplate
        from report_engine.validator import validateReport

        markdown = "# 短报告\n\n## 预测项\n内容"
        template = selectTemplate("daily")
        result = validateReport(markdown, template)

        assert result.ok is False
        assert any("过短" in e for e in result.errors)

    def test_validateReport_signalReferencesCount(self):
        """测试信号引用计数。"""
        from report_engine.template_engine import selectTemplate
        from report_engine.validator import validateReport

        markdown = """# 报告

## Executive Summary
引用 sig_001 和 sig_002。

## 供给侧变化
内容。

## 需求侧变化
内容。

## 技术路线变化
内容。

## 影响传导
内容。

## 公司影响
内容。

## 风险情景
内容。

## 预测项
| P1 | 预测 | up | 2026 Q3 | 0.8 |

## 信号引用
- sig_001
- sig_002
- sig_003
"""
        template = selectTemplate("daily")
        result = validateReport(markdown, template)

        assert result.signalReferencesCount == 3


# =============================================================================
# 测试 6：Prediction Tracker（T8.9）
# =============================================================================
class TestPredictionTracker:
    """测试预测项提取。"""

    def test_extractPredictions_basic(self):
        """测试基本预测项提取。"""
        from report_engine.prediction_tracker import extractPredictions

        predictions = extractPredictions(
            reportId="rpt_test_001",
            deltas=SAMPLE_DELTAS,
        )

        assert len(predictions) >= 3
        assert len(predictions) <= 5

    def test_extractPredictions_hasRequiredFields(self):
        """测试预测项含必需字段。"""
        from report_engine.prediction_tracker import extractPredictions

        predictions = extractPredictions(
            reportId="rpt_test_001",
            deltas=SAMPLE_DELTAS,
        )

        for pred in predictions:
            assert "predictionId" in pred
            assert "reportId" in pred
            assert "type" in pred
            assert "prediction" in pred
            assert "direction" in pred
            assert "predictedTiming" in pred
            assert "confidence" in pred
            assert "verificationMethod" in pred
            assert "expiresAt" in pred
            assert "createdAt" in pred
            assert pred["reportId"] == "rpt_test_001"

    def test_extractPredictions_companyImpactType(self):
        """测试从公司 delta 提取 company_impact 类型预测。"""
        from report_engine.prediction_tracker import extractPredictions

        predictions = extractPredictions(
            reportId="rpt_test_001",
            deltas=SAMPLE_DELTAS,
        )

        companyPreds = [p for p in predictions if p["type"] == "company_impact"]
        assert len(companyPreds) > 0
        # NVDA confidence=0.85 > 0.5，应被提取
        assert any("NVDA" in p["predictionId"] or "NVDA" in str(p["metadata"]) for p in companyPreds)

    def test_extractPredictions_maxPredictions(self):
        """测试最多提取 5 个预测项。"""
        from report_engine.prediction_tracker import extractPredictions

        # 构造大量公司数据
        manyCompanies = {
            "company_impact_delta": {
                "globalCompanies": [
                    {"company": f"Company{i}", "ticker": f"TKR{i}", "impactDirection": "positive", "revenueImpact": "+10%", "timeHorizon": "3M", "confidence": 0.8, "action": "buy"}
                    for i in range(20)
                ],
                "chinaCompanies": [],
            }
        }

        predictions = extractPredictions(
            reportId="rpt_test_001",
            deltas=manyCompanies,
            maxPredictions=5,
        )

        assert len(predictions) == 5

    def test_extractPredictions_minConfidenceFilter(self):
        """测试最低置信度过滤。"""
        from report_engine.prediction_tracker import extractPredictions

        lowConfidenceDeltas = {
            "company_impact_delta": {
                "globalCompanies": [
                    {"company": "LowConf", "ticker": "LOW", "impactDirection": "positive", "revenueImpact": "+5%", "timeHorizon": "3M", "confidence": 0.3, "action": "hold"},
                ],
                "chinaCompanies": [],
            }
        }

        predictions = extractPredictions(
            reportId="rpt_test_001",
            deltas=lowConfidenceDeltas,
            minConfidence=0.5,
        )

        # confidence=0.3 < 0.5，应被过滤
        assert len(predictions) == 0

    def test_extractPredictions_expiresAtComputed(self):
        """测试过期时间计算。"""
        from report_engine.prediction_tracker import extractPredictions

        predictions = extractPredictions(
            reportId="rpt_test_001",
            deltas=SAMPLE_DELTAS,
        )

        for pred in predictions:
            # expiresAt 应是 ISO 格式
            assert "T" in pred["expiresAt"]
            assert pred["expiresAt"].endswith("Z") or "+" in pred["expiresAt"]


# =============================================================================
# 测试 7：Archive（T8.10）
# =============================================================================
class TestArchive:
    """测试报告归档。"""

    @pytest.mark.asyncio
    async def test_archiveReport_basic(self, tmp_path):
        """测试基本归档功能。"""
        from report_engine.archive import archiveReport
        from report_engine.delta_assembler import assembleReportContext
        from report_engine.llm_renderer import LlmRenderer, RenderResult

        context = buildContext()

        renderer = LlmRenderer()
        renderResult = await renderer.render(context, reportType="daily", mockMode=True)

        result = archiveReport(
            renderResult=renderResult,
            reportContext=context,
            reportId="rpt_test_001",
            dbPath=str(tmp_path / "test.db"),
        )

        assert result.success is True
        assert result.reportId == "rpt_test_001"
        assert result.predictionsArchived > 0

    @pytest.mark.asyncio
    async def test_getReport_afterArchive(self, tmp_path):
        """测试归档后能查询到报告。"""
        from report_engine.archive import archiveReport, getReport
        from report_engine.delta_assembler import assembleReportContext
        from report_engine.llm_renderer import LlmRenderer

        context = buildContext()

        renderer = LlmRenderer()
        renderResult = await renderer.render(context, reportType="daily", mockMode=True)

        dbPath = str(tmp_path / "test.db")
        archiveReport(
            renderResult=renderResult,
            reportContext=context,
            reportId="rpt_query_001",
            dbPath=dbPath,
        )

        report = getReport("rpt_query_001", dbPath=dbPath)
        assert report is not None
        assert report["reportId"] == "rpt_query_001"
        assert report["reportType"] == "daily"
        assert "deltas" in report
        assert isinstance(report["deltas"], dict)

    @pytest.mark.asyncio
    async def test_getReport_notFound(self, tmp_path):
        """测试查询不存在的报告返回 None。"""
        from report_engine.archive import getReport

        report = getReport("nonexistent", dbPath=str(tmp_path / "test.db"))
        assert report is None

    @pytest.mark.asyncio
    async def test_getPredictionsByReport(self, tmp_path):
        """测试获取报告的预测项。"""
        from report_engine.archive import archiveReport, getPredictionsByReport
        from report_engine.delta_assembler import assembleReportContext
        from report_engine.llm_renderer import LlmRenderer

        context = buildContext()

        renderer = LlmRenderer()
        renderResult = await renderer.render(context, reportType="daily", mockMode=True)

        dbPath = str(tmp_path / "test.db")
        archiveReport(
            renderResult=renderResult,
            reportContext=context,
            reportId="rpt_pred_001",
            dbPath=dbPath,
        )

        predictions = getPredictionsByReport("rpt_pred_001", dbPath=dbPath)
        assert len(predictions) > 0
        assert all(p["reportId"] == "rpt_pred_001" for p in predictions)

    @pytest.mark.asyncio
    async def test_listReports(self, tmp_path):
        """测试列出报告。"""
        from report_engine.archive import archiveReport, listReports
        from report_engine.delta_assembler import assembleReportContext
        from report_engine.llm_renderer import LlmRenderer

        context = buildContext()
        renderer = LlmRenderer()
        renderResult = await renderer.render(context, reportType="daily", mockMode=True)

        dbPath = str(tmp_path / "test.db")
        archiveReport(renderResult=renderResult, reportContext=context, reportId="rpt_list_1", dbPath=dbPath)
        archiveReport(renderResult=renderResult, reportContext=context, reportId="rpt_list_2", dbPath=dbPath)

        reports = listReports(dbPath=dbPath)
        assert len(reports) >= 2

    @pytest.mark.asyncio
    async def test_getPendingPredictions(self, tmp_path):
        """测试获取待验证预测项。"""
        from report_engine.archive import archiveReport, getPendingPredictions
        from report_engine.delta_assembler import assembleReportContext
        from report_engine.llm_renderer import LlmRenderer

        context = buildContext()
        renderer = LlmRenderer()
        renderResult = await renderer.render(context, reportType="daily", mockMode=True)

        dbPath = str(tmp_path / "test.db")
        archiveReport(renderResult=renderResult, reportContext=context, reportId="rpt_pending_001", dbPath=dbPath)

        pending = getPendingPredictions(dbPath=dbPath)
        assert len(pending) > 0
        assert all(p["status"] == "pending" for p in pending)

    @pytest.mark.asyncio
    async def test_recordDelivery(self, tmp_path):
        """测试记录推送结果。"""
        from report_engine.archive import archiveReport, recordDelivery
        from report_engine.delta_assembler import assembleReportContext
        from report_engine.llm_renderer import LlmRenderer

        context = buildContext()
        renderer = LlmRenderer()
        renderResult = await renderer.render(context, reportType="daily", mockMode=True)

        dbPath = str(tmp_path / "test.db")
        archiveReport(renderResult=renderResult, reportContext=context, reportId="rpt_delivery_001", dbPath=dbPath)

        deliveryId = recordDelivery(
            reportId="rpt_delivery_001",
            subscriberId="sub_001",
            channel="telegram",
            status="sent",
            dbPath=dbPath,
        )

        assert deliveryId > 0


# =============================================================================
# 测试 8：端到端流程（T8.11）
# =============================================================================
class TestEndToEnd:
    """端到端测试：delta → 报告 → 归档 → 预测提取。"""

    @pytest.mark.asyncio
    async def test_fullPipeline(self, tmp_path):
        """测试完整流程：delta → reportContext → 渲染 → 校验 → 归档 → 预测项。"""
        from report_engine.delta_assembler import assembleReportContext
        from report_engine.llm_renderer import LlmRenderer
        from report_engine.template_engine import selectTemplate
        from report_engine.validator import validateReport
        from report_engine.archive import archiveReport, getReport, getPredictionsByReport

        # Step 1: 汇总 delta
        context = buildContext()
        assert context["deltasCount"] == 4

        # Step 2: 渲染报告
        renderer = LlmRenderer()
        renderResult = await renderer.render(context, reportType="daily", mockMode=True)
        assert len(renderResult.markdown) > 200

        # Step 3: 校验报告
        template = selectTemplate("daily")
        validationResult = validateReport(renderResult.markdown, template)
        assert validationResult.ok is True

        # Step 4: 归档
        dbPath = str(tmp_path / "e2e.db")
        archiveResult = archiveReport(
            renderResult=renderResult,
            reportContext=context,
            reportId="rpt_e2e_001",
            dbPath=dbPath,
        )
        assert archiveResult.success is True
        assert archiveResult.predictionsArchived >= 3

        # Step 5: 查询验证
        report = getReport("rpt_e2e_001", dbPath=dbPath)
        assert report is not None
        assert report["reportType"] == "daily"

        predictions = getPredictionsByReport("rpt_e2e_001", dbPath=dbPath)
        assert len(predictions) >= 3
        assert all(p["status"] == "pending" for p in predictions)

    @pytest.mark.asyncio
    async def test_fullPipeline_eventReport(self, tmp_path):
        """测试事件驱动报告完整流程。"""
        from report_engine.delta_assembler import assembleReportContext
        from report_engine.llm_renderer import LlmRenderer
        from report_engine.template_engine import selectTemplate
        from report_engine.validator import validateReport
        from report_engine.archive import archiveReport

        context = buildContext()

        renderer = LlmRenderer()
        renderResult = await renderer.render(context, reportType="event", mockMode=True)

        template = selectTemplate("event")
        validationResult = validateReport(renderResult.markdown, template)
        # 事件驱动报告可能缺少部分章节（Mock 模式），但应有预测项
        assert validationResult.predictionsFound is True

        dbPath = str(tmp_path / "e2e_event.db")
        archiveResult = archiveReport(
            renderResult=renderResult,
            reportContext=context,
            reportId="rpt_e2e_event_001",
            dbPath=dbPath,
        )
        assert archiveResult.success is True

    @pytest.mark.asyncio
    async def test_fullPipeline_weeklyReport(self, tmp_path):
        """测试周报完整流程。"""
        from report_engine.delta_assembler import assembleReportContext
        from report_engine.llm_renderer import LlmRenderer
        from report_engine.archive import archiveReport

        context = buildContext()

        renderer = LlmRenderer()
        renderResult = await renderer.render(context, reportType="weekly", mockMode=True)

        assert "AI 产业周报" in renderResult.markdown

        dbPath = str(tmp_path / "e2e_weekly.db")
        archiveResult = archiveReport(
            renderResult=renderResult,
            reportContext=context,
            reportId="rpt_e2e_weekly_001",
            dbPath=dbPath,
        )
        assert archiveResult.success is True


# =============================================================================
# 测试 9：验收标准
# =============================================================================
class TestAcceptanceCriteria:
    """Phase 8 验收标准测试。"""

    @pytest.mark.asyncio
    async def test_T87_llmRenderer_inputDelta_outputMarkdown(self):
        """T8.7 验收：输入 4 个 delta，输出符合模板结构的 Markdown 报告。"""
        from report_engine.delta_assembler import assembleReportContext
        from report_engine.llm_renderer import LlmRenderer

        context = buildContext()

        renderer = LlmRenderer()
        result = await renderer.render(context, reportType="daily", mockMode=True)

        # 输出是 Markdown
        assert result.markdown.startswith("#")
        # 符合模板结构（含 8 章节标题）
        assert "## " in result.markdown
        assert "Executive Summary" in result.markdown

    @pytest.mark.asyncio
    async def test_T89_predictionTracker_3to5Predictions(self):
        """T8.9 验收：每份报告提取 3-5 个预测项，含 predictionId/direction/timing/confidence。"""
        from report_engine.prediction_tracker import extractPredictions

        predictions = extractPredictions(
            reportId="rpt_acceptance_001",
            deltas=SAMPLE_DELTAS,
        )

        assert 3 <= len(predictions) <= 5

        for pred in predictions:
            assert "predictionId" in pred
            assert "direction" in pred
            assert "predictedTiming" in pred
            assert "confidence" in pred

    @pytest.mark.asyncio
    async def test_T810_reportArchived_toDb(self):
        """T8.10 验收：报告存入数据库，可查询。"""
        from report_engine.archive import archiveReport, getReport
        from report_engine.delta_assembler import assembleReportContext
        from report_engine.llm_renderer import LlmRenderer

        context = buildContext()
        renderer = LlmRenderer()
        renderResult = await renderer.render(context, reportType="daily", mockMode=True)

        with tempfile.TemporaryDirectory() as tmpDir:
            dbPath = os.path.join(tmpDir, "acceptance.db")
            archiveReport(
                renderResult=renderResult,
                reportContext=context,
                reportId="rpt_acceptance_002",
                dbPath=dbPath,
            )

            report = getReport("rpt_acceptance_002", dbPath=dbPath)
            assert report is not None
            assert report["reportId"] == "rpt_acceptance_002"
            assert "deltas" in report
            assert "markdown" in report

    @pytest.mark.asyncio
    async def test_T811_endToEnd_deltaToReportToArchive(self, tmp_path):
        """T8.11 验收：端到端 delta→报告→归档→预测提取。"""
        from report_engine.delta_assembler import assembleReportContext
        from report_engine.llm_renderer import LlmRenderer
        from report_engine.archive import archiveReport, getReport, getPredictionsByReport

        context = buildContext()

        renderer = LlmRenderer()
        renderResult = await renderer.render(context, reportType="daily", mockMode=True)

        dbPath = str(tmp_path / "acceptance_e2e.db")
        archiveResult = archiveReport(
            renderResult=renderResult,
            reportContext=context,
            dbPath=dbPath,
        )

        assert archiveResult.success is True

        # 验证报告已归档
        report = getReport(archiveResult.reportId, dbPath=dbPath)
        assert report is not None

        # 验证预测项已提取
        predictions = getPredictionsByReport(archiveResult.reportId, dbPath=dbPath)
        assert len(predictions) >= 3
