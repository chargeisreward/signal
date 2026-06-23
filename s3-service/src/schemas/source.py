"""
S3 Service — 信源 Schema 定义

定义 Source 相关的 Pydantic 模型，用于 API 请求校验和响应序列化。
所有字段使用 camelCase 命名，与 ORM 模型和数据库列名保持一致。
"""

from datetime import datetime
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, Field, ConfigDict


# =============================================================================
# 基础配置 Schema
# =============================================================================
class SourceConfig(BaseModel):
    """
    信源特定配置 Schema。

    存储在 sources.config JSONB 字段中，包含适配器参数：
    - adapter: 适配器类型（rss/arxiv/sec/social/web）
    - feedUrl: RSS/Atom 订阅地址
    - region: 信源覆盖区域
    - tags: 主题标签列表
    - 其他适配器特定字段
    """

    adapter: Optional[str] = Field(None, description="适配器类型: rss/arxiv/sec/social/web")
    feedUrl: Optional[str] = Field(None, description="RSS/Atom 订阅地址")
    region: Optional[str] = Field(None, description="区域: US/CN/TW/KR/JP/EU/GLOBAL")
    tags: List[str] = Field(default_factory=list, description="主题标签")
    tickers: Optional[List[str]] = Field(None, description="SEC 监控股票代码")
    categories: Optional[List[str]] = Field(None, description="arXiv 分类")
    subreddits: Optional[List[str]] = Field(None, description="Reddit 子版块")
    minScore: Optional[int] = Field(None, description="最低分数阈值（社交平台）")

    model_config = ConfigDict(extra="allow")


# =============================================================================
# 请求 Schema
# =============================================================================
class SourceCreate(BaseModel):
    """
    创建信源请求 Schema。

    用于 POST /api/v1/sources 接口的请求体校验。
    """

    sourceId: str = Field(..., max_length=64, description="全局唯一信源 ID")
    sourceName: str = Field(..., max_length=256, description="信源显示名")
    sourceType: str = Field(..., max_length=32, description="信源类型: rss/api/web/newsletter/social")
    tier: int = Field(..., ge=1, le=3, description="信源层级: 1=一手 2=二手 3=弱信号")
    url: Optional[str] = Field(None, description="信源主页 URL")
    authorityScore: float = Field(0.7, ge=0.0, le=1.0, description="权威性基准分 (0-1)")
    reliabilityScore: float = Field(0.7, ge=0.0, le=1.0, description="历史准确率 (0-1)")
    fetchInterval: int = Field(3600, ge=60, description="抓取间隔（秒）")
    active: bool = Field(True, description="是否启用")
    config: Optional[Dict[str, Any]] = Field(None, description="信源特定配置")

    model_config = ConfigDict(extra="ignore")


class SourceUpdate(BaseModel):
    """
    更新信源请求 Schema。

    用于 PATCH /api/v1/sources/{sourceId} 接口的请求体校验。
    所有字段可选，仅更新提供的字段。
    """

    sourceName: Optional[str] = Field(None, max_length=256)
    sourceType: Optional[str] = Field(None, max_length=32)
    tier: Optional[int] = Field(None, ge=1, le=3)
    url: Optional[str] = None
    authorityScore: Optional[float] = Field(None, ge=0.0, le=1.0)
    reliabilityScore: Optional[float] = Field(None, ge=0.0, le=1.0)
    fetchInterval: Optional[int] = Field(None, ge=60)
    active: Optional[bool] = None
    config: Optional[Dict[str, Any]] = None

    model_config = ConfigDict(extra="ignore")


# =============================================================================
# 响应 Schema
# =============================================================================
class SourceResponse(BaseModel):
    """
    信源响应 Schema。

    用于所有返回单个信源的 API 响应。
    """

    sourceId: str
    sourceName: str
    sourceType: str
    tier: int
    url: Optional[str] = None
    authorityScore: float
    reliabilityScore: float
    fetchInterval: int
    lastFetchedAt: Optional[datetime] = None
    config: Optional[Dict[str, Any]] = None
    active: bool
    createdAt: datetime
    updatedAt: datetime

    model_config = ConfigDict(from_attributes=True)


class SourceListResponse(BaseModel):
    """
    信源列表响应 Schema。

    用于返回分页信源列表的 API 响应。
    """

    total: int = Field(..., description="总数")
    items: List[SourceResponse] = Field(..., description="信源列表")
    page: int = Field(1, description="当前页码")
    pageSize: int = Field(20, description="每页大小")


# =============================================================================
# 批量操作 Schema
# =============================================================================
class SourceBatchImportResponse(BaseModel):
    """
    批量导入信源响应 Schema。

    用于 POST /api/v1/sources/import 接口的响应。
    """

    total: int = Field(..., description="配置文件中的信源总数")
    inserted: int = Field(..., description="新插入的信源数")
    updated: int = Field(..., description="更新的信源数")
    skipped: int = Field(..., description="跳过的信源数")
    errors: List[str] = Field(default_factory=list, description="错误信息列表")
