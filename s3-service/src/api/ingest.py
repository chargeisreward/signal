"""
S3 Service — Ingest API 路由

提供手动触发 Celery 任务的接口，便于运维和测试。

路由清单：
  - POST /api/v1/ingest/tier/{tier}        手动触发某 Tier 抓取
  - POST /api/v1/ingest/source/{sourceId}  手动触发单信源抓取
  - POST /api/v1/ingest/process/{sourceId} 手动触发单信源完整处理
  - POST /api/v1/ingest/process-pending    手动处理所有未处理 raw_items
  - GET  /api/v1/ingest/tasks              列出最近任务
  - GET  /api/v1/ingest/tasks/{taskId}     查询任务状态
  - GET  /api/v1/ingest/health             健康检查
"""

from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from src.tasks.ingestTasks import (
    ingestTier,
    ingestSource,
    processSource,
    processPending,
    processRawItem,
)
from src.celery_app import celeryApp

router = APIRouter(prefix="/api/v1/ingest", tags=["ingest"])


# =============================================================================
# 请求/响应模型
# =============================================================================
class TaskTriggerResponse(BaseModel):
    """任务触发响应。"""
    taskId: str = Field(..., description="Celery 任务 ID")
    taskName: str = Field(..., description="任务名称")
    status: str = Field("PENDING", description="任务初始状态")
    args: dict = Field(..., description="任务参数")


class TaskStatusResponse(BaseModel):
    """任务状态查询响应。"""
    taskId: str
    status: str
    successful: Optional[bool] = None
    result: Optional[dict] = None
    dateDone: Optional[str] = None


# =============================================================================
# 路由
# =============================================================================
@router.post("/tier/{tier}", response_model=TaskTriggerResponse)
async def triggerIngestTier(tier: int):
    """
    手动触发某 Tier 信源抓取。

    Args:
        tier: 信源层级 (1/2/3)
    """
    if tier not in (1, 2, 3):
        raise HTTPException(status_code=400, detail="tier 必须为 1/2/3")

    async_result = ingestTier.delay(tier)
    return TaskTriggerResponse(
        taskId=async_result.id,
        taskName="ingestTier",
        status="PENDING",
        args={"tier": tier},
    )


@router.post("/source/{sourceId}", response_model=TaskTriggerResponse)
async def triggerIngestSource(sourceId: str):
    """
    手动触发单信源抓取。

    Args:
        sourceId: 信源 ID
    """
    async_result = ingestSource.delay(sourceId)
    return TaskTriggerResponse(
        taskId=async_result.id,
        taskName="ingestSource",
        status="PENDING",
        args={"sourceId": sourceId},
    )


@router.post("/process/{sourceId}", response_model=TaskTriggerResponse)
async def triggerProcessSource(sourceId: str):
    """
    手动触发单信源完整处理流水线（抓取→提取→评分→去重）。

    Args:
        sourceId: 信源 ID
    """
    async_result = processSource.delay(sourceId)
    return TaskTriggerResponse(
        taskId=async_result.id,
        taskName="processSource",
        status="PENDING",
        args={"sourceId": sourceId},
    )


@router.post("/process-pending", response_model=TaskTriggerResponse)
async def triggerProcessPending(limit: int = Query(50, ge=1, le=500)):
    """
    手动处理所有未处理的 raw_items。

    Args:
        limit: 每个 source 处理的最大 raw_items 数
    """
    async_result = processPending.delay(limit)
    return TaskTriggerResponse(
        taskId=async_result.id,
        taskName="processPending",
        status="PENDING",
        args={"limit": limit},
    )


@router.post("/raw-item/{rawItemId}", response_model=TaskTriggerResponse)
async def triggerProcessRawItem(rawItemId: str):
    """
    手动处理单个 raw_item。

    Args:
        rawItemId: RawItem ID
    """
    async_result = processRawItem.delay(rawItemId)
    return TaskTriggerResponse(
        taskId=async_result.id,
        taskName="processRawItem",
        status="PENDING",
        args={"rawItemId": rawItemId},
    )


@router.get("/tasks/{taskId}", response_model=TaskStatusResponse)
async def getTaskStatus(taskId: str):
    """
    查询 Celery 任务状态。

    Args:
        taskId: Celery 任务 ID
    """
    from celery.result import AsyncResult

    async_result = AsyncResult(taskId, app=celeryApp)
    status = async_result.status
    successful = async_result.successful() if status in ("SUCCESS", "FAILURE") else None

    result = None
    if status == "SUCCESS":
        try:
            result = async_result.result if isinstance(async_result.result, dict) else {"value": str(async_result.result)}
        except Exception:
            result = None
    elif status == "FAILURE":
        result = {"error": str(async_result.result)}

    dateDone = None
    if async_result.date_done is not None:
        dateDone = async_result.date_done.isoformat()

    return TaskStatusResponse(
        taskId=taskId,
        status=status,
        successful=successful,
        result=result,
        dateDone=dateDone,
    )


@router.get("/health")
async def healthCheck():
    """
    Ingest 模块健康检查。

    检查 Celery + Redis 连接状态。
    """
    try:
        # 检查 Redis 连接
        conn = celeryApp.connection()
        conn.ensure_connection(max_retries=3, timeout=5)
        conn.close()
        redisOk = True
    except Exception as e:
        redisOk = False
        redisError = str(e)
    else:
        redisError = None

    # 检查 Beat 调度计划
    beatScheduleCount = len(celeryApp.conf.beat_schedule) if celeryApp.conf.beat_schedule else 0

    return {
        "status": "ok" if redisOk else "degraded",
        "celery": "configured",
        "redis": "connected" if redisOk else "disconnected",
        "redisError": redisError,
        "beatScheduleCount": beatScheduleCount,
        "queues": ["ingest", "process"],
    }
