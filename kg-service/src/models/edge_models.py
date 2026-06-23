"""
KG Service — 边 Schema 定义模块。

定义 11 类核心边类型的 Pydantic 模型：
  - SUPPLIES:        Company → Product       公司供应产品（静态）
  - PRODUCES_AT:     Company → Facility      公司在工厂生产（静态）
  - USES_TECH:       Product → Technology    产品使用技术（静态）
  - SUPPLIED_BY:     Product → Product       产品间供应关系（动态）
  - PART_OF:         Product → Market        产品属于市场（静态）
  - COMPETES_WITH:   Company → Company       公司竞争（静态）
  - IMPACTS:         Event → Node            事件影响节点（动态）
  - DRIVES:          Metric → Metric         指标驱动指标（动态）
  - LOCATED_IN:      Company/Facility → Region 地理归属（静态）
  - DEPENDS_ON:      Company → Company       供应链依赖（动态）
  - SUBSTITUTE_OF:   Product → Product       替代关系（静态+信号强化）

边属性核心：动态权重
  dynamicWeight = baseWeight + signalBoost - conflictDiscount
"""

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


# =============================================================================
# 枚举定义
# =============================================================================
class EdgeType(str, Enum):
    """边类型枚举。"""
    SUPPLIES = "SUPPLIES"
    PRODUCES_AT = "PRODUCES_AT"
    USES_TECH = "USES_TECH"
    SUPPLIED_BY = "SUPPLIED_BY"
    PART_OF = "PART_OF"
    COMPETES_WITH = "COMPETES_WITH"
    IMPACTS = "IMPACTS"
    DRIVES = "DRIVES"
    LOCATED_IN = "LOCATED_IN"
    DEPENDS_ON = "DEPENDS_ON"
    SUBSTITUTE_OF = "SUBSTITUTE_OF"


class EdgeDirection(str, Enum):
    """边影响方向枚举。"""
    CONSTRAINT = "constraint"      # 约束（如 HBM 约束 GPU）
    ENABLER = "enabler"            # 赋能（如新技术使能新产品）
    NEUTRAL = "neutral"            # 中性
    POSITIVE = "positive"          # 正向驱动
    NEGATIVE = "negative"          # 负向驱动


class EdgeWeightType(str, Enum):
    """边权重类型枚举。"""
    STATIC = "static"              # 静态权重（仅 baseWeight）
    DYNAMIC = "dynamic"            # 动态权重（baseWeight + signalBoost - conflictDiscount）
    HYBRID = "hybrid"              # 混合权重（静态 + 信号强化）


# =============================================================================
# 边类型元数据
# =============================================================================
EDGE_TYPE_METADATA = {
    EdgeType.SUPPLIES: {
        "fromLabels": ["Company"],
        "toLabels": ["Product"],
        "weightType": EdgeWeightType.HYBRID,
        "description": "公司供应产品",
        "defaultBaseWeight": 0.70,
    },
    EdgeType.PRODUCES_AT: {
        "fromLabels": ["Company"],
        "toLabels": ["Facility"],
        "weightType": EdgeWeightType.STATIC,
        "description": "公司在工厂生产",
        "defaultBaseWeight": 1.0,
    },
    EdgeType.USES_TECH: {
        "fromLabels": ["Product"],
        "toLabels": ["Technology"],
        "weightType": EdgeWeightType.STATIC,
        "description": "产品使用技术",
        "defaultBaseWeight": 1.0,
    },
    EdgeType.SUPPLIED_BY: {
        "fromLabels": ["Product"],
        "toLabels": ["Product"],
        "weightType": EdgeWeightType.DYNAMIC,
        "description": "产品间供应关系（如 GPU←HBM）",
        "defaultBaseWeight": 0.85,
    },
    EdgeType.PART_OF: {
        "fromLabels": ["Product"],
        "toLabels": ["Market"],
        "weightType": EdgeWeightType.STATIC,
        "description": "产品属于市场",
        "defaultBaseWeight": 1.0,
    },
    EdgeType.COMPETES_WITH: {
        "fromLabels": ["Company"],
        "toLabels": ["Company"],
        "weightType": EdgeWeightType.STATIC,
        "description": "公司竞争",
        "defaultBaseWeight": 0.50,
    },
    EdgeType.IMPACTS: {
        "fromLabels": ["Event"],
        "toLabels": ["Company", "Product", "Technology", "Facility", "Market", "Metric"],
        "weightType": EdgeWeightType.DYNAMIC,
        "description": "事件影响节点",
        "defaultBaseWeight": 0.60,
    },
    EdgeType.DRIVES: {
        "fromLabels": ["Metric"],
        "toLabels": ["Metric"],
        "weightType": EdgeWeightType.DYNAMIC,
        "description": "指标驱动指标（传导链）",
        "defaultBaseWeight": 0.75,
    },
    EdgeType.LOCATED_IN: {
        "fromLabels": ["Company", "Facility"],
        "toLabels": ["Region"],
        "weightType": EdgeWeightType.STATIC,
        "description": "地理归属",
        "defaultBaseWeight": 1.0,
    },
    EdgeType.DEPENDS_ON: {
        "fromLabels": ["Company"],
        "toLabels": ["Company"],
        "weightType": EdgeWeightType.DYNAMIC,
        "description": "供应链依赖",
        "defaultBaseWeight": 0.65,
    },
    EdgeType.SUBSTITUTE_OF: {
        "fromLabels": ["Product"],
        "toLabels": ["Product"],
        "weightType": EdgeWeightType.HYBRID,
        "description": "替代关系（国产替代）",
        "defaultBaseWeight": 0.40,
    },
}


# =============================================================================
# 基类
# =============================================================================
class EdgeBase(BaseModel):
    """
    边基类。

    所有边类型继承此类，共享动态权重属性。
    """

    model_config = ConfigDict(extra="allow", from_attributes=True)

    edgeId: Optional[str] = Field(None, description="边唯一 ID")
    edgeType: str = Field(..., description="边类型")
    fromNode: str = Field(..., description="起点节点 nodeId")
    toNode: str = Field(..., description="终点节点 nodeId")

    # 权重属性
    baseWeight: float = Field(0.5, ge=0.0, le=1.0, description="静态基础权重")
    dynamicWeight: Optional[float] = Field(None, ge=0.0, le=1.0, description="当前动态权重")
    signalBoost: float = Field(0.0, ge=0.0, description="信号强化量")
    conflictDiscount: float = Field(0.0, ge=0.0, description="冲突折扣")

    # 影响属性
    direction: str = Field("neutral", description="影响方向: constraint/enabler/neutral/positive/negative")
    constraint: Optional[float] = Field(None, ge=0.0, le=1.0, description="约束强度 0-1")

    # 信号关联
    lastSignalAt: Optional[datetime] = Field(None, description="最近信号时间")
    supportingSignals: List[Dict[str, Any]] = Field(
        default_factory=list,
        description="支撑此边的信号列表"
    )
    competingHypotheses: Optional[List[Dict[str, Any]]] = Field(
        None,
        description="竞争假设（冲突时存在）"
    )
    uncertainty: Optional[float] = Field(None, ge=0.0, le=1.0, description="综合不确定性")

    # 元数据
    updatedAt: Optional[datetime] = Field(None, description="最后更新时间")
    createdAt: Optional[datetime] = Field(None, description="创建时间")

    @field_validator("baseWeight")
    @classmethod
    def validateBaseWeight(cls, v: float) -> float:
        """校验 baseWeight 范围。"""
        if v < 0.0 or v > 1.0:
            raise ValueError("baseWeight must be in [0.0, 1.0]")
        return v

    def toCypherParams(self) -> Dict[str, Any]:
        """
        转换为 Cypher MERGE 语句的参数。

        Returns:
            Dict: Cypher 参数字典
        """
        data = self.model_dump(exclude_none=True)
        # 确保时间字段为 ISO 字符串
        for key in ["lastSignalAt", "updatedAt", "createdAt"]:
            if key in data and isinstance(data[key], datetime):
                data[key] = data[key].isoformat()
        return data

    def toDict(self) -> Dict[str, Any]:
        """转 dict。"""
        return self.model_dump(exclude_none=True)

    def computeDynamicWeight(
        self,
        signalBoostCap: float = 0.20,
        conflictDiscountFactor: float = 0.30,
    ) -> float:
        """
        计算动态权重。

        公式：dynamicWeight = baseWeight + signalBoost - conflictDiscount
        限制：[0.0, 1.0]

        Args:
            signalBoostCap: 信号强化上限（默认 0.20）
            conflictDiscountFactor: 冲突折扣因子（默认 0.30）

        Returns:
            float: 动态权重
        """
        boost = min(self.signalBoost, signalBoostCap)

        discount = 0.0
        if self.competingHypotheses:
            totalCompetingWeight = sum(
                h.get("weight", 0.0) for h in self.competingHypotheses
            )
            discount = totalCompetingWeight * conflictDiscountFactor

        weight = self.baseWeight + boost - discount
        weight = max(0.0, min(1.0, weight))

        self.dynamicWeight = weight
        self.conflictDiscount = discount
        return weight


# =============================================================================
# 11 类具体边
# =============================================================================
class SuppliesEdge(EdgeBase):
    """SUPPLIES 边：Company → Product。"""
    edgeType: str = EdgeType.SUPPLIES.value
    baseWeight: float = Field(0.70, ge=0.0, le=1.0)


class ProducesAtEdge(EdgeBase):
    """PRODUCES_AT 边：Company → Facility。"""
    edgeType: str = EdgeType.PRODUCES_AT.value
    baseWeight: float = Field(1.0, ge=0.0, le=1.0)


class UsesTechEdge(EdgeBase):
    """USES_TECH 边：Product → Technology。"""
    edgeType: str = EdgeType.USES_TECH.value
    baseWeight: float = Field(1.0, ge=0.0, le=1.0)


class SuppliedByEdge(EdgeBase):
    """SUPPLIED_BY 边：Product → Product（动态权重核心）。"""
    edgeType: str = EdgeType.SUPPLIED_BY.value
    baseWeight: float = Field(0.85, ge=0.0, le=1.0)
    constraint: float = Field(0.85, ge=0.0, le=1.0, description="约束强度")


class PartOfEdge(EdgeBase):
    """PART_OF 边：Product → Market。"""
    edgeType: str = EdgeType.PART_OF.value
    baseWeight: float = Field(1.0, ge=0.0, le=1.0)


class CompetesWithEdge(EdgeBase):
    """COMPETES_WITH 边：Company → Company。"""
    edgeType: str = EdgeType.COMPETES_WITH.value
    baseWeight: float = Field(0.50, ge=0.0, le=1.0)


class ImpactsEdge(EdgeBase):
    """IMPACTS 边：Event → Node（动态权重）。"""
    edgeType: str = EdgeType.IMPACTS.value
    baseWeight: float = Field(0.60, ge=0.0, le=1.0)


class DrivesEdge(EdgeBase):
    """DRIVES 边：Metric → Metric（传导链，动态权重）。"""
    edgeType: str = EdgeType.DRIVES.value
    baseWeight: float = Field(0.75, ge=0.0, le=1.0)


class LocatedInEdge(EdgeBase):
    """LOCATED_IN 边：Company/Facility → Region。"""
    edgeType: str = EdgeType.LOCATED_IN.value
    baseWeight: float = Field(1.0, ge=0.0, le=1.0)


class DependsOnEdge(EdgeBase):
    """DEPENDS_ON 边：Company → Company（供应链依赖，动态权重）。"""
    edgeType: str = EdgeType.DEPENDS_ON.value
    baseWeight: float = Field(0.65, ge=0.0, le=1.0)


class SubstituteOfEdge(EdgeBase):
    """SUBSTITUTE_OF 边：Product → Product（国产替代）。"""
    edgeType: str = EdgeType.SUBSTITUTE_OF.value
    baseWeight: float = Field(0.40, ge=0.0, le=1.0)
    substitutionProgress: Optional[float] = Field(None, ge=0.0, le=1.0, description="替代进度 0-1")
    performanceGap: Optional[float] = Field(None, ge=0.0, le=1.0, description="性能差距 0-1")
    ecosystemMaturity: Optional[float] = Field(None, ge=0.0, le=1.0, description="生态成熟度 0-1")
    policySupport: Optional[float] = Field(None, ge=0.0, le=1.0, description="政策支持力度 0-1")
    estimatedTimeToParity: Optional[str] = Field(None, description="预计追平时间")
    constraints: List[str] = Field(default_factory=list, description="替代约束列表")


# =============================================================================
# 边类型注册表
# =============================================================================
EDGE_TYPE_TO_CLASS = {
    EdgeType.SUPPLIES: SuppliesEdge,
    EdgeType.PRODUCES_AT: ProducesAtEdge,
    EdgeType.USES_TECH: UsesTechEdge,
    EdgeType.SUPPLIED_BY: SuppliedByEdge,
    EdgeType.PART_OF: PartOfEdge,
    EdgeType.COMPETES_WITH: CompetesWithEdge,
    EdgeType.IMPACTS: ImpactsEdge,
    EdgeType.DRIVES: DrivesEdge,
    EdgeType.LOCATED_IN: LocatedInEdge,
    EdgeType.DEPENDS_ON: DependsOnEdge,
    EdgeType.SUBSTITUTE_OF: SubstituteOfEdge,
}


def getEdgeClass(edgeType: str):
    """
    根据边类型获取边类。

    Args:
        edgeType: 边类型字符串

    Returns:
        type: 边 Pydantic 类，未找到返回 None
    """
    try:
        et = EdgeType(edgeType)
        return EDGE_TYPE_TO_CLASS.get(et)
    except ValueError:
        return None


def createEdgeFromDict(edgeType: str, data: Dict[str, Any]) -> Optional[EdgeBase]:
    """
    从 dict 创建边实例。

    Args:
        edgeType: 边类型
        data: 边属性字典

    Returns:
        EdgeBase 或 None
    """
    edgeClass = getEdgeClass(edgeType)
    if edgeClass is None:
        return None
    return edgeClass.model_validate(data)


def isDynamicEdge(edgeType: str) -> bool:
    """
    判断是否为动态权重边。

    Args:
        edgeType: 边类型

    Returns:
        bool: True 表示动态权重边
    """
    try:
        et = EdgeType(edgeType)
        meta = EDGE_TYPE_METADATA.get(et)
        return meta is not None and meta["weightType"] == EdgeWeightType.DYNAMIC
    except ValueError:
        return False


def isHybridEdge(edgeType: str) -> bool:
    """判断是否为混合权重边。"""
    try:
        et = EdgeType(edgeType)
        meta = EDGE_TYPE_METADATA.get(et)
        return meta is not None and meta["weightType"] == EdgeWeightType.HYBRID
    except ValueError:
        return False


# =============================================================================
# Cypher 模板生成
# =============================================================================
def buildMergeEdgeCypher(edgeType: str, fromLabel: str, toLabel: str) -> str:
    """
    生成 MERGE 边的 Cypher 语句。

    生成的语句形如：
        MATCH (a:FromLabel {nodeId: $fromNode})
        MATCH (b:ToLabel {nodeId: $toNode})
        MERGE (a)-[r:EdgeType]->(b)
        SET r += $props
        RETURN r

    Args:
        edgeType: 边类型
        fromLabel: 起点标签
        toLabel: 终点标签

    Returns:
        str: Cypher 语句
    """
    return (
        f"MATCH (a:{fromLabel} {{nodeId: $fromNode}}) "
        f"MATCH (b:{toLabel} {{nodeId: $toNode}}) "
        f"MERGE (a)-[r:{edgeType}]->(b) "
        f"SET r += $props "
        f"RETURN r"
    )


def buildMatchEdgeCypher(edgeType: Optional[str] = None) -> str:
    """
    生成 MATCH 边的 Cypher 语句。

    Args:
        edgeType: 边类型（None 表示所有边）

    Returns:
        str: Cypher 语句
    """
    if edgeType:
        return (
            f"MATCH (a)-[r:{edgeType}]->(b) "
            f"RETURN a.nodeId AS fromNode, b.nodeId AS toNode, "
            f"type(r) AS edgeType, properties(r) AS props"
        )
    return (
        "MATCH (a)-[r]->(b) "
        "RETURN a.nodeId AS fromNode, b.nodeId AS toNode, "
        "type(r) AS edgeType, properties(r) AS props"
    )


def buildDeleteEdgeCypher(edgeType: str) -> str:
    """生成 DELETE 边的 Cypher 语句。"""
    return (
        f"MATCH (a)-[r:{edgeType}]->(b) "
        "WHERE r.edgeId = $edgeId "
        "DELETE r"
    )
