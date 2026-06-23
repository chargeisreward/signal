"""
反馈记录归档

记录反馈动作到 feedback_records 表，提供查询、统计和归档功能。

功能：
    - 记录单条/批量反馈动作
    - 按类型/系统/时间/状态查询反馈记录
    - 统计反馈执行情况
    - 归档旧记录（标记为 archived 状态）
    - 导出反馈记录为 JSON
"""

import json
import os
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from feedback.db import getFeedbackDb, dumpsJson

import structlog

logger = structlog.get_logger(__name__)


# =============================================================================
# 常量
# =============================================================================

# 反馈状态
STATUS_APPLIED = "applied"
STATUS_ROLLED_BACK = "rolled_back"
STATUS_PENDING = "pending"
STATUS_ARCHIVED = "archived"

VALID_STATUSES = {
    STATUS_APPLIED,
    STATUS_ROLLED_BACK,
    STATUS_PENDING,
    STATUS_ARCHIVED,
}

# 默认归档阈值（天）
DEFAULT_ARCHIVE_DAYS = 90

# 默认查询限制
DEFAULT_QUERY_LIMIT = 100


# =============================================================================
# 数据类
# =============================================================================

@dataclass
class FeedbackRecord:
    """反馈记录。"""

    feedbackId: str
    feedbackType: str
    targetSystem: str
    action: str
    appliedAt: str
    predictionId: str = ""
    targetId: str = ""
    beforeValue: Optional[float] = None
    afterValue: Optional[float] = None
    reason: str = ""
    accuracyScore: Optional[float] = None
    status: str = STATUS_APPLIED

    def toDict(self) -> Dict[str, Any]:
        """转换为字典。"""
        return {
            "feedbackId": self.feedbackId,
            "predictionId": self.predictionId,
            "feedbackType": self.feedbackType,
            "targetSystem": self.targetSystem,
            "targetId": self.targetId,
            "action": self.action,
            "beforeValue": self.beforeValue,
            "afterValue": self.afterValue,
            "reason": self.reason,
            "accuracyScore": self.accuracyScore,
            "appliedAt": self.appliedAt,
            "status": self.status,
        }


@dataclass
class FeedbackStats:
    """反馈统计。"""

    totalRecords: int = 0
    byType: Dict[str, int] = field(default_factory=dict)
    bySystem: Dict[str, int] = field(default_factory=dict)
    byStatus: Dict[str, int] = field(default_factory=dict)
    byAction: Dict[str, int] = field(default_factory=dict)
    dateRange: Dict[str, str] = field(default_factory=dict)

    def toDict(self) -> Dict[str, Any]:
        """转换为字典。"""
        return {
            "totalRecords": self.totalRecords,
            "byType": self.byType,
            "bySystem": self.bySystem,
            "byStatus": self.byStatus,
            "byAction": self.byAction,
            "dateRange": self.dateRange,
        }


@dataclass
class ArchiveResult:
    """归档结果。"""

    totalArchived: int = 0
    archivedByType: Dict[str, int] = field(default_factory=dict)
    archivedAt: str = ""

    def toDict(self) -> Dict[str, Any]:
        """转换为字典。"""
        return {
            "totalArchived": self.totalArchived,
            "archivedByType": self.archivedByType,
            "archivedAt": self.archivedAt,
        }


# =============================================================================
# 核心类
# =============================================================================

class FeedbackLogger:
    """反馈记录归档器。

    记录反馈动作到 feedback_records 表，提供查询、统计和归档功能。

    Attributes:
        dbPath: 数据库路径
    """

    def __init__(self, dbPath: Optional[str] = None) -> None:
        """初始化反馈记录归档器。

        Args:
            dbPath: 数据库路径
        """
        self.dbPath = dbPath

    # =========================================================================
    # 记录方法
    # =========================================================================

    def logFeedback(self, record: FeedbackRecord) -> bool:
        """记录单条反馈。

        Args:
            record: 反馈记录

        Returns:
            bool: 是否成功记录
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
                    record.feedbackId,
                    record.predictionId or None,
                    record.feedbackType,
                    record.targetSystem,
                    record.targetId or None,
                    record.action,
                    record.beforeValue,
                    record.afterValue,
                    record.reason,
                    record.accuracyScore,
                    record.appliedAt,
                    record.status,
                ),
            )
            conn.commit()
            logger.info(
                "feedback_logged",
                feedbackId=record.feedbackId,
                feedbackType=record.feedbackType,
            )
            return True
        except sqlite3.Error as e:
            logger.error("feedback_log_failed", error=str(e))
            return False
        finally:
            conn.close()

    def logBatch(self, records: List[FeedbackRecord]) -> int:
        """批量记录反馈。

        Args:
            records: 反馈记录列表

        Returns:
            int: 成功记录的条数
        """
        successCount = 0
        for record in records:
            if self.logFeedback(record):
                successCount += 1
        logger.info(
            "batch_logged",
            total=len(records),
            success=successCount,
        )
        return successCount

    def createRecord(
        self,
        feedbackType: str,
        targetSystem: str,
        action: str,
        reason: str = "",
        predictionId: str = "",
        targetId: str = "",
        beforeValue: Optional[float] = None,
        afterValue: Optional[float] = None,
        accuracyScore: Optional[float] = None,
        status: str = STATUS_APPLIED,
    ) -> FeedbackRecord:
        """创建反馈记录对象（不写入数据库）。

        Args:
            feedbackType: 反馈类型（source/reasoning/graph/prompt）
            targetSystem: 目标系统（s3/kg/layer3）
            action: 动作（weight_adjust/edge_calibrate/prompt_iterate/error_identify）
            reason: 变更原因
            predictionId: 关联预测 ID
            targetId: 目标 ID
            beforeValue: 调整前值
            afterValue: 调整后值
            accuracyScore: 准确度
            status: 状态

        Returns:
            FeedbackRecord: 反馈记录对象
        """
        return FeedbackRecord(
            feedbackId=f"fb_{uuid.uuid4().hex[:12]}",
            predictionId=predictionId,
            feedbackType=feedbackType,
            targetSystem=targetSystem,
            targetId=targetId,
            action=action,
            beforeValue=beforeValue,
            afterValue=afterValue,
            reason=reason,
            accuracyScore=accuracyScore,
            appliedAt=datetime.now(timezone.utc).isoformat(),
            status=status,
        )

    # =========================================================================
    # 查询方法
    # =========================================================================

    def getRecords(
        self,
        feedbackType: Optional[str] = None,
        targetSystem: Optional[str] = None,
        targetId: Optional[str] = None,
        status: Optional[str] = None,
        startDate: Optional[str] = None,
        endDate: Optional[str] = None,
        limit: int = DEFAULT_QUERY_LIMIT,
    ) -> List[Dict[str, Any]]:
        """查询反馈记录。

        Args:
            feedbackType: 反馈类型过滤
            targetSystem: 目标系统过滤
            targetId: 目标 ID 过滤
            status: 状态过滤
            startDate: 起始日期（ISO-8601）
            endDate: 结束日期（ISO-8601）
            limit: 返回条数上限

        Returns:
            List[Dict[str, Any]]: 反馈记录列表
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            sql = "SELECT * FROM feedback_records WHERE 1=1"
            params: List[Any] = []

            if feedbackType:
                sql += " AND feedbackType = ?"
                params.append(feedbackType)
            if targetSystem:
                sql += " AND targetSystem = ?"
                params.append(targetSystem)
            if targetId:
                sql += " AND targetId = ?"
                params.append(targetId)
            if status:
                sql += " AND status = ?"
                params.append(status)
            if startDate:
                sql += " AND appliedAt >= ?"
                params.append(startDate)
            if endDate:
                sql += " AND appliedAt <= ?"
                params.append(endDate)

            sql += " ORDER BY appliedAt DESC LIMIT ?"
            params.append(limit)

            cursor = conn.execute(sql, params)
            return [dict(row) for row in cursor.fetchall()]
        finally:
            conn.close()

    def getRecordById(self, feedbackId: str) -> Optional[Dict[str, Any]]:
        """按 ID 获取单条反馈记录。

        Args:
            feedbackId: 反馈 ID

        Returns:
            Optional[Dict[str, Any]]: 反馈记录，如果不存在返回 None
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            cursor = conn.execute(
                "SELECT * FROM feedback_records WHERE feedbackId = ?",
                (feedbackId,),
            )
            row = cursor.fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def getStats(self) -> FeedbackStats:
        """获取反馈统计。

        Returns:
            FeedbackStats: 统计结果
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            stats = FeedbackStats()

            # 总数
            cursor = conn.execute("SELECT COUNT(*) FROM feedback_records")
            stats.totalRecords = cursor.fetchone()[0]

            if stats.totalRecords == 0:
                return stats

            # 按类型统计
            cursor = conn.execute(
                "SELECT feedbackType, COUNT(*) FROM feedback_records GROUP BY feedbackType"
            )
            stats.byType = {row[0]: row[1] for row in cursor.fetchall()}

            # 按系统统计
            cursor = conn.execute(
                "SELECT targetSystem, COUNT(*) FROM feedback_records GROUP BY targetSystem"
            )
            stats.bySystem = {row[0]: row[1] for row in cursor.fetchall()}

            # 按状态统计
            cursor = conn.execute(
                "SELECT status, COUNT(*) FROM feedback_records GROUP BY status"
            )
            stats.byStatus = {row[0]: row[1] for row in cursor.fetchall()}

            # 按动作统计
            cursor = conn.execute(
                "SELECT action, COUNT(*) FROM feedback_records GROUP BY action"
            )
            stats.byAction = {row[0]: row[1] for row in cursor.fetchall()}

            # 日期范围
            cursor = conn.execute(
                "SELECT MIN(appliedAt), MAX(appliedAt) FROM feedback_records"
            )
            row = cursor.fetchone()
            if row and row[0]:
                stats.dateRange = {"start": row[0], "end": row[1]}

            return stats
        finally:
            conn.close()

    # =========================================================================
    # 归档方法
    # =========================================================================

    def archiveOldRecords(self, days: int = DEFAULT_ARCHIVE_DAYS) -> ArchiveResult:
        """归档旧记录。

        将超过指定天数的 applied 状态记录标记为 archived。

        Args:
            days: 归档阈值（天）

        Returns:
            ArchiveResult: 归档结果
        """
        cutoffDate = (
            datetime.now(timezone.utc) - timedelta(days=days)
        ).isoformat()
        nowIso = datetime.now(timezone.utc).isoformat()

        conn = getFeedbackDb(self.dbPath)
        try:
            # 获取待归档记录统计
            cursor = conn.execute(
                """
                SELECT feedbackType, COUNT(*) FROM feedback_records
                WHERE appliedAt < ? AND status = ?
                GROUP BY feedbackType
                """,
                (cutoffDate, STATUS_APPLIED),
            )
            archivedByType = {row[0]: row[1] for row in cursor.fetchall()}
            totalArchived = sum(archivedByType.values())

            # 执行归档
            conn.execute(
                """
                UPDATE feedback_records
                SET status = ?
                WHERE appliedAt < ? AND status = ?
                """,
                (STATUS_ARCHIVED, cutoffDate, STATUS_APPLIED),
            )
            conn.commit()

            result = ArchiveResult(
                totalArchived=totalArchived,
                archivedByType=archivedByType,
                archivedAt=nowIso,
            )

            logger.info(
                "records_archived",
                totalArchived=totalArchived,
                days=days,
            )

            return result
        except sqlite3.Error as e:
            logger.error("archive_failed", error=str(e))
            return ArchiveResult(archivedAt=nowIso)
        finally:
            conn.close()

    def updateStatus(self, feedbackId: str, status: str) -> bool:
        """更新反馈记录状态。

        Args:
            feedbackId: 反馈 ID
            status: 新状态

        Returns:
            bool: 是否成功更新
        """
        if status not in VALID_STATUSES:
            raise ValueError(f"无效状态: {status}")

        conn = getFeedbackDb(self.dbPath)
        try:
            conn.execute(
                "UPDATE feedback_records SET status = ? WHERE feedbackId = ?",
                (status, feedbackId),
            )
            conn.commit()
            return True
        except sqlite3.Error as e:
            logger.error("update_status_failed", error=str(e))
            return False
        finally:
            conn.close()

    def deleteRecords(
        self,
        feedbackType: Optional[str] = None,
        status: Optional[str] = None,
        beforeDate: Optional[str] = None,
    ) -> int:
        """删除反馈记录。

        Args:
            feedbackType: 反馈类型过滤（可选）
            status: 状态过滤（可选）
            beforeDate: 删除此日期之前的记录（可选）

        Returns:
            int: 删除的条数
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            sql = "DELETE FROM feedback_records WHERE 1=1"
            params: List[Any] = []

            if feedbackType:
                sql += " AND feedbackType = ?"
                params.append(feedbackType)
            if status:
                sql += " AND status = ?"
                params.append(status)
            if beforeDate:
                sql += " AND appliedAt < ?"
                params.append(beforeDate)

            cursor = conn.execute(sql, params)
            conn.commit()
            deletedCount = cursor.rowcount

            logger.info("records_deleted", count=deletedCount)
            return deletedCount
        except sqlite3.Error as e:
            logger.error("delete_failed", error=str(e))
            return 0
        finally:
            conn.close()

    # =========================================================================
    # 导出方法
    # =========================================================================

    def exportRecords(
        self,
        feedbackType: Optional[str] = None,
        startDate: Optional[str] = None,
        endDate: Optional[str] = None,
    ) -> str:
        """导出反馈记录为 JSON 字符串。

        Args:
            feedbackType: 反馈类型过滤
            startDate: 起始日期
            endDate: 结束日期

        Returns:
            str: JSON 字符串
        """
        records = self.getRecords(
            feedbackType=feedbackType,
            startDate=startDate,
            endDate=endDate,
            limit=10000,  # 导出时放宽限制
        )
        return dumpsJson(records)


# =============================================================================
# 模块级便捷函数
# =============================================================================

def logFeedback(
    feedbackType: str,
    targetSystem: str,
    action: str,
    reason: str = "",
    dbPath: Optional[str] = None,
    **kwargs,
) -> bool:
    """记录单条反馈（模块级便捷函数）。

    Args:
        feedbackType: 反馈类型
        targetSystem: 目标系统
        action: 动作
        reason: 变更原因
        dbPath: 数据库路径
        **kwargs: 其他字段

    Returns:
        bool: 是否成功记录
    """
    logger_ = FeedbackLogger(dbPath=dbPath)
    record = logger_.createRecord(
        feedbackType=feedbackType,
        targetSystem=targetSystem,
        action=action,
        reason=reason,
        **kwargs,
    )
    return logger_.logFeedback(record)


def getFeedbackStats(dbPath: Optional[str] = None) -> FeedbackStats:
    """获取反馈统计（模块级便捷函数）。

    Args:
        dbPath: 数据库路径

    Returns:
        FeedbackStats: 统计结果
    """
    logger_ = FeedbackLogger(dbPath=dbPath)
    return logger_.getStats()


def archiveOldFeedbackRecords(
    days: int = DEFAULT_ARCHIVE_DAYS,
    dbPath: Optional[str] = None,
) -> ArchiveResult:
    """归档旧反馈记录（模块级便捷函数）。

    Args:
        days: 归档阈值（天）
        dbPath: 数据库路径

    Returns:
        ArchiveResult: 归档结果
    """
    logger_ = FeedbackLogger(dbPath=dbPath)
    return logger_.archiveOldRecords(days=days)
