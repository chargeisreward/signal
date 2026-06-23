"""
S3 Service — 信号事件 API 路由

提供事件相关的 REST API 接口：
  - GET /api/v1/events: 查询事件列表（分页+多维度过滤）
  - GET /api/v1/events/stats: 事件统计
  - GET /api/v1/events/{eventId}: 查询单个事件
  - GET /api/v1/events/health: 健康检查
"""

from datetime import datetime
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func

from src.db.database import getDb
from src.crud.event import eventCrud
from src.db.models import SignalEvent
from src.schemas.event import EventResponse, EventListResponse, EventStats

import structlog

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/v1/events", tags=["events"])


# =============================================================================
# 健康检查
# =============================================================================
@router.get("/health")
async def health():
    """
    事件服务健康检查。

    Returns:
        dict: 健康状态
    """
    return {
        "status": "ok",
        "service": "s3-events",
    }


# =============================================================================
# 事件查询
# =============================================================================
@router.get("", response_model=EventListResponse)
async def listEvents(
    metric: Optional[str] = Query(None, description="按指标过滤（模糊匹配）"),
    status: Optional[str] = Query(None, description="按状态过滤: emerging/contested/resolved/expired"),
    direction: Optional[str] = Query(None, description="按主导方向过滤: expansion/contraction/neutral/mixed"),
    minScore: Optional[float] = Query(None, ge=0.0, le=100.0, description="最低事件分数"),
    startTime: Optional[datetime] = Query(None, description="起始时间"),
    endTime: Optional[datetime] = Query(None, description="结束时间"),
    page: int = Query(1, ge=1, description="页码"),
    pageSize: int = Query(20, ge=1, le=100, description="每页大小"),
    db: AsyncSession = Depends(getDb),
):
    """
    查询事件列表（分页+多维度过滤）。

    Args:
        各过滤参数
        page: 页码
        pageSize: 每页大小
        db: 数据库会话

    Returns:
        EventListResponse: 事件列表
    """
    items, total = await eventCrud.list(
        db,
        metric=metric,
        status=status,
        direction=direction,
        minScore=minScore,
        startTime=startTime,
        endTime=endTime,
        page=page,
        pageSize=pageSize,
    )

    return EventListResponse(
        total=total,
        items=[EventResponse.model_validate(item) for item in items],
        page=page,
        pageSize=pageSize,
    )


@router.get("/stats", response_model=EventStats)
async def eventStats(
    db: AsyncSession = Depends(getDb),
):
    """
    事件统计信息。

    Args:
        db: 数据库会话

    Returns:
        EventStats: 事件统计
    """
    totalCount = await eventCrud.count(db)

    # 按状态统计
    byStatus = {}
    for st in ["emerging", "contested", "resolved", "expired"]:
        byStatus[st] = await eventCrud.count(db, status=st)

    # 平均分数
    avgScoreResult = await db.execute(
        select(func.avg(SignalEvent.eventScore)).where(SignalEvent.eventScore.isnot(None))
    )
    avgScore = avgScoreResult.scalar_one() or 0.0

    return EventStats(
        total=totalCount,
        byStatus=byStatus,
        avgScore=round(float(avgScore), 2),
    )


@router.get("/{eventId}", response_model=EventResponse)
async def getEvent(
    eventId: str,
    db: AsyncSession = Depends(getDb),
):
    """
    查询单个事件。

    Args:
        eventId: 事件 ID
        db: 数据库会话

    Returns:
        EventResponse: 事件详情
    """
    event = await eventCrud.getById(db, eventId)
    if event is None:
        raise HTTPException(status_code=404, detail=f"Event not found: {eventId}")

    return EventResponse.model_validate(event)
