"""
KG Service — 节点 Schema 定义模块。

定义 8 类核心节点的 Pydantic 模型：
  - Company: 公司实体
  - Product: 产品实体
  - Technology: 技术节点/路线
  - Facility: 产能/工厂
  - Market: 市场指标
  - Metric: 量化指标（由 S3 信号驱动）
  - Event: 产业事件（来自 S3 SignalEvent）
  - Region: 地理区域

每个节点模型提供：
  - toCypherParams: 转 Cypher 参数（用于 MERGE 语句）
  - toDict: 转 dict
  - validate: 校验必填字段
"""

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


# =============================================================================
# 枚举定义
# =============================================================================
class CompanyType(str, Enum):
    """公司类型枚举。"""
    FABLESS = "fabless"               # 无晶圆厂设计公司
    FOUNDRY = "foundry"               # 晶圆代工
    IDM = "idm"                       # 集成器件制造
    MEMORY = "memory"                 # 存储芯片
    PACKAGING = "packaging"           # 封测
    OPTICAL = "optical"               # 光模块
    EQUIPMENT = "equipment"           # 设备
    MATERIAL = "material"             # 材料
    CLOUD = "cloud"                   # 云服务
    MANUFACTURING = "manufacturing"   # 制造
    MODEL = "model"                   # AI 模型
    OTHER = "other"


class ProductCategory(str, Enum):
    """产品类别枚举。"""
    GPU = "GPU"
    HBM = "HBM"
    PACKAGING = "Packaging"
    SERVER = "Server"
    OPTICAL = "Optical"
    POWER = "Power"
    COOLING = "Cooling"
    WAFER = "Wafer"
    CHIP = "Chip"
    OTHER = "Other"


class ProductStatus(str, Enum):
    """产品状态枚举。"""
    RUMORED = "rumored"
    ANNOUNCED = "announced"
    SHIPPING = "shipping"
    EOL = "eol"


class TechnologyCategory(str, Enum):
    """技术类别枚举。"""
    MEMORY = "Memory"
    PROCESS = "Process"
    PACKAGING = "Packaging"
    INTERCONNECT = "Interconnect"
    ARCHITECTURE = "Architecture"
    OPTICAL = "Optical"


class TechnologyMaturity(str, Enum):
    """技术成熟度枚举。"""
    RESEARCH = "research"
    PILOT = "pilot"
    MASS_PRODUCTION = "mass_production"
    EOL = "eol"


class MarketStatus(str, Enum):
    """市场状态枚举。"""
    SHORTAGE = "shortage"
    BALANCE = "balance"
    OVERSUPPLY = "oversupply"


class MetricCategory(str, Enum):
    """指标类别枚举。"""
    SUPPLY = "supply"
    DEMAND = "demand"
    PRICING = "pricing"
    CAPACITY = "capacity"
    INVENTORY = "inventory"
    CAPEX = "capex"


class RegionRole(str, Enum):
    """区域角色枚举。"""
    SUPPLIER = "supplier"
    DEMAND = "demand"
    BOTH = "both"


# =============================================================================
# 基类
# =============================================================================
class NodeBase(BaseModel):
    """节点基类。"""

    model_config = ConfigDict(extra="allow", from_attributes=True)

    nodeId: str = Field(..., description="节点唯一 ID")
    label: str = Field(..., description="节点标签（与 Neo4j Label 对应）")

    def toCypherParams(self) -> Dict[str, Any]:
        """
        转换为 Cypher MERGE 语句的参数。

        移除 label 字段（label 用于 Cypher 语句本身，不作为属性）。
        None 值字段会被过滤，避免覆盖已有属性。

        Returns:
            Dict: Cypher 参数字典
        """
        data = self.model_dump(exclude_none=True, exclude={"label"})
        return data

    def toDict(self) -> Dict[str, Any]:
        """转 dict。"""
        return self.model_dump(exclude_none=True)


# =============================================================================
# 8 类核心节点
# =============================================================================
class CompanyNode(NodeBase):
    """
    公司节点。

    对应 Neo4j 标签: Company
    唯一约束: nodeId
    索引: ticker, name
    """

    label: str = "Company"
    name: str = Field(..., description="公司名称")
    ticker: Optional[str] = Field(None, description="股票代码")
    region: Optional[str] = Field(None, description="所在区域代码 (US/CN/TW/KR/JP/EU)")
    sector: Optional[str] = Field(None, description="所属板块")
    companyType: Optional[str] = Field(None, description="公司类型")
    marketCap: Optional[float] = Field(None, description="市值（美元）")
    tier: int = Field(2, ge=1, le=3, description="产业地位：1=龙头 2=重要 3=跟随")
    tags: List[str] = Field(default_factory=list, description="标签列表")
    description: Optional[str] = Field(None, description="公司描述")
    updatedAt: Optional[datetime] = Field(None, description="最后更新时间")

    @field_validator("tier")
    @classmethod
    def validateTier(cls, v: int) -> int:
        """校验 tier 范围。"""
        if v not in (1, 2, 3):
            raise ValueError("tier must be 1, 2, or 3")
        return v


class ProductNode(NodeBase):
    """
    产品节点。

    对应 Neo4j 标签: Product
    唯一约束: nodeId
    索引: name, category
    """

    label: str = "Product"
    name: str = Field(..., description="产品名称")
    category: str = Field(..., description="产品类别 (GPU/HBM/Packaging/...)")
    vendor: Optional[str] = Field(None, description="供应商公司 nodeId")
    generation: Optional[str] = Field(None, description="产品代际")
    processNode: Optional[str] = Field(None, description="制程节点")
    hbmCapacity: Optional[str] = Field(None, description="HBM 容量配置")
    launchDate: Optional[str] = Field(None, description="发布日期")
    status: str = Field("shipping", description="状态: rumored/announced/shipping/eol")
    tags: List[str] = Field(default_factory=list, description="标签列表")
    updatedAt: Optional[datetime] = Field(None, description="最后更新时间")


class TechnologyNode(NodeBase):
    """
    技术节点。

    对应 Neo4j 标签: Technology
    唯一约束: nodeId
    索引: category
    """

    label: str = "Technology"
    name: str = Field(..., description="技术名称")
    category: str = Field(..., description="技术类别 (Memory/Process/Packaging/...)")
    generation: Optional[str] = Field(None, description="代际")
    bandwidth: Optional[str] = Field(None, description="带宽")
    maturity: str = Field("mass_production", description="成熟度: research/pilot/mass_production/eol")
    suppliers: List[str] = Field(default_factory=list, description="供应商公司 nodeId 列表")
    successor: Optional[str] = Field(None, description="后继技术 nodeId")
    predecessor: Optional[str] = Field(None, description="前代技术 nodeId")
    updatedAt: Optional[datetime] = Field(None, description="最后更新时间")


class FacilityNode(NodeBase):
    """
    工厂/产能节点。

    对应 Neo4j 标签: Facility
    唯一约束: nodeId
    """

    label: str = "Facility"
    name: str = Field(..., description="工厂名称")
    owner: Optional[str] = Field(None, description="所属公司 nodeId")
    region: Optional[str] = Field(None, description="所在区域代码")
    location: Optional[str] = Field(None, description="具体位置")
    processNodes: List[str] = Field(default_factory=list, description="支持制程列表")
    capacityWafersPerMonth: Optional[int] = Field(None, description="月产能（晶圆数）")
    status: str = Field("operating", description="状态: planned/operating/closed")
    updatedAt: Optional[datetime] = Field(None, description="最后更新时间")


class MarketNode(NodeBase):
    """
    市场节点。

    对应 Neo4j 标签: Market
    唯一约束: nodeId
    """

    label: str = "Market"
    name: str = Field(..., description="市场名称")
    category: Optional[str] = Field(None, description="市场类别")
    sizeCurrent: Optional[float] = Field(None, description="当前市场规模（美元）")
    growthYoY: Optional[float] = Field(None, description="同比增长率")
    status: str = Field("balance", description="市场状态: shortage/balance/oversupply")
    severity: Optional[float] = Field(None, ge=0.0, le=1.0, description="紧缺严重度 0-1")
    updatedAt: Optional[datetime] = Field(None, description="最后更新时间")


class MetricNode(NodeBase):
    """
    量化指标节点（由 S3 信号驱动）。

    对应 Neo4j 标签: Metric
    唯一约束: nodeId
    """

    label: str = "Metric"
    name: str = Field(..., description="指标名称")
    category: str = Field(..., description="指标类别: supply/demand/pricing/capacity/...")
    unit: Optional[str] = Field(None, description="单位")
    currentValue: Optional[float] = Field(None, description="当前值")
    previousValue: Optional[float] = Field(None, description="上期值")
    direction: Optional[str] = Field(None, description="方向: expansion/contraction/neutral")
    company: Optional[str] = Field(None, description="关联公司 nodeId")
    lastUpdated: Optional[datetime] = Field(None, description="最后更新时间")
    sourceSignalIds: List[str] = Field(default_factory=list, description="来源信号 ID 列表")


class EventNode(NodeBase):
    """
    产业事件节点（来自 S3 SignalEvent）。

    对应 Neo4j 标签: Event
    唯一约束: nodeId
    索引: status
    """

    label: str = "Event"
    eventId: str = Field(..., description="对应 S3 的 SignalEvent ID")
    metric: Optional[str] = Field(None, description="事件指标")
    company: Optional[str] = Field(None, description="关联公司")
    status: str = Field("emerging", description="状态: emerging/contested/resolved/expired")
    dominantDirection: Optional[str] = Field(None, description="主导方向")
    directionConsensus: Optional[float] = Field(None, ge=0.0, le=1.0, description="方向共识度")
    eventScore: Optional[float] = Field(None, description="事件评分")
    firstSignalAt: Optional[datetime] = Field(None, description="首条信号时间")
    lastSignalAt: Optional[datetime] = Field(None, description="末条信号时间")
    signalCount: Optional[int] = Field(None, description="信号数")
    competingHypotheses: Optional[List[Dict[str, Any]]] = Field(None, description="竞争假设")
    updatedAt: Optional[datetime] = Field(None, description="最后更新时间")

    def toCypherParams(self) -> Dict[str, Any]:
        """重写：nodeId 默认等于 eventId。"""
        data = super().toCypherParams()
        if "nodeId" not in data:
            data["nodeId"] = self.eventId
        return data


class RegionNode(NodeBase):
    """
    地理区域节点。

    对应 Neo4j 标签: Region
    唯一约束: nodeId
    索引: code
    """

    label: str = "Region"
    name: str = Field(..., description="区域名称")
    code: str = Field(..., description="区域代码 (US/CN/TW/KR/JP/EU)")
    role: str = Field("both", description="角色: supplier/demand/both")
    notes: Optional[str] = Field(None, description="备注")


# =============================================================================
# 节点类型注册表
# =============================================================================
NODE_LABEL_TO_CLASS = {
    "Company": CompanyNode,
    "Product": ProductNode,
    "Technology": TechnologyNode,
    "Facility": FacilityNode,
    "Market": MarketNode,
    "Metric": MetricNode,
    "Event": EventNode,
    "Region": RegionNode,
}


def getNodeClass(label: str):
    """
    根据标签获取节点类。

    Args:
        label: 节点标签

    Returns:
        type: 节点 Pydantic 类，未找到返回 None
    """
    return NODE_LABEL_TO_CLASS.get(label)


def createNodeFromDict(label: str, data: Dict[str, Any]) -> Optional[NodeBase]:
    """
    从 dict 创建节点实例。

    Args:
        label: 节点标签
        data: 节点属性字典

    Returns:
        NodeBase 或 None: 节点实例，标签未知返回 None
    """
    nodeClass = getNodeClass(label)
    if nodeClass is None:
        return None
    return nodeClass.model_validate(data)


# =============================================================================
# Cypher 模板生成
# =============================================================================
def buildMergeNodeCypher(label: str) -> str:
    """
    生成 MERGE 节点的 Cypher 语句。

    生成的语句形如：
        MERGE (n:Label {nodeId: $nodeId})
        SET n += $props
        RETURN n

    Args:
        label: 节点标签

    Returns:
        str: Cypher 语句
    """
    return f"MERGE (n:{label} {{nodeId: $nodeId}}) SET n += $props RETURN n"


def buildMatchNodeCypher(label: str, filterField: str = "nodeId") -> str:
    """
    生成 MATCH 节点的 Cypher 语句。

    Args:
        label: 节点标签
        filterField: 过滤字段名

    Returns:
        str: Cypher 语句
    """
    return f"MATCH (n:{label} {{{filterField}: ${filterField}}}) RETURN n"


def buildDeleteNodeCypher(label: str) -> str:
    """生成 DELETE 节点的 Cypher 语句（含关系）。"""
    return f"MATCH (n:{label} {{nodeId: $nodeId}}) DETACH DELETE n"
