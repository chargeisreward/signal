"""
S3 Service — Web 信源适配器

抓取非 RSS 的网页内容，用 CSS 选择器提取新闻列表项。

适用于：
  - 没有 RSS feed 的公司 IR 页面
  - 政府网站新闻列表
  - 产业机构新闻页面

配置参数（source.config）：
  - scrapeUrl: 要抓取的页面 URL（必填）
  - selector: CSS 选择器，定位新闻列表项（必填）
  - titleSelector: 标题 CSS 选择器（默认 "a"）
  - linkSelector: 链接 CSS 选择器（默认 "a"）
  - dateSelector: 日期 CSS 选择器（可选）
  - baseUrl: 相对链接的基础 URL（可选）
  - maxItems: 最大抓取条数（默认 50）

使用 BeautifulSoup 解析 HTML，httpx 获取内容。
支持增量抓取（基于 lastFetchedAt）和内容去重（基于 hash）。
"""

import time
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from src.adapters.base import BaseAdapter, RawItemData, AdapterResult
import structlog

logger = structlog.get_logger(__name__)


class WebAdapter(BaseAdapter):
    """
    Web 网页信源适配器。

    适用于所有不提供 RSS 但有新闻列表页的信源。
    通过 CSS 选择器定位列表项，提取标题、链接、日期。
    """

    adapterType = "web"

    # 默认最大抓取条数
    defaultMaxItems = 50

    async def fetch(
        self,
        sourceId: str,
        sourceConfig: Dict[str, Any],
        lastFetchedAt: Optional[datetime] = None,
    ) -> AdapterResult:
        """
        抓取网页内容。

        流程：
          1. 获取 HTML 内容
          2. 用 BeautifulSoup 解析
          3. 按 selector 定位列表项
          4. 提取标题/链接/日期
          5. 过滤增量条目（publishedAt > lastFetchedAt）
          6. 转换为 RawItemData 列表

        Args:
            sourceId: 信源 ID
            sourceConfig: 信源配置，需包含 scrapeUrl 和 selector
            lastFetchedAt: 上次抓取时间

        Returns:
            AdapterResult: 抓取结果
        """
        startTime = time.time()
        result = AdapterResult()

        scrapeUrl = sourceConfig.get("scrapeUrl")
        if not scrapeUrl:
            result.errors.append("配置缺少 scrapeUrl")
            result.errorCount = 1
            return result

        selector = sourceConfig.get("selector")
        if not selector:
            result.errors.append("配置缺少 selector")
            result.errorCount = 1
            return result

        titleSelector = sourceConfig.get("titleSelector", "a")
        linkSelector = sourceConfig.get("linkSelector", "a")
        dateSelector = sourceConfig.get("dateSelector")
        baseUrl = sourceConfig.get("baseUrl", "")
        maxItems = sourceConfig.get("maxItems", self.defaultMaxItems)

        try:
            # 获取 HTML 内容
            response = await self._fetchWithRetry(scrapeUrl)
            htmlContent = response.text

            # 解析 HTML
            soup = BeautifulSoup(htmlContent, "html.parser")

            # 定位新闻列表项
            items = soup.select(selector)
            result.totalCount = len(items)

            if not items:
                logger.warning("web_adapter_no_items", sourceId=sourceId, selector=selector)
                result.errors.append(f"选择器 '{selector}' 未匹配到任何元素")
                result.errorCount = 1
                result.durationMs = int((time.time() - startTime) * 1000)
                return result

            for item in items[:maxItems]:
                try:
                    # 提取标题
                    titleEl = item.select_one(titleSelector)
                    title = titleEl.get_text(strip=True) if titleEl else ""

                    # 提取链接
                    linkEl = item.select_one(linkSelector)
                    link = ""
                    if linkEl and linkEl.has_attr("href"):
                        link = linkEl["href"]
                        if baseUrl and not link.startswith("http"):
                            link = urljoin(baseUrl, link)

                    # 提取日期（可选）
                    publishedAt = None
                    if dateSelector:
                        dateEl = item.select_one(dateSelector)
                        if dateEl:
                            dateStr = dateEl.get_text(strip=True)
                            publishedAt = self._parseDate(dateStr)

                    # 提取内容（列表项的完整文本）
                    content = item.get_text(separator=" ", strip=True)

                    if not title and not content:
                        continue

                    # 增量过滤
                    if not self._shouldFetch(publishedAt, lastFetchedAt):
                        result.skippedCount += 1
                        continue

                    rawItem = RawItemData(
                        sourceId=sourceId,
                        title=title or content[:80],
                        content=content,
                        url=link or scrapeUrl,
                        author=None,
                        publishedAt=publishedAt,
                        fetchedAt=datetime.now(timezone.utc),
                        meta={"adapter": "web", "scrapeUrl": scrapeUrl},
                    )
                    result.items.append(rawItem)
                    result.newCount += 1

                except Exception as e:
                    logger.error("web_adapter_item_failed", sourceId=sourceId, error=str(e))
                    result.errorCount += 1
                    result.errors.append(str(e))

            logger.info(
                "web_adapter_fetched",
                sourceId=sourceId,
                total=result.totalCount,
                new=result.newCount,
                skipped=result.skippedCount,
                errors=result.errorCount,
            )

        except Exception as e:
            logger.error("web_adapter_fetch_failed", sourceId=sourceId, error=str(e))
            result.errors.append(f"抓取失败: {e}")
            result.errorCount += 1

        result.durationMs = int((time.time() - startTime) * 1000)
        return result

    def _parseDate(self, dateStr: str) -> Optional[datetime]:
        """
        尝试解析日期字符串。

        支持常见格式：
          - 2026-06-22
          - 2026/06/22
          - 2026.06.22
          - June 22, 2026
          - 2026年6月22日

        Args:
            dateStr: 日期字符串

        Returns:
            Optional[datetime]: 解析后的 datetime，失败返回 None
        """
        import re

        # 尝试 ISO 格式 2026-06-22
        m = re.search(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", dateStr)
        if m:
            try:
                return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), tzinfo=timezone.utc)
            except ValueError:
                pass

        # 尝试中文格式 2026年6月22日
        m = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", dateStr)
        if m:
            try:
                return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), tzinfo=timezone.utc)
            except ValueError:
                pass

        # 尝试英文格式 June 22, 2026
        try:
            from dateutil import parser as dateParser
            return dateParser.parse(dateStr).replace(tzinfo=timezone.utc)
        except Exception:
            pass

        return None
