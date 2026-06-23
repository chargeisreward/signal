"""
S3 Service — Ingest Worker

调度信源适配器抓取数据，将结果写入 raw_items 表。

职责：
  - 从数据库读取启用的信源列表
  - 根据信源类型选择适配器
  - 调用适配器 fetch() 方法
  - 将 RawItemData 转换为 RawItem ORM 模型并写入数据库
  - 更新信源的 lastFetchedAt
  - 支持按 tier 批量抓取
  - 支持单信源抓取

Ingest Worker 不负责信号提取和评分，只负责原始数据采集。
"""

import asyncio
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.db.models import Source, RawItem
from src.adapters import getAdapter, AdapterResult
from src.adapters.base import RawItemData
import structlog

logger = structlog.get_logger(__name__)


class IngestWorker:
    """
    信源采集 Worker。

    负责调度适配器抓取信源数据并写入数据库。
    """

    def __init__(
        self,
        *,
        maxConcurrent: int = 5,
        rateLimitPerSecond: float = 1.0,
    ):
        """
        初始化 Ingest Worker。

        Args:
            maxConcurrent: 最大并发抓取数
            rateLimitPerSecond: 每秒最大请求数（传递给适配器）
        """
        self.maxConcurrent = maxConcurrent
        self.rateLimitPerSecond = rateLimitPerSecond
        self._semaphore = asyncio.Semaphore(maxConcurrent)

    async def ingestSource(
        self,
        db: AsyncSession,
        sourceId: str,
    ) -> AdapterResult:
        """
        抓取单个信源。

        流程：
          1. 从数据库读取信源配置
          2. 选择适配器
          3. 调用 fetch() 抓取数据
          4. 将 RawItemData 写入 raw_items 表（去重）
          5. 更新信源的 lastFetchedAt

        Args:
            db: 异步数据库会话
            sourceId: 信源 ID

        Returns:
            AdapterResult: 抓取结果
        """
        # 读取信源
        result = await db.execute(select(Source).where(Source.sourceId == sourceId))
        source = result.scalar_one_or_none()
        if source is None:
            logger.error("source_not_found", sourceId=sourceId)
            return AdapterResult(errors=[f"信源不存在: {sourceId}"], errorCount=1)

        if not source.active:
            logger.info("source_inactive_skip", sourceId=sourceId)
            return AdapterResult(errors=[f"信源未启用: {sourceId}"], errorCount=1)

        # 获取适配器类型
        sourceConfig = source.config or {}
        adapterType = sourceConfig.get("adapter", "rss")

        try:
            # 获取适配器实例
            adapter = getAdapter(adapterType, rateLimitPerSecond=self.rateLimitPerSecond)

            # 抓取数据
            async with self._semaphore:
                fetchResult = await adapter.fetch(
                    sourceId=sourceId,
                    sourceConfig=sourceConfig,
                    lastFetchedAt=source.lastFetchedAt,
                )

            # 写入数据库
            if fetchResult.items:
                inserted, skipped = await self._saveRawItems(db, sourceId, fetchResult.items)
                fetchResult.newCount = inserted
                fetchResult.skippedCount += skipped

            # 更新信源最后抓取时间
            source.lastFetchedAt = datetime.now(timezone.utc)
            await db.flush()

            logger.info(
                "ingest_source_done",
                sourceId=sourceId,
                sourceName=source.sourceName,
                adapter=adapterType,
                total=fetchResult.totalCount,
                new=fetchResult.newCount,
                skipped=fetchResult.skippedCount,
                errors=fetchResult.errorCount,
                durationMs=fetchResult.durationMs,
            )

            return fetchResult

        except Exception as e:
            logger.error(
                "ingest_source_error",
                sourceId=sourceId,
                error=str(e),
            )
            return AdapterResult(errors=[f"抓取失败: {e}"], errorCount=1)

    async def ingestByTier(
        self,
        db: AsyncSession,
        tier: int,
    ) -> List[Dict[str, Any]]:
        """
        按层级批量抓取所有启用的信源。

        Args:
            db: 异步数据库会话
            tier: 信源层级 (1/2/3)

        Returns:
            List[Dict[str, Any]]: 每个信源的抓取结果摘要
        """
        # 查询该层级所有启用的信源
        result = await db.execute(
            select(Source.sourceId, Source.sourceName).where(
                Source.tier == tier,
                Source.active == True,
            )
        )
        sources = result.all()

        logger.info("ingest_tier_start", tier=tier, sourceCount=len(sources))

        results = []
        for sourceId, sourceName in sources:
            try:
                fetchResult = await self.ingestSource(db, sourceId)
                results.append({
                    "sourceId": sourceId,
                    "sourceName": sourceName,
                    "total": fetchResult.totalCount,
                    "new": fetchResult.newCount,
                    "skipped": fetchResult.skippedCount,
                    "errors": fetchResult.errorCount,
                    "durationMs": fetchResult.durationMs,
                })
            except Exception as e:
                results.append({
                    "sourceId": sourceId,
                    "sourceName": sourceName,
                    "error": str(e),
                    "total": 0,
                    "new": 0,
                    "skipped": 0,
                    "errors": 1,
                })

        logger.info("ingest_tier_done", tier=tier, sourceCount=len(sources))
        return results

    async def ingestAll(self, db: AsyncSession) -> List[Dict[str, Any]]:
        """
        抓取所有启用的信源（所有层级）。

        按 Tier 1 → Tier 2 → Tier 3 顺序抓取。

        Args:
            db: 异步数据库会话

        Returns:
            List[Dict[str, Any]]: 每个信源的抓取结果摘要
        """
        allResults = []
        for tier in (1, 2, 3):
            tierResults = await self.ingestByTier(db, tier)
            allResults.extend(tierResults)
        return allResults

    async def _saveRawItems(
        self,
        db: AsyncSession,
        sourceId: str,
        items: List[RawItemData],
    ) -> tuple[int, int]:
        """
        将 RawItemData 列表写入 raw_items 表。

        使用 ON CONFLICT (hash) DO NOTHING 实现去重：
          - 如果 hash 已存在，跳过（不更新）
          - 如果 hash 不存在，插入新记录

        Args:
            db: 异步数据库会话
            sourceId: 信源 ID
            items: 原始内容数据列表

        Returns:
            tuple[int, int]: (插入数, 跳过数)
        """
        inserted = 0
        skipped = 0

        for item in items:
            try:
                stmt = (
                    pg_insert(RawItem)
                    .values(
                        sourceId=sourceId,
                        title=item.title,
                        content=item.content,
                        url=item.url,
                        author=item.author,
                        publishedAt=item.publishedAt,
                        fetchedAt=item.fetchedAt,
                        hash=item.hash,
                        processed=False,
                        meta=item.meta,
                    )
                    .on_conflict_do_nothing(index_elements=["hash"])
                    .returning(RawItem.rawItemId)
                )
                result = await db.execute(stmt)
                row = result.scalar_one_or_none()
                if row is not None:
                    inserted += 1
                else:
                    skipped += 1
            except Exception as e:
                logger.warning(
                    "save_raw_item_error",
                    sourceId=sourceId,
                    hash=item.hash,
                    error=str(e),
                )
                skipped += 1

        await db.flush()
        return inserted, skipped


# 全局 Worker 单例
ingestWorker = IngestWorker()
