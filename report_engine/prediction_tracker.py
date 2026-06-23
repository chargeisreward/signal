"""
Layer 4 报告引擎 — Prediction Tracker 模块。

职责：
  - 从 4 个 model_delta 中提取可验证预测项
  - 每份报告提取 3-5 个预测项
  - 预测项含 predictionId/direction/timing/confidence/verificationMethod
  - 预测项存入 predictions 表，供 Layer 5 Feedback Loop 验证

预测项来源：
  1. company_impact_delta.globalCompanies（confidence > 0.6 的公司影响）
  2. supply_demand_delta.keyConstraints（约束方向预测）
  3. tech_roadmap_delta.techShifts（技术切换时点预测）
  4. impact_propagation_delta.propagationPaths（传导时滞预测）

预测项 Schema：
    {
        "predictionId": "pred_nvda_20260621_001",
        "reportId": "rpt_xxx",
        "type": "company_impact",           # company_impact/supply_constraint/tech_shift/propagation
        "prediction": "NVDA 营收影响 +15%",
        "direction": "positive",
        "predictedTiming": "2026 Q3",
        "confidence": 0.8,
        "verificationMethod": "财报数据",
        "expiresAt": "2026-09-30T00:00:00Z",
        "metadata": {...}                   # 原始 delta 字段
    }

使用示例：
    from report_engine.prediction_tracker import extractPredictions

    predictions = extractPredictions(
        reportId="rpt_001",
        deltas=context["deltas"],
    )
    # 存入数据库
    for pred in predictions:
        savePrediction(pred)
"""

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import structlog

logger = structlog.get_logger(__name__)


# =============================================================================
# 主函数
# =============================================================================
def extractPredictions(
    *,
    reportId: str,
    deltas: Dict[str, Any],
    maxPredictions: int = 5,
    minConfidence: float = 0.5,
) -> List[Dict[str, Any]]:
    """
    从 4 个 model_delta 中提取可验证预测项。

    Args:
        reportId: 关联的报告 ID
        deltas: 4 个 model_delta 字典
        maxPredictions: 最多提取的预测项数量（默认 5）
        minConfidence: 最低置信度阈值（默认 0.5）

    Returns:
        List[Dict]: 预测项列表（3-5 个）
    """
    predictions: List[Dict[str, Any]] = []
    now = datetime.now(timezone.utc)
    dateStr = now.strftime("%Y%m%d")

    # 1. 从公司映射 delta 提取
    companyDelta = deltas.get("company_impact_delta")
    if companyDelta:
        for company in companyDelta.get("globalCompanies", []):
            conf = float(company.get("confidence", 0))
            if conf < minConfidence:
                continue

            ticker = company.get("ticker", "unknown")
            # predictionId 包含 reportId 前缀以保证跨报告唯一性
            reportIdPrefix = reportId.replace("rpt_", "")[:20]
            predId = f"pred_{reportIdPrefix}_{ticker.lower()}_{len(predictions)+1:03d}"

            # 解析时间维度（如 "3M" → 3 个月）
            timeHorizon = company.get("timeHorizon", "3M")
            expiresAt = _computeExpiresAt(timeHorizon, now)

            predictions.append({
                "predictionId": predId,
                "reportId": reportId,
                "type": "company_impact",
                "prediction": f"{company.get('company', ticker)} 营收影响 {company.get('revenueImpact', 'N/A')}",
                "direction": company.get("impactDirection", "flat"),
                "predictedTiming": company.get("timeToImpact", timeHorizon),
                "confidence": conf,
                "verificationMethod": "财报数据",
                "status": "pending",
                "expiresAt": expiresAt.isoformat(),
                "createdAt": now.isoformat(),
                "metadata": {
                    "company": company.get("company"),
                    "ticker": ticker,
                    "revenueImpact": company.get("revenueImpact"),
                    "action": company.get("action"),
                },
            })

            if len(predictions) >= maxPredictions:
                break

    # 2. 从供需 delta 提取约束预测
    if len(predictions) < maxPredictions:
        sdDelta = deltas.get("supply_demand_delta")
        if sdDelta:
            for constraint in sdDelta.get("keyConstraints", []):
                conf = _parseConfidence(constraint.get("confidence"))
                if conf < minConfidence:
                    continue

                node = constraint.get("node", "unknown")
                reportIdPrefix = reportId.replace("rpt_", "")[:20]
                predId = f"pred_{reportIdPrefix}_{node.lower().replace(' ', '_')}_{len(predictions)+1:03d}"

                estimatedDuration = constraint.get("estimatedDuration", "6M")
                expiresAt = _computeExpiresAt(estimatedDuration, now)

                predictions.append({
                    "predictionId": predId,
                    "reportId": reportId,
                    "type": "supply_constraint",
                    "prediction": f"{node} 约束方向 {constraint.get('direction', 'flat')}",
                    "direction": constraint.get("direction", "flat"),
                    "predictedTiming": estimatedDuration,
                    "confidence": conf,
                    "verificationMethod": "TrendForce 数据",
                    "status": "pending",
                    "expiresAt": expiresAt.isoformat(),
                    "createdAt": now.isoformat(),
                    "metadata": {
                        "node": node,
                        "constraint": constraint.get("constraint"),
                    },
                })

                if len(predictions) >= maxPredictions:
                    break

    # 3. 从技术 delta 提取技术切换预测
    if len(predictions) < maxPredictions:
        trDelta = deltas.get("tech_roadmap_delta")
        if trDelta:
            for shift in trDelta.get("techShifts", []):
                conf = float(shift.get("confidence", 0.5))
                if conf < minConfidence:
                    continue

                category = shift.get("category", "unknown")
                reportIdPrefix = reportId.replace("rpt_", "")[:20]
                predId = f"pred_{reportIdPrefix}_tech_{category.lower().replace(' ', '_')}_{len(predictions)+1:03d}"

                transitionTiming = shift.get("transitionTiming", "12M")
                expiresAt = _computeExpiresAt(transitionTiming, now)

                predictions.append({
                    "predictionId": predId,
                    "reportId": reportId,
                    "type": "tech_shift",
                    "prediction": f"{category}: {shift.get('from', '')} → {shift.get('to', '')}",
                    "direction": "transition",
                    "predictedTiming": transitionTiming,
                    "confidence": conf,
                    "verificationMethod": "产品发布/量产数据",
                    "status": "pending",
                    "expiresAt": expiresAt.isoformat(),
                    "createdAt": now.isoformat(),
                    "metadata": {
                        "category": category,
                        "from": shift.get("from"),
                        "to": shift.get("to"),
                    },
                })

                if len(predictions) >= maxPredictions:
                    break

    # 4. 从传导 delta 提取传导时滞预测
    if len(predictions) < maxPredictions:
        ipDelta = deltas.get("impact_propagation_delta")
        if ipDelta:
            for path in ipDelta.get("propagationPaths", []):
                conf = float(path.get("pathStrength", 0.5))
                if conf < minConfidence:
                    continue

                pathStr = path.get("path", "unknown")
                reportIdPrefix = reportId.replace("rpt_", "")[:20]
                predId = f"pred_{reportIdPrefix}_path_{len(predictions)+1:03d}"

                timeLag = path.get("timeLag", "6M")
                expiresAt = _computeExpiresAt(timeLag, now)

                predictions.append({
                    "predictionId": predId,
                    "reportId": reportId,
                    "type": "propagation",
                    "prediction": f"传导路径 {pathStr} 在 {timeLag} 内显现",
                    "direction": path.get("direction", "flat"),
                    "predictedTiming": timeLag,
                    "confidence": conf,
                    "verificationMethod": "产业链数据",
                    "status": "pending",
                    "expiresAt": expiresAt.isoformat(),
                    "createdAt": now.isoformat(),
                    "metadata": {
                        "path": pathStr,
                        "pathStrength": path.get("pathStrength"),
                    },
                })

                if len(predictions) >= maxPredictions:
                    break

    logger.info(
        "predictions_extracted",
        reportId=reportId,
        count=len(predictions),
        types=[p["type"] for p in predictions],
    )

    return predictions


# =============================================================================
# 辅助函数
# =============================================================================
def _parseConfidence(value: Any) -> float:
    """
    解析置信度值（支持数字或字符串）。

    Args:
        value: 置信度值（0.8 / "high" / "medium" / "low"）

    Returns:
        float: 置信度 0-1
    """
    if isinstance(value, (int, float)):
        return float(value)

    if isinstance(value, str):
        valueLower = value.lower()
        if valueLower in ("high", "高"):
            return 0.8
        elif valueLower in ("medium", "中"):
            return 0.6
        elif valueLower in ("low", "低"):
            return 0.4

    return 0.5


def _computeExpiresAt(timing: str, now: datetime) -> datetime:
    """
    根据预测时点计算过期时间。

    Args:
        timing: 预测时点（如 "3M" / "6M" / "1Y" / "2026 Q3"）
        now: 当前时间

    Returns:
        datetime: 过期时间
    """
    # 解析 "3M" / "6M" / "1Y" 格式
    match = re.match(r"^(\d+)([MYD])$", timing.strip(), re.IGNORECASE)
    if match:
        num = int(match.group(1))
        unit = match.group(2).upper()
        if unit == "M":
            return now + timedelta(days=num * 30)
        elif unit == "Y":
            return now + timedelta(days=num * 365)
        elif unit == "D":
            return now + timedelta(days=num)

    # 解析 "2026 Q3" 格式 → 当季度末
    match = re.match(r"^(\d{4})\s*Q([1-4])$", timing.strip(), re.IGNORECASE)
    if match:
        year = int(match.group(1))
        quarter = int(match.group(2))
        # Q1→3/31, Q2→6/30, Q3→9/30, Q4→12/31
        monthEnd = {1: 3, 2: 6, 3: 9, 4: 12}[quarter]
        return datetime(year, monthEnd, 30 if monthEnd in (6, 9) else 31, tzinfo=timezone.utc)

    # 默认 6 个月过期
    return now + timedelta(days=180)


# =============================================================================
# 从报告 Markdown 提取预测项（备用方法）
# =============================================================================
def extractPredictionsFromMarkdown(
    markdown: str,
    reportId: str,
) -> List[Dict[str, Any]]:
    """
    从报告 Markdown 的"预测项"章节提取预测项。

    这是 extractPredictions 的备用方法，当 delta 不可用时使用。

    Args:
        markdown: 报告 Markdown
        reportId: 关联的报告 ID

    Returns:
        List[Dict]: 预测项列表
    """
    # 找到预测项章节
    predSectionPattern = r"##.*预测项.*\n(.*?)(?=\n##|\Z)"
    match = re.search(predSectionPattern, markdown, re.DOTALL)
    if not match:
        return []

    sectionContent = match.group(1)

    # 解析表格行
    predictions: List[Dict[str, Any]] = []
    now = datetime.now(timezone.utc)
    dateStr = now.strftime("%Y%m%d")

    # 匹配表格行 | P1 | ... | ... |
    rowPattern = r"\|\s*(P\d+)\s*\|\s*(.+?)\s*\|\s*(.+?)\s*\|\s*(.+?)\s*\|\s*(.+?)\s*\|"
    for i, rowMatch in enumerate(re.finditer(rowPattern, sectionContent)):
        predId = f"pred_md_{reportId}_{dateStr}_{i+1:03d}"
        predictions.append({
            "predictionId": predId,
            "reportId": reportId,
            "type": "extracted_from_markdown",
            "prediction": rowMatch.group(2).strip(),
            "direction": rowMatch.group(3).strip(),
            "predictedTiming": rowMatch.group(4).strip(),
            "confidence": _parseConfidence(rowMatch.group(5).strip()),
            "verificationMethod": "manual",
            "status": "pending",
            "expiresAt": (now + timedelta(days=180)).isoformat(),
            "createdAt": now.isoformat(),
            "metadata": {},
        })

    return predictions
