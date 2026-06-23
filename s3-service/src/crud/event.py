"""
S3 Service — 信号事件 CRUD 操作

提供 SignalEvent 表的数据库操作方法，包括：
  - create: 创建事件
  - getById: 根据 ID 查询事件
  - list: 分页查询事件列表（支持多维度过滤）
  - getByMetric: 按指标查询事件
  - getByStatus: 按状态查询事件
  - updateStatus: 更新事件状态
  - addSignal: 添加信号到事件
  - count: 统计事件数量
"""

from datetime import datetime
from typing import Optional, List, Dict, Any
from sqlalchemy import select, func, update, delete, and_
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import SignalEvent, SignalEventMap


class EventCrud:
    """
    信号事件 CRUD 操作类。

    所有方法均为异步，接受 AsyncSession 参数。
    """

    async def create(
        self,
        db: AsyncSession,
        *,
        title: str,
        metric: str,
        summary: Optional[str] = None,
        dominantDirection: Optional[str] = None,
        directionConsensus: Optional[float] = None,
        signalCount: int = 0,
        signalIds: Optional[List[str]] = None,
        eventScore: Optional[float] = None,
        status: str = "emerging",
        competingHypotheses: Optional[Dict[str, Any]] = None,
        firstSignalAt: Optional[datetime] = None,
        lastSignalAt: Optional[datetime] = None,
    ) -> SignalEvent:
        """
        创建新事件。

        Args:
            db: 异步数据库会话
            title: 事件标题
            metric: 相关指标
            summary: 事件摘要
            dominantDirection: 主导方向
            directionConsensus: 方向共识度 (0-1)
            signalCount: 信号数量
            signalIds: 关联信号 ID 列表
            eventScore: 事件综合分
            status: 事件状态 (emerging/contested/resolved/expired)
            competingHypotheses: 竞争假设
            firstSignalAt: 首个信号时间
            lastSignalAt: 末个信号时间

        Returns:
            SignalEvent: 创建后的事件对象
        """
        event = SignalEvent(
            title=title,
            metric=metric,
            summary=summary,
            dominantDirection=dominantDirection,
            directionConsensus=directionConsensus,
            signalCount=signalCount,
            signalIds=signalIds,
            eventScore=eventScore,
            status=status,
            competingHypotheses=competingHypotheses,
            firstSignalAt=firstSignalAt,
            lastSignalAt=lastSignalAt,
        )
        db.add(event)
        await db.flush()
        await db.refresh(event)
        return event

    async def getById(self, db: AsyncSession, eventId: str) -> Optional[SignalEvent]:
        """
        根据 ID 查询事件。

        Args:
            db: 异步数据库会话
            eventId: 事件 ID

        Returns:
            Optional[SignalEvent]: 事件对象，不存在则返回 None
        """
        result = await db.execute(select(SignalEvent).where(SignalEvent.eventId == eventId))
        return result.scalar_one_or_none()

    async def list(
        self,
        db: AsyncSession,
        *,
        metric: Optional[str] = None,
        status: Optional[str] = None,
        direction: Optional[str] = None,
        minScore: Optional[float] = None,
        startTime: Optional[datetime] = None,
        endTime: Optional[datetime] = None,
        page: int = 1,
        pageSize: int = 20,
    ) -> tuple[List[SignalEvent], int]:
        """
        分页查询事件列表（支持多维度过滤）。

        Args:
            db: 异步数据库会话
            metric: 按指标过滤（模糊匹配）
            status: 按状态过滤
            direction: 按主导方向过滤
            minScore: 最低事件分数
            startTime: 起始时间
            endTime: 结束时间
            page: 页码（从 1 开始）
            pageSize: 每页大小

        Returns:
            tuple[List[SignalEvent], int]: (事件列表, 总数)
        """
        conditions = []
        if metric is not None:
            conditions.append(SignalEvent.metric.ilike(f"%{metric}%"))
        if status is not None:
            conditions.append(SignalEvent.status == status)
        if direction is not None:
            conditions.append(SignalEvent.dominantDirection == direction)
        if minScore is not None:
            conditions.append(SignalEvent.eventScore >= minScore)
        if startTime is not None:
            conditions.append(SignalEvent.firstSignalAt >= startTime)
        if endTime is not None:
            conditions.append(SignalEvent.lastSignalAt <= endTime)

        # 查询总数
        countStmt = select(func.count()).select_from(SignalEvent)
        if conditions:
            countStmt = countStmt.where(*conditions)
        totalResult = await db.execute(countStmt)
        total = totalResult.scalar_one()

        # 查询分页数据
        offset = (page - 1) * pageSize
        listStmt = select(SignalEvent).order_by(SignalEvent.updatedAt.desc())
        if conditions:
            listStmt = listStmt.where(*conditions)
        listStmt = listStmt.offset(offset).limit(pageSize)

        result = await db.execute(listStmt)
        items = list(result.scalars().all())

        return items, total

    async def getByMetric(
        self,
        db: AsyncSession,
        metric: str,
        *,
        limit: int = 20,
    ) -> List[SignalEvent]:
        """
        按指标查询事件（模糊匹配）。

        Args:
            db: 异步数据库会话
            metric: 指标关键词
            limit: 返回上限

        Returns:
            List[SignalEvent]: 事件列表
        """
        stmt = (
            select(SignalEvent)
            .where(SignalEvent.metric.ilike(f"%{metric}%"))
            .order_by(SignalEvent.updatedAt.desc())
            .limit(limit)
        )
        result = await db.execute(stmt)
        return list(result.scalars().all())

    async def getByStatus(
        self,
        db: AsyncSession,
        status: str,
        *,
        limit: int = 50,
    ) -> List[SignalEvent]:
        """
        按状态查询事件。

        Args:
            db: 异步数据库会话
            status: 事件状态 (emerging/contested/resolved/expired)
            limit: 返回上限

        Returns:
            List[SignalEvent]: 事件列表
        """
        stmt = (
            select(SignalEvent)
            .where(SignalEvent.status == status)
            .order_by(SignalEvent.updatedAt.desc())
            .limit(limit)
        )
        result = await db.execute(stmt)
        return list(result.scalars().all())

    async def updateStatus(
        self,
        db: AsyncSession,
        eventId: str,
        status: str,
    ) -> bool:
        """
        更新事件状态。

        Args:
            db: 异步数据库会话
            eventId: 事件 ID
            status: 新状态

        Returns:
            bool: True 表示更新成功
        """
        stmt = (
            update(SignalEvent)
            .where(SignalEvent.eventId == eventId)
            .values(status=status)
        )
        result = await db.execute(stmt)
        await db.flush()
        return result.rowcount > 0

    async def addSignal(
        self,
        db: AsyncSession,
        signalId: str,
        eventId: str,
        contributionWeight: Optional[float] = None,
    ) -> SignalEventMap:
        """
        添加信号到事件（创建关联）。

        Args:
            db: 异步数据库会话
            signalId: 信号 ID
            eventId: 事件 ID
            contributionWeight: 贡献权重 (0-1)

        Returns:
            SignalEventMap: 关联对象
        """
        mapping = SignalEventMap(
            signalId=signalId,
            eventId=eventId,
            contributionWeight=contributionWeight,
        )
        db.add(mapping)
        await db.flush()
        return mapping

    async def count(
        self,
        db: AsyncSession,
        *,
        status: Optional[str] = None,
    ) -> int:
        """
        统计事件数量。

        Args:
            db: 异步数据库会话
            status: 按状态过滤

        Returns:
            int: 事件总数
        """
        stmt = select(func.count()).select_from(SignalEvent)
        if status is not None:
            stmt = stmt.where(SignalEvent.status == status)
        result = await db.execute(stmt)
        return result.scalar_one()


# 全局 CRUD 单例
eventCrud = EventCrud()
