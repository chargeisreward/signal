"""
Layer 4 报告引擎 — Delta Assembler 模块。

职责：
  - 汇总 Layer 3 输出的 4 个 model_delta 为统一的 reportContext
  - 计算报告综合分（overallScore）与综合置信度（overallConfidence）
  - 提取信号引用清单（signalReferences）供报告引用
  - 提取公司清单、主题清单、区域清单（供订阅过滤）

reportContext 结构：
    {
        "triggerEvent": {...},
        "deltas": {
            "supply_demand_delta": {...},
            "tech_roadmap_delta": {...},
            "impact_propagation_delta": {...},
            "company_impact_delta": {...}
        },
        "overallScore": 85.0,
        "overallConfidence": 0.78,
        "signalReferences": [...],
        "companies": ["NVDA", "TSM", ...],
        "topics": ["HBM", "GPU", ...],
        "regions": ["CN", "US", ...],
        "generatedAt": "2026-06-21T10:00:00Z"
    }

使用示例：
    from report_engine.delta_assembler import assembleReportContext
    from reasoning.delta_schema import DeltaType, SAMPLE_DELTAS

    context = assembleReportContext(
        triggerEvent={"eventId": "evt_001", "eventScore": 85.0},
        supplyDemandDelta=SAMPLE_DELTAS[DeltaType.SUPPLY_DEMAND],
        techRoadmapDelta=SAMPLE_DELTAS[DeltaType.TECH_ROADMAP],
        impactPropagationDelta=SAMPLE_DELTAS[DeltaType.IMPACT_PROPAGATION],
        companyImpactDelta=SAMPLE_DELTAS[DeltaType.COMPANY_IMPACT],
    )
"""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import structlog

logger = structlog.get_logger(__name__)


# =============================================================================
# 主函数
# =============================================================================
def assembleReportContext(
    *,
    triggerEvent: Dict[str, Any],
    supplyDemandDelta: Optional[Dict[str, Any]] = None,
    techRoadmapDelta: Optional[Dict[str, Any]] = None,
    impactPropagationDelta: Optional[Dict[str, Any]] = None,
    companyImpactDelta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    汇总 4 个 model_delta 为统一的 reportContext。

    Args:
        triggerEvent: 触发事件
        supplyDemandDelta: 供需平衡 delta
        techRoadmapDelta: 技术路线 delta
        impactPropagationDelta: 影响传导 delta
        companyImpactDelta: 公司映射 delta

    Returns:
        Dict: reportContext 对象
    """
    deltas: Dict[str, Any] = {}
    if supplyDemandDelta is not None:
        deltas["supply_demand_delta"] = supplyDemandDelta
    if techRoadmapDelta is not None:
        deltas["tech_roadmap_delta"] = techRoadmapDelta
    if impactPropagationDelta is not None:
        deltas["impact_propagation_delta"] = impactPropagationDelta
    if companyImpactDelta is not None:
        deltas["company_impact_delta"] = companyImpactDelta

    # 计算综合分与置信度
    overallScore = _computeOverallScore(triggerEvent, deltas)
    overallConfidence = _computeOverallConfidence(deltas)

    # 提取信号引用
    signalReferences = _extractSignalReferences(deltas)

    # 提取公司/主题/区域清单
    companies = _extractCompanies(deltas)
    topics = _extractTopics(deltas)
    regions = _extractRegions(deltas)

    context = {
        "triggerEvent": triggerEvent,
        "deltas": deltas,
        "overallScore": overallScore,
        "overallConfidence": overallConfidence,
        "signalReferences": signalReferences,
        "companies": companies,
        "topics": topics,
        "regions": regions,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "deltasCount": len(deltas),
    }

    logger.info(
        "report_context_assembled",
        eventId=triggerEvent.get("eventId"),
        deltasCount=len(deltas),
        overallScore=overallScore,
        overallConfidence=overallConfidence,
        signalCount=len(signalReferences),
        companyCount=len(companies),
    )

    return context


# =============================================================================
# 综合分计算
# =============================================================================
def _computeOverallScore(
    triggerEvent: Dict[str, Any],
    deltas: Dict[str, Any],
) -> float:
    """
    计算报告综合分（0-100）。

    综合分 = 0.5 * eventScore + 0.5 * max(deltaSeverity) * 100

    Args:
        triggerEvent: 触发事件
        deltas: 4 个 delta

    Returns:
        float: 综合分 0-100
    """
    eventScore = float(triggerEvent.get("eventScore", 0.0))

    # 收集所有 delta 的 severity（0-1）
    severities: List[float] = []
    for delta in deltas.values():
        sev = delta.get("severity")
        if sev is not None:
            severities.append(float(sev))

    if not severities:
        maxSeverity = 0.0
    else:
        maxSeverity = max(severities)

    overallScore = 0.5 * eventScore + 0.5 * maxSeverity * 100
    return round(overallScore, 2)


# =============================================================================
# 综合置信度计算
# =============================================================================
def _computeOverallConfidence(deltas: Dict[str, Any]) -> float:
    """
    计算综合置信度（0-1）。

    取所有 delta 置信度的平均值。

    Args:
        deltas: 4 个 delta

    Returns:
        float: 综合置信度 0-1
    """
    confidences: List[float] = []
    for delta in deltas.values():
        conf = delta.get("confidence")
        if conf is not None:
            confidences.append(float(conf))

    if not confidences:
        return 0.0

    return round(sum(confidences) / len(confidences), 3)


# =============================================================================
# 信号引用提取
# =============================================================================
def _extractSignalReferences(deltas: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    从 4 个 delta 中提取所有信号引用。

    信号引用格式：
        {
            "signalId": "sig_001",
            "metric": "HBM4 mass production",
            "direction": "expansion",
            "score": 85.0,
            "source": "TrendForce"
        }

    Args:
        deltas: 4 个 delta

    Returns:
        List[Dict]: 信号引用列表（去重）
    """
    references: List[Dict[str, Any]] = []
    seenIds = set()

    for deltaType, delta in deltas.items():
        # 供需 delta 的 supplySide/demandSide 可能含 signalId
        if deltaType == "supply_demand_delta":
            for key in ("supplySide", "demandSide"):
                items = delta.get(key, [])
                for item in items:
                    sigId = item.get("signalId")
                    if sigId and sigId not in seenIds:
                        seenIds.add(sigId)
                        references.append({
                            "signalId": sigId,
                            "metric": item.get("metric", ""),
                            "direction": item.get("direction", ""),
                            "score": item.get("score", 0.0),
                            "source": item.get("sourceName", ""),
                            "fromDelta": deltaType,
                        })

        # 公司 delta 的 globalCompanies/chinaCompanies 可能含 signalId
        elif deltaType == "company_impact_delta":
            for key in ("globalCompanies", "chinaCompanies"):
                items = delta.get(key, [])
                for item in items:
                    sigId = item.get("signalId")
                    if sigId and sigId not in seenIds:
                        seenIds.add(sigId)
                        references.append({
                            "signalId": sigId,
                            "metric": item.get("company", ""),
                            "direction": item.get("impactDirection", ""),
                            "score": 0.0,
                            "source": "",
                            "fromDelta": deltaType,
                        })

        # 技术 delta 的 techShifts 可能含 signalId
        elif deltaType == "tech_roadmap_delta":
            for item in delta.get("techShifts", []):
                sigId = item.get("signalId")
                if sigId and sigId not in seenIds:
                    seenIds.add(sigId)
                    references.append({
                        "signalId": sigId,
                        "metric": item.get("category", ""),
                        "direction": item.get("direction", ""),
                        "score": 0.0,
                        "source": "",
                        "fromDelta": deltaType,
                    })

    return references


# =============================================================================
# 公司清单提取
# =============================================================================
def _extractCompanies(deltas: Dict[str, Any]) -> List[str]:
    """
    从 delta 中提取所有公司代码（去重）。

    Args:
        deltas: 4 个 delta

    Returns:
        List[str]: 公司代码列表（如 ["NVDA", "TSM", "SMIC"]）
    """
    companies = set()

    companyDelta = deltas.get("company_impact_delta")
    if companyDelta:
        for item in companyDelta.get("globalCompanies", []):
            ticker = item.get("ticker")
            if ticker:
                companies.add(ticker)
        for item in companyDelta.get("chinaCompanies", []):
            ticker = item.get("ticker")
            if ticker:
                companies.add(ticker)

    return sorted(companies)


# =============================================================================
# 主题清单提取
# =============================================================================
def _extractTopics(deltas: Dict[str, Any]) -> List[str]:
    """
    从 delta 中提取所有主题关键词（去重）。

    主题来源：
      - supply_demand_delta.keyConstraints[].node
      - tech_roadmap_delta.techShifts[].category
      - impact_propagation_delta.propagationPaths[].path

    Args:
        deltas: 4 个 delta

    Returns:
        List[str]: 主题列表
    """
    topics = set()

    sd = deltas.get("supply_demand_delta")
    if sd:
        for item in sd.get("keyConstraints", []):
            node = item.get("node")
            if node:
                topics.add(node)

    tr = deltas.get("tech_roadmap_delta")
    if tr:
        for item in tr.get("techShifts", []):
            cat = item.get("category")
            if cat:
                topics.add(cat)

    ip = deltas.get("impact_propagation_delta")
    if ip:
        for item in ip.get("propagationPaths", []):
            path = item.get("path")
            if path:
                # path 可能是 "HBM → GPU → Datacenter"，取首段
                firstSeg = path.split("→")[0].split("->")[0].strip()
                if firstSeg:
                    topics.add(firstSeg)

    return sorted(topics)


# =============================================================================
# 区域清单提取
# =============================================================================
def _extractRegions(deltas: Dict[str, Any]) -> List[str]:
    """
    从 delta 中提取所有区域标识（去重）。

    Args:
        deltas: 4 个 delta

    Returns:
        List[str]: 区域列表（如 ["CN", "US", "TW"]）
    """
    regions = set()

    companyDelta = deltas.get("company_impact_delta")
    if companyDelta:
        for item in companyDelta.get("globalCompanies", []):
            region = item.get("region")
            if region:
                regions.add(region)
        for item in companyDelta.get("chinaCompanies", []):
            # 中国公司默认 region=CN
            regions.add("CN")

    return sorted(regions)
