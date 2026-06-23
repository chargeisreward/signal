"""
S3 Service — 信源管理 API

提供信源的 CRUD 接口和配置同步接口：
  - POST   /api/v1/sources          创建信源
  - GET    /api/v1/sources          查询信源列表（支持过滤+分页）
  - GET    /api/v1/sources/{id}     查询单个信源
  - PATCH  /api/v1/sources/{id}     更新信源
  - DELETE /api/v1/sources/{id}     删除信源
  - POST   /api/v1/sources/import   从 YAML 配置文件批量导入
  - POST   /api/v1/sources/{id}/fetch  标记信源已抓取（更新 lastFetchedAt）
  - POST   /api/v1/sources/{id}/ingest  触发单信源抓取
  - POST   /api/v1/sources/ingest/tier/{tier}  按层级批量抓取
  - GET    /api/v1/sources/health   健康检查
"""

from typing import Optional, List, Dict, Any
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.database import getDb
from src.crud.source import sourceCrud
from src.core.sourceLoader import sourceLoader
from src.workers.ingest_worker import ingestWorker
from src.schemas.source import (
    SourceCreate,
    SourceUpdate,
    SourceResponse,
    SourceListResponse,
    SourceBatchImportResponse,
)

router = APIRouter(prefix="/api/v1/sources", tags=["sources"])


# =============================================================================
# 健康检查
# =============================================================================
@router.get("/health", summary="信源模块健康检查")
async def healthCheck():
    """
    健康检查接口。

    Returns:
        dict: 健康状态
    """
    return {"status": "ok", "module": "sources"}


# =============================================================================
# CRUD 接口
# =============================================================================
@router.post(
    "",
    response_model=SourceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="创建信源",
)
async def createSource(
    payload: SourceCreate,
    db: AsyncSession = Depends(getDb),
) -> SourceResponse:
    """
    创建新信源。

    Args:
        payload: 信源创建请求体
        db: 数据库会话（自动注入）

    Returns:
        SourceResponse: 创建后的信源

    Raises:
        HTTPException 409: sourceId 已存在
    """
    # 检查 sourceId 是否已存在
    existing = await sourceCrud.getById(db, payload.sourceId)
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"信源已存在: {payload.sourceId}",
        )

    source = await sourceCrud.create(
        db,
        sourceId=payload.sourceId,
        sourceName=payload.sourceName,
        sourceType=payload.sourceType,
        tier=payload.tier,
        url=payload.url,
        authorityScore=payload.authorityScore,
        reliabilityScore=payload.reliabilityScore,
        fetchInterval=payload.fetchInterval,
        active=payload.active,
        config=payload.config,
    )
    return SourceResponse.model_validate(source)


@router.get(
    "",
    response_model=SourceListResponse,
    summary="查询信源列表",
)
async def listSources(
    tier: Optional[int] = Query(None, ge=1, le=3, description="按层级过滤"),
    sourceType: Optional[str] = Query(None, description="按类型过滤"),
    active: Optional[bool] = Query(None, description="按启用状态过滤"),
    page: int = Query(1, ge=1, description="页码"),
    pageSize: int = Query(20, ge=1, le=100, description="每页大小"),
    db: AsyncSession = Depends(getDb),
) -> SourceListResponse:
    """
    分页查询信源列表。

    支持按层级、类型、启用状态过滤。

    Args:
        tier: 信源层级 (1/2/3)
        sourceType: 信源类型 (rss/api/web/newsletter/social)
        active: 启用状态
        page: 页码（从 1 开始）
        pageSize: 每页大小
        db: 数据库会话（自动注入）

    Returns:
        SourceListResponse: 分页信源列表
    """
    items, total = await sourceCrud.list(
        db,
        tier=tier,
        sourceType=sourceType,
        active=active,
        page=page,
        pageSize=pageSize,
    )
    return SourceListResponse(
        total=total,
        items=[SourceResponse.model_validate(item) for item in items],
        page=page,
        pageSize=pageSize,
    )


@router.get(
    "/{sourceId}",
    response_model=SourceResponse,
    summary="查询单个信源",
)
async def getSource(
    sourceId: str,
    db: AsyncSession = Depends(getDb),
) -> SourceResponse:
    """
    根据 ID 查询单个信源。

    Args:
        sourceId: 信源 ID
        db: 数据库会话（自动注入）

    Returns:
        SourceResponse: 信源详情

    Raises:
        HTTPException 404: 信源不存在
    """
    source = await sourceCrud.getById(db, sourceId)
    if source is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"信源不存在: {sourceId}",
        )
    return SourceResponse.model_validate(source)


@router.patch(
    "/{sourceId}",
    response_model=SourceResponse,
    summary="更新信源",
)
async def updateSource(
    sourceId: str,
    payload: SourceUpdate,
    db: AsyncSession = Depends(getDb),
) -> SourceResponse:
    """
    更新信源信息。

    所有字段可选，仅更新提供的字段。

    Args:
        sourceId: 信源 ID
        payload: 更新请求体
        db: 数据库会话（自动注入）

    Returns:
        SourceResponse: 更新后的信源

    Raises:
        HTTPException 404: 信源不存在
    """
    existing = await sourceCrud.getById(db, sourceId)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"信源不存在: {sourceId}",
        )

    updated = await sourceCrud.update(
        db,
        sourceId,
        updateData=payload.model_dump(exclude_unset=True),
    )
    return SourceResponse.model_validate(updated)


@router.delete(
    "/{sourceId}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="删除信源",
)
async def deleteSource(
    sourceId: str,
    db: AsyncSession = Depends(getDb),
) -> None:
    """
    删除信源。

    Args:
        sourceId: 信源 ID
        db: 数据库会话（自动注入）

    Raises:
        HTTPException 404: 信源不存在
    """
    deleted = await sourceCrud.delete(db, sourceId)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"信源不存在: {sourceId}",
        )


# =============================================================================
# 批量导入接口
# =============================================================================
@router.post(
    "/import",
    response_model=SourceBatchImportResponse,
    summary="从 YAML 配置文件批量导入信源",
)
async def importSources(
    db: AsyncSession = Depends(getDb),
) -> SourceBatchImportResponse:
    """
    从 config/source_config.yaml 批量导入信源配置。

    使用 upsert 语义：存在则更新，不存在则插入。
    用于启动时初始化或手动同步配置。

    Args:
        db: 数据库会话（自动注入）

    Returns:
        SourceBatchImportResponse: 导入结果统计
    """
    try:
        total, inserted, updated, errors = await sourceLoader.syncToDb(db)
        return SourceBatchImportResponse(
            total=total,
            inserted=inserted,
            updated=updated,
            skipped=0,
            errors=errors,
        )
    except FileNotFoundError as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"配置文件不存在: {e}",
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"导入失败: {e}",
        )


# =============================================================================
# 抓取状态更新接口
# =============================================================================
@router.post(
    "/{sourceId}/fetch",
    response_model=SourceResponse,
    summary="标记信源已抓取",
)
async def markSourceFetched(
    sourceId: str,
    db: AsyncSession = Depends(getDb),
) -> SourceResponse:
    """
    更新信源的最后抓取时间。

    由 Ingest Worker 在每次抓取后调用，也可用于手动标记。

    Args:
        sourceId: 信源 ID
        db: 数据库会话（自动注入）

    Returns:
        SourceResponse: 更新后的信源

    Raises:
        HTTPException 404: 信源不存在
    """
    existing = await sourceCrud.getById(db, sourceId)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"信源不存在: {sourceId}",
        )

    updated = await sourceCrud.updateLastFetched(db, sourceId)
    return SourceResponse.model_validate(updated)


# =============================================================================
# 信源抓取接口（Ingest）
# =============================================================================
@router.post(
    "/{sourceId}/ingest",
    summary="触发单信源抓取",
)
async def ingestSource(
    sourceId: str,
    db: AsyncSession = Depends(getDb),
) -> Dict[str, Any]:
    """
    触发指定信源的数据抓取。

    调用 Ingest Worker，根据信源配置选择适配器，
    抓取原始内容并写入 raw_items 表。

    Args:
        sourceId: 信源 ID
        db: 数据库会话（自动注入）

    Returns:
        Dict[str, Any]: 抓取结果摘要

    Raises:
        HTTPException 404: 信源不存在
    """
    existing = await sourceCrud.getById(db, sourceId)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"信源不存在: {sourceId}",
        )

    result = await ingestWorker.ingestSource(db, sourceId)
    await db.commit()

    return {
        "sourceId": sourceId,
        "sourceName": existing.sourceName,
        "total": result.totalCount,
        "new": result.newCount,
        "skipped": result.skippedCount,
        "errors": result.errorCount,
        "errorDetails": result.errors,
        "durationMs": result.durationMs,
    }


@router.post(
    "/ingest/tier/{tier}",
    summary="按层级批量抓取信源",
)
async def ingestByTier(
    tier: int,
    db: AsyncSession = Depends(getDb),
) -> List[Dict[str, Any]]:
    """
    按层级批量抓取所有启用的信源。

    按 Tier 1/2/3 分层抓取，每层内并发执行。

    Args:
        tier: 信源层级 (1/2/3)
        db: 数据库会话（自动注入）

    Returns:
        List[Dict[str, Any]]: 每个信源的抓取结果摘要

    Raises:
        HTTPException 400: 层级无效
    """
    if tier not in (1, 2, 3):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"无效的层级: {tier}，应为 1/2/3",
        )

    results = await ingestWorker.ingestByTier(db, tier)
    await db.commit()

    return results


@router.post(
    "/ingest/all",
    summary="抓取所有启用的信源",
)
async def ingestAll(
    db: AsyncSession = Depends(getDb),
) -> List[Dict[str, Any]]:
    """
    抓取所有启用的信源（所有层级）。

    按 Tier 1 → Tier 2 → Tier 3 顺序抓取。

    Args:
        db: 数据库会话（自动注入）

    Returns:
        List[Dict[str, Any]]: 每个信源的抓取结果摘要
    """
    results = await ingestWorker.ingestAll(db)
    await db.commit()

    return results
