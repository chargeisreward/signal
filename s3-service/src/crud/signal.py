"""
S3 Service — 信号 CRUD 操作

提供 Signal 表的数据库操作方法，包括：
  - create: 创建信号
  - getById: 根据 ID 查询信号
  - list: 分页查询信号列表（支持多维度过滤）
  - getBySource: 按信源查询信号
  - getByCompany: 按公司查询信号
  - getByMetric: 按指标查询信号
  - getUnprocessed: 获取未处理的 RawItem（供 Extract Agent 批量提取）
  - markProcessed: 标记 RawItem 已处理
  - count: 统计信号数量
"""

from datetime import datetime
from typing import Optional, List, Dict, Any, Tuple
from sqlalchemy import select, func, update, delete, and_
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import Signal, RawItem


class SignalCrud:
    """
    信号 CRUD 操作类。

    所有方法均为异步，接受 AsyncSession 参数。
    调用方负责会话的提交和回滚（getDb 依赖会自动处理）。
    """

    async def create(
        self,
        db: AsyncSession,
        *,
        sourceId: str,
        metric: str,
        direction: str,
        signalType: str,
        confidence: float,
        timestamp: datetime,
        rawItemId: Optional[str] = None,
        company: Optional[str] = None,
        region: Optional[str] = None,
        meta: Optional[Dict[str, Any]] = None,
        embedding: Optional[List[float]] = None,
    ) -> Signal:
        """
        创建新信号。

        Args:
            db: 异步数据库会话
            sourceId: 信源 ID
            metric: 指标或事件描述
            direction: 方向 (expansion/contraction/neutral/unclear)
            signalType: 信号类型 (supply/demand/tech/pricing/policy/financial)
            confidence: LLM 置信度 (0-1)
            timestamp: 信号发生时间
            rawItemId: 关联的 RawItem ID
            company: 相关公司名称
            region: 相关区域
            meta: 元数据（含 value/magnitude/entities/tags 等）
            embedding: 语义向量（1536 维，用于去重和检索）

        Returns:
            Signal: 创建后的信号对象
        """
        signal = Signal(
            sourceId=sourceId,
            metric=metric,
            direction=direction,
            signalType=signalType,
            confidence=confidence,
            timestamp=timestamp,
            rawItemId=rawItemId,
            company=company,
            region=region,
            meta=meta,
            embedding=embedding,
        )
        db.add(signal)
        await db.flush()
        await db.refresh(signal)
        return signal

    async def createWithEmbedding(
        self,
        db: AsyncSession,
        *,
        sourceId: str,
        metric: str,
        direction: str,
        signalType: str,
        confidence: float,
        timestamp: datetime,
        rawItemId: Optional[str] = None,
        company: Optional[str] = None,
        region: Optional[str] = None,
        meta: Optional[Dict[str, Any]] = None,
        embedding: Optional[List[float]] = None,
    ) -> Signal:
        """
        创建带 embedding 的新信号（去重模块专用）。

        与 create 方法功能相同，但语义上明确表示用于去重流程。
        embedding 参数会被写入 signals.embedding 字段。

        Args:
            db: 异步数据库会话
            sourceId: 信源 ID
            metric: 指标或事件描述
            direction: 方向
            signalType: 信号类型
            confidence: LLM 置信度
            timestamp: 信号发生时间
            rawItemId: 关联的 RawItem ID
            company: 相关公司名称
            region: 相关区域
            meta: 元数据
            embedding: 1536 维语义向量

        Returns:
            Signal: 创建后的信号对象
        """
        return await self.create(
            db,
            sourceId=sourceId,
            metric=metric,
            direction=direction,
            signalType=signalType,
            confidence=confidence,
            timestamp=timestamp,
            rawItemId=rawItemId,
            company=company,
            region=region,
            meta=meta,
            embedding=embedding,
        )

    async def findSimilar(
        self,
        db: AsyncSession,
        embedding: List[float],
        *,
        threshold: float = 0.92,
        limit: int = 5,
        metric: Optional[str] = None,
        company: Optional[str] = None,
    ) -> List[Tuple[Signal, float]]:
        """
        查询与给定 embedding 相似的信号（pgvector 余弦相似度）。

        使用 pgvector 的 cosine distance 操作符 `<=>`，
        similarity = 1 - cosine_distance。
        similarity >= threshold 的信号视为重复。

        Args:
            db: 异步数据库会话
            embedding: 查询向量（1536 维）
            threshold: 相似度阈值（默认 0.92）
            limit: 返回上限
            metric: 可选，限定相同 metric 模糊匹配
            company: 可选，限定相同公司

        Returns:
            List[Tuple[Signal, float]]: (信号对象, 相似度) 列表，按相似度降序
        """
        # 构建查询：使用 pgvector 的 cosine distance
        # Signal.embedding.cosine_distance(embedding) 返回距离（0=完全相同，2=完全相反）
        # similarity = 1 - distance
        distance = Signal.embedding.cosine_distance(embedding)

        stmt = (
            select(Signal, distance.label("dist"))
            .where(Signal.embedding.isnot(None))
            .order_by("dist")
            .limit(limit)
        )

        # 可选：限定相同 metric 或公司（提升去重精度）
        if metric is not None:
            stmt = stmt.where(Signal.metric.ilike(f"%{metric}%"))
        if company is not None:
            stmt = stmt.where(Signal.company == company)

        result = await db.execute(stmt)

        # 过滤相似度 >= threshold 的结果
        similar: List[Tuple[Signal, float]] = []
        for row in result:
            signal = row[0]
            dist = row[1]
            similarity = 1.0 - float(dist)
            if similarity >= threshold:
                similar.append((signal, similarity))
            else:
                break  # 已按距离升序排列，后续相似度更低

        return similar

    async def getById(self, db: AsyncSession, signalId: str) -> Optional[Signal]:
        """
        根据 ID 查询信号。

        Args:
            db: 异步数据库会话
            signalId: 信号 ID

        Returns:
            Optional[Signal]: 信号对象，不存在则返回 None
        """
        result = await db.execute(select(Signal).where(Signal.signalId == signalId))
        return result.scalar_one_or_none()

    async def list(
        self,
        db: AsyncSession,
        *,
        sourceId: Optional[str] = None,
        company: Optional[str] = None,
        signalType: Optional[str] = None,
        direction: Optional[str] = None,
        region: Optional[str] = None,
        startTime: Optional[datetime] = None,
        endTime: Optional[datetime] = None,
        minConfidence: Optional[float] = None,
        page: int = 1,
        pageSize: int = 20,
    ) -> tuple[List[Signal], int]:
        """
        分页查询信号列表（支持多维度过滤）。

        Args:
            db: 异步数据库会话
            sourceId: 按信源过滤
            company: 按公司过滤（模糊匹配）
            signalType: 按信号类型过滤
            direction: 按方向过滤
            region: 按区域过滤
            startTime: 起始时间
            endTime: 结束时间
            minConfidence: 最低置信度
            page: 页码（从 1 开始）
            pageSize: 每页大小

        Returns:
            tuple[List[Signal], int]: (信号列表, 总数)
        """
        conditions = []
        if sourceId is not None:
            conditions.append(Signal.sourceId == sourceId)
        if company is not None:
            conditions.append(Signal.company.ilike(f"%{company}%"))
        if signalType is not None:
            conditions.append(Signal.signalType == signalType)
        if direction is not None:
            conditions.append(Signal.direction == direction)
        if region is not None:
            conditions.append(Signal.region == region)
        if startTime is not None:
            conditions.append(Signal.timestamp >= startTime)
        if endTime is not None:
            conditions.append(Signal.timestamp <= endTime)
        if minConfidence is not None:
            conditions.append(Signal.confidence >= minConfidence)

        # 查询总数
        countStmt = select(func.count()).select_from(Signal)
        if conditions:
            countStmt = countStmt.where(*conditions)
        totalResult = await db.execute(countStmt)
        total = totalResult.scalar_one()

        # 查询分页数据
        offset = (page - 1) * pageSize
        listStmt = select(Signal).order_by(Signal.timestamp.desc())
        if conditions:
            listStmt = listStmt.where(*conditions)
        listStmt = listStmt.offset(offset).limit(pageSize)

        result = await db.execute(listStmt)
        items = list(result.scalars().all())

        return items, total

    async def getBySource(
        self,
        db: AsyncSession,
        sourceId: str,
        *,
        limit: int = 50,
    ) -> List[Signal]:
        """
        按信源查询信号。

        Args:
            db: 异步数据库会话
            sourceId: 信源 ID
            limit: 返回上限

        Returns:
            List[Signal]: 信号列表
        """
        stmt = (
            select(Signal)
            .where(Signal.sourceId == sourceId)
            .order_by(Signal.timestamp.desc())
            .limit(limit)
        )
        result = await db.execute(stmt)
        return list(result.scalars().all())

    async def getByCompany(
        self,
        db: AsyncSession,
        company: str,
        *,
        limit: int = 50,
    ) -> List[Signal]:
        """
        按公司查询信号（模糊匹配）。

        Args:
            db: 异步数据库会话
            company: 公司名称关键词
            limit: 返回上限

        Returns:
            List[Signal]: 信号列表
        """
        stmt = (
            select(Signal)
            .where(Signal.company.ilike(f"%{company}%"))
            .order_by(Signal.timestamp.desc())
            .limit(limit)
        )
        result = await db.execute(stmt)
        return list(result.scalars().all())

    async def getByMetric(
        self,
        db: AsyncSession,
        metric: str,
        *,
        limit: int = 50,
    ) -> List[Signal]:
        """
        按指标查询信号（模糊匹配）。

        Args:
            db: 异步数据库会话
            metric: 指标关键词
            limit: 返回上限

        Returns:
            List[Signal]: 信号列表
        """
        stmt = (
            select(Signal)
            .where(Signal.metric.ilike(f"%{metric}%"))
            .order_by(Signal.timestamp.desc())
            .limit(limit)
        )
        result = await db.execute(stmt)
        return list(result.scalars().all())

    async def getUnprocessedRawItems(
        self,
        db: AsyncSession,
        *,
        sourceId: Optional[str] = None,
        limit: int = 10,
    ) -> List[RawItem]:
        """
        获取未处理的 RawItem 列表。

        供 Extract Agent 批量提取使用。

        Args:
            db: 异步数据库会话
            sourceId: 指定信源 ID（可选）
            limit: 返回上限

        Returns:
            List[RawItem]: 未处理的 RawItem 列表
        """
        stmt = (
            select(RawItem)
            .where(RawItem.processed == False)
            .order_by(RawItem.fetchedAt.desc())
            .limit(limit)
        )
        if sourceId is not None:
            stmt = stmt.where(RawItem.sourceId == sourceId)

        result = await db.execute(stmt)
        return list(result.scalars().all())

    async def markProcessed(
        self,
        db: AsyncSession,
        rawItemId: str,
    ) -> bool:
        """
        标记 RawItem 为已处理。

        Args:
            db: 异步数据库会话
            rawItemId: RawItem ID

        Returns:
            bool: True 表示标记成功
        """
        stmt = (
            update(RawItem)
            .where(RawItem.rawItemId == rawItemId)
            .values(processed=True)
        )
        result = await db.execute(stmt)
        await db.flush()
        return result.rowcount > 0

    async def count(
        self,
        db: AsyncSession,
        *,
        sourceId: Optional[str] = None,
        signalType: Optional[str] = None,
    ) -> int:
        """
        统计信号数量。

        Args:
            db: 异步数据库会话
            sourceId: 按信源过滤
            signalType: 按类型过滤

        Returns:
            int: 信号总数
        """
        stmt = select(func.count()).select_from(Signal)
        conditions = []
        if sourceId is not None:
            conditions.append(Signal.sourceId == sourceId)
        if signalType is not None:
            conditions.append(Signal.signalType == signalType)
        if conditions:
            stmt = stmt.where(*conditions)

        result = await db.execute(stmt)
        return result.scalar_one()

    async def delete(self, db: AsyncSession, signalId: str) -> bool:
        """
        删除信号。

        Args:
            db: 异步数据库会话
            signalId: 信号 ID

        Returns:
            bool: True 表示删除成功
        """
        stmt = delete(Signal).where(Signal.signalId == signalId)
        result = await db.execute(stmt)
        await db.flush()
        return result.rowcount > 0


# 全局 CRUD 单例
signalCrud = SignalCrud()
