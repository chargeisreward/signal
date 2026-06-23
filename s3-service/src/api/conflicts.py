"""
S3 Service — 冲突信号 API 路由

提供冲突信号相关的 REST API 接口：
  - GET /api/v1/conflicts: 查询冲突列表（分页+多维度过滤）
  - GET /api/v1/conflicts/stats: 冲突统计
  - GET /api/v1/conflicts/unresolved: 获取未解决冲突
  - GET /api/v1/conflicts/{conflictId}: 查询单个冲突
  - POST /api/v1/conflicts/{conflictId}/resolve: 解决冲突
  - GET /api/v1/conflicts/health: 健康检查
"""

from datetime import datetime
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func

from src.db.database import getDb
from src.crud.conflict import conflictCrud
from src.db.models import SignalConflict
from src.schemas.conflict import (
    ConflictResponse,
    ConflictListResponse,
    ConflictStats,
    ResolveRequest,
)

import structlog

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/v1/conflicts", tags=["conflicts"])


# =============================================================================
# 健康检查
# =============================================================================
@router.get("/health")
async def health():
    """
    冲突服务健康检查。

    Returns:
        dict: 健康状态
    """
    return {
        "status": "ok",
        "service": "s3-conflicts",
    }


# =============================================================================
# 冲突查询
# =============================================================================
@router.get("", response_model=ConflictListResponse)
async def listConflicts(
    metric: Optional[str] = Query(None, description="按指标过滤（模糊匹配）"),
    conflictType: Optional[str] = Query(None, description="按冲突类型过滤: direction/magnitude/timing"),
    resolved: Optional[bool] = Query(None, description="按解决状态过滤"),
    minSeverity: Optional[float] = Query(None, ge=0.0, le=1.0, description="最低严重度"),
    page: int = Query(1, ge=1, description="页码"),
    pageSize: int = Query(20, ge=1, le=100, description="每页大小"),
    db: AsyncSession = Depends(getDb),
):
    """
    查询冲突列表（分页+多维度过滤）。

    Args:
        各过滤参数
        page: 页码
        pageSize: 每页大小
        db: 数据库会话

    Returns:
        ConflictListResponse: 冲突列表
    """
    items, total = await conflictCrud.list(
        db,
        metric=metric,
        conflictType=conflictType,
        resolved=resolved,
        minSeverity=minSeverity,
        page=page,
        pageSize=pageSize,
    )

    return ConflictListResponse(
        total=total,
        items=[ConflictResponse.model_validate(item) for item in items],
        page=page,
        pageSize=pageSize,
    )


@router.get("/stats", response_model=ConflictStats)
async def conflictStats(
    db: AsyncSession = Depends(getDb),
):
    """
    冲突统计信息。

    Args:
        db: 数据库会话

    Returns:
        ConflictStats: 冲突统计
    """
    totalCount = await conflictCrud.count(db)
    unresolvedCount = await conflictCrud.count(db, resolved=False)
    resolvedCount = await conflictCrud.count(db, resolved=True)

    # 按类型统计
    byType = {}
    for ct in ["direction", "magnitude", "timing"]:
        result = await db.execute(
            select(func.count()).select_from(SignalConflict)
            .where(SignalConflict.conflictType == ct)
        )
        byType[ct] = result.scalar_one()

    return ConflictStats(
        total=totalCount,
        unresolved=unresolvedCount,
        resolved=resolvedCount,
        byType=byType,
    )


@router.get("/unresolved", response_model=list[ConflictResponse])
async def getUnresolvedConflicts(
    limit: int = Query(50, ge=1, le=200, description="返回上限"),
    db: AsyncSession = Depends(getDb),
):
    """
    获取未解决的冲突列表。

    Args:
        limit: 返回上限
        db: 数据库会话

    Returns:
        list[ConflictResponse]: 未解决冲突列表
    """
    items = await conflictCrud.getUnresolved(db, limit=limit)
    return [ConflictResponse.model_validate(item) for item in items]


@router.get("/{conflictId}", response_model=ConflictResponse)
async def getConflict(
    conflictId: str,
    db: AsyncSession = Depends(getDb),
):
    """
    查询单个冲突。

    Args:
        conflictId: 冲突 ID
        db: 数据库会话

    Returns:
        ConflictResponse: 冲突详情
    """
    conflict = await conflictCrud.getById(db, conflictId)
    if conflict is None:
        raise HTTPException(status_code=404, detail=f"Conflict not found: {conflictId}")

    return ConflictResponse.model_validate(conflict)


@router.post("/{conflictId}/resolve", response_model=ConflictResponse)
async def resolveConflict(
    conflictId: str,
    request: ResolveRequest,
    db: AsyncSession = Depends(getDb),
):
    """
    解决冲突。

    Args:
        conflictId: 冲突 ID
        request: 解决请求（含 resolution）
        db: 数据库会话

    Returns:
        ConflictResponse: 更新后的冲突详情
    """
    # 验证 resolution 值
    validResolutions = {"signal_a_wins", "signal_b_wins", "both_uncertain"}
    if request.resolution not in validResolutions:
        raise HTTPException(
            status_code=400,
            detail=f"resolution 必须是 {validResolutions} 之一，得到: {request.resolution}"
        )

    # 检查冲突是否存在
    conflict = await conflictCrud.getById(db, conflictId)
    if conflict is None:
        raise HTTPException(status_code=404, detail=f"Conflict not found: {conflictId}")

    # 解决冲突
    await conflictCrud.resolve(db, conflictId, request.resolution)
    await db.commit()

    # 重新查询返回最新状态
    updated = await conflictCrud.getById(db, conflictId)
    return ConflictResponse.model_validate(updated)
