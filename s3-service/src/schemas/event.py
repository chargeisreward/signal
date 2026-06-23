"""
S3 Service — 信号事件 Schema 定义

定义 SignalEvent 相关的 Pydantic 模型，用于 API 请求校验和响应序列化。
"""

from datetime import datetime
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, Field, ConfigDict


class EventResponse(BaseModel):
    """信号事件响应 Schema。"""

    model_config = ConfigDict(from_attributes=True)

    eventId: str
    title: str
    summary: Optional[str] = None
    metric: str
    dominantDirection: Optional[str] = None
    directionConsensus: Optional[float] = None
    signalCount: int = 0
    signalIds: Optional[List[str]] = None
    eventScore: Optional[float] = None
    status: str = "emerging"
    competingHypotheses: Optional[Dict[str, Any]] = None
    firstSignalAt: Optional[datetime] = None
    lastSignalAt: Optional[datetime] = None
    createdAt: datetime
    updatedAt: datetime


class EventListResponse(BaseModel):
    """信号事件列表响应 Schema。"""

    total: int = Field(..., description="总数")
    items: List[EventResponse] = Field(..., description="事件列表")
    page: int = Field(1, description="当前页码")
    pageSize: int = Field(20, description="每页大小")


class EventStats(BaseModel):
    """事件统计 Schema。"""

    model_config = ConfigDict(from_attributes=True)

    total: int = Field(0, description="事件总数")
    byStatus: Dict[str, int] = Field(default_factory=dict, description="按状态统计")
    avgScore: float = Field(0.0, description="平均事件分数")
