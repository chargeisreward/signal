"""
S3 Service — 信源适配器模块

导出所有信源适配器和适配器工厂。
适配器实现统一接口 fetch()，将异构信源数据统一为 RawItemData 格式。
"""

from src.adapters.base import (
    BaseAdapter,
    RawItemData,
    AdapterResult,
    getAdapter,
)
from src.adapters.rss_adapter import RssAdapter
from src.adapters.arxiv_adapter import ArxivAdapter
from src.adapters.sec_adapter import SecAdapter
from src.adapters.social_adapter import SocialAdapter

__all__ = [
    "BaseAdapter",
    "RawItemData",
    "AdapterResult",
    "getAdapter",
    "RssAdapter",
    "ArxivAdapter",
    "SecAdapter",
    "SocialAdapter",
]
