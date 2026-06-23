"""
S3 Service — CRUD 模块

导出所有数据库 CRUD 操作，供 API 层和内部模块使用。
"""

from src.crud.source import sourceCrud

__all__ = [
    "sourceCrud",
]
