"""
KG Service — 图谱查询 REST API 模块。

提供 7 类核心查询接口（基于 T4.4 查询模板库）：
  1. 公司供应链查询：GET /api/v1/graph/company/{companyId}/supply-chain
  2. 产品约束链查询：GET /api/v1/graph/product/{productId}/constraints
  3. 传导路径查询：GET /api/v1/graph/path
  4. 区域产业链查询：GET /api/v1/graph/region/{regionCode}
  5. 活跃事件查询：GET /api/v1/graph/events
  6. 图谱快照查询：GET /api/v1/graph/snapshot
  7. 图谱可视化数据：GET /api/v1/graph/visualize

辅助接口：
  - 产品供应链：GET /api/v1/graph/product/{productId}/supply-chain
  - 国产替代：GET /api/v1/graph/product/{productId}/substitutes
  - 节点详情：GET /api/v1/graph/node/{nodeId}
  - 节点邻居：GET /api/v1/graph/node/{nodeId}/neighbors
  - 图谱统计：GET /api/v1/graph/stats
  - 模板列表：GET /api/v1/graph/templates

设计要点：
  - 所有查询参数化，避免 Cypher 注入
  - 统一错误响应格式
  - 结构化日志记录查询耗时
  - 支持 depth/threshold/maxHops/limit 等可配置参数
"""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import structlog
from fastapi import APIRouter, HTTPException, Query, status

from src.db.neo4j_client import neo4jClient
from src.engine.query_templates import (
    buildActiveEventsQuery,
    buildAllConstraintsQuery,
    buildAllTransmissionPathsQuery,
    buildChinaSubstitutionSummaryQuery,
    buildConstraintChainQuery,
    buildEdgeCountByTypeQuery,
    buildEventImpactQuery,
    buildGraphStatsQuery,
    buildNodeCountByLabelQuery,
    buildNodeDetailQuery,
    buildNodeNeighborsQuery,
    buildProductSupplyChainQuery,
    buildRegionIndustryQuery,
    buildRegionSummaryQuery,
    buildSubstituteQuery,
    buildSupplyChainQuery,
    buildTransmissionPathQuery,
    formatConstraintChainResult,
    formatEventsResult,
    formatRegionIndustryResult,
    formatSubstituteResult,
    formatSupplyChainResult,
    formatTransmissionPathResult,
    listQueryTemplates,
)

logger = structlog.get_logger(__name__)


# =============================================================================
# 路由定义
# =============================================================================
router = APIRouter(prefix="/api/v1/graph", tags=["kg-graph"])


# =============================================================================
# 1. 公司供应链查询
# =============================================================================
@router.get("/company/{companyId}/supply-chain")
async def getCompanySupplyChain(
    companyId: str,
    depth: int = Query(2, ge=1, le=3, description="查询深度（1-3 跳）"),
    direction: str = Query("upstream", pattern="^(upstream|downstream|both)$", description="方向"),
) -> Dict[str, Any]:
    """
    查询公司供应链上下游。

    Args:
        companyId: 公司节点 ID（如 co_nvidia）
        depth: 查询深度（1-3 跳，默认 2）
        direction: 方向（upstream=上游供应商，downstream=下游客户，both=双向）

    Returns:
        Dict: 供应链查询结果
    """
    startTime = datetime.now(timezone.utc)
    cypher, params = buildSupplyChainQuery(companyId, depth=depth, direction=direction)
    try:
        records = await neo4jClient.run(cypher, params)
        result = {
            "companyId": companyId,
            "direction": direction,
            "depth": depth,
            "count": len(records),
            "items": formatSupplyChainResult(records),
        }
        duration = (datetime.now(timezone.utc) - startTime).total_seconds()
        logger.info(
            "supplyChainQueryOk",
            companyId=companyId,
            direction=direction,
            depth=depth,
            count=len(records),
            duration=duration,
        )
        return result
    except Exception as exc:
        logger.error("supplyChainQueryFailed", companyId=companyId, error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Supply chain query failed: {exc}",
        )


# =============================================================================
# 2. 产品约束链查询
# =============================================================================
@router.get("/product/{productId}/constraints")
async def getProductConstraints(
    productId: str,
    threshold: float = Query(0.7, ge=0.0, le=1.0, description="约束强度阈值"),
) -> Dict[str, Any]:
    """
    查询产品约束链。

    返回 constraint >= threshold 的所有 SUPPLIED_BY 边。

    Args:
        productId: 产品节点 ID（如 prod_h100）
        threshold: 约束强度阈值（0.0-1.0，默认 0.7）

    Returns:
        Dict: 约束链查询结果
    """
    startTime = datetime.now(timezone.utc)
    cypher, params = buildConstraintChainQuery(productId, threshold=threshold)
    try:
        records = await neo4jClient.run(cypher, params)
        result = {
            "productId": productId,
            "threshold": threshold,
            "count": len(records),
            "constraints": formatConstraintChainResult(records),
        }
        duration = (datetime.now(timezone.utc) - startTime).total_seconds()
        logger.info(
            "constraintChainQueryOk",
            productId=productId,
            threshold=threshold,
            count=len(records),
            duration=duration,
        )
        return result
    except Exception as exc:
        logger.error("constraintChainQueryFailed", productId=productId, error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Constraint chain query failed: {exc}",
        )


@router.get("/products/constraints")
async def getAllConstraints(
    threshold: float = Query(0.7, ge=0.0, le=1.0, description="约束强度阈值"),
    limit: int = Query(50, ge=1, le=500, description="返回数量上限"),
) -> Dict[str, Any]:
    """
    查询全局高约束供应关系。

    Args:
        threshold: 约束强度阈值
        limit: 返回数量上限

    Returns:
        Dict: 全局约束链查询结果
    """
    cypher, params = buildAllConstraintsQuery(threshold=threshold, limit=limit)
    try:
        records = await neo4jClient.run(cypher, params)
        return {
            "threshold": threshold,
            "count": len(records),
            "constraints": formatConstraintChainResult(records),
        }
    except Exception as exc:
        logger.error("allConstraintsQueryFailed", error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"All constraints query failed: {exc}",
        )


@router.get("/product/{productId}/supply-chain")
async def getProductSupplyChain(
    productId: str,
    depth: int = Query(2, ge=1, le=3, description="查询深度（1-3 跳）"),
) -> Dict[str, Any]:
    """
    查询产品供应链（上游供应产品）。

    Args:
        productId: 产品节点 ID
        depth: 查询深度

    Returns:
        Dict: 产品供应链查询结果
    """
    cypher, params = buildProductSupplyChainQuery(productId, depth=depth)
    try:
        records = await neo4jClient.run(cypher, params)
        return {
            "productId": productId,
            "depth": depth,
            "count": len(records),
            "items": [
                {
                    "supplierId": r.get("supplierId"),
                    "supplierName": r.get("supplierName"),
                    "category": r.get("category"),
                    "vendor": r.get("vendor"),
                    "hops": r.get("hops"),
                    "chain": r.get("chain", []),
                    "edges": r.get("edges", []),
                }
                for r in records
            ],
        }
    except Exception as exc:
        logger.error("productSupplyChainQueryFailed", productId=productId, error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Product supply chain query failed: {exc}",
        )


# =============================================================================
# 3. 传导路径查询
# =============================================================================
@router.get("/path")
async def getTransmissionPath(
    fromNodeId: str = Query(..., alias="from", description="起点节点 ID"),
    toNodeId: str = Query(..., alias="to", description="终点节点 ID"),
    maxHops: int = Query(5, ge=1, le=5, description="最大跳数"),
    limit: int = Query(5, ge=1, le=50, description="返回路径数量上限"),
) -> Dict[str, Any]:
    """
    查询指标间的影响传导路径。

    路径强度 = ∏(edge.dynamicWeight)，按强度降序排列。

    Args:
        fromNodeId: 起点节点 ID（如 met_hbm_capacity）
        toNodeId: 终点节点 ID（如 met_inference_price）
        maxHops: 最大跳数（1-5，默认 5）
        limit: 返回路径数量上限

    Returns:
        Dict: 传导路径查询结果
    """
    startTime = datetime.now(timezone.utc)
    cypher, params = buildTransmissionPathQuery(
        fromNodeId, toNodeId, maxHops=maxHops, limit=limit
    )
    try:
        records = await neo4jClient.run(cypher, params)
        result = {
            "fromNodeId": fromNodeId,
            "toNodeId": toNodeId,
            "maxHops": maxHops,
            "count": len(records),
            "paths": formatTransmissionPathResult(records),
        }
        duration = (datetime.now(timezone.utc) - startTime).total_seconds()
        logger.info(
            "transmissionPathQueryOk",
            fromNodeId=fromNodeId,
            toNodeId=toNodeId,
            maxHops=maxHops,
            count=len(records),
            duration=duration,
        )
        return result
    except Exception as exc:
        logger.error(
            "transmissionPathQueryFailed",
            fromNodeId=fromNodeId,
            toNodeId=toNodeId,
            error=str(exc),
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Transmission path query failed: {exc}",
        )


@router.get("/paths")
async def getAllTransmissionPaths(
    maxHops: int = Query(5, ge=1, le=5, description="最大跳数"),
    minStrength: float = Query(0.3, ge=0.0, le=1.0, description="最小路径强度阈值"),
    limit: int = Query(20, ge=1, le=200, description="返回数量上限"),
) -> Dict[str, Any]:
    """
    查询全图高强度传导路径。

    Args:
        maxHops: 最大跳数
        minStrength: 最小路径强度阈值
        limit: 返回数量上限

    Returns:
        Dict: 全图传导路径查询结果
    """
    cypher, params = buildAllTransmissionPathsQuery(
        maxHops=maxHops, minStrength=minStrength, limit=limit
    )
    try:
        records = await neo4jClient.run(cypher, params)
        return {
            "maxHops": maxHops,
            "minStrength": minStrength,
            "count": len(records),
            "paths": formatTransmissionPathResult(records),
        }
    except Exception as exc:
        logger.error("allTransmissionPathsQueryFailed", error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"All transmission paths query failed: {exc}",
        )


# =============================================================================
# 4. 区域产业链查询
# =============================================================================
@router.get("/region/{regionCode}")
async def getRegionIndustry(
    regionCode: str,
    categories: Optional[str] = Query(
        None, description="产品类别过滤（逗号分隔，如 GPU,HBM）"
    ),
) -> Dict[str, Any]:
    """
    查询区域产业链。

    返回区域内公司及其产品。

    Args:
        regionCode: 区域代码（US/CN/TW/KR/JP/EU）
        categories: 产品类别过滤（逗号分隔）

    Returns:
        Dict: 区域产业链查询结果
    """
    categoryList: Optional[List[str]] = None
    if categories:
        categoryList = [c.strip() for c in categories.split(",") if c.strip()]

    cypher, params = buildRegionIndustryQuery(regionCode, categories=categoryList)
    try:
        records = await neo4jClient.run(cypher, params)
        return {
            "regionCode": regionCode,
            "categories": categoryList,
            "count": len(records),
            "companies": formatRegionIndustryResult(records),
        }
    except Exception as exc:
        logger.error("regionIndustryQueryFailed", regionCode=regionCode, error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Region industry query failed: {exc}",
        )


@router.get("/region/{regionCode}/summary")
async def getRegionSummary(regionCode: str) -> Dict[str, Any]:
    """
    查询区域产业链汇总。

    Args:
        regionCode: 区域代码

    Returns:
        Dict: 区域汇总信息
    """
    cypher, params = buildRegionSummaryQuery(regionCode)
    try:
        record = await neo4jClient.runOne(cypher, params)
        if not record:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Region not found: {regionCode}",
            )
        return {
            "regionCode": record.get("regionCode", regionCode),
            "regionName": record.get("regionName"),
            "companyCount": record.get("companyCount", 0),
            "productCount": record.get("productCount", 0),
            "sectors": record.get("sectors", []),
            "productCategories": record.get("productCategories", []),
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("regionSummaryQueryFailed", regionCode=regionCode, error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Region summary query failed: {exc}",
        )


# =============================================================================
# 5. 活跃事件查询
# =============================================================================
@router.get("/events")
async def getActiveEvents(
    statusFilter: Optional[str] = Query(
        None, alias="status", description="事件状态过滤（emerging/contested/resolved）"
    ),
    minScore: float = Query(0.0, ge=0.0, le=100.0, description="最小事件评分"),
    limit: int = Query(50, ge=1, le=500, description="返回数量上限"),
) -> Dict[str, Any]:
    """
    查询活跃产业事件。

    Args:
        statusFilter: 事件状态过滤（None 表示所有非 expired）
        minScore: 最小事件评分阈值
        limit: 返回数量上限

    Returns:
        Dict: 活跃事件查询结果
    """
    cypher, params = buildActiveEventsQuery(
        status=statusFilter, minScore=minScore, limit=limit
    )
    try:
        records = await neo4jClient.run(cypher, params)
        return {
            "status": statusFilter,
            "minScore": minScore,
            "count": len(records),
            "events": formatEventsResult(records),
        }
    except Exception as exc:
        logger.error("activeEventsQueryFailed", error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Active events query failed: {exc}",
        )


@router.get("/events/{eventId}/impact")
async def getEventImpact(eventId: str) -> Dict[str, Any]:
    """
    查询事件影响的所有节点和边。

    Args:
        eventId: 事件 ID

    Returns:
        Dict: 事件影响查询结果
    """
    cypher, params = buildEventImpactQuery(eventId)
    try:
        records = await neo4jClient.run(cypher, params)
        return {
            "eventId": eventId,
            "count": len(records),
            "impacts": [
                {
                    "targetId": r.get("targetId"),
                    "targetLabel": r.get("targetLabel"),
                    "targetName": r.get("targetName"),
                    "baseWeight": r.get("baseWeight"),
                    "dynamicWeight": r.get("dynamicWeight"),
                    "uncertainty": r.get("uncertainty"),
                    "signalCount": len(r.get("supportingSignals") or []),
                }
                for r in records
            ],
        }
    except Exception as exc:
        logger.error("eventImpactQueryFailed", eventId=eventId, error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Event impact query failed: {exc}",
        )


# =============================================================================
# 6. 图谱快照查询
# =============================================================================
@router.get("/snapshot")
async def getGraphSnapshot(
    timestamp: Optional[str] = Query(
        None, description="历史时间戳（ISO 8601，当前版本返回最新状态）"
    ),
) -> Dict[str, Any]:
    """
    查询图谱快照。

    当前版本返回最新图谱状态（历史快照功能在后续 Phase 实现）。

    Args:
        timestamp: 历史时间戳（当前版本忽略，返回最新状态）

    Returns:
        Dict: 图谱快照
    """
    startTime = datetime.now(timezone.utc)
    try:
        # 获取图谱统计
        statsCypher = buildGraphStatsQuery()
        statsRecord = await neo4jClient.runOne(statsCypher, {})

        # 获取节点按标签统计
        nodeCountCypher = buildNodeCountByLabelQuery()
        nodeCountRecords = await neo4jClient.run(nodeCountCypher, {})

        # 获取边按类型统计
        edgeCountCypher = buildEdgeCountByTypeQuery()
        edgeCountRecords = await neo4jClient.run(edgeCountCypher, {})

        snapshot = {
            "snapshotAt": datetime.now(timezone.utc).isoformat(),
            "requestedTimestamp": timestamp,
            "stats": {
                "nodeCount": statsRecord.get("nodeCount", 0) if statsRecord else 0,
                "edgeCount": statsRecord.get("edgeCount", 0) if statsRecord else 0,
                "nodeLabels": statsRecord.get("nodeLabels", []) if statsRecord else [],
                "edgeTypes": statsRecord.get("edgeTypes", []) if statsRecord else [],
            },
            "nodesByLabel": {
                r.get("label", "Unknown"): r.get("count", 0) for r in nodeCountRecords
            },
            "edgesByType": {
                r.get("type", "Unknown"): r.get("count", 0) for r in edgeCountRecords
            },
        }
        duration = (datetime.now(timezone.utc) - startTime).total_seconds()
        logger.info(
            "snapshotQueryOk",
            nodeCount=snapshot["stats"]["nodeCount"],
            edgeCount=snapshot["stats"]["edgeCount"],
            duration=duration,
        )
        return snapshot
    except Exception as exc:
        logger.error("snapshotQueryFailed", error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Snapshot query failed: {exc}",
        )


# =============================================================================
# 7. 图谱可视化数据
# =============================================================================
@router.get("/visualize")
async def getVisualizationData(
    center: Optional[str] = Query(None, description="中心节点 ID 或名称"),
    depth: int = Query(2, ge=1, le=3, description="展开深度"),
    limit: int = Query(200, ge=1, le=1000, description="节点数量上限"),
) -> Dict[str, Any]:
    """
    获取图谱可视化数据（vis.js 格式）。

    返回节点和边列表，可直接用于 vis.js 渲染。

    Args:
        center: 中心节点 ID（如 co_nvidia），None 表示全图概览
        depth: 展开深度（1-3 跳）
        limit: 节点数量上限

    Returns:
        Dict: 可视化数据（nodes + edges）
    """
    startTime = datetime.now(timezone.utc)
    try:
        if center:
            # 以指定节点为中心展开
            nodes, edges = await _buildSubgraphFromCenter(center, depth, limit)
        else:
            # 全图概览（受 limit 限制）
            nodes, edges = await _buildFullGraphOverview(limit)

        result = {
            "format": "vis.js",
            "center": center,
            "depth": depth,
            "nodeCount": len(nodes),
            "edgeCount": len(edges),
            "nodes": nodes,
            "edges": edges,
        }
        duration = (datetime.now(timezone.utc) - startTime).total_seconds()
        logger.info(
            "visualizeQueryOk",
            center=center,
            nodeCount=len(nodes),
            edgeCount=len(edges),
            duration=duration,
        )
        return result
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("visualizeQueryFailed", center=center, error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Visualization query failed: {exc}",
        )


# =============================================================================
# 辅助接口：国产替代
# =============================================================================
@router.get("/product/{productId}/substitutes")
async def getProductSubstitutes(
    productId: str,
    minProgress: float = Query(0.0, ge=0.0, le=1.0, description="最小替代进度阈值"),
) -> Dict[str, Any]:
    """
    查询产品的国产替代产品。

    Args:
        productId: 原始产品节点 ID
        minProgress: 最小替代进度阈值

    Returns:
        Dict: 国产替代查询结果
    """
    cypher, params = buildSubstituteQuery(productId, minProgress=minProgress)
    try:
        records = await neo4jClient.run(cypher, params)
        return {
            "productId": productId,
            "minProgress": minProgress,
            "count": len(records),
            "substitutes": formatSubstituteResult(records),
        }
    except Exception as exc:
        logger.error("substituteQueryFailed", productId=productId, error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Substitute query failed: {exc}",
        )


@router.get("/substitutes/summary")
async def getChinaSubstitutionSummary() -> Dict[str, Any]:
    """
    查询中国国产替代汇总。

    Returns:
        Dict: 国产替代汇总
    """
    cypher, params = buildChinaSubstitutionSummaryQuery()
    try:
        records = await neo4jClient.run(cypher, params)
        return {
            "count": len(records),
            "substitutions": formatSubstituteResult(records),
        }
    except Exception as exc:
        logger.error("chinaSubstitutionSummaryFailed", error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"China substitution summary failed: {exc}",
        )


# =============================================================================
# 辅助接口：节点详情与邻居
# =============================================================================
@router.get("/node/{nodeId}")
async def getNodeDetail(nodeId: str) -> Dict[str, Any]:
    """
    查询节点详情。

    Args:
        nodeId: 节点 ID

    Returns:
        Dict: 节点详情
    """
    cypher, params = buildNodeDetailQuery(nodeId)
    try:
        record = await neo4jClient.runOne(cypher, params)
        if not record:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Node not found: {nodeId}",
            )
        nodeData = record.get("n", {})
        return {
            "nodeId": nodeId,
            "labels": record.get("labels", []),
            "properties": nodeData if isinstance(nodeData, dict) else dict(nodeData),
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("nodeDetailQueryFailed", nodeId=nodeId, error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Node detail query failed: {exc}",
        )


@router.get("/node/{nodeId}/neighbors")
async def getNodeNeighbors(
    nodeId: str,
    edgeTypes: Optional[str] = Query(
        None, description="边类型过滤（逗号分隔，如 SUPPLIED_BY,DRIVES）"
    ),
    limit: int = Query(50, ge=1, le=500, description="返回数量上限"),
) -> Dict[str, Any]:
    """
    查询节点邻居。

    Args:
        nodeId: 节点 ID
        edgeTypes: 边类型过滤（逗号分隔）
        limit: 返回数量上限

    Returns:
        Dict: 节点邻居查询结果
    """
    edgeTypeList: Optional[List[str]] = None
    if edgeTypes:
        edgeTypeList = [t.strip() for t in edgeTypes.split(",") if t.strip()]

    cypher, params = buildNodeNeighborsQuery(nodeId, edgeTypes=edgeTypeList, limit=limit)
    try:
        records = await neo4jClient.run(cypher, params)
        return {
            "nodeId": nodeId,
            "edgeTypes": edgeTypeList,
            "count": len(records),
            "neighbors": [
                {
                    "neighborId": r.get("neighborId"),
                    "neighborLabel": r.get("neighborLabel"),
                    "neighborName": r.get("neighborName"),
                    "edgeType": r.get("edgeType"),
                    "weight": r.get("weight"),
                    "direction": r.get("direction"),
                }
                for r in records
            ],
        }
    except Exception as exc:
        logger.error("nodeNeighborsQueryFailed", nodeId=nodeId, error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Node neighbors query failed: {exc}",
        )


# =============================================================================
# 辅助接口：图谱统计
# =============================================================================
@router.get("/stats")
async def getGraphStats() -> Dict[str, Any]:
    """
    查询图谱统计信息。

    Returns:
        Dict: 图谱统计（节点总数、边总数、按标签/类型分布）
    """
    try:
        statsCypher = buildGraphStatsQuery()
        statsRecord = await neo4jClient.runOne(statsCypher, {})

        nodeCountCypher = buildNodeCountByLabelQuery()
        nodeCountRecords = await neo4jClient.run(nodeCountCypher, {})

        edgeCountCypher = buildEdgeCountByTypeQuery()
        edgeCountRecords = await neo4jClient.run(edgeCountCypher, {})

        return {
            "nodeCount": statsRecord.get("nodeCount", 0) if statsRecord else 0,
            "edgeCount": statsRecord.get("edgeCount", 0) if statsRecord else 0,
            "nodeLabels": statsRecord.get("nodeLabels", []) if statsRecord else [],
            "edgeTypes": statsRecord.get("edgeTypes", []) if statsRecord else [],
            "nodesByLabel": {
                r.get("label", "Unknown"): r.get("count", 0) for r in nodeCountRecords
            },
            "edgesByType": {
                r.get("type", "Unknown"): r.get("count", 0) for r in edgeCountRecords
            },
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
    except Exception as exc:
        logger.error("graphStatsQueryFailed", error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Graph stats query failed: {exc}",
        )


# =============================================================================
# 辅助接口：查询模板列表
# =============================================================================
@router.get("/templates")
async def listTemplates() -> Dict[str, Any]:
    """
    列出所有可用的查询模板。

    Returns:
        Dict: 查询模板列表
    """
    return {
        "templates": listQueryTemplates(),
        "count": len(listQueryTemplates()),
    }


# =============================================================================
# 健康检查
# =============================================================================
@router.get("/health")
async def graphHealth() -> Dict[str, Any]:
    """
    图谱 API 健康检查。

    Returns:
        Dict: 健康状态
    """
    from src.db.neo4j_client import checkNeo4jHealth

    neo4jOk = await checkNeo4jHealth()
    return {
        "status": "ok" if neo4jOk else "degraded",
        "neo4jConnected": neo4jOk,
        "mockMode": neo4jClient.isMockMode(),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


# =============================================================================
# 内部辅助函数
# =============================================================================
async def _buildSubgraphFromCenter(
    center: str,
    depth: int,
    limit: int,
) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    以指定节点为中心构建子图。

    Args:
        center: 中心节点 ID
        depth: 展开深度
        limit: 节点数量上限

    Returns:
        Tuple[List, List]: (节点列表, 边列表)
    """
    # 先查找中心节点
    detailCypher, detailParams = buildNodeDetailQuery(center)
    centerRecord = await neo4jClient.runOne(detailCypher, detailParams)
    if not centerRecord:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Center node not found: {center}",
        )

    # 获取邻居（按深度展开，当前实现为 1 跳邻居）
    neighborsCypher, neighborsParams = buildNodeNeighborsQuery(center, limit=limit)
    neighborRecords = await neo4jClient.run(neighborsCypher, neighborsParams)

    # 构建节点列表
    nodes: List[Dict[str, Any]] = []
    nodeIds: set = set()

    # 添加中心节点
    centerData = centerRecord.get("n", {})
    centerProps = centerData if isinstance(centerData, dict) else dict(centerData)
    nodes.append({
        "id": center,
        "label": centerRecord.get("labels", ["Unknown"])[0] if centerRecord.get("labels") else "Unknown",
        "properties": centerProps,
    })
    nodeIds.add(center)

    # 添加邻居节点
    for r in neighborRecords:
        neighborId = r.get("neighborId")
        if neighborId and neighborId not in nodeIds:
            nodes.append({
                "id": neighborId,
                "label": r.get("neighborLabel", "Unknown"),
                "properties": {"name": r.get("neighborName")},
            })
            nodeIds.add(neighborId)

    # 构建边列表
    edges: List[Dict[str, Any]] = []
    edgeCounter = 0
    for r in neighborRecords:
        neighborId = r.get("neighborId")
        if not neighborId:
            continue
        edgeCounter += 1
        direction = r.get("direction", "outgoing")
        if direction == "outgoing":
            fromId, toId = center, neighborId
        else:
            fromId, toId = neighborId, center
        edges.append({
            "id": f"e{edgeCounter}",
            "from": fromId,
            "to": toId,
            "label": r.get("edgeType", "RELATED"),
            "weight": r.get("weight"),
        })

    return nodes, edges


async def _buildFullGraphOverview(
    limit: int,
) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    构建全图概览（受 limit 限制）。

    Args:
        limit: 节点数量上限

    Returns:
        Tuple[List, List]: (节点列表, 边列表)
    """
    # 获取所有节点（按标签分组查询，避免单次查询过大）
    nodes: List[Dict[str, Any]] = []
    nodeIds: set = set()

    # 查询所有节点（简化版：直接 MATCH (n) RETURN n LIMIT）
    cypher = (
        "MATCH (n) "
        "RETURN n.nodeId AS nodeId, labels(n)[0] AS label, n.name AS name "
        "LIMIT $limit"
    )
    records = await neo4jClient.run(cypher, {"limit": limit})
    for r in records:
        nodeId = r.get("nodeId")
        if nodeId and nodeId not in nodeIds:
            nodes.append({
                "id": nodeId,
                "label": r.get("label", "Unknown"),
                "properties": {"name": r.get("name")},
            })
            nodeIds.add(nodeId)

    # 查询所有边（仅限已加载节点之间）
    if nodeIds:
        edgesCypher = (
            "MATCH (a)-[r]->(b) "
            "WHERE a.nodeId IN $nodeIds AND b.nodeId IN $nodeIds "
            "RETURN a.nodeId AS from, b.nodeId AS to, "
            "type(r) AS type, coalesce(r.dynamicWeight, r.baseWeight) AS weight "
            "LIMIT $limit"
        )
        edgeRecords = await neo4jClient.run(
            edgesCypher, {"nodeIds": list(nodeIds), "limit": limit * 2}
        )
        edges = [
            {
                "id": f"e{i+1}",
                "from": r.get("from"),
                "to": r.get("to"),
                "label": r.get("type", "RELATED"),
                "weight": r.get("weight"),
            }
            for i, r in enumerate(edgeRecords)
        ]
    else:
        edges = []

    return nodes, edges
