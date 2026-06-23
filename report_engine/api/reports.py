"""
Layer 4 报告引擎 — 报告检索 API。

职责：
  - 提供统一的报告检索接口（封装 SearchEngine + Archive）
  - 支持多种检索方式：全文检索/按类型/按日期/按事件/按公司
  - 支持检索结果分页
  - 支持检索结果排序（相关度/时间/评分）
  - 支持检索建议（关键词补全）

使用示例：
    from report_engine.api.reports import ReportApi

    api = ReportApi(dbPath)
    response = api.searchReports("HBM 量产", reportType="daily", limit=10)
    report = api.getReport("rpt_001")
"""

import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import structlog

from report_engine.archive import getReport, listReports
from report_engine.db import DEFAULT_DB_PATH, initDb
from report_engine.search_engine import SearchEngine, SearchResponse

logger = structlog.get_logger(__name__)


# =============================================================================
# 数据类
# =============================================================================
@dataclass
class ReportSummary:
    """报告摘要（列表项）。"""

    reportId: str
    reportType: str
    title: str
    generatedAt: str
    overallScore: float
    overallConfidence: float
    status: str
    snippet: str = ""


# =============================================================================
# 报告检索 API
# =============================================================================
class ReportApi:
    """报告检索 API。"""

    def __init__(self, dbPath: Optional[str] = None):
        """
        初始化报告 API。

        Args:
            dbPath: 数据库路径（默认使用 DEFAULT_DB_PATH）
        """
        self.dbPath = dbPath or DEFAULT_DB_PATH
        initDb(self.dbPath)
        self.searchEngine = SearchEngine(self.dbPath)
        logger.info("report_api_init", dbPath=self.dbPath)

    # =========================================================================
    # 检索接口
    # =========================================================================
    def searchReports(
        self,
        query: str = "",
        reportType: Optional[str] = None,
        startDate: Optional[str] = None,
        endDate: Optional[str] = None,
        triggerEventId: Optional[str] = None,
        companies: Optional[List[str]] = None,
        topics: Optional[List[str]] = None,
        sortBy: str = "relevance",
        limit: int = 20,
        offset: int = 0,
    ) -> Dict[str, Any]:
        """
        检索报告（统一接口）。

        Args:
            query: 检索关键词（空字符串表示仅结构化过滤）
            reportType: 报告类型过滤
            startDate: 起始日期
            endDate: 结束日期
            triggerEventId: 触发事件 ID
            companies: 公司列表
            topics: 主题列表
            sortBy: 排序方式（relevance/date/score）
            limit: 返回数量上限
            offset: 偏移量

        Returns:
            Dict: 检索响应（含 results/total/searchMode/tookMs）
        """
        response = self.searchEngine.search(
            query=query,
            reportType=reportType,
            startDate=startDate,
            endDate=endDate,
            triggerEventId=triggerEventId,
            companies=companies,
            topics=topics,
            limit=limit,
            offset=offset,
        )

        # 排序
        results = response.results
        if sortBy == "date":
            results.sort(key=lambda x: x.generatedAt, reverse=True)
        elif sortBy == "score":
            results.sort(key=lambda x: x.score, reverse=True)
        # relevance 已由搜索引擎排序

        return {
            "query": response.query,
            "total": response.total,
            "searchMode": response.searchMode,
            "tookMs": response.tookMs,
            "results": [r.__dict__ for r in results],
        }

    def getReport(self, reportId: str) -> Optional[Dict[str, Any]]:
        """
        获取报告详情。

        Args:
            reportId: 报告 ID

        Returns:
            Dict: 报告详情（不存在返回 None）
        """
        return getReport(reportId, self.dbPath)

    def listReports(
        self,
        reportType: Optional[str] = None,
        limit: int = 20,
        offset: int = 0,
    ) -> List[ReportSummary]:
        """
        列出报告（分页）。

        Args:
            reportType: 报告类型过滤（None 表示全部）
            limit: 返回数量上限
            offset: 偏移量

        Returns:
            List[ReportSummary]: 报告摘要列表
        """
        reports = listReports(
            reportType=reportType,
            limit=limit,
            offset=offset,
            dbPath=self.dbPath,
        )

        summaries: List[ReportSummary] = []
        for r in reports:
            markdown = r.get("markdown", "")
            summaries.append(ReportSummary(
                reportId=r["reportId"],
                reportType=r["reportType"],
                title=r["title"],
                generatedAt=r["generatedAt"],
                overallScore=r.get("overallScore", 0),
                overallConfidence=r.get("overallConfidence", 0),
                status=r.get("status", "published"),
                snippet=markdown[:128] if markdown else "",
            ))

        return summaries

    def searchByCompany(self, company: str, limit: int = 20) -> Dict[str, Any]:
        """
        按公司检索报告。

        Args:
            company: 公司名称或股票代码
            limit: 返回数量上限

        Returns:
            Dict: 检索响应
        """
        return self.searchReports(query=company, companies=[company], limit=limit)

    def searchByEvent(self, triggerEventId: str, limit: int = 20) -> Dict[str, Any]:
        """
        按触发事件检索报告。

        Args:
            triggerEventId: 触发事件 ID
            limit: 返回数量上限

        Returns:
            Dict: 检索响应
        """
        return self.searchReports(triggerEventId=triggerEventId, limit=limit)

    def searchByDateRange(
        self, startDate: str, endDate: str, limit: int = 20
    ) -> Dict[str, Any]:
        """
        按日期范围检索报告。

        Args:
            startDate: 起始日期
            endDate: 结束日期
            limit: 返回数量上限

        Returns:
            Dict: 检索响应
        """
        return self.searchReports(startDate=startDate, endDate=endDate, limit=limit)

    # =========================================================================
    # 检索建议
    # =========================================================================
    def getSuggestions(self, prefix: str, limit: int = 10) -> List[str]:
        """
        获取检索建议（关键词补全）。

        Args:
            prefix: 前缀
            limit: 返回数量上限

        Returns:
            List[str]: 建议关键词列表
        """
        if not prefix or len(prefix) < 2:
            return []

        # 从报告标题中提取匹配的关键词
        with self.searchEngine._getDb() as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT title FROM reports
                WHERE title LIKE ?
                LIMIT ?
                """,
                (f"%{prefix}%", limit * 2),
            ).fetchall()

        suggestions: List[str] = []
        seen = set()
        for row in rows:
            title = row["title"]
            # 提取含前缀的词
            words = title.split()
            for word in words:
                if prefix.lower() in word.lower() and word not in seen:
                    suggestions.append(word)
                    seen.add(word)
                    if len(suggestions) >= limit:
                        break
            if len(suggestions) >= limit:
                break

        return suggestions

    # =========================================================================
    # 统计
    # =========================================================================
    def getStats(self) -> Dict[str, Any]:
        """
        获取报告统计信息。

        Returns:
            Dict: 统计数据
        """
        searchStats = self.searchEngine.getSearchStats()

        # 报告总数
        with self.searchEngine._getDb() as conn:
            totalReports = conn.execute("SELECT COUNT(*) as cnt FROM reports").fetchone()["cnt"]

            # 按类型统计
            typeRows = conn.execute(
                """
                SELECT reportType, COUNT(*) as cnt,
                       AVG(overallScore) as avgScore,
                       MAX(generatedAt) as latestAt
                FROM reports
                GROUP BY reportType
                """
            ).fetchall()
            byType = {
                row["reportType"]: {
                    "count": row["cnt"],
                    "avgScore": round(row["avgScore"], 2) if row["avgScore"] else 0,
                    "latestAt": row["latestAt"],
                }
                for row in typeRows
            }

            # 最近 7 天报告数
            from datetime import datetime, timedelta, timezone
            sevenDaysAgo = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
            recentCount = conn.execute(
                "SELECT COUNT(*) as cnt FROM reports WHERE generatedAt >= ?",
                (sevenDaysAgo,),
            ).fetchone()["cnt"]

        return {
            "totalReports": totalReports,
            "recentReports7d": recentCount,
            "byType": byType,
            "searchEngine": searchStats,
        }
