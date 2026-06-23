"""
图谱反馈通道（→ KG）

根据传导路径历史准确率，校准 KG 中各边的 baseWeight，让准确率高的传导路径获得更高权重。

权重调整规则：
    - 路径准确率 > 0.7 且样本 ≥ 3：权重提升（+0.02 ~ +0.05）
    - 路径准确率 0.5-0.7 且样本 ≥ 3：不变
    - 路径准确率 < 0.5 且样本 ≥ 3：权重降低（-0.05 ~ -0.10）
    - 样本 < 3：不调整

数据流：
    1. 从 predictions 表获取已验证预测（含 pathId）
    2. 按传导路径聚合准确率
    3. 计算权重调整
    4. 调用 KG API 更新边权重
    5. 记录到 feedback_records 表
"""

import json
import os
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from urllib import error, request

from feedback.db import getFeedbackDb

import structlog

logger = structlog.get_logger(__name__)


# =============================================================================
# 常量
# =============================================================================

# 最小样本量（低于此值不调整权重）
MIN_SAMPLE_SIZE = 3

# 准确率阈值
HIGH_ACCURACY_THRESHOLD = 0.7
LOW_ACCURACY_THRESHOLD = 0.5

# 权重调整范围
MAX_INCREASE = 0.05
MAX_DECREASE = 0.10
MIN_BASE_WEIGHT = 0.1
MAX_BASE_WEIGHT = 1.0

# 调整系数
INCREASE_FACTOR = 0.2
DECREASE_FACTOR = 0.2

# KG API 配置
DEFAULT_KG_API_BASE = os.environ.get("KG_API_BASE", "http://localhost:8001/api/v1")
KG_EDGES_PATH = "/edges/{edgeId}"
KG_API_TIMEOUT = 10  # 秒

# 反馈类型
FEEDBACK_TYPE = "graph"
TARGET_SYSTEM = "kg"
ACTION_EDGE_CALIBRATE = "edge_calibrate"


# =============================================================================
# 数据类
# =============================================================================

@dataclass
class PathStat:
    """传导路径准确率统计项。"""

    pathId: str
    edgeIds: List[str] = field(default_factory=list)
    total: int = 0
    verified: int = 0
    falsified: int = 0
    accuracy: float = 0.0
    avgConfidence: float = 0.0
    avgAccuracyScore: float = 0.0

    def toDict(self) -> Dict[str, Any]:
        """转换为字典。"""
        return {
            "pathId": self.pathId,
            "edgeIds": self.edgeIds,
            "total": self.total,
            "verified": self.verified,
            "falsified": self.falsified,
            "accuracy": self.accuracy,
            "avgConfidence": self.avgConfidence,
            "avgAccuracyScore": self.avgAccuracyScore,
        }


@dataclass
class EdgeCalibration:
    """边校准动作。"""

    feedbackId: str
    pathId: str
    edgeId: str
    beforeValue: float
    afterValue: float
    adjustment: float
    reason: str
    sampleSize: int
    accuracy: float
    appliedAt: str = ""
    skipped: bool = False  # 是否跳过（样本不足或准确率在中间区间）

    def toDict(self) -> Dict[str, Any]:
        """转换为字典。"""
        return {
            "feedbackId": self.feedbackId,
            "pathId": self.pathId,
            "edgeId": self.edgeId,
            "beforeValue": self.beforeValue,
            "afterValue": self.afterValue,
            "adjustment": self.adjustment,
            "reason": self.reason,
            "sampleSize": self.sampleSize,
            "accuracy": self.accuracy,
            "appliedAt": self.appliedAt,
            "skipped": self.skipped,
        }


@dataclass
class GraphFeedbackResult:
    """图谱反馈结果。"""

    totalPaths: int = 0
    totalEdges: int = 0
    adjustedEdges: int = 0
    skippedEdges: int = 0
    calibrations: List[EdgeCalibration] = field(default_factory=list)

    def toDict(self) -> Dict[str, Any]:
        """转换为字典。"""
        return {
            "totalPaths": self.totalPaths,
            "totalEdges": self.totalEdges,
            "adjustedEdges": self.adjustedEdges,
            "skippedEdges": self.skippedEdges,
            "calibrations": [c.toDict() for c in self.calibrations],
        }


# =============================================================================
# 核心类
# =============================================================================

class GraphFeedbackChannel:
    """图谱反馈通道。

    根据传导路径历史准确率，校准 KG 中各边的 baseWeight。

    Attributes:
        dbPath: 数据库路径
        kgApiBase: KG API 基础 URL
        dryRun: 干跑模式（不实际调用 KG API，不写入 feedback_records）
    """

    def __init__(
        self,
        dbPath: Optional[str] = None,
        kgApiBase: Optional[str] = None,
        dryRun: bool = False,
    ) -> None:
        """初始化图谱反馈通道。

        Args:
            dbPath: 数据库路径（默认使用 feedback.db.DEFAULT_FEEDBACK_DB_PATH）
            kgApiBase: KG API 基础 URL（默认使用 DEFAULT_KG_API_BASE）
            dryRun: 干跑模式
        """
        self.dbPath = dbPath
        self.kgApiBase = kgApiBase or DEFAULT_KG_API_BASE
        self.dryRun = dryRun

    # =========================================================================
    # 公开方法
    # =========================================================================

    def applyFeedback(self) -> GraphFeedbackResult:
        """应用图谱反馈（主入口）。

        流程：
            1. 聚合传导路径准确率
            2. 对每条路径计算权重调整
            3. 对路径上的每条边调用 KG API 更新权重
            4. 记录到 feedback_records 表

        Returns:
            GraphFeedbackResult: 反馈结果
        """
        logger.info("graph_feedback_started", dryRun=self.dryRun)

        # 1. 聚合传导路径准确率
        pathStats = self.aggregateAccuracyByPath()
        logger.info(
            "graph_feedback_aggregated",
            totalPaths=len(pathStats),
        )

        result = GraphFeedbackResult(totalPaths=len(pathStats))

        # 2. 对每条路径计算权重调整并应用到边
        allEdgeIds = set()
        for pathId, stat in pathStats.items():
            allEdgeIds.update(stat.edgeIds)

        result.totalEdges = len(allEdgeIds)

        for pathId, stat in pathStats.items():
            for edgeId in stat.edgeIds:
                calibration = self._processEdge(pathId, edgeId, stat)
                result.calibrations.append(calibration)

                if calibration.skipped:
                    result.skippedEdges += 1
                else:
                    result.adjustedEdges += 1

        logger.info(
            "graph_feedback_completed",
            totalPaths=result.totalPaths,
            totalEdges=result.totalEdges,
            adjustedEdges=result.adjustedEdges,
            skippedEdges=result.skippedEdges,
            dryRun=self.dryRun,
        )

        return result

    def aggregateAccuracyByPath(self) -> Dict[str, PathStat]:
        """按传导路径聚合已验证预测的准确率。

        Returns:
            Dict[str, PathStat]: 路径ID → 统计项
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            # 查询所有已验证/已证伪的预测（含 pathId）
            cursor = conn.execute(
                """
                SELECT pathId, status, accuracyScore, confidence, actualOutcome
                FROM predictions
                WHERE status IN ('verified', 'falsified')
                  AND pathId IS NOT NULL
                  AND pathId != ''
                """
            )

            stats: Dict[str, PathStat] = {}
            for row in cursor:
                pathId = row["pathId"]
                status = row["status"]
                accuracyScore = row["accuracyScore"] or 0.0
                confidence = row["confidence"] or 0.0

                if pathId not in stats:
                    stats[pathId] = PathStat(pathId=pathId)

                stat = stats[pathId]
                stat.total += 1
                if status == "verified":
                    stat.verified += 1
                else:
                    stat.falsified += 1

                stat.avgConfidence += confidence
                stat.avgAccuracyScore += accuracyScore

                # 从 actualOutcome 提取 edgeIds
                actualOutcome = row["actualOutcome"]
                if actualOutcome:
                    try:
                        outcome = json.loads(actualOutcome)
                        edgeIds = outcome.get("edgeIds", [])
                        for edgeId in edgeIds:
                            if edgeId not in stat.edgeIds:
                                stat.edgeIds.append(edgeId)
                    except (json.JSONDecodeError, TypeError):
                        pass

            # 计算平均值
            for stat in stats.values():
                if stat.total > 0:
                    stat.accuracy = stat.verified / stat.total
                    stat.avgConfidence /= stat.total
                    stat.avgAccuracyScore /= stat.total

            return stats
        finally:
            conn.close()

    def getEdgeBaseWeight(self, edgeId: str) -> Optional[float]:
        """获取边当前的 baseWeight。

        优先从 KG API 获取，如果 API 不可用则从本地缓存读取。

        Args:
            edgeId: 边 ID

        Returns:
            Optional[float]: baseWeight（0-1），如果边不存在返回 None
        """
        if self.dryRun:
            # 干跑模式：从本地缓存读取
            return self._getCachedWeight(edgeId)

        try:
            url = self.kgApiBase + KG_EDGES_PATH.format(edgeId=edgeId)
            req = request.Request(url, method="GET")
            with request.urlopen(req, timeout=KG_API_TIMEOUT) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return float(data.get("baseWeight", 0.5))
        except (error.URLError, error.HTTPError, json.JSONDecodeError, KeyError) as e:
            logger.warning(
                "edge_weight_fetch_failed",
                edgeId=edgeId,
                error=str(e),
            )
            # API 不可用时从本地缓存读取
            return self._getCachedWeight(edgeId)

    def updateEdgeBaseWeight(
        self,
        edgeId: str,
        newWeight: float,
        metadata: Dict[str, Any],
    ) -> bool:
        """更新边的 baseWeight。

        Args:
            edgeId: 边 ID
            newWeight: 新的 baseWeight（0-1）
            metadata: 元数据（reason, sampleSize, previousValue, newValue, adjustedAt）

        Returns:
            bool: 是否成功更新
        """
        if self.dryRun:
            logger.info(
                "edge_weight_update_skipped",
                edgeId=edgeId,
                newWeight=newWeight,
                dryRun=True,
            )
            return True

        try:
            url = self.kgApiBase + KG_EDGES_PATH.format(edgeId=edgeId)
            payload = json.dumps({"baseWeight": newWeight}).encode("utf-8")
            req = request.Request(
                url,
                data=payload,
                method="PATCH",
                headers={"Content-Type": "application/json"},
            )
            with request.urlopen(req, timeout=KG_API_TIMEOUT) as resp:
                resp.read()
                logger.info(
                    "edge_weight_updated",
                    edgeId=edgeId,
                    newWeight=newWeight,
                )
                return True
        except (error.URLError, error.HTTPError, json.JSONDecodeError) as e:
            logger.error(
                "edge_weight_update_failed",
                edgeId=edgeId,
                error=str(e),
            )
            return False

    def calculateAdjustment(self, accuracy: float, sampleSize: int) -> float:
        """计算权重调整值。

        规则：
            - 准确率 > 0.7 且样本 ≥ 3：权重提升（+0.02 ~ +0.05）
            - 准确率 0.5-0.7 且样本 ≥ 3：不变（0）
            - 准确率 < 0.5 且样本 ≥ 3：权重降低（-0.05 ~ -0.10）
            - 样本 < 3：不变（0）

        Args:
            accuracy: 准确率（0-1）
            sampleSize: 样本量

        Returns:
            float: 调整值（正=提升，负=降低，0=不变）
        """
        if sampleSize < MIN_SAMPLE_SIZE:
            return 0.0

        if accuracy > HIGH_ACCURACY_THRESHOLD:
            # 准确率 > 0.7：权重提升（最多 +0.05）
            adjustment = min(
                MAX_INCREASE,
                (accuracy - HIGH_ACCURACY_THRESHOLD) * INCREASE_FACTOR,
            )
            return round(adjustment, 4)

        if accuracy < LOW_ACCURACY_THRESHOLD:
            # 准确率 < 0.5：权重降低（最多 -0.10）
            adjustment = max(
                -MAX_DECREASE,
                (LOW_ACCURACY_THRESHOLD - accuracy) * -DECREASE_FACTOR,
            )
            return round(adjustment, 4)

        # 准确率 0.5-0.7：维持不变
        return 0.0

    def getFeedbackRecords(
        self,
        edgeId: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        """获取反馈记录。

        Args:
            edgeId: 边 ID（可选，不指定则返回所有）
            limit: 返回条数上限

        Returns:
            List[Dict[str, Any]]: 反馈记录列表
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            if edgeId:
                cursor = conn.execute(
                    """
                    SELECT * FROM feedback_records
                    WHERE feedbackType = ? AND targetId = ?
                    ORDER BY appliedAt DESC
                    LIMIT ?
                    """,
                    (FEEDBACK_TYPE, edgeId, limit),
                )
            else:
                cursor = conn.execute(
                    """
                    SELECT * FROM feedback_records
                    WHERE feedbackType = ?
                    ORDER BY appliedAt DESC
                    LIMIT ?
                    """,
                    (FEEDBACK_TYPE, limit),
                )
            return [dict(row) for row in cursor.fetchall()]
        finally:
            conn.close()

    # =========================================================================
    # 内部方法
    # =========================================================================

    def _processEdge(
        self,
        pathId: str,
        edgeId: str,
        stat: PathStat,
    ) -> EdgeCalibration:
        """处理单条边的校准。

        Args:
            pathId: 路径 ID
            edgeId: 边 ID
            stat: 路径统计项

        Returns:
            EdgeCalibration: 边校准动作
        """
        feedbackId = f"fb_{uuid.uuid4().hex[:12]}"
        nowIso = datetime.now(timezone.utc).isoformat()

        # 样本量不足，跳过
        if stat.total < MIN_SAMPLE_SIZE:
            return EdgeCalibration(
                feedbackId=feedbackId,
                pathId=pathId,
                edgeId=edgeId,
                beforeValue=0.0,
                afterValue=0.0,
                adjustment=0.0,
                reason=f"样本量不足（{stat.total} < {MIN_SAMPLE_SIZE}）",
                sampleSize=stat.total,
                accuracy=stat.accuracy,
                appliedAt=nowIso,
                skipped=True,
            )

        # 计算权重调整
        adjustment = self.calculateAdjustment(stat.accuracy, stat.total)

        # 获取当前权重
        currentWeight = self.getEdgeBaseWeight(edgeId)
        if currentWeight is None:
            currentWeight = 0.5  # 默认权重

        # 准确率在中间区间，不调整
        if adjustment == 0.0:
            return EdgeCalibration(
                feedbackId=feedbackId,
                pathId=pathId,
                edgeId=edgeId,
                beforeValue=currentWeight,
                afterValue=currentWeight,
                adjustment=0.0,
                reason=f"准确率 {stat.accuracy:.2f} 在中间区间（0.5-0.7），不调整",
                sampleSize=stat.total,
                accuracy=stat.accuracy,
                appliedAt=nowIso,
                skipped=True,
            )

        # 计算新权重
        newWeight = max(
            MIN_BASE_WEIGHT,
            min(MAX_BASE_WEIGHT, currentWeight + adjustment),
        )
        newWeight = round(newWeight, 4)

        # 如果调整后与调整前相同（已到边界），跳过
        if newWeight == currentWeight:
            return EdgeCalibration(
                feedbackId=feedbackId,
                pathId=pathId,
                edgeId=edgeId,
                beforeValue=currentWeight,
                afterValue=currentWeight,
                adjustment=0.0,
                reason=f"权重已达边界（{currentWeight}），无需调整",
                sampleSize=stat.total,
                accuracy=stat.accuracy,
                appliedAt=nowIso,
                skipped=True,
            )

        # 调用 KG API 更新权重
        reason = f"路径 {pathId} 历史准确率 {stat.accuracy:.2f}（样本 {stat.total}）"
        metadata = {
            "reason": reason,
            "sampleSize": stat.total,
            "previousValue": currentWeight,
            "newValue": newWeight,
            "adjustedAt": nowIso,
            "pathId": pathId,
        }

        success = self.updateEdgeBaseWeight(edgeId, newWeight, metadata)

        calibration = EdgeCalibration(
            feedbackId=feedbackId,
            pathId=pathId,
            edgeId=edgeId,
            beforeValue=currentWeight,
            afterValue=newWeight if success else currentWeight,
            adjustment=adjustment if success else 0.0,
            reason=reason,
            sampleSize=stat.total,
            accuracy=stat.accuracy,
            appliedAt=nowIso,
            skipped=not success,
        )

        # 记录到 feedback_records 表
        if success and not self.dryRun:
            self._recordFeedback(calibration)
        elif success and self.dryRun:
            logger.info(
                "feedback_record_skipped",
                feedbackId=feedbackId,
                edgeId=edgeId,
                dryRun=True,
            )

        return calibration

    def _recordFeedback(self, calibration: EdgeCalibration) -> None:
        """记录反馈到 feedback_records 表。

        Args:
            calibration: 边校准动作
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            conn.execute(
                """
                INSERT INTO feedback_records
                    (feedbackId, predictionId, feedbackType, targetSystem, targetId,
                     action, beforeValue, afterValue, reason, accuracyScore, appliedAt, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    calibration.feedbackId,
                    None,  # 图谱反馈不关联单个预测
                    FEEDBACK_TYPE,
                    TARGET_SYSTEM,
                    calibration.edgeId,
                    ACTION_EDGE_CALIBRATE,
                    calibration.beforeValue,
                    calibration.afterValue,
                    calibration.reason,
                    calibration.accuracy,
                    calibration.appliedAt,
                    "applied",
                ),
            )
            conn.commit()
        except sqlite3.Error as e:
            logger.error("feedback_record_failed", error=str(e))
        finally:
            conn.close()

    def _getCachedWeight(self, edgeId: str) -> Optional[float]:
        """从 feedback_records 表获取边最近一次的 baseWeight。

        Args:
            edgeId: 边 ID

        Returns:
            Optional[float]: 缓存的 baseWeight，如果没有返回 0.5（默认值）
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            cursor = conn.execute(
                """
                SELECT afterValue FROM feedback_records
                WHERE feedbackType = ? AND targetId = ?
                ORDER BY appliedAt DESC LIMIT 1
                """,
                (FEEDBACK_TYPE, edgeId),
            )
            row = cursor.fetchone()
            if row:
                return float(row["afterValue"])
            return 0.5  # 默认权重
        except sqlite3.Error:
            return 0.5
        finally:
            conn.close()


# =============================================================================
# 模块级便捷函数
# =============================================================================

def applyGraphFeedback(
    dbPath: Optional[str] = None,
    kgApiBase: Optional[str] = None,
    dryRun: bool = False,
) -> GraphFeedbackResult:
    """应用图谱反馈（模块级便捷函数）。

    Args:
        dbPath: 数据库路径
        kgApiBase: KG API 基础 URL
        dryRun: 干跑模式

    Returns:
        GraphFeedbackResult: 反馈结果
    """
    channel = GraphFeedbackChannel(
        dbPath=dbPath,
        kgApiBase=kgApiBase,
        dryRun=dryRun,
    )
    return channel.applyFeedback()


def aggregateAccuracyByPath(
    dbPath: Optional[str] = None,
) -> Dict[str, PathStat]:
    """按传导路径聚合准确率（模块级便捷函数）。

    Args:
        dbPath: 数据库路径

    Returns:
        Dict[str, PathStat]: 路径ID → 统计项
    """
    channel = GraphFeedbackChannel(dbPath=dbPath)
    return channel.aggregateAccuracyByPath()


def calculateGraphAdjustment(accuracy: float, sampleSize: int) -> float:
    """计算图谱权重调整值（模块级便捷函数）。

    Args:
        accuracy: 准确率（0-1）
        sampleSize: 样本量

    Returns:
        float: 调整值
    """
    channel = GraphFeedbackChannel()
    return channel.calculateAdjustment(accuracy, sampleSize)
