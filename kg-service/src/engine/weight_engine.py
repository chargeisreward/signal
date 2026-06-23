"""
KG Service — 动态权重引擎模块。

实现 KG 边的动态权重计算：
  dynamicWeight = baseWeight + signalBoost - conflictDiscount

核心公式：
  - signalBoost = Σ(signal.effectiveWeight × directionAlignment(edge, signal))，上限 0.20
  - conflictDiscount = Σ(hypothesis.weight) × 0.30
  - 最终值限制在 [0.0, 1.0]

权重更新触发方式：
  - 事件驱动：S3 推送 SignalEvent 时，立即更新相关 edge
  - 定时兜底：每小时全量重算所有 edge（处理信号衰减）
  - 手动触发：用户查询时按需重算特定路径

设计要点：
  - 信号方向对齐度计算（directionAlignment）
  - 信号衰减自动处理（effectiveWeight 已含衰减）
  - 竞争假设折扣
  - 不确定性计算
"""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import structlog

from src.config import settings
from src.db.neo4j_client import neo4jClient

logger = structlog.get_logger(__name__)


# =============================================================================
# 默认参数
# =============================================================================
DEFAULT_SIGNAL_BOOST_CAP = 0.20            # 信号强化上限
DEFAULT_CONFLICT_DISCOUNT_FACTOR = 0.30    # 冲突折扣因子
DEFAULT_WEIGHT_MIN = 0.0
DEFAULT_WEIGHT_MAX = 1.0
DEFAULT_DIRECTION_ALIGNMENT_THRESHOLD = 0.5  # 方向对齐阈值
DEFAULT_SIGNAL_MAX_AGE_HOURS = 168         # 信号最大有效期（7 天）
DEFAULT_BATCH_SIZE = 500                   # 批量重算大小


# =============================================================================
# 方向对齐矩阵
# =============================================================================
# 边方向与信号方向的对齐度（0.0-1.0）
# 1.0 = 完全对齐（强化），0.0 = 完全相反（弱化），0.5 = 中性
DIRECTION_ALIGNMENT_MATRIX: Dict[Tuple[str, str], float] = {
    # constraint 边（约束关系）
    ("constraint", "expansion"): 1.0,        # 约束边 + 产能扩张 → 缓解约束，强化供应
    ("constraint", "contraction"): 1.0,      # 约束边 + 产能收缩 → 加剧约束
    ("constraint", "increase"): 0.8,
    ("constraint", "decrease"): 0.8,
    ("constraint", "growth"): 1.0,
    ("constraint", "decline"): 1.0,
    ("constraint", "positive"): 0.7,
    ("constraint", "negative"): 0.7,
    ("constraint", "neutral"): 0.5,

    # enabler 边（赋能关系）
    ("enabler", "expansion"): 1.0,
    ("enabler", "contraction"): 0.3,
    ("enabler", "growth"): 1.0,
    ("enabler", "decline"): 0.3,
    ("enabler", "positive"): 1.0,
    ("enabler", "negative"): 0.3,
    ("enabler", "neutral"): 0.5,

    # positive 边（正向驱动）
    ("positive", "expansion"): 1.0,
    ("positive", "contraction"): 0.3,
    ("positive", "increase"): 1.0,
    ("positive", "decrease"): 0.3,
    ("positive", "growth"): 1.0,
    ("positive", "decline"): 0.3,
    ("positive", "positive"): 1.0,
    ("positive", "negative"): 0.3,
    ("positive", "neutral"): 0.5,

    # negative 边（负向驱动）
    ("negative", "expansion"): 0.3,
    ("negative", "contraction"): 1.0,
    ("negative", "increase"): 0.3,
    ("negative", "decrease"): 1.0,
    ("negative", "growth"): 0.3,
    ("negative", "decline"): 1.0,
    ("negative", "positive"): 0.3,
    ("negative", "negative"): 1.0,
    ("negative", "neutral"): 0.5,

    # neutral 边
    ("neutral", "expansion"): 0.7,
    ("neutral", "contraction"): 0.7,
    ("neutral", "increase"): 0.7,
    ("neutral", "decrease"): 0.7,
    ("neutral", "growth"): 0.7,
    ("neutral", "decline"): 0.7,
    ("neutral", "positive"): 0.7,
    ("neutral", "negative"): 0.7,
    ("neutral", "neutral"): 0.5,
}


def getDirectionAlignment(edgeDirection: str, signalDirection: str) -> float:
    """
    计算边方向与信号方向的对齐度。

    Args:
        edgeDirection: 边的影响方向 (constraint/enabler/positive/negative/neutral)
        signalDirection: 信号方向 (expansion/contraction/increase/decrease/...)

    Returns:
        float: 对齐度 0.0-1.0
    """
    return DIRECTION_ALIGNMENT_MATRIX.get((edgeDirection, signalDirection), 0.5)


# =============================================================================
# 动态权重引擎
# =============================================================================
class WeightEngine:
    """
    动态权重引擎。

    负责：
      - 计算边的动态权重
      - 应用信号强化
      - 应用冲突折扣
      - 计算不确定性
      - 批量重算所有动态边

    使用方式：
        engine = WeightEngine()
        weight = engine.computeWeight(edge, signals)
        await engine.recalculateAllEdges()
    """

    def __init__(
        self,
        *,
        signalBoostCap: float = DEFAULT_SIGNAL_BOOST_CAP,
        conflictDiscountFactor: float = DEFAULT_CONFLICT_DISCOUNT_FACTOR,
        weightMin: float = DEFAULT_WEIGHT_MIN,
        weightMax: float = DEFAULT_WEIGHT_MAX,
        signalMaxAgeHours: int = DEFAULT_SIGNAL_MAX_AGE_HOURS,
    ):
        """
        初始化动态权重引擎。

        Args:
            signalBoostCap: 信号强化上限
            conflictDiscountFactor: 冲突折扣因子
            weightMin: 权重最小值
            weightMax: 权重最大值
            signalMaxAgeHours: 信号最大有效期（小时）
        """
        self.signalBoostCap = signalBoostCap
        self.conflictDiscountFactor = conflictDiscountFactor
        self.weightMin = weightMin
        self.weightMax = weightMax
        self.signalMaxAgeHours = signalMaxAgeHours

    # =========================================================================
    # 核心权重计算
    # =========================================================================
    def computeWeight(
        self,
        edge: Dict[str, Any],
        signals: List[Dict[str, Any]],
        competingHypotheses: Optional[List[Dict[str, Any]]] = None,
    ) -> Tuple[float, Dict[str, Any]]:
        """
        计算边的动态权重。

        公式：dynamicWeight = baseWeight + signalBoost - conflictDiscount

        Args:
            edge: 边属性字典（需含 baseWeight, direction）
            signals: 支撑此边的信号列表（每个信号含 effectiveWeight, direction, signalId, compositeScore）
            competingHypotheses: 竞争假设列表（每个含 weight）

        Returns:
            Tuple[float, Dict]: (动态权重, 计算详情)
        """
        baseWeight = float(edge.get("baseWeight", 0.5))
        edgeDirection = edge.get("direction", "neutral")

        # 1. 计算信号强化量
        signalBoost, supportingSignals = self._calcSignalBoost(
            edgeDirection, signals
        )

        # 2. 计算冲突折扣
        conflictDiscount = self._calcConflictDiscount(competingHypotheses)

        # 3. 计算动态权重
        dynamicWeight = baseWeight + signalBoost - conflictDiscount
        dynamicWeight = max(self.weightMin, min(self.weightMax, dynamicWeight))

        # 4. 计算不确定性
        uncertainty = self._calcUncertainty(
            baseWeight, signalBoost, conflictDiscount, len(signals), len(competingHypotheses or [])
        )

        details = {
            "baseWeight": baseWeight,
            "signalBoost": signalBoost,
            "conflictDiscount": conflictDiscount,
            "dynamicWeight": dynamicWeight,
            "uncertainty": uncertainty,
            "supportingSignals": supportingSignals,
            "signalCount": len(signals),
            "hypothesisCount": len(competingHypotheses or []),
            "edgeDirection": edgeDirection,
        }

        return dynamicWeight, details

    def _calcSignalBoost(
        self,
        edgeDirection: str,
        signals: List[Dict[str, Any]],
    ) -> Tuple[float, List[Dict[str, Any]]]:
        """
        计算信号强化量。

        signalBoost = Σ(signal.effectiveWeight × directionAlignment)
        上限为 signalBoostCap

        Args:
            edgeDirection: 边方向
            signals: 信号列表

        Returns:
            Tuple[float, List]: (强化量, 支撑信号详情)
        """
        if not signals:
            return 0.0, []

        now = datetime.now(timezone.utc)
        totalBoost = 0.0
        supportingSignals: List[Dict[str, Any]] = []

        for signal in signals:
            effectiveWeight = float(signal.get("effectiveWeight", 0.0))
            signalDirection = signal.get("direction", "neutral")
            signalId = signal.get("signalId", "")
            compositeScore = float(signal.get("compositeScore", 0.0))

            # 过滤过期信号
            signalTime = signal.get("timestamp")
            if signalTime:
                if isinstance(signalTime, str):
                    try:
                        signalTime = datetime.fromisoformat(signalTime.replace("Z", "+00:00"))
                    except (ValueError, TypeError):
                        signalTime = None
                if signalTime:
                    ageHours = (now - signalTime).total_seconds() / 3600
                    if ageHours > self.signalMaxAgeHours:
                        continue

            alignment = getDirectionAlignment(edgeDirection, signalDirection)

            # 仅对齐度 > 阈值的信号计入
            if alignment < DEFAULT_DIRECTION_ALIGNMENT_THRESHOLD:
                continue

            boost = effectiveWeight * alignment
            totalBoost += boost

            supportingSignals.append({
                "signalId": signalId,
                "effectiveWeight": effectiveWeight,
                "compositeScore": compositeScore,
                "direction": signalDirection,
                "alignment": alignment,
                "boost": boost,
            })

        # 应用上限
        totalBoost = min(totalBoost, self.signalBoostCap)

        return totalBoost, supportingSignals

    def _calcConflictDiscount(
        self,
        competingHypotheses: Optional[List[Dict[str, Any]]],
    ) -> float:
        """
        计算冲突折扣。

        conflictDiscount = Σ(hypothesis.weight) × conflictDiscountFactor

        Args:
            competingHypotheses: 竞争假设列表

        Returns:
            float: 冲突折扣量
        """
        if not competingHypotheses:
            return 0.0

        totalCompetingWeight = sum(
            float(h.get("weight", 0.0)) for h in competingHypotheses
        )
        return totalCompetingWeight * self.conflictDiscountFactor

    def _calcUncertainty(
        self,
        baseWeight: float,
        signalBoost: float,
        conflictDiscount: float,
        signalCount: int,
        hypothesisCount: int,
    ) -> float:
        """
        计算综合不确定性。

        不确定性来源：
          - 信号数量少 → 高不确定性
          - 冲突假设多 → 高不确定性
          - 信号强化与冲突折扣同时存在 → 高不确定性

        Args:
            baseWeight: 基础权重
            signalBoost: 信号强化
            conflictDiscount: 冲突折扣
            signalCount: 信号数
            hypothesisCount: 假设数

        Returns:
            float: 不确定性 0.0-1.0
        """
        # 信号不足的不确定性
        if signalCount == 0:
            signalUncertainty = 0.8
        elif signalCount < 3:
            signalUncertainty = 0.5
        elif signalCount < 5:
            signalUncertainty = 0.3
        else:
            signalUncertainty = 0.1

        # 冲突不确定性
        if hypothesisCount == 0:
            conflictUncertainty = 0.0
        elif hypothesisCount == 1:
            conflictUncertainty = 0.3
        else:
            conflictUncertainty = 0.6

        # 强化与折扣同时存在的不确定性
        boostDiscountUncertainty = 0.0
        if signalBoost > 0 and conflictDiscount > 0:
            boostDiscountUncertainty = 0.2

        # 综合不确定性
        uncertainty = min(
            1.0,
            signalUncertainty * 0.5 + conflictUncertainty * 0.4 + boostDiscountUncertainty
        )

        return uncertainty

    # =========================================================================
    # 批量重算
    # =========================================================================
    async def recalculateEdge(
        self,
        fromNode: str,
        toNode: str,
        edgeType: str,
        signals: List[Dict[str, Any]],
        competingHypotheses: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """
        重算单条边的动态权重并写入 Neo4j。

        Args:
            fromNode: 起点节点 ID
            toNode: 终点节点 ID
            edgeType: 边类型
            signals: 支撑信号列表
            competingHypotheses: 竞争假设列表

        Returns:
            Dict: 计算结果详情
        """
        # 1. 查询边当前属性
        edge = await self._getEdge(fromNode, toNode, edgeType)
        if not edge:
            logger.warning("edgeNotFound", fromNode=fromNode, toNode=toNode, edgeType=edgeType)
            return {"error": "edge_not_found", "fromNode": fromNode, "toNode": toNode, "edgeType": edgeType}

        # 2. 计算新权重
        dynamicWeight, details = self.computeWeight(edge, signals, competingHypotheses)

        # 3. 更新边属性
        now = datetime.now(timezone.utc).isoformat()
        updateProps = {
            "dynamicWeight": dynamicWeight,
            "signalBoost": details["signalBoost"],
            "conflictDiscount": details["conflictDiscount"],
            "uncertainty": details["uncertainty"],
            "supportingSignals": details["supportingSignals"],
            "lastSignalAt": now,
            "updatedAt": now,
        }
        if competingHypotheses is not None:
            updateProps["competingHypotheses"] = competingHypotheses

        await self._updateEdge(fromNode, toNode, edgeType, updateProps)

        return {
            "fromNode": fromNode,
            "toNode": toNode,
            "edgeType": edgeType,
            **details,
        }

    async def recalculateEdgesByNode(
        self,
        nodeId: str,
        *,
        direction: str = "both",
    ) -> List[Dict[str, Any]]:
        """
        重算与指定节点相关的所有动态边。

        Args:
            nodeId: 节点 ID
            direction: 方向 (outgoing/incoming/both)

        Returns:
            List[Dict]: 重算结果列表
        """
        edges = await self._getEdgesByNode(nodeId, direction)
        results = []

        for edge in edges:
            edgeType = edge.get("type")
            fromNode = edge.get("fromNode")
            toNode = edge.get("toNode")

            # 仅重算动态边
            from src.models.edge_models import isDynamicEdge, isHybridEdge
            if not (isDynamicEdge(edgeType) or isHybridEdge(edgeType)):
                continue

            # 查询支撑信号（简化：从边的 supportingSignals 字段读取）
            signals = edge.get("props", {}).get("supportingSignals", [])
            competingHypotheses = edge.get("props", {}).get("competingHypotheses")

            result = await self.recalculateEdge(fromNode, toNode, edgeType, signals, competingHypotheses)
            results.append(result)

        logger.info("edgesRecalculatedByNode", nodeId=nodeId, count=len(results))
        return results

    async def recalculateAllEdges(
        self,
        *,
        batchSize: int = DEFAULT_BATCH_SIZE,
        onlyStaleHours: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        全量重算所有动态边（定时兜底任务）。

        Args:
            batchSize: 批量大小
            onlyStaleHours: 仅重算 N 小时未更新的边（None 表示全部）

        Returns:
            Dict: 重算统计
        """
        startTime = datetime.now(timezone.utc)
        logger.info("recalcAllEdgesStarted", batchSize=batchSize, onlyStaleHours=onlyStaleHours)

        # 查询所有动态边
        edges = await self._getAllDynamicEdges(onlyStaleHours)

        successCount = 0
        failureCount = 0
        results: List[Dict[str, Any]] = []

        for edge in edges:
            try:
                edgeType = edge.get("type")
                fromNode = edge.get("fromNode")
                toNode = edge.get("toNode")
                signals = edge.get("props", {}).get("supportingSignals", [])
                competingHypotheses = edge.get("props", {}).get("competingHypotheses")

                result = await self.recalculateEdge(fromNode, toNode, edgeType, signals, competingHypotheses)
                results.append(result)
                successCount += 1
            except Exception as exc:
                failureCount += 1
                logger.error("edgeRecalcFailed", edge=edge, error=str(exc))

        endTime = datetime.now(timezone.utc)
        duration = (endTime - startTime).total_seconds()

        stats = {
            "totalEdges": len(edges),
            "successCount": successCount,
            "failureCount": failureCount,
            "durationSeconds": duration,
            "batchSize": batchSize,
            "onlyStaleHours": onlyStaleHours,
        }

        logger.info("recalcAllEdgesDone", **stats)
        return stats

    # =========================================================================
    # Neo4j 查询封装
    # =========================================================================
    async def _getEdge(
        self,
        fromNode: str,
        toNode: str,
        edgeType: str,
    ) -> Optional[Dict[str, Any]]:
        """查询单条边。"""
        cypher = (
            f"MATCH (a)-[r:{edgeType}]->(b) "
            "WHERE a.nodeId = $fromNode AND b.nodeId = $toNode "
            "RETURN a.nodeId AS fromNode, b.nodeId AS toNode, "
            "type(r) AS edgeType, properties(r) AS props"
        )
        result = await neo4jClient.runOne(cypher, {"fromNode": fromNode, "toNode": toNode})
        if not result:
            return None
        return {
            "fromNode": result["fromNode"],
            "toNode": result["toNode"],
            "type": result["edgeType"],
            **result["props"],
        }

    async def _updateEdge(
        self,
        fromNode: str,
        toNode: str,
        edgeType: str,
        props: Dict[str, Any],
    ) -> None:
        """更新边属性。"""
        cypher = (
            f"MATCH (a)-[r:{edgeType}]->(b) "
            "WHERE a.nodeId = $fromNode AND b.nodeId = $toNode "
            "SET r += $props "
            "RETURN r"
        )
        await neo4jClient.run(cypher, {"fromNode": fromNode, "toNode": toNode, "props": props})

    async def _getEdgesByNode(
        self,
        nodeId: str,
        direction: str = "both",
    ) -> List[Dict[str, Any]]:
        """查询与节点相关的边。"""
        if direction == "outgoing":
            cypher = (
                "MATCH (a)-[r]->(b) "
                "WHERE a.nodeId = $nodeId "
                "RETURN a.nodeId AS fromNode, b.nodeId AS toNode, "
                "type(r) AS type, properties(r) AS props"
            )
        elif direction == "incoming":
            cypher = (
                "MATCH (a)-[r]->(b) "
                "WHERE b.nodeId = $nodeId "
                "RETURN a.nodeId AS fromNode, b.nodeId AS toNode, "
                "type(r) AS type, properties(r) AS props"
            )
        else:
            cypher = (
                "MATCH (a)-[r]->(b) "
                "WHERE a.nodeId = $nodeId OR b.nodeId = $nodeId "
                "RETURN a.nodeId AS fromNode, b.nodeId AS toNode, "
                "type(r) AS type, properties(r) AS props"
            )
        return await neo4jClient.run(cypher, {"nodeId": nodeId})

    async def _getAllDynamicEdges(
        self,
        onlyStaleHours: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """查询所有动态权重边。"""
        staleFilter = ""
        if onlyStaleHours is not None:
            staleFilter = f" AND r.updatedAt < datetime() - duration('PT{onlyStaleHours}H')"

        cypher = (
            "MATCH (a)-[r]->(b) "
            "WHERE type(r) IN ['SUPPLIED_BY', 'DRIVES', 'IMPACTS', 'DEPENDS_ON', 'SUBSTITUTE_OF']"
            + staleFilter
            + " RETURN a.nodeId AS fromNode, b.nodeId AS toNode, "
            "type(r) AS type, properties(r) AS props"
        )
        return await neo4jClient.run(cypher)

    # =========================================================================
    # 验证函数
    # =========================================================================
    def validateWeight(self, weight: float) -> bool:
        """
        验证权重值是否合法。

        Args:
            weight: 权重值

        Returns:
            bool: True 表示合法
        """
        return self.weightMin <= weight <= self.weightMax

    def getEngineConfig(self) -> Dict[str, Any]:
        """获取引擎配置。"""
        return {
            "signalBoostCap": self.signalBoostCap,
            "conflictDiscountFactor": self.conflictDiscountFactor,
            "weightMin": self.weightMin,
            "weightMax": self.weightMax,
            "signalMaxAgeHours": self.signalMaxAgeHours,
        }


# =============================================================================
# 全局引擎单例
# =============================================================================
weightEngine = WeightEngine(
    signalBoostCap=settings.weightSignalBoostCap,
    conflictDiscountFactor=settings.weightConflictDiscountFactor,
    weightMin=settings.weightMinValue,
    weightMax=settings.weightMaxValue,
)


# =============================================================================
# 便捷函数
# =============================================================================
def computeEdgeWeight(
    edge: Dict[str, Any],
    signals: List[Dict[str, Any]],
    competingHypotheses: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[float, Dict[str, Any]]:
    """
    便捷函数：计算边的动态权重。

    Args:
        edge: 边属性
        signals: 信号列表
        competingHypotheses: 竞争假设

    Returns:
        Tuple[float, Dict]: (权重, 详情)
    """
    return weightEngine.computeWeight(edge, signals, competingHypotheses)


async def recalculateEdge(
    fromNode: str,
    toNode: str,
    edgeType: str,
    signals: List[Dict[str, Any]],
    competingHypotheses: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """便捷函数：重算单条边。"""
    return await weightEngine.recalculateEdge(
        fromNode, toNode, edgeType, signals, competingHypotheses
    )


async def recalculateAllEdges(
    *,
    batchSize: int = DEFAULT_BATCH_SIZE,
    onlyStaleHours: Optional[int] = None,
) -> Dict[str, Any]:
    """便捷函数：全量重算。"""
    return await weightEngine.recalculateAllEdges(
        batchSize=batchSize, onlyStaleHours=onlyStaleHours
    )
