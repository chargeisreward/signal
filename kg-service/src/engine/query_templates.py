"""
KG Service — Cypher 查询模板库模块。

提供 5 类核心查询模板：
  1. 供应链查询：查询某公司的供应链上下游
  2. 约束链查询：查询某产品的所有约束环节
  3. 传导路径查询：查询指标间的影响传导路径
  4. 区域产业链查询：查询某区域的产业链
  5. 冲突事件查询：查询当前争议事件

每个模板提供：
  - Cypher 语句生成函数
  - 参数构造函数
  - 结果格式化函数

设计要点：
  - 所有查询参数化，避免 Cypher 注入
  - 支持深度/阈值/跳数等可配置参数
  - 查询结果按相关性排序
"""

from typing import Any, Dict, List, Optional, Tuple

import structlog

logger = structlog.get_logger(__name__)


# =============================================================================
# 1. 供应链查询模板
# =============================================================================
def buildSupplyChainQuery(
    companyId: str,
    *,
    depth: int = 2,
    direction: str = "upstream",
) -> Tuple[str, Dict[str, Any]]:
    """
    构建供应链查询 Cypher。

    查询某公司的上游供应商或下游客户。

    Args:
        companyId: 公司节点 ID（如 co_nvidia）
        depth: 查询深度（1-3 跳，默认 2）
        direction: 方向（upstream=上游供应商，downstream=下游客户，both=双向）

    Returns:
        Tuple[str, Dict]: (Cypher 语句, 参数字典)
    """
    depth = max(1, min(3, depth))

    if direction == "upstream":
        # 上游：谁供应给此公司（反向遍历 SUPPLIED_BY）
        cypher = (
            "MATCH path = (target:Company {nodeId: $companyId})"
            "<-[:SUPPLIES*1.." + str(depth) + "]-(supplier:Company) "
            "RETURN supplier.nodeId AS supplierId, supplier.name AS supplierName, "
            "supplier.region AS region, supplier.tier AS tier, "
            "length(path) AS hops, "
            "[n IN nodes(path) | n.name] AS chain "
            "ORDER BY hops, supplier.tier"
        )
    elif direction == "downstream":
        # 下游：此公司供应给谁
        cypher = (
            "MATCH path = (target:Company {nodeId: $companyId})"
            "-[:SUPPLIES*1.." + str(depth) + "]->(customer:Company) "
            "RETURN customer.nodeId AS customerId, customer.name AS customerName, "
            "customer.region AS region, customer.tier AS tier, "
            "length(path) AS hops, "
            "[n IN nodes(path) | n.name] AS chain "
            "ORDER BY hops, customer.tier"
        )
    else:
        # 双向
        cypher = (
            "MATCH path = (target:Company {nodeId: $companyId})"
            "-[:SUPPLIES*1.." + str(depth) + "]-(related:Company) "
            "WHERE related.nodeId <> $companyId "
            "RETURN related.nodeId AS relatedId, related.name AS relatedName, "
            "related.region AS region, related.tier AS tier, "
            "length(path) AS hops, "
            "[n IN nodes(path) | n.name] AS chain, "
            "CASE WHEN startNode(path) = target THEN 'downstream' ELSE 'upstream' END AS direction "
            "ORDER BY hops, related.tier"
        )

    return cypher, {"companyId": companyId}


def buildProductSupplyChainQuery(
    productId: str,
    *,
    depth: int = 2,
) -> Tuple[str, Dict[str, Any]]:
    """
    构建产品供应链查询 Cypher。

    查询某产品的上游供应产品（如 H100 ← HBM3E ← 晶圆）。

    Args:
        productId: 产品节点 ID（如 prod_h100）
        depth: 查询深度（1-3 跳）

    Returns:
        Tuple[str, Dict]: (Cypher 语句, 参数字典)
    """
    depth = max(1, min(3, depth))

    cypher = (
        "MATCH path = (target:Product {nodeId: $productId})"
        "<-[:SUPPLIED_BY*1.." + str(depth) + "]-(supplier:Product) "
        "RETURN supplier.nodeId AS supplierId, supplier.name AS supplierName, "
        "supplier.category AS category, supplier.vendor AS vendor, "
        "length(path) AS hops, "
        "[n IN nodes(path) | n.name] AS chain, "
        "[r IN relationships(path) | {type: type(r), baseWeight: r.baseWeight, "
        "dynamicWeight: r.dynamicWeight, constraint: r.constraint}] AS edges "
        "ORDER BY hops"
    )

    return cypher, {"productId": productId}


# =============================================================================
# 2. 约束链查询模板
# =============================================================================
def buildConstraintChainQuery(
    productId: str,
    *,
    threshold: float = 0.7,
) -> Tuple[str, Dict[str, Any]]:
    """
    构建产品约束链查询 Cypher。

    查询某产品的所有约束环节（constraint > threshold 的 SUPPLIED_BY 边）。

    Args:
        productId: 产品节点 ID
        threshold: 约束强度阈值（0.0-1.0，默认 0.7）

    Returns:
        Tuple[str, Dict]: (Cypher 语句, 参数字典)
    """
    cypher = (
        "MATCH (target:Product {nodeId: $productId})"
        "<-[r:SUPPLIED_BY]-(supplier:Product) "
        "WHERE r.constraint >= $threshold "
        "RETURN supplier.nodeId AS supplierId, supplier.name AS supplierName, "
        "supplier.category AS category, "
        "r.constraint AS constraint, "
        "r.baseWeight AS baseWeight, "
        "r.dynamicWeight AS dynamicWeight, "
        "r.signalBoost AS signalBoost, "
        "r.conflictDiscount AS conflictDiscount, "
        "r.uncertainty AS uncertainty, "
        "r.lastSignalAt AS lastSignalAt, "
        "r.supportingSignals AS supportingSignals "
        "ORDER BY r.constraint DESC"
    )

    return cypher, {"productId": productId, "threshold": threshold}


def buildAllConstraintsQuery(
    *,
    threshold: float = 0.7,
    limit: int = 50,
) -> Tuple[str, Dict[str, Any]]:
    """
    构建全局约束链查询 Cypher。

    查询所有高约束的供应关系。

    Args:
        threshold: 约束强度阈值
        limit: 返回数量上限

    Returns:
        Tuple[str, Dict]: (Cypher 语句, 参数字典)
    """
    cypher = (
        "MATCH (product:Product)<-[r:SUPPLIED_BY]-(supplier:Product) "
        "WHERE r.constraint >= $threshold "
        "RETURN product.nodeId AS productId, product.name AS productName, "
        "supplier.nodeId AS supplierId, supplier.name AS supplierName, "
        "r.constraint AS constraint, "
        "r.dynamicWeight AS dynamicWeight, "
        "r.uncertainty AS uncertainty "
        "ORDER BY r.constraint DESC "
        "LIMIT $limit"
    )

    return cypher, {"threshold": threshold, "limit": limit}


# =============================================================================
# 3. 传导路径查询模板
# =============================================================================
def buildTransmissionPathQuery(
    fromNodeId: str,
    toNodeId: str,
    *,
    maxHops: int = 5,
    limit: int = 5,
) -> Tuple[str, Dict[str, Any]]:
    """
    构建传导路径查询 Cypher。

    查询从源指标到目标指标的影响传导路径。
    路径强度 = ∏(edge.dynamicWeight)

    Args:
        fromNodeId: 起点节点 ID（如 met_hbm_capacity）
        toNodeId: 终点节点 ID（如 met_inference_price）
        maxHops: 最大跳数（1-5，默认 5）
        limit: 返回路径数量上限

    Returns:
        Tuple[str, Dict]: (Cypher 语句, 参数字典)
    """
    maxHops = max(1, min(5, maxHops))

    cypher = (
        "MATCH path = (source {nodeId: $fromNodeId})"
        "-[r:DRIVES*1.." + str(maxHops) + "]->(target {nodeId: $toNodeId}) "
        "RETURN path, "
        "[n IN nodes(path) | {nodeId: n.nodeId, name: n.name, "
        "label: labels(n)[0]}] AS nodes, "
        "[r IN relationships(path) | {type: type(r), "
        "dynamicWeight: r.dynamicWeight, baseWeight: r.baseWeight, "
        "direction: r.direction}] AS edges, "
        "length(path) AS hops, "
        "reduce(total = 1.0, r IN relationships(path) | "
        "total * coalesce(r.dynamicWeight, r.baseWeight, 0.5)) AS pathStrength "
        "ORDER BY pathStrength DESC "
        "LIMIT $limit"
    )

    return cypher, {
        "fromNodeId": fromNodeId,
        "toNodeId": toNodeId,
        "limit": limit,
    }


def buildAllTransmissionPathsQuery(
    *,
    maxHops: int = 5,
    minStrength: float = 0.3,
    limit: int = 20,
) -> Tuple[str, Dict[str, Any]]:
    """
    构建全图传导路径查询 Cypher。

    查询所有高强度的传导路径。

    Args:
        maxHops: 最大跳数
        minStrength: 最小路径强度阈值
        limit: 返回数量上限

    Returns:
        Tuple[str, Dict]: (Cypher 语句, 参数字典)
    """
    maxHops = max(1, min(5, maxHops))

    cypher = (
        "MATCH path = (source:Metric)-[r:DRIVES*1.." + str(maxHops) + "]->(target:Metric) "
        "WHERE source.nodeId <> target.nodeId "
        "WITH path, source, target, "
        "reduce(total = 1.0, r IN relationships(path) | "
        "total * coalesce(r.dynamicWeight, r.baseWeight, 0.5)) AS pathStrength "
        "WHERE pathStrength >= $minStrength "
        "RETURN source.nodeId AS fromNodeId, source.name AS fromName, "
        "target.nodeId AS toNodeId, target.name AS toName, "
        "[n IN nodes(path) | n.name] AS chain, "
        "length(path) AS hops, pathStrength "
        "ORDER BY pathStrength DESC "
        "LIMIT $limit"
    )

    return cypher, {"minStrength": minStrength, "limit": limit}


# =============================================================================
# 4. 区域产业链查询模板
# =============================================================================
def buildRegionIndustryQuery(
    regionCode: str,
    *,
    categories: Optional[List[str]] = None,
) -> Tuple[str, Dict[str, Any]]:
    """
    构建区域产业链查询 Cypher。

    查询某区域的公司及其产品。

    Args:
        regionCode: 区域代码（US/CN/TW/KR/JP/EU）
        categories: 产品类别过滤（如 ["GPU", "HBM"]），None 表示所有

    Returns:
        Tuple[str, Dict]: (Cypher 语句, 参数字典)
    """
    if categories:
        cypher = (
            "MATCH (c:Company)-[:LOCATED_IN]->(r:Region {code: $regionCode}) "
            "OPTIONAL MATCH (c)-[:SUPPLIES]->(p:Product) "
            "WHERE p.category IN $categories "
            "RETURN c.nodeId AS companyId, c.name AS companyName, "
            "c.sector AS sector, c.tier AS tier, "
            "collect(DISTINCT {nodeId: p.nodeId, name: p.name, "
            "category: p.category, status: p.status}) AS products "
            "ORDER BY c.tier, c.name"
        )
        return cypher, {"regionCode": regionCode, "categories": categories}
    else:
        cypher = (
            "MATCH (c:Company)-[:LOCATED_IN]->(r:Region {code: $regionCode}) "
            "OPTIONAL MATCH (c)-[:SUPPLIES]->(p:Product) "
            "RETURN c.nodeId AS companyId, c.name AS companyName, "
            "c.sector AS sector, c.tier AS tier, "
            "collect(DISTINCT {nodeId: p.nodeId, name: p.name, "
            "category: p.category, status: p.status}) AS products "
            "ORDER BY c.tier, c.name"
        )
        return cypher, {"regionCode": regionCode}


def buildRegionSummaryQuery(regionCode: str) -> Tuple[str, Dict[str, Any]]:
    """
    构建区域产业链汇总查询 Cypher。

    返回区域的公司数、产品数、主要板块等汇总信息。

    Args:
        regionCode: 区域代码

    Returns:
        Tuple[str, Dict]: (Cypher 语句, 参数字典)
    """
    cypher = (
        "MATCH (c:Company)-[:LOCATED_IN]->(r:Region {code: $regionCode}) "
        "OPTIONAL MATCH (c)-[:SUPPLIES]->(p:Product) "
        "RETURN r.code AS regionCode, r.name AS regionName, "
        "count(DISTINCT c) AS companyCount, "
        "count(DISTINCT p) AS productCount, "
        "collect(DISTINCT c.sector) AS sectors, "
        "collect(DISTINCT p.category) AS productCategories"
    )

    return cypher, {"regionCode": regionCode}


# =============================================================================
# 5. 冲突事件查询模板
# =============================================================================
def buildActiveEventsQuery(
    *,
    status: Optional[str] = None,
    minScore: float = 0.0,
    limit: int = 50,
) -> Tuple[str, Dict[str, Any]]:
    """
    构建活跃事件查询 Cypher。

    查询当前活跃的产业事件（emerging/contested/resolved）。

    Args:
        status: 事件状态过滤（None 表示所有非 expired）
        minScore: 最小事件评分阈值
        limit: 返回数量上限

    Returns:
        Tuple[str, Dict]: (Cypher 语句, 参数字典)
    """
    if status:
        cypher = (
            "MATCH (e:Event {status: $status}) "
            "WHERE coalesce(e.eventScore, 0) >= $minScore "
            "RETURN e.nodeId AS nodeId, e.eventId AS eventId, "
            "e.metric AS metric, e.company AS company, "
            "e.status AS status, e.dominantDirection AS dominantDirection, "
            "e.directionConsensus AS directionConsensus, "
            "e.eventScore AS eventScore, "
            "e.competingHypotheses AS competingHypotheses, "
            "e.signalCount AS signalCount, "
            "e.lastSignalAt AS lastSignalAt "
            "ORDER BY e.eventScore DESC "
            "LIMIT $limit"
        )
        return cypher, {"status": status, "minScore": minScore, "limit": limit}
    else:
        cypher = (
            "MATCH (e:Event) "
            "WHERE e.status <> 'expired' AND coalesce(e.eventScore, 0) >= $minScore "
            "RETURN e.nodeId AS nodeId, e.eventId AS eventId, "
            "e.metric AS metric, e.company AS company, "
            "e.status AS status, e.dominantDirection AS dominantDirection, "
            "e.directionConsensus AS directionConsensus, "
            "e.eventScore AS eventScore, "
            "e.competingHypotheses AS competingHypotheses, "
            "e.signalCount AS signalCount, "
            "e.lastSignalAt AS lastSignalAt "
            "ORDER BY e.eventScore DESC "
            "LIMIT $limit"
        )
        return cypher, {"minScore": minScore, "limit": limit}


def buildEventImpactQuery(eventId: str) -> Tuple[str, Dict[str, Any]]:
    """
    构建事件影响查询 Cypher。

    查询某事件影响的所有节点和边。

    Args:
        eventId: 事件 ID

    Returns:
        Tuple[str, Dict]: (Cypher 语句, 参数字典)
    """
    cypher = (
        "MATCH (e:Event {nodeId: $eventNodeId})-[r:IMPACTS]->(target) "
        "RETURN target.nodeId AS targetId, labels(target)[0] AS targetLabel, "
        "target.name AS targetName, "
        "r.baseWeight AS baseWeight, "
        "r.dynamicWeight AS dynamicWeight, "
        "r.uncertainty AS uncertainty, "
        "r.supportingSignals AS supportingSignals "
        "ORDER BY r.dynamicWeight DESC"
    )

    return cypher, {"eventNodeId": f"evt_{eventId}"}


# =============================================================================
# 6. 国产替代查询模板
# =============================================================================
def buildSubstituteQuery(
    productId: str,
    *,
    minProgress: float = 0.0,
) -> Tuple[str, Dict[str, Any]]:
    """
    构建国产替代查询 Cypher。

    查询某产品的国产替代产品。

    Args:
        productId: 原始产品节点 ID（如 prod_h100）
        minProgress: 最小替代进度阈值（0.0-1.0）

    Returns:
        Tuple[str, Dict]: (Cypher 语句, 参数字典)
    """
    cypher = (
        "MATCH (original:Product {nodeId: $productId})"
        "<-[r:SUBSTITUTE_OF]-(substitute:Product) "
        "WHERE coalesce(r.substitutionProgress, 0) >= $minProgress "
        "RETURN substitute.nodeId AS substituteId, "
        "substitute.name AS substituteName, "
        "substitute.vendor AS vendor, "
        "r.substitutionProgress AS progress, "
        "r.performanceGap AS performanceGap, "
        "r.ecosystemMaturity AS ecosystemMaturity, "
        "r.policySupport AS policySupport, "
        "r.estimatedTimeToParity AS estimatedTimeToParity, "
        "r.constraints AS constraints, "
        "r.dynamicWeight AS dynamicWeight "
        "ORDER BY r.substitutionProgress DESC"
    )

    return cypher, {"productId": productId, "minProgress": minProgress}


def buildChinaSubstitutionSummaryQuery() -> Tuple[str, Dict[str, Any]]:
    """
    构建中国国产替代汇总查询 Cypher。

    返回所有国产替代关系的汇总。

    Returns:
        Tuple[str, Dict]: (Cypher 语句, 参数字典)
    """
    cypher = (
        "MATCH (original:Product)<-[r:SUBSTITUTE_OF]-(substitute:Product) "
        "RETURN original.nodeId AS originalId, original.name AS originalName, "
        "substitute.nodeId AS substituteId, substitute.name AS substituteName, "
        "substitute.vendor AS vendor, "
        "r.substitutionProgress AS progress, "
        "r.performanceGap AS performanceGap, "
        "r.ecosystemMaturity AS ecosystemMaturity, "
        "r.policySupport AS policySupport, "
        "r.estimatedTimeToParity AS estimatedTimeToParity "
        "ORDER BY r.substitutionProgress DESC"
    )

    return cypher, {}


# =============================================================================
# 7. 节点详情查询模板
# =============================================================================
def buildNodeDetailQuery(nodeId: str) -> Tuple[str, Dict[str, Any]]:
    """
    构建节点详情查询 Cypher。

    Args:
        nodeId: 节点 ID

    Returns:
        Tuple[str, Dict]: (Cypher 语句, 参数字典)
    """
    cypher = (
        "MATCH (n {nodeId: $nodeId}) "
        "RETURN n, labels(n) AS labels"
    )

    return cypher, {"nodeId": nodeId}


def buildNodeNeighborsQuery(
    nodeId: str,
    *,
    edgeTypes: Optional[List[str]] = None,
    limit: int = 50,
) -> Tuple[str, Dict[str, Any]]:
    """
    构建节点邻居查询 Cypher。

    Args:
        nodeId: 节点 ID
        edgeTypes: 边类型过滤（None 表示所有边）
        limit: 返回数量上限

    Returns:
        Tuple[str, Dict]: (Cypher 语句, 参数字典)
    """
    if edgeTypes:
        typesFilter = "|".join(edgeTypes)
        cypher = (
            "MATCH (n {nodeId: $nodeId})-[r]-(neighbor) "
            "WHERE type(r) IN $edgeTypes "
            "RETURN neighbor.nodeId AS neighborId, "
            "labels(neighbor)[0] AS neighborLabel, "
            "neighbor.name AS neighborName, "
            "type(r) AS edgeType, "
            "coalesce(r.dynamicWeight, r.baseWeight) AS weight, "
            "CASE WHEN startNode(r) = n THEN 'outgoing' ELSE 'incoming' END AS direction "
            "ORDER BY weight DESC "
            "LIMIT $limit"
        )
        return cypher, {"nodeId": nodeId, "edgeTypes": edgeTypes, "limit": limit}
    else:
        cypher = (
            "MATCH (n {nodeId: $nodeId})-[r]-(neighbor) "
            "RETURN neighbor.nodeId AS neighborId, "
            "labels(neighbor)[0] AS neighborLabel, "
            "neighbor.name AS neighborName, "
            "type(r) AS edgeType, "
            "coalesce(r.dynamicWeight, r.baseWeight) AS weight, "
            "CASE WHEN startNode(r) = n THEN 'outgoing' ELSE 'incoming' END AS direction "
            "ORDER BY weight DESC "
            "LIMIT $limit"
        )
        return cypher, {"nodeId": nodeId, "limit": limit}


# =============================================================================
# 8. 图谱统计查询模板
# =============================================================================
def buildGraphStatsQuery() -> str:
    """
    构建图谱统计查询 Cypher。

    Returns:
        str: Cypher 语句
    """
    return (
        "MATCH (n) "
        "WITH count(n) AS nodeCount, "
        "collect(DISTINCT labels(n)[0]) AS nodeLabels "
        "OPTIONAL MATCH ()-[r]->() "
        "RETURN nodeCount, nodeLabels, count(r) AS edgeCount, "
        "collect(DISTINCT type(r)) AS edgeTypes"
    )


def buildNodeCountByLabelQuery() -> str:
    """构建按标签统计节点数量的 Cypher。"""
    return (
        "MATCH (n) "
        "RETURN labels(n)[0] AS label, count(n) AS count "
        "ORDER BY count DESC"
    )


def buildEdgeCountByTypeQuery() -> str:
    """构建按类型统计边数量的 Cypher。"""
    return (
        "MATCH ()-[r]->() "
        "RETURN type(r) AS type, count(r) AS count "
        "ORDER BY count DESC"
    )


# =============================================================================
# 9. 查询模板注册表
# =============================================================================
QUERY_TEMPLATES = {
    "supplyChain": {
        "description": "查询公司供应链上下游",
        "builder": buildSupplyChainQuery,
    },
    "productSupplyChain": {
        "description": "查询产品供应链",
        "builder": buildProductSupplyChainQuery,
    },
    "constraintChain": {
        "description": "查询产品约束链",
        "builder": buildConstraintChainQuery,
    },
    "allConstraints": {
        "description": "查询全局约束链",
        "builder": buildAllConstraintsQuery,
    },
    "transmissionPath": {
        "description": "查询传导路径",
        "builder": buildTransmissionPathQuery,
    },
    "allTransmissionPaths": {
        "description": "查询全图传导路径",
        "builder": buildAllTransmissionPathsQuery,
    },
    "regionIndustry": {
        "description": "查询区域产业链",
        "builder": buildRegionIndustryQuery,
    },
    "regionSummary": {
        "description": "查询区域汇总",
        "builder": buildRegionSummaryQuery,
    },
    "activeEvents": {
        "description": "查询活跃事件",
        "builder": buildActiveEventsQuery,
    },
    "eventImpact": {
        "description": "查询事件影响",
        "builder": buildEventImpactQuery,
    },
    "substitute": {
        "description": "查询国产替代",
        "builder": buildSubstituteQuery,
    },
    "chinaSubstitutionSummary": {
        "description": "查询中国国产替代汇总",
        "builder": buildChinaSubstitutionSummaryQuery,
    },
    "nodeDetail": {
        "description": "查询节点详情",
        "builder": buildNodeDetailQuery,
    },
    "nodeNeighbors": {
        "description": "查询节点邻居",
        "builder": buildNodeNeighborsQuery,
    },
}


def getQueryTemplate(name: str) -> Optional[Dict[str, Any]]:
    """
    获取查询模板。

    Args:
        name: 模板名称

    Returns:
        Dict 或 None: 模板信息
    """
    return QUERY_TEMPLATES.get(name)


def listQueryTemplates() -> List[str]:
    """列出所有查询模板名称。"""
    return list(QUERY_TEMPLATES.keys())


# =============================================================================
# 10. 结果格式化函数
# =============================================================================
def formatSupplyChainResult(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    格式化供应链查询结果。

    Args:
        records: Neo4j 查询结果

    Returns:
        List[Dict]: 格式化后的结果
    """
    return [
        {
            "nodeId": r.get("supplierId") or r.get("customerId") or r.get("relatedId"),
            "name": r.get("supplierName") or r.get("customerName") or r.get("relatedName"),
            "region": r.get("region"),
            "tier": r.get("tier"),
            "hops": r.get("hops"),
            "chain": r.get("chain", []),
            "direction": r.get("direction", "upstream"),
        }
        for r in records
    ]


def formatConstraintChainResult(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """格式化约束链查询结果。"""
    return [
        {
            "supplierId": r.get("supplierId"),
            "supplierName": r.get("supplierName"),
            "category": r.get("category"),
            "constraint": r.get("constraint"),
            "baseWeight": r.get("baseWeight"),
            "dynamicWeight": r.get("dynamicWeight"),
            "signalBoost": r.get("signalBoost"),
            "conflictDiscount": r.get("conflictDiscount"),
            "uncertainty": r.get("uncertainty"),
            "lastSignalAt": r.get("lastSignalAt"),
            "signalCount": len(r.get("supportingSignals") or []),
        }
        for r in records
    ]


def formatTransmissionPathResult(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """格式化传导路径查询结果。"""
    return [
        {
            "nodes": r.get("nodes", []),
            "edges": r.get("edges", []),
            "hops": r.get("hops"),
            "pathStrength": r.get("pathStrength"),
            "chain": [n.get("name") for n in r.get("nodes", [])],
        }
        for r in records
    ]


def formatRegionIndustryResult(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """格式化区域产业链查询结果。"""
    return [
        {
            "companyId": r.get("companyId"),
            "companyName": r.get("companyName"),
            "sector": r.get("sector"),
            "tier": r.get("tier"),
            "products": r.get("products", []),
        }
        for r in records
    ]


def formatEventsResult(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """格式化事件查询结果。"""
    return [
        {
            "nodeId": r.get("nodeId"),
            "eventId": r.get("eventId"),
            "metric": r.get("metric"),
            "company": r.get("company"),
            "status": r.get("status"),
            "dominantDirection": r.get("dominantDirection"),
            "directionConsensus": r.get("directionConsensus"),
            "eventScore": r.get("eventScore"),
            "competingHypotheses": r.get("competingHypotheses"),
            "signalCount": r.get("signalCount"),
            "lastSignalAt": r.get("lastSignalAt"),
        }
        for r in records
    ]


def formatSubstituteResult(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """格式化国产替代查询结果。"""
    return [
        {
            "substituteId": r.get("substituteId"),
            "substituteName": r.get("substituteName"),
            "vendor": r.get("vendor"),
            "progress": r.get("progress"),
            "performanceGap": r.get("performanceGap"),
            "ecosystemMaturity": r.get("ecosystemMaturity"),
            "policySupport": r.get("policySupport"),
            "estimatedTimeToParity": r.get("estimatedTimeToParity"),
            "constraints": r.get("constraints", []),
            "dynamicWeight": r.get("dynamicWeight"),
        }
        for r in records
    ]
