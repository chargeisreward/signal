"""
Layer 4 报告引擎 — LLM Renderer 模块。

职责：
  - 输入：reportContext（4 个 delta 汇总）+ 模板
  - 输出：符合模板结构的 Markdown 报告
  - 流程：
      1. 选择模板（根据 reportType）
      2. 加载模板骨架
      3. 构建 LLM Prompt（模板 + delta 数据 + 渲染指令）
      4. 调用 LLM 生成报告
      5. 用 LLM 输出填充模板变量
      6. 返回完整 Markdown 报告

支持两种模式：
  - 真实模式：调用 LLM 生成报告内容
  - Mock 模式：使用预定义规则填充模板（测试用，不调用 LLM）

使用示例：
    from report_engine.llm_renderer import LlmRenderer
    from report_engine.delta_assembler import assembleReportContext

    renderer = LlmRenderer()
    context = assembleReportContext(...)
    result = await renderer.render(context, reportType="daily")
    print(result.markdown)
"""

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import structlog

from reasoning.llm_client import LlmClient, getLlmClient
from report_engine.template_engine import (
    ReportTemplate,
    loadTemplateSkeleton,
    renderTemplate,
    selectTemplate,
)

logger = structlog.get_logger(__name__)


# =============================================================================
# 渲染结果
# =============================================================================
@dataclass
class RenderResult:
    """LLM 渲染结果。"""

    markdown: str  # 完整 Markdown 报告
    reportType: str
    templateId: str
    templateVersion: str
    generatedAt: str
    mockMode: bool = False
    sectionsGenerated: List[str] = field(default_factory=list)
    tokenUsage: Optional[Dict[str, int]] = None


# =============================================================================
# LLM Renderer
# =============================================================================
class LlmRenderer:
    """LLM 报告渲染器。"""

    def __init__(
        self,
        *,
        llmClient: Optional[LlmClient] = None,
    ):
        """
        初始化渲染器。

        Args:
            llmClient: LLM 客户端（为 None 时使用全局实例）
        """
        self.llmClient = llmClient or getLlmClient()
        logger.info("llm_renderer_init")

    # =========================================================================
    # 主渲染方法
    # =========================================================================
    async def render(
        self,
        reportContext: Dict[str, Any],
        *,
        reportType: str = "daily",
        mockMode: bool = False,
    ) -> RenderResult:
        """
        渲染报告。

        Args:
            reportContext: Delta Assembler 输出的 reportContext
            reportType: 报告类型（daily/event/weekly）
            mockMode: 是否使用 Mock 模式（不调用 LLM）

        Returns:
            RenderResult: 渲染结果
        """
        # Step 1: 选择模板
        template = selectTemplate(reportType)

        # Step 2: 加载模板骨架
        skeleton = loadTemplateSkeleton(template)

        # Step 3: 渲染
        if mockMode:
            markdown = self._renderMock(reportContext, template, skeleton)
            sectionsGenerated = template.sections.copy()
        else:
            markdown = await self._renderWithLlm(reportContext, template, skeleton)
            sectionsGenerated = template.sections.copy()

        result = RenderResult(
            markdown=markdown,
            reportType=reportType,
            templateId=template.templateId,
            templateVersion=template.version,
            generatedAt=datetime.now(timezone.utc).isoformat(),
            mockMode=mockMode,
            sectionsGenerated=sectionsGenerated,
        )

        logger.info(
            "report_rendered",
            reportType=reportType,
            templateId=template.templateId,
            mockMode=mockMode,
            markdownLength=len(markdown),
        )

        return result

    # =========================================================================
    # LLM 渲染
    # =========================================================================
    async def _renderWithLlm(
        self,
        reportContext: Dict[str, Any],
        template: ReportTemplate,
        skeleton: str,
    ) -> str:
        """
        使用 LLM 渲染报告。

        Args:
            reportContext: 报告上下文
            template: 模板元数据
            skeleton: 模板骨架

        Returns:
            str: 完整 Markdown 报告
        """
        prompt = self._buildPrompt(reportContext, template, skeleton)

        response = await self.llmClient.callLlm(prompt)

        # LLM 可能返回完整报告或部分内容
        # 如果返回的是完整 Markdown，直接使用；否则用模板变量替换
        if "# " in response and "## " in response:
            # 看起来是完整 Markdown
            return response
        else:
            # 作为模板变量替换
            return renderTemplate(skeleton, {"llmContent": response})

    # =========================================================================
    # Mock 渲染（不调用 LLM）
    # =========================================================================
    def _renderMock(
        self,
        reportContext: Dict[str, Any],
        template: ReportTemplate,
        skeleton: str,
    ) -> str:
        """
        使用预定义规则填充模板（Mock 模式，不调用 LLM）。

        Args:
            reportContext: 报告上下文
            template: 模板元数据
            skeleton: 模板骨架

        Returns:
            str: Mock Markdown 报告
        """
        variables = self._buildMockVariables(reportContext, template)
        return renderTemplate(skeleton, variables)

    # =========================================================================
    # Prompt 构建
    # =========================================================================
    def _buildPrompt(
        self,
        reportContext: Dict[str, Any],
        template: ReportTemplate,
        skeleton: str,
    ) -> str:
        """
        构建 LLM 渲染 Prompt。

        Args:
            reportContext: 报告上下文
            template: 模板元数据
            skeleton: 模板骨架

        Returns:
            str: LLM Prompt
        """
        deltas = reportContext.get("deltas", {})
        triggerEvent = reportContext.get("triggerEvent", {})

        prompt = f"""你是 AI 算力产业分析报告撰写专家。

## 任务
基于以下 4 个 model_delta，生成{template.reportType}报告。

## 输入数据

### 触发事件
{json.dumps(triggerEvent, ensure_ascii=False, indent=2)}

### 4 个 model_delta
{json.dumps(deltas, ensure_ascii=False, indent=2)}

## 模板骨架
{skeleton}

## 渲染要求
1. 严格按模板章节顺序生成
2. 每个结论必须引用 signalId（如有）
3. 表格数据直接从 delta 提取，不做修改
4. 文字解读由你生成，需简洁专业
5. 提取 3-5 个可验证预测项，放入"本报告预测项"章节
6. 中文输出，技术术语保留英文

## 预测项要求
- 必须可验证（有明确的时点和方向）
- 必须有时效（1-12 个月内可验证）
- 必须含置信度

## 输出
完整 Markdown 报告（直接输出，不要代码块包裹）
"""
        return prompt

    # =========================================================================
    # Mock 变量构建
    # =========================================================================
    def _buildMockVariables(
        self,
        reportContext: Dict[str, Any],
        template: ReportTemplate,
    ) -> Dict[str, Any]:
        """
        构建 Mock 模式的模板变量。

        Args:
            reportContext: 报告上下文
            template: 模板元数据

        Returns:
            Dict: 模板变量字典
        """
        deltas = reportContext.get("deltas", {})
        triggerEvent = reportContext.get("triggerEvent", {})
        sd = deltas.get("supply_demand_delta", {})
        tr = deltas.get("tech_roadmap_delta", {})
        ip = deltas.get("impact_propagation_delta", {})
        ci = deltas.get("company_impact_delta", {})

        dateStr = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        eventId = triggerEvent.get("eventId", "N/A")
        eventTitle = triggerEvent.get("metric", "未命名事件")

        # 通用变量
        variables: Dict[str, Any] = {
            "date": dateStr,
            "eventId": eventId,
            "eventTitle": eventTitle,
            "overallStatus": sd.get("overallStatus", "balance"),
            "severity": sd.get("severity", 0.5),
            "confidence": sd.get("confidence", 0.7),
            "overallConfidence": reportContext.get("overallConfidence", 0.7),
            "generatedAt": reportContext.get("generatedAt", dateStr),
            "reportId": f"rpt_mock_{int(datetime.now(timezone.utc).timestamp())}",
            "templateVersion": template.version,
        }

        # 日报特有变量
        if template.reportType == "daily":
            variables.update(self._buildDailyMockVars(sd, tr, ip, ci, reportContext))

        # 事件驱动报告特有变量
        elif template.reportType == "event":
            variables.update(self._buildEventMockVars(triggerEvent, sd, tr, ip, ci))

        # 周报特有变量
        elif template.reportType == "weekly":
            variables.update(self._buildWeeklyMockVars(sd, tr, ip, ci))

        return variables

    # =========================================================================
    # 日报 Mock 变量
    # =========================================================================
    def _buildDailyMockVars(
        self,
        sd: Dict[str, Any],
        tr: Dict[str, Any],
        ip: Dict[str, Any],
        ci: Dict[str, Any],
        reportContext: Dict[str, Any],
    ) -> Dict[str, Any]:
        """构建日报 Mock 变量。"""
        # 供给侧表格
        supplySideTable = self._formatConstraintsTable(sd.get("keyConstraints", []))

        # 供给信号列表
        supplySignals = sd.get("supplySide", [])
        supplySignalsList = "\n".join(
            f"- **{s.get('company', s.get('metric', 'N/A'))}**: {s.get('metric', '')} "
            f"{s.get('direction', '')}（score: {s.get('score', 0)}）"
            for s in supplySignals
        ) or "- 暂无显著供给信号"

        # 需求侧表格
        demandSideTable = self._formatDemandTable(sd.get("demandSide", []))

        # 供需缺口表格
        supplyDemandGapTable = self._formatGapTable(sd)

        # 技术变化
        techShifts = tr.get("techShifts", [])
        techShiftsList = "\n".join(
            f"- **{t.get('category', 'N/A')}**: {t.get('from', '')} → {t.get('to', '')}"
            for t in techShifts
        ) or "- 暂无显著技术变化"

        # 传导路径
        propagationPaths = ip.get("propagationPaths", [])
        propagationPathsList = "\n".join(
            f"**路径 {i+1}**: {p.get('path', 'N/A')}\n- 影响强度: {p.get('pathStrength', 'N/A')}\n- 传导时滞: {p.get('timeLag', 'N/A')}"
            for i, p in enumerate(propagationPaths)
        ) or "- 暂无显著传导路径"

        # 二阶效应
        secondOrderEffects = ip.get("secondOrderEffects", [])
        secondOrderEffectsList = "\n".join(
            f"- {e.get('effect', e) if isinstance(e, dict) else e}"
            for e in secondOrderEffects
        ) or "- 暂无显著二阶效应"

        # 公司表格
        globalCompaniesTable = self._formatGlobalCompaniesTable(ci.get("globalCompanies", []))
        chinaCompaniesTable = self._formatChinaCompaniesTable(ci.get("chinaCompanies", []))

        # 信号引用
        signalRefs = reportContext.get("signalReferences", [])
        signalReferencesList = "\n".join(
            f"- {r.get('signalId', 'N/A')}: {r.get('metric', '')} {r.get('direction', '')}"
            f"（score: {r.get('score', 0)}, source: {r.get('source', 'N/A')}）"
            for r in signalRefs
        ) or "- 暂无信号引用"

        return {
            "executiveSummary": f"今日 AI 算力产业最重要变化：{sd.get('overallStatus', 'balance')}，"
            f"严重度 {sd.get('severity', 0.5)}/1.0，置信度 {sd.get('confidence', 0.7)}。",
            "supplySideTable": supplySideTable,
            "supplySignalsList": supplySignalsList,
            "demandSideTable": demandSideTable,
            "supplyDemandGapTable": supplyDemandGapTable,
            "techShiftsList": techShiftsList,
            "archChangesList": "- 暂无显著架构变化",
            "domesticSubstitutionTable": "| 领域 | 进度 | 差距 | 预计追平 |\n|------|------|------|---------|\n| 暂无数据 | - | - | - |",
            "propagationPathsList": propagationPathsList,
            "secondOrderEffectsList": secondOrderEffectsList,
            "globalCompaniesTable": globalCompaniesTable,
            "globalCompanyInterpretation": "- 暂无重点公司解读",
            "chinaCompaniesTable": chinaCompaniesTable,
            "competingHypothesesTable": "| 假设 | 权重 | 关键证据 |\n|------|------|---------|\n| 暂无数据 | - | - |",
            "keyUncertaintiesList": "- 暂无关键不确定性",
            "predictionsTable": "| 编号 | 预测内容 | 预测方向 | 预测时点 | 置信度 |\n|------|---------|---------|---------|--------|\n| P1 | 暂无预测 | - | - | - |",
            "signalReferencesList": signalReferencesList,
        }

    # =========================================================================
    # 事件驱动报告 Mock 变量
    # =========================================================================
    def _buildEventMockVars(
        self,
        triggerEvent: Dict[str, Any],
        sd: Dict[str, Any],
        tr: Dict[str, Any],
        ip: Dict[str, Any],
        ci: Dict[str, Any],
    ) -> Dict[str, Any]:
        """构建事件驱动报告 Mock 变量。"""
        return {
            "eventTitle": triggerEvent.get("metric", "未命名事件"),
            "eventId": triggerEvent.get("eventId", "N/A"),
            "eventTimestamp": triggerEvent.get("timestamp", "N/A"),
            "eventScore": triggerEvent.get("eventScore", 0),
            "dominantDirection": triggerEvent.get("direction", "N/A"),
            "directionConsensus": triggerEvent.get("directionConsensus", "N/A"),
            "signalCount": len(triggerEvent.get("supportingSignals", [])),
            "eventBackground": "（Mock）事件背景描述占位符。",
            "supplyDemandImpact": sd.get("reasoningSummary", "暂无供需影响分析"),
            "bottleneckChangesList": "\n".join(
                f"- {c.get('node', 'N/A')}: 约束强度 {c.get('constraint', 'N/A')}"
                for c in sd.get("keyConstraints", [])
            ) or "- 暂无瓶颈变化",
            "techImpact": tr.get("reasoningSummary", "暂无技术影响分析"),
            "techShiftsList": "\n".join(
                f"- {t.get('category', 'N/A')}: {t.get('from', '')} → {t.get('to', '')}"
                for t in tr.get("techShifts", [])
            ) or "- 暂无技术切换",
            "propagationPathsList": "\n".join(
                f"- {p.get('path', 'N/A')}（强度: {p.get('pathStrength', 'N/A')}）"
                for p in ip.get("propagationPaths", [])
            ) or "- 暂无传导路径",
            "secondOrderEffectsList": "\n".join(
                f"- {e.get('effect', e) if isinstance(e, dict) else e}"
                for e in ip.get("secondOrderEffects", [])
            ) or "- 暂无二阶效应",
            "beneficiariesList": "\n".join(
                f"- {b.get('company', b.get('name', 'N/A'))}: {b.get('impact', b.get('reason', 'N/A'))}"
                for b in ip.get("beneficiaries", [])
            ) or "- 暂无受益方",
            "casualtiesList": "\n".join(
                f"- {c.get('company', c.get('name', 'N/A'))}: {c.get('impact', c.get('reason', 'N/A'))}"
                for c in ip.get("casualties", [])
            ) or "- 暂无受损方",
            "competingHypothesesTable": "| 假设 | 权重 | 关键证据 |\n|------|------|---------|\n| 暂无数据 | - | - |",
            "shortTermActionsList": "- （Mock）短期行动建议占位符",
            "mediumTermActionsList": "- （Mock）中期行动建议占位符",
            "longTermActionsList": "- （Mock）长期行动建议占位符",
            "monitoringPointsList": "- （Mock）监控点占位符",
            "predictionsTable": "| 编号 | 预测内容 | 预测时点 | 验证方式 |\n|------|---------|---------|---------|\n| P1 | 暂无预测 | - | - |",
            "confidence": sd.get("confidence", 0.7),
        }

    # =========================================================================
    # 周报 Mock 变量
    # =========================================================================
    def _buildWeeklyMockVars(
        self,
        sd: Dict[str, Any],
        tr: Dict[str, Any],
        ip: Dict[str, Any],
        ci: Dict[str, Any],
    ) -> Dict[str, Any]:
        """构建周报 Mock 变量。"""
        from datetime import timedelta

        now = datetime.now(timezone.utc)
        weekNumber = now.isocalendar()[1]
        dateRange = f"{(now - timedelta(days=7)).strftime('%m-%d')} ~ {now.strftime('%m-%d')}"

        return {
            "weekNumber": weekNumber,
            "dateRange": dateRange,
            "weeklyOverview": "（Mock）本周 AI 算力产业最重要的 3 个变化。",
            "topChange1": "（Mock）变化 1",
            "topChange2": "（Mock）变化 2",
            "topChange3": "（Mock）变化 3",
            "supplyDemandEvolutionTable": "| 指标 | 周初 | 周末 | 变化 |\n|------|------|------|------|\n| 暂无数据 | - | - | - |",
            "weeklyKeyEventsTable": "| 事件 | 评分 | 方向 | 影响环节 |\n|------|------|------|---------|\n| 暂无数据 | - | - | - |",
            "techProgressSummary": "（Mock）本周技术路线进展。",
            "weeklyBeneficiariesList": "1. （Mock）受益公司 1\n2. （Mock）受益公司 2\n3. （Mock）受益公司 3",
            "weeklyCasualtiesList": "1. （Mock）受损公司 1\n2. （Mock）受损公司 2\n3. （Mock）受损公司 3",
            "predictionValidationTable": "| 预测 | 预测方向 | 实际结果 | 准确度 |\n|------|---------|---------|--------|\n| 暂无数据 | - | - | - |",
            "accuracyRate": "N/A",
            "nextWeekFocusList": "- （Mock）下周关注点 1\n- （Mock）下周关注点 2",
            "predictionsTable": "| 编号 | 预测内容 | 预测时点 |\n|------|---------|---------|\n| P1 | 暂无预测 | - |",
        }

    # =========================================================================
    # 表格格式化辅助函数
    # =========================================================================
    def _formatConstraintsTable(self, constraints: List[Dict[str, Any]]) -> str:
        """格式化约束表格。"""
        if not constraints:
            return "| 环节 | 约束强度 | 趋势 | 预计缓解 | 置信度 |\n|------|---------|------|---------|--------|\n| 暂无数据 | - | - | - | - |"

        rows = ["| 环节 | 约束强度 | 趋势 | 预计缓解 | 置信度 |", "|------|---------|------|---------|--------|"]
        for c in constraints:
            rows.append(
                f"| {c.get('node', 'N/A')} | {c.get('constraint', 'N/A')} | "
                f"{c.get('direction', 'N/A')} | {c.get('estimatedDuration', 'N/A')} | "
                f"{c.get('confidence', 'N/A')} |"
            )
        return "\n".join(rows)

    def _formatDemandTable(self, demands: List[Dict[str, Any]]) -> str:
        """格式化需求表格。"""
        if not demands:
            return "| 指标 | 增长率 | 信号评分 | 趋势 |\n|------|--------|---------|------|\n| 暂无数据 | - | - | - |"

        rows = ["| 指标 | 增长率 | 信号评分 | 趋势 |", "|------|--------|---------|------|"]
        for d in demands:
            rows.append(
                f"| {d.get('metric', 'N/A')} | {d.get('growth', 'N/A')} | "
                f"{d.get('score', 'N/A')} | {d.get('trend', 'N/A')} |"
            )
        return "\n".join(rows)

    def _formatGapTable(self, sd: Dict[str, Any]) -> str:
        """格式化供需缺口表格。"""
        return "| 环节 | 供给增长 | 需求增长 | 缺口 | 状态 |\n|------|---------|---------|------|------|\n| 暂无数据 | - | - | - | - |"

    def _formatGlobalCompaniesTable(self, companies: List[Dict[str, Any]]) -> str:
        """格式化全球公司表格。"""
        if not companies:
            return "| 公司 | 代码 | 影响方向 | 幅度 | 营收影响 | 时间维度 | 建议 | 置信度 |\n|------|------|---------|------|---------|---------|------|--------|\n| 暂无数据 | - | - | - | - | - | - | - |"

        rows = [
            "| 公司 | 代码 | 影响方向 | 幅度 | 营收影响 | 时间维度 | 建议 | 置信度 |",
            "|------|------|---------|------|---------|---------|------|--------|",
        ]
        for c in companies:
            rows.append(
                f"| {c.get('company', 'N/A')} | {c.get('ticker', 'N/A')} | "
                f"{c.get('impactDirection', 'N/A')} | {c.get('magnitude', 'N/A')} | "
                f"{c.get('revenueImpact', 'N/A')} | {c.get('timeHorizon', 'N/A')} | "
                f"{c.get('action', 'N/A')} | {c.get('confidence', 'N/A')} |"
            )
        return "\n".join(rows)

    def _formatChinaCompaniesTable(self, companies: List[Dict[str, Any]]) -> str:
        """格式化中国公司表格。"""
        if not companies:
            return "| 公司 | 代码 | 影响方向 | 幅度 | 影响类型 | 置信度 |\n|------|------|---------|------|---------|--------|\n| 暂无数据 | - | - | - | - | - |"

        rows = [
            "| 公司 | 代码 | 影响方向 | 幅度 | 影响类型 | 置信度 |",
            "|------|------|---------|------|---------|--------|",
        ]
        for c in companies:
            rows.append(
                f"| {c.get('company', 'N/A')} | {c.get('ticker', 'N/A')} | "
                f"{c.get('impactDirection', 'N/A')} | {c.get('magnitude', 'N/A')} | "
                f"{c.get('impactType', 'N/A')} | {c.get('confidence', 'N/A')} |"
            )
        return "\n".join(rows)
