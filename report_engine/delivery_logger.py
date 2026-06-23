"""
Layer 4 报告引擎 — 推送记录模块。

职责：
  - 记录每次推送结果到 report_deliveries 表
  - 提供推送记录查询接口（按报告/订阅者/渠道/状态）
  - 统计推送成功率与失败原因
  - 支持重试失败推送

推送记录 Schema：
    {
        "deliveryId": 123,
        "reportId": "rpt_...",
        "subscriberId": "sub_001",
        "channel": "telegram",
        "status": "sent",  # sent/failed/retry
        "sentAt": "2026-06-21T...",
        "errorMessage": null,
        "responsePayload": {...}
    }
"""

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import structlog

from report_engine.db import DEFAULT_DB_PATH, initDb

logger = structlog.get_logger(__name__)


# =============================================================================
# 数据类
# =============================================================================
@dataclass
class DeliveryRecord:
    """推送记录。"""

    deliveryId: int
    reportId: str
    subscriberId: str
    channel: str
    status: str  # sent/failed/retry
    sentAt: str
    errorMessage: Optional[str] = None
    responsePayload: Optional[Dict[str, Any]] = None

    def toDict(self) -> Dict[str, Any]:
        """转为字典。"""
        return {
            "deliveryId": self.deliveryId,
            "reportId": self.reportId,
            "subscriberId": self.subscriberId,
            "channel": self.channel,
            "status": self.status,
            "sentAt": self.sentAt,
            "errorMessage": self.errorMessage,
            "responsePayload": self.responsePayload,
        }


# =============================================================================
# 推送记录器
# =============================================================================
class DeliveryLogger:
    """推送记录器。"""

    def __init__(self, dbPath: Optional[str] = None):
        """
        初始化推送记录器。

        Args:
            dbPath: 数据库路径（默认使用 DEFAULT_DB_PATH）
        """
        self.dbPath = dbPath or DEFAULT_DB_PATH
        initDb(self.dbPath)
        logger.info("delivery_logger_init", dbPath=self.dbPath)

    # =========================================================================
    # 记录推送结果
    # =========================================================================
    def recordDelivery(
        self,
        reportId: str,
        subscriberId: str,
        channel: str,
        status: str,
        errorMessage: Optional[str] = None,
        responsePayload: Optional[Dict[str, Any]] = None,
        sentAt: Optional[str] = None,
    ) -> int:
        """
        记录一次推送结果。

        Args:
            reportId: 报告 ID
            subscriberId: 订阅者 ID
            channel: 渠道类型
            status: 推送状态（sent/failed/retry）
            errorMessage: 错误信息（失败时）
            responsePayload: 渠道返回的响应数据
            sentAt: 推送时间（默认当前时间）

        Returns:
            int: deliveryId
        """
        sentAt = sentAt or datetime.now(timezone.utc).isoformat()

        with self._getDb() as conn:
            cursor = conn.execute(
                """
                INSERT INTO report_deliveries
                (reportId, subscriberId, channel, status, sentAt, errorMessage, responsePayload)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    reportId,
                    subscriberId,
                    channel,
                    status,
                    sentAt,
                    errorMessage,
                    json.dumps(responsePayload, ensure_ascii=False) if responsePayload else None,
                ),
            )
            conn.commit()
            deliveryId = cursor.lastrowid

        logger.info(
            "delivery_recorded",
            deliveryId=deliveryId,
            reportId=reportId,
            subscriberId=subscriberId,
            channel=channel,
            status=status,
        )
        return deliveryId

    def recordDeliveryResult(
        self,
        reportId: str,
        subscriberId: str,
        channel: str,
        deliveryResult: Any,
    ) -> int:
        """
        从 DeliveryResult 对象记录推送结果。

        Args:
            reportId: 报告 ID
            subscriberId: 订阅者 ID
            channel: 渠道类型
            deliveryResult: DeliveryResult 对象（含 success/messageId/errorMessage 等）

        Returns:
            int: deliveryId
        """
        status = "sent" if deliveryResult.success else "failed"
        errorMessage = deliveryResult.errorMessage
        responsePayload = deliveryResult.responsePayload

        return self.recordDelivery(
            reportId=reportId,
            subscriberId=subscriberId,
            channel=channel,
            status=status,
            errorMessage=errorMessage,
            responsePayload=responsePayload,
        )

    # =========================================================================
    # 查询推送记录
    # =========================================================================
    def getDelivery(self, deliveryId: int) -> Optional[DeliveryRecord]:
        """
        获取单条推送记录。

        Args:
            deliveryId: 推送记录 ID

        Returns:
            DeliveryRecord: 推送记录（不存在返回 None）
        """
        with self._getDb() as conn:
            row = conn.execute(
                "SELECT * FROM report_deliveries WHERE deliveryId = ?",
                (deliveryId,),
            ).fetchone()

        if not row:
            return None
        return self._rowToRecord(row)

    def getDeliveriesByReport(self, reportId: str) -> List[DeliveryRecord]:
        """
        获取报告的所有推送记录。

        Args:
            reportId: 报告 ID

        Returns:
            List[DeliveryRecord]: 推送记录列表
        """
        with self._getDb() as conn:
            rows = conn.execute(
                "SELECT * FROM report_deliveries WHERE reportId = ? ORDER BY sentAt DESC",
                (reportId,),
            ).fetchall()

        return [self._rowToRecord(row) for row in rows]

    def getDeliveriesBySubscriber(
        self, subscriberId: str, limit: int = 50
    ) -> List[DeliveryRecord]:
        """
        获取订阅者的推送记录。

        Args:
            subscriberId: 订阅者 ID
            limit: 返回数量上限

        Returns:
            List[DeliveryRecord]: 推送记录列表
        """
        with self._getDb() as conn:
            rows = conn.execute(
                "SELECT * FROM report_deliveries WHERE subscriberId = ? ORDER BY sentAt DESC LIMIT ?",
                (subscriberId, limit),
            ).fetchall()

        return [self._rowToRecord(row) for row in rows]

    def getDeliveriesByChannel(
        self, channel: str, limit: int = 50
    ) -> List[DeliveryRecord]:
        """
        获取渠道的推送记录。

        Args:
            channel: 渠道类型
            limit: 返回数量上限

        Returns:
            List[DeliveryRecord]: 推送记录列表
        """
        with self._getDb() as conn:
            rows = conn.execute(
                "SELECT * FROM report_deliveries WHERE channel = ? ORDER BY sentAt DESC LIMIT ?",
                (channel, limit),
            ).fetchall()

        return [self._rowToRecord(row) for row in rows]

    def getFailedDeliveries(self, limit: int = 50) -> List[DeliveryRecord]:
        """
        获取失败的推送记录（用于重试）。

        Args:
            limit: 返回数量上限

        Returns:
            List[DeliveryRecord]: 失败推送记录列表
        """
        with self._getDb() as conn:
            rows = conn.execute(
                "SELECT * FROM report_deliveries WHERE status = 'failed' ORDER BY sentAt DESC LIMIT ?",
                (limit,),
            ).fetchall()

        return [self._rowToRecord(row) for row in rows]

    # =========================================================================
    # 统计
    # =========================================================================
    def getDeliveryStats(self, hours: int = 24) -> Dict[str, Any]:
        """
        获取推送统计（最近 N 小时）。

        Args:
            hours: 统计时间范围（小时）

        Returns:
            Dict: 统计数据
        """
        from datetime import timedelta

        since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()

        with self._getDb() as conn:
            # 总数
            totalRow = conn.execute(
                "SELECT COUNT(*) as cnt FROM report_deliveries WHERE sentAt >= ?",
                (since,),
            ).fetchone()
            total = totalRow["cnt"] if totalRow else 0

            # 按状态分组
            statusRows = conn.execute(
                """
                SELECT status, COUNT(*) as cnt
                FROM report_deliveries
                WHERE sentAt >= ?
                GROUP BY status
                """,
                (since,),
            ).fetchall()
            byStatus = {row["status"]: row["cnt"] for row in statusRows}

            # 按渠道分组
            channelRows = conn.execute(
                """
                SELECT channel, COUNT(*) as cnt,
                       SUM(CASE WHEN status = 'sent' THEN 1 ELSE 0 END) as sentCount,
                       SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) as failedCount
                FROM report_deliveries
                WHERE sentAt >= ?
                GROUP BY channel
                """,
                (since,),
            ).fetchall()
            byChannel = {
                row["channel"]: {
                    "total": row["cnt"],
                    "sent": row["sentCount"],
                    "failed": row["failedCount"],
                    "successRate": (row["sentCount"] / row["cnt"] * 100) if row["cnt"] > 0 else 0,
                }
                for row in channelRows
            }

        successRate = (byStatus.get("sent", 0) / total * 100) if total > 0 else 0

        return {
            "hours": hours,
            "since": since,
            "total": total,
            "byStatus": byStatus,
            "byChannel": byChannel,
            "successRate": successRate,
        }

    # =========================================================================
    # 内部辅助方法
    # =========================================================================
    def _getDb(self) -> sqlite3.Connection:
        """获取数据库连接。"""
        conn = sqlite3.connect(self.dbPath)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _rowToRecord(self, row: sqlite3.Row) -> DeliveryRecord:
        """
        将数据库行转为推送记录对象。

        Args:
            row: 数据库行

        Returns:
            DeliveryRecord: 推送记录
        """
        responsePayload = None
        if row["responsePayload"]:
            try:
                responsePayload = json.loads(row["responsePayload"])
            except (json.JSONDecodeError, TypeError):
                responsePayload = None

        return DeliveryRecord(
            deliveryId=row["deliveryId"],
            reportId=row["reportId"],
            subscriberId=row["subscriberId"],
            channel=row["channel"],
            status=row["status"],
            sentAt=row["sentAt"],
            errorMessage=row["errorMessage"],
            responsePayload=responsePayload,
        )
