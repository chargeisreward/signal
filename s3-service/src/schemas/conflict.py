"""
S3 Service — 冲突信号 Schema 定义

定义 SignalConflict 相关的 Pydantic 模型，用于 API 请求校验和响应序列化。
"""

from datetime import datetime
from typing import Optional, List
from pydantic import BaseModel, Field, ConfigDict


class ConflictResponse(BaseModel):
    """冲突信号响应 Schema。"""

    model_config = ConfigDict(from_attributes=True)

    conflictId: str
    signalIdA: str
    signalIdB: str
    metric: str
    conflictType: Optional[str] = None
    severity: Optional[float] = None
    resolved: bool = False
    resolution: Optional[str] = None
    createdAt: datetime
    resolvedAt: Optional[datetime] = None


class ConflictListResponse(BaseModel):
    """冲突信号列表响应 Schema。"""

    total: int = Field(..., description="总数")
    items: List[ConflictResponse] = Field(..., description="冲突列表")
    page: int = Field(1, description="当前页码")
    pageSize: int = Field(20, description="每页大小")


class ConflictStats(BaseModel):
    """冲突统计 Schema。"""

    model_config = ConfigDict(from_attributes=True)

    total: int = Field(0, description="冲突总数")
    unresolved: int = Field(0, description="未解决冲突数")
    resolved: int = Field(0, description="已解决冲突数")
    byType: dict = Field(default_factory=dict, description="按类型统计")


class ResolveRequest(BaseModel):
    """解决冲突请求 Schema。"""

    resolution: str = Field(..., description="解决方案: signal_a_wins/signal_b_wins/both_uncertain")
