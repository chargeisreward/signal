"""
KG Service — 图谱健康检查模块。

提供细粒度的图谱健康检查功能，检测以下问题：
  1. 孤立节点（无任何边的节点）
  2. 自环（节点指向自身的边）
  3. 过期边（长期无信号更新的动态边）
  4. 高不确定性边（uncertainty > 0.5）
  5. 权重异常边（dynamicWeight 超出 [0, 1] 范围）
  6. 争议事件（status=contested）
  7. 必填字段缺失节点
  8. 连通性（最大连通子图占比）

每个检查项返回：
  - count: 问题数量
  - items: 问题详情列表（前 N 个）
  - severity: 严重程度（info/warning/critical）
  - suggestion: 修复建议

综合健康评分（0-100）：
  - 90-100: healthy（健康）
  - 70-89: warning（警告）
  - 0-69: critical（严重）

设计要点：
  - 与 RecalcWorker.generateHealthReport 互补（后者是简化版）
  - 支持单独执行某项检查
  - 支持全量健康检查
  - Mock 模式兼容
  - 所有检查异步执行，避免阻塞
"""

from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

import structlog

from src.config import settings
from src.db.neo4j_client import neo4jClient

logger = structlog.get_logger(__name__)


# =============================================================================
# 常量定义
# =============================================================================
DEFAULT_STALE_EDGE_HOURS = 24
DEFAULT_HIGH_UNCERTAINTY_THRESHOLD = 0.5
DEFAULT_ORPHAN_RATIO_THRESHOLD = 0.05
DEFAULT_MAX_ITEMS_PER_CHECK = 20
DYNAMIC_EDGE_TYPES = ["SUPPLIED_BY", "DRIVES", "IMPACTS", "DEPENDS_ON", "SUBSTITUTE_OF"]


# =============================================================================
# 严重程度枚举
# =============================================================================
class HealthSeverity(str, Enum):
    """健康检查严重程度。"""

    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class HealthLevel(str, Enum):
    """整体健康等级。"""

    HEALTHY = "healthy"
    WARNING = "warning"
    CRITICAL = "critical"


# =============================================================================
# 健康检查结果模型
# =============================================================================
class HealthCheckResult:
    """
    单项健康检查结果。

    Attributes:
        name: 检查项名称
        count: 问题数量
        items: 问题详情列表
        severity: 严重程度
        suggestion: 修复建议
        details: 额外详情
    """

    def __init__(
        self,
        name: str,
        count: int,
        items: List[Dict[str, Any]],
        severity: HealthSeverity,
        suggestion: str,
        details: Optional[Dict[str, Any]] = None,
    ):
        """
        初始化健康检查结果。

        Args:
            name: 检查项名称
            count: 问题数量
            items: 问题详情列表
            severity: 严重程度
            suggestion: 修复建议
            details: 额外详情
        """
        self.name = name
        self.count = count
        self.items = items
        self.severity = severity
        self.suggestion = suggestion
        self.details = details or {}
        self.checkedAt = datetime.now(timezone.utc).isoformat()

    def toDict(self) -> Dict[str, Any]:
        """
        转为字典。

        Returns:
            Dict: 检查结果字典
        """
        return {
            "name": self.name,
            "count": self.count,
            "items": self.items,
            "severity": self.severity.value,
            "suggestion": self.suggestion,
            "details": self.details,
            "checkedAt": self.checkedAt,
        }


# =============================================================================
# 图谱健康检查器
# =============================================================================
class GraphHealthChecker:
    """
    图谱健康检查器。

    提供细粒度的健康检查功能，支持单独执行或全量检查。

    使用方式：
        checker = GraphHealthChecker()
        # 全量检查
        report = await checker.runFullCheck()
        # 单项检查
        orphans = await checker.checkOrphanNodes()
    """

    def __init__(
        self,
        *,
        staleEdgeHours: int = DEFAULT_STALE_EDGE_HOURS,
        highUncertaintyThreshold: float = DEFAULT_HIGH_UNCERTAINTY_THRESHOLD,
        orphanRatioThreshold: float = DEFAULT_ORPHAN_RATIO_THRESHOLD,
        maxItemsPerCheck: int = DEFAULT_MAX_ITEMS_PER_CHECK,
    ):
        """
        初始化健康检查器。

        Args:
            staleEdgeHours: 过期边阈值（小时）
            highUncertaintyThreshold: 高不确定性阈值
            orphanRatioThreshold: 孤立节点比例阈值
            maxItemsPerCheck: 每项检查返回的最大问题数量
        """
        self.staleEdgeHours = staleEdgeHours
        self.highUncertaintyThreshold = highUncertaintyThreshold
        self.orphanRatioThreshold = orphanRatioThreshold
        self.maxItemsPerCheck = maxItemsPerCheck

    # =========================================================================
    # 1. 孤立节点检查
    # =========================================================================
    async def checkOrphanNodes(self) -> HealthCheckResult:
        """
        检查孤立节点（无任何边的节点）。

        Returns:
            HealthCheckResult: 检查结果
        """
        countCypher = "MATCH (n) WHERE NOT (n)--() RETURN count(n) AS count"
        itemsCypher = (
            "MATCH (n) WHERE NOT (n)--() "
            "RETURN n.nodeId AS nodeId, labels(n)[0] AS label, n.name AS name "
            "LIMIT $limit"
        )

        try:
            countRecord = await neo4jClient.runOne(countCypher)
            count = countRecord.get("count", 0) if countRecord else 0

            items = await neo4jClient.run(itemsCypher, {"limit": self.maxItemsPerCheck})

            # 计算孤立节点比例
            totalRecord = await neo4jClient.runOne("MATCH (n) RETURN count(n) AS count")
            totalNodes = totalRecord.get("count", 0) if totalRecord else 0
            orphanRatio = count / totalNodes if totalNodes > 0 else 0.0

            # 判断严重程度
            if orphanRatio > self.orphanRatioThreshold:
                severity = HealthSeverity.WARNING
            elif count > 0:
                severity = HealthSeverity.INFO
            else:
                severity = HealthSeverity.INFO

            suggestion = (
                "检查孤立节点是否应为静态节点（Region/Market/Metric），"
                "若是动态节点则考虑建立关系或归档。"
                if count > 0
                else "无孤立节点。"
            )

            return HealthCheckResult(
                name="orphanNodes",
                count=count,
                items=items,
                severity=severity,
                suggestion=suggestion,
                details={
                    "orphanRatio": round(orphanRatio, 4),
                    "totalNodes": totalNodes,
                    "threshold": self.orphanRatioThreshold,
                },
            )
        except Exception as exc:
            logger.error("orphanNodesCheckFailed", error=str(exc))
            return HealthCheckResult(
                name="orphanNodes",
                count=-1,
                items=[],
                severity=HealthSeverity.CRITICAL,
                suggestion=f"检查失败: {exc}",
            )

    # =========================================================================
    # 2. 自环检查
    # =========================================================================
    async def checkSelfLoops(self) -> HealthCheckResult:
        """
        检查自环（节点指向自身的边）。

        Returns:
            HealthCheckResult: 检查结果
        """
        countCypher = "MATCH (n)-[r]->(n) RETURN count(r) AS count"
        itemsCypher = (
            "MATCH (n)-[r]->(n) "
            "RETURN n.nodeId AS nodeId, n.name AS nodeName, "
            "type(r) AS edgeType, r.dynamicWeight AS weight "
            "LIMIT $limit"
        )

        try:
            countRecord = await neo4jClient.runOne(countCypher)
            count = countRecord.get("count", 0) if countRecord else 0

            items = await neo4jClient.run(itemsCypher, {"limit": self.maxItemsPerCheck})

            severity = (
                HealthSeverity.WARNING if count > 0 else HealthSeverity.INFO
            )
            suggestion = (
                "自环通常是数据错误，建议删除自环边。"
                if count > 0
                else "无自环。"
            )

            return HealthCheckResult(
                name="selfLoops",
                count=count,
                items=items,
                severity=severity,
                suggestion=suggestion,
            )
        except Exception as exc:
            logger.error("selfLoopsCheckFailed", error=str(exc))
            return HealthCheckResult(
                name="selfLoops",
                count=-1,
                items=[],
                severity=HealthSeverity.CRITICAL,
                suggestion=f"检查失败: {exc}",
            )

    # =========================================================================
    # 3. 过期边检查
    # =========================================================================
    async def checkStaleEdges(self) -> HealthCheckResult:
        """
        检查过期边（长期无信号更新的动态边）。

        Returns:
            HealthCheckResult: 检查结果
        """
        countCypher = (
            "MATCH ()-[r]->() "
            "WHERE type(r) IN $edgeTypes "
            f"AND r.updatedAt < datetime() - duration('PT{self.staleEdgeHours}H') "
            "RETURN count(r) AS count"
        )
        itemsCypher = (
            "MATCH (a)-[r]->(b) "
            "WHERE type(r) IN $edgeTypes "
            f"AND r.updatedAt < datetime() - duration('PT{self.staleEdgeHours}H') "
            "RETURN a.nodeId AS fromNode, a.name AS fromName, "
            "b.nodeId AS toNode, b.name AS toName, "
            "type(r) AS edgeType, r.updatedAt AS updatedAt, "
            "r.dynamicWeight AS dynamicWeight "
            "LIMIT $limit"
        )

        try:
            params = {"edgeTypes": DYNAMIC_EDGE_TYPES}
            countRecord = await neo4jClient.runOne(countCypher, params)
            count = countRecord.get("count", 0) if countRecord else 0

            items = await neo4jClient.run(
                itemsCypher, {**params, "limit": self.maxItemsPerCheck}
            )

            severity = (
                HealthSeverity.WARNING if count > 0 else HealthSeverity.INFO
            )
            suggestion = (
                f"存在 {count} 条超过 {self.staleEdgeHours} 小时未更新的动态边，"
                "建议触发全量重算或检查信号源是否正常。"
                if count > 0
                else "无过期边。"
            )

            return HealthCheckResult(
                name="staleEdges",
                count=count,
                items=items,
                severity=severity,
                suggestion=suggestion,
                details={"staleThresholdHours": self.staleEdgeHours},
            )
        except Exception as exc:
            logger.error("staleEdgesCheckFailed", error=str(exc))
            return HealthCheckResult(
                name="staleEdges",
                count=-1,
                items=[],
                severity=HealthSeverity.CRITICAL,
                suggestion=f"检查失败: {exc}",
            )

    # =========================================================================
    # 4. 高不确定性边检查
    # =========================================================================
    async def checkHighUncertaintyEdges(self) -> HealthCheckResult:
        """
        检查高不确定性边（uncertainty > threshold）。

        Returns:
            HealthCheckResult: 检查结果
        """
        countCypher = (
            "MATCH ()-[r]->() "
            "WHERE r.uncertainty > $threshold "
            "RETURN count(r) AS count"
        )
        itemsCypher = (
            "MATCH (a)-[r]->(b) "
            "WHERE r.uncertainty > $threshold "
            "RETURN a.nodeId AS fromNode, a.name AS fromName, "
            "b.nodeId AS toNode, b.name AS toName, "
            "type(r) AS edgeType, r.uncertainty AS uncertainty, "
            "r.dynamicWeight AS dynamicWeight "
            "ORDER BY r.uncertainty DESC "
            "LIMIT $limit"
        )

        try:
            params = {"threshold": self.highUncertaintyThreshold}
            countRecord = await neo4jClient.runOne(countCypher, params)
            count = countRecord.get("count", 0) if countRecord else 0

            items = await neo4jClient.run(
                itemsCypher, {**params, "limit": self.maxItemsPerCheck}
            )

            severity = (
                HealthSeverity.WARNING if count > 10
                else HealthSeverity.INFO if count > 0
                else HealthSeverity.INFO
            )
            suggestion = (
                f"存在 {count} 条高不确定性边（uncertainty > {self.highUncertaintyThreshold}），"
                "建议补充信号或降低权重。"
                if count > 0
                else "无高不确定性边。"
            )

            return HealthCheckResult(
                name="highUncertaintyEdges",
                count=count,
                items=items,
                severity=severity,
                suggestion=suggestion,
                details={"threshold": self.highUncertaintyThreshold},
            )
        except Exception as exc:
            logger.error("highUncertaintyEdgesCheckFailed", error=str(exc))
            return HealthCheckResult(
                name="highUncertaintyEdges",
                count=-1,
                items=[],
                severity=HealthSeverity.CRITICAL,
                suggestion=f"检查失败: {exc}",
            )

    # =========================================================================
    # 5. 权重异常边检查
    # =========================================================================
    async def checkWeightAnomalies(self) -> HealthCheckResult:
        """
        检查权重异常边（dynamicWeight 超出 [0, 1] 范围）。

        Returns:
            HealthCheckResult: 检查结果
        """
        countCypher = (
            "MATCH ()-[r]->() "
            "WHERE r.dynamicWeight IS NOT NULL "
            "AND (r.dynamicWeight < 0.0 OR r.dynamicWeight > 1.0) "
            "RETURN count(r) AS count"
        )
        itemsCypher = (
            "MATCH (a)-[r]->(b) "
            "WHERE r.dynamicWeight IS NOT NULL "
            "AND (r.dynamicWeight < 0.0 OR r.dynamicWeight > 1.0) "
            "RETURN a.nodeId AS fromNode, b.nodeId AS toNode, "
            "type(r) AS edgeType, r.dynamicWeight AS dynamicWeight, "
            "r.baseWeight AS baseWeight "
            "LIMIT $limit"
        )

        try:
            countRecord = await neo4jClient.runOne(countCypher)
            count = countRecord.get("count", 0) if countRecord else 0

            items = await neo4jClient.run(itemsCypher, {"limit": self.maxItemsPerCheck})

            severity = (
                HealthSeverity.CRITICAL if count > 0 else HealthSeverity.INFO
            )
            suggestion = (
                "存在权重超出 [0, 1] 范围的边，这是数据异常，"
                "建议立即检查 WeightEngine 计算逻辑并修复。"
                if count > 0
                else "无权重异常边。"
            )

            return HealthCheckResult(
                name="weightAnomalies",
                count=count,
                items=items,
                severity=severity,
                suggestion=suggestion,
            )
        except Exception as exc:
            logger.error("weightAnomaliesCheckFailed", error=str(exc))
            return HealthCheckResult(
                name="weightAnomalies",
                count=-1,
                items=[],
                severity=HealthSeverity.CRITICAL,
                suggestion=f"检查失败: {exc}",
            )

    # =========================================================================
    # 6. 争议事件检查
    # =========================================================================
    async def checkContestedEvents(self) -> HealthCheckResult:
        """
        检查争议事件（status=contested）。

        Returns:
            HealthCheckResult: 检查结果
        """
        countCypher = "MATCH (e:Event {status: 'contested'}) RETURN count(e) AS count"
        itemsCypher = (
            "MATCH (e:Event {status: 'contested'}) "
            "RETURN e.nodeId AS nodeId, e.eventId AS eventId, "
            "e.metric AS metric, e.company AS company, "
            "e.eventScore AS eventScore, e.signalCount AS signalCount, "
            "e.lastSignalAt AS lastSignalAt "
            "ORDER BY e.eventScore DESC "
            "LIMIT $limit"
        )

        try:
            countRecord = await neo4jClient.runOne(countCypher)
            count = countRecord.get("count", 0) if countRecord else 0

            items = await neo4jClient.run(itemsCypher, {"limit": self.maxItemsPerCheck})

            severity = (
                HealthSeverity.WARNING if count > 5
                else HealthSeverity.INFO if count > 0
                else HealthSeverity.INFO
            )
            suggestion = (
                f"存在 {count} 个争议事件，建议人工介入分析或等待假设解决。"
                if count > 0
                else "无争议事件。"
            )

            return HealthCheckResult(
                name="contestedEvents",
                count=count,
                items=items,
                severity=severity,
                suggestion=suggestion,
            )
        except Exception as exc:
            logger.error("contestedEventsCheckFailed", error=str(exc))
            return HealthCheckResult(
                name="contestedEvents",
                count=-1,
                items=[],
                severity=HealthSeverity.CRITICAL,
                suggestion=f"检查失败: {exc}",
            )

    # =========================================================================
    # 7. 必填字段缺失检查
    # =========================================================================
    async def checkMissingRequiredFields(self) -> HealthCheckResult:
        """
        检查必填字段缺失的节点。

        检查 nodeId 和 name 字段是否缺失。

        Returns:
            HealthCheckResult: 检查结果
        """
        countCypher = (
            "MATCH (n) "
            "WHERE n.nodeId IS NULL OR n.name IS NULL "
            "RETURN count(n) AS count"
        )
        itemsCypher = (
            "MATCH (n) "
            "WHERE n.nodeId IS NULL OR n.name IS NULL "
            "RETURN labels(n)[0] AS label, properties(n) AS props "
            "LIMIT $limit"
        )

        try:
            countRecord = await neo4jClient.runOne(countCypher)
            count = countRecord.get("count", 0) if countRecord else 0

            items = await neo4jClient.run(itemsCypher, {"limit": self.maxItemsPerCheck})

            severity = (
                HealthSeverity.CRITICAL if count > 0 else HealthSeverity.INFO
            )
            suggestion = (
                "存在必填字段缺失的节点，建议补全数据或删除无效节点。"
                if count > 0
                else "所有节点必填字段完整。"
            )

            return HealthCheckResult(
                name="missingRequiredFields",
                count=count,
                items=items,
                severity=severity,
                suggestion=suggestion,
            )
        except Exception as exc:
            logger.error("missingRequiredFieldsCheckFailed", error=str(exc))
            return HealthCheckResult(
                name="missingRequiredFields",
                count=-1,
                items=[],
                severity=HealthSeverity.CRITICAL,
                suggestion=f"检查失败: {exc}",
            )

    # =========================================================================
    # 8. 连通性检查
    # =========================================================================
    async def checkConnectivity(self) -> HealthCheckResult:
        """
        检查图谱连通性（最大连通子图占比）。

        Returns:
            HealthCheckResult: 检查结果
        """
        try:
            # 获取总节点数
            totalRecord = await neo4jClient.runOne("MATCH (n) RETURN count(n) AS count")
            totalNodes = totalRecord.get("count", 0) if totalRecord else 0

            if totalNodes == 0:
                return HealthCheckResult(
                    name="connectivity",
                    count=0,
                    items=[],
                    severity=HealthSeverity.WARNING,
                    suggestion="图谱为空。",
                    details={"totalNodes": 0, "connectivityRatio": 0.0},
                )

            # 获取连通分量数（近似：通过无向边遍历）
            # 注意：Neo4j 社区版无 GDS，使用近似查询
            componentsCypher = (
                "MATCH (n) "
                "WITH n, size((n)--()) AS degree "
                "RETURN count(DISTINCT n) AS totalNodes, "
                "sum(CASE WHEN degree = 0 THEN 1 ELSE 0 END) AS isolatedNodes"
            )
            compRecord = await neo4jClient.runOne(componentsCypher)
            isolatedNodes = compRecord.get("isolatedNodes", 0) if compRecord else 0
            connectedNodes = totalNodes - isolatedNodes
            connectivityRatio = connectedNodes / totalNodes if totalNodes > 0 else 0.0

            severity = (
                HealthSeverity.CRITICAL if connectivityRatio < 0.5
                else HealthSeverity.WARNING if connectivityRatio < 0.8
                else HealthSeverity.INFO
            )
            suggestion = (
                f"连通性比例 {connectivityRatio:.2%}，"
                "建议检查孤立节点并建立必要的关系。"
                if connectivityRatio < 0.8
                else f"连通性良好（{connectivityRatio:.2%}）。"
            )

            return HealthCheckResult(
                name="connectivity",
                count=isolatedNodes,
                items=[],
                severity=severity,
                suggestion=suggestion,
                details={
                    "totalNodes": totalNodes,
                    "isolatedNodes": isolatedNodes,
                    "connectedNodes": connectedNodes,
                    "connectivityRatio": round(connectivityRatio, 4),
                },
            )
        except Exception as exc:
            logger.error("connectivityCheckFailed", error=str(exc))
            return HealthCheckResult(
                name="connectivity",
                count=-1,
                items=[],
                severity=HealthSeverity.CRITICAL,
                suggestion=f"检查失败: {exc}",
            )

    # =========================================================================
    # 9. 图谱规模统计
    # =========================================================================
    async def checkGraphScale(self) -> HealthCheckResult:
        """
        统计图谱规模（节点数、边数、按标签/类型分布）。

        Returns:
            HealthCheckResult: 检查结果
        """
        try:
            nodeCountRecord = await neo4jClient.runOne(
                "MATCH (n) RETURN count(n) AS count"
            )
            nodeCount = nodeCountRecord.get("count", 0) if nodeCountRecord else 0

            edgeCountRecord = await neo4jClient.runOne(
                "MATCH ()-[r]->() RETURN count(r) AS count"
            )
            edgeCount = edgeCountRecord.get("count", 0) if edgeCountRecord else 0

            nodesByLabel = await neo4jClient.run(
                "MATCH (n) RETURN labels(n)[0] AS label, count(n) AS count "
                "ORDER BY count DESC"
            )
            edgesByType = await neo4jClient.run(
                "MATCH ()-[r]->() RETURN type(r) AS type, count(r) AS count "
                "ORDER BY count DESC"
            )

            return HealthCheckResult(
                name="graphScale",
                count=nodeCount,
                items=[],
                severity=HealthSeverity.INFO,
                suggestion="图谱规模统计。",
                details={
                    "nodeCount": nodeCount,
                    "edgeCount": edgeCount,
                    "nodesByLabel": {
                        r.get("label", "Unknown"): r.get("count", 0) for r in nodesByLabel
                    },
                    "edgesByType": {
                        r.get("type", "Unknown"): r.get("count", 0) for r in edgesByType
                    },
                },
            )
        except Exception as exc:
            logger.error("graphScaleCheckFailed", error=str(exc))
            return HealthCheckResult(
                name="graphScale",
                count=-1,
                items=[],
                severity=HealthSeverity.CRITICAL,
                suggestion=f"检查失败: {exc}",
            )

    # =========================================================================
    # 全量健康检查
    # =========================================================================
    async def runFullCheck(self) -> Dict[str, Any]:
        """
        执行全量健康检查。

        依次执行所有检查项，汇总结果并计算综合健康评分。

        Returns:
            Dict: 全量健康报告
        """
        startTime = datetime.now(timezone.utc)

        # 执行所有检查
        checks: List[HealthCheckResult] = [
            await self.checkGraphScale(),
            await self.checkOrphanNodes(),
            await self.checkSelfLoops(),
            await self.checkStaleEdges(),
            await self.checkHighUncertaintyEdges(),
            await self.checkWeightAnomalies(),
            await self.checkContestedEvents(),
            await self.checkMissingRequiredFields(),
            await self.checkConnectivity(),
        ]

        # 计算综合健康评分
        healthScore, healthLevel = self._computeHealthScore(checks)

        duration = (datetime.now(timezone.utc) - startTime).total_seconds()

        report = {
            "generatedAt": datetime.now(timezone.utc).isoformat(),
            "healthScore": healthScore,
            "healthLevel": healthLevel.value,
            "mockMode": neo4jClient.mockMode,
            "durationSeconds": round(duration, 3),
            "checks": [c.toDict() for c in checks],
            "summary": self._buildSummary(checks),
        }

        logger.info(
            "fullHealthCheckCompleted",
            healthScore=healthScore,
            healthLevel=healthLevel.value,
            duration=duration,
            checkCount=len(checks),
        )

        return report

    # =========================================================================
    # 健康评分计算
    # =========================================================================
    def _computeHealthScore(
        self,
        checks: List[HealthCheckResult],
    ) -> Tuple[int, HealthLevel]:
        """
        计算综合健康评分。

        评分规则：
          - 初始 100 分
          - 孤立节点比例 > 5%: -20
          - 自环 > 0: -10
          - 过期边 > 0: -15
          - 高不确定性边 > 10: -10
          - 权重异常 > 0: -25（严重）
          - 争议事件 > 5: -5
          - 必填字段缺失 > 0: -15
          - 连通性 < 50%: -20
          - 连通性 < 80%: -10

        Args:
            checks: 检查结果列表

        Returns:
            Tuple[int, HealthLevel]: (健康评分, 健康等级)
        """
        score = 100
        checkMap = {c.name: c for c in checks}

        # 孤立节点
        orphan = checkMap.get("orphanNodes")
        if orphan and orphan.count > 0:
            details = orphan.details
            if details.get("orphanRatio", 0) > self.orphanRatioThreshold:
                score -= 20

        # 自环
        selfLoops = checkMap.get("selfLoops")
        if selfLoops and selfLoops.count > 0:
            score -= 10

        # 过期边
        stale = checkMap.get("staleEdges")
        if stale and stale.count > 0:
            score -= 15

        # 高不确定性边
        highUnc = checkMap.get("highUncertaintyEdges")
        if highUnc and highUnc.count > 10:
            score -= 10

        # 权重异常
        weightAnom = checkMap.get("weightAnomalies")
        if weightAnom and weightAnom.count > 0:
            score -= 25

        # 争议事件
        contested = checkMap.get("contestedEvents")
        if contested and contested.count > 5:
            score -= 5

        # 必填字段缺失
        missing = checkMap.get("missingRequiredFields")
        if missing and missing.count > 0:
            score -= 15

        # 连通性
        conn = checkMap.get("connectivity")
        if conn:
            ratio = conn.details.get("connectivityRatio", 1.0)
            if ratio < 0.5:
                score -= 20
            elif ratio < 0.8:
                score -= 10

        score = max(0, min(100, score))

        if score >= 90:
            level = HealthLevel.HEALTHY
        elif score >= 70:
            level = HealthLevel.WARNING
        else:
            level = HealthLevel.CRITICAL

        return score, level

    # =========================================================================
    # 摘要构建
    # =========================================================================
    def _buildSummary(self, checks: List[HealthCheckResult]) -> Dict[str, Any]:
        """
        构建健康检查摘要。

        Args:
            checks: 检查结果列表

        Returns:
            Dict: 摘要信息
        """
        criticalCount = sum(
            1 for c in checks if c.severity == HealthSeverity.CRITICAL
        )
        warningCount = sum(
            1 for c in checks if c.severity == HealthSeverity.WARNING
        )
        infoCount = sum(
            1 for c in checks if c.severity == HealthSeverity.INFO
        )

        return {
            "totalChecks": len(checks),
            "criticalIssues": criticalCount,
            "warningIssues": warningCount,
            "infoIssues": infoCount,
            "failedChecks": sum(1 for c in checks if c.count < 0),
        }

    # =========================================================================
    # 单项检查快捷方法
    # =========================================================================
    async def runCheck(self, checkName: str) -> HealthCheckResult:
        """
        执行单项检查。

        Args:
            checkName: 检查项名称
                (orphanNodes/selfLoops/staleEdges/highUncertaintyEdges/
                 weightAnomalies/contestedEvents/missingRequiredFields/
                 connectivity/graphScale)

        Returns:
            HealthCheckResult: 检查结果

        Raises:
            ValueError: 未知检查项
        """
        checkMap = {
            "orphanNodes": self.checkOrphanNodes,
            "selfLoops": self.checkSelfLoops,
            "staleEdges": self.checkStaleEdges,
            "highUncertaintyEdges": self.checkHighUncertaintyEdges,
            "weightAnomalies": self.checkWeightAnomalies,
            "contestedEvents": self.checkContestedEvents,
            "missingRequiredFields": self.checkMissingRequiredFields,
            "connectivity": self.checkConnectivity,
            "graphScale": self.checkGraphScale,
        }

        checkFunc = checkMap.get(checkName)
        if not checkFunc:
            raise ValueError(
                f"Unknown check: {checkName}. "
                f"Available: {list(checkMap.keys())}"
            )

        return await checkFunc()

    # =========================================================================
    # 列出可用检查项
    # =========================================================================
    def listAvailableChecks(self) -> List[str]:
        """
        列出所有可用的检查项名称。

        Returns:
            List[str]: 检查项名称列表
        """
        return [
            "graphScale",
            "orphanNodes",
            "selfLoops",
            "staleEdges",
            "highUncertaintyEdges",
            "weightAnomalies",
            "contestedEvents",
            "missingRequiredFields",
            "connectivity",
        ]


# =============================================================================
# 全局单例
# =============================================================================
graphHealthChecker = GraphHealthChecker()
