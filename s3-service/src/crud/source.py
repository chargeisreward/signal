"""
S3 Service — 信源 CRUD 操作

提供 Source 表的数据库操作方法，包括：
  - create: 创建信源
  - getById: 根据 ID 查询信源
  - list: 分页查询信源列表
  - update: 更新信源
  - delete: 删除信源
  - upsert: 插入或更新（用于配置同步）
  - updateLastFetched: 更新最后抓取时间
  - updateScores: 更新权威性和可靠性评分（Feedback Loop 调用）
"""

from datetime import datetime
from typing import Optional, List, Dict, Any
from sqlalchemy import select, func, update, delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.db.models import Source


class SourceCrud:
    """
    信源 CRUD 操作类。

    所有方法均为异步，接受 AsyncSession 参数。
    调用方负责会话的提交和回滚（getDb 依赖会自动处理）。
    """

    async def create(
        self,
        db: AsyncSession,
        *,
        sourceId: str,
        sourceName: str,
        sourceType: str,
        tier: int,
        url: Optional[str] = None,
        authorityScore: float = 0.7,
        reliabilityScore: float = 0.7,
        fetchInterval: int = 3600,
        active: bool = True,
        config: Optional[Dict[str, Any]] = None,
    ) -> Source:
        """
        创建新信源。

        Args:
            db: 异步数据库会话
            sourceId: 全局唯一信源 ID
            sourceName: 信源显示名
            sourceType: 信源类型 (rss/api/web/newsletter/social)
            tier: 信源层级 (1/2/3)
            url: 信源主页 URL
            authorityScore: 权威性基准分 (0-1)
            reliabilityScore: 历史准确率 (0-1)
            fetchInterval: 抓取间隔（秒）
            active: 是否启用
            config: 信源特定配置

        Returns:
            Source: 创建后的信源对象
        """
        source = Source(
            sourceId=sourceId,
            sourceName=sourceName,
            sourceType=sourceType,
            tier=tier,
            url=url,
            authorityScore=authorityScore,
            reliabilityScore=reliabilityScore,
            fetchInterval=fetchInterval,
            active=active,
            config=config,
        )
        db.add(source)
        await db.flush()
        await db.refresh(source)
        return source

    async def getById(self, db: AsyncSession, sourceId: str) -> Optional[Source]:
        """
        根据 ID 查询信源。

        Args:
            db: 异步数据库会话
            sourceId: 信源 ID

        Returns:
            Optional[Source]: 信源对象，不存在则返回 None
        """
        result = await db.execute(select(Source).where(Source.sourceId == sourceId))
        return result.scalar_one_or_none()

    async def list(
        self,
        db: AsyncSession,
        *,
        tier: Optional[int] = None,
        sourceType: Optional[str] = None,
        active: Optional[bool] = None,
        page: int = 1,
        pageSize: int = 20,
    ) -> tuple[List[Source], int]:
        """
        分页查询信源列表。

        Args:
            db: 异步数据库会话
            tier: 按层级过滤（可选）
            sourceType: 按类型过滤（可选）
            active: 按启用状态过滤（可选）
            page: 页码（从 1 开始）
            pageSize: 每页大小

        Returns:
            tuple[List[Source], int]: (信源列表, 总数)
        """
        # 构建查询条件
        conditions = []
        if tier is not None:
            conditions.append(Source.tier == tier)
        if sourceType is not None:
            conditions.append(Source.sourceType == sourceType)
        if active is not None:
            conditions.append(Source.active == active)

        # 查询总数
        countStmt = select(func.count()).select_from(Source)
        if conditions:
            countStmt = countStmt.where(*conditions)
        totalResult = await db.execute(countStmt)
        total = totalResult.scalar_one()

        # 查询分页数据
        offset = (page - 1) * pageSize
        listStmt = select(Source).order_by(Source.tier, Source.sourceName)
        if conditions:
            listStmt = listStmt.where(*conditions)
        listStmt = listStmt.offset(offset).limit(pageSize)

        result = await db.execute(listStmt)
        items = list(result.scalars().all())

        return items, total

    async def update(
        self,
        db: AsyncSession,
        sourceId: str,
        *,
        updateData: Dict[str, Any],
    ) -> Optional[Source]:
        """
        更新信源信息。

        Args:
            db: 异步数据库会话
            sourceId: 信源 ID
            updateData: 要更新的字段字典

        Returns:
            Optional[Source]: 更新后的信源对象，不存在则返回 None
        """
        # 过滤 None 值，仅更新提供的字段
        filteredData = {k: v for k, v in updateData.items() if v is not None}
        if not filteredData:
            return await self.getById(db, sourceId)

        stmt = (
            update(Source)
            .where(Source.sourceId == sourceId)
            .values(**filteredData)
            .returning(Source)
        )
        result = await db.execute(stmt)
        await db.flush()
        return result.scalar_one_or_none()

    async def delete(self, db: AsyncSession, sourceId: str) -> bool:
        """
        删除信源。

        Args:
            db: 异步数据库会话
            sourceId: 信源 ID

        Returns:
            bool: True 表示删除成功，False 表示信源不存在
        """
        stmt = delete(Source).where(Source.sourceId == sourceId)
        result = await db.execute(stmt)
        await db.flush()
        return result.rowcount > 0

    async def upsert(
        self,
        db: AsyncSession,
        *,
        sourceId: str,
        sourceName: str,
        sourceType: str,
        tier: int,
        url: Optional[str] = None,
        authorityScore: float = 0.7,
        reliabilityScore: float = 0.7,
        fetchInterval: int = 3600,
        active: bool = True,
        config: Optional[Dict[str, Any]] = None,
    ) -> tuple[Source, bool]:
        """
        插入或更新信源（PostgreSQL ON CONFLICT 语义）。

        用于从 source_config.yaml 同步配置到数据库。
        如果 sourceId 已存在，则更新除 sourceId 外的所有字段；
        如果不存在，则插入新记录。

        Args:
            db: 异步数据库会话
            sourceId: 全局唯一信源 ID
            其他参数同 create 方法

        Returns:
            tuple[Source, bool]: (信源对象, 是否为新增)
                True 表示新增，False 表示更新
        """
        # 先检查是否存在
        existing = await self.getById(db, sourceId)
        isInsert = existing is None

        # 使用 PostgreSQL 原生 upsert
        stmt = (
            pg_insert(Source)
            .values(
                sourceId=sourceId,
                sourceName=sourceName,
                sourceType=sourceType,
                tier=tier,
                url=url,
                authorityScore=authorityScore,
                reliabilityScore=reliabilityScore,
                fetchInterval=fetchInterval,
                active=active,
                config=config,
            )
            .on_conflict_do_update(
                index_elements=["sourceId"],
                set_={
                    "sourceName": sourceName,
                    "sourceType": sourceType,
                    "tier": tier,
                    "url": url,
                    "authorityScore": authorityScore,
                    "reliabilityScore": reliabilityScore,
                    "fetchInterval": fetchInterval,
                    "active": active,
                    "config": config,
                },
            )
            .returning(Source)
        )
        result = await db.execute(stmt)
        await db.flush()
        source = result.scalar_one()
        return source, isInsert

    async def updateLastFetched(
        self,
        db: AsyncSession,
        sourceId: str,
        fetchedAt: Optional[datetime] = None,
    ) -> Optional[Source]:
        """
        更新信源的最后抓取时间。

        由 Ingest Worker 在每次抓取后调用。

        Args:
            db: 异步数据库会话
            sourceId: 信源 ID
            fetchedAt: 抓取时间，默认为当前时间

        Returns:
            Optional[Source]: 更新后的信源对象
        """
        if fetchedAt is None:
            fetchedAt = datetime.utcnow()

        stmt = (
            update(Source)
            .where(Source.sourceId == sourceId)
            .values(lastFetchedAt=fetchedAt)
            .returning(Source)
        )
        result = await db.execute(stmt)
        await db.flush()
        return result.scalar_one_or_none()

    async def updateScores(
        self,
        db: AsyncSession,
        sourceId: str,
        *,
        authorityScore: Optional[float] = None,
        reliabilityScore: Optional[float] = None,
    ) -> Optional[Source]:
        """
        更新信源的权威性和可靠性评分。

        由 Layer 5 Feedback Loop 在信源准确率评估后调用。

        Args:
            db: 异步数据库会话
            sourceId: 信源 ID
            authorityScore: 新的权威性评分（可选）
            reliabilityScore: 新的可靠性评分（可选）

        Returns:
            Optional[Source]: 更新后的信源对象
        """
        updateData: Dict[str, Any] = {}
        if authorityScore is not None:
            updateData["authorityScore"] = authorityScore
        if reliabilityScore is not None:
            updateData["reliabilityScore"] = reliabilityScore

        if not updateData:
            return await self.getById(db, sourceId)

        return await self.update(db, sourceId, updateData=updateData)

    async def getActiveByTier(self, db: AsyncSession, tier: int) -> List[Source]:
        """
        获取指定层级的所有启用信源。

        由 Ingest Worker 调度时使用。

        Args:
            db: 异步数据库会话
            tier: 信源层级 (1/2/3)

        Returns:
            List[Source]: 启用的信源列表
        """
        stmt = (
            select(Source)
            .where(Source.tier == tier, Source.active == True)
            .order_by(Source.fetchInterval)
        )
        result = await db.execute(stmt)
        return list(result.scalars().all())


# 全局 CRUD 单例
sourceCrud = SourceCrud()
