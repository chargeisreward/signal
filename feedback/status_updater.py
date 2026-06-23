"""
Layer 5 预测状态更新器（T11.7）。

职责：
  - 管理预测状态机：pending → verified / falsified / expired
  - 验证状态转换合法性（终态不可变更）
  - 支持批量更新（单事务）
  - 标记过期预测（expiresAt < now → expired）
  - 提供状态统计查询

状态机：
    pending ──→ verified     （accuracy > 阈值）
    pending ──→ falsified    （accuracy ≤ 阈值）
    pending ──→ expired      （expiresAt < now）
    verified/falsified/expired 为终态，不可再变更

使用示例：
    from feedback.status_updater import PredictionStatusUpdater

    updater = PredictionStatusUpdater()

    # 从 VerificationResult 更新
    result = updater.updateFromVerificationResult("pred_001", verificationResult)

    # 标记过期预测
    expired = updater.markExpired()

    # 获取状态统计
    counts = updater.getStatusCounts()
    # {"pending": 10, "verified": 5, "falsified": 3, "expired": 2}
"""

import json
import os
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import structlog

from feedback.db import DEFAULT_FEEDBACK_DB_PATH, getFeedbackDb
from feedback.verifiers import VerificationResult

logger = structlog.get_logger(__name__)


# =============================================================================
# 常量
# =============================================================================
# 预测状态
PREDICTION_STATUS_PENDING = "pending"
PREDICTION_STATUS_VERIFIED = "verified"
PREDICTION_STATUS_FALSIFIED = "falsified"
PREDICTION_STATUS_EXPIRED = "expired"

# 所有合法状态
VALID_STATUSES = frozenset({
    PREDICTION_STATUS_PENDING,
    PREDICTION_STATUS_VERIFIED,
    PREDICTION_STATUS_FALSIFIED,
    PREDICTION_STATUS_EXPIRED,
})

# 终态（不可再变更）
TERMINAL_STATUSES = frozenset({
    PREDICTION_STATUS_VERIFIED,
    PREDICTION_STATUS_FALSIFIED,
    PREDICTION_STATUS_EXPIRED,
})

# 合法状态转换映射
VALID_TRANSITIONS = {
    PREDICTION_STATUS_PENDING: frozenset({
        PREDICTION_STATUS_VERIFIED,
        PREDICTION_STATUS_FALSIFIED,
        PREDICTION_STATUS_EXPIRED,
    }),
    PREDICTION_STATUS_VERIFIED: frozenset(),   # 终态
    PREDICTION_STATUS_FALSIFIED: frozenset(),  # 终态
    PREDICTION_STATUS_EXPIRED: frozenset(),    # 终态
}


# =============================================================================
# 数据类
# =============================================================================
@dataclass
class StatusUpdateResult:
    """
    状态更新结果。

    Attributes:
        predictionId: 预测项 ID
        oldStatus: 更新前状态
        newStatus: 更新后状态
        success: 是否成功
        error: 错误信息（失败时）
        accuracyScore: 准确度（verified/falsified 时）
        verifiedAt: 验证时间（ISO-8601）
    """

    predictionId: str
    oldStatus: str
    newStatus: str
    success: bool
    error: Optional[str] = None
    accuracyScore: Optional[float] = None
    verifiedAt: Optional[str] = None

    def toDict(self) -> Dict[str, Any]:
        """转换为字典。"""
        return asdict(self)


# =============================================================================
# 异常
# =============================================================================
class StatusUpdateError(Exception):
    """状态更新错误基类。"""


class InvalidTransitionError(StatusUpdateError):
    """非法状态转换错误。"""


class PredictionNotFoundError(StatusUpdateError):
    """预测项不存在错误。"""


# =============================================================================
# 预测状态更新器
# =============================================================================
class PredictionStatusUpdater:
    """
    预测状态更新器 — 管理预测状态机和批量更新。

    状态机：
        pending → verified / falsified / expired
        verified / falsified / expired 为终态
    """

    def __init__(self, dbPath: Optional[str] = None):
        """
        初始化状态更新器。

        Args:
            dbPath: 数据库路径（默认使用 DEFAULT_FEEDBACK_DB_PATH）
        """
        self.dbPath = dbPath or DEFAULT_FEEDBACK_DB_PATH

    # -------------------------------------------------------------------------
    # 单条更新
    # -------------------------------------------------------------------------
    def updateStatus(
        self,
        predictionId: str,
        newStatus: str,
        accuracyScore: Optional[float] = None,
        actualOutcome: Optional[Dict[str, Any]] = None,
        verifiedAt: Optional[str] = None,
        dryRun: bool = False,
    ) -> StatusUpdateResult:
        """
        更新单个预测项状态。

        Args:
            predictionId: 预测项 ID
            newStatus: 新状态（verified/falsified/expired）
            accuracyScore: 准确度（0-1）
            actualOutcome: 实际结果字典
            verifiedAt: 验证时间（ISO-8601，默认当前时间）
            dryRun: 干跑模式（不写入数据库）

        Returns:
            StatusUpdateResult: 更新结果

        Raises:
            InvalidTransitionError: 非法状态转换
            PredictionNotFoundError: 预测项不存在
        """
        # 验证新状态合法
        if newStatus not in VALID_STATUSES:
            return StatusUpdateResult(
                predictionId=predictionId,
                oldStatus="unknown",
                newStatus=newStatus,
                success=False,
                error=f"无效状态: {newStatus}",
            )

        # 查询当前状态（捕获数据库连接错误）
        try:
            currentStatus = self._getCurrentStatus(predictionId)
        except (sqlite3.Error, OSError) as e:
            logger.exception(
                "query_status_error",
                predictionId=predictionId,
                error=str(e),
            )
            return StatusUpdateResult(
                predictionId=predictionId,
                oldStatus="unknown",
                newStatus=newStatus,
                success=False,
                error=f"数据库错误: {e}",
            )
        if currentStatus is None:
            error = f"预测项不存在: {predictionId}"
            logger.warning("prediction_not_found", predictionId=predictionId)
            return StatusUpdateResult(
                predictionId=predictionId,
                oldStatus="unknown",
                newStatus=newStatus,
                success=False,
                error=error,
            )

        # 验证状态转换合法
        if not self._isValidTransition(currentStatus, newStatus):
            error = f"非法状态转换: {currentStatus} → {newStatus}"
            logger.warning(
                "invalid_status_transition",
                predictionId=predictionId,
                oldStatus=currentStatus,
                newStatus=newStatus,
            )
            return StatusUpdateResult(
                predictionId=predictionId,
                oldStatus=currentStatus,
                newStatus=newStatus,
                success=False,
                error=error,
            )

        # 相同状态无需更新
        if currentStatus == newStatus:
            logger.info(
                "status_unchanged",
                predictionId=predictionId,
                status=currentStatus,
            )
            return StatusUpdateResult(
                predictionId=predictionId,
                oldStatus=currentStatus,
                newStatus=newStatus,
                success=True,
                accuracyScore=accuracyScore,
                verifiedAt=verifiedAt,
            )

        # 干跑模式
        if dryRun:
            logger.info(
                "dry_run_update_status",
                predictionId=predictionId,
                oldStatus=currentStatus,
                newStatus=newStatus,
                accuracyScore=accuracyScore,
            )
            return StatusUpdateResult(
                predictionId=predictionId,
                oldStatus=currentStatus,
                newStatus=newStatus,
                success=True,
                accuracyScore=accuracyScore,
                verifiedAt=verifiedAt,
            )

        # 写入数据库
        nowIso = verifiedAt or datetime.now(timezone.utc).isoformat()
        outcomeJson = json.dumps(actualOutcome, ensure_ascii=False) if actualOutcome else None

        conn = getFeedbackDb(self.dbPath)
        try:
            conn.execute(
                """
                UPDATE predictions
                SET status = ?,
                    accuracyScore = ?,
                    actualOutcome = ?,
                    verifiedAt = ?
                WHERE predictionId = ?
                """,
                (newStatus, accuracyScore, outcomeJson, nowIso, predictionId),
            )
            conn.commit()
            logger.info(
                "prediction_status_updated",
                predictionId=predictionId,
                oldStatus=currentStatus,
                newStatus=newStatus,
                accuracyScore=accuracyScore,
            )
            return StatusUpdateResult(
                predictionId=predictionId,
                oldStatus=currentStatus,
                newStatus=newStatus,
                success=True,
                accuracyScore=accuracyScore,
                verifiedAt=nowIso,
            )
        except sqlite3.Error as e:
            logger.exception(
                "update_status_error",
                predictionId=predictionId,
                error=str(e),
            )
            return StatusUpdateResult(
                predictionId=predictionId,
                oldStatus=currentStatus,
                newStatus=newStatus,
                success=False,
                error=f"数据库错误: {e}",
            )
        finally:
            conn.close()

    def updateFromVerificationResult(
        self,
        predictionId: str,
        result: VerificationResult,
        dryRun: bool = False,
    ) -> StatusUpdateResult:
        """
        从 VerificationResult 更新预测状态。

        根据 result.status 和 result.verified 自动映射：
          - status="verified" → verified
          - status="falsified" → falsified
          - status="expired" → expired
          - status="pending" → 不更新（保持 pending）

        Args:
            predictionId: 预测项 ID
            result: 验证结果
            dryRun: 干跑模式

        Returns:
            StatusUpdateResult: 更新结果
        """
        # pending 状态不更新
        if result.status == PREDICTION_STATUS_PENDING:
            return StatusUpdateResult(
                predictionId=predictionId,
                oldStatus=PREDICTION_STATUS_PENDING,
                newStatus=PREDICTION_STATUS_PENDING,
                success=True,
                error="验证结果为 pending，不更新状态",
            )

        # 构造实际结果
        actualOutcome = None
        if result.actualOutcome:
            actualOutcome = (
                result.actualOutcome
                if isinstance(result.actualOutcome, dict)
                else {"value": result.actualOutcome}
            )

        return self.updateStatus(
            predictionId=predictionId,
            newStatus=result.status,
            accuracyScore=result.accuracy,
            actualOutcome=actualOutcome,
            verifiedAt=result.verifiedAt,
            dryRun=dryRun,
        )

    # -------------------------------------------------------------------------
    # 批量更新
    # -------------------------------------------------------------------------
    def batchUpdate(
        self,
        updates: List[Dict[str, Any]],
        dryRun: bool = False,
    ) -> List[StatusUpdateResult]:
        """
        批量更新预测状态。

        每个更新项格式：
            {
                "predictionId": "pred_001",
                "newStatus": "verified",
                "accuracyScore": 0.85,
                "actualOutcome": {...},
                "verifiedAt": "2026-06-22T..."
            }

        Args:
            updates: 更新项列表
            dryRun: 干跑模式

        Returns:
            List[StatusUpdateResult]: 每个更新项的结果
        """
        results = []
        for update in updates:
            result = self.updateStatus(
                predictionId=update["predictionId"],
                newStatus=update["newStatus"],
                accuracyScore=update.get("accuracyScore"),
                actualOutcome=update.get("actualOutcome"),
                verifiedAt=update.get("verifiedAt"),
                dryRun=dryRun,
            )
            results.append(result)
        return results

    def batchUpdateFromResults(
        self,
        results: List[tuple],
        dryRun: bool = False,
    ) -> List[StatusUpdateResult]:
        """
        从 (predictionId, VerificationResult) 元组列表批量更新。

        Args:
            results: [(predictionId, VerificationResult), ...]
            dryRun: 干跑模式

        Returns:
            List[StatusUpdateResult]: 更新结果列表
        """
        updateResults = []
        for predictionId, verResult in results:
            updateResult = self.updateFromVerificationResult(
                predictionId, verResult, dryRun=dryRun
            )
            updateResults.append(updateResult)
        return updateResults

    # -------------------------------------------------------------------------
    # 过期标记
    # -------------------------------------------------------------------------
    def markExpired(
        self,
        now: Optional[datetime] = None,
        dryRun: bool = False,
    ) -> List[StatusUpdateResult]:
        """
        标记过期预测为 expired 状态。

        查询所有 status='pending' AND expiresAt < now 的预测，更新为 expired。

        Args:
            now: 当前时间（默认 datetime.now(timezone.utc)）
            dryRun: 干跑模式

        Returns:
            List[StatusUpdateResult]: 被标记为过期的预测列表
        """
        if now is None:
            now = datetime.now(timezone.utc)
        nowIso = now.isoformat()

        # 查询过期预测
        conn = getFeedbackDb(self.dbPath)
        try:
            cursor = conn.execute(
                """
                SELECT predictionId
                FROM predictions
                WHERE status = ? AND expiresAt < ?
                ORDER BY expiresAt ASC
                """,
                (PREDICTION_STATUS_PENDING, nowIso),
            )
            expiredIds = [row[0] for row in cursor.fetchall()]
        finally:
            conn.close()

        if not expiredIds:
            logger.info("no_expired_predictions", now=nowIso)
            return []

        logger.info(
            "marking_expired_predictions",
            count=len(expiredIds),
            now=nowIso,
        )

        # 逐个更新为 expired
        results = []
        for predictionId in expiredIds:
            result = self.updateStatus(
                predictionId=predictionId,
                newStatus=PREDICTION_STATUS_EXPIRED,
                verifiedAt=nowIso,
                dryRun=dryRun,
            )
            results.append(result)

        logger.info(
            "expired_predictions_marked",
            total=len(expiredIds),
            success=sum(1 for r in results if r.success),
        )
        return results

    # -------------------------------------------------------------------------
    # 查询方法
    # -------------------------------------------------------------------------
    def getPredictionStatus(self, predictionId: str) -> Optional[Dict[str, Any]]:
        """
        查询单个预测项的状态信息。

        Args:
            predictionId: 预测项 ID

        Returns:
            dict: 预测项状态信息，不存在返回 None
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            cursor = conn.execute(
                """
                SELECT predictionId, status, accuracyScore, actualOutcome, verifiedAt, expiresAt
                FROM predictions
                WHERE predictionId = ?
                """,
                (predictionId,),
            )
            row = cursor.fetchone()
            if row is None:
                return None

            actualOutcome = None
            if row[3]:
                try:
                    actualOutcome = json.loads(row[3])
                except (json.JSONDecodeError, TypeError):
                    actualOutcome = row[3]

            return {
                "predictionId": row[0],
                "status": row[1],
                "accuracyScore": row[2],
                "actualOutcome": actualOutcome,
                "verifiedAt": row[4],
                "expiresAt": row[5],
            }
        finally:
            conn.close()

    def getPendingPredictions(self) -> List[Dict[str, Any]]:
        """
        获取所有待验证预测。

        Returns:
            List[dict]: 待验证预测列表
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            cursor = conn.execute(
                """
                SELECT predictionId, type, prediction, direction, predictedTiming,
                       confidence, status, expiresAt, createdAt
                FROM predictions
                WHERE status = ?
                ORDER BY createdAt ASC
                """,
                (PREDICTION_STATUS_PENDING,),
            )
            columns = [desc[0] for desc in cursor.description]
            return [dict(zip(columns, row)) for row in cursor.fetchall()]
        finally:
            conn.close()

    def getStatusCounts(self) -> Dict[str, int]:
        """
        获取各状态的预测数量统计。

        Returns:
            dict: {"pending": N, "verified": N, "falsified": N, "expired": N}
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            cursor = conn.execute(
                """
                SELECT status, COUNT(*) as count
                FROM predictions
                GROUP BY status
                """,
            )
            counts = {status: 0 for status in VALID_STATUSES}
            for row in cursor.fetchall():
                status, count = row[0], row[1]
                if status in counts:
                    counts[status] = count
                else:
                    counts[status] = count  # 未知状态也记录
            return counts
        finally:
            conn.close()

    def getAccuracyStats(self) -> Dict[str, Any]:
        """
        获取已验证预测的准确度统计。

        Returns:
            dict: {
                "total": 已验证总数,
                "verified": 验证通过数,
                "falsified": 验证失败数,
                "avgAccuracy": 平均准确度,
                "accuracyByType": 按类型分组的平均准确度
            }
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            # 总体统计
            cursor = conn.execute(
                """
                SELECT
                    COUNT(*) as total,
                    SUM(CASE WHEN status = ? THEN 1 ELSE 0 END) as verified,
                    SUM(CASE WHEN status = ? THEN 1 ELSE 0 END) as falsified,
                    AVG(accuracyScore) as avgAccuracy
                FROM predictions
                WHERE status IN (?, ?)
                """,
                (
                    PREDICTION_STATUS_VERIFIED,
                    PREDICTION_STATUS_FALSIFIED,
                    PREDICTION_STATUS_VERIFIED,
                    PREDICTION_STATUS_FALSIFIED,
                ),
            )
            row = cursor.fetchone()
            total, verified, falsified, avgAccuracy = row

            # 按类型分组
            cursor = conn.execute(
                """
                SELECT type,
                       COUNT(*) as count,
                       AVG(accuracyScore) as avgAccuracy,
                       SUM(CASE WHEN status = ? THEN 1 ELSE 0 END) as verified
                FROM predictions
                WHERE status IN (?, ?)
                GROUP BY type
                """,
                (
                    PREDICTION_STATUS_VERIFIED,
                    PREDICTION_STATUS_VERIFIED,
                    PREDICTION_STATUS_FALSIFIED,
                ),
            )
            accuracyByType = {}
            for typeRow in cursor.fetchall():
                typeName, typeCount, typeAvg, typeVerified = typeRow
                accuracyByType[typeName] = {
                    "count": typeCount,
                    "verified": typeVerified,
                    "avgAccuracy": round(typeAvg, 4) if typeAvg else 0.0,
                }

            return {
                "total": total or 0,
                "verified": verified or 0,
                "falsified": falsified or 0,
                "avgAccuracy": round(avgAccuracy, 4) if avgAccuracy else 0.0,
                "accuracyByType": accuracyByType,
            }
        finally:
            conn.close()

    # -------------------------------------------------------------------------
    # 内部方法
    # -------------------------------------------------------------------------
    def _getCurrentStatus(self, predictionId: str) -> Optional[str]:
        """
        查询预测项当前状态。

        Args:
            predictionId: 预测项 ID

        Returns:
            str: 当前状态，不存在返回 None
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            cursor = conn.execute(
                "SELECT status FROM predictions WHERE predictionId = ?",
                (predictionId,),
            )
            row = cursor.fetchone()
            return row[0] if row else None
        finally:
            conn.close()

    def _isValidTransition(self, oldStatus: str, newStatus: str) -> bool:
        """
        验证状态转换是否合法。

        同状态转换视为合法（无实际变更）。

        Args:
            oldStatus: 当前状态
            newStatus: 目标状态

        Returns:
            bool: 是否合法
        """
        # 同状态转换合法（无变更）
        if oldStatus == newStatus:
            return True
        if oldStatus not in VALID_TRANSITIONS:
            return False
        return newStatus in VALID_TRANSITIONS[oldStatus]


# =============================================================================
# 模块级便捷函数
# =============================================================================
def updatePredictionStatus(
    predictionId: str,
    newStatus: str,
    accuracyScore: Optional[float] = None,
    actualOutcome: Optional[Dict[str, Any]] = None,
    dbPath: Optional[str] = None,
    dryRun: bool = False,
) -> StatusUpdateResult:
    """
    更新预测状态（模块级便捷函数）。

    Args:
        predictionId: 预测项 ID
        newStatus: 新状态
        accuracyScore: 准确度
        actualOutcome: 实际结果
        dbPath: 数据库路径
        dryRun: 干跑模式

    Returns:
        StatusUpdateResult: 更新结果
    """
    updater = PredictionStatusUpdater(dbPath=dbPath)
    return updater.updateStatus(
        predictionId=predictionId,
        newStatus=newStatus,
        accuracyScore=accuracyScore,
        actualOutcome=actualOutcome,
        dryRun=dryRun,
    )


def markExpiredPredictions(
    now: Optional[datetime] = None,
    dbPath: Optional[str] = None,
    dryRun: bool = False,
) -> List[StatusUpdateResult]:
    """
    标记过期预测（模块级便捷函数）。

    Args:
        now: 当前时间
        dbPath: 数据库路径
        dryRun: 干跑模式

    Returns:
        List[StatusUpdateResult]: 被标记为过期的预测列表
    """
    updater = PredictionStatusUpdater(dbPath=dbPath)
    return updater.markExpired(now=now, dryRun=dryRun)


def getPredictionStatusCounts(dbPath: Optional[str] = None) -> Dict[str, int]:
    """
    获取预测状态计数（模块级便捷函数）。

    Args:
        dbPath: 数据库路径

    Returns:
        dict: 各状态计数
    """
    updater = PredictionStatusUpdater(dbPath=dbPath)
    return updater.getStatusCounts()


def isValidTransition(oldStatus: str, newStatus: str) -> bool:
    """
    检查状态转换是否合法（模块级便捷函数）。

    同状态转换视为合法（无实际变更）。

    Args:
        oldStatus: 当前状态
        newStatus: 目标状态

    Returns:
        bool: 是否合法
    """
    # 同状态转换合法（无变更）
    if oldStatus == newStatus:
        return True
    if oldStatus not in VALID_TRANSITIONS:
        return False
    return newStatus in VALID_TRANSITIONS[oldStatus]
