"""
S3 Service — 信源适配器基类

定义所有适配器的统一接口和通用功能：
  - fetch(): 抓取信源数据，返回 RawItemData 列表
  - 重试机制（tenacity）
  - 速率限制
  - 增量抓取（基于 lastFetchedAt）
  - 内容哈希计算（去重）

适配器不直接写数据库，只返回数据。由 Ingest Worker 负责持久化。
"""

import hashlib
import time
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any
from dataclasses import dataclass, field
from abc import ABC, abstractmethod

import httpx
from tenacity import (
    retry,
    stop_after_attempt,
    wait_exponential,
    retry_if_exception_type,
    before_sleep_log,
)
import structlog

logger = structlog.get_logger(__name__)


# =============================================================================
# 数据模型
# =============================================================================
@dataclass
class RawItemData:
    """
    适配器返回的原始内容数据。

    与 RawItem ORM 模型对应，但不包含 rawItemId（由数据库生成）。
    hash 字段用于去重，相同 hash 的内容不会重复处理。
    """

    sourceId: str
    title: str
    content: str
    url: Optional[str] = None
    author: Optional[str] = None
    publishedAt: Optional[datetime] = None
    fetchedAt: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    hash: Optional[str] = None
    meta: Optional[Dict[str, Any]] = None

    def __post_init__(self):
        """计算内容哈希（如果未提供）。"""
        if self.hash is None:
            self.hash = self._computeHash()

    def _computeHash(self) -> str:
        """
        计算内容哈希（SHA-256）。

        基于 sourceId + url + title + content 计算，
        相同内容不会重复入库。

        Returns:
            str: SHA-256 哈希值（十六进制）
        """
        hashSource = f"{self.sourceId}|{self.url or ''}|{self.title or ''}|{self.content[:500]}"
        return hashlib.sha256(hashSource.encode("utf-8")).hexdigest()


@dataclass
class AdapterResult:
    """
    适配器抓取结果。

    包含抓取的原始内容列表和抓取统计信息。
    """

    items: List[RawItemData] = field(default_factory=list)
    totalCount: int = 0
    newCount: int = 0           # 新增数量（hash 不重复）
    skippedCount: int = 0       # 跳过数量（hash 重复或增量过滤）
    errorCount: int = 0         # 错误数量
    errors: List[str] = field(default_factory=list)
    fetchedAt: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    durationMs: int = 0         # 抓取耗时（毫秒）


# =============================================================================
# 适配器基类
# =============================================================================
class BaseAdapter(ABC):
    """
    信源适配器基类。

    所有适配器继承此类，实现 fetch() 方法。
    基类提供：
      - HTTP 客户端管理
      - 重试机制（tenacity）
      - 速率限制
      - 增量抓取支持
    """

    # 适配器类型标识，子类必须指定
    adapterType: str = "base"

    # 默认 HTTP 超时（秒）
    defaultTimeout: int = 30

    # 默认 User-Agent
    defaultUserAgent: str = (
        "LoopEngineering-S3/0.1 (AI Industry Signal Scoring System; "
        "+https://github.com/loopengneering)"
    )

    def __init__(
        self,
        *,
        timeout: Optional[int] = None,
        userAgent: Optional[str] = None,
        rateLimitPerSecond: float = 1.0,
    ):
        """
        初始化适配器。

        Args:
            timeout: HTTP 请求超时（秒）
            userAgent: User-Agent 字符串
            rateLimitPerSecond: 每秒最大请求数（速率限制）
        """
        self.timeout = timeout or self.defaultTimeout
        self.userAgent = userAgent or self.defaultUserAgent
        self.rateLimitPerSecond = rateLimitPerSecond
        self._lastRequestTime: float = 0.0

    # -------------------------------------------------------------------------
    # HTTP 客户端
    # -------------------------------------------------------------------------
    def _createClient(self) -> httpx.AsyncClient:
        """
        创建 HTTP 客户端。

        Returns:
            httpx.AsyncClient: 异步 HTTP 客户端
        """
        return httpx.AsyncClient(
            timeout=httpx.Timeout(self.timeout),
            headers={
                "User-Agent": self.userAgent,
                "Accept": "application/json, application/xml, text/html, */*",
            },
            follow_redirects=True,
        )

    async def _fetchWithRetry(
        self,
        url: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> httpx.Response:
        """
        带重试机制的 HTTP 请求。

        使用 tenacity 实现指数退避重试：
          - 最多重试 3 次
          - 初始等待 1 秒，指数增长，最大 10 秒
          - 仅对网络错误和 5xx 错误重试

        Args:
            url: 请求 URL
            params: 查询参数
            headers: 额外请求头

        Returns:
            httpx.Response: HTTP 响应

        Raises:
            httpx.HTTPError: 重试耗尽后仍失败
        """
        # 速率限制
        self._enforceRateLimit()

        @retry(
            stop=stop_after_attempt(3),
            wait=wait_exponential(multiplier=1, min=1, max=10),
            retry=retry_if_exception_type((httpx.ConnectError, httpx.ReadTimeout, httpx.ReadError)),
            before_sleep=before_sleep_log(logger, "WARNING"),
            reraise=True,
        )
        async def _doFetch():
            async with self._createClient() as client:
                response = await client.get(url, params=params, headers=headers)
                response.raise_for_status()
                return response

        return await _doFetch()

    def _enforceRateLimit(self):
        """
        执行速率限制。

        根据 rateLimitPerSecond 计算最小间隔时间，
        如果距离上次请求时间不足，则等待。
        """
        minInterval = 1.0 / self.rateLimitPerSecond
        elapsed = time.time() - self._lastRequestTime
        if elapsed < minInterval:
            sleepTime = minInterval - elapsed
            time.sleep(sleepTime)
        self._lastRequestTime = time.time()

    # -------------------------------------------------------------------------
    # 增量抓取
    # -------------------------------------------------------------------------
    def _shouldFetch(
        self,
        publishedAt: Optional[datetime],
        lastFetchedAt: Optional[datetime],
    ) -> bool:
        """
        判断是否需要抓取该条目（增量抓取过滤）。

        如果条目发布时间早于上次抓取时间，则跳过。
        如果没有 lastFetchedAt，则全部抓取。

        Args:
            publishedAt: 条目发布时间
            lastFetchedAt: 上次抓取时间

        Returns:
            bool: True 表示需要抓取
        """
        if lastFetchedAt is None:
            return True
        if publishedAt is None:
            return True
        # 注意：时区比较需要统一
        if publishedAt.tzinfo is None:
            publishedAt = publishedAt.replace(tzinfo=timezone.utc)
        if lastFetchedAt.tzinfo is None:
            lastFetchedAt = lastFetchedAt.replace(tzinfo=timezone.utc)
        return publishedAt > lastFetchedAt

    # -------------------------------------------------------------------------
    # 抽象方法
    # -------------------------------------------------------------------------
    @abstractmethod
    async def fetch(
        self,
        sourceId: str,
        sourceConfig: Dict[str, Any],
        lastFetchedAt: Optional[datetime] = None,
    ) -> AdapterResult:
        """
        抓取信源数据。

        子类必须实现此方法，从信源获取数据并转换为 RawItemData 列表。

        Args:
            sourceId: 信源 ID
            sourceConfig: 信源配置（Source.config JSONB 字段）
            lastFetchedAt: 上次抓取时间（用于增量抓取）

        Returns:
            AdapterResult: 抓取结果
        """
        raise NotImplementedError


# =============================================================================
# 适配器工厂
# =============================================================================
# 适配器类型到类的映射
_ADAPTER_REGISTRY: Dict[str, type[BaseAdapter]] = {}


def registerAdapter(adapterType: str, adapterClass: type[BaseAdapter]):
    """
    注册适配器类型。

    Args:
        adapterType: 适配器类型标识（如 "rss", "arxiv", "sec", "social"）
        adapterClass: 适配器类
    """
    _ADAPTER_REGISTRY[adapterType] = adapterClass
    logger.info("adapter_registered", adapterType=adapterType, className=adapterClass.__name__)


def getAdapter(
    adapterType: str,
    **kwargs: Any,
) -> BaseAdapter:
    """
    获取适配器实例。

    根据适配器类型从注册表获取对应的适配器类并实例化。

    Args:
        adapterType: 适配器类型标识
        **kwargs: 适配器构造参数

    Returns:
        BaseAdapter: 适配器实例

    Raises:
        ValueError: 未知的适配器类型
    """
    # 延迟导入，避免循环依赖
    from src.adapters.rss_adapter import RssAdapter
    from src.adapters.arxiv_adapter import ArxivAdapter
    from src.adapters.sec_adapter import SecAdapter
    from src.adapters.social_adapter import SocialAdapter
    from src.adapters.web_adapter import WebAdapter

    # 确保所有适配器已注册
    if not _ADAPTER_REGISTRY:
        registerAdapter("rss", RssAdapter)
        registerAdapter("arxiv", ArxivAdapter)
        registerAdapter("sec", SecAdapter)
        registerAdapter("social", SocialAdapter)
        registerAdapter("web", WebAdapter)  # web 类型用独立的 WebAdapter

    adapterClass = _ADAPTER_REGISTRY.get(adapterType)
    if adapterClass is None:
        raise ValueError(f"未知的适配器类型: {adapterType}，已注册: {list(_ADAPTER_REGISTRY.keys())}")

    return adapterClass(**kwargs)
