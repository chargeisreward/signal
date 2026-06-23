"""
S3 Service — 评分 Schema 定义

定义 SignalScore 相关的 Pydantic 模型，用于 API 请求校验和响应序列化。
"""

from datetime import datetime
from typing import Optional, Dict, Any, List
from pydantic import BaseModel, Field, ConfigDict


# =============================================================================
# 评分响应 Schema
# =============================================================================
class ScoreResponse(BaseModel):
    """
    信号评分响应 Schema。

    包含 6 维子分、综合分、有效权重。
    """

    signalId: str
    authorityScore: float = Field(..., description="权威性 (0-100)")
    freshnessScore: float = Field(..., description="时效性 (0-100)")
    specificityScore: float = Field(..., description="具体性 (0-100)")
    corroborationScore: float = Field(..., description="佐证度 (0-100)")
    conflictScore: float = Field(..., description="冲突度 (0-100, 越高冲突越小)")
    extractionScore: float = Field(..., description="提取置信度 (0-100)")
    compositeScore: float = Field(..., description="综合分 (0-100)")
    effectiveWeight: float = Field(..., description="有效权重（衰减后）")
    scoredAt: datetime
    decayedAt: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class BatchScoreRequest(BaseModel):
    """
    批量评分请求 Schema。
    """

    sourceId: Optional[str] = Field(None, description="指定信源 ID（可选）")
    limit: int = Field(100, ge=1, le=500, description="单次处理上限")


class BatchScoreResult(BaseModel):
    """
    批量评分结果 Schema。
    """

    processed: int = Field(0, description="处理的信号数")
    scored: int = Field(0, description="成功评分数")
    errors: int = Field(0, description="错误数")
    avgCompositeScore: float = Field(0.0, description="平均综合分")


class ScoreStats(BaseModel):
    """
    评分统计 Schema。
    """

    totalScored: int = Field(0, description="已评分信号总数")
    avgComposite: float = Field(0.0, description="平均综合分")
    avgAuthority: float = Field(0.0, description="平均权威性")
    avgFreshness: float = Field(0.0, description="平均时效性")
    avgSpecificity: float = Field(0.0, description="平均具体性")
    avgCorroboration: float = Field(0.0, description="平均佐证度")
    avgConflict: float = Field(0.0, description="平均冲突度")
    avgExtraction: float = Field(0.0, description="平均提取置信度")
    highScoreCount: int = Field(0, description="高分信号数 (compositeScore >= 70)")
