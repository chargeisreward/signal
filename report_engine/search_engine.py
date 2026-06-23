"""
Layer 4 报告引擎 — 全文检索引擎。

职责：
  - 为报告建立全文检索索引（SQLite FTS5）
  - 支持关键词检索（布尔查询、短语查询）
  - 支持多维度过滤（reportType/日期范围/事件 ID/公司/主题）
  - 支持相关度排序（BM25 评分）
  - 预留语义检索接口（embedding-based，当前使用关键词匹配）

检索方式：
  1. 全文检索：MATCH 查询（FTS5）
  2. 结构化过滤：WHERE 子句
  3. 混合检索：全文 + 过滤

FTS5 不可用时回退到 LIKE 查询（功能降级，无 BM25 排序）。

使用示例：
    from report_engine.search_engine import SearchEngine

    engine = SearchEngine(dbPath)
    engine.indexReport(reportId, title, markdown)

    results = engine.search("HBM 量产", reportType="daily", limit=10)
"""

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import structlog

from report_engine.db import DEFAULT_DB_PATH, initDb

logger = structlog.get_logger(__name__)


# =============================================================================
# 数据类
# =============================================================================
@dataclass
class SearchResult:
    """检索结果项。"""

    reportId: str
    title: str
    reportType: str
    generatedAt: str
    score: float  # 相关度评分（BM25 或 LIKE 匹配数）
    snippet: str  # 匹配片段
    highlights: List[str] = field(default_factory=list)  # 高亮关键词


@dataclass
class SearchResponse:
    """检索响应。"""

    query: str
    total: int
    results: List[SearchResult]
    searchMode: str  # fts5 / like / fallback
    tookMs: int  # 耗时（毫秒）


# =============================================================================
# 全文检索引擎
# =============================================================================
class SearchEngine:
    """报告全文检索引擎。"""

    # FTS5 索引表名
    FTS_TABLE = "reports_fts"
    # 是否已初始化 FTS5
    _fts5Available: Optional[bool] = None

    def __init__(self, dbPath: Optional[str] = None):
        """
        初始化检索引擎。

        Args:
            dbPath: 数据库路径（默认使用 DEFAULT_DB_PATH）
        """
        self.dbPath = dbPath or DEFAULT_DB_PATH
        initDb(self.dbPath)
        self._initFts()
        logger.info("search_engine_init", dbPath=self.dbPath, fts5Available=self._fts5Available)

    # =========================================================================
    # 索引管理
    # =========================================================================
    def indexReport(
        self,
        reportId: str,
        title: str,
        markdown: str,
        reportType: str = "",
        triggerEventId: str = "",
    ) -> bool:
        """
        为报告建立全文检索索引。

        Args:
            reportId: 报告 ID
            title: 报告标题
            markdown: 报告 Markdown 内容
            reportType: 报告类型
            triggerEventId: 触发事件 ID

        Returns:
            bool: 是否索引成功
        """
        if self._fts5Available:
            return self._indexWithFts5(reportId, title, markdown, reportType, triggerEventId)
        return False  # LIKE 模式无需单独索引

    def indexAllReports(self) -> int:
        """
        为所有已归档报告建立索引。

        Returns:
            int: 索引的报告数量
        """
        if not self._fts5Available:
            logger.info("index_all_skipped", reason="fts5 not available")
            return 0

        with self._getDb() as conn:
            rows = conn.execute(
                "SELECT reportId, title, markdown, reportType, triggerEventId FROM reports"
            ).fetchall()

        count = 0
        for row in rows:
            if self.indexReport(
                row["reportId"], row["title"], row["markdown"],
                row["reportType"], row["triggerEventId"] or "",
            ):
                count += 1

        logger.info("index_all_completed", indexed=count, total=len(rows))
        return count

    def removeIndex(self, reportId: str) -> bool:
        """
        从索引中删除报告。

        Args:
            reportId: 报告 ID

        Returns:
            bool: 是否删除成功
        """
        if not self._fts5Available:
            return False

        with self._getDb() as conn:
            cursor = conn.execute(
                f"DELETE FROM {self.FTS_TABLE} WHERE reportId = ?",
                (reportId,),
            )
            conn.commit()
            return cursor.rowcount > 0

    # =========================================================================
    # 检索
    # =========================================================================
    def search(
        self,
        query: str,
        reportType: Optional[str] = None,
        startDate: Optional[str] = None,
        endDate: Optional[str] = None,
        triggerEventId: Optional[str] = None,
        companies: Optional[List[str]] = None,
        topics: Optional[List[str]] = None,
        limit: int = 20,
        offset: int = 0,
    ) -> SearchResponse:
        """
        全文检索报告。

        Args:
            query: 检索关键词（支持 FTS5 查询语法）
            reportType: 报告类型过滤
            startDate: 起始日期（ISO-8601）
            endDate: 结束日期（ISO-8601）
            triggerEventId: 触发事件 ID 过滤
            companies: 公司列表过滤（报告 markdown 含任一公司名）
            topics: 主题列表过滤
            limit: 返回数量上限
            offset: 偏移量

        Returns:
            SearchResponse: 检索响应
        """
        startTime = datetime.now()

        if not query or not query.strip():
            # 无关键词，仅结构化过滤
            results = self._structuredSearch(
                reportType=reportType,
                startDate=startDate,
                endDate=endDate,
                triggerEventId=triggerEventId,
                companies=companies,
                topics=topics,
                limit=limit,
                offset=offset,
            )
            searchMode = "structured"
        elif self._fts5Available:
            results = self._fts5Search(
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
            searchMode = "fts5"
        else:
            results = self._likeSearch(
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
            searchMode = "like"

        tookMs = int((datetime.now() - startTime).total_seconds() * 1000)

        logger.info(
            "search_completed",
            query=query,
            searchMode=searchMode,
            resultsCount=len(results),
            tookMs=tookMs,
        )

        return SearchResponse(
            query=query,
            total=len(results),
            results=results,
            searchMode=searchMode,
            tookMs=tookMs,
        )

    def searchByCompany(self, company: str, limit: int = 20) -> SearchResponse:
        """
        按公司检索报告。

        Args:
            company: 公司名称或股票代码
            limit: 返回数量上限

        Returns:
            SearchResponse: 检索响应
        """
        return self.search(query=company, companies=[company], limit=limit)

    def searchByEvent(self, triggerEventId: str, limit: int = 20) -> SearchResponse:
        """
        按触发事件检索报告。

        Args:
            triggerEventId: 触发事件 ID
            limit: 返回数量上限

        Returns:
            SearchResponse: 检索响应
        """
        return self.search(query="", triggerEventId=triggerEventId, limit=limit)

    def searchByDateRange(
        self, startDate: str, endDate: str, limit: int = 20
    ) -> SearchResponse:
        """
        按日期范围检索报告。

        Args:
            startDate: 起始日期（ISO-8601）
            endDate: 结束日期（ISO-8601）
            limit: 返回数量上限

        Returns:
            SearchResponse: 检索响应
        """
        return self.search(query="", startDate=startDate, endDate=endDate, limit=limit)

    # =========================================================================
    # 统计
    # =========================================================================
    def getSearchStats(self) -> Dict[str, Any]:
        """
        获取检索引擎统计信息。

        Returns:
            Dict: 统计数据
        """
        with self._getDb() as conn:
            totalReports = conn.execute("SELECT COUNT(*) as cnt FROM reports").fetchone()["cnt"]
            totalIndexed = 0
            if self._fts5Available:
                try:
                    totalIndexed = conn.execute(
                        f"SELECT COUNT(*) as cnt FROM {self.FTS_TABLE}"
                    ).fetchone()["cnt"]
                except sqlite3.OperationalError:
                    totalIndexed = 0

            # 按报告类型统计
            typeRows = conn.execute(
                "SELECT reportType, COUNT(*) as cnt FROM reports GROUP BY reportType"
            ).fetchall()
            byType = {row["reportType"]: row["cnt"] for row in typeRows}

        return {
            "fts5Available": self._fts5Available,
            "totalReports": totalReports,
            "totalIndexed": totalIndexed,
            "byType": byType,
            "indexCoverage": (totalIndexed / totalReports * 100) if totalReports > 0 else 0,
        }

    # =========================================================================
    # 内部方法 — FTS5 索引
    # =========================================================================
    def _initFts(self) -> None:
        """初始化 FTS5 索引表。"""
        if self._fts5Available is not None:
            # 已初始化过，但如果是新 dbPath 需要重新检查
            pass

        try:
            with self._getDb() as conn:
                # 尝试创建 FTS5 虚拟表
                conn.execute(
                    f"""
                    CREATE VIRTUAL TABLE IF NOT EXISTS {self.FTS_TABLE} USING fts5(
                        reportId UNINDEXED,
                        title,
                        markdown,
                        reportType UNINDEXED,
                        triggerEventId UNINDEXED,
                        tokenize='unicode61'
                    )
                    """
                )
                conn.commit()
            self._fts5Available = True
            logger.info("fts5_initialized", table=self.FTS_TABLE)
        except sqlite3.OperationalError as e:
            self._fts5Available = False
            logger.warning("fts5_unavailable", error=str(e), fallback="like")

    def _indexWithFts5(
        self,
        reportId: str,
        title: str,
        markdown: str,
        reportType: str,
        triggerEventId: str,
    ) -> bool:
        """使用 FTS5 索引报告。"""
        try:
            with self._getDb() as conn:
                # 先删除旧索引（如果存在）
                conn.execute(
                    f"DELETE FROM {self.FTS_TABLE} WHERE reportId = ?",
                    (reportId,),
                )
                # 插入新索引
                conn.execute(
                    f"""
                    INSERT INTO {self.FTS_TABLE} (reportId, title, markdown, reportType, triggerEventId)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (reportId, title, markdown, reportType, triggerEventId),
                )
                conn.commit()
            return True
        except sqlite3.Error as e:
            logger.warning("fts5_index_failed", reportId=reportId, error=str(e))
            return False

    # =========================================================================
    # 内部方法 — FTS5 检索
    # =========================================================================
    def _fts5Search(
        self,
        query: str,
        reportType: Optional[str],
        startDate: Optional[str],
        endDate: Optional[str],
        triggerEventId: Optional[str],
        companies: Optional[List[str]],
        topics: Optional[List[str]],
        limit: int,
        offset: int,
    ) -> List[SearchResult]:
        """FTS5 全文检索。"""
        # 构建 FTS5 查询表达式
        ftsQuery = self._buildFtsQuery(query)

        # 构建过滤条件
        whereClauses = [f"fts.{self.FTS_TABLE} MATCH ?"]
        params: List[Any] = [ftsQuery]

        if reportType:
            whereClauses.append("r.reportType = ?")
            params.append(reportType)

        if startDate:
            whereClauses.append("r.generatedAt >= ?")
            params.append(startDate)

        if endDate:
            whereClauses.append("r.generatedAt <= ?")
            params.append(endDate)

        if triggerEventId:
            whereClauses.append("r.triggerEventId = ?")
            params.append(triggerEventId)

        # 公司过滤（markdown 含任一公司名）
        if companies:
            companyConditions = " OR ".join(["r.markdown LIKE ?" for _ in companies])
            whereClauses.append(f"({companyConditions})")
            for company in companies:
                params.append(f"%{company}%")

        # 主题过滤
        if topics:
            topicConditions = " OR ".join(["r.markdown LIKE ?" for _ in topics])
            whereClauses.append(f"({topicConditions})")
            for topic in topics:
                params.append(f"%{topic}%")

        whereSql = " AND ".join(whereClauses)
        params.extend([limit, offset])

        sql = f"""
            SELECT
                r.reportId, r.title, r.reportType, r.generatedAt,
                bm25({self.FTS_TABLE}) as score,
                snippet({self.FTS_TABLE}, 2, '<mark>', '</mark>', '...', 32) as snippet
            FROM {self.FTS_TABLE} fts
            JOIN reports r ON r.reportId = fts.reportId
            WHERE {whereSql}
            ORDER BY score ASC
            LIMIT ? OFFSET ?
        """

        try:
            with self._getDb() as conn:
                rows = conn.execute(sql, params).fetchall()

            results: List[SearchResult] = []
            for row in rows:
                # BM25 返回负值（越小越相关），转为正值
                score = -row["score"] if row["score"] < 0 else row["score"]
                highlights = self._extractHighlights(query)
                results.append(SearchResult(
                    reportId=row["reportId"],
                    title=row["title"],
                    reportType=row["reportType"],
                    generatedAt=row["generatedAt"],
                    score=score,
                    snippet=row["snippet"] or "",
                    highlights=highlights,
                ))

            # FTS5 对中文分词支持不佳，结果为空时回退到 LIKE 查询
            if not results and query:
                logger.info("fts5_no_results_fallback_to_like", query=query)
                return self._likeSearch(
                    query, reportType, startDate, endDate, triggerEventId,
                    companies, topics, limit, offset,
                )

            return results
        except sqlite3.Error as e:
            logger.warning("fts5_search_failed", error=str(e), fallback="like")
            return self._likeSearch(
                query, reportType, startDate, endDate, triggerEventId,
                companies, topics, limit, offset,
            )

    def _buildFtsQuery(self, query: str) -> str:
        """
        构建安全的 FTS5 查询表达式。

        Args:
            query: 原始查询字符串

        Returns:
            str: FTS5 查询表达式
        """
        # 清理特殊字符（FTS5 语法字符）
        import re
        cleaned = re.sub(r'[^\w\s\u4e00-\u9fff]', ' ', query).strip()

        if not cleaned:
            return query

        # 按空格分词，构建 OR 查询
        words = cleaned.split()
        if len(words) == 1:
            return words[0]

        # 多词用 OR 连接（更宽松匹配）
        return " OR ".join(words)

    def _extractHighlights(self, query: str) -> List[str]:
        """提取高亮关键词。"""
        import re
        cleaned = re.sub(r'[^\w\s\u4e00-\u9fff]', ' ', query).strip()
        return [w for w in cleaned.split() if w]

    # =========================================================================
    # 内部方法 — LIKE 回退检索
    # =========================================================================
    def _likeSearch(
        self,
        query: str,
        reportType: Optional[str],
        startDate: Optional[str],
        endDate: Optional[str],
        triggerEventId: Optional[str],
        companies: Optional[List[str]],
        topics: Optional[List[str]],
        limit: int,
        offset: int,
    ) -> List[SearchResult]:
        """LIKE 查询回退检索（FTS5 不可用时使用）。"""
        whereClauses: List[str] = []
        params: List[Any] = []

        # 关键词匹配（title + markdown）
        keywords = [w for w in query.split() if w]
        if keywords:
            keywordConditions = []
            for kw in keywords:
                keywordConditions.append("(r.title LIKE ? OR r.markdown LIKE ?)")
                params.extend([f"%{kw}%", f"%{kw}%"])
            whereClauses.append("(" + " OR ".join(keywordConditions) + ")")

        if reportType:
            whereClauses.append("r.reportType = ?")
            params.append(reportType)

        if startDate:
            whereClauses.append("r.generatedAt >= ?")
            params.append(startDate)

        if endDate:
            whereClauses.append("r.generatedAt <= ?")
            params.append(endDate)

        if triggerEventId:
            whereClauses.append("r.triggerEventId = ?")
            params.append(triggerEventId)

        if companies:
            companyConditions = " OR ".join(["r.markdown LIKE ?" for _ in companies])
            whereClauses.append(f"({companyConditions})")
            for company in companies:
                params.append(f"%{company}%")

        if topics:
            topicConditions = " OR ".join(["r.markdown LIKE ?" for _ in topics])
            whereClauses.append(f"({topicConditions})")
            for topic in topics:
                params.append(f"%{topic}%")

        whereSql = " WHERE " + " AND ".join(whereClauses) if whereClauses else ""
        params.extend([limit, offset])

        sql = f"""
            SELECT r.reportId, r.title, r.reportType, r.generatedAt, r.markdown
            FROM reports r
            {whereSql}
            ORDER BY r.generatedAt DESC
            LIMIT ? OFFSET ?
        """

        with self._getDb() as conn:
            rows = conn.execute(sql, params).fetchall()

        results: List[SearchResult] = []
        for row in rows:
            # 计算简单匹配评分（关键词出现次数）
            score = self._computeLikeScore(row["title"], row["markdown"], keywords)
            snippet = self._extractSnippet(row["markdown"], keywords)
            results.append(SearchResult(
                reportId=row["reportId"],
                title=row["title"],
                reportType=row["reportType"],
                generatedAt=row["generatedAt"],
                score=score,
                snippet=snippet,
                highlights=keywords,
            ))

        # 按评分降序排序
        results.sort(key=lambda x: x.score, reverse=True)
        return results

    def _computeLikeScore(self, title: str, markdown: str, keywords: List[str]) -> float:
        """计算 LIKE 匹配评分（关键词出现次数）。"""
        if not keywords:
            return 0.0
        score = 0.0
        titleLower = title.lower()
        markdownLower = markdown.lower()
        for kw in keywords:
            kwLower = kw.lower()
            # 标题匹配权重更高
            score += titleLower.count(kwLower) * 3.0
            score += markdownLower.count(kwLower) * 1.0
        return score

    def _extractSnippet(self, markdown: str, keywords: List[str], contextChars: int = 64) -> str:
        """提取匹配片段。"""
        if not keywords:
            return markdown[:contextChars * 2]

        markdownLower = markdown.lower()
        for kw in keywords:
            kwLower = kw.lower()
            pos = markdownLower.find(kwLower)
            if pos >= 0:
                start = max(0, pos - contextChars)
                end = min(len(markdown), pos + len(kw) + contextChars)
                prefix = "..." if start > 0 else ""
                suffix = "..." if end < len(markdown) else ""
                return f"{prefix}{markdown[start:end]}{suffix}"

        return markdown[:contextChars * 2]

    # =========================================================================
    # 内部方法 — 结构化检索（无关键词）
    # =========================================================================
    def _structuredSearch(
        self,
        reportType: Optional[str],
        startDate: Optional[str],
        endDate: Optional[str],
        triggerEventId: Optional[str],
        companies: Optional[List[str]],
        topics: Optional[List[str]],
        limit: int,
        offset: int,
    ) -> List[SearchResult]:
        """结构化检索（无关键词，仅过滤）。"""
        whereClauses: List[str] = []
        params: List[Any] = []

        if reportType:
            whereClauses.append("r.reportType = ?")
            params.append(reportType)

        if startDate:
            whereClauses.append("r.generatedAt >= ?")
            params.append(startDate)

        if endDate:
            whereClauses.append("r.generatedAt <= ?")
            params.append(endDate)

        if triggerEventId:
            whereClauses.append("r.triggerEventId = ?")
            params.append(triggerEventId)

        if companies:
            companyConditions = " OR ".join(["r.markdown LIKE ?" for _ in companies])
            whereClauses.append(f"({companyConditions})")
            for company in companies:
                params.append(f"%{company}%")

        if topics:
            topicConditions = " OR ".join(["r.markdown LIKE ?" for _ in topics])
            whereClauses.append(f"({topicConditions})")
            for topic in topics:
                params.append(f"%{topic}%")

        whereSql = " WHERE " + " AND ".join(whereClauses) if whereClauses else ""
        params.extend([limit, offset])

        sql = f"""
            SELECT r.reportId, r.title, r.reportType, r.generatedAt, r.markdown
            FROM reports r
            {whereSql}
            ORDER BY r.generatedAt DESC
            LIMIT ? OFFSET ?
        """

        with self._getDb() as conn:
            rows = conn.execute(sql, params).fetchall()

        results: List[SearchResult] = []
        for row in rows:
            results.append(SearchResult(
                reportId=row["reportId"],
                title=row["title"],
                reportType=row["reportType"],
                generatedAt=row["generatedAt"],
                score=0.0,
                snippet=row["markdown"][:128],
                highlights=[],
            ))

        return results

    # =========================================================================
    # 内部方法 — 数据库连接
    # =========================================================================
    def _getDb(self) -> sqlite3.Connection:
        """获取数据库连接。"""
        conn = sqlite3.connect(self.dbPath)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn
