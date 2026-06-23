"""
Layer 4 报告引擎 — 订阅管理模块。

职责：
  - 管理订阅者（增删改查）
  - 多维度过滤（reportType/minScore/companies/topics/regions）
  - 判断是否向订阅者发送报告
  - 持久化到 SQLite subscribers 表

订阅者 Schema：
    {
        "subscriberId": "sub_001",
        "name": "张三",
        "channels": [
            {"type": "telegram", "chatId": "123456"},
            {"type": "email", "address": "zhangsan@example.com"}
        ],
        "subscriptions": [
            {
                "reportType": "daily",
                "filters": {
                    "minScore": 70,
                    "companies": ["NVDA", "TSM"],
                    "topics": ["HBM", "GPU"],
                    "regions": ["CN", "US"]
                }
            }
        ],
        "timezone": "Asia/Shanghai",
        "active": true,
        "createdAt": "2026-06-21T00:00:00Z"
    }
"""

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import structlog

from report_engine.db import DEFAULT_DB_PATH, initDb

logger = structlog.get_logger(__name__)


# =============================================================================
# 数据类
# =============================================================================
@dataclass
class FilterResult:
    """订阅过滤结果。"""

    shouldSend: bool
    matchedSubscription: Optional[Dict[str, Any]] = None
    reason: str = ""


# =============================================================================
# 订阅管理器
# =============================================================================
class SubscriptionManager:
    """订阅管理器。"""

    def __init__(self, dbPath: Optional[str] = None):
        """
        初始化订阅管理器。

        Args:
            dbPath: 数据库路径（默认使用 DEFAULT_DB_PATH）
        """
        self.dbPath = dbPath or DEFAULT_DB_PATH
        # 确保表存在
        initDb(self.dbPath)
        logger.info("subscription_manager_init", dbPath=self.dbPath)

    # =========================================================================
    # 订阅者 CRUD
    # =========================================================================
    def addSubscriber(self, subscriber: Dict[str, Any]) -> str:
        """
        添加订阅者。

        Args:
            subscriber: 订阅者对象（subscriberId/name/channels/subscriptions/...）

        Returns:
            str: subscriberId
        """
        subscriberId = subscriber.get("subscriberId") or self._generateSubscriberId()
        subscriber["subscriberId"] = subscriberId

        now = datetime.now(timezone.utc).isoformat()
        subscriber.setdefault("createdAt", now)
        subscriber.setdefault("updatedAt", now)
        subscriber.setdefault("active", True)
        subscriber.setdefault("timezone", "Asia/Shanghai")

        with self._getDb() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO subscribers
                (subscriberId, name, channels, subscriptions, timezone, active, createdAt, updatedAt)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    subscriberId,
                    subscriber.get("name", ""),
                    json.dumps(subscriber.get("channels", []), ensure_ascii=False),
                    json.dumps(subscriber.get("subscriptions", []), ensure_ascii=False),
                    subscriber.get("timezone", "Asia/Shanghai"),
                    1 if subscriber.get("active", True) else 0,
                    subscriber.get("createdAt", now),
                    subscriber.get("updatedAt", now),
                ),
            )
            conn.commit()

        logger.info("subscriber_added", subscriberId=subscriberId)
        return subscriberId

    def getSubscriber(self, subscriberId: str) -> Optional[Dict[str, Any]]:
        """
        获取订阅者。

        Args:
            subscriberId: 订阅者 ID

        Returns:
            Dict: 订阅者对象（不存在返回 None）
        """
        with self._getDb() as conn:
            row = conn.execute(
                "SELECT * FROM subscribers WHERE subscriberId = ?",
                (subscriberId,),
            ).fetchone()

        if not row:
            return None
        return self._rowToSubscriber(row)

    def updateSubscriber(self, subscriberId: str, updates: Dict[str, Any]) -> bool:
        """
        更新订阅者。

        Args:
            subscriberId: 订阅者 ID
            updates: 待更新字段

        Returns:
            bool: 是否更新成功
        """
        existing = self.getSubscriber(subscriberId)
        if not existing:
            return False

        existing.update(updates)
        existing["updatedAt"] = datetime.now(timezone.utc).isoformat()

        with self._getDb() as conn:
            conn.execute(
                """
                UPDATE subscribers
                SET name = ?, channels = ?, subscriptions = ?, timezone = ?, active = ?, updatedAt = ?
                WHERE subscriberId = ?
                """,
                (
                    existing.get("name", ""),
                    json.dumps(existing.get("channels", []), ensure_ascii=False),
                    json.dumps(existing.get("subscriptions", []), ensure_ascii=False),
                    existing.get("timezone", "Asia/Shanghai"),
                    1 if existing.get("active", True) else 0,
                    existing["updatedAt"],
                    subscriberId,
                ),
            )
            conn.commit()

        logger.info("subscriber_updated", subscriberId=subscriberId)
        return True

    def deleteSubscriber(self, subscriberId: str) -> bool:
        """
        删除订阅者（软删除：active=False）。

        Args:
            subscriberId: 订阅者 ID

        Returns:
            bool: 是否删除成功
        """
        with self._getDb() as conn:
            cursor = conn.execute(
                "UPDATE subscribers SET active = 0, updatedAt = ? WHERE subscriberId = ?",
                (datetime.now(timezone.utc).isoformat(), subscriberId),
            )
            conn.commit()
            success = cursor.rowcount > 0

        if success:
            logger.info("subscriber_deleted", subscriberId=subscriberId)
        return success

    def listSubscribers(
        self, activeOnly: bool = True, limit: int = 100, offset: int = 0
    ) -> List[Dict[str, Any]]:
        """
        列出订阅者。

        Args:
            activeOnly: 是否仅返回活跃订阅者
            limit: 返回数量上限
            offset: 偏移量

        Returns:
            List[Dict]: 订阅者列表
        """
        query = "SELECT * FROM subscribers"
        if activeOnly:
            query += " WHERE active = 1"
        query += " ORDER BY createdAt DESC LIMIT ? OFFSET ?"

        with self._getDb() as conn:
            rows = conn.execute(query, (limit, offset)).fetchall()

        return [self._rowToSubscriber(row) for row in rows]

    # =========================================================================
    # 订阅过滤
    # =========================================================================
    def findMatchingSubscribers(
        self,
        report: Dict[str, Any],
        reportContext: Dict[str, Any],
    ) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
        """
        找出所有匹配报告的订阅者。

        Args:
            report: 报告对象
            reportContext: 报告上下文

        Returns:
            List[Tuple]: (subscriber, matchedSubscription) 列表
        """
        subscribers = self.listSubscribers(activeOnly=True)
        matches: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []

        for subscriber in subscribers:
            result = self.shouldSendReport(subscriber, report, reportContext)
            if result.shouldSend and result.matchedSubscription:
                matches.append((subscriber, result.matchedSubscription))

        logger.info(
            "matching_subscribers_found",
            reportId=report.get("reportId"),
            totalSubscribers=len(subscribers),
            matchedCount=len(matches),
        )
        return matches

    def shouldSendReport(
        self,
        subscriber: Dict[str, Any],
        report: Dict[str, Any],
        reportContext: Dict[str, Any],
    ) -> FilterResult:
        """
        判断是否向订阅者发送报告。

        Args:
            subscriber: 订阅者
            report: 报告对象
            reportContext: 报告上下文

        Returns:
            FilterResult: 过滤结果
        """
        if not subscriber.get("active", True):
            return FilterResult(shouldSend=False, reason="订阅者未激活")

        reportType = report.get("reportType", "")
        overallScore = report.get("overallScore", 0)
        reportCompanies = set(reportContext.get("companies", []))
        reportTopics = set(reportContext.get("topics", []))
        reportRegions = set(reportContext.get("regions", []))

        subscriptions = subscriber.get("subscriptions", [])
        if not subscriptions:
            # 无订阅配置，默认发送所有报告
            return FilterResult(
                shouldSend=True,
                matchedSubscription={"reportType": reportType, "filters": {}},
                reason="无订阅配置，默认发送",
            )

        for sub in subscriptions:
            # 1. 检查报告类型
            if sub.get("reportType") != reportType:
                continue

            filters = sub.get("filters", {})

            # 2. 检查最低评分
            minScore = filters.get("minScore", 0)
            if overallScore < minScore:
                continue

            # 3. 检查公司过滤
            if "companies" in filters and filters["companies"]:
                filterCompanies = set(filters["companies"])
                if not reportCompanies.intersection(filterCompanies):
                    continue

            # 4. 检查主题过滤
            if "topics" in filters and filters["topics"]:
                filterTopics = set(filters["topics"])
                if not reportTopics.intersection(filterTopics):
                    continue

            # 5. 检查区域过滤
            if "regions" in filters and filters["regions"]:
                filterRegions = set(filters["regions"])
                if not reportRegions.intersection(filterRegions):
                    continue

            # 全部过滤条件通过
            return FilterResult(
                shouldSend=True,
                matchedSubscription=sub,
                reason="匹配订阅过滤条件",
            )

        return FilterResult(shouldSend=False, reason="无匹配的订阅配置")

    # =========================================================================
    # 内部辅助方法
    # =========================================================================
    def _getDb(self) -> sqlite3.Connection:
        """获取数据库连接。"""
        conn = sqlite3.connect(self.dbPath)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _rowToSubscriber(self, row: sqlite3.Row) -> Dict[str, Any]:
        """
        将数据库行转为订阅者对象。

        Args:
            row: 数据库行

        Returns:
            Dict: 订阅者对象
        """
        return {
            "subscriberId": row["subscriberId"],
            "name": row["name"],
            "channels": json.loads(row["channels"]) if row["channels"] else [],
            "subscriptions": json.loads(row["subscriptions"]) if row["subscriptions"] else [],
            "timezone": row["timezone"],
            "active": bool(row["active"]),
            "createdAt": row["createdAt"],
            "updatedAt": row["updatedAt"],
        }

    def _generateSubscriberId(self) -> str:
        """生成订阅者 ID。"""
        import uuid

        return f"sub_{uuid.uuid4().hex[:12]}"
