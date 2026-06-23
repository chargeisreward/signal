"""
Layer 3 推理 Loop — 子 Agent E：报告撰写。

职责：
  - 接收 4 个 model_delta
  - 调用 LLM 生成 Markdown 报告
  - 通过 MCP 工具保存报告
  - 输出报告元数据（reportId, filePath）

依赖：
  - MCP 工具：generateReport / pushReport
  - LLM 客户端
  - 上游 delta：A+B+C+D 全部完成

运行模式：
  - run() / runWithRealMcp(): 真实模式，调用 MCP generateReport 工具（生产环境）
  - runWithMock(): Mock 模式，不调用 LLM/MCP，仅返回模拟结果（测试用）

模式选择建议：
  - 生产环境：使用 orchestrator.run() → 自动调用 reportWriterAgent.run()（真实模式）
  - 单元测试：使用 orchestrator.runWithMockDeltas() → 自动调用 runWithMock()
  - 手动验证：直接调用 runWithRealMcp() 验证 MCP 连通性
"""

import json
import os
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import structlog

from reasoning.llm_client import LlmClient, getLlmClient
from reasoning.base_agent import callMcpTool

logger = structlog.get_logger(__name__)


class ReportWriterAgent:
    """报告撰写子 Agent（子 Agent E）。"""

    # 报告模板路径
    REPORT_TEMPLATE = """
# AI 产业日报 — {date}

## Executive Summary
- 触发事件：{eventId}
- 整体判断：{overallStatus}（severity: {severity}）
- 置信度：{confidence}

## 1. Supply Side Changes（供给侧变化）
### 1.1 关键瓶颈
{bottlenecksTable}

### 1.2 供需缺口
{supplyDemandGapTable}

## 2. Technology Shifts（技术路线变化）
{techShiftsList}

## 3. Impact Propagation（影响传导）
### 3.1 传导路径
{propagationPathsList}

### 3.2 受益方与受损方
{beneficiariesCasualtiesTable}

## 4. Company Impact（公司影响）
### 4.1 全球公司
{globalCompaniesTable}

### 4.2 中国公司
{chinaCompaniesTable}

## 5. Risk Scenarios（风险情景）
{competingHypothesesList}

---
*报告由 Loop Engineering 系统自动生成 | 置信度: {overallConfidence}*
"""

    def __init__(
        self,
        *,
        llmClient: Optional[LlmClient] = None,
        mcpServerUrl: str = "http://localhost:8002",
    ):
        """
        初始化报告撰写 Agent。

        Args:
            llmClient: LLM 客户端
            mcpServerUrl: MCP 工具服务器地址
        """
        self.llmClient = llmClient or getLlmClient()
        self.mcpServerUrl = mcpServerUrl
        logger.info("report_writer_init", mcpServerUrl=mcpServerUrl)

    # =========================================================================
    # 主执行方法（真实模式 — 调用 MCP 工具）
    # =========================================================================
    async def run(
        self,
        triggerEvent: Dict[str, Any],
        *,
        supplyDemandDelta: Dict[str, Any],
        techRoadmapDelta: Optional[Dict[str, Any]] = None,
        impactPropagationDelta: Optional[Dict[str, Any]] = None,
        companyImpactDelta: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        执行报告撰写（真实模式，调用 MCP generateReport 工具）。

        生产环境使用此方法。orchestrator.run() 会自动调用此方法。

        Args:
            triggerEvent: 触发事件
            supplyDemandDelta: 供需平衡 delta（必需）
            techRoadmapDelta: 技术路线 delta
            impactPropagationDelta: 影响传导 delta
            companyImpactDelta: 公司映射 delta

        Returns:
            Dict: 报告元数据，包含 reportId, filePath, title, mockMode=False

        Raises:
            RuntimeError: MCP 工具调用失败
        """
        logger.info(
            "report_writer_run",
            eventId=triggerEvent.get("eventId"),
            hasSupplyDemand=supplyDemandDelta is not None,
            hasTechRoadmap=techRoadmapDelta is not None,
            hasImpact=impactPropagationDelta is not None,
            hasCompany=companyImpactDelta is not None,
            mode="real",
        )

        # Step 1: 构建报告章节
        sections = self._buildSections(
            triggerEvent,
            supplyDemandDelta,
            techRoadmapDelta,
            impactPropagationDelta,
            companyImpactDelta,
        )

        # Step 2: 构建报告标题和摘要
        dateStr = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        title = f"AI 算力产业日报 — {dateStr}"
        summary = self._buildSummary(triggerEvent, supplyDemandDelta)

        # Step 3: 构建元数据
        metadata = {
            "eventId": triggerEvent.get("eventId"),
            "overallStatus": supplyDemandDelta.get("overallStatus"),
            "severity": supplyDemandDelta.get("severity"),
            "confidence": supplyDemandDelta.get("confidence"),
            "deltasCount": sum(1 for d in [supplyDemandDelta, techRoadmapDelta, impactPropagationDelta, companyImpactDelta] if d),
        }

        # Step 4: 调用 MCP 工具生成报告
        reportResult = await callMcpTool(
            "generateReport",
            {
                "reportType": "daily_brief",
                "title": title,
                "sections": sections,
                "summary": summary,
                "metadata": metadata,
            },
            self.mcpServerUrl,
        )

        # 标记为真实模式
        reportResult["mockMode"] = False

        logger.info(
            "report_writer_done",
            reportId=reportResult.get("reportId"),
            success=reportResult.get("reportId") is not None,
            mode="real",
        )

        return reportResult

    # runWithRealMcp 是 run 的别名，提供更明确的语义
    runWithRealMcp = run

    # =========================================================================
    # Mock 模式（用于测试，不调用 LLM/MCP）
    # =========================================================================
    async def runWithMock(
        self,
        triggerEvent: Dict[str, Any],
        supplyDemandDelta: Dict[str, Any],
        techRoadmapDelta: Dict[str, Any],
        impactPropagationDelta: Dict[str, Any],
        companyImpactDelta: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        使用 Mock 数据运行报告撰写（不调用 LLM/MCP，用于测试）。

        单元测试使用此方法。orchestrator.runWithMockDeltas() 会自动调用此方法。

        Args:
            triggerEvent: 触发事件
            supplyDemandDelta: 供需平衡 delta
            techRoadmapDelta: 技术路线 delta
            impactPropagationDelta: 影响传导 delta
            companyImpactDelta: 公司映射 delta

        Returns:
            Dict: 报告元数据（Mock），mockMode=True
        """
        # 构建报告内容
        sections = self._buildSections(
            triggerEvent,
            supplyDemandDelta,
            techRoadmapDelta,
            impactPropagationDelta,
            companyImpactDelta,
        )

        dateStr = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        title = f"AI 算力产业日报 — {dateStr}（Mock）"

        # 直接返回 Mock 结果（不调用 MCP）
        return {
            "summary": f"Mock 报告已生成: {title}（{len(sections)} 章节）",
            "reportId": f"rpt_mock_{int(datetime.now(timezone.utc).timestamp())}",
            "reportType": "daily_brief",
            "title": title,
            "sectionsCount": len(sections),
            "generatedAt": datetime.now(timezone.utc).isoformat(),
            "mockMode": True,
        }

    # =========================================================================
    # 报告章节构建
    # =========================================================================
    def _buildSections(
        self,
        triggerEvent: Dict[str, Any],
        supplyDemandDelta: Dict[str, Any],
        techRoadmapDelta: Optional[Dict[str, Any]],
        impactPropagationDelta: Optional[Dict[str, Any]],
        companyImpactDelta: Optional[Dict[str, Any]],
    ) -> list:
        """
        构建报告章节列表。

        Args:
            triggerEvent: 触发事件
            supplyDemandDelta: 供需平衡 delta
            techRoadmapDelta: 技术路线 delta
            impactPropagationDelta: 影响传导 delta
            companyImpactDelta: 公司映射 delta

        Returns:
            list: 章节列表，每个章节格式 {"heading": str, "content": str}
        """
        sections = []

        # 章节 1: 供需平衡
        if supplyDemandDelta:
            sections.append({
                "heading": "供需平衡分析",
                "content": self._formatSupplyDemand(supplyDemandDelta),
            })

        # 章节 2: 技术路线
        if techRoadmapDelta:
            sections.append({
                "heading": "技术路线演进",
                "content": self._formatTechRoadmap(techRoadmapDelta),
            })

        # 章节 3: 影响传导
        if impactPropagationDelta:
            sections.append({
                "heading": "影响传导分析",
                "content": self._formatImpactPropagation(impactPropagationDelta),
            })

        # 章节 4: 公司影响
        if companyImpactDelta:
            sections.append({
                "heading": "公司影响映射",
                "content": self._formatCompanyImpact(companyImpactDelta),
            })

        return sections

    def _buildSummary(self, triggerEvent: Dict[str, Any], supplyDemandDelta: Dict[str, Any]) -> str:
        """构建报告摘要。"""
        eventId = triggerEvent.get("eventId", "N/A")
        metric = triggerEvent.get("metric", "N/A")
        status = supplyDemandDelta.get("overallStatus", "unknown")
        severity = supplyDemandDelta.get("severity", 0)
        confidence = supplyDemandDelta.get("confidence", 0)

        return (
            f"触发事件 {eventId}（{metric}）触发本轮推理。"
            f"整体供需状态: {status}（severity: {severity:.2f}），"
            f"置信度: {confidence:.2f}。"
        )

    # =========================================================================
    # Delta 格式化方法
    # =========================================================================
    def _formatSupplyDemand(self, delta: Dict[str, Any]) -> str:
        """格式化供需平衡 delta 为 Markdown。"""
        lines = []
        lines.append(f"**整体状态**: {delta.get('overallStatus', 'N/A')}")
        lines.append(f"**严重度**: {delta.get('severity', 0):.2f}")
        lines.append(f"**趋势分析**: {delta.get('trendAnalysis', 'N/A')}")
        lines.append("")

        # 瓶颈表
        bottlenecks = delta.get("bottlenecks", [])
        if bottlenecks:
            lines.append("### 瓶颈环节")
            lines.append("| 环节 | 约束强度 | 趋势 | 预计缓解 |")
            lines.append("|------|---------|------|---------|")
            for bn in bottlenecks:
                lines.append(
                    f"| {bn.get('node', '')} | {bn.get('constraint', 0):.2f} | "
                    f"{bn.get('direction', '')} | {bn.get('estimatedDuration', '')} |"
                )
            lines.append("")

        # 供需缺口
        gaps = delta.get("supplyDemandGap", {})
        if gaps:
            lines.append("### 供需缺口")
            lines.append("| 环节 | 供给增长 | 需求增长 | 缺口 |")
            lines.append("|------|---------|---------|------|")
            for node, gap in gaps.items():
                if isinstance(gap, dict):
                    lines.append(
                        f"| {node} | {gap.get('supplyGrowth', 0):.2f} | "
                        f"{gap.get('demandGrowth', 0):.2f} | {gap.get('gap', 0):.2f} |"
                    )
            lines.append("")

        # 竞争假设
        hypotheses = delta.get("competingHypotheses", [])
        if hypotheses:
            lines.append("### 竞争假设")
            for h in hypotheses:
                lines.append(f"- {h.get('hypothesis', '')}（权重: {h.get('weight', 0):.2f}）")

        return "\n".join(lines)

    def _formatTechRoadmap(self, delta: Dict[str, Any]) -> str:
        """格式化技术路线 delta 为 Markdown。"""
        lines = []

        # 技术切换
        shifts = delta.get("techShifts", [])
        if shifts:
            lines.append("### 技术代际切换")
            for s in shifts:
                lines.append(f"- **{s.get('from', '')} → {s.get('to', '')}**（{s.get('transitionTiming', '')}）")
                lines.append(f"  - 对供给影响: {s.get('impactOnSupply', 'N/A')}")
                lines.append(f"  - 对需求影响: {s.get('impactOnDemand', 'N/A')}")
            lines.append("")

        # 架构变化
        archShifts = delta.get("architectureShifts", [])
        if archShifts:
            lines.append("### 架构变化")
            for a in archShifts:
                lines.append(f"- **{a.get('from', '')} → {a.get('to', '')}**（{a.get('timeline', '')}）")
                lines.append(f"  - 影响: {a.get('impact', 'N/A')}")
            lines.append("")

        # 国产替代
        substitution = delta.get("chinaSubstitution", {})
        if substitution:
            lines.append("### 国产替代进度")
            for tech, info in substitution.items():
                if isinstance(info, dict):
                    progress = info.get("progress", 0)
                    lines.append(f"- **{tech}**: 进度 {progress:.0%}，预计追平: {info.get('estimatedParity', 'N/A')}")

        return "\n".join(lines)

    def _formatImpactPropagation(self, delta: Dict[str, Any]) -> str:
        """格式化影响传导 delta 为 Markdown。"""
        lines = []

        # 传导路径
        paths = delta.get("propagationPaths", [])
        if paths:
            lines.append("### 传导路径")
            for p in paths:
                pathStr = " → ".join(p.get("path", []))
                lines.append(f"- {pathStr}")
                lines.append(f"  - 强度: {p.get('pathStrength', 0):.2f}，方向: {p.get('direction', '')}，时滞: {p.get('timeLag', '')}")
            lines.append("")

        # 受益方
        beneficiaries = delta.get("beneficiaries", [])
        if beneficiaries:
            lines.append("### 受益方")
            lines.append("| 公司 | 影响 | 幅度 | 时滞 | 置信度 |")
            lines.append("|------|------|------|------|--------|")
            for b in beneficiaries:
                lines.append(
                    f"| {b.get('company', '')} | {b.get('impact', '')} | "
                    f"{b.get('magnitude', '')} | {b.get('timeToImpact', '')} | "
                    f"{b.get('confidence', 0):.2f} |"
                )
            lines.append("")

        # 受损方
        casualties = delta.get("casualties", [])
        if casualties:
            lines.append("### 受损方")
            lines.append("| 公司 | 影响 | 幅度 | 时滞 | 置信度 |")
            lines.append("|------|------|------|------|--------|")
            for c in casualties:
                lines.append(
                    f"| {c.get('company', '')} | {c.get('impact', '')} | "
                    f"{c.get('magnitude', '')} | {c.get('timeToImpact', '')} | "
                    f"{c.get('confidence', 0):.2f} |"
                )
            lines.append("")

        # 二阶效应
        secondOrder = delta.get("secondOrderEffects", [])
        if secondOrder:
            lines.append("### 二阶效应")
            for s in secondOrder:
                lines.append(f"- {s.get('effect', '')}（概率: {s.get('probability', 0):.2f}，时间: {s.get('timeline', '')}）")

        return "\n".join(lines)

    def _formatCompanyImpact(self, delta: Dict[str, Any]) -> str:
        """格式化公司映射 delta 为 Markdown。"""
        lines = []

        # 全球公司
        globalCompanies = delta.get("globalCompanies", [])
        if globalCompanies:
            lines.append("### 全球公司")
            lines.append("| 公司 | 代码 | 方向 | 幅度 | 营收影响 | 建议 |")
            lines.append("|------|------|------|------|---------|------|")
            for c in globalCompanies:
                lines.append(
                    f"| {c.get('company', '')} | {c.get('ticker', '')} | "
                    f"{c.get('impactDirection', '')} | {c.get('impactMagnitude', '')} | "
                    f"{c.get('revenueImpact', '')} | {c.get('action', '')} |"
                )
            lines.append("")

        # 中国公司
        chinaCompanies = delta.get("chinaCompanies", [])
        if chinaCompanies:
            lines.append("### 中国公司")
            lines.append("| 公司 | 代码 | 方向 | 幅度 | 影响类型 |")
            lines.append("|------|------|------|------|---------|")
            for c in chinaCompanies:
                lines.append(
                    f"| {c.get('company', '')} | {c.get('ticker', '')} | "
                    f"{c.get('impactDirection', '')} | {c.get('impactMagnitude', '')} | "
                    f"{c.get('impactType', '')} |"
                )

        return "\n".join(lines)
