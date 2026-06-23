"""
S3 Service — API 模块

导出所有 FastAPI 路由。
"""

from src.api.sources import router as sourcesRouter

__all__ = [
    "sourcesRouter",
]
