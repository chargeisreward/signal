"""
S3 Service — 冲突信号 CRUD 操作

提供 SignalConflict 表的数据库操作方法，包括：
  - create: 创建冲突记录
  - getById: 根据 ID 查询冲突
  - list: 分页查询冲突列表（支持多维度过滤）
  - getByMetric: 按指标查询冲突
  - getUnresolved: 获取未解决的冲突
  - resolve: 解决冲突
  - count: 统计冲突数量
"""

from datetime import datetime
from typing import Optional, List
from sqlalchemy import select, func, update, delete, and_
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import SignalConflict


class ConflictCrud:
    """
    冲突信号 CRUD 操作类。

    所有方法均为异步，接受 AsyncSession 参数。
    """

    async def create(
        self,
        db: AsyncSession,
        *,
        signalIdA: str,
        signalIdB: str,
        metric: str,
        conflictType: Optional[str] = None,
        severity: Optional[float] = None,
    ) -> SignalConflict:
        """
        创建冲突记录。

        Args:
            db: 异步数据库会话
            signalIdA: 信号 A 的 ID
            signalIdB: 信号 B 的 ID
            metric: 冲突指标
            conflictType: 冲突类型 (direction/magnitude/timing)
            severity: 冲突严重度 (0-1)

        Returns:
            SignalConflict: 创建后的冲突对象
        """
        conflict = SignalConflict(
            signalIdA=signalIdA,
            signalIdB=signalIdB,
            metric=metric,
            conflictType=conflictType,
            severity=severity,
        )
        db.add(conflict)
        await db.flush()
        await db.refresh(conflict)
        return conflict

    async def getById(self, db: AsyncSession, conflictId: str) -> Optional[SignalConflict]:
        """
        根据 ID 查询冲突。

        Args:
            db: 异步数据库会话
            conflictId: 冲突 ID

        Returns:
            Optional[SignalConflict]: 冲突对象，不存在则返回 None
        """
        result = await db.execute(
            select(SignalConflict).where(SignalConflict.conflictId == conflictId)
        )
        return result.scalar_one_or_none()

    async def list(
        self,
        db: AsyncSession,
        *,
        metric: Optional[str] = None,
        conflictType: Optional[str] = None,
        resolved: Optional[bool] = None,
        minSeverity: Optional[float] = None,
        page: int = 1,
        pageSize: int = 20,
    ) -> tuple[List[SignalConflict], int]:
        """
        分页查询冲突列表（支持多维度过滤）。

        Args:
            db: 异步数据库会话
            metric: 按指标过滤（模糊匹配）
            conflictType: 按冲突类型过滤
            resolved: 按解决状态过滤
            minSeverity: 最低严重度
            page: 页码（从 1 开始）
            pageSize: 每页大小

        Returns:
            tuple[List[SignalConflict], int]: (冲突列表, 总数)
        """
        conditions = []
        if metric is not None:
            conditions.append(SignalConflict.metric.ilike(f"%{metric}%"))
        if conflictType is not None:
            conditions.append(SignalConflict.conflictType == conflictType)
        if resolved is not None:
            conditions.append(SignalConflict.resolved == resolved)
        if minSeverity is not None:
            conditions.append(SignalConflict.severity >= minSeverity)

        # 查询总数
        countStmt = select(func.count()).select_from(SignalConflict)
        if conditions:
            countStmt = countStmt.where(*conditions)
        totalResult = await db.execute(countStmt)
        total = totalResult.scalar_one()

        # 查询分页数据
        offset = (page - 1) * pageSize
        listStmt = select(SignalConflict).order_by(SignalConflict.createdAt.desc())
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
    ) -> List[SignalConflict]:
        """
        按指标查询冲突（模糊匹配）。

        Args:
            db: 异步数据库会话
            metric: 指标关键词
            limit: 返回上限

        Returns:
            List[SignalConflict]: 冲突列表
        """
        stmt = (
            select(SignalConflict)
            .where(SignalConflict.metric.ilike(f"%{metric}%"))
            .order_by(SignalConflict.createdAt.desc())
            .limit(limit)
        )
        result = await db.execute(stmt)
        return list(result.scalars().all())

    async def getUnresolved(
        self,
        db: AsyncSession,
        *,
        limit: int = 50,
    ) -> List[SignalConflict]:
        """
        获取未解决的冲突。

        Args:
            db: 异步数据库会话
            limit: 返回上限

        Returns:
            List[SignalConflict]: 未解决冲突列表
        """
        stmt = (
            select(SignalConflict)
            .where(SignalConflict.resolved == False)
            .order_by(SignalConflict.createdAt.desc())
            .limit(limit)
        )
        result = await db.execute(stmt)
        return list(result.scalars().all())

    async def resolve(
        self,
        db: AsyncSession,
        conflictId: str,
        resolution: str,
    ) -> bool:
        """
        解决冲突。

        Args:
            db: 异步数据库会话
            conflictId: 冲突 ID
            resolution: 解决方案 (signal_a_wins/signal_b_wins/both_uncertain)

        Returns:
            bool: True 表示解决成功
        """
        stmt = (
            update(SignalConflict)
            .where(SignalConflict.conflictId == conflictId)
            .values(resolved=True, resolution=resolution, resolvedAt=datetime.utcnow())
        )
        result = await db.execute(stmt)
        await db.flush()
        return result.rowcount > 0

    async def count(
        self,
        db: AsyncSession,
        *,
        resolved: Optional[bool] = None,
    ) -> int:
        """
        统计冲突数量。

        Args:
            db: 异步数据库会话
            resolved: 按解决状态过滤

        Returns:
            int: 冲突总数
        """
        stmt = select(func.count()).select_from(SignalConflict)
        if resolved is not None:
            stmt = stmt.where(SignalConflict.resolved == resolved)
        result = await db.execute(stmt)
        return result.scalar_one()


# 全局 CRUD 单例
conflictCrud = ConflictCrud()
