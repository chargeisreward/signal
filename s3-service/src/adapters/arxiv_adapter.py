"""
S3 Service — arXiv 信源适配器

抓取 arXiv 预印本论文，支持：
  - cs.AI (Artificial Intelligence)
  - cs.LG (Machine Learning)
  - cs.AR (Hardware Architecture)

使用 arXiv API (Atom 1.0 格式) 获取最新论文。
支持增量抓取（基于 lastFetchedAt）和按分类过滤。
"""

import time
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any

import feedparser
from bs4 import BeautifulSoup

from src.adapters.base import BaseAdapter, RawItemData, AdapterResult
import structlog

logger = structlog.get_logger(__name__)


class ArxivAdapter(BaseAdapter):
    """
    arXiv 论文信源适配器。

    使用 arXiv API 获取最新论文。
    API 端点：http://export.arxiv.org/api/query

    配置参数（source.config）：
      - categories: arXiv 分类列表（如 ["cs.AI", "cs.LG"]）
      - maxItems: 最大抓取条数（默认 50）
    """

    adapterType = "arxiv"

    # arXiv API 端点
    apiUrl = "http://export.arxiv.org/api/query"

    # 默认最大抓取条数
    defaultMaxItems = 50

    async def fetch(
        self,
        sourceId: str,
        sourceConfig: Dict[str, Any],
        lastFetchedAt: Optional[datetime] = None,
    ) -> AdapterResult:
        """
        抓取 arXiv 论文。

        流程：
          1. 构建 arXiv API 查询（按分类）
          2. 获取 Atom 1.0 格式响应
          3. 用 feedparser 解析
          4. 过滤增量条目
          5. 转换为 RawItemData 列表

        Args:
            sourceId: 信源 ID
            sourceConfig: 信源配置，需包含 categories
            lastFetchedAt: 上次抓取时间

        Returns:
            AdapterResult: 抓取结果
        """
        startTime = time.time()
        result = AdapterResult()

        categories = sourceConfig.get("categories", ["cs.AI"])
        maxItems = sourceConfig.get("maxItems", self.defaultMaxItems)

        # 构建查询参数
        # arXiv API 的 cat 查询格式: cat:cs.AI OR cat:cs.LG
        catQuery = " OR ".join(f"cat:{cat}" for cat in categories)
        params = {
            "search_query": catQuery,
            "sortBy": "submittedDate",
            "sortOrder": "descending",
            "max_results": str(maxItems),
            "start": "0",
        }

        try:
            # 获取 arXiv API 响应
            response = await self._fetchWithRetry(self.apiUrl, params=params)
            atomContent = response.text

            # 解析 Atom 1.0
            feed = feedparser.parse(atomContent)

            if feed.bozo and not feed.entries:
                result.errors.append(f"arXiv 解析错误: {feed.bozo_exception}")
                result.errorCount = 1
                logger.warning(
                    "arxiv_parse_error",
                    sourceId=sourceId,
                    categories=categories,
                    error=str(feed.bozo_exception),
                )
                return result

            # 处理每条论文
            for entry in feed.entries[:maxItems]:
                try:
                    item = self._parseEntry(sourceId, entry, sourceConfig)

                    # 增量抓取过滤
                    if not self._shouldFetch(item.publishedAt, lastFetchedAt):
                        result.skippedCount += 1
                        continue

                    result.items.append(item)
                    result.newCount += 1

                except Exception as e:
                    result.errorCount += 1
                    result.errors.append(f"论文解析失败: {e}")
                    logger.warning(
                        "arxiv_entry_parse_error",
                        sourceId=sourceId,
                        error=str(e),
                        entryTitle=getattr(entry, "title", "N/A"),
                    )

            result.totalCount = len(feed.entries)
            logger.info(
                "arxiv_fetch_success",
                sourceId=sourceId,
                categories=categories,
                total=len(feed.entries),
                new=result.newCount,
                skipped=result.skippedCount,
            )

        except Exception as e:
            result.errorCount += 1
            result.errors.append(f"arXiv 抓取失败: {e}")
            logger.error(
                "arxiv_fetch_error",
                sourceId=sourceId,
                categories=categories,
                error=str(e),
            )

        result.durationMs = int((time.time() - startTime) * 1000)
        return result

    def _parseEntry(
        self,
        sourceId: str,
        entry: Any,
        sourceConfig: Dict[str, Any],
    ) -> RawItemData:
        """
        解析 arXiv 论文条目为 RawItemData。

        arXiv Atom 1.0 格式字段：
          - title: 论文标题
          - summary: 论文摘要
          - link: 论文 PDF/abs 页面 URL
          - authors: 作者列表
          - published: 提交时间
          - arxiv:primary_category: 主分类

        Args:
            sourceId: 信源 ID
            entry: feedparser 条目对象
            sourceConfig: 信源配置

        Returns:
            RawItemData: 原始内容数据
        """
        # 标题（arXiv 标题可能含多余空白）
        title = getattr(entry, "title", "").strip()
        title = " ".join(title.split())  # 压缩空白

        # 摘要作为内容
        summary = getattr(entry, "summary", "").strip()
        content = " ".join(summary.split()) if summary else title

        # URL：优先取 abs 页面链接
        url = None
        for link in getattr(entry, "links", []):
            if link.get("type") == "text/html" or "abs" in link.get("href", ""):
                url = link.get("href")
                break
        if not url:
            url = getattr(entry, "link", None)

        # 作者列表
        authors = []
        for author in getattr(entry, "authors", []):
            name = author.get("name", "")
            if name:
                authors.append(name)
        authorStr = ", ".join(authors[:5]) if authors else None
        if len(authors) > 5:
            authorStr += f" et al. ({len(authors)} authors)"

        # 发布时间
        publishedAt = self._parseDate(entry)

        # arXiv 特定元数据
        primaryCategory = ""
        if hasattr(entry, "tags"):
            tags = getattr(entry, "tags", [])
            if tags:
                primaryCategory = tags[0].get("term", "")

        # arXiv ID（从 URL 提取）
        arxivId = ""
        if url:
            parts = url.split("/abs/")
            if len(parts) > 1:
                arxivId = parts[1].split("v")[0] if "v" in parts[1] else parts[1]

        return RawItemData(
            sourceId=sourceId,
            title=title or "(无标题)",
            content=content,
            url=url,
            author=authorStr,
            publishedAt=publishedAt,
            meta={
                "adapter": self.adapterType,
                "arxivId": arxivId,
                "primaryCategory": primaryCategory,
                "categories": sourceConfig.get("categories", []),
                "authors": authors,
            },
        )

    def _parseDate(self, entry: Any) -> Optional[datetime]:
        """
        解析 arXiv 论文的发布时间。

        arXiv 使用 ISO 8601 格式的时间字符串。

        Args:
            entry: feedparser 条目对象

        Returns:
            Optional[datetime]: 发布时间
        """
        # 优先使用 published_parsed
        for field in ("published_parsed", "updated_parsed"):
            timeStruct = getattr(entry, field, None)
            if timeStruct:
                try:
                    return datetime(*timeStruct[:6], tzinfo=timezone.utc)
                except Exception:
                    pass

        # 回退到原始字符串
        for field in ("published", "updated"):
            dateStr = getattr(entry, field, None)
            if dateStr:
                try:
                    # arXiv 使用 ISO 8601 格式
                    # 例: 2026-06-21T03:00:00Z
                    dateStr = dateStr.replace("Z", "+00:00")
                    return datetime.fromisoformat(dateStr)
                except Exception:
                    pass

        return None
