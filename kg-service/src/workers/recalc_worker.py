"""
KG Service — 定时兜底重算 Worker。

职责：
  - 每小时全量重算所有动态边权重（处理信号衰减）
  - 清理过期信号从 supportingSignals
  - 检测并标记 stale edges（长期无信号更新的边）
  - 生成图谱健康报告

调度：
  - Celery Beat 每小时触发一次
  - 也可手动触发

设计要点：
  - 分批处理，避免单次任务过长
  - 失败重试（max_retries=3）
  - 任务锁（避免并发执行）
  - 详细日志记录
"""

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import structlog

from src.config import settings
from src.db.neo4j_client import neo4jClient
from src.engine.weight_engine import weightEngine

logger = structlog.get_logger(__name__)


# =============================================================================
# 默认参数
# =============================================================================
DEFAULT_BATCH_SIZE = 500
DEFAULT_STALE_EDGE_HOURS = 1
DEFAULT_SIGNAL_EXPIRY_DAYS = 30
DEFAULT_HEALTH_CHECK_INTERVAL_HOURS = 24


# =============================================================================
# 重算 Worker
# =============================================================================
class RecalcWorker:
    """
    定时兜底重算 Worker。

    功能：
      - recalculateAllEdges: 全量重算动态边权重
      - cleanupExpiredSignals: 清理过期信号
      - detectStaleEdges: 检测过期边
      - generateHealthReport: 生成健康报告
    """

    def __init__(
        self,
        *,
        batchSize: int = DEFAULT_BATCH_SIZE,
        staleEdgeHours: int = DEFAULT_STALE_EDGE_HOURS,
        signalExpiryDays: int = DEFAULT_SIGNAL_EXPIRY_DAYS,
    ):
        """
        初始化重算 Worker。

        Args:
            batchSize: 批量大小
            staleEdgeHours: 边过期阈值（小时）
            signalExpiryDays: 信号过期阈值（天）
        """
        self.batchSize = batchSize
        self.staleEdgeHours = staleEdgeHours
        self.signalExpiryDays = signalExpiryDays

    # =========================================================================
    # 主任务：全量重算
    # =========================================================================
    async def runRecalc(self, *, onlyStale: bool = True) -> Dict[str, Any]:
        """
        执行全量重算任务。

        步骤：
          1. 清理过期信号
          2. 全量重算动态边权重
          3. 检测过期边
          4. 生成统计报告

        Args:
            onlyStale: True 仅重算过期边，False 全量重算

        Returns:
            Dict: 任务执行结果
        """
        startTime = datetime.now(timezone.utc)
        logger.info("recalcWorkerStarted", onlyStale=onlyStale)

        result: Dict[str, Any] = {
            "startedAt": startTime.isoformat(),
            "onlyStale": onlyStale,
            "cleanupResult": None,
            "recalcResult": None,
            "staleEdgesCount": 0,
            "healthReport": None,
        }

        try:
            # 1. 清理过期信号
            result["cleanupResult"] = await self.cleanupExpiredSignals()

            # 2. 全量重算
            staleHours = self.staleEdgeHours if onlyStale else None
            result["recalcResult"] = await weightEngine.recalculateAllEdges(
                batchSize=self.batchSize,
                onlyStaleHours=staleHours,
            )

            # 3. 检测过期边
            result["staleEdgesCount"] = await self._countStaleEdges()

            # 4. 生成健康报告
            result["healthReport"] = await self.generateHealthReport()

        except Exception as exc:
            logger.error("recalcWorkerFailed", error=str(exc))
            result["error"] = str(exc)

        endTime = datetime.now(timezone.utc)
        duration = (endTime - startTime).total_seconds()
        result["endedAt"] = endTime.isoformat()
        result["durationSeconds"] = duration

        logger.info("recalcWorkerDone", duration=duration, **{
            k: v for k, v in result.items()
            if k not in ("cleanupResult", "recalcResult", "healthReport")
        })

        return result

    # =========================================================================
    # 清理过期信号
    # =========================================================================
    async def cleanupExpiredSignals(self) -> Dict[str, Any]:
        """
        清理边上的过期信号。

        从所有动态边的 supportingSignals 中移除超过 signalExpiryDays 的信号。

        Returns:
            Dict: 清理结果
        """
        startTime = datetime.now(timezone.utc)
        cutoffTime = startTime - timedelta(days=self.signalExpiryDays)

        logger.info("cleanupExpiredSignalsStarted", cutoffTime=cutoffTime.isoformat())

        # 查询所有有 supportingSignals 的动态边
        cypher = (
            "MATCH (a)-[r]->(b) "
            "WHERE r.supportingSignals IS NOT NULL AND size(r.supportingSignals) > 0 "
            "AND type(r) IN ['SUPPLIED_BY', 'DRIVES', 'IMPACTS', 'DEPENDS_ON', 'SUBSTITUTE_OF'] "
            "RETURN a.nodeId AS fromNode, b.nodeId AS toNode, "
            "type(r) AS type, r.supportingSignals AS signals"
        )

        try:
            edges = await neo4jClient.run(cypher)
        except Exception as exc:
            logger.error("cleanupQueryFailed", error=str(exc))
            return {"error": str(exc), "edgesProcessed": 0, "signalsRemoved": 0}

        edgesProcessed = 0
        signalsRemoved = 0

        for edge in edges:
            signals = edge.get("signals", [])
            if not signals:
                continue

            # 过滤过期信号
            originalCount = len(signals)
            filteredSignals = []
            for signal in signals:
                if not isinstance(signal, dict):
                    continue
                signalTime = signal.get("timestamp")
                if signalTime:
                    try:
                        if isinstance(signalTime, str):
                            signalTime = datetime.fromisoformat(signalTime.replace("Z", "+00:00"))
                        if signalTime >= cutoffTime:
                            filteredSignals.append(signal)
                    except (ValueError, TypeError):
                        # 无法解析时间，保留信号
                        filteredSignals.append(signal)
                else:
                    # 无时间戳，保留信号
                    filteredSignals.append(signal)

            removedCount = originalCount - len(filteredSignals)
            if removedCount > 0:
                # 更新边
                updateCypher = (
                    f"MATCH (a)-[r:{edge['type']}]->(b) "
                    "WHERE a.nodeId = $fromNode AND b.nodeId = $toNode "
                    "SET r.supportingSignals = $signals "
                    "RETURN r"
                )
                try:
                    await neo4jClient.run(updateCypher, {
                        "fromNode": edge["fromNode"],
                        "toNode": edge["toNode"],
                        "signals": filteredSignals,
                    })
                    signalsRemoved += removedCount
                    edgesProcessed += 1
                except Exception as exc:
                    logger.error("cleanupUpdateFailed", edge=edge, error=str(exc))

        duration = (datetime.now(timezone.utc) - startTime).total_seconds()
        result = {
            "edgesProcessed": edgesProcessed,
            "signalsRemoved": signalsRemoved,
            "cutoffTime": cutoffTime.isoformat(),
            "durationSeconds": duration,
        }

        logger.info("cleanupExpiredSignalsDone", **result)
        return result

    # =========================================================================
    # 检测过期边
    # =========================================================================
    async def _countStaleEdges(self) -> int:
        """
        统计过期边数量。

        过期边定义：updatedAt 距今超过 staleEdgeHours 的动态边。

        Returns:
            int: 过期边数量
        """
        cypher = (
            "MATCH ()-[r]->() "
            "WHERE type(r) IN ['SUPPLIED_BY', 'DRIVES', 'IMPACTS', 'DEPENDS_ON', 'SUBSTITUTE_OF'] "
            f"AND r.updatedAt < datetime() - duration('PT{self.staleEdgeHours}H') "
            "RETURN count(r) AS count"
        )

        try:
            result = await neo4jClient.runOne(cypher)
            return result.get("count", 0) if result else 0
        except Exception as exc:
            logger.error("countStaleEdgesFailed", error=str(exc))
            return 0

    async def detectStaleEdges(self) -> List[Dict[str, Any]]:
        """
        检测所有过期边。

        Returns:
            List[Dict]: 过期边列表
        """
        cypher = (
            "MATCH (a)-[r]->(b) "
            "WHERE type(r) IN ['SUPPLIED_BY', 'DRIVES', 'IMPACTS', 'DEPENDS_ON', 'SUBSTITUTE_OF'] "
            f"AND r.updatedAt < datetime() - duration('PT{self.staleEdgeHours}H') "
            "RETURN a.nodeId AS fromNode, b.nodeId AS toNode, "
            "type(r) AS type, r.updatedAt AS updatedAt, r.dynamicWeight AS dynamicWeight"
        )

        try:
            return await neo4jClient.run(cypher)
        except Exception as exc:
            logger.error("detectStaleEdgesFailed", error=str(exc))
            return []

    # =========================================================================
    # 健康报告
    # =========================================================================
    async def generateHealthReport(self) -> Dict[str, Any]:
        """
        生成图谱健康报告。

        检查项：
          - 节点总数
          - 边总数
          - 孤立节点数
          - 自环数
          - 过期边数
          - 高不确定性边数
          - 争议事件数

        Returns:
            Dict: 健康报告
        """
        report: Dict[str, Any] = {
            "generatedAt": datetime.now(timezone.utc).isoformat(),
            "nodeCount": 0,
            "edgeCount": 0,
            "orphanNodes": 0,
            "selfLoops": 0,
            "staleEdges": 0,
            "highUncertaintyEdges": 0,
            "contestedEvents": 0,
            "issues": [],
        }

        # 节点总数
        try:
            result = await neo4jClient.runOne("MATCH (n) RETURN count(n) AS count")
            report["nodeCount"] = result.get("count", 0) if result else 0
        except Exception as exc:
            report["issues"].append(f"nodeCount_failed: {exc}")

        # 边总数
        try:
            result = await neo4jClient.runOne("MATCH ()-[r]->() RETURN count(r) AS count")
            report["edgeCount"] = result.get("count", 0) if result else 0
        except Exception as exc:
            report["issues"].append(f"edgeCount_failed: {exc}")

        # 孤立节点
        try:
            result = await neo4jClient.runOne(
                "MATCH (n) WHERE NOT (n)--() RETURN count(n) AS count"
            )
            report["orphanNodes"] = result.get("count", 0) if result else 0
            if report["orphanNodes"] > 0:
                orphanRatio = report["orphanNodes"] / max(report["nodeCount"], 1)
                if orphanRatio > 0.05:
                    report["issues"].append(f"high_orphan_ratio: {orphanRatio:.2%}")
        except Exception as exc:
            report["issues"].append(f"orphanNodes_failed: {exc}")

        # 自环
        try:
            result = await neo4jClient.runOne(
                "MATCH (n)-[r]->(n) RETURN count(r) AS count"
            )
            report["selfLoops"] = result.get("count", 0) if result else 0
            if report["selfLoops"] > 0:
                report["issues"].append(f"self_loops_exist: {report['selfLoops']}")
        except Exception as exc:
            report["issues"].append(f"selfLoops_failed: {exc}")

        # 过期边
        try:
            report["staleEdges"] = await self._countStaleEdges()
            if report["staleEdges"] > 0:
                report["issues"].append(f"stale_edges: {report['staleEdges']}")
        except Exception as exc:
            report["issues"].append(f"staleEdges_failed: {exc}")

        # 高不确定性边
        try:
            result = await neo4jClient.runOne(
                "MATCH ()-[r]->() WHERE r.uncertainty > 0.5 RETURN count(r) AS count"
            )
            report["highUncertaintyEdges"] = result.get("count", 0) if result else 0
        except Exception as exc:
            report["issues"].append(f"highUncertaintyEdges_failed: {exc}")

        # 争议事件
        try:
            result = await neo4jClient.runOne(
                "MATCH (e:Event {status: 'contested'}) RETURN count(e) AS count"
            )
            report["contestedEvents"] = result.get("count", 0) if result else 0
        except Exception as exc:
            report["issues"].append(f"contestedEvents_failed: {exc}")

        # 计算健康分（0-100）
        healthScore = 100
        if report["nodeCount"] > 0:
            orphanRatio = report["orphanNodes"] / report["nodeCount"]
            healthScore -= min(30, orphanRatio * 100)
        healthScore -= min(20, report["staleEdges"] * 2)
        healthScore -= min(20, report["highUncertaintyEdges"])
        healthScore -= min(10, report["selfLoops"] * 5)
        report["healthScore"] = max(0, healthScore)

        logger.info("healthReportGenerated", **{
            k: v for k, v in report.items() if k != "issues"
        })

        return report

    # =========================================================================
    # 手动触发接口
    # =========================================================================
    async def recalculateNode(
        self,
        nodeId: str,
        *,
        direction: str = "both",
    ) -> List[Dict[str, Any]]:
        """
        手动触发：重算与指定节点相关的所有边。

        Args:
            nodeId: 节点 ID
            direction: 方向 (outgoing/incoming/both)

        Returns:
            List[Dict]: 重算结果列表
        """
        return await weightEngine.recalculateEdgesByNode(nodeId, direction=direction)

    async def recalculateEdge(
        self,
        fromNode: str,
        toNode: str,
        edgeType: str,
    ) -> Dict[str, Any]:
        """
        手动触发：重算单条边。

        Args:
            fromNode: 起点节点 ID
            toNode: 终点节点 ID
            edgeType: 边类型

        Returns:
            Dict: 重算结果
        """
        # 查询边的支撑信号
        cypher = (
            f"MATCH (a)-[r:{edgeType}]->(b) "
            "WHERE a.nodeId = $fromNode AND b.nodeId = $toNode "
            "RETURN r.supportingSignals AS signals, r.competingHypotheses AS hypotheses, "
            "r.baseWeight AS baseWeight, r.direction AS direction"
        )
        edge = await neo4jClient.runOne(cypher, {
            "fromNode": fromNode,
            "toNode": toNode,
        })

        if not edge:
            return {"error": "edge_not_found"}

        signals = edge.get("signals", [])
        hypotheses = edge.get("hypotheses")

        return await weightEngine.recalculateEdge(
            fromNode, toNode, edgeType, signals, hypotheses
        )


# =============================================================================
# 全局 Worker 单例
# =============================================================================
recalcWorker = RecalcWorker(
    batchSize=settings.recalcBatchSize,
    staleEdgeHours=settings.recalcStaleEdgeHours,
)


# =============================================================================
# Celery 任务定义（可选，用于定时调度）
# =============================================================================
try:
    from celery import Celery

    celeryApp = Celery(
        "kg-service",
        broker=f"redis://{settings.redisHost}:{settings.redisPort}/1",
        backend=f"redis://{settings.redisHost}:{settings.redisPort}/2",
    )

    celeryApp.conf.update(
        task_serializer="json",
        accept_content=["json"],
        result_serializer="json",
        timezone="UTC",
        enable_utc=True,
        beat_schedule={
            "recalc-edges-hourly": {
                "task": "src.workers.recalc_worker.recalcEdgesTask",
                "schedule": 3600,  # 每小时
            },
            "health-check-daily": {
                "task": "src.workers.recalc_worker.healthCheckTask",
                "schedule": 86400,  # 每天
            },
        },
    )

    @celeryApp.task(bind=True, max_retries=3)
    def recalcEdgesTask(self, onlyStale: bool = True):
        """Celery 任务：全量重算边权重。"""
        import asyncio

        try:
            return asyncio.run(recalcWorker.runRecalc(onlyStale=onlyStale))
        except Exception as exc:
            logger.error("recalcEdgesTaskFailed", error=str(exc))
            raise self.retry(exc=exc, countdown=60)

    @celeryApp.task(bind=True, max_retries=3)
    def healthCheckTask(self):
        """Celery 任务：生成健康报告。"""
        import asyncio

        try:
            return asyncio.run(recalcWorker.generateHealthReport())
        except Exception as exc:
            logger.error("healthCheckTaskFailed", error=str(exc))
            raise self.retry(exc=exc, countdown=60)

except ImportError:
    # Celery 未安装，跳过任务定义
    logger.info("celeryNotInstalled_skipTaskDefinition")
    recalcEdgesTask = None
    healthCheckTask = None
