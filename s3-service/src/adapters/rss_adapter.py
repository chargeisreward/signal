"""
S3 Service — RSS 信源适配器

抓取 RSS/Atom 订阅源，支持：
  - SemiAnalysis / Stratechery / TrendForce 等 Newsletter RSS
  - SK Hynix / Micron / Samsung / ASML / NVIDIA 等 IR RSS
  - 通用 RSS 2.0 / Atom 1.0 格式

使用 feedparser 解析 RSS，httpx 获取内容。
支持增量抓取（基于 lastFetchedAt）和内容去重（基于 hash）。
"""

import re
import time
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any
from email.utils import parsedate_to_datetime

import feedparser
from bs4 import BeautifulSoup

from src.adapters.base import BaseAdapter, RawItemData, AdapterResult
import structlog

logger = structlog.get_logger(__name__)


class RssAdapter(BaseAdapter):
    """
    RSS/Atom 信源适配器。

    适用于所有提供 RSS/Atom 订阅源的信源。
    配置参数（source.config）：
      - feedUrl: RSS 订阅地址（必填）
      - maxItems: 最大抓取条数（默认 50）
    """

    adapterType = "rss"

    # 默认最大抓取条数
    defaultMaxItems = 50

    async def fetch(
        self,
        sourceId: str,
        sourceConfig: Dict[str, Any],
        lastFetchedAt: Optional[datetime] = None,
    ) -> AdapterResult:
        """
        抓取 RSS 订阅源。

        流程：
          1. 获取 RSS XML 内容
          2. 用 feedparser 解析
          3. 过滤增量条目（publishedAt > lastFetchedAt）
          4. 转换为 RawItemData 列表

        Args:
            sourceId: 信源 ID
            sourceConfig: 信源配置，需包含 feedUrl
            lastFetchedAt: 上次抓取时间

        Returns:
            AdapterResult: 抓取结果
        """
        startTime = time.time()
        result = AdapterResult()

        feedUrl = sourceConfig.get("feedUrl")
        if not feedUrl:
            result.errors.append("配置缺少 feedUrl")
            result.errorCount = 1
            return result

        maxItems = sourceConfig.get("maxItems", self.defaultMaxItems)

        try:
            # 获取 RSS 内容
            response = await self._fetchWithRetry(feedUrl)
            rssContent = response.text

            # 解析 RSS
            feed = feedparser.parse(rssContent)

            if feed.bozo and not feed.entries:
                result.errors.append(f"RSS 解析错误: {feed.bozo_exception}")
                result.errorCount = 1
                logger.warning(
                    "rss_parse_error",
                    sourceId=sourceId,
                    feedUrl=feedUrl,
                    error=str(feed.bozo_exception),
                )
                return result

            # 处理每条条目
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
                    result.errors.append(f"条目解析失败: {e}")
                    logger.warning(
                        "entry_parse_error",
                        sourceId=sourceId,
                        error=str(e),
                        entryTitle=getattr(entry, "title", "N/A"),
                    )

            result.totalCount = len(feed.entries)
            logger.info(
                "rss_fetch_success",
                sourceId=sourceId,
                feedUrl=feedUrl,
                total=len(feed.entries),
                new=result.newCount,
                skipped=result.skippedCount,
            )

        except Exception as e:
            result.errorCount += 1
            result.errors.append(f"RSS 抓取失败: {e}")
            logger.error(
                "rss_fetch_error",
                sourceId=sourceId,
                feedUrl=feedUrl,
                error=str(e),
            )

        result.durationMs = int((time.time() - startTime) * 1000)
        return result

    def _parseEntry(self, sourceId: str, entry: Any, sourceConfig: Dict[str, Any]) -> RawItemData:
        """
        解析 RSS 条目为 RawItemData。

        处理 RSS 2.0 和 Atom 1.0 格式的差异：
          - title: entry.title
          - content: entry.content[0].value 或 entry.summary
          - url: entry.link
          - author: entry.author
          - publishedAt: entry.published 或 entry.updated

        Args:
            sourceId: 信源 ID
            entry: feedparser 条目对象
            sourceConfig: 信源配置

        Returns:
            RawItemData: 原始内容数据
        """
        # 标题
        title = getattr(entry, "title", "").strip()
        if title:
            title = self._cleanHtml(title)

        # 内容：优先用 content，其次 summary
        content = ""
        if hasattr(entry, "content") and entry.content:
            content = entry.content[0].get("value", "")
        elif hasattr(entry, "summary"):
            content = entry.summary
        content = self._cleanHtml(content) if content else title

        # URL
        url = getattr(entry, "link", None)

        # 作者
        author = getattr(entry, "author", None)

        # 发布时间
        publishedAt = self._parseDate(entry)

        return RawItemData(
            sourceId=sourceId,
            title=title or "(无标题)",
            content=content,
            url=url,
            author=author,
            publishedAt=publishedAt,
            meta={
                "adapter": self.adapterType,
                "feedUrl": sourceConfig.get("feedUrl"),
            },
        )

    def _parseDate(self, entry: Any) -> Optional[datetime]:
        """
        解析条目的发布时间。

        尝试多种时间字段：
          - published_parsed (feedparser 解析后的 struct_time)
          - updated_parsed
          - published (原始字符串)
          - updated (原始字符串)

        Args:
            entry: feedparser 条目对象

        Returns:
            Optional[datetime]: 发布时间，解析失败返回 None
        """
        # 优先使用 feedparser 解析后的 struct_time
        for field in ("published_parsed", "updated_parsed"):
            timeStruct = getattr(entry, field, None)
            if timeStruct:
                try:
                    return datetime(*timeStruct[:6], tzinfo=timezone.utc)
                except Exception:
                    pass

        # 回退到原始字符串解析
        for field in ("published", "updated"):
            dateStr = getattr(entry, field, None)
            if dateStr:
                try:
                    return parsedate_to_datetime(dateStr)
                except Exception:
                    pass

        return None

    def _cleanHtml(self, html: str) -> str:
        """
        清理 HTML 内容，提取纯文本。

        移除 HTML 标签、脚本、样式，保留纯文本内容。

        Args:
            html: HTML 字符串

        Returns:
            str: 纯文本内容
        """
        if not html:
            return ""

        soup = BeautifulSoup(html, "lxml")

        # 移除脚本和样式
        for tag in soup(["script", "style", "nav", "footer", "header"]):
            tag.decompose()

        # 获取纯文本
        text = soup.get_text(separator=" ", strip=True)

        # 压缩多余空白
        text = re.sub(r"\s+", " ", text).strip()

        return text
