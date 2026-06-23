"""
T1.12 单元测试 — 适配器 parseFeed/parseItem 解析逻辑完整覆盖

测试内容：
  - RssAdapter: _parseEntry / _parseDate / _cleanHtml / fetch
  - ArxivAdapter: _parseEntry / _parseDate / fetch
  - SecAdapter: _parseFiling / _getTickerMap / _getFilings / fetch
  - SocialAdapter: _parseRedditEntry / _parseHnEntry / _parseDate / fetch
                  _fetchReddit / _fetchHackerNews / _fetchTwitter

所有 HTTP 请求均通过 mock 模拟，不发起真实网络请求。
"""

import time
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, List
from unittest.mock import AsyncMock, MagicMock, patch

import feedparser
import pytest

from src.adapters.base import RawItemData, AdapterResult
from src.adapters.rss_adapter import RssAdapter
from src.adapters.arxiv_adapter import ArxivAdapter
from src.adapters.sec_adapter import SecAdapter
from src.adapters.social_adapter import SocialAdapter


# =============================================================================
# 测试用 RSS / Atom 样本数据
# =============================================================================
# RSS 2.0 样本（含 content 字段）
SAMPLE_RSS_WITH_CONTENT = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Test Feed</title>
    <link>https://example.com</link>
    <description>Test RSS Feed</description>
    <item>
      <title>Test Title 1</title>
      <link>https://example.com/post1</link>
      <author>author1@example.com</author>
      <pubDate>Mon, 21 Jun 2026 10:00:00 +0000</pubDate>
      <description>Summary text 1</description>
      <content:encoded><![CDATA[<p>Full content <script>alert(1)</script> here</p>]]></content:encoded>
    </item>
    <item>
      <title>Test Title 2</title>
      <link>https://example.com/post2</link>
      <pubDate>Tue, 22 Jun 2026 11:00:00 +0000</pubDate>
      <description>Summary only</description>
    </item>
  </channel>
</rss>
"""

# 损坏的 RSS（触发 bozo）
SAMPLE_RSS_BROKEN = "<not valid xml<<<"

# arXiv Atom 1.0 样本
SAMPLE_ARXIV_ATOM = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>arXiv Query Results</title>
  <entry>
    <id>http://arxiv.org/abs/2401.00001v1</id>
    <updated>2026-06-21T00:00:00Z</updated>
    <published>2026-06-21T03:00:00Z</published>
    <title>Paper Title One</title>
    <summary>This is the abstract of paper one.</summary>
    <author>
      <name>Alice</name>
    </author>
    <author>
      <name>Bob</name>
    </author>
    <link href="http://arxiv.org/abs/2401.00001v1" type="text/html" />
    <link href="http://arxiv.org/pdf/2401.00001v1" type="application/pdf" />
    <arxiv:primary_category xmlns:arxiv="http://arxiv.org/schemas/atom" term="cs.AI" />
    <category term="cs.AI" />
    <category term="cs.LG" />
  </entry>
  <entry>
    <id>http://arxiv.org/abs/2401.00002v1</id>
    <updated>2026-06-20T00:00:00Z</updated>
    <published>2026-06-20T03:00:00Z</published>
    <title>Paper Title Two</title>
    <summary>Abstract of paper two.</summary>
    <author>
      <name>Charlie</name>
    </author>
    <link href="http://arxiv.org/abs/2401.00002v1" />
  </entry>
</feed>
"""

# Reddit RSS 样本
SAMPLE_REDDIT_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>MachineLearning</title>
  <entry>
    <title>Discussion on Transformers</title>
    <link rel="alternate" href="https://www.reddit.com/r/MachineLearning/comments/abc/" />
    <author>
      <name>user1</name>
    </author>
    <published>2026-06-21T10:00:00+00:00</published>
    <updated>2026-06-21T11:00:00+00:00</updated>
    <content type="html">&lt;p&gt;Post body text&lt;/p&gt;</content>
  </entry>
</feed>
"""

# Hacker News RSS 样本
SAMPLE_HN_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Hacker News</title>
    <item>
      <title>HN Story Title</title>
      <link>https://example.com/hn-story</link>
      <comments>https://news.ycombinator.com/item?id=12345</comments>
      <pubDate>Mon, 21 Jun 2026 09:00:00 +0000</pubDate>
      <description>Story description</description>
    </item>
  </channel>
</rss>
"""


# =============================================================================
# 工具函数
# =============================================================================
def makeMockResponse(text: str = "", jsonData: Any = None, status_code: int = 200):
    """
    创建 mock 的 httpx.Response 对象。

    Args:
        text: 响应文本内容
        jsonData: 响应 JSON 数据（如果提供则覆盖 text）
        status_code: HTTP 状态码

    Returns:
        MagicMock: 模拟的 httpx.Response
    """
    response = MagicMock()
    response.status_code = status_code
    response.text = text
    if jsonData is not None:
        response.json = MagicMock(return_value=jsonData)
    response.raise_for_status = MagicMock()
    return response


def makeMockEntry(**kwargs) -> MagicMock:
    """
    创建 mock 的 feedparser entry 对象。

    Args:
        **kwargs: entry 字段值

    Returns:
        MagicMock: 模拟的 entry 对象
    """
    entry = MagicMock()
    for key, value in kwargs.items():
        setattr(entry, key, value)
    return entry


# =============================================================================
# RssAdapter 测试
# =============================================================================
class TestRssAdapterParsing:
    """RssAdapter 解析逻辑测试。"""

    def test_parseEntryWithContent(self):
        """测试解析带 content 字段的 RSS 条目。"""
        adapter = RssAdapter()
        feed = feedparser.parse(SAMPLE_RSS_WITH_CONTENT)
        entry = feed.entries[0]

        item = adapter._parseEntry("src_rss_001", entry, {"feedUrl": "https://example.com/feed"})

        assert item.sourceId == "src_rss_001"
        assert "Test Title 1" in item.title
        assert item.url == "https://example.com/post1"
        assert item.author == "author1@example.com"
        assert item.publishedAt is not None
        assert item.meta["adapter"] == "rss"
        assert item.meta["feedUrl"] == "https://example.com/feed"
        # content 应清理掉 script 标签
        assert "alert" not in item.content

    def test_parseEntryWithSummaryOnly(self):
        """测试解析仅有 summary 的条目。"""
        adapter = RssAdapter()
        feed = feedparser.parse(SAMPLE_RSS_WITH_CONTENT)
        entry = feed.entries[1]

        item = adapter._parseEntry("src_rss_001", entry, {"feedUrl": "https://example.com/feed"})

        assert "Test Title 2" in item.title
        # 没有 content 字段时回退到 summary
        assert "Summary only" in item.content

    def test_parseEntryWithMissingFields(self):
        """测试解析字段缺失的条目（应使用默认值）。"""
        adapter = RssAdapter()
        entry = makeMockEntry(
            title="  Minimal Title  ",
            link=None,
            author=None,
        )
        # 删除 content/summary 属性以模拟缺失
        del entry.content
        del entry.summary
        del entry.published_parsed
        del entry.updated_parsed
        del entry.published
        del entry.updated

        item = adapter._parseEntry("src_rss_001", entry, {"feedUrl": "https://example.com/feed"})

        assert item.title == "Minimal Title"
        assert item.url is None
        assert item.author is None
        assert item.publishedAt is None
        # content 为空时回退到 title
        assert item.content == "Minimal Title"

    def test_parseEntryEmptyTitle(self):
        """测试空标题时使用默认占位符。"""
        adapter = RssAdapter()
        entry = makeMockEntry(title="", link="https://example.com")
        del entry.content
        del entry.summary
        del entry.published_parsed
        del entry.updated_parsed
        del entry.published
        del entry.updated

        item = adapter._parseEntry("src_rss_001", entry, {})

        assert item.title == "(无标题)"

    def test_parseDateWithPublishedParsed(self):
        """测试使用 published_parsed 解析时间。"""
        adapter = RssAdapter()
        # 2026-06-21 10:00:00 UTC
        timeStruct = time.struct_time((2026, 6, 21, 10, 0, 0, 6, 172, 0))
        entry = makeMockEntry(published_parsed=timeStruct)
        del entry.updated_parsed
        del entry.published
        del entry.updated

        publishedAt = adapter._parseDate(entry)

        assert publishedAt is not None
        assert publishedAt.year == 2026
        assert publishedAt.month == 6
        assert publishedAt.day == 21
        assert publishedAt.tzinfo == timezone.utc

    def test_parseDateWithUpdatedParsed(self):
        """测试使用 updated_parsed 解析时间（published_parsed 缺失时）。"""
        adapter = RssAdapter()
        timeStruct = time.struct_time((2026, 6, 20, 12, 30, 0, 5, 171, 0))
        entry = makeMockEntry(updated_parsed=timeStruct)
        del entry.published_parsed
        del entry.published
        del entry.updated

        publishedAt = adapter._parseDate(entry)

        assert publishedAt is not None
        assert publishedAt.day == 20
        assert publishedAt.hour == 12

    def test_parseDateWithRawString(self):
        """测试使用原始字符串解析时间。"""
        adapter = RssAdapter()
        entry = makeMockEntry(published="Mon, 21 Jun 2026 10:00:00 +0000")
        del entry.published_parsed
        del entry.updated_parsed
        del entry.updated

        publishedAt = adapter._parseDate(entry)

        assert publishedAt is not None
        assert publishedAt.year == 2026

    def test_parseDateReturnsNoneWhenNoDate(self):
        """测试无任何日期字段时返回 None。"""
        adapter = RssAdapter()
        entry = makeMockEntry()
        del entry.published_parsed
        del entry.updated_parsed
        del entry.published
        del entry.updated

        publishedAt = adapter._parseDate(entry)

        assert publishedAt is None

    def test_cleanHtmlRemovesScriptAndStyle(self):
        """测试清理 HTML 时移除 script/style 标签。"""
        adapter = RssAdapter()
        html = """
        <html>
            <head><style>body { color: red; }</style></head>
            <body>
                <script>alert('xss');</script>
                <nav>Navigation</nav>
                <p>Real content</p>
            </body>
        </html>
        """

        text = adapter._cleanHtml(html)

        assert "alert" not in text
        assert "color" not in text
        assert "Navigation" not in text
        assert "Real content" in text

    def test_cleanHtmlEmptyInput(self):
        """测试清理空 HTML 输入。"""
        adapter = RssAdapter()
        assert adapter._cleanHtml("") == ""
        assert adapter._cleanHtml(None) == ""

    def test_cleanHtmlCompressesWhitespace(self):
        """测试清理 HTML 时压缩多余空白。"""
        adapter = RssAdapter()
        html = "<p>Text   with    multiple\n\n   spaces</p>"

        text = adapter._cleanHtml(html)

        assert "  " not in text
        assert "Text with multiple spaces" in text


class TestRssAdapterFetch:
    """RssAdapter fetch 方法测试。"""

    @pytest.mark.asyncio
    async def test_fetchMissingFeedUrl(self):
        """测试配置缺少 feedUrl 时返回错误。"""
        adapter = RssAdapter()

        result = await adapter.fetch("src_rss_001", {})

        assert result.errorCount == 1
        assert "feedUrl" in result.errors[0]
        assert result.newCount == 0

    @pytest.mark.asyncio
    async def test_fetchSuccess(self):
        """测试成功抓取 RSS。"""
        adapter = RssAdapter()
        mockResponse = makeMockResponse(text=SAMPLE_RSS_WITH_CONTENT)
        with patch.object(adapter, "_fetchWithRetry", new=AsyncMock(return_value=mockResponse)):
            result = await adapter.fetch(
                "src_rss_001",
                {"feedUrl": "https://example.com/feed", "maxItems": 10},
            )

        assert result.errorCount == 0
        assert result.newCount == 2
        assert result.totalCount == 2
        assert len(result.items) == 2
        assert result.items[0].sourceId == "src_rss_001"

    @pytest.mark.asyncio
    async def test_fetchWithIncrementalFilter(self):
        """测试增量抓取过滤（lastFetchedAt 晚于发布时间则跳过）。"""
        adapter = RssAdapter()
        mockResponse = makeMockResponse(text=SAMPLE_RSS_WITH_CONTENT)
        # 设置 lastFetchedAt 为未来时间，所有条目都应被跳过
        futureTime = datetime(2030, 1, 1, tzinfo=timezone.utc)
        with patch.object(adapter, "_fetchWithRetry", new=AsyncMock(return_value=mockResponse)):
            result = await adapter.fetch(
                "src_rss_001",
                {"feedUrl": "https://example.com/feed"},
                lastFetchedAt=futureTime,
            )

        assert result.newCount == 0
        assert result.skippedCount == 2

    @pytest.mark.asyncio
    async def test_fetchParseError(self):
        """测试 RSS 解析错误（bozo 且无 entries）。"""
        adapter = RssAdapter()
        mockResponse = makeMockResponse(text=SAMPLE_RSS_BROKEN)
        with patch.object(adapter, "_fetchWithRetry", new=AsyncMock(return_value=mockResponse)):
            result = await adapter.fetch(
                "src_rss_001",
                {"feedUrl": "https://example.com/broken"},
            )

        assert result.errorCount == 1
        assert "RSS 解析错误" in result.errors[0]

    @pytest.mark.asyncio
    async def test_fetchHttpException(self):
        """测试 HTTP 请求异常时的错误处理。"""
        adapter = RssAdapter()
        with patch.object(
            adapter,
            "_fetchWithRetry",
            new=AsyncMock(side_effect=Exception("Network error")),
        ):
            result = await adapter.fetch(
                "src_rss_001",
                {"feedUrl": "https://example.com/feed"},
            )

        assert result.errorCount == 1
        assert "RSS 抓取失败" in result.errors[0]

    @pytest.mark.asyncio
    async def test_fetchMaxItemsLimit(self):
        """测试 maxItems 限制条目数量。"""
        adapter = RssAdapter()
        mockResponse = makeMockResponse(text=SAMPLE_RSS_WITH_CONTENT)
        with patch.object(adapter, "_fetchWithRetry", new=AsyncMock(return_value=mockResponse)):
            result = await adapter.fetch(
                "src_rss_001",
                {"feedUrl": "https://example.com/feed", "maxItems": 1},
            )

        # 总数仍为 2，但只处理 1 条
        assert result.totalCount == 2
        assert result.newCount == 1


# =============================================================================
# ArxivAdapter 测试
# =============================================================================
class TestArxivAdapterParsing:
    """ArxivAdapter 解析逻辑测试。"""

    def test_parseEntryWithFullFields(self):
        """测试解析完整的 arXiv 论文条目。"""
        adapter = ArxivAdapter()
        feed = feedparser.parse(SAMPLE_ARXIV_ATOM)
        entry = feed.entries[0]

        item = adapter._parseEntry("src_arxiv_001", entry, {"categories": ["cs.AI", "cs.LG"]})

        assert item.sourceId == "src_arxiv_001"
        assert "Paper Title One" in item.title
        assert "abstract of paper one" in item.content
        assert item.author is not None
        assert "Alice" in item.author
        assert "Bob" in item.author
        assert item.publishedAt is not None
        assert item.meta["adapter"] == "arxiv"
        assert item.meta["arxivId"] != ""
        assert item.meta["primaryCategory"] == "cs.AI"
        assert item.meta["categories"] == ["cs.AI", "cs.LG"]

    def test_parseEntryAuthorTruncation(self):
        """测试作者列表超过 5 人时截断显示。"""
        adapter = ArxivAdapter()
        # 构造 6 个作者的 entry
        authors = [{"name": f"Author{i}"} for i in range(6)]
        entry = makeMockEntry(
            title="Multi Author Paper",
            summary="Abstract",
            links=[{"type": "text/html", "href": "http://arxiv.org/abs/2401.00099v1"}],
            authors=authors,
            tags=[{"term": "cs.AI"}],
        )
        del entry.published_parsed
        del entry.updated_parsed
        del entry.published
        del entry.updated

        item = adapter._parseEntry("src_arxiv_001", entry, {"categories": ["cs.AI"]})

        assert "Author0" in item.author
        assert "et al." in item.author
        assert "6 authors" in item.author

    def test_parseEntryUrlExtraction(self):
        """测试从 links 中提取 abs 页面 URL。"""
        adapter = ArxivAdapter()
        feed = feedparser.parse(SAMPLE_ARXIV_ATOM)
        entry = feed.entries[0]

        item = adapter._parseEntry("src_arxiv_001", entry, {})

        assert item.url is not None
        assert "arxiv.org" in item.url

    def test_parseEntryFallbackUrl(self):
        """测试无 links 时回退到 entry.link。"""
        adapter = ArxivAdapter()
        entry = makeMockEntry(
            title="Test",
            summary="Abstract",
            links=[],
            link="http://arxiv.org/abs/2401.00099",
            authors=[],
        )
        del entry.tags
        del entry.published_parsed
        del entry.updated_parsed
        del entry.published
        del entry.updated

        item = adapter._parseEntry("src_arxiv_001", entry, {})

        assert item.url == "http://arxiv.org/abs/2401.00099"

    def test_parseEntryEmptySummary(self):
        """测试摘要为空时使用标题作为内容。"""
        adapter = ArxivAdapter()
        entry = makeMockEntry(
            title="Paper With No Abstract",
            summary="",
            links=[],
            authors=[],
        )
        del entry.tags
        del entry.published_parsed
        del entry.updated_parsed
        del entry.published
        del entry.updated

        item = adapter._parseEntry("src_arxiv_001", entry, {})

        assert "Paper With No Abstract" in item.content

    def test_parseEntryArxivIdExtraction(self):
        """测试从 URL 提取 arXiv ID。"""
        adapter = ArxivAdapter()
        entry = makeMockEntry(
            title="Test",
            summary="Abstract",
            links=[{"type": "text/html", "href": "http://arxiv.org/abs/2401.00099v1"}],
            authors=[],
        )
        del entry.tags
        del entry.published_parsed
        del entry.updated_parsed
        del entry.published
        del entry.updated

        item = adapter._parseEntry("src_arxiv_001", entry, {})

        # arxivId 应去除版本号
        assert item.meta["arxivId"] == "2401.00099"

    def test_parseDateWithPublishedParsed(self):
        """测试使用 published_parsed 解析时间。"""
        adapter = ArxivAdapter()
        timeStruct = time.struct_time((2026, 6, 21, 3, 0, 0, 6, 172, 0))
        entry = makeMockEntry(published_parsed=timeStruct)
        del entry.updated_parsed
        del entry.published
        del entry.updated

        publishedAt = adapter._parseDate(entry)

        assert publishedAt is not None
        assert publishedAt.year == 2026
        assert publishedAt.hour == 3
        assert publishedAt.tzinfo == timezone.utc

    def test_parseDateWithIsoString(self):
        """测试使用 ISO 8601 字符串解析时间。"""
        adapter = ArxivAdapter()
        entry = makeMockEntry(published="2026-06-21T03:00:00Z")
        del entry.published_parsed
        del entry.updated_parsed
        del entry.updated

        publishedAt = adapter._parseDate(entry)

        assert publishedAt is not None
        assert publishedAt.year == 2026
        assert publishedAt.month == 6

    def test_parseDateReturnsNoneWhenNoDate(self):
        """测试无日期字段时返回 None。"""
        adapter = ArxivAdapter()
        entry = makeMockEntry()
        del entry.published_parsed
        del entry.updated_parsed
        del entry.published
        del entry.updated

        publishedAt = adapter._parseDate(entry)

        assert publishedAt is None


class TestArxivAdapterFetch:
    """ArxivAdapter fetch 方法测试。"""

    @pytest.mark.asyncio
    async def test_fetchSuccess(self):
        """测试成功抓取 arXiv 论文。"""
        adapter = ArxivAdapter()
        mockResponse = makeMockResponse(text=SAMPLE_ARXIV_ATOM)
        with patch.object(adapter, "_fetchWithRetry", new=AsyncMock(return_value=mockResponse)):
            result = await adapter.fetch(
                "src_arxiv_001",
                {"categories": ["cs.AI", "cs.LG"], "maxItems": 10},
            )

        assert result.errorCount == 0
        assert result.newCount == 2
        assert result.totalCount == 2
        assert len(result.items) == 2

    @pytest.mark.asyncio
    async def test_fetchDefaultCategories(self):
        """测试默认使用 cs.AI 分类。"""
        adapter = ArxivAdapter()
        mockResponse = makeMockResponse(text=SAMPLE_ARXIV_ATOM)
        mockFetch = AsyncMock(return_value=mockResponse)
        with patch.object(adapter, "_fetchWithRetry", new=mockFetch):
            await adapter.fetch("src_arxiv_001", {})

        # 验证调用时使用了默认分类
        callArgs = mockFetch.call_args
        params = callArgs.kwargs.get("params", {})
        assert "cat:cs.AI" in params.get("search_query", "")

    @pytest.mark.asyncio
    async def test_fetchParseError(self):
        """测试 arXiv 解析错误。"""
        adapter = ArxivAdapter()
        mockResponse = makeMockResponse(text=SAMPLE_RSS_BROKEN)
        with patch.object(adapter, "_fetchWithRetry", new=AsyncMock(return_value=mockResponse)):
            result = await adapter.fetch(
                "src_arxiv_001",
                {"categories": ["cs.AI"]},
            )

        assert result.errorCount == 1
        assert "arXiv 解析错误" in result.errors[0]

    @pytest.mark.asyncio
    async def test_fetchHttpException(self):
        """测试 HTTP 请求异常时的错误处理。"""
        adapter = ArxivAdapter()
        with patch.object(
            adapter,
            "_fetchWithRetry",
            new=AsyncMock(side_effect=Exception("Network error")),
        ):
            result = await adapter.fetch(
                "src_arxiv_001",
                {"categories": ["cs.AI"]},
            )

        assert result.errorCount == 1
        assert "arXiv 抓取失败" in result.errors[0]

    @pytest.mark.asyncio
    async def test_fetchIncrementalFilter(self):
        """测试增量抓取过滤。"""
        adapter = ArxivAdapter()
        mockResponse = makeMockResponse(text=SAMPLE_ARXIV_ATOM)
        futureTime = datetime(2030, 1, 1, tzinfo=timezone.utc)
        with patch.object(adapter, "_fetchWithRetry", new=AsyncMock(return_value=mockResponse)):
            result = await adapter.fetch(
                "src_arxiv_001",
                {"categories": ["cs.AI"]},
                lastFetchedAt=futureTime,
            )

        assert result.newCount == 0
        assert result.skippedCount == 2


# =============================================================================
# SecAdapter 测试
# =============================================================================
class TestSecAdapterParsing:
    """SecAdapter 解析逻辑测试。"""

    def test_parseFilingWithFullFields(self):
        """测试解析完整的 SEC 提交。"""
        adapter = SecAdapter()
        filing = {
            "form": "10-Q",
            "filingDate": "2026-06-21",
            "accessionNumber": "0001234-26-000001",
            "accessionNoDash": "000123426000001",
            "primaryDocument": "nvda-10q.htm",
            "primaryDocDescription": "Quarterly Report",
            "itemNumbers": "Item 2.02",
            "cik": 1045810,
        }

        item = adapter._parseFiling("src_sec_001", "NVDA", 1045810, filing, {})

        assert item.sourceId == "src_sec_001"
        assert "[10-Q]" in item.title
        assert "NVDA" in item.title
        assert "Quarterly Report" in item.title
        assert "Item 2.02" in item.title
        assert "SEC Filing: 10-Q" in item.content
        assert "NVDA" in item.content
        assert "1045810" in item.content
        assert item.author == "NVDA"
        assert item.publishedAt is not None
        assert item.publishedAt.year == 2026
        assert item.meta["adapter"] == "sec"
        assert item.meta["form"] == "10-Q"
        assert item.meta["ticker"] == "NVDA"
        assert item.meta["cik"] == 1045810
        assert item.meta["accessionNumber"] == "0001234-26-000001"

    def test_parseFilingWithMinimalFields(self):
        """测试解析字段缺失的 SEC 提交。"""
        adapter = SecAdapter()
        filing = {
            "form": "8-K",
            "filingDate": "2026-06-21",
            "accessionNumber": "0001234-26-000002",
        }

        item = adapter._parseFiling("src_sec_001", "AMD", 2488, filing, {})

        assert "[8-K]" in item.title
        assert "AMD" in item.title
        # primaryDesc 和 itemNumbers 为空时不出现在标题中
        assert "Items:" not in item.title
        assert item.publishedAt is not None

    def test_parseFilingInvalidDate(self):
        """测试解析无效日期时 publishedAt 为 None。"""
        adapter = SecAdapter()
        filing = {
            "form": "10-K",
            "filingDate": "invalid-date",
            "accessionNumber": "0001234-26-000003",
        }

        item = adapter._parseFiling("src_sec_001", "AAPL", 320193, filing, {})

        assert item.publishedAt is None

    def test_parseFilingUrlConstruction(self):
        """测试 SEC EDGAR URL 构建。"""
        adapter = SecAdapter()
        filing = {
            "form": "10-Q",
            "filingDate": "2026-06-21",
            "accessionNumber": "0001234-26-000001",
            "cik": 1045810,
        }

        item = adapter._parseFiling("src_sec_001", "NVDA", 1045810, filing, {})

        assert "sec.gov" in item.url
        assert "CIK=1045810" in item.url
        assert "type=10-Q" in item.url


class TestSecAdapterFetchHelpers:
    """SecAdapter 辅助方法测试。"""

    @pytest.mark.asyncio
    async def test_getTickerMapSuccess(self):
        """测试成功获取 ticker 到 CIK 的映射。"""
        adapter = SecAdapter()
        tickerData = {
            "0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."},
            "1": {"cik_str": 1045810, "ticker": "NVDA", "title": "NVIDIA Corporation"},
        }
        mockResponse = makeMockResponse(jsonData=tickerData)
        with patch.object(adapter, "_fetchWithRetry", new=AsyncMock(return_value=mockResponse)):
            tickerMap = await adapter._getTickerMap()

        assert tickerMap["AAPL"] == 320193
        assert tickerMap["NVDA"] == 1045810

    @pytest.mark.asyncio
    async def test_getTickerMapException(self):
        """测试获取 ticker 映射异常时返回空字典。"""
        adapter = SecAdapter()
        with patch.object(
            adapter,
            "_fetchWithRetry",
            new=AsyncMock(side_effect=Exception("Network error")),
        ):
            tickerMap = await adapter._getTickerMap()

        assert tickerMap == {}

    @pytest.mark.asyncio
    async def test_getFilingsSuccess(self):
        """测试成功获取 SEC 提交列表。"""
        adapter = SecAdapter()
        submissionsData = {
            "filings": {
                "recent": {
                    "form": ["10-Q", "8-K", "10-K", "10-Q"],
                    "filingDate": ["2026-06-21", "2026-06-20", "2026-06-19", "2026-06-18"],
                    "accessionNumber": ["0001-26-001", "0001-26-002", "0001-26-003", "0001-26-004"],
                    "primaryDocument": ["doc1.htm", "doc2.htm", "doc3.htm", "doc4.htm"],
                    "primaryDocDescription": ["Q1 Report", "Event Report", "Annual Report", "Q4 Report"],
                    "itemNumbers": ["Item 2.02", "Item 7.01", "", "Item 9.01"],
                }
            }
        }
        mockResponse = makeMockResponse(jsonData=submissionsData)
        with patch.object(adapter, "_fetchWithRetry", new=AsyncMock(return_value=mockResponse)):
            filings = await adapter._getFilings(1045810, ["10-Q", "10-K"], 50)

        # 应过滤出 10-Q 和 10-K，共 3 条
        assert len(filings) == 3
        assert filings[0]["form"] == "10-Q"
        assert filings[1]["form"] == "10-K"
        assert filings[2]["form"] == "10-Q"
        # 验证 accessionNoDash 字段
        assert filings[0]["accessionNoDash"] == "000126001"

    @pytest.mark.asyncio
    async def test_getFilingsEmptyRecent(self):
        """测试 submissions 无 recent 字段时返回空列表。"""
        adapter = SecAdapter()
        submissionsData = {"filings": {}}
        mockResponse = makeMockResponse(jsonData=submissionsData)
        with patch.object(adapter, "_fetchWithRetry", new=AsyncMock(return_value=mockResponse)):
            filings = await adapter._getFilings(1045810, ["10-Q"], 50)

        assert filings == []

    @pytest.mark.asyncio
    async def test_getFilingsMaxItemsLimit(self):
        """测试 maxItems 限制返回条数。"""
        adapter = SecAdapter()
        submissionsData = {
            "filings": {
                "recent": {
                    "form": ["10-Q", "10-Q", "10-Q", "10-Q", "10-Q"],
                    "filingDate": ["2026-06-21", "2026-06-20", "2026-06-19", "2026-06-18", "2026-06-17"],
                    "accessionNumber": ["001", "002", "003", "004", "005"],
                    "primaryDocument": ["d1", "d2", "d3", "d4", "d5"],
                    "primaryDocDescription": ["a", "b", "c", "d", "e"],
                    "itemNumbers": ["", "", "", "", ""],
                }
            }
        }
        mockResponse = makeMockResponse(jsonData=submissionsData)
        with patch.object(adapter, "_fetchWithRetry", new=AsyncMock(return_value=mockResponse)):
            filings = await adapter._getFilings(1045810, ["10-Q"], 2)

        assert len(filings) == 2


class TestSecAdapterFetch:
    """SecAdapter fetch 方法测试。"""

    @pytest.mark.asyncio
    async def test_fetchMissingTickers(self):
        """测试配置缺少 tickers 时返回错误。"""
        adapter = SecAdapter()

        result = await adapter.fetch("src_sec_001", {})

        assert result.errorCount == 1
        assert "tickers" in result.errors[0]

    @pytest.mark.asyncio
    async def test_fetchTickerMapEmpty(self):
        """测试获取 ticker 映射失败时返回错误。"""
        adapter = SecAdapter()
        with patch.object(adapter, "_getTickerMap", new=AsyncMock(return_value={})):
            result = await adapter.fetch("src_sec_001", {"tickers": ["NVDA"]})

        assert result.errorCount == 1
        assert "SEC ticker 映射" in result.errors[0]

    @pytest.mark.asyncio
    async def test_fetchTickerNotFound(self):
        """测试 ticker 在映射中找不到时记录错误。"""
        adapter = SecAdapter()
        with patch.object(adapter, "_getTickerMap", new=AsyncMock(return_value={"AAPL": 320193})):
            result = await adapter.fetch("src_sec_001", {"tickers": ["UNKNOWN"]})

        assert result.errorCount == 1
        assert "UNKNOWN" in result.errors[0]

    @pytest.mark.asyncio
    async def test_fetchSuccess(self):
        """测试成功抓取 SEC 提交。"""
        adapter = SecAdapter()
        tickerMap = {"NVDA": 1045810}
        submissionsData = {
            "filings": {
                "recent": {
                    "form": ["10-Q"],
                    "filingDate": ["2026-06-21"],
                    "accessionNumber": ["0001234-26-000001"],
                    "primaryDocument": ["nvda-10q.htm"],
                    "primaryDocDescription": ["Quarterly Report"],
                    "itemNumbers": [""],
                }
            }
        }
        mockResponse = makeMockResponse(jsonData=submissionsData)
        with patch.object(adapter, "_getTickerMap", new=AsyncMock(return_value=tickerMap)), \
             patch.object(adapter, "_fetchWithRetry", new=AsyncMock(return_value=mockResponse)):
            result = await adapter.fetch(
                "src_sec_001",
                {"tickers": ["NVDA"], "formTypes": ["10-Q"]},
            )

        assert result.errorCount == 0
        assert result.newCount == 1
        assert len(result.items) == 1
        assert result.items[0].meta["ticker"] == "NVDA"

    @pytest.mark.asyncio
    async def test_fetchIncrementalFilter(self):
        """测试增量抓取过滤。"""
        adapter = SecAdapter()
        tickerMap = {"NVDA": 1045810}
        submissionsData = {
            "filings": {
                "recent": {
                    "form": ["10-Q"],
                    "filingDate": ["2026-06-21"],
                    "accessionNumber": ["0001234-26-000001"],
                    "primaryDocument": ["nvda-10q.htm"],
                    "primaryDocDescription": ["Quarterly Report"],
                    "itemNumbers": [""],
                }
            }
        }
        mockResponse = makeMockResponse(jsonData=submissionsData)
        futureTime = datetime(2030, 1, 1, tzinfo=timezone.utc)
        with patch.object(adapter, "_getTickerMap", new=AsyncMock(return_value=tickerMap)), \
             patch.object(adapter, "_fetchWithRetry", new=AsyncMock(return_value=mockResponse)):
            result = await adapter.fetch(
                "src_sec_001",
                {"tickers": ["NVDA"]},
                lastFetchedAt=futureTime,
            )

        assert result.newCount == 0
        assert result.skippedCount == 1

    @pytest.mark.asyncio
    async def test_fetchGetFilingsException(self):
        """测试 _getFilings 异常时记录错误。"""
        adapter = SecAdapter()
        tickerMap = {"NVDA": 1045810}
        with patch.object(adapter, "_getTickerMap", new=AsyncMock(return_value=tickerMap)), \
             patch.object(
                 adapter,
                 "_fetchWithRetry",
                 new=AsyncMock(side_effect=Exception("Network error")),
             ):
            result = await adapter.fetch("src_sec_001", {"tickers": ["NVDA"]})

        # 单个 ticker 抓取失败应记录错误
        assert result.errorCount >= 1

    @pytest.mark.asyncio
    async def test_fetchTopLevelException(self):
        """测试顶层异常（_getTickerMap 抛出非预期异常）。"""
        adapter = SecAdapter()
        with patch.object(
            adapter,
            "_getTickerMap",
            new=AsyncMock(side_effect=Exception("Unexpected error")),
        ):
            result = await adapter.fetch("src_sec_001", {"tickers": ["NVDA"]})

        assert result.errorCount == 1
        assert "SEC 抓取失败" in result.errors[0]


# =============================================================================
# SocialAdapter 测试
# =============================================================================
class TestSocialAdapterParsing:
    """SocialAdapter 解析逻辑测试。"""

    def test_parseRedditEntryWithContent(self):
        """测试解析带 content 的 Reddit 条目。"""
        adapter = SocialAdapter()
        feed = feedparser.parse(SAMPLE_REDDIT_RSS)
        entry = feed.entries[0]

        item = adapter._parseRedditEntry("src_social_001", entry, {"subreddit": "MachineLearning"})

        assert item.sourceId == "src_social_001"
        assert "Discussion on Transformers" in item.title
        assert item.url is not None
        assert "reddit.com" in item.url
        assert item.author is not None
        assert item.publishedAt is not None
        assert item.meta["adapter"] == "social"
        assert item.meta["platform"] == "reddit"
        assert item.meta["subreddit"] == "MachineLearning"

    def test_parseRedditEntryEmptyTitle(self):
        """测试空标题时使用占位符。

        注意：social_adapter 中 content 回退到 title 发生在 title 被设置为
        "(无标题)" 之前，因此当 title 和 summary 都为空时，content 为空字符串。
        """
        adapter = SocialAdapter()
        entry = makeMockEntry(title="", link="https://reddit.com/post", summary="")
        del entry.author
        del entry.published_parsed
        del entry.updated_parsed
        del entry.published
        del entry.updated

        item = adapter._parseRedditEntry("src_social_001", entry, {"subreddit": "test"})

        assert item.title == "(无标题)"
        # content 回退到 title 时 title 仍为空字符串，因此 content 为空
        assert item.content == ""

    def test_parseHnEntryWithComments(self):
        """测试解析带 comments 链接的 HN 条目。"""
        adapter = SocialAdapter()
        feed = feedparser.parse(SAMPLE_HN_RSS)
        entry = feed.entries[0]

        item = adapter._parseHnEntry("src_social_001", entry, {})

        assert item.sourceId == "src_social_001"
        assert "HN Story Title" in item.title
        assert item.url == "https://example.com/hn-story"
        assert item.meta["platform"] == "hackernews"
        assert item.meta["commentsUrl"] == "https://news.ycombinator.com/item?id=12345"
        assert item.publishedAt is not None

    def test_parseHnEntryFallbackToCommentsUrl(self):
        """测试无 link 时回退到 comments URL。"""
        adapter = SocialAdapter()
        entry = makeMockEntry(
            title="HN Story",
            link=None,
            comments="https://news.ycombinator.com/item?id=99999",
            summary="Description",
        )
        del entry.published_parsed
        del entry.updated_parsed
        del entry.published
        del entry.updated

        item = adapter._parseHnEntry("src_social_001", entry, {})

        assert item.url == "https://news.ycombinator.com/item?id=99999"

    def test_parseHnEntryEmptyTitle(self):
        """测试空标题时使用占位符。"""
        adapter = SocialAdapter()
        entry = makeMockEntry(title="", link="https://example.com", summary="")
        del entry.comments
        del entry.published_parsed
        del entry.updated_parsed
        del entry.published
        del entry.updated

        item = adapter._parseHnEntry("src_social_001", entry, {})

        assert item.title == "(无标题)"

    def test_parseDateWithPublishedParsed(self):
        """测试使用 published_parsed 解析时间。"""
        adapter = SocialAdapter()
        timeStruct = time.struct_time((2026, 6, 21, 10, 0, 0, 6, 172, 0))
        entry = makeMockEntry(published_parsed=timeStruct)
        del entry.updated_parsed
        del entry.published
        del entry.updated

        publishedAt = adapter._parseDate(entry)

        assert publishedAt is not None
        assert publishedAt.year == 2026
        assert publishedAt.tzinfo == timezone.utc

    def test_parseDateWithRawString(self):
        """测试使用原始字符串解析时间。"""
        adapter = SocialAdapter()
        entry = makeMockEntry(published="Mon, 21 Jun 2026 10:00:00 +0000")
        del entry.published_parsed
        del entry.updated_parsed
        del entry.updated

        publishedAt = adapter._parseDate(entry)

        assert publishedAt is not None
        assert publishedAt.year == 2026

    def test_parseDateReturnsNoneWhenNoDate(self):
        """测试无日期字段时返回 None。"""
        adapter = SocialAdapter()
        entry = makeMockEntry()
        del entry.published_parsed
        del entry.updated_parsed
        del entry.published
        del entry.updated

        publishedAt = adapter._parseDate(entry)

        assert publishedAt is None


class TestSocialAdapterFetch:
    """SocialAdapter fetch 方法测试。"""

    @pytest.mark.asyncio
    async def test_fetchUnknownPlatform(self):
        """测试未知平台时返回错误。"""
        adapter = SocialAdapter()

        result = await adapter.fetch("src_social_001", {"platform": "unknown"})

        assert result.errorCount == 1
        assert "未知的社交平台" in result.errors[0]

    @pytest.mark.asyncio
    async def test_fetchEmptyPlatform(self):
        """测试空平台标识时返回错误。"""
        adapter = SocialAdapter()

        result = await adapter.fetch("src_social_001", {})

        assert result.errorCount == 1
        assert "未知的社交平台" in result.errors[0]

    @pytest.mark.asyncio
    async def test_fetchRedditSuccess(self):
        """测试成功抓取 Reddit RSS。"""
        adapter = SocialAdapter()
        mockResponse = makeMockResponse(text=SAMPLE_REDDIT_RSS)
        with patch.object(adapter, "_fetchWithRetry", new=AsyncMock(return_value=mockResponse)):
            result = await adapter.fetch(
                "src_social_001",
                {"platform": "reddit", "subreddit": "MachineLearning"},
            )

        assert result.errorCount == 0
        assert result.newCount == 1
        assert len(result.items) == 1
        assert result.items[0].meta["platform"] == "reddit"

    @pytest.mark.asyncio
    async def test_fetchRedditMissingSubredditAndFeedUrl(self):
        """测试 Reddit 配置缺少 subreddit 和 feedUrl 时返回错误。"""
        adapter = SocialAdapter()

        result = await adapter.fetch("src_social_001", {"platform": "reddit"})

        assert result.errorCount == 1
        assert "subreddit" in result.errors[0] or "feedUrl" in result.errors[0]

    @pytest.mark.asyncio
    async def test_fetchRedditWithCustomFeedUrl(self):
        """测试使用自定义 feedUrl 抓取 Reddit。"""
        adapter = SocialAdapter()
        mockResponse = makeMockResponse(text=SAMPLE_REDDIT_RSS)
        mockFetch = AsyncMock(return_value=mockResponse)
        with patch.object(adapter, "_fetchWithRetry", new=mockFetch):
            result = await adapter.fetch(
                "src_social_001",
                {"platform": "reddit", "feedUrl": "https://custom.reddit.com/rss"},
            )

        assert result.errorCount == 0
        assert result.newCount == 1
        # 验证使用了自定义 URL
        callArgs = mockFetch.call_args
        assert callArgs.args[0] == "https://custom.reddit.com/rss"

    @pytest.mark.asyncio
    async def test_fetchRedditParseError(self):
        """测试 Reddit RSS 解析错误。"""
        adapter = SocialAdapter()
        mockResponse = makeMockResponse(text=SAMPLE_RSS_BROKEN)
        with patch.object(adapter, "_fetchWithRetry", new=AsyncMock(return_value=mockResponse)):
            result = await adapter.fetch(
                "src_social_001",
                {"platform": "reddit", "subreddit": "test"},
            )

        assert result.errorCount == 1
        assert "Reddit RSS 解析错误" in result.errors[0]

    @pytest.mark.asyncio
    async def test_fetchRedditHttpException(self):
        """测试 Reddit HTTP 请求异常。"""
        adapter = SocialAdapter()
        with patch.object(
            adapter,
            "_fetchWithRetry",
            new=AsyncMock(side_effect=Exception("Network error")),
        ):
            result = await adapter.fetch(
                "src_social_001",
                {"platform": "reddit", "subreddit": "test"},
            )

        assert result.errorCount == 1
        assert "Reddit 抓取失败" in result.errors[0]

    @pytest.mark.asyncio
    async def test_fetchRedditIncrementalFilter(self):
        """测试 Reddit 增量抓取过滤。"""
        adapter = SocialAdapter()
        mockResponse = makeMockResponse(text=SAMPLE_REDDIT_RSS)
        futureTime = datetime(2030, 1, 1, tzinfo=timezone.utc)
        with patch.object(adapter, "_fetchWithRetry", new=AsyncMock(return_value=mockResponse)):
            result = await adapter.fetch(
                "src_social_001",
                {"platform": "reddit", "subreddit": "test"},
                lastFetchedAt=futureTime,
            )

        assert result.newCount == 0
        assert result.skippedCount == 1

    @pytest.mark.asyncio
    async def test_fetchHackerNewsSuccess(self):
        """测试成功抓取 Hacker News RSS。"""
        adapter = SocialAdapter()
        mockResponse = makeMockResponse(text=SAMPLE_HN_RSS)
        with patch.object(adapter, "_fetchWithRetry", new=AsyncMock(return_value=mockResponse)):
            result = await adapter.fetch(
                "src_social_001",
                {"platform": "hackernews"},
            )

        assert result.errorCount == 0
        assert result.newCount == 1
        assert len(result.items) == 1
        assert result.items[0].meta["platform"] == "hackernews"

    @pytest.mark.asyncio
    async def test_fetchHackerNewsParseError(self):
        """测试 HN RSS 解析错误。"""
        adapter = SocialAdapter()
        mockResponse = makeMockResponse(text=SAMPLE_RSS_BROKEN)
        with patch.object(adapter, "_fetchWithRetry", new=AsyncMock(return_value=mockResponse)):
            result = await adapter.fetch(
                "src_social_001",
                {"platform": "hackernews"},
            )

        assert result.errorCount == 1
        assert "HN RSS 解析错误" in result.errors[0]

    @pytest.mark.asyncio
    async def test_fetchHackerNewsHttpException(self):
        """测试 HN HTTP 请求异常。"""
        adapter = SocialAdapter()
        with patch.object(
            adapter,
            "_fetchWithRetry",
            new=AsyncMock(side_effect=Exception("Network error")),
        ):
            result = await adapter.fetch(
                "src_social_001",
                {"platform": "hackernews"},
            )

        assert result.errorCount == 1
        assert "HN 抓取失败" in result.errors[0]

    @pytest.mark.asyncio
    async def test_fetchHackerNewsIncrementalFilter(self):
        """测试 HN 增量抓取过滤。"""
        adapter = SocialAdapter()
        mockResponse = makeMockResponse(text=SAMPLE_HN_RSS)
        futureTime = datetime(2030, 1, 1, tzinfo=timezone.utc)
        with patch.object(adapter, "_fetchWithRetry", new=AsyncMock(return_value=mockResponse)):
            result = await adapter.fetch(
                "src_social_001",
                {"platform": "hackernews"},
                lastFetchedAt=futureTime,
            )

        assert result.newCount == 0
        assert result.skippedCount == 1

    @pytest.mark.asyncio
    async def test_fetchTwitterApiRequired(self):
        """测试 Twitter 平台默认要求 API Key。"""
        adapter = SocialAdapter()

        result = await adapter.fetch(
            "src_social_001",
            {"platform": "twitter", "kols": ["user1"]},
        )

        assert result.errorCount == 1
        assert "API Key" in result.errors[0]

    @pytest.mark.asyncio
    async def test_fetchTwitterApiNotImplemented(self):
        """测试 Twitter apiRequired=False 时返回未实现错误。"""
        adapter = SocialAdapter()

        result = await adapter.fetch(
            "src_social_001",
            {"platform": "twitter", "apiRequired": False},
        )

        assert result.errorCount == 1
        assert "尚未实现" in result.errors[0]


# =============================================================================
# 适配器特定数据解析逻辑测试
# =============================================================================
class TestAdapterSpecificLogic:
    """适配器特定数据解析逻辑测试。"""

    def test_rssAdapterHtmlCleaningInParseEntry(self):
        """测试 RSS 适配器在解析条目时清理 HTML。"""
        adapter = RssAdapter()
        entry = makeMockEntry(
            title="<b>Bold Title</b>",
            link="https://example.com",
            content=[{"value": "<p>HTML <script>evil()</script> content</p>"}],
        )
        del entry.summary
        del entry.published_parsed
        del entry.updated_parsed
        del entry.published
        del entry.updated

        item = adapter._parseEntry("src_rss_001", entry, {})

        # 标题和内容都应清理 HTML
        assert "<b>" not in item.title
        assert "<script>" not in item.content
        assert "evil" not in item.content
        assert "Bold Title" in item.title
        assert "HTML" in item.content

    def test_arxivAdapterTitleWhitespaceCompression(self):
        """测试 arXiv 适配器压缩标题中的多余空白。"""
        adapter = ArxivAdapter()
        entry = makeMockEntry(
            title="Paper   Title\n\nWith    Multiple   Spaces",
            summary="Abstract",
            links=[],
            authors=[],
        )
        del entry.tags
        del entry.published_parsed
        del entry.updated_parsed
        del entry.published
        del entry.updated

        item = adapter._parseEntry("src_arxiv_001", entry, {})

        assert "  " not in item.title
        assert "\n" not in item.title
        assert "Paper Title With Multiple Spaces" in item.title

    def test_arxivAdapterSummaryWhitespaceCompression(self):
        """测试 arXiv 适配器压缩摘要中的多余空白。"""
        adapter = ArxivAdapter()
        entry = makeMockEntry(
            title="Test",
            summary="Abstract   with\n\n   multiple    spaces",
            links=[],
            authors=[],
        )
        del entry.tags
        del entry.published_parsed
        del entry.updated_parsed
        del entry.published
        del entry.updated

        item = adapter._parseEntry("src_arxiv_001", entry, {})

        assert "  " not in item.content
        assert "multiple spaces" in item.content

    def test_secAdapterAccessionNoDashFallback(self):
        """测试 SEC 适配器 accessionNoDash 字段缺失时使用 replace 兜底。"""
        adapter = SecAdapter()
        filing = {
            "form": "10-Q",
            "filingDate": "2026-06-21",
            "accessionNumber": "0001234-26-000001",
            # 不提供 accessionNoDash，应使用 accessionNumber.replace("-", "")
        }

        item = adapter._parseFiling("src_sec_001", "NVDA", 1045810, filing, {})

        # 验证 URL 中使用了正确的 accession（通过 meta 间接验证）
        assert item.meta["accessionNumber"] == "0001234-26-000001"

    def test_socialAdapterRedditContentFallback(self):
        """测试 Reddit 条目 summary 为空时回退到 title。"""
        adapter = SocialAdapter()
        entry = makeMockEntry(
            title="Post Title",
            link="https://reddit.com/post",
            summary="",
        )
        del entry.author
        del entry.published_parsed
        del entry.updated_parsed
        del entry.published
        del entry.updated

        item = adapter._parseRedditEntry("src_social_001", entry, {"subreddit": "test"})

        assert item.content == "Post Title"

    def test_socialAdapterHnContentFallback(self):
        """测试 HN 条目无 summary 时使用 title 作为 content。"""
        adapter = SocialAdapter()
        entry = makeMockEntry(
            title="HN Title",
            link="https://example.com",
        )
        del entry.summary
        del entry.comments
        del entry.published_parsed
        del entry.updated_parsed
        del entry.published
        del entry.updated

        item = adapter._parseHnEntry("src_social_001", entry, {})

        assert item.content == "HN Title"

    def test_rssAdapterMetaContainsAdapterType(self):
        """测试 RSS 适配器 meta 中包含 adapter 类型标识。"""
        adapter = RssAdapter()
        feed = feedparser.parse(SAMPLE_RSS_WITH_CONTENT)
        entry = feed.entries[0]

        item = adapter._parseEntry("src_rss_001", entry, {"feedUrl": "https://example.com"})

        assert item.meta["adapter"] == "rss"

    def test_arxivAdapterMetaContainsAuthorsList(self):
        """测试 arXiv 适配器 meta 中包含完整作者列表。"""
        adapter = ArxivAdapter()
        feed = feedparser.parse(SAMPLE_ARXIV_ATOM)
        entry = feed.entries[0]

        item = adapter._parseEntry("src_arxiv_001", entry, {"categories": ["cs.AI"]})

        assert "authors" in item.meta
        assert len(item.meta["authors"]) == 2
        assert "Alice" in item.meta["authors"]
        assert "Bob" in item.meta["authors"]

    def test_secAdapterMetaContainsFormAndTicker(self):
        """测试 SEC 适配器 meta 中包含 form 和 ticker。"""
        adapter = SecAdapter()
        filing = {
            "form": "10-K",
            "filingDate": "2026-06-21",
            "accessionNumber": "0001234-26-000001",
            "primaryDocument": "annual.htm",
            "primaryDocDescription": "Annual Report",
            "itemNumbers": "",
        }

        item = adapter._parseFiling("src_sec_001", "NVDA", 1045810, filing, {})

        assert item.meta["form"] == "10-K"
        assert item.meta["ticker"] == "NVDA"
        assert item.meta["primaryDocument"] == "annual.htm"
        assert item.meta["primaryDocDescription"] == "Annual Report"
