"""
KG Service — 图谱可视化数据接口模块。

提供多种前端可视化库兼容的数据格式：
  1. vis.js 格式（默认）：{ nodes: [{id, label, ...}], edges: [{id, from, to, ...}] }
  2. d3.js 格式：{ nodes: [...], links: [{source, target, ...}] }
  3. cytoscape 格式：{ elements: [{data: {...}}, ...] }
  4. sigma.js 格式：{ nodes: [{id, label, x, y, size, color}], edges: [{id, source, target, ...}] }

接口列表：
  - GET /api/v1/visualize/graph          全图概览
  - GET /api/v1/visualize/subgraph       以节点为中心的子图
  - GET /api/v1/visualize/region         区域产业链可视化
  - GET /api/v1/visualize/path           传导路径可视化
  - GET /api/v1/visualize/company        公司关系图
  - GET /api/v1/visualize/layouts        支持的布局列表

设计要点：
  - 节点按标签自动着色（8 类节点 8 种颜色）
  - 节点按 tier 调整大小（tier 1 最大）
  - 边按类型自动着色（11 类边 11 种颜色）
  - 边按权重调整粗细
  - 支持 limit 限制返回数量
  - 支持 format 参数切换输出格式
"""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import structlog
from fastapi import APIRouter, HTTPException, Query, status

from src.db.neo4j_client import neo4jClient
from src.engine.query_templates import (
    buildNodeDetailQuery,
    buildNodeNeighborsQuery,
    buildRegionIndustryQuery,
    buildTransmissionPathQuery,
)

logger = structlog.get_logger(__name__)


# =============================================================================
# 路由定义
# =============================================================================
router = APIRouter(prefix="/api/v1/visualize", tags=["kg-visualize"])


# =============================================================================
# 样式常量
# =============================================================================
# 8 类节点标签颜色（vis.js HSL 格式）
NODE_LABEL_COLORS: Dict[str, str] = {
    "Company": "#4A90D9",      # 蓝色
    "Product": "#F5A623",      # 橙色
    "Technology": "#7ED321",   # 绿色
    "Facility": "#BD10E0",     # 紫色
    "Market": "#D0021B",       # 红色
    "Metric": "#50E3C2",       # 青色
    "Event": "#F8E71C",        # 黄色
    "Region": "#9B9B9B",       # 灰色
}

# 11 类边类型颜色
EDGE_TYPE_COLORS: Dict[str, str] = {
    "SUPPLIES": "#4A90D9",
    "PRODUCES_AT": "#BD10E0",
    "USES_TECH": "#7ED321",
    "SUPPLIED_BY": "#F5A623",
    "PART_OF": "#9B9B9B",
    "COMPETES_WITH": "#D0021B",
    "IMPACTS": "#F8E71C",
    "DRIVES": "#50E3C2",
    "LOCATED_IN": "#B8E986",
    "DEPENDS_ON": "#4A4A4A",
    "SUBSTITUTE_OF": "#E91E63",
}

# 节点 tier 对应的大小
NODE_TIER_SIZES: Dict[int, int] = {
    1: 30,
    2: 22,
    3: 16,
    4: 12,
}
DEFAULT_NODE_SIZE = 16
DEFAULT_EDGE_WIDTH = 1.5
MAX_EDGE_WIDTH = 5.0


# =============================================================================
# 工具函数
# =============================================================================
def getNodeColor(label: str) -> str:
    """
    根据节点标签获取颜色。

    Args:
        label: 节点标签

    Returns:
        str: 颜色值（hex）
    """
    return NODE_LABEL_COLORS.get(label, "#888888")


def getEdgeColor(edgeType: str) -> str:
    """
    根据边类型获取颜色。

    Args:
        edgeType: 边类型

    Returns:
        str: 颜色值（hex）
    """
    return EDGE_TYPE_COLORS.get(edgeType, "#888888")


def getNodeSize(properties: Dict[str, Any]) -> int:
    """
    根据节点属性获取大小。

    Args:
        properties: 节点属性

    Returns:
        int: 节点大小
    """
    tier = properties.get("tier")
    if tier is not None:
        try:
            return NODE_TIER_SIZES.get(int(tier), DEFAULT_NODE_SIZE)
        except (ValueError, TypeError):
            pass
    return DEFAULT_NODE_SIZE


def getEdgeWidth(weight: Optional[float]) -> float:
    """
    根据权重获取边粗细。

    Args:
        weight: 边权重（0.0-1.0）

    Returns:
        float: 边粗细
    """
    if weight is None:
        return DEFAULT_EDGE_WIDTH
    return max(DEFAULT_EDGE_WIDTH, min(MAX_EDGE_WIDTH, weight * MAX_EDGE_WIDTH))


def buildVisNode(
    nodeId: str,
    label: str,
    properties: Dict[str, Any],
) -> Dict[str, Any]:
    """
    构建 vis.js 格式节点。

    Args:
        nodeId: 节点 ID
        label: 节点标签
        properties: 节点属性

    Returns:
        Dict: vis.js 节点
    """
    name = properties.get("name", nodeId)
    return {
        "id": nodeId,
        "label": name,
        "group": label,
        "color": {"background": getNodeColor(label), "border": getNodeColor(label)},
        "size": getNodeSize(properties),
        "font": {"size": 14},
        "title": f"{label}: {name}",  # 悬停提示
        "properties": properties,
    }


def buildVisEdge(
    edgeId: str,
    fromId: str,
    toId: str,
    edgeType: str,
    weight: Optional[float] = None,
) -> Dict[str, Any]:
    """
    构建 vis.js 格式边。

    Args:
        edgeId: 边 ID
        fromId: 起点节点 ID
        toId: 终点节点 ID
        edgeType: 边类型
        weight: 边权重

    Returns:
        Dict: vis.js 边
    """
    return {
        "id": edgeId,
        "from": fromId,
        "to": toId,
        "label": edgeType,
        "color": {"color": getEdgeColor(edgeType)},
        "width": getEdgeWidth(weight),
        "arrows": "to",
        "title": f"{edgeType} (weight={weight:.3f})" if weight else edgeType,
    }


def convertFormat(
    nodes: List[Dict[str, Any]],
    edges: List[Dict[str, Any]],
    fmt: str,
) -> Dict[str, Any]:
    """
    转换为指定格式。

    Args:
        nodes: vis.js 节点列表
        edges: vis.js 边列表
        fmt: 目标格式（vis/d3/cytoscape/sigma）

    Returns:
        Dict: 转换后的数据
    """
    if fmt == "vis":
        return {"nodes": nodes, "edges": edges}

    if fmt == "d3":
        # d3.js 使用 source/target 而非 from/to
        d3Edges = [
            {
                "source": e["from"],
                "target": e["to"],
                "type": e.get("label"),
                "weight": e.get("width", 1.0),
                "color": e.get("color", {}).get("color"),
            }
            for e in edges
        ]
        return {"nodes": nodes, "links": d3Edges}

    if fmt == "cytoscape":
        # cytoscape 使用 elements 数组
        elements = []
        for n in nodes:
            elements.append({
                "data": {
                    "id": n["id"],
                    "label": n.get("label"),
                    "type": n.get("group"),
                    "color": n.get("color", {}).get("background"),
                    "size": n.get("size"),
                    **n.get("properties", {}),
                }
            })
        for e in edges:
            elements.append({
                "data": {
                    "id": e["id"],
                    "source": e["from"],
                    "target": e["to"],
                    "label": e.get("label"),
                    "color": e.get("color", {}).get("color"),
                    "width": e.get("width"),
                }
            })
        return {"elements": elements}

    if fmt == "sigma":
        # sigma.js 需要坐标，这里给默认值
        sigmaNodes = [
            {
                "id": n["id"],
                "label": n.get("label"),
                "x": hash(n["id"]) % 1000 / 100.0,  # 伪随机坐标
                "y": hash(n["id"] + "y") % 1000 / 100.0,
                "size": n.get("size", 10),
                "color": n.get("color", {}).get("background"),
            }
            for n in nodes
        ]
        sigmaEdges = [
            {
                "id": e["id"],
                "source": e["from"],
                "target": e["to"],
                "color": e.get("color", {}).get("color"),
                "size": e.get("width", 1.0),
            }
            for e in edges
        ]
        return {"nodes": sigmaNodes, "edges": sigmaEdges}

    # 默认 vis 格式
    return {"nodes": nodes, "edges": edges}


# =============================================================================
# 1. 全图概览
# =============================================================================
@router.get("/graph")
async def visualizeFullGraph(
    format: str = Query("vis", pattern="^(vis|d3|cytoscape|sigma)$", description="输出格式"),
    limit: int = Query(200, ge=1, le=1000, description="节点数量上限"),
    labelFilter: Optional[str] = Query(None, alias="labels", description="节点标签过滤（逗号分隔）"),
    edgeTypeFilter: Optional[str] = Query(None, alias="edgeTypes", description="边类型过滤（逗号分隔）"),
    minWeight: float = Query(0.0, ge=0.0, le=1.0, description="最小权重阈值"),
) -> Dict[str, Any]:
    """
    全图概览可视化数据。

    Args:
        format: 输出格式（vis/d3/cytoscape/sigma）
        limit: 节点数量上限
        labelFilter: 节点标签过滤（逗号分隔，如 Company,Product）
        edgeTypeFilter: 边类型过滤（逗号分隔，如 SUPPLIES,DRIVES）
        minWeight: 最小权重阈值

    Returns:
        Dict: 可视化数据
    """
    startTime = datetime.now(timezone.utc)
    try:
        labels = (
            [l.strip() for l in labelFilter.split(",") if l.strip()]
            if labelFilter
            else None
        )
        edgeTypes = (
            [t.strip() for t in edgeTypeFilter.split(",") if t.strip()]
            if edgeTypeFilter
            else None
        )

        # 查询节点
        if labels:
            labelPattern = "|".join(labels)
            nodeCypher = (
                f"MATCH (n) WHERE labels(n)[0] IN $labels "
                "RETURN n.nodeId AS nodeId, labels(n)[0] AS label, "
                "properties(n) AS props "
                "LIMIT $limit"
            )
            nodeRecords = await neo4jClient.run(
                nodeCypher, {"labels": labels, "limit": limit}
            )
        else:
            nodeCypher = (
                "MATCH (n) "
                "RETURN n.nodeId AS nodeId, labels(n)[0] AS label, "
                "properties(n) AS props "
                "LIMIT $limit"
            )
            nodeRecords = await neo4jClient.run(nodeCypher, {"limit": limit})

        # 构建节点
        nodes: List[Dict[str, Any]] = []
        nodeIds: set = set()
        for r in nodeRecords:
            nodeId = r.get("nodeId")
            if nodeId and nodeId not in nodeIds:
                props = r.get("props", {})
                nodes.append(buildVisNode(nodeId, r.get("label", "Unknown"), props))
                nodeIds.add(nodeId)

        # 查询边（仅限已加载节点之间）
        if nodeIds:
            if edgeTypes:
                edgeCypher = (
                    "MATCH (a)-[r]->(b) "
                    "WHERE a.nodeId IN $nodeIds AND b.nodeId IN $nodeIds "
                    "AND type(r) IN $edgeTypes "
                    "AND coalesce(r.dynamicWeight, r.baseWeight, 0.5) >= $minWeight "
                    "RETURN a.nodeId AS from, b.nodeId AS to, "
                    "type(r) AS type, "
                    "coalesce(r.dynamicWeight, r.baseWeight) AS weight "
                    "LIMIT $limit"
                )
                edgeRecords = await neo4jClient.run(
                    edgeCypher,
                    {
                        "nodeIds": list(nodeIds),
                        "edgeTypes": edgeTypes,
                        "minWeight": minWeight,
                        "limit": limit * 2,
                    },
                )
            else:
                edgeCypher = (
                    "MATCH (a)-[r]->(b) "
                    "WHERE a.nodeId IN $nodeIds AND b.nodeId IN $nodeIds "
                    "AND coalesce(r.dynamicWeight, r.baseWeight, 0.5) >= $minWeight "
                    "RETURN a.nodeId AS from, b.nodeId AS to, "
                    "type(r) AS type, "
                    "coalesce(r.dynamicWeight, r.baseWeight) AS weight "
                    "LIMIT $limit"
                )
                edgeRecords = await neo4jClient.run(
                    edgeCypher,
                    {
                        "nodeIds": list(nodeIds),
                        "minWeight": minWeight,
                        "limit": limit * 2,
                    },
                )
        else:
            edgeRecords = []

        # 构建边
        edges: List[Dict[str, Any]] = []
        for i, r in enumerate(edgeRecords):
            edges.append(
                buildVisEdge(
                    f"e{i+1}",
                    r.get("from"),
                    r.get("to"),
                    r.get("type", "RELATED"),
                    r.get("weight"),
                )
            )

        # 格式转换
        result = convertFormat(nodes, edges, format)
        result.update({
            "format": format,
            "nodeCount": len(nodes),
            "edgeCount": len(edges),
            "filters": {
                "labels": labels,
                "edgeTypes": edgeTypes,
                "minWeight": minWeight,
            },
            "generatedAt": datetime.now(timezone.utc).isoformat(),
        })

        duration = (datetime.now(timezone.utc) - startTime).total_seconds()
        logger.info(
            "visualizeFullGraphOk",
            format=format,
            nodeCount=len(nodes),
            edgeCount=len(edges),
            duration=duration,
        )
        return result
    except Exception as exc:
        logger.error("visualizeFullGraphFailed", error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Full graph visualization failed: {exc}",
        )


# =============================================================================
# 2. 子图可视化（以节点为中心）
# =============================================================================
@router.get("/subgraph")
async def visualizeSubgraph(
    center: str = Query(..., description="中心节点 ID"),
    depth: int = Query(1, ge=1, le=3, description="展开深度"),
    format: str = Query("vis", pattern="^(vis|d3|cytoscape|sigma)$", description="输出格式"),
    limit: int = Query(100, ge=1, le=500, description="节点数量上限"),
) -> Dict[str, Any]:
    """
    以指定节点为中心的子图可视化。

    Args:
        center: 中心节点 ID
        depth: 展开深度（1-3 跳）
        format: 输出格式
        limit: 节点数量上限

    Returns:
        Dict: 子图可视化数据
    """
    startTime = datetime.now(timezone.utc)
    try:
        # 查找中心节点
        detailCypher, detailParams = buildNodeDetailQuery(center)
        centerRecord = await neo4jClient.runOne(detailCypher, detailParams)
        if not centerRecord:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Center node not found: {center}",
            )

        # 获取邻居
        neighborsCypher, neighborsParams = buildNodeNeighborsQuery(center, limit=limit)
        neighborRecords = await neo4jClient.run(neighborsCypher, neighborsParams)

        # 构建节点
        nodes: List[Dict[str, Any]] = []
        nodeIds: set = set()

        # 中心节点
        centerData = centerRecord.get("n", {})
        centerProps = centerData if isinstance(centerData, dict) else dict(centerData)
        centerLabel = (
            centerRecord.get("labels", ["Unknown"])[0]
            if centerRecord.get("labels")
            else "Unknown"
        )
        nodes.append(buildVisNode(center, centerLabel, centerProps))
        nodeIds.add(center)

        # 邻居节点
        for r in neighborRecords:
            neighborId = r.get("neighborId")
            if neighborId and neighborId not in nodeIds:
                neighborLabel = r.get("neighborLabel", "Unknown")
                nodes.append(
                    buildVisNode(
                        neighborId,
                        neighborLabel,
                        {"name": r.get("neighborName")},
                    )
                )
                nodeIds.add(neighborId)

        # 构建边
        edges: List[Dict[str, Any]] = []
        for i, r in enumerate(neighborRecords):
            neighborId = r.get("neighborId")
            if not neighborId:
                continue
            direction = r.get("direction", "outgoing")
            if direction == "outgoing":
                fromId, toId = center, neighborId
            else:
                fromId, toId = neighborId, center
            edges.append(
                buildVisEdge(
                    f"e{i+1}",
                    fromId,
                    toId,
                    r.get("edgeType", "RELATED"),
                    r.get("weight"),
                )
            )

        result = convertFormat(nodes, edges, format)
        result.update({
            "format": format,
            "center": center,
            "depth": depth,
            "nodeCount": len(nodes),
            "edgeCount": len(edges),
            "generatedAt": datetime.now(timezone.utc).isoformat(),
        })

        duration = (datetime.now(timezone.utc) - startTime).total_seconds()
        logger.info(
            "visualizeSubgraphOk",
            center=center,
            nodeCount=len(nodes),
            edgeCount=len(edges),
            duration=duration,
        )
        return result
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("visualizeSubgraphFailed", center=center, error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Subgraph visualization failed: {exc}",
        )


# =============================================================================
# 3. 区域产业链可视化
# =============================================================================
@router.get("/region")
async def visualizeRegion(
    regionCode: str = Query(..., description="区域代码（US/CN/TW/KR/JP/EU）"),
    format: str = Query("vis", pattern="^(vis|d3|cytoscape|sigma)$", description="输出格式"),
    categories: Optional[str] = Query(None, description="产品类别过滤（逗号分隔）"),
) -> Dict[str, Any]:
    """
    区域产业链可视化。

    Args:
        regionCode: 区域代码
        format: 输出格式
        categories: 产品类别过滤（逗号分隔）

    Returns:
        Dict: 区域产业链可视化数据
    """
    startTime = datetime.now(timezone.utc)
    try:
        categoryList = (
            [c.strip() for c in categories.split(",") if c.strip()]
            if categories
            else None
        )

        # 查询区域公司及产品
        cypher, params = buildRegionIndustryQuery(regionCode, categories=categoryList)
        records = await neo4jClient.run(cypher, params)

        # 构建节点
        nodes: List[Dict[str, Any]] = []
        edges: List[Dict[str, Any]] = []
        nodeIds: set = set()
        edgeCounter = 0

        for r in records:
            companyId = r.get("companyId")
            if companyId and companyId not in nodeIds:
                nodes.append(
                    buildVisNode(
                        companyId,
                        "Company",
                        {
                            "name": r.get("companyName"),
                            "sector": r.get("sector"),
                            "tier": r.get("tier"),
                        },
                    )
                )
                nodeIds.add(companyId)

            # 添加产品节点和边
            for product in r.get("products", []):
                productId = product.get("nodeId")
                if productId and productId not in nodeIds:
                    nodes.append(
                        buildVisNode(
                            productId,
                            "Product",
                            {
                                "name": product.get("name"),
                                "category": product.get("category"),
                                "status": product.get("status"),
                            },
                        )
                    )
                    nodeIds.add(productId)

                if companyId and productId:
                    edgeCounter += 1
                    edges.append(
                        buildVisEdge(
                            f"e{edgeCounter}",
                            companyId,
                            productId,
                            "SUPPLIES",
                            1.0,
                        )
                    )

        result = convertFormat(nodes, edges, format)
        result.update({
            "format": format,
            "regionCode": regionCode,
            "categories": categoryList,
            "nodeCount": len(nodes),
            "edgeCount": len(edges),
            "generatedAt": datetime.now(timezone.utc).isoformat(),
        })

        duration = (datetime.now(timezone.utc) - startTime).total_seconds()
        logger.info(
            "visualizeRegionOk",
            regionCode=regionCode,
            nodeCount=len(nodes),
            edgeCount=len(edges),
            duration=duration,
        )
        return result
    except Exception as exc:
        logger.error("visualizeRegionFailed", regionCode=regionCode, error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Region visualization failed: {exc}",
        )


# =============================================================================
# 4. 传导路径可视化
# =============================================================================
@router.get("/path")
async def visualizePath(
    fromNodeId: str = Query(..., alias="from", description="起点节点 ID"),
    toNodeId: str = Query(..., alias="to", description="终点节点 ID"),
    maxHops: int = Query(5, ge=1, le=5, description="最大跳数"),
    limit: int = Query(5, ge=1, le=20, description="返回路径数量"),
    format: str = Query("vis", pattern="^(vis|d3|cytoscape|sigma)$", description="输出格式"),
) -> Dict[str, Any]:
    """
    传导路径可视化。

    Args:
        fromNodeId: 起点节点 ID
        toNodeId: 终点节点 ID
        maxHops: 最大跳数
        limit: 返回路径数量上限
        format: 输出格式

    Returns:
        Dict: 传导路径可视化数据
    """
    startTime = datetime.now(timezone.utc)
    try:
        cypher, params = buildTransmissionPathQuery(
            fromNodeId, toNodeId, maxHops=maxHops, limit=limit
        )
        records = await neo4jClient.run(cypher, params)

        # 构建节点和边
        nodes: List[Dict[str, Any]] = []
        edges: List[Dict[str, Any]] = []
        nodeIds: set = set()
        edgeCounter = 0

        for record in records:
            pathNodes = record.get("nodes", [])
            pathEdges = record.get("edges", [])
            pathStrength = record.get("pathStrength", 0.0)

            # 添加路径节点
            for n in pathNodes:
                nodeId = n.get("nodeId")
                if nodeId and nodeId not in nodeIds:
                    nodes.append(
                        buildVisNode(
                            nodeId,
                            n.get("label", "Metric"),
                            {"name": n.get("name", nodeId)},
                        )
                    )
                    nodeIds.add(nodeId)

            # 添加路径边
            for e in pathEdges:
                edgeCounter += 1
                edgeType = e.get("type", "DRIVES")
                weight = e.get("dynamicWeight") or e.get("baseWeight")
                # 路径中的边需要从 nodes 顺序推断 from/to
                # 这里简化处理：使用 pathNodes 顺序
                idx = pathEdges.index(e)
                if idx < len(pathNodes) - 1:
                    fromId = pathNodes[idx].get("nodeId")
                    toId = pathNodes[idx + 1].get("nodeId")
                    if fromId and toId:
                        edges.append(
                            buildVisEdge(
                                f"e{edgeCounter}",
                                fromId,
                                toId,
                                edgeType,
                                weight,
                            )
                        )

        result = convertFormat(nodes, edges, format)
        result.update({
            "format": format,
            "fromNodeId": fromNodeId,
            "toNodeId": toNodeId,
            "maxHops": maxHops,
            "pathCount": len(records),
            "nodeCount": len(nodes),
            "edgeCount": len(edges),
            "paths": [
                {
                    "hops": r.get("hops"),
                    "pathStrength": r.get("pathStrength"),
                    "chain": [n.get("name") for n in r.get("nodes", [])],
                }
                for r in records
            ],
            "generatedAt": datetime.now(timezone.utc).isoformat(),
        })

        duration = (datetime.now(timezone.utc) - startTime).total_seconds()
        logger.info(
            "visualizePathOk",
            fromNodeId=fromNodeId,
            toNodeId=toNodeId,
            pathCount=len(records),
            duration=duration,
        )
        return result
    except Exception as exc:
        logger.error(
            "visualizePathFailed",
            fromNodeId=fromNodeId,
            toNodeId=toNodeId,
            error=str(exc),
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Path visualization failed: {exc}",
        )


# =============================================================================
# 5. 公司关系图
# =============================================================================
@router.get("/company")
async def visualizeCompany(
    companyId: str = Query(..., description="公司节点 ID"),
    format: str = Query("vis", pattern="^(vis|d3|cytoscape|sigma)$", description="输出格式"),
    depth: int = Query(2, ge=1, le=3, description="展开深度"),
    limit: int = Query(100, ge=1, le=500, description="节点数量上限"),
) -> Dict[str, Any]:
    """
    公司关系图可视化。

    展示公司的供应链上下游、产品、技术等关系。

    Args:
        companyId: 公司节点 ID
        format: 输出格式
        depth: 展开深度
        limit: 节点数量上限

    Returns:
        Dict: 公司关系图可视化数据
    """
    startTime = datetime.now(timezone.utc)
    try:
        # 查找公司节点
        detailCypher, detailParams = buildNodeDetailQuery(companyId)
        companyRecord = await neo4jClient.runOne(detailCypher, detailParams)
        if not companyRecord:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Company not found: {companyId}",
            )

        # 获取公司所有邻居
        neighborsCypher, neighborsParams = buildNodeNeighborsQuery(companyId, limit=limit)
        neighborRecords = await neo4jClient.run(neighborsCypher, neighborsParams)

        # 构建节点
        nodes: List[Dict[str, Any]] = []
        nodeIds: set = set()
        edges: List[Dict[str, Any]] = []

        # 中心公司节点
        companyData = companyRecord.get("n", {})
        companyProps = companyData if isinstance(companyData, dict) else dict(companyData)
        companyLabel = (
            companyRecord.get("labels", ["Company"])[0]
            if companyRecord.get("labels")
            else "Company"
        )
        nodes.append(buildVisNode(companyId, companyLabel, companyProps))
        nodeIds.add(companyId)

        # 邻居节点和边
        for i, r in enumerate(neighborRecords):
            neighborId = r.get("neighborId")
            if neighborId and neighborId not in nodeIds:
                neighborLabel = r.get("neighborLabel", "Unknown")
                nodes.append(
                    buildVisNode(
                        neighborId,
                        neighborLabel,
                        {"name": r.get("neighborName")},
                    )
                )
                nodeIds.add(neighborId)

            # 构建边
            direction = r.get("direction", "outgoing")
            if direction == "outgoing":
                fromId, toId = companyId, neighborId
            else:
                fromId, toId = neighborId, companyId
            edges.append(
                buildVisEdge(
                    f"e{i+1}",
                    fromId,
                    toId,
                    r.get("edgeType", "RELATED"),
                    r.get("weight"),
                )
            )

        result = convertFormat(nodes, edges, format)
        result.update({
            "format": format,
            "companyId": companyId,
            "depth": depth,
            "nodeCount": len(nodes),
            "edgeCount": len(edges),
            "generatedAt": datetime.now(timezone.utc).isoformat(),
        })

        duration = (datetime.now(timezone.utc) - startTime).total_seconds()
        logger.info(
            "visualizeCompanyOk",
            companyId=companyId,
            nodeCount=len(nodes),
            edgeCount=len(edges),
            duration=duration,
        )
        return result
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("visualizeCompanyFailed", companyId=companyId, error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Company visualization failed: {exc}",
        )


# =============================================================================
# 6. 支持的布局和格式列表
# =============================================================================
@router.get("/layouts")
async def listLayouts() -> Dict[str, Any]:
    """
    列出支持的布局和格式。

    Returns:
        Dict: 布局和格式列表
    """
    return {
        "formats": ["vis", "d3", "cytoscape", "sigma"],
        "layouts": ["force", "hierarchical", "circular", "geo"],
        "nodeLabels": list(NODE_LABEL_COLORS.keys()),
        "edgeTypes": list(EDGE_TYPE_COLORS.keys()),
        "nodeColors": NODE_LABEL_COLORS,
        "edgeColors": EDGE_TYPE_COLORS,
        "nodeTierSizes": NODE_TIER_SIZES,
    }


# =============================================================================
# 7. 健康检查
# =============================================================================
@router.get("/health")
async def visualizeHealth() -> Dict[str, Any]:
    """
    可视化服务健康检查。

    Returns:
        Dict: 健康状态
    """
    return {
        "status": "ok",
        "service": "kg-visualize",
        "supportedFormats": ["vis", "d3", "cytoscape", "sigma"],
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
