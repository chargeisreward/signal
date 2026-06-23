"""
Layer 4 报告引擎 — Report Validator 模块。

职责：
  - 校验报告章节完整性（必须包含模板定义的所有章节）
  - 校验信号引用（每个结论应引用 signalId）
  - 校验预测项（每份报告含 3-5 个可验证预测项）
  - 校验报告元数据（reportId/generatedAt/templateVersion）
  - 返回校验结果（通过/失败 + 错误清单）

校验规则：
  - 章节完整性：报告必须包含模板 sections 中定义的所有章节标题
  - 信号引用：报告中至少应包含 1 个 signalId 引用
  - 预测项：报告中必须包含"预测项"章节
  - 元数据：报告末尾必须包含 reportId/generatedAt/templateVersion

使用示例：
    from report_engine.validator import validateReport
    from report_engine.template_engine import selectTemplate

    template = selectTemplate("daily")
    result = validateReport(markdown, template)
    if not result.ok:
        print("校验失败:", result.errors)
"""

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import structlog

from report_engine.template_engine import ReportTemplate

logger = structlog.get_logger(__name__)


# =============================================================================
# 校验结果
# =============================================================================
@dataclass
class ValidationResult:
    """报告校验结果。"""

    ok: bool
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    sectionsFound: List[str] = field(default_factory=list)
    sectionsMissing: List[str] = field(default_factory=list)
    signalReferencesCount: int = 0
    predictionsFound: bool = False
    metadataComplete: bool = False


# =============================================================================
# 主校验函数
# =============================================================================
def validateReport(
    markdown: str,
    template: ReportTemplate,
    *,
    strict: bool = False,
) -> ValidationResult:
    """
    校验报告完整性与质量。

    Args:
        markdown: 报告 Markdown 内容
        template: 使用的模板
        strict: 是否严格模式（严格模式下 warning 升级为 error）

    Returns:
        ValidationResult: 校验结果
    """
    errors: List[str] = []
    warnings: List[str] = []

    # 1. 章节完整性校验
    sectionsFound, sectionsMissing = _validateSections(markdown, template)
    if sectionsMissing:
        msg = f"缺少章节: {sectionsMissing}"
        if strict:
            errors.append(msg)
        else:
            warnings.append(msg)

    # 2. 信号引用校验
    signalCount = _countSignalReferences(markdown)
    if signalCount == 0:
        msg = "报告中未找到任何 signalId 引用"
        if strict:
            errors.append(msg)
        else:
            warnings.append(msg)

    # 3. 预测项校验
    predictionsFound = _checkPredictionsSection(markdown)
    if not predictionsFound:
        errors.append("报告中未找到'预测项'章节")

    # 4. 元数据校验
    metadataComplete = _checkMetadata(markdown)
    if not metadataComplete:
        warnings.append("报告末尾缺少完整元数据（reportId/generatedAt/templateVersion）")

    # 5. 基本结构校验
    if not markdown.strip().startswith("#"):
        errors.append("报告应以 Markdown 标题开头")

    if len(markdown) < 200:
        errors.append(f"报告内容过短（{len(markdown)} 字符，最少 200 字符）")

    ok = len(errors) == 0

    result = ValidationResult(
        ok=ok,
        errors=errors,
        warnings=warnings,
        sectionsFound=sectionsFound,
        sectionsMissing=sectionsMissing,
        signalReferencesCount=signalCount,
        predictionsFound=predictionsFound,
        metadataComplete=metadataComplete,
    )

    logger.info(
        "report_validated",
        ok=ok,
        errorsCount=len(errors),
        warningsCount=len(warnings),
        sectionsFound=len(sectionsFound),
        sectionsMissing=len(sectionsMissing),
        signalRefs=signalCount,
    )

    return result


# =============================================================================
# 章节校验
# =============================================================================
def _validateSections(
    markdown: str,
    template: ReportTemplate,
) -> tuple:
    """
    校验报告是否包含模板定义的所有章节。

    Args:
        markdown: 报告 Markdown
        template: 模板

    Returns:
        tuple: (foundSections, missingSections)
    """
    # 提取所有 ## 标题
    headings = re.findall(r"^##\s+(.+)$", markdown, re.MULTILINE)

    found: List[str] = []
    missing: List[str] = []

    # 模板章节名 → Markdown 标题关键词映射
    sectionKeywordMap = {
        "executive_summary": ["Executive Summary", "executive summary", "概览", "总结"],
        "supply_side": ["供给侧", "Supply Side", "supply side"],
        "demand_side": ["需求侧", "Demand Side", "demand side"],
        "tech_shifts": ["技术路线", "Technology", "tech", "技术变化"],
        "impact_propagation": ["影响传导", "Impact Propagation", "传导"],
        "company_impact": ["公司影响", "Company Impact", "公司"],
        "risk_scenarios": ["风险情景", "Risk", "风险"],
        "signal_references": ["信号引用", "Signal References", "信号"],
        "event_overview": ["事件概述", "Event Overview"],
        "event_background": ["事件背景", "Event Background", "背景"],
        "impact_analysis": ["影响分析", "Impact Analysis"],
        "competing_hypotheses": ["竞争假设", "Competing Hypotheses", "假设"],
        "action_recommendations": ["行动建议", "Action", "建议"],
        "monitoring_points": ["监控点", "Monitoring", "监控"],
        "predictions": ["预测项", "Prediction", "预测"],
        "weekly_overview": ["本周概览", "Weekly Overview", "概览"],
        "supply_demand_summary": ["供需变化", "Supply Demand Summary"],
        "tech_progress": ["技术路线进展", "Tech Progress", "技术进展"],
        "company_impact_summary": ["公司影响汇总", "Company Impact Summary"],
        "prediction_validation": ["预测验证", "Prediction Validation", "上周预测"],
        "next_week_focus": ["下周关注", "Next Week Focus", "下周"],
    }

    for section in template.sections:
        keywords = sectionKeywordMap.get(section, [section])
        foundSection = False
        for heading in headings:
            for kw in keywords:
                if kw.lower() in heading.lower():
                    found.append(section)
                    foundSection = True
                    break
            if foundSection:
                break
        if not foundSection:
            missing.append(section)

    return (found, missing)


# =============================================================================
# 信号引用计数
# =============================================================================
def _countSignalReferences(markdown: str) -> int:
    """
    统计报告中 signalId 引用数量。

    匹配模式：sig_xxx 或 signalId: xxx

    Args:
        markdown: 报告 Markdown

    Returns:
        int: 信号引用数量
    """
    # 匹配 sig_ 开头的 ID
    sigPattern = r"sig_[a-zA-Z0-9_]+"
    matches = re.findall(sigPattern, markdown)

    # 去重
    uniqueSigs = set(matches)
    return len(uniqueSigs)


# =============================================================================
# 预测项章节检查
# =============================================================================
def _checkPredictionsSection(markdown: str) -> bool:
    """
    检查报告是否包含"预测项"章节。

    Args:
        markdown: 报告 Markdown

    Returns:
        bool: 是否包含预测项章节
    """
    predictionKeywords = ["预测项", "Prediction", "预测"]
    for kw in predictionKeywords:
        if re.search(rf"^##.*{kw}", markdown, re.MULTILINE | re.IGNORECASE):
            return True
    return False


# =============================================================================
# 元数据检查
# =============================================================================
def _checkMetadata(markdown: str) -> bool:
    """
    检查报告末尾是否包含完整元数据。

    元数据包括：reportId, generatedAt, templateVersion

    Args:
        markdown: 报告 Markdown

    Returns:
        bool: 元数据是否完整
    """
    # 检查最后 500 字符
    tail = markdown[-500:] if len(markdown) > 500 else markdown

    hasReportId = "reportId" in tail or "报告ID" in tail
    hasGeneratedAt = "generatedAt" in tail or "生成时间" in tail
    hasTemplateVersion = "templateVersion" in tail or "模板版本" in tail

    return hasReportId and hasGeneratedAt and hasTemplateVersion
