"""
T1.12 单元测试 — BaseAdapter 适配器基类

测试内容：
  - RawItemData 数据模型（哈希计算、字段）
  - AdapterResult 数据模型
  - BaseAdapter 初始化（超时、User-Agent、速率限制）
  - _shouldFetch 增量抓取过滤
  - _enforceRateLimit 速率限制
  - _createClient HTTP 客户端创建
  - getAdapter 工厂函数
  - registerAdapter 注册函数
"""

import time
from datetime import datetime, timezone, timedelta
from typing import Dict, Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from src.adapters.base import (
    RawItemData,
    AdapterResult,
    BaseAdapter,
    getAdapter,
    registerAdapter,
    _ADAPTER_REGISTRY,
)
from src.adapters.rss_adapter import RssAdapter
from src.adapters.arxiv_adapter import ArxivAdapter
from src.adapters.sec_adapter import SecAdapter
from src.adapters.social_adapter import SocialAdapter


# =============================================================================
# RawItemData 测试
# =============================================================================
class TestRawItemData:
    """RawItemData 数据模型测试。"""

    def test_basicCreation(self):
        """测试基本创建。"""
        item = RawItemData(
            sourceId="src_001",
            title="Test Title",
            content="Test content",
        )
        assert item.sourceId == "src_001"
        assert item.title == "Test Title"
        assert item.content == "Test content"
        assert item.url is None
        assert item.author is None
        assert item.publishedAt is None
        assert item.fetchedAt is not None
        assert item.hash is not None
        assert item.meta is None

    def test_hashAutoComputed(self):
        """测试哈希自动计算。"""
        item1 = RawItemData(
            sourceId="src_001",
            title="Same Title",
            content="Same content",
            url="https://example.com/1",
        )
        item2 = RawItemData(
            sourceId="src_001",
            title="Same Title",
            content="Same content",
            url="https://example.com/1",
        )
        assert item1.hash == item2.hash

    def test_hashDifferentForDifferentContent(self):
        """测试不同内容产生不同哈希。"""
        item1 = RawItemData(
            sourceId="src_001",
            title="Title A",
            content="Content A",
        )
        item2 = RawItemData(
            sourceId="src_001",
            title="Title B",
            content="Content B",
        )
        assert item1.hash != item2.hash

    def test_hashDifferentForDifferentSourceId(self):
        """测试不同 sourceId 产生不同哈希。"""
        item1 = RawItemData(
            sourceId="src_001",
            title="Same Title",
            content="Same content",
        )
        item2 = RawItemData(
            sourceId="src_002",
            title="Same Title",
            content="Same content",
        )
        assert item1.hash != item2.hash

    def test_customHashProvided(self):
        """测试提供自定义哈希。"""
        item = RawItemData(
            sourceId="src_001",
            title="Test",
            content="Content",
            hash="custom_hash_123",
        )
        assert item.hash == "custom_hash_123"

    def test_metaField(self):
        """测试 meta 字段。"""
        meta = {"key": "value", "tags": ["a", "b"]}
        item = RawItemData(
            sourceId="src_001",
            title="Test",
            content="Content",
            meta=meta,
        )
        assert item.meta == meta

    def test_publishedAt(self):
        """测试 publishedAt 字段。"""
        pubTime = datetime.now(timezone.utc)
        item = RawItemData(
            sourceId="src_001",
            title="Test",
            content="Content",
            publishedAt=pubTime,
        )
        assert item.publishedAt == pubTime


# =============================================================================
# AdapterResult 测试
# =============================================================================
class TestAdapterResult:
    """AdapterResult 数据模型测试。"""

    def test_defaultValues(self):
        """测试默认值。"""
        result = AdapterResult()
        assert result.items == []
        assert result.totalCount == 0
        assert result.newCount == 0
        assert result.skippedCount == 0
        assert result.errorCount == 0
        assert result.errors == []
        assert result.fetchedAt is not None
        assert result.durationMs == 0

    def test_withItems(self):
        """测试带 items 的创建。"""
        item = RawItemData(
            sourceId="src_001",
            title="Test",
            content="Content",
        )
        result = AdapterResult(
            items=[item],
            totalCount=1,
            newCount=1,
            durationMs=500,
        )
        assert len(result.items) == 1
        assert result.totalCount == 1
        assert result.newCount == 1
        assert result.durationMs == 500

    def test_withErrors(self):
        """测试带 errors 的创建。"""
        result = AdapterResult(
            errorCount=2,
            errors=["Error 1", "Error 2"],
        )
        assert result.errorCount == 2
        assert len(result.errors) == 2


# =============================================================================
# BaseAdapter 初始化测试
# =============================================================================
class TestBaseAdapterInit:
    """BaseAdapter 初始化测试。"""

    def test_defaultInit(self):
        """测试默认初始化。"""
        adapter = RssAdapter()
        assert adapter.timeout == adapter.defaultTimeout
        assert adapter.userAgent == adapter.defaultUserAgent
        assert adapter.rateLimitPerSecond == 1.0

    def test_customTimeout(self):
        """测试自定义超时。"""
        adapter = RssAdapter(timeout=60)
        assert adapter.timeout == 60

    def test_customUserAgent(self):
        """测试自定义 User-Agent。"""
        adapter = RssAdapter(userAgent="Custom Agent")
        assert adapter.userAgent == "Custom Agent"

    def test_customRateLimit(self):
        """测试自定义速率限制。"""
        adapter = RssAdapter(rateLimitPerSecond=5.0)
        assert adapter.rateLimitPerSecond == 5.0

    def test_adapterType(self):
        """测试适配器类型标识。"""
        assert RssAdapter.adapterType == "rss"
        assert ArxivAdapter.adapterType == "arxiv"
        assert SecAdapter.adapterType == "sec"
        assert SocialAdapter.adapterType == "social"


# =============================================================================
# _shouldFetch 增量抓取测试
# =============================================================================
class TestShouldFetch:
    """_shouldFetch 增量抓取过滤测试。"""

    def test_noLastFetched(self):
        """测试无 lastFetchedAt 时全部抓取。"""
        adapter = RssAdapter()
        assert adapter._shouldFetch(datetime.now(timezone.utc), None) is True

    def test_noPublishedAt(self):
        """测试无 publishedAt 时全部抓取。"""
        adapter = RssAdapter()
        assert adapter._shouldFetch(None, datetime.now(timezone.utc)) is True

    def test_publishedAfterLastFetched(self):
        """测试发布时间晚于上次抓取时间。"""
        adapter = RssAdapter()
        lastFetched = datetime.now(timezone.utc) - timedelta(hours=2)
        published = datetime.now(timezone.utc) - timedelta(hours=1)
        assert adapter._shouldFetch(published, lastFetched) is True

    def test_publishedBeforeLastFetched(self):
        """测试发布时间早于上次抓取时间。"""
        adapter = RssAdapter()
        lastFetched = datetime.now(timezone.utc) - timedelta(hours=1)
        published = datetime.now(timezone.utc) - timedelta(hours=2)
        assert adapter._shouldFetch(published, lastFetched) is False

    def test_naivePublishedAt(self):
        """测试无时区的 publishedAt。"""
        adapter = RssAdapter()
        lastFetched = datetime.now(timezone.utc) - timedelta(hours=2)
        published = datetime.utcnow() - timedelta(hours=1)
        assert adapter._shouldFetch(published, lastFetched) is True

    def test_naiveLastFetchedAt(self):
        """测试无时区的 lastFetchedAt。"""
        adapter = RssAdapter()
        lastFetched = datetime.utcnow() - timedelta(hours=2)
        published = datetime.now(timezone.utc) - timedelta(hours=1)
        assert adapter._shouldFetch(published, lastFetched) is True


# =============================================================================
# _enforceRateLimit 速率限制测试
# =============================================================================
class TestEnforceRateLimit:
    """_enforceRateLimit 速率限制测试。"""

    def test_noWaitOnFirstCall(self):
        """测试首次调用不等待。"""
        adapter = RssAdapter(rateLimitPerSecond=1.0)
        startTime = time.time()
        adapter._enforceRateLimit()
        elapsed = time.time() - startTime
        assert elapsed < 0.1

    def test_waitOnSecondCall(self):
        """测试第二次调用等待。"""
        adapter = RssAdapter(rateLimitPerSecond=10.0)  # 0.1s interval
        adapter._enforceRateLimit()
        startTime = time.time()
        adapter._enforceRateLimit()
        elapsed = time.time() - startTime
        # 应该等待约 0.1 秒
        assert elapsed >= 0.05


# =============================================================================
# _createClient 测试
# =============================================================================
class TestCreateClient:
    """_createClient HTTP 客户端创建测试。"""

    def test_returnsAsyncClient(self):
        """测试返回 httpx.AsyncClient。"""
        adapter = RssAdapter()
        client = adapter._createClient()
        assert isinstance(client, httpx.AsyncClient)

    def test_customUserAgent(self):
        """测试自定义 User-Agent 传递到客户端。"""
        adapter = RssAdapter(userAgent="Test Agent")
        client = adapter._createClient()
        assert client.headers["User-Agent"] == "Test Agent"

    def test_customTimeout(self):
        """测试自定义超时传递到客户端。"""
        adapter = RssAdapter(timeout=45)
        client = adapter._createClient()
        assert isinstance(client, httpx.AsyncClient)


# =============================================================================
# getAdapter 工厂函数测试
# =============================================================================
class TestGetAdapter:
    """getAdapter 工厂函数测试。"""

    def test_getRssAdapter(self):
        """测试获取 RSS 适配器。"""
        adapter = getAdapter("rss")
        assert isinstance(adapter, RssAdapter)

    def test_getArxivAdapter(self):
        """测试获取 ArXiv 适配器。"""
        adapter = getAdapter("arxiv")
        assert isinstance(adapter, ArxivAdapter)

    def test_getSecAdapter(self):
        """测试获取 SEC 适配器。"""
        adapter = getAdapter("sec")
        assert isinstance(adapter, SecAdapter)

    def test_getSocialAdapter(self):
        """测试获取 Social 适配器。"""
        adapter = getAdapter("social")
        assert isinstance(adapter, SocialAdapter)

    def test_unknownAdapterRaisesError(self):
        """测试未知类型抛出 ValueError。"""
        with pytest.raises(ValueError):
            getAdapter("unknown_type")

    def test_getAdapterWithKwargs(self):
        """测试带参数获取适配器。"""
        adapter = getAdapter("rss", timeout=60, rateLimitPerSecond=2.0)
        assert isinstance(adapter, RssAdapter)
        assert adapter.timeout == 60
        assert adapter.rateLimitPerSecond == 2.0


# =============================================================================
# registerAdapter 注册函数测试
# =============================================================================
class TestRegisterAdapter:
    """registerAdapter 注册函数测试。"""

    def test_registerCustomAdapter(self):
        """测试注册自定义适配器。"""

        class CustomAdapter(BaseAdapter):
            adapterType = "custom"

            async def fetch(
                self,
                sourceId: str,
                sourceConfig: Dict[str, Any],
                lastFetchedAt=None,
            ) -> AdapterResult:
                return AdapterResult()

        registerAdapter("custom_test", CustomAdapter)
        assert "custom_test" in _ADAPTER_REGISTRY
        assert _ADAPTER_REGISTRY["custom_test"] == CustomAdapter

        # 清理
        del _ADAPTER_REGISTRY["custom_test"]
