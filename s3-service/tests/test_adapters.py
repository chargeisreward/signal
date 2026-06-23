"""
T1.12 单元测试 — 适配器 (adapters/)

测试内容：
  - RawItemData 数据模型
  - RawItemData 哈希计算（确定性、去重）
  - AdapterResult 数据模型
  - getAdapter 工厂函数
  - 适配器注册
"""

import hashlib
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from src.adapters.base import RawItemData, AdapterResult, BaseAdapter, getAdapter
from src.adapters.rss_adapter import RssAdapter
from src.adapters.arxiv_adapter import ArxivAdapter
from src.adapters.sec_adapter import SecAdapter
from src.adapters.social_adapter import SocialAdapter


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
        assert item.hash is not None  # 自动计算

    def test_hashDeterministic(self):
        """测试相同内容生成相同哈希。"""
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
        """测试不同内容生成不同哈希。"""
        item1 = RawItemData(sourceId="src_001", title="Title A", content="Content A")
        item2 = RawItemData(sourceId="src_001", title="Title B", content="Content B")
        assert item1.hash != item2.hash

    def test_hashDifferentForDifferentSource(self):
        """测试不同 sourceId 生成不同哈希。"""
        item1 = RawItemData(sourceId="src_001", title="Title", content="Content")
        item2 = RawItemData(sourceId="src_002", title="Title", content="Content")
        assert item1.hash != item2.hash

    def test_explicitHash(self):
        """测试显式指定 hash 不被覆盖。"""
        customHash = "custom-hash-value"
        item = RawItemData(
            sourceId="src_001",
            title="Title",
            content="Content",
            hash=customHash,
        )
        assert item.hash == customHash

    def test_fetchedAtDefault(self):
        """测试 fetchedAt 默认值为当前时间。"""
        before = datetime.now(timezone.utc)
        item = RawItemData(sourceId="src_001", title="T", content="C")
        after = datetime.now(timezone.utc)
        assert before <= item.fetchedAt <= after

    def test_metaField(self):
        """测试 meta 字段。"""
        item = RawItemData(
            sourceId="src_001",
            title="T",
            content="C",
            meta={"key": "value"},
        )
        assert item.meta == {"key": "value"}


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
        assert result.durationMs == 0

    def test_withItems(self):
        """测试带 items 的结果。"""
        items = [
            RawItemData(sourceId="src_001", title="T1", content="C1"),
            RawItemData(sourceId="src_001", title="T2", content="C2"),
        ]
        result = AdapterResult(items=items, totalCount=2)
        assert len(result.items) == 2
        assert result.totalCount == 2


class TestGetAdapter:
    """getAdapter 工厂函数测试。"""

    def test_rssAdapter(self):
        """测试获取 RSS 适配器。"""
        adapter = getAdapter("rss")
        assert isinstance(adapter, RssAdapter)

    def test_arxivAdapter(self):
        """测试获取 arXiv 适配器。"""
        adapter = getAdapter("arxiv")
        assert isinstance(adapter, ArxivAdapter)

    def test_secAdapter(self):
        """测试获取 SEC 适配器。"""
        adapter = getAdapter("sec")
        assert isinstance(adapter, SecAdapter)

    def test_socialAdapter(self):
        """测试获取 Social 适配器。"""
        adapter = getAdapter("social")
        assert isinstance(adapter, SocialAdapter)

    def test_webAliasReturnsRss(self):
        """测试 web 别名返回 RSS 适配器。"""
        adapter = getAdapter("web")
        assert isinstance(adapter, RssAdapter)

    def test_unknownAdapterRaisesError(self):
        """测试未知类型抛出 ValueError。"""
        with pytest.raises(ValueError):
            getAdapter("unknown_type")

    def test_rateLimitConfig(self):
        """测试速率限制配置。"""
        adapter = getAdapter("rss", rateLimitPerSecond=2.0)
        assert adapter.rateLimitPerSecond == 2.0


class TestAdapterInheritance:
    """适配器继承关系测试。"""

    def test_allInheritBaseAdapter(self):
        """测试所有适配器继承 BaseAdapter。"""
        adapters = [RssAdapter(), ArxivAdapter(), SecAdapter(), SocialAdapter()]
        for adapter in adapters:
            assert isinstance(adapter, BaseAdapter)

    def test_allHaveFetchMethod(self):
        """测试所有适配器都有 fetch 方法。"""
        adapters = [RssAdapter(), ArxivAdapter(), SecAdapter(), SocialAdapter()]
        for adapter in adapters:
            assert hasattr(adapter, "fetch")
            assert callable(adapter.fetch)
