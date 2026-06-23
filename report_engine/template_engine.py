"""
Layer 4 报告引擎 — 模板系统模块。

职责：
  - 定义 3 类报告模板的元数据（templateId/reportType/sections/renderConfig）
  - 根据报告类型选择模板
  - 加载模板文件（Markdown 骨架）
  - 提供模板变量替换

模板类型：
  - daily: 日报模板（8 章节完整模板）
  - event: 事件驱动报告模板（含行动建议+监控点）
  - weekly: 周报模板（含上周预测验证）

使用示例：
    from report_engine.template_engine import selectTemplate, loadTemplateSkeleton

    template = selectTemplate("daily")
    skeleton = loadTemplateSkeleton(template)
    # 用 LLM 渲染 skeleton + reportContext → 完整报告
"""

import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import structlog

logger = structlog.get_logger(__name__)

# =============================================================================
# 模板目录路径
# =============================================================================
TEMPLATES_DIR = os.path.join(os.path.dirname(__file__), "templates")


# =============================================================================
# 模板元数据定义
# =============================================================================
@dataclass
class ReportTemplate:
    """报告模板元数据。"""

    templateId: str
    reportType: str  # daily/event/weekly/monthly/topic
    version: str
    name: str
    description: str
    skeletonFile: str  # Markdown 骨架文件名
    sections: List[str] = field(default_factory=list)
    requiredDeltas: List[str] = field(default_factory=list)
    renderConfig: Dict[str, Any] = field(default_factory=dict)


# =============================================================================
# 3 类模板注册表
# =============================================================================
TEMPLATES: Dict[str, ReportTemplate] = {
    "daily": ReportTemplate(
        templateId="tpl_daily_v1",
        reportType="daily",
        version="1.0",
        name="AI 产业日报模板",
        description="每日 AI 算力产业变化总结，8 章节完整结构",
        skeletonFile="daily_template.md",
        sections=[
            "executive_summary",
            "supply_side",
            "demand_side",
            "tech_shifts",
            "impact_propagation",
            "company_impact",
            "risk_scenarios",
            "signal_references",
        ],
        requiredDeltas=["supply_demand_delta"],
        renderConfig={
            "maxTokens": 4000,
            "temperature": 0.3,
            "language": "zh",
        },
    ),
    "event": ReportTemplate(
        templateId="tpl_event_v1",
        reportType="event",
        version="1.0",
        name="事件驱动报告模板",
        description="重大事件深度分析，含行动建议与监控点",
        skeletonFile="event_template.md",
        sections=[
            "event_overview",
            "event_background",
            "impact_analysis",
            "competing_hypotheses",
            "action_recommendations",
            "monitoring_points",
            "predictions",
        ],
        requiredDeltas=["supply_demand_delta", "company_impact_delta"],
        renderConfig={
            "maxTokens": 5000,
            "temperature": 0.4,
            "language": "zh",
        },
    ),
    "weekly": ReportTemplate(
        templateId="tpl_weekly_v1",
        reportType="weekly",
        version="1.0",
        name="AI 产业周报模板",
        description="每周 AI 算力产业总结，含上周预测验证",
        skeletonFile="weekly_template.md",
        sections=[
            "weekly_overview",
            "supply_demand_summary",
            "tech_progress",
            "company_impact_summary",
            "prediction_validation",
            "next_week_focus",
            "predictions",
        ],
        requiredDeltas=["supply_demand_delta"],
        renderConfig={
            "maxTokens": 5000,
            "temperature": 0.3,
            "language": "zh",
        },
    ),
}


# =============================================================================
# 模板选择
# =============================================================================
def selectTemplate(reportType: str) -> ReportTemplate:
    """
    根据报告类型选择模板。

    Args:
        reportType: 报告类型（daily/event/weekly/monthly/topic）

    Returns:
        ReportTemplate: 模板元数据

    Raises:
        ValueError: 不支持的报告类型
    """
    template = TEMPLATES.get(reportType)
    if template is None:
        raise ValueError(
            f"不支持的报告类型: {reportType}，支持的类型: {list(TEMPLATES.keys())}"
        )
    logger.info("template_selected", reportType=reportType, templateId=template.templateId)
    return template


# =============================================================================
# 模板骨架加载
# =============================================================================
def loadTemplateSkeleton(template: ReportTemplate) -> str:
    """
    加载模板骨架文件（Markdown）。

    Args:
        template: 模板元数据

    Returns:
        str: 模板骨架内容（含 {占位符}）

    Raises:
        FileNotFoundError: 模板文件不存在
    """
    skeletonPath = os.path.join(TEMPLATES_DIR, template.skeletonFile)
    if not os.path.exists(skeletonPath):
        raise FileNotFoundError(f"模板文件不存在: {skeletonPath}")

    with open(skeletonPath, "r", encoding="utf-8") as f:
        content = f.read()

    logger.info(
        "template_skeleton_loaded",
        templateId=template.templateId,
        length=len(content),
    )
    return content


# =============================================================================
# 模板变量替换
# =============================================================================
def renderTemplate(skeleton: str, variables: Dict[str, Any]) -> str:
    """
    用变量替换模板骨架中的占位符。

    使用 Python str.format_map 风格，但支持缺失键不报错（保留原占位符）。

    Args:
        skeleton: 模板骨架（含 {占位符}）
        variables: 变量字典

    Returns:
        str: 替换后的内容
    """

    class SafeDict(dict):
        """缺失键时返回 {key} 而非报错。"""

        def __missing__(self, key):
            return "{" + key + "}"

    safeVars = SafeDict(variables)
    try:
        return skeleton.format_map(safeVars)
    except (ValueError, IndexError) as e:
        logger.warning("template_render_partial_failure", error=str(e))
        # 格式错误时返回原骨架
        return skeleton


# =============================================================================
# 获取所有模板
# =============================================================================
def listTemplates() -> List[ReportTemplate]:
    """
    列出所有可用模板。

    Returns:
        List[ReportTemplate]: 模板列表
    """
    return list(TEMPLATES.values())
