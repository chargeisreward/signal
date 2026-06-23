"""
S3 Service — 信号 Schema 定义

定义 Signal 相关的 Pydantic 模型，用于 API 请求校验和响应序列化。
所有字段使用 camelCase 命名，与 ORM 模型和数据库列名保持一致。

Signal 是 S3 系统的核心数据结构，由 Extract Agent 从 RawItem 中提取，
包含 6 个核心字段：company / metric / direction / confidence / signalType / timestamp。
"""

from datetime import datetime
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, Field, ConfigDict, field_validator


# =============================================================================
# 信号提取请求 Schema
# =============================================================================
class ExtractRequest(BaseModel):
    """
    信号提取请求 Schema。

    用于 POST /api/v1/signals/extract 接口，从原始文本提取结构化信号。
    """

    rawItemId: Optional[str] = Field(None, description="关联的 RawItem ID（可选，若提供则写入数据库）")
    sourceId: str = Field(..., description="信源 ID")
    text: str = Field(..., min_length=1, description="待提取的原始文本")
    title: Optional[str] = Field(None, description="原始内容标题（可选，有助于提取）")
    tier: int = Field(2, ge=1, le=3, description="信源层级，决定 LLM 路由：1/2 用大模型，3 用小模型")
    publishedAt: Optional[datetime] = Field(None, description="原始内容发布时间")

    model_config = ConfigDict(extra="ignore")


# =============================================================================
# 提取出的单条信号 Schema
# =============================================================================
class ExtractedSignal(BaseModel):
    """
    LLM 提取出的单条信号 Schema。

    对应设计文档中的 Signal 核心结构，包含 6 个必填字段和若干可选字段。
    """

    # 6 个核心字段
    company: str = Field(..., description="相关公司名称（如 NVIDIA / SK Hynix / 中芯国际）")
    metric: str = Field(..., description="指标或事件描述（如 HBM3E 量产时间）")
    direction: str = Field(..., description="方向: expansion/contraction/neutral/unclear")
    confidence: float = Field(..., ge=0.0, le=1.0, description="LLM 自评置信度 (0-1)")
    signalType: str = Field(..., description="信号类型: supply/demand/tech/pricing/policy/financial")
    timestamp: datetime = Field(..., description="信号发生时间（ISO 8601）")

    # 可选扩展字段
    value: Optional[str] = Field(None, description="具体数值或描述（如 '2026 Q3 量产'）")
    magnitude: Optional[str] = Field(None, description="影响幅度: low/medium/high")
    region: Optional[str] = Field(None, description="相关区域: US/CN/TW/KR/JP/EU/GLOBAL")
    companyTicker: Optional[str] = Field(None, description="公司股票代码（如 NVDA / 000660.KS）")
    entities: List[str] = Field(default_factory=list, description="关键实体列表")
    tags: List[str] = Field(default_factory=list, description="主题标签列表")

    @field_validator("direction")
    @classmethod
    def validateDirection(cls, v: str) -> str:
        """校验方向字段值。"""
        valid = {"expansion", "contraction", "neutral", "unclear"}
        if v not in valid:
            raise ValueError(f"direction 必须是 {valid} 之一，得到: {v}")
        return v

    @field_validator("signalType")
    @classmethod
    def validateSignalType(cls, v: str) -> str:
        """校验信号类型字段值。"""
        valid = {"supply", "demand", "tech", "pricing", "policy", "financial"}
        if v not in valid:
            raise ValueError(f"signalType 必须是 {valid} 之一，得到: {v}")
        return v

    @field_validator("magnitude")
    @classmethod
    def validateMagnitude(cls, v: Optional[str]) -> Optional[str]:
        """校验幅度字段值。"""
        if v is None:
            return v
        valid = {"low", "medium", "high"}
        if v not in valid:
            raise ValueError(f"magnitude 必须是 {valid} 之一，得到: {v}")
        return v


# =============================================================================
# 提取结果 Schema
# =============================================================================
class ExtractResult(BaseModel):
    """
    信号提取结果 Schema。

    一次提取可能产生 0-N 条信号（一条新闻可能包含多个信号）。
    当启用去重时，dedupStats 记录去重统计信息。
    """

    rawItemId: Optional[str] = Field(None, description="关联的 RawItem ID")
    sourceId: str = Field(..., description="信源 ID")
    signals: List[ExtractedSignal] = Field(default_factory=list, description="提取出的信号列表")
    signalCount: int = Field(0, description="提取的信号数量")
    extractionModel: str = Field(..., description="使用的 LLM 模型名称")
    extractionPrompt: str = Field("v1.0", description="prompt 版本")
    extractedAt: datetime = Field(default_factory=datetime.utcnow, description="提取时间")
    durationMs: int = Field(0, description="提取耗时（毫秒）")
    error: Optional[str] = Field(None, description="错误信息（若有）")
    dedupStats: Optional[Dict[str, Any]] = Field(None, description="去重统计（启用去重时填充）")


# =============================================================================
# 信号响应 Schema
# =============================================================================
class SignalResponse(BaseModel):
    """
    信号响应 Schema。

    用于所有返回单个信号的 API 响应。
    """

    signalId: str
    rawItemId: Optional[str] = None
    sourceId: str
    company: Optional[str] = None
    metric: str
    direction: str
    signalType: str
    confidence: float
    region: Optional[str] = None
    timestamp: datetime
    extractedAt: datetime
    meta: Optional[Dict[str, Any]] = None

    model_config = ConfigDict(from_attributes=True)


class SignalListResponse(BaseModel):
    """
    信号列表响应 Schema。

    用于返回分页信号列表的 API 响应。
    """

    total: int = Field(..., description="总数")
    items: List[SignalResponse] = Field(..., description="信号列表")
    page: int = Field(1, description="当前页码")
    pageSize: int = Field(20, description="每页大小")


# =============================================================================
# 批量提取请求 Schema
# =============================================================================
class BatchExtractRequest(BaseModel):
    """
    批量提取请求 Schema。

    从数据库中未处理的 RawItem 批量提取信号。
    """

    sourceId: Optional[str] = Field(None, description="指定信源 ID（可选，不指定则处理所有）")
    tier: Optional[int] = Field(None, ge=1, le=3, description="指定层级（可选）")
    limit: int = Field(10, ge=1, le=100, description="单次处理上限")


class BatchExtractResult(BaseModel):
    """
    批量提取结果 Schema。
    """

    processed: int = Field(0, description="处理的 RawItem 数量")
    totalSignals: int = Field(0, description="提取的信号总数")
    errors: int = Field(0, description="错误数")
    details: List[ExtractResult] = Field(default_factory=list, description="每个 RawItem 的提取结果")
