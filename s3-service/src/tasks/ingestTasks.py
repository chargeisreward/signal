"""
S3 Service — Ingest Tasks (Celery)

定义信源抓取和信号处理的 Celery 任务。

任务清单：
  - ingestTier(tier): 按 Tier 批量抓取所有启用的信源
  - ingestSource(sourceId): 抓取单个信源
  - processSource(sourceId): 抓取+提取+评分+去重完整流水线（单信源）
  - processPending(): 处理所有未处理的 raw_items
  - processRawItem(rawItemId): 处理单个 raw_item（提取+评分+去重）

设计要点：
  - Celery 任务是同步函数，内部通过 asyncio.run() 调用异步代码
  - 每个任务独立创建数据库会话，任务结束后关闭
  - 任务失败自动重试（max_retries=3, retry_delay=60s）
  - 任务返回结构化 JSON 结果，便于追踪
"""

import asyncio
import json
from typing import Any, Dict, List, Optional

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.celery_app import celeryApp
from src.db.database import asyncSessionFactory
from src.db.models import Source, RawItem
from src.workers.ingest_worker import ingestWorker
from src.core.extractAgent import extractAgent
from src.schemas.signal import ExtractResult, BatchExtractResult
import structlog

logger = structlog.get_logger(__name__)


# =============================================================================
# 辅助函数
# =============================================================================
async def _ingestTierAsync(tier: int) -> Dict[str, Any]:
    """
    异步执行 Tier 批量抓取。

    Args:
        tier: 信源层级 (1/2/3)

    Returns:
        Dict[str, Any]: 抓取结果摘要
    """
    async with asyncSessionFactory() as db:
        try:
            results = await ingestWorker.ingestByTier(db, tier)
            await db.commit()

            # 统计汇总
            totalSources = len(results)
            totalNew = sum(r.get("new", 0) for r in results)
            totalSkipped = sum(r.get("skipped", 0) for r in results)
            totalErrors = sum(r.get("errors", 0) for r in results)

            summary = {
                "tier": tier,
                "sourceCount": totalSources,
                "totalNew": totalNew,
                "totalSkipped": totalSkipped,
                "totalErrors": totalErrors,
                "details": results,
            }
            logger.info("ingest_tier_task_done", **{k: v for k, v in summary.items() if k != "details"})
            return summary
        except Exception as e:
            await db.rollback()
            logger.error("ingest_tier_task_error", tier=tier, error=str(e))
            raise


async def _ingestSourceAsync(sourceId: str) -> Dict[str, Any]:
    """
    异步执行单信源抓取。

    Args:
        sourceId: 信源 ID

    Returns:
        Dict[str, Any]: 抓取结果摘要
    """
    async with asyncSessionFactory() as db:
        try:
            result = await ingestWorker.ingestSource(db, sourceId)
            await db.commit()
            summary = {
                "sourceId": sourceId,
                "total": result.totalCount,
                "new": result.newCount,
                "skipped": result.skippedCount,
                "errors": result.errorCount,
                "durationMs": result.durationMs,
            }
            logger.info("ingest_source_task_done", **summary)
            return summary
        except Exception as e:
            await db.rollback()
            logger.error("ingest_source_task_error", sourceId=sourceId, error=str(e))
            raise


async def _processSourceAsync(sourceId: str) -> Dict[str, Any]:
    """
    异步执行单信源完整处理流水线：抓取 → 提取 → 评分 → 去重。

    Args:
        sourceId: 信源 ID

    Returns:
        Dict[str, Any]: 处理结果摘要
    """
    async with asyncSessionFactory() as db:
        try:
            # 1. 抓取
            fetchResult = await ingestWorker.ingestSource(db, sourceId)
            await db.flush()

            # 2. 批量提取+评分+去重
            batchResult: BatchExtractResult = await extractAgent.batchExtract(
                db,
                sourceId=sourceId,
                limit=100,
            )
            await db.commit()

            # 汇总去重统计
            dedupInserted = sum(
                (r.dedupStats or {}).get("inserted", 0) for r in batchResult.details
            )
            dedupDuplicates = sum(
                (r.dedupStats or {}).get("duplicates", 0) for r in batchResult.details
            )

            summary = {
                "sourceId": sourceId,
                "fetch": {
                    "total": fetchResult.totalCount,
                    "new": fetchResult.newCount,
                    "skipped": fetchResult.skippedCount,
                },
                "extract": {
                    "processed": batchResult.processed,
                    "extracted": batchResult.totalSignals,
                    "errors": batchResult.errors,
                },
                "dedupStats": {
                    "inserted": dedupInserted,
                    "duplicates": dedupDuplicates,
                },
            }
            logger.info("process_source_task_done", sourceId=sourceId)
            return summary
        except Exception as e:
            await db.rollback()
            logger.error("process_source_task_error", sourceId=sourceId, error=str(e))
            raise


async def _processPendingAsync(limit: int = 50) -> Dict[str, Any]:
    """
    异步处理所有未处理的 raw_items。

    按 sourceId 分组，对每个信源调用 extractAgent.batchExtract。

    Args:
        limit: 每个 source 处理的最大 raw_items 数

    Returns:
        Dict[str, Any]: 处理结果摘要
    """
    async with asyncSessionFactory() as db:
        try:
            # 查询所有有未处理 raw_items 的 sourceId
            stmt = (
                select(RawItem.sourceId)
                .where(RawItem.processed == False)
                .distinct()
            )
            result = await db.execute(stmt)
            sourceIds = [row[0] for row in result.all()]

            if not sourceIds:
                logger.info("process_pending_no_work")
                return {
                    "sourceCount": 0,
                    "totalProcessed": 0,
                    "totalExtracted": 0,
                    "totalErrors": 0,
                    "details": [],
                }

            details = []
            totalProcessed = 0
            totalExtracted = 0
            totalErrors = 0

            for sourceId in sourceIds:
                try:
                    batchResult: BatchExtractResult = await extractAgent.batchExtract(
                        db,
                        sourceId=sourceId,
                        limit=limit,
                    )
                    await db.commit()

                    totalProcessed += batchResult.processed
                    totalExtracted += batchResult.totalSignals
                    totalErrors += batchResult.errors

                    details.append({
                        "sourceId": sourceId,
                        "processed": batchResult.processed,
                        "extracted": batchResult.totalSignals,
                        "errors": batchResult.errors,
                    })
                except Exception as e:
                    await db.rollback()
                    logger.error("process_pending_source_error", sourceId=sourceId, error=str(e))
                    details.append({
                        "sourceId": sourceId,
                        "error": str(e),
                    })

            summary = {
                "sourceCount": len(sourceIds),
                "totalProcessed": totalProcessed,
                "totalExtracted": totalExtracted,
                "totalErrors": totalErrors,
                "details": details,
            }
            logger.info("process_pending_task_done", **{k: v for k, v in summary.items() if k != "details"})
            return summary
        except Exception as e:
            await db.rollback()
            logger.error("process_pending_task_error", error=str(e))
            raise


async def _processRawItemAsync(rawItemId: str) -> Dict[str, Any]:
    """
    异步处理单个 raw_item。

    查找 raw_item 所属的 sourceId，调用 extractAgent.batchExtract 处理该 source 的未处理项。

    Args:
        rawItemId: RawItem ID

    Returns:
        Dict[str, Any]: 处理结果摘要
    """
    async with asyncSessionFactory() as db:
        try:
            # 查询 raw_item
            result = await db.execute(
                select(RawItem.sourceId).where(RawItem.rawItemId == rawItemId)
            )
            row = result.scalar_one_or_none()
            if row is None:
                return {"rawItemId": rawItemId, "error": "raw_item 不存在"}

            sourceId = row
            batchResult: BatchExtractResult = await extractAgent.batchExtract(
                db,
                sourceId=sourceId,
                limit=1,
            )
            await db.commit()

            return {
                "rawItemId": rawItemId,
                "sourceId": sourceId,
                "processed": batchResult.processed,
                "extracted": batchResult.totalSignals,
                "errors": batchResult.errors,
            }
        except Exception as e:
            await db.rollback()
            logger.error("process_raw_item_error", rawItemId=rawItemId, error=str(e))
            raise


# =============================================================================
# Celery 任务定义
# =============================================================================
@celeryApp.task(
    name="src.tasks.ingestTasks.ingestTier",
    bind=True,
    max_retries=3,
    default_retry_delay=60,
    acks_late=True,
)
def ingestTier(self, tier: int) -> Dict[str, Any]:
    """
    Celery 任务：按 Tier 批量抓取所有启用的信源。

    Args:
        tier: 信源层级 (1/2/3)

    Returns:
        Dict[str, Any]: 抓取结果摘要
    """
    try:
        return asyncio.run(_ingestTierAsync(tier))
    except Exception as exc:
        logger.error("ingest_tier_retry", tier=tier, error=str(exc))
        raise self.retry(exc=exc)


@celeryApp.task(
    name="src.tasks.ingestTasks.ingestSource",
    bind=True,
    max_retries=3,
    default_retry_delay=60,
    acks_late=True,
)
def ingestSource(self, sourceId: str) -> Dict[str, Any]:
    """
    Celery 任务：抓取单个信源。

    Args:
        sourceId: 信源 ID

    Returns:
        Dict[str, Any]: 抓取结果摘要
    """
    try:
        return asyncio.run(_ingestSourceAsync(sourceId))
    except Exception as exc:
        logger.error("ingest_source_retry", sourceId=sourceId, error=str(exc))
        raise self.retry(exc=exc)


@celeryApp.task(
    name="src.tasks.ingestTasks.processSource",
    bind=True,
    max_retries=3,
    default_retry_delay=60,
    acks_late=True,
)
def processSource(self, sourceId: str) -> Dict[str, Any]:
    """
    Celery 任务：单信源完整处理流水线（抓取→提取→评分→去重）。

    Args:
        sourceId: 信源 ID

    Returns:
        Dict[str, Any]: 处理结果摘要
    """
    try:
        return asyncio.run(_processSourceAsync(sourceId))
    except Exception as exc:
        logger.error("process_source_retry", sourceId=sourceId, error=str(exc))
        raise self.retry(exc=exc)


@celeryApp.task(
    name="src.tasks.ingestTasks.processPending",
    bind=True,
    max_retries=3,
    default_retry_delay=60,
    acks_late=True,
)
def processPending(self, limit: int = 50) -> Dict[str, Any]:
    """
    Celery 任务：处理所有未处理的 raw_items。

    Args:
        limit: 每个 source 处理的最大 raw_items 数

    Returns:
        Dict[str, Any]: 处理结果摘要
    """
    try:
        return asyncio.run(_processPendingAsync(limit))
    except Exception as exc:
        logger.error("process_pending_retry", error=str(exc))
        raise self.retry(exc=exc)


@celeryApp.task(
    name="src.tasks.ingestTasks.processRawItem",
    bind=True,
    max_retries=3,
    default_retry_delay=60,
    acks_late=True,
)
def processRawItem(self, rawItemId: str) -> Dict[str, Any]:
    """
    Celery 任务：处理单个 raw_item。

    Args:
        rawItemId: RawItem ID

    Returns:
        Dict[str, Any]: 处理结果摘要
    """
    try:
        return asyncio.run(_processRawItemAsync(rawItemId))
    except Exception as exc:
        logger.error("process_raw_item_retry", rawItemId=rawItemId, error=str(exc))
        raise self.retry(exc=exc)
