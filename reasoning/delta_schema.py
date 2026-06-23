"""
Layer 3 推理 Loop — Delta JSON Schema 定义与验证模块。

定义 4 类 model_delta 的 JSON Schema：
  1. supply_demand_delta      — 供需平衡推理输出
  2. tech_roadmap_delta       — 技术路线推理输出
  3. impact_propagation_delta — 影响传导推理输出
  4. company_impact_delta     — 公司映射推理输出

提供验证函数，确保 LLM 输出符合 schema 规范。

使用示例：
    from reasoning.delta_schema import validateDelta, DeltaType

    isValid, error = validateDelta(delta, DeltaType.SUPPLY_DEMAND)
    if not isValid:
        print(f"Delta 验证失败: {error}")
"""

import json
from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, Tuple


# =============================================================================
# Delta 类型枚举
# =============================================================================
class DeltaType(str, Enum):
    """Delta 类型枚举。"""

    SUPPLY_DEMAND = "supply_demand_balance"
    TECH_ROADMAP = "tech_roadmap_evolution"
    IMPACT_PROPAGATION = "impact_propagation"
    COMPANY_IMPACT = "company_impact_mapping"


# =============================================================================
# JSON Schema 定义
# =============================================================================
SUPPLY_DEMAND_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "required": ["deltaType", "timestamp", "triggerEvent", "overallStatus", "severity", "bottlenecks", "supplyDemandGap", "confidence"],
    "properties": {
        "deltaType": {"type": "string", "enum": ["supply_demand_balance"]},
        "timestamp": {"type": "string"},
        "triggerEvent": {"type": "string"},
        "overallStatus": {"type": "string", "enum": ["shortage", "balance", "oversupply"]},
        "severity": {"type": "number", "minimum": 0, "maximum": 1},
        "bottlenecks": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["node", "constraint", "direction"],
                "properties": {
                    "node": {"type": "string"},
                    "constraint": {"type": "number", "minimum": 0, "maximum": 1},
                    "direction": {"type": "string", "enum": ["worsening", "easing", "stable"]},
                    "estimatedDuration": {"type": "string"},
                    "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                },
            },
        },
        "supplyDemandGap": {"type": "object"},
        "trendAnalysis": {"type": "string"},
        "competingHypotheses": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["hypothesis", "weight"],
                "properties": {
                    "hypothesis": {"type": "string"},
                    "weight": {"type": "number", "minimum": 0, "maximum": 1},
                    "evidence": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "supportingSignals": {"type": "array", "items": {"type": "string"}},
    },
}

TECH_ROADMAP_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "required": ["deltaType", "timestamp", "triggerEvent", "techShifts", "confidence"],
    "properties": {
        "deltaType": {"type": "string", "enum": ["tech_roadmap_evolution"]},
        "timestamp": {"type": "string"},
        "triggerEvent": {"type": "string"},
        "techShifts": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["category", "from", "to", "transitionTiming"],
                "properties": {
                    "category": {"type": "string", "enum": ["Memory", "Packaging", "Process", "Architecture"]},
                    "from": {"type": "string"},
                    "to": {"type": "string"},
                    "transitionTiming": {"type": "string"},
                    "impactOnSupply": {"type": "string"},
                    "impactOnDemand": {"type": "string"},
                    "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                },
            },
        },
        "architectureShifts": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["from", "to", "impact"],
                "properties": {
                    "from": {"type": "string"},
                    "to": {"type": "string"},
                    "impact": {"type": "string"},
                    "timeline": {"type": "string"},
                },
            },
        },
        "chinaSubstitution": {"type": "object"},
        "nextGenPrediction": {"type": "object"},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "supportingSignals": {"type": "array", "items": {"type": "string"}},
    },
}

IMPACT_PROPAGATION_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "required": ["deltaType", "timestamp", "triggerEvent", "propagationPaths", "beneficiaries", "casualties", "confidence"],
    "properties": {
        "deltaType": {"type": "string", "enum": ["impact_propagation"]},
        "timestamp": {"type": "string"},
        "triggerEvent": {"type": "string"},
        "propagationPaths": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["path", "pathStrength", "direction"],
                "properties": {
                    "path": {"type": "array", "items": {"type": "string"}},
                    "pathStrength": {"type": "number", "minimum": 0, "maximum": 1},
                    "direction": {"type": "string", "enum": ["positive", "negative", "neutral"]},
                    "timeLag": {"type": "string"},
                    "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                },
            },
        },
        "beneficiaries": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["company", "impact", "magnitude"],
                "properties": {
                    "company": {"type": "string"},
                    "ticker": {"type": "string"},
                    "impact": {"type": "string"},
                    "magnitude": {"type": "string", "enum": ["low", "medium", "high"]},
                    "timeToImpact": {"type": "string"},
                    "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                },
            },
        },
        "casualties": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["company", "impact", "magnitude"],
                "properties": {
                    "company": {"type": "string"},
                    "ticker": {"type": "string"},
                    "impact": {"type": "string"},
                    "magnitude": {"type": "string", "enum": ["low", "medium", "high"]},
                    "timeToImpact": {"type": "string"},
                    "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                },
            },
        },
        "secondOrderEffects": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["effect", "probability"],
                "properties": {
                    "effect": {"type": "string"},
                    "probability": {"type": "number", "minimum": 0, "maximum": 1},
                    "timeline": {"type": "string"},
                },
            },
        },
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "supportingSignals": {"type": "array", "items": {"type": "string"}},
    },
}

COMPANY_IMPACT_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "required": ["deltaType", "timestamp", "triggerEvent", "globalCompanies", "chinaCompanies", "confidence"],
    "properties": {
        "deltaType": {"type": "string", "enum": ["company_impact_mapping"]},
        "timestamp": {"type": "string"},
        "triggerEvent": {"type": "string"},
        "globalCompanies": {
            "type": "array",
            "minItems": 3,
            "items": {
                "type": "object",
                "required": ["company", "ticker", "impactDirection", "impactMagnitude", "action"],
                "properties": {
                    "company": {"type": "string"},
                    "ticker": {"type": "string"},
                    "impactDirection": {"type": "string", "enum": ["positive", "negative", "neutral"]},
                    "impactMagnitude": {"type": "string", "enum": ["low", "medium", "high"]},
                    "revenueImpact": {"type": "string"},
                    "marginImpact": {"type": "string", "enum": ["positive", "negative", "neutral"]},
                    "timeHorizon": {"type": "string", "enum": ["short", "medium", "long"]},
                    "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                    "reasoning": {"type": "string"},
                    "action": {"type": "string", "enum": ["monitor", "buy", "sell", "hold"]},
                },
            },
        },
        "chinaCompanies": {
            "type": "array",
            "minItems": 2,
            "items": {
                "type": "object",
                "required": ["company", "impactDirection", "impactMagnitude"],
                "properties": {
                    "company": {"type": "string"},
                    "ticker": {"type": "string"},
                    "impactDirection": {"type": "string", "enum": ["positive", "negative", "neutral"]},
                    "impactMagnitude": {"type": "string", "enum": ["low", "medium", "high"]},
                    "impactType": {"type": "string", "enum": ["substitution_acceleration", "demand_growth", "cost_pressure", "other"]},
                    "reasoning": {"type": "string"},
                    "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                    "timeHorizon": {"type": "string", "enum": ["short", "medium", "long"]},
                },
            },
        },
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "supportingSignals": {"type": "array", "items": {"type": "string"}},
    },
}


# =============================================================================
# Schema 注册表
# =============================================================================
SCHEMAS: Dict[DeltaType, Dict[str, Any]] = {
    DeltaType.SUPPLY_DEMAND: SUPPLY_DEMAND_SCHEMA,
    DeltaType.TECH_ROADMAP: TECH_ROADMAP_SCHEMA,
    DeltaType.IMPACT_PROPAGATION: IMPACT_PROPAGATION_SCHEMA,
    DeltaType.COMPANY_IMPACT: COMPANY_IMPACT_SCHEMA,
}


# =============================================================================
# 验证函数
# =============================================================================
def validateDelta(delta: Dict[str, Any], deltaType: DeltaType) -> Tuple[bool, str]:
    """
    验证 delta 是否符合指定类型的 JSON Schema。

    Args:
        delta: 待验证的 delta 字典
        deltaType: Delta 类型枚举

    Returns:
        Tuple[bool, str]: (是否验证通过, 错误消息)
    """
    schema = SCHEMAS.get(deltaType)
    if schema is None:
        return False, f"未知的 delta 类型: {deltaType}"

    # 基础类型检查
    if not isinstance(delta, dict):
        return False, "delta 必须是 dict 类型"

    # 检查必需字段
    requiredFields = schema.get("required", [])
    for field in requiredFields:
        if field not in delta:
            return False, f"缺少必需字段: {field}"

    # 检查 deltaType
    if "deltaType" in delta:
        expectedType = deltaType.value
        if delta["deltaType"] != expectedType:
            return False, f"deltaType 不匹配: 期望 {expectedType}, 实际 {delta['deltaType']}"

    # 检查数值范围
    if "severity" in delta:
        severity = delta["severity"]
        if not isinstance(severity, (int, float)) or severity < 0 or severity > 1:
            return False, f"severity 必须在 [0, 1] 范围内, 实际: {severity}"

    if "confidence" in delta:
        confidence = delta["confidence"]
        if not isinstance(confidence, (int, float)) or confidence < 0 or confidence > 1:
            return False, f"confidence 必须在 [0, 1] 范围内, 实际: {confidence}"

    # 检查枚举值
    if "overallStatus" in delta:
        if delta["overallStatus"] not in ("shortage", "balance", "oversupply"):
            return False, f"overallStatus 必须是 shortage/balance/oversupply, 实际: {delta['overallStatus']}"

    # 检查数组最小长度
    if deltaType == DeltaType.TECH_ROADMAP:
        if len(delta.get("techShifts", [])) < 1:
            return False, "techShifts 至少需要 1 项"

    if deltaType == DeltaType.IMPACT_PROPAGATION:
        if len(delta.get("beneficiaries", [])) < 1:
            return False, "beneficiaries 至少需要 1 项"
        if len(delta.get("casualties", [])) < 1:
            return False, "casualties 至少需要 1 项"

    if deltaType == DeltaType.COMPANY_IMPACT:
        if len(delta.get("globalCompanies", [])) < 3:
            return False, "globalCompanies 至少需要 3 项"
        if len(delta.get("chinaCompanies", [])) < 2:
            return False, "chinaCompanies 至少需要 2 项"

    return True, ""


def serializeDelta(delta: Dict[str, Any]) -> str:
    """
    将 delta 序列化为 JSON 字符串。

    Args:
        delta: delta 字典

    Returns:
        str: JSON 字符串
    """
    return json.dumps(delta, ensure_ascii=False, indent=2, default=str)


def getDeltaType(delta: Dict[str, Any]) -> DeltaType:
    """
    从 delta 字典中提取 deltaType。

    Args:
        delta: delta 字典

    Returns:
        DeltaType: 枚举值

    Raises:
        ValueError: 未知的 deltaType
    """
    deltaTypeStr = delta.get("deltaType", "")
    for dt in DeltaType:
        if dt.value == deltaTypeStr:
            return dt
    raise ValueError(f"未知的 deltaType: {deltaTypeStr}")


# =============================================================================
# 示例 Delta（用于测试）
# =============================================================================
SAMPLE_DELTAS: Dict[DeltaType, Dict[str, Any]] = {
    DeltaType.SUPPLY_DEMAND: {
        "deltaType": "supply_demand_balance",
        "timestamp": "2026-06-21T08:30:00Z",
        "triggerEvent": "evt_hbm4_2026q3",
        "overallStatus": "shortage",
        "severity": 0.85,
        "bottlenecks": [
            {
                "node": "HBM",
                "constraint": 0.95,
                "direction": "worsening",
                "estimatedDuration": "2028",
                "confidence": "high",
            }
        ],
        "supplyDemandGap": {
            "HBM": {"supplyGrowth": 0.30, "demandGrowth": 0.58, "gap": -0.28}
        },
        "trendAnalysis": "HBM 短缺加剧",
        "competingHypotheses": [
            {"hypothesis": "HBM 短缺持续到 2028", "weight": 0.75, "evidence": ["SK Hynix 产能售罄"]}
        ],
        "confidence": 0.82,
        "supportingSignals": ["sig_001", "sig_002"],
    },
    DeltaType.TECH_ROADMAP: {
        "deltaType": "tech_roadmap_evolution",
        "timestamp": "2026-06-21T08:35:00Z",
        "triggerEvent": "evt_hbm4_2026q3",
        "techShifts": [
            {
                "category": "Memory",
                "from": "HBM3E",
                "to": "HBM4",
                "transitionTiming": "2026 Q4",
                "impactOnSupply": "HBM4 初期产能受限",
                "impactOnDemand": "带宽需求驱动",
                "confidence": "high",
            }
        ],
        "architectureShifts": [
            {"from": "Training Dominant", "to": "Inference Dominant", "impact": "推理占比 2/3", "timeline": "2026"}
        ],
        "chinaSubstitution": {
            "HBM": {"progress": 0.30, "gap": "制程差距", "estimatedParity": "2028"}
        },
        "nextGenPrediction": {
            "HBM5": {"expectedTiming": "2028", "keyDriver": "带宽需求"}
        },
        "confidence": 0.78,
        "supportingSignals": ["sig_004", "sig_005"],
    },
    DeltaType.IMPACT_PROPAGATION: {
        "deltaType": "impact_propagation",
        "timestamp": "2026-06-21T08:40:00Z",
        "triggerEvent": "evt_hbm4_2026q3",
        "propagationPaths": [
            {
                "path": ["HBM4 延期", "HBM 产能↓", "GPU 出货↓"],
                "pathStrength": 0.72,
                "direction": "negative",
                "timeLag": "3-6 个月",
                "confidence": "high",
            }
        ],
        "beneficiaries": [
            {
                "company": "SK Hynix",
                "ticker": "000660.KS",
                "impact": "HBM 价格上涨",
                "magnitude": "high",
                "timeToImpact": "1-2 个月",
                "confidence": 0.85,
            }
        ],
        "casualties": [
            {
                "company": "NVIDIA",
                "ticker": "NVDA",
                "impact": "GPU 出货受限",
                "magnitude": "medium",
                "timeToImpact": "3-6 个月",
                "confidence": 0.75,
            }
        ],
        "secondOrderEffects": [
            {"effect": "推理价格上升 → 需求抑制", "probability": 0.40, "timeline": "12-18 个月"}
        ],
        "confidence": 0.78,
        "supportingSignals": ["sig_007", "sig_008"],
    },
    DeltaType.COMPANY_IMPACT: {
        "deltaType": "company_impact_mapping",
        "timestamp": "2026-06-21T08:45:00Z",
        "triggerEvent": "evt_hbm4_2026q3",
        "globalCompanies": [
            {
                "company": "NVIDIA",
                "ticker": "NVDA",
                "impactDirection": "negative",
                "impactMagnitude": "medium",
                "revenueImpact": "-2% to -5%",
                "marginImpact": "neutral",
                "timeHorizon": "short",
                "confidence": 0.75,
                "reasoning": "HBM4 延期 → GPU 出货受限",
                "action": "monitor",
            },
            {
                "company": "SK Hynix",
                "ticker": "000660.KS",
                "impactDirection": "positive",
                "impactMagnitude": "high",
                "revenueImpact": "+10% to +15%",
                "marginImpact": "positive",
                "timeHorizon": "medium",
                "confidence": 0.85,
                "reasoning": "HBM 价格上涨",
                "action": "buy",
            },
            {
                "company": "TSMC",
                "ticker": "TSM",
                "impactDirection": "neutral",
                "impactMagnitude": "low",
                "revenueImpact": "neutral",
                "marginImpact": "neutral",
                "timeHorizon": "long",
                "confidence": 0.70,
                "reasoning": "CoWoS 需求不变",
                "action": "hold",
            },
        ],
        "chinaCompanies": [
            {
                "company": "中芯国际",
                "ticker": "00981.HK",
                "impactDirection": "positive",
                "impactMagnitude": "medium",
                "impactType": "substitution_acceleration",
                "reasoning": "国产替代紧迫性上升",
                "confidence": 0.65,
                "timeHorizon": "long",
            },
            {
                "company": "中际旭创",
                "ticker": "300308.SZ",
                "impactDirection": "positive",
                "impactMagnitude": "high",
                "impactType": "demand_growth",
                "reasoning": "光模块需求旺盛",
                "confidence": 0.80,
                "timeHorizon": "medium",
            },
        ],
        "confidence": 0.75,
        "supportingSignals": ["sig_009", "sig_010"],
    },
}
