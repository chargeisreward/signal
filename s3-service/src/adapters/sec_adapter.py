"""
S3 Service — SEC EDGAR 信源适配器

抓取 SEC EDGAR 上的上市公司公告，支持：
  - 10-Q (季度报告)
  - 10-K (年度报告)
  - 8-K (重大事件报告)

使用 SEC EDGAR REST API 获取公司提交列表。
SEC API 要求设置 User-Agent，否则会拒绝请求。
"""

import time
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any

from bs4 import BeautifulSoup

from src.adapters.base import BaseAdapter, RawItemData, AdapterResult
import structlog

logger = structlog.get_logger(__name__)


class SecAdapter(BaseAdapter):
    """
    SEC EDGAR 信源适配器。

    使用 SEC EDGAR REST API 获取公司提交列表。
    API 端点：https://data.sec.gov/submissions/CIK{cik}.json

    配置参数（source.config）：
      - tickers: 监控的股票代码列表（如 ["NVDA", "AMD"]）
      - formTypes: 监控的表格类型（如 ["10-Q", "10-K", "8-K"]）
      - maxItems: 最大抓取条数（默认 50）
    """

    adapterType = "sec"

    # SEC EDGAR API 端点
    submissionsApiUrl = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
    tickerApiUrl = "https://www.sec.gov/files/company_tickers.json"

    # 默认监控的表格类型
    defaultFormTypes = ["10-Q", "10-K", "8-K"]

    # 默认最大抓取条数
    defaultMaxItems = 50

    # SEC 要求的 User-Agent 格式
    secUserAgent = "LoopEngineering research@loopengneering.com"

    def __init__(self, **kwargs):
        """初始化 SEC 适配器，覆盖 User-Agent 为 SEC 要求的格式。"""
        kwargs["userAgent"] = self.secUserAgent
        super().__init__(**kwargs)

    async def fetch(
        self,
        sourceId: str,
        sourceConfig: Dict[str, Any],
        lastFetchedAt: Optional[datetime] = None,
    ) -> AdapterResult:
        """
        抓取 SEC EDGAR 公告。

        流程：
          1. 获取股票代码到 CIK 的映射
          2. 对每个 ticker，获取提交列表
          3. 过滤表格类型（10-Q/10-K/8-K）
          4. 过滤增量条目
          5. 转换为 RawItemData 列表

        Args:
            sourceId: 信源 ID
            sourceConfig: 信源配置，需包含 tickers
            lastFetchedAt: 上次抓取时间

        Returns:
            AdapterResult: 抓取结果
        """
        startTime = time.time()
        result = AdapterResult()

        tickers = sourceConfig.get("tickers", [])
        formTypes = sourceConfig.get("formTypes", self.defaultFormTypes)
        maxItems = sourceConfig.get("maxItems", self.defaultMaxItems)

        if not tickers:
            result.errors.append("配置缺少 tickers")
            result.errorCount = 1
            return result

        try:
            # 获取 ticker -> CIK 映射
            tickerMap = await self._getTickerMap()
            if not tickerMap:
                result.errors.append("无法获取 SEC ticker 映射")
                result.errorCount = 1
                return result

            # 对每个 ticker 抓取提交
            for ticker in tickers:
                tickerUpper = ticker.upper()
                cik = tickerMap.get(tickerUpper)
                if not cik:
                    result.errors.append(f"未找到 ticker 对应的 CIK: {tickerUpper}")
                    result.errorCount += 1
                    continue

                try:
                    filings = await self._getFilings(cik, formTypes, maxItems)

                    for filing in filings:
                        try:
                            item = self._parseFiling(sourceId, tickerUpper, cik, filing, sourceConfig)

                            # 增量抓取过滤
                            if not self._shouldFetch(item.publishedAt, lastFetchedAt):
                                result.skippedCount += 1
                                continue

                            result.items.append(item)
                            result.newCount += 1

                        except Exception as e:
                            result.errorCount += 1
                            result.errors.append(f"公告解析失败: {e}")

                except Exception as e:
                    result.errorCount += 1
                    result.errors.append(f"ticker {tickerUpper} 抓取失败: {e}")
                    logger.warning(
                        "sec_ticker_fetch_error",
                        sourceId=sourceId,
                        ticker=tickerUpper,
                        error=str(e),
                    )

            result.totalCount = len(result.items) + result.skippedCount
            logger.info(
                "sec_fetch_success",
                sourceId=sourceId,
                tickers=tickers,
                total=result.totalCount,
                new=result.newCount,
                skipped=result.skippedCount,
            )

        except Exception as e:
            result.errorCount += 1
            result.errors.append(f"SEC 抓取失败: {e}")
            logger.error(
                "sec_fetch_error",
                sourceId=sourceId,
                tickers=tickers,
                error=str(e),
            )

        result.durationMs = int((time.time() - startTime) * 1000)
        return result

    async def _getTickerMap(self) -> Dict[str, int]:
        """
        获取 SEC ticker 到 CIK 的映射表。

        SEC 提供一个 JSON 文件，包含所有上市公司的 ticker-CIK 映射。
        文件格式：{"0": {"cik_str": 789019, "ticker": "AAPL", "title": "Apple Inc."}, ...}

        Returns:
            Dict[str, int]: ticker -> CIK 映射
        """
        try:
            response = await self._fetchWithRetry(self.tickerApiUrl)
            data = response.json()

            tickerMap = {}
            for _, item in data.items():
                ticker = item.get("ticker", "").upper()
                cik = item.get("cik_str")
                if ticker and cik:
                    tickerMap[ticker] = cik

            logger.info("sec_ticker_map_loaded", count=len(tickerMap))
            return tickerMap

        except Exception as e:
            logger.error("sec_ticker_map_error", error=str(e))
            return {}

    async def _getFilings(
        self,
        cik: int,
        formTypes: List[str],
        maxItems: int,
    ) -> List[Dict[str, Any]]:
        """
        获取公司的 SEC 提交列表。

        使用 SEC EDGAR submissions API 获取公司最近的提交。
        API 返回 JSON，包含 recent filings 列表。

        Args:
            cik: 公司 CIK 编号
            formTypes: 过滤的表格类型
            maxItems: 最大返回条数

        Returns:
            List[Dict[str, Any]]: 提交列表，每个元素包含 form/date/accessionNumber/primaryDocDescription 等
        """
        url = self.submissionsApiUrl.format(cik=cik)
        response = await self._fetchWithRetry(url)
        data = response.json()

        # recent filings 在 data["filings"]["recent"] 中
        recent = data.get("filings", {}).get("recent", {})
        if not recent:
            return []

        # recent 是一个字典，包含多个并行列表
        # {"form": ["10-Q", "8-K", ...], "filingDate": ["2026-06-01", ...], ...}
        forms = recent.get("form", [])
        dates = recent.get("filingDate", [])
        accessions = recent.get("accessionNumber", [])
        primaryDocs = recent.get("primaryDocument", [])
        primaryDescriptions = recent.get("primaryDocDescription", [])
        itemsDescs = recent.get("itemNumbers", [])

        filings = []
        formTypeSet = set(formTypes)

        for i in range(len(forms)):
            if forms[i] in formTypeSet:
                accessionNoDash = accessions[i].replace("-", "") if i < len(accessions) else ""
                filing = {
                    "form": forms[i],
                    "filingDate": dates[i] if i < len(dates) else None,
                    "accessionNumber": accessions[i] if i < len(accessions) else None,
                    "accessionNoDash": accessionNoDash,
                    "primaryDocument": primaryDocs[i] if i < len(primaryDocs) else None,
                    "primaryDocDescription": primaryDescriptions[i] if i < len(primaryDescriptions) else None,
                    "itemNumbers": itemsDescs[i] if i < len(itemsDescs) else None,
                    "cik": cik,
                }
                filings.append(filing)
                if len(filings) >= maxItems:
                    break

        return filings

    def _parseFiling(
        self,
        sourceId: str,
        ticker: str,
        cik: int,
        filing: Dict[str, Any],
        sourceConfig: Dict[str, Any],
    ) -> RawItemData:
        """
        解析 SEC 提交为 RawItemData。

        Args:
            sourceId: 信源 ID
            ticker: 股票代码
            cik: 公司 CIK
            filing: 提交信息字典
            sourceConfig: 信源配置

        Returns:
            RawItemData: 原始内容数据
        """
        form = filing.get("form", "")
        filingDate = filing.get("filingDate")
        accessionNumber = filing.get("accessionNumber", "")
        primaryDoc = filing.get("primaryDocument", "")
        primaryDesc = filing.get("primaryDocDescription", "")
        itemNumbers = filing.get("itemNumbers", "")

        # 构建标题
        titleParts = [f"[{form}]", ticker]
        if primaryDesc:
            titleParts.append(primaryDesc)
        if itemNumbers:
            titleParts.append(f"Items: {itemNumbers}")
        title = " ".join(titleParts)

        # 构建内容
        contentParts = [
            f"SEC Filing: {form}",
            f"Company: {ticker} (CIK: {cik})",
            f"Date: {filingDate}",
            f"Accession: {accessionNumber}",
        ]
        if primaryDesc:
            contentParts.append(f"Document: {primaryDesc}")
        if itemNumbers:
            contentParts.append(f"Items: {itemNumbers}")
        content = "\n".join(contentParts)

        # 构建 URL（SEC EDGAR 查看 URL）
        accessionNoDash = filing.get("accessionNoDash", accessionNumber.replace("-", ""))
        url = f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}&type={form}&dateb=&owner=include&count=10"

        # 解析日期
        publishedAt = None
        if filingDate:
            try:
                publishedAt = datetime.strptime(filingDate, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            except Exception:
                pass

        return RawItemData(
            sourceId=sourceId,
            title=title,
            content=content,
            url=url,
            author=ticker,
            publishedAt=publishedAt,
            meta={
                "adapter": self.adapterType,
                "form": form,
                "ticker": ticker,
                "cik": cik,
                "accessionNumber": accessionNumber,
                "primaryDocument": primaryDoc,
                "primaryDocDescription": primaryDesc,
                "itemNumbers": itemNumbers,
            },
        )
