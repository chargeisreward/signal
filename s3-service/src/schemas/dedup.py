"""
S3 Service — 信号去重 Schema

定义信号去重相关的 Pydantic 模型，包括：
  - DedupResult: 单条信号去重结果
  - BatchDedupResult: 批量去重结果
  - DedupStats: 去重统计
"""

from datetime import datetime
from typing import Optional, List
from pydantic import BaseModel, ConfigDict, Field


class DedupResult(BaseModel):
    """
    单条信号去重结果。

    isDuplicate=True 表示检测到重复，signalId 指向已存在的信号；
    isDuplicate=False 表示无重复，新信号已写入（newSignalId 有值）。
    """

    model_config = ConfigDict(from_attributes=True)

    isDuplicate: bool = Field(..., description="是否为重复信号")
    similarity: float = Field(0.0, ge=0.0, le=1.0, description="与最相似信号的相似度")
    duplicateOf: Optional[str] = Field(None, description="重复的已有信号 ID")
    newSignalId: Optional[str] = Field(None, description="新写入的信号 ID（无重复时）")
    reason: str = Field("", description="去重判定原因")


class BatchDedupResult(BaseModel):
    """
    批量去重结果。

    汇总批量去重的统计信息，包括新增/重复/错误数量。
    """

    model_config = ConfigDict(from_attributes=True)

    total: int = Field(0, description="待去重信号总数")
    inserted: int = Field(0, description="新增信号数（无重复）")
    duplicates: int = Field(0, description="重复信号数")
    errors: int = Field(0, description="错误数")
    threshold: float = Field(0.92, description="去重相似度阈值")
    details: List[DedupResult] = Field(default_factory=list, description="每条信号的去重结果")


class DedupStats(BaseModel):
    """
    去重统计信息。

    用于 API 返回去重模块的运行统计。
    """

    model_config = ConfigDict(from_attributes=True)

    totalSignals: int = Field(0, description="信号总数")
    signalsWithEmbedding: int = Field(0, description="已生成 embedding 的信号数")
    duplicateRate: float = Field(0.0, description="重复率（0-1）")
    threshold: float = Field(0.92, description="当前去重阈值")
    mockMode: bool = Field(False, description="是否为 mock 模式")
    embeddingModel: str = Field("", description="embedding 模型名")
