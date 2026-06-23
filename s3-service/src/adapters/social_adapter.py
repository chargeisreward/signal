"""
S3 Service — 社交平台信源适配器

抓取社交媒体平台的讨论内容，支持：
  - Reddit (r/MachineLearning, r/Semiconductors 等)
  - Hacker News (Y Combinator)
  - X/Twitter (KOL 推文，需 API Key)

Reddit 和 Hacker News 使用 RSS 接口（免费），
X/Twitter 使用 API v2（需付费 API Key，默认禁用）。
"""

import time
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any
from email.utils import parsedate_to_datetime

import feedparser

from src.adapters.base import BaseAdapter, RawItemData, AdapterResult
import structlog

logger = structlog.get_logger(__name__)


class SocialAdapter(BaseAdapter):
    """
    社交平台信源适配器。

    根据 source.config 中的 platform 字段选择抓取策略：
      - reddit: 使用 Reddit RSS 接口
      - hackernews: 使用 HN RSS 接口
      - twitter: 使用 X API v2（需 API Key，默认禁用）

    配置参数（source.config）：
      - platform: 平台标识 (reddit/hackernews/twitter)
      - feedUrl: RSS 订阅地址（reddit/hackernews）
      - subreddit: Reddit 子版块（reddit）
      - minScore: 最低分数阈值（reddit/hackernews，过滤低质量内容）
      - minPoints: 最低点赞数（hackernews）
      - kols: X KOL 列表（twitter）
      - apiRequired: 是否需要 API Key（twitter）
    """

    adapterType = "social"

    # Reddit RSS 基础 URL
    redditRssBaseUrl = "https://www.reddit.com/r/{subreddit}/.rss"

    # Hacker News RSS URL
    hackernewsRssUrl = "https://news.ycombinator.com/rss"

    # 默认最低分数阈值
    defaultMinScore = 0

    async def fetch(
        self,
        sourceId: str,
        sourceConfig: Dict[str, Any],
        lastFetchedAt: Optional[datetime] = None,
    ) -> AdapterResult:
        """
        抓取社交平台内容。

        根据 platform 字段分发到对应的抓取方法。

        Args:
            sourceId: 信源 ID
            sourceConfig: 信源配置，需包含 platform
            lastFetchedAt: 上次抓取时间

        Returns:
            AdapterResult: 抓取结果
        """
        platform = sourceConfig.get("platform", "").lower()

        if platform == "reddit":
            return await self._fetchReddit(sourceId, sourceConfig, lastFetchedAt)
        elif platform == "hackernews":
            return await self._fetchHackerNews(sourceId, sourceConfig, lastFetchedAt)
        elif platform == "twitter":
            return await self._fetchTwitter(sourceId, sourceConfig, lastFetchedAt)
        else:
            result = AdapterResult()
            result.errors.append(f"未知的社交平台: {platform}")
            result.errorCount = 1
            return result

    # =========================================================================
    # Reddit
    # =========================================================================
    async def _fetchReddit(
        self,
        sourceId: str,
        sourceConfig: Dict[str, Any],
        lastFetchedAt: Optional[datetime],
    ) -> AdapterResult:
        """
        抓取 Reddit 子版块 RSS。

        Reddit 提供每个子版块的 RSS 接口：
        https://www.reddit.com/r/{subreddit}/.rss

        Args:
            sourceId: 信源 ID
            sourceConfig: 信源配置
            lastFetchedAt: 上次抓取时间

        Returns:
            AdapterResult: 抓取结果
        """
        startTime = time.time()
        result = AdapterResult()

        subreddit = sourceConfig.get("subreddit")
        feedUrl = sourceConfig.get("feedUrl") or (
            self.redditRssBaseUrl.format(subreddit=subreddit) if subreddit else None
        )
        minScore = sourceConfig.get("minScore", self.defaultMinScore)
        maxItems = sourceConfig.get("maxItems", 50)

        if not feedUrl:
            result.errors.append("Reddit 配置缺少 subreddit 或 feedUrl")
            result.errorCount = 1
            return result

        try:
            response = await self._fetchWithRetry(feedUrl)
            feed = feedparser.parse(response.text)

            if feed.bozo and not feed.entries:
                result.errors.append(f"Reddit RSS 解析错误: {feed.bozo_exception}")
                result.errorCount = 1
                return result

            for entry in feed.entries[:maxItems]:
                try:
                    item = self._parseRedditEntry(sourceId, entry, sourceConfig)

                    # 增量抓取过滤
                    if not self._shouldFetch(item.publishedAt, lastFetchedAt):
                        result.skippedCount += 1
                        continue

                    # 分数过滤（Reddit RSS 不直接提供 score，跳过此过滤）
                    result.items.append(item)
                    result.newCount += 1

                except Exception as e:
                    result.errorCount += 1
                    result.errors.append(f"Reddit 条目解析失败: {e}")

            result.totalCount = len(feed.entries)
            logger.info(
                "reddit_fetch_success",
                sourceId=sourceId,
                subreddit=subreddit,
                total=len(feed.entries),
                new=result.newCount,
            )

        except Exception as e:
            result.errorCount += 1
            result.errors.append(f"Reddit 抓取失败: {e}")
            logger.error("reddit_fetch_error", sourceId=sourceId, subreddit=subreddit, error=str(e))

        result.durationMs = int((time.time() - startTime) * 1000)
        return result

    def _parseRedditEntry(
        self,
        sourceId: str,
        entry: Any,
        sourceConfig: Dict[str, Any],
    ) -> RawItemData:
        """
        解析 Reddit RSS 条目为 RawItemData。

        Reddit RSS 条目包含：
          - title: 帖子标题
          - link: 帖子 URL
          - author: 发帖人
          - published: 发布时间
          - content: 帖子内容（HTML）

        Args:
            sourceId: 信源 ID
            entry: feedparser 条目对象
            sourceConfig: 信源配置

        Returns:
            RawItemData: 原始内容数据
        """
        title = getattr(entry, "title", "").strip()

        # 内容：优先 summary
        content = getattr(entry, "summary", "").strip()
        if not content:
            content = title

        url = getattr(entry, "link", None)
        author = getattr(entry, "author", None)
        publishedAt = self._parseDate(entry)

        subreddit = sourceConfig.get("subreddit", "")

        return RawItemData(
            sourceId=sourceId,
            title=title or "(无标题)",
            content=content,
            url=url,
            author=author,
            publishedAt=publishedAt,
            meta={
                "adapter": self.adapterType,
                "platform": "reddit",
                "subreddit": subreddit,
            },
        )

    # =========================================================================
    # Hacker News
    # =========================================================================
    async def _fetchHackerNews(
        self,
        sourceId: str,
        sourceConfig: Dict[str, Any],
        lastFetchedAt: Optional[datetime],
    ) -> AdapterResult:
        """
        抓取 Hacker News RSS。

        HN 提供 RSS 接口：https://news.ycombinator.com/rss
        包含首页热门帖子。

        Args:
            sourceId: 信源 ID
            sourceConfig: 信源配置
            lastFetchedAt: 上次抓取时间

        Returns:
            AdapterResult: 抓取结果
        """
        startTime = time.time()
        result = AdapterResult()

        feedUrl = sourceConfig.get("feedUrl", self.hackernewsRssUrl)
        minPoints = sourceConfig.get("minPoints", 100)
        maxItems = sourceConfig.get("maxItems", 30)

        try:
            response = await self._fetchWithRetry(feedUrl)
            feed = feedparser.parse(response.text)

            if feed.bozo and not feed.entries:
                result.errors.append(f"HN RSS 解析错误: {feed.bozo_exception}")
                result.errorCount = 1
                return result

            for entry in feed.entries[:maxItems]:
                try:
                    item = self._parseHnEntry(sourceId, entry, sourceConfig)

                    # 增量抓取过滤
                    if not self._shouldFetch(item.publishedAt, lastFetchedAt):
                        result.skippedCount += 1
                        continue

                    result.items.append(item)
                    result.newCount += 1

                except Exception as e:
                    result.errorCount += 1
                    result.errors.append(f"HN 条目解析失败: {e}")

            result.totalCount = len(feed.entries)
            logger.info(
                "hackernews_fetch_success",
                sourceId=sourceId,
                total=len(feed.entries),
                new=result.newCount,
            )

        except Exception as e:
            result.errorCount += 1
            result.errors.append(f"HN 抓取失败: {e}")
            logger.error("hackernews_fetch_error", sourceId=sourceId, error=str(e))

        result.durationMs = int((time.time() - startTime) * 1000)
        return result

    def _parseHnEntry(
        self,
        sourceId: str,
        entry: Any,
        sourceConfig: Dict[str, Any],
    ) -> RawItemData:
        """
        解析 Hacker News RSS 条目为 RawItemData。

        HN RSS 条目包含：
          - title: 帖子标题
          - link: 帖子外部链接
          - comments: 评论页面 URL
          - published: 发布时间

        Args:
            sourceId: 信源 ID
            entry: feedparser 条目对象
            sourceConfig: 信源配置

        Returns:
            RawItemData: 原始内容数据
        """
        title = getattr(entry, "title", "").strip()
        url = getattr(entry, "link", None)

        # HN 评论链接
        commentsUrl = None
        if hasattr(entry, "comments"):
            commentsUrl = entry.comments

        # 内容：HN RSS 通常没有 summary，用标题
        content = title
        if hasattr(entry, "summary"):
            content = entry.summary or title

        publishedAt = self._parseDate(entry)

        return RawItemData(
            sourceId=sourceId,
            title=title or "(无标题)",
            content=content,
            url=url or commentsUrl,
            author=None,
            publishedAt=publishedAt,
            meta={
                "adapter": self.adapterType,
                "platform": "hackernews",
                "commentsUrl": commentsUrl,
            },
        )

    # =========================================================================
    # X/Twitter
    # =========================================================================
    async def _fetchTwitter(
        self,
        sourceId: str,
        sourceConfig: Dict[str, Any],
        lastFetchedAt: Optional[datetime],
    ) -> AdapterResult:
        """
        抓取 X/Twitter KOL 推文。

        使用 X API v2，需要 API Key。
        如果未配置 API Key，返回空结果。

        Args:
            sourceId: 信源 ID
            sourceConfig: 信源配置
            lastFetchedAt: 上次抓取时间

        Returns:
            AdapterResult: 抓取结果
        """
        startTime = time.time()
        result = AdapterResult()

        apiRequired = sourceConfig.get("apiRequired", True)
        if apiRequired:
            result.errors.append(
                "X/Twitter 适配器需要 API Key，当前未配置。"
                "请配置 X_API_KEY 环境变量或设置 apiRequired=false 跳过。"
            )
            result.errorCount = 1
            logger.warning(
                "twitter_skipped_no_api_key",
                sourceId=sourceId,
                kols=sourceConfig.get("kols", []),
            )
            result.durationMs = int((time.time() - startTime) * 1000)
            return result

        # TODO: 实现 X API v2 调用
        # 需要 X_API_BEARER_TOKEN 环境变量
        # API 端点: https://api.twitter.com/2/users/{user_id}/tweets
        result.errors.append("X/Twitter 适配器尚未实现 API v2 调用")
        result.errorCount = 1
        result.durationMs = int((time.time() - startTime) * 1000)
        return result

    # =========================================================================
    # 通用工具方法
    # =========================================================================
    def _parseDate(self, entry: Any) -> Optional[datetime]:
        """
        解析条目的发布时间。

        支持 RSS 2.0 和 Atom 1.0 时间格式。

        Args:
            entry: feedparser 条目对象

        Returns:
            Optional[datetime]: 发布时间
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
