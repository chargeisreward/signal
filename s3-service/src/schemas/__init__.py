"""
S3 Service — Schema 模块

导出所有 Pydantic 请求/响应模型，供 API 层使用。
"""

from src.schemas.source import (
    SourceCreate,
    SourceUpdate,
    SourceResponse,
    SourceListResponse,
    SourceConfig,
)

__all__ = [
    "SourceCreate",
    "SourceUpdate",
    "SourceResponse",
    "SourceListResponse",
    "SourceConfig",
]
