"""
S3 Service — 信号 API 路由

提供信号相关的 REST API 接口：
  - POST /api/v1/signals/extract: 从文本提取信号
  - POST /api/v1/signals/extract/batch: 批量提取（从 DB 读取未处理的 RawItem）
  - GET /api/v1/signals: 查询信号列表（分页+多维度过滤）
  - GET /api/v1/signals/{signalId}: 查询单个信号
  - GET /api/v1/signals/stats: 信号统计
  - POST /api/v1/signals/score/batch: 批量评分
  - GET /api/v1/signals/scores/high: 获取高分信号
  - GET /api/v1/signals/{signalId}/score: 查询单个信号评分
  - GET /api/v1/signals/scores/stats: 评分统计
  - GET /api/v1/signals/health: 健康检查
"""

from datetime import datetime
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.database import getDb
from src.crud.signal import signalCrud
from src.crud.source import sourceCrud
from src.crud.score import scoreCrud
from src.core.extractAgent import extractAgent
from src.core.scoreEngine import scoreEngine
from src.schemas.signal import (
    ExtractRequest,
    ExtractResult,
    BatchExtractRequest,
    BatchExtractResult,
    SignalResponse,
    SignalListResponse,
)
from src.schemas.score import (
    ScoreResponse,
    BatchScoreRequest,
    BatchScoreResult,
    ScoreStats,
)
from src.schemas.dedup import DedupStats
from src.core.dedup import dedupEngine

import structlog

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/v1/signals", tags=["signals"])


# =============================================================================
# 健康检查
# =============================================================================
@router.get("/health")
async def health():
    """
    信号服务健康检查。

    Returns:
        dict: 健康状态
    """
    return {
        "status": "ok",
        "service": "s3-signals",
        "mockMode": extractAgent is not None,
    }


# =============================================================================
# 信号提取
# =============================================================================
@router.post("/extract", response_model=ExtractResult)
async def extractSignals(
    request: ExtractRequest,
    db: AsyncSession = Depends(getDb),
):
    """
    从文本提取结构化信号。

    使用 LLM 从原始文本中提取产业信号。如果提供了 rawItemId，则同时写入数据库。
    根据信源层级自动路由 LLM 模型：Tier 3 用小模型，Tier 1/2 用大模型。

    Args:
        request: 提取请求
        db: 数据库会话

    Returns:
        ExtractResult: 提取结果
    """
    logger.info(
        "extract_api_called",
        sourceId=request.sourceId,
        rawItemId=request.rawItemId,
        tier=request.tier,
        textLength=len(request.text),
    )

    # 验证信源存在
    source = await sourceCrud.getById(db, request.sourceId)
    if source is None:
        raise HTTPException(status_code=404, detail=f"Source not found: {request.sourceId}")

    # 如果提供了 rawItemId，则提取并写入数据库
    if request.rawItemId:
        result = await extractAgent.extractAndSave(
            db,
            rawItemId=request.rawItemId,
            text=request.text,
            sourceId=request.sourceId,
            tier=request.tier,
            title=request.title,
            publishedAt=request.publishedAt,
        )
    else:
        # 仅提取，不写入数据库
        result = await extractAgent.extract(
            text=request.text,
            sourceId=request.sourceId,
            tier=request.tier,
            title=request.title,
            publishedAt=request.publishedAt,
        )

    return result


@router.post("/extract/batch", response_model=BatchExtractResult)
async def batchExtractSignals(
    request: BatchExtractRequest,
    db: AsyncSession = Depends(getDb),
):
    """
    批量提取信号。

    从数据库中获取未处理的 RawItem，逐个提取信号并写入数据库。

    Args:
        request: 批量提取请求
        db: 数据库会话

    Returns:
        BatchExtractResult: 批量提取结果
    """
    logger.info(
        "batch_extract_api_called",
        sourceId=request.sourceId,
        limit=request.limit,
    )

    result = await extractAgent.batchExtract(
        db,
        sourceId=request.sourceId,
        limit=request.limit,
    )

    return result


# =============================================================================
# 去重相关接口
# =============================================================================
@router.get("/dedup/stats", response_model=DedupStats)
async def dedupStats(
    db: AsyncSession = Depends(getDb),
):
    """
    获取信号去重统计信息。

    包括信号总数、已生成 embedding 的信号数、去重阈值、mock 模式状态等。

    Args:
        db: 数据库会话

    Returns:
        DedupStats: 去重统计
    """
    stats = await dedupEngine.getStats(db)
    return stats


# =============================================================================
# 信号查询
# =============================================================================
@router.get("", response_model=SignalListResponse)
async def listSignals(
    sourceId: Optional[str] = Query(None, description="按信源过滤"),
    company: Optional[str] = Query(None, description="按公司过滤（模糊匹配）"),
    signalType: Optional[str] = Query(None, description="按类型过滤: supply/demand/tech/pricing/policy/financial"),
    direction: Optional[str] = Query(None, description="按方向过滤: expansion/contraction/neutral/unclear"),
    region: Optional[str] = Query(None, description="按区域过滤"),
    startTime: Optional[datetime] = Query(None, description="起始时间"),
    endTime: Optional[datetime] = Query(None, description="结束时间"),
    minConfidence: Optional[float] = Query(None, ge=0.0, le=1.0, description="最低置信度"),
    minScore: Optional[float] = Query(None, ge=0.0, le=100.0, description="最低综合评分（关联 signal_scores 表）"),
    page: int = Query(1, ge=1, description="页码"),
    pageSize: int = Query(20, ge=1, le=100, description="每页大小"),
    db: AsyncSession = Depends(getDb),
):
    """
    查询信号列表（分页+多维度过滤）。

    当提供 minScore 参数时，会关联 signal_scores 表过滤评分 >= minScore 的信号。

    Args:
        各过滤参数
        minScore: 最低综合评分（可选，关联 signal_scores 表）
        page: 页码
        pageSize: 每页大小
        db: 数据库会话

    Returns:
        SignalListResponse: 信号列表
    """
    if minScore is not None:
        # 关联 signal_scores 表过滤
        from src.db.models import Signal, SignalScore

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

        # 查询总数（关联评分表）
        countStmt = (
            select(func.count())
            .select_from(Signal)
            .join(SignalScore, Signal.signalId == SignalScore.signalId)
            .where(SignalScore.compositeScore >= minScore)
        )
        if conditions:
            countStmt = countStmt.where(*conditions)
        totalResult = await db.execute(countStmt)
        total = totalResult.scalar_one()

        # 查询分页数据
        offset = (page - 1) * pageSize
        listStmt = (
            select(Signal)
            .join(SignalScore, Signal.signalId == SignalScore.signalId)
            .where(SignalScore.compositeScore >= minScore)
            .order_by(SignalScore.compositeScore.desc())
        )
        if conditions:
            listStmt = listStmt.where(*conditions)
        listStmt = listStmt.offset(offset).limit(pageSize)

        result = await db.execute(listStmt)
        items = list(result.scalars().all())
    else:
        # 不关联评分表，直接查询
        items, total = await signalCrud.list(
            db,
            sourceId=sourceId,
            company=company,
            signalType=signalType,
            direction=direction,
            region=region,
            startTime=startTime,
            endTime=endTime,
            minConfidence=minConfidence,
            page=page,
            pageSize=pageSize,
        )

    return SignalListResponse(
        total=total,
        items=[SignalResponse.model_validate(item) for item in items],
        page=page,
        pageSize=pageSize,
    )


@router.get("/stats")
async def signalStats(
    db: AsyncSession = Depends(getDb),
):
    """
    信号统计信息。

    Returns:
        dict: 统计数据
    """
    totalCount = await signalCrud.count(db)

    # 按类型统计
    typeStats = {}
    for sigType in ["supply", "demand", "tech", "pricing", "policy", "financial"]:
        typeStats[sigType] = await signalCrud.count(db, signalType=sigType)

    return {
        "total": totalCount,
        "byType": typeStats,
    }


@router.get("/{signalId}", response_model=SignalResponse)
async def getSignal(
    signalId: str,
    db: AsyncSession = Depends(getDb),
):
    """
    查询单个信号。

    Args:
        signalId: 信号 ID
        db: 数据库会话

    Returns:
        SignalResponse: 信号详情
    """
    signal = await signalCrud.getById(db, signalId)
    if signal is None:
        raise HTTPException(status_code=404, detail=f"Signal not found: {signalId}")

    return SignalResponse.model_validate(signal)


# =============================================================================
# 评分相关接口
# =============================================================================
@router.post("/score/batch", response_model=BatchScoreResult)
async def batchScoreSignals(
    request: BatchScoreRequest,
    db: AsyncSession = Depends(getDb),
):
    """
    批量评分：获取未评分的信号，逐个评分并写入数据库。

    Args:
        request: 批量评分请求
        db: 数据库会话

    Returns:
        BatchScoreResult: 批量评分结果
    """
    logger.info(
        "batch_score_api_called",
        sourceId=request.sourceId,
        limit=request.limit,
    )

    result = await scoreEngine.batchScore(
        db,
        sourceId=request.sourceId,
        limit=request.limit,
    )
    await db.commit()

    return BatchScoreResult(**result)


@router.get("/scores/high", response_model=list[ScoreResponse])
async def getHighScoreSignals(
    minScore: float = Query(70.0, ge=0.0, le=100.0, description="最低综合分阈值"),
    limit: int = Query(20, ge=1, le=100, description="返回上限"),
    db: AsyncSession = Depends(getDb),
):
    """
    获取高分信号评分列表。

    Args:
        minScore: 最低综合分阈值（默认 70）
        limit: 返回上限
        db: 数据库会话

    Returns:
        list[ScoreResponse]: 高分评分列表
    """
    items = await scoreCrud.getHighScore(db, minScore=minScore, limit=limit)
    return [ScoreResponse.model_validate(item) for item in items]


@router.get("/scores/stats", response_model=ScoreStats)
async def scoreStats(
    db: AsyncSession = Depends(getDb),
):
    """
    评分统计信息。

    Args:
        db: 数据库会话

    Returns:
        ScoreStats: 评分统计
    """
    stats = await scoreCrud.getStats(db)
    return ScoreStats(**stats)


@router.get("/{signalId}/score", response_model=ScoreResponse)
async def getSignalScore(
    signalId: str,
    db: AsyncSession = Depends(getDb),
):
    """
    查询单个信号的评分。

    Args:
        signalId: 信号 ID
        db: 数据库会话

    Returns:
        ScoreResponse: 评分详情
    """
    score = await scoreCrud.getBySignalId(db, signalId)
    if score is None:
        raise HTTPException(status_code=404, detail=f"Score not found for signal: {signalId}")

    return ScoreResponse.model_validate(score)


@router.post("/{signalId}/score", response_model=ScoreResponse)
async def scoreSingleSignal(
    signalId: str,
    db: AsyncSession = Depends(getDb),
):
    """
    对单个信号进行评分（并写入数据库）。

    Args:
        signalId: 信号 ID
        db: 数据库会话

    Returns:
        ScoreResponse: 评分详情
    """
    signal = await signalCrud.getById(db, signalId)
    if signal is None:
        raise HTTPException(status_code=404, detail=f"Signal not found: {signalId}")

    result = await scoreEngine.scoreAndSave(db, signal)
    await db.commit()

    # 重新查询以获取 scoredAt
    score = await scoreCrud.getBySignalId(db, signalId)
    return ScoreResponse.model_validate(score)
