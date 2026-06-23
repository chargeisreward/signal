"""
Layer 4 报告引擎 — 归档与检索测试套件（Phase 10）。

覆盖：
  - TestSearchEngine: 全文检索引擎（T10.1）
  - TestReportApi: 报告检索 API（T10.2）
  - TestVersionManager: 版本管理（T10.3）
  - TestSearchAccuracy: 检索准确率验收（T10.4，> 80%）
  - TestEndToEnd: 端到端流程
"""

import os
import tempfile
from typing import Dict, List

import pytest

from report_engine.db import DEFAULT_DB_PATH, getDb, initDb


# =============================================================================
# 测试数据
# =============================================================================
TEST_REPORTS = [
    {
        "reportId": "rpt_search_001",
        "reportType": "daily",
        "title": "AI 产业日报 — HBM4 量产专题",
        "markdown": """# AI 产业日报 — HBM4 量产专题

## Executive Summary

HBM4 量产标志存储代际切换，NVDA 和 TSM 受益最显著。SK Hynix 率先量产 HBM4，三星跟进。

## 供给侧

- SK Hynix HBM4 量产，月产能 10K 片
- 三星 HBM4 良率提升至 85%
- 美光 HBM4 路线图推迟至 2027 年

## 公司影响

| 公司 | 股票代码 | 影响方向 | 影响幅度 |
|------|---------|---------|---------|
| NVIDIA | NVDA | 正面 | 高 |
| TSMC | TSM | 正面 | 中 |

## 预测项

- NVDA 营收增长 15%（3M 内）
""",
        "overallScore": 85.5,
        "overallConfidence": 0.82,
        "triggerEventId": "evt_hbm4_mass_production",
        "generatedAt": "2026-06-21T10:00:00Z",
    },
    {
        "reportId": "rpt_search_002",
        "reportType": "event",
        "title": "事件驱动报告 — 台积电 3nm 良率突破",
        "markdown": """# 事件驱动报告 — 台积电 3nm 良率突破

## 事件概述

台积电 3nm 工艺良率突破 90%，加速 A17 芯片量产。

## 影响分析

- 苹果 A17 芯片产能提升
- 高通骁龙 X Elite 后续版本受益
- 三星 3nm GAA 工艺竞争压力加大

## 公司影响

| 公司 | 股票代码 | 影响方向 |
|------|---------|---------|
| TSMC | TSM | 正面 |
| Apple | AAPL | 正面 |

## 预测项

- TSMC 3nm 营收占比 Q4 达 20%
""",
        "overallScore": 78.0,
        "overallConfidence": 0.75,
        "triggerEventId": "evt_tsmc_3nm_yield",
        "generatedAt": "2026-06-20T14:00:00Z",
    },
    {
        "reportId": "rpt_search_003",
        "reportType": "weekly",
        "title": "AI 产业周报 — GPU 供需与 HBM 趋势",
        "markdown": """# AI 产业周报 — GPU 供需与 HBM 趋势

## 本周概览

GPU 需求持续旺盛，HBM 供应紧张。NVIDIA H100 需求超预期。

## 供需变化

- GPU 供需缺口扩大
- HBM3e 供应紧张持续
- CoWoS 封装产能瓶颈

## 公司影响汇总

| 公司 | 影响方向 | 影响幅度 |
|------|---------|---------|
| NVIDIA | 正面 | 高 |
| AMD | 正面 | 中 |
| SK Hynix | 正面 | 高 |

## 预测项

- GPU 供需缺口 Q3 持续
""",
        "overallScore": 80.0,
        "overallConfidence": 0.78,
        "triggerEventId": None,
        "generatedAt": "2026-06-17T09:00:00Z",
    },
    {
        "reportId": "rpt_search_004",
        "reportType": "daily",
        "title": "AI 产业日报 — 中国半导体自主化进展",
        "markdown": """# AI 产业日报 — 中国半导体自主化进展

## Executive Summary

中芯国际 7nm 工艺进展，华为麒麟芯片回归。

## 供给侧

- 中芯国际 7nm 量产能力提升
- 华为海思麒麟 9000S 回归
- 长江存储 232 层 NAND 量产

## 公司影响

| 公司 | 影响方向 |
|------|---------|
| SMIC | 正面 |
| 华为 | 正面 |

## 预测项

- 中国半导体自给率 2026 年达 30%
""",
        "overallScore": 72.0,
        "overallConfidence": 0.68,
        "triggerEventId": None,
        "generatedAt": "2026-06-16T10:00:00Z",
    },
    {
        "reportId": "rpt_search_005",
        "reportType": "event",
        "title": "事件驱动报告 — NVIDIA Blackwell 架构发布",
        "markdown": """# 事件驱动报告 — NVIDIA Blackwell 架构发布

## 事件概述

NVIDIA 发布 Blackwell B200 GPU，性能较 H100 提升 2.5 倍。

## 影响分析

- 数据中心 GPU 性能跃升
- HBM4 需求激增
- 液冷散热需求提升

## 公司影响

| 公司 | 影响方向 | 影响幅度 |
|------|---------|---------|
| NVIDIA | 正面 | 高 |
| TSMC | 正面 | 高 |

## 预测项

- B200 出货量 2026 年达 200 万片
""",
        "overallScore": 90.0,
        "overallConfidence": 0.88,
        "triggerEventId": "evt_nvidia_blackwell",
        "generatedAt": "2026-06-19T16:00:00Z",
    },
]


# =============================================================================
# 辅助函数
# =============================================================================
def insertTestReports(dbPath: str, reports: List[Dict] = None) -> None:
    """插入测试报告数据。"""
    reports = reports or TEST_REPORTS
    initDb(dbPath)
    conn = getDb(dbPath)
    try:
        for r in reports:
            conn.execute(
                """
                INSERT OR REPLACE INTO reports
                (reportId, reportType, title, markdown, deltas, overallScore, overallConfidence, templateVersion, generatedAt, triggerEventId, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    r["reportId"],
                    r["reportType"],
                    r["title"],
                    r["markdown"],
                    "{}",
                    r["overallScore"],
                    r["overallConfidence"],
                    "1.0",
                    r["generatedAt"],
                    r.get("triggerEventId"),
                    "published",
                ),
            )
        conn.commit()
    finally:
        conn.close()


# =============================================================================
# 测试 1：全文检索引擎（T10.1）
# =============================================================================
class TestSearchEngine:
    """测试全文检索引擎。"""

    def test_init_createsFtsTable(self, tmp_path):
        """测试初始化创建 FTS 表。"""
        from report_engine.search_engine import SearchEngine

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        engine = SearchEngine(dbPath)

        # FTS5 可用性（取决于 SQLite 编译选项）
        assert engine._fts5Available is not None

    def test_indexReport_fts5(self, tmp_path):
        """测试索引报告。"""
        from report_engine.search_engine import SearchEngine

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        engine = SearchEngine(dbPath)

        if engine._fts5Available:
            success = engine.indexReport(
                "rpt_search_001",
                "AI 产业日报 — HBM4 量产专题",
                "HBM4 量产标志存储代际切换",
                "daily",
                "evt_hbm4",
            )
            assert success is True

    def test_indexAllReports(self, tmp_path):
        """测试批量索引。"""
        from report_engine.search_engine import SearchEngine

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        engine = SearchEngine(dbPath)

        count = engine.indexAllReports()
        if engine._fts5Available:
            assert count == len(TEST_REPORTS)
        else:
            assert count == 0

    def test_search_byKeyword(self, tmp_path):
        """测试关键词检索。"""
        from report_engine.search_engine import SearchEngine

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        engine = SearchEngine(dbPath)
        engine.indexAllReports()

        response = engine.search("HBM4")
        assert response.total > 0
        # 应找到含 HBM4 的报告
        assert any("HBM4" in r.title or "HBM4" in r.snippet for r in response.results)

    def test_search_byReportType(self, tmp_path):
        """测试按报告类型过滤。"""
        from report_engine.search_engine import SearchEngine

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        engine = SearchEngine(dbPath)
        engine.indexAllReports()

        response = engine.search("", reportType="daily")
        assert response.total > 0
        assert all(r.reportType == "daily" for r in response.results)

    def test_search_byDateRange(self, tmp_path):
        """测试按日期范围过滤。"""
        from report_engine.search_engine import SearchEngine

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        engine = SearchEngine(dbPath)
        engine.indexAllReports()

        response = engine.search("", startDate="2026-06-20T00:00:00Z", endDate="2026-06-21T23:59:59Z")
        # 应找到 6/20 和 6/21 的报告
        assert response.total >= 2

    def test_search_byEventId(self, tmp_path):
        """测试按事件 ID 过滤。"""
        from report_engine.search_engine import SearchEngine

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        engine = SearchEngine(dbPath)
        engine.indexAllReports()

        response = engine.search("", triggerEventId="evt_hbm4_mass_production")
        assert response.total == 1
        assert response.results[0].reportId == "rpt_search_001"

    def test_search_byCompany(self, tmp_path):
        """测试按公司过滤。"""
        from report_engine.search_engine import SearchEngine

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        engine = SearchEngine(dbPath)
        engine.indexAllReports()

        response = engine.searchByCompany("NVDA")
        assert response.total > 0
        # 所有结果应含 NVDA
        for r in response.results:
            assert "NVDA" in r.snippet or "NVIDIA" in r.snippet or "NVDA" in r.title

    def test_search_returnsSnippet(self, tmp_path):
        """测试返回匹配片段。"""
        from report_engine.search_engine import SearchEngine

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        engine = SearchEngine(dbPath)
        engine.indexAllReports()

        response = engine.search("HBM4 量产")
        assert response.total > 0
        for r in response.results:
            assert len(r.snippet) > 0

    def test_search_emptyQuery_returnsAll(self, tmp_path):
        """测试空查询返回所有报告（结构化检索）。"""
        from report_engine.search_engine import SearchEngine

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        engine = SearchEngine(dbPath)
        engine.indexAllReports()

        response = engine.search("")
        assert response.total == len(TEST_REPORTS)

    def test_search_noResults(self, tmp_path):
        """测试无结果查询。"""
        from report_engine.search_engine import SearchEngine

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        engine = SearchEngine(dbPath)
        engine.indexAllReports()

        response = engine.search("量子计算区块链")
        assert response.total == 0

    def test_getSearchStats(self, tmp_path):
        """测试检索统计。"""
        from report_engine.search_engine import SearchEngine

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        engine = SearchEngine(dbPath)
        engine.indexAllReports()

        stats = engine.getSearchStats()
        assert stats["totalReports"] == len(TEST_REPORTS)
        assert "byType" in stats
        assert "daily" in stats["byType"]
        assert "event" in stats["byType"]

    def test_removeIndex(self, tmp_path):
        """测试删除索引。"""
        from report_engine.search_engine import SearchEngine

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        engine = SearchEngine(dbPath)
        engine.indexAllReports()

        if engine._fts5Available:
            success = engine.removeIndex("rpt_search_001")
            assert success is True

            # 删除后搜索应无此报告
            response = engine.search("HBM4 量产")
            assert all(r.reportId != "rpt_search_001" for r in response.results)


# =============================================================================
# 测试 2：报告检索 API（T10.2）
# =============================================================================
class TestReportApi:
    """测试报告检索 API。"""

    def test_searchReports(self, tmp_path):
        """测试统一检索接口。"""
        from report_engine.api.reports import ReportApi

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        api = ReportApi(dbPath)

        response = api.searchReports("HBM4", limit=10)
        assert response["total"] > 0
        assert "results" in response
        assert "searchMode" in response
        assert "tookMs" in response

    def test_searchReports_withFilters(self, tmp_path):
        """测试带过滤条件的检索。"""
        from report_engine.api.reports import ReportApi

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        api = ReportApi(dbPath)

        response = api.searchReports("NVIDIA", reportType="event", limit=10)
        assert response["total"] > 0
        for r in response["results"]:
            assert r["reportType"] == "event"

    def test_getReport(self, tmp_path):
        """测试获取报告详情。"""
        from report_engine.api.reports import ReportApi

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        api = ReportApi(dbPath)

        report = api.getReport("rpt_search_001")
        assert report is not None
        assert report["reportId"] == "rpt_search_001"
        assert report["title"] == "AI 产业日报 — HBM4 量产专题"

    def test_listReports(self, tmp_path):
        """测试列出报告。"""
        from report_engine.api.reports import ReportApi

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        api = ReportApi(dbPath)

        reports = api.listReports(limit=10)
        assert len(reports) == len(TEST_REPORTS)
        assert all(hasattr(r, "reportId") for r in reports)

    def test_listReports_byType(self, tmp_path):
        """测试按类型列出报告。"""
        from report_engine.api.reports import ReportApi

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        api = ReportApi(dbPath)

        reports = api.listReports(reportType="daily")
        assert all(r.reportType == "daily" for r in reports)

    def test_searchByCompany(self, tmp_path):
        """测试按公司检索。"""
        from report_engine.api.reports import ReportApi

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        api = ReportApi(dbPath)

        response = api.searchByCompany("TSMC")
        assert response["total"] > 0

    def test_searchByEvent(self, tmp_path):
        """测试按事件检索。"""
        from report_engine.api.reports import ReportApi

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        api = ReportApi(dbPath)

        response = api.searchByEvent("evt_nvidia_blackwell")
        assert response["total"] == 1
        assert response["results"][0]["reportId"] == "rpt_search_005"

    def test_searchByDateRange(self, tmp_path):
        """测试按日期范围检索。"""
        from report_engine.api.reports import ReportApi

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        api = ReportApi(dbPath)

        response = api.searchByDateRange("2026-06-19T00:00:00Z", "2026-06-21T23:59:59Z")
        assert response["total"] >= 3  # 6/19, 6/20, 6/21

    def test_getSuggestions(self, tmp_path):
        """测试检索建议。"""
        from report_engine.api.reports import ReportApi

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        api = ReportApi(dbPath)

        suggestions = api.getSuggestions("HBM")
        assert len(suggestions) > 0

    def test_getStats(self, tmp_path):
        """测试统计信息。"""
        from report_engine.api.reports import ReportApi

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        api = ReportApi(dbPath)

        stats = api.getStats()
        assert stats["totalReports"] == len(TEST_REPORTS)
        assert "byType" in stats
        assert "recentReports7d" in stats

    def test_sortByDate(self, tmp_path):
        """测试按日期排序。"""
        from report_engine.api.reports import ReportApi

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        api = ReportApi(dbPath)

        response = api.searchReports("", sortBy="date", limit=10)
        dates = [r["generatedAt"] for r in response["results"]]
        assert dates == sorted(dates, reverse=True)


# =============================================================================
# 测试 3：版本管理（T10.3）
# =============================================================================
class TestVersionManager:
    """测试版本管理。"""

    def test_createVersion(self, tmp_path):
        """测试创建版本。"""
        from report_engine.version_manager import VersionManager

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        manager = VersionManager(dbPath)

        version = manager.createVersion(
            "rpt_search_001",
            "# 修订后的内容\n\nHBM4 量产更新。",
            "修正公司影响评分",
        )
        assert version is not None
        assert version.version == 1
        assert version.changeReason == "修正公司影响评分"

    def test_createMultipleVersions(self, tmp_path):
        """测试创建多个版本。"""
        from report_engine.version_manager import VersionManager

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        manager = VersionManager(dbPath)

        v1 = manager.createVersion("rpt_search_001", "版本 1", "初始")
        v2 = manager.createVersion("rpt_search_001", "版本 2", "修订")
        v3 = manager.createVersion("rpt_search_001", "版本 3", "重发")

        assert v1.version == 1
        assert v2.version == 2
        assert v3.version == 3

    def test_listVersions(self, tmp_path):
        """测试列出版本。"""
        from report_engine.version_manager import VersionManager

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        manager = VersionManager(dbPath)

        manager.createVersion("rpt_search_001", "版本 1", "初始")
        manager.createVersion("rpt_search_001", "版本 2", "修订")

        versions = manager.listVersions("rpt_search_001")
        assert len(versions) == 2
        # 应按版本号降序
        assert versions[0].version == 2
        assert versions[1].version == 1

    def test_getVersion(self, tmp_path):
        """测试获取指定版本。"""
        from report_engine.version_manager import VersionManager

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        manager = VersionManager(dbPath)

        manager.createVersion("rpt_search_001", "版本 1 内容", "初始")
        manager.createVersion("rpt_search_001", "版本 2 内容", "修订")

        version = manager.getVersion("rpt_search_001", 1)
        assert version is not None
        assert version.version == 1
        assert version.markdown == "版本 1 内容"

    def test_getLatestVersion(self, tmp_path):
        """测试获取最新版本。"""
        from report_engine.version_manager import VersionManager

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        manager = VersionManager(dbPath)

        manager.createVersion("rpt_search_001", "版本 1", "初始")
        manager.createVersion("rpt_search_001", "版本 2", "修订")

        latest = manager.getLatestVersion("rpt_search_001")
        assert latest is not None
        assert latest.version == 2

    def test_restoreVersion(self, tmp_path):
        """测试恢复历史版本。"""
        from report_engine.version_manager import VersionManager

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        manager = VersionManager(dbPath)

        manager.createVersion("rpt_search_001", "原始内容", "初始")
        manager.createVersion("rpt_search_001", "修改后内容", "修订")

        # 恢复到版本 1
        restored = manager.restoreVersion("rpt_search_001", 1)
        assert restored is not None
        assert restored.version == 3  # 新版本号
        assert restored.markdown == "原始内容"
        assert "恢复" in restored.changeReason

    def test_getVersionCount(self, tmp_path):
        """测试版本数量。"""
        from report_engine.version_manager import VersionManager

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        manager = VersionManager(dbPath)

        manager.createVersion("rpt_search_001", "版本 1", "初始")
        manager.createVersion("rpt_search_001", "版本 2", "修订")

        count = manager.getVersionCount("rpt_search_001")
        assert count == 2

    def test_createVersion_nonExistentReport(self, tmp_path):
        """测试为不存在的报告创建版本。"""
        from report_engine.version_manager import VersionManager

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        manager = VersionManager(dbPath)

        version = manager.createVersion("rpt_nonexistent", "内容", "测试")
        assert version is None

    def test_diffVersions(self, tmp_path):
        """测试版本对比。"""
        from report_engine.version_manager import VersionManager

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        manager = VersionManager(dbPath)

        manager.createVersion("rpt_search_001", "# 原始\n\n内容 A\n内容 B", "初始")
        manager.createVersion("rpt_search_001", "# 修改\n\n内容 A\n内容 C", "修订")

        diff = manager.diffVersions("rpt_search_001", 1, 2)
        assert diff is not None
        assert diff.fromVersion == 1
        assert diff.toVersion == 2
        assert len(diff.addedLines) > 0 or len(diff.changedLines) > 0
        assert len(diff.removedLines) > 0 or len(diff.changedLines) > 0

    def test_createInitialVersion(self, tmp_path):
        """测试创建初始版本。"""
        from report_engine.version_manager import VersionManager

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        manager = VersionManager(dbPath)

        v1 = manager.createInitialVersion("rpt_search_001", "初始内容")
        assert v1 is not None
        assert v1.version == 1

        # 再次创建应返回 None
        v1Again = manager.createInitialVersion("rpt_search_001", "再次创建")
        assert v1Again is None


# =============================================================================
# 测试 4：检索准确率验收（T10.4）
# =============================================================================
class TestSearchAccuracy:
    """检索准确率验收测试（> 80%）。"""

    def test_accuracy_hbm4(self, tmp_path):
        """测试 HBM4 关键词检索准确率。"""
        from report_engine.search_engine import SearchEngine

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        engine = SearchEngine(dbPath)
        engine.indexAllReports()

        # 检索 HBM4，期望找到含 HBM4 的报告
        response = engine.search("HBM4")
        # 含 HBM4 的报告：rpt_search_001（标题+正文）, rpt_search_005（正文）
        # rpt_search_003 含 HBM3e 但不含 HBM4
        expectedReports = {"rpt_search_001", "rpt_search_005"}
        foundReports = {r.reportId for r in response.results}

        # 准确率 = 正确命中数 / 应命中数
        correctHits = len(foundReports.intersection(expectedReports))
        accuracy = correctHits / len(expectedReports) if expectedReports else 0

        assert accuracy >= 0.8, f"HBM4 检索准确率 {accuracy:.0%} < 80%"

    def test_accuracy_nvidia(self, tmp_path):
        """测试 NVIDIA 关键词检索准确率。"""
        from report_engine.search_engine import SearchEngine

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        engine = SearchEngine(dbPath)
        engine.indexAllReports()

        response = engine.search("NVIDIA")
        # 含 NVIDIA 的报告：001, 003, 005
        expectedReports = {"rpt_search_001", "rpt_search_003", "rpt_search_005"}
        foundReports = {r.reportId for r in response.results}

        correctHits = len(foundReports.intersection(expectedReports))
        accuracy = correctHits / len(expectedReports) if expectedReports else 0

        assert accuracy >= 0.8, f"NVIDIA 检索准确率 {accuracy:.0%} < 80%"

    def test_accuracy_tsmc(self, tmp_path):
        """测试 TSMC 关键词检索准确率。"""
        from report_engine.search_engine import SearchEngine

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        engine = SearchEngine(dbPath)
        engine.indexAllReports()

        response = engine.search("TSMC")
        # 含 TSMC 的报告：001, 002, 005
        expectedReports = {"rpt_search_001", "rpt_search_002", "rpt_search_005"}
        foundReports = {r.reportId for r in response.results}

        correctHits = len(foundReports.intersection(expectedReports))
        accuracy = correctHits / len(expectedReports) if expectedReports else 0

        assert accuracy >= 0.8, f"TSMC 检索准确率 {accuracy:.0%} < 80%"

    def test_accuracy_china_semiconductor(self, tmp_path):
        """测试中国半导体关键词检索准确率。"""
        from report_engine.search_engine import SearchEngine

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        engine = SearchEngine(dbPath)
        engine.indexAllReports()

        response = engine.search("中国半导体")
        # 含"中国半导体"的报告：004
        expectedReports = {"rpt_search_004"}
        foundReports = {r.reportId for r in response.results}

        correctHits = len(foundReports.intersection(expectedReports))
        accuracy = correctHits / len(expectedReports) if expectedReports else 0

        assert accuracy >= 0.8, f"中国半导体检索准确率 {accuracy:.0%} < 80%"

    def test_precision_noFalsePositives(self, tmp_path):
        """测试精确率（无假阳性）。"""
        from report_engine.search_engine import SearchEngine

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        engine = SearchEngine(dbPath)
        engine.indexAllReports()

        # 检索"量子计算"（测试数据中不存在）
        response = engine.search("量子计算")
        assert response.total == 0, "不应返回不相关的结果"

    def test_overallAccuracy(self, tmp_path):
        """综合检索准确率验收（> 80%）。"""
        from report_engine.search_engine import SearchEngine

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        engine = SearchEngine(dbPath)
        engine.indexAllReports()

        testCases = [
            ("HBM4", {"rpt_search_001", "rpt_search_005"}),
            ("NVIDIA", {"rpt_search_001", "rpt_search_003", "rpt_search_005"}),
            ("TSMC", {"rpt_search_001", "rpt_search_002", "rpt_search_005"}),
            ("3nm", {"rpt_search_002"}),
            ("中国半导体", {"rpt_search_004"}),
            ("Blackwell", {"rpt_search_005"}),
        ]

        totalCorrect = 0
        totalExpected = 0

        for query, expected in testCases:
            response = engine.search(query)
            found = {r.reportId for r in response.results}
            correct = len(found.intersection(expected))
            totalCorrect += correct
            totalExpected += len(expected)

        overallAccuracy = totalCorrect / totalExpected if totalExpected > 0 else 0
        assert overallAccuracy >= 0.8, f"综合检索准确率 {overallAccuracy:.0%} < 80%"


# =============================================================================
# 测试 5：端到端流程
# =============================================================================
class TestEndToEnd:
    """端到端流程测试。"""

    def test_search_then_getReport(self, tmp_path):
        """测试检索 → 获取详情流程。"""
        from report_engine.api.reports import ReportApi

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        api = ReportApi(dbPath)

        # 1. 检索
        response = api.searchReports("HBM4")
        assert response["total"] > 0

        # 2. 获取详情
        reportId = response["results"][0]["reportId"]
        report = api.getReport(reportId)
        assert report is not None
        assert report["reportId"] == reportId

    def test_version_then_search(self, tmp_path):
        """测试版本修订 → 检索新内容流程。"""
        from report_engine.api.reports import ReportApi
        from report_engine.version_manager import VersionManager

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)
        api = ReportApi(dbPath)
        versionManager = VersionManager(dbPath)

        # 1. 修订报告
        newMarkdown = "# 修订报告\n\n量子计算新突破。"
        versionManager.createVersion("rpt_search_001", newMarkdown, "新增量子计算内容")

        # 2. 重新索引
        api.searchEngine.indexReport(
            "rpt_search_001", "AI 产业日报 — HBM4 量产专题", newMarkdown, "daily", ""
        )

        # 3. 检索新内容
        response = api.searchReports("量子计算")
        assert response["total"] > 0
        assert any(r["reportId"] == "rpt_search_001" for r in response["results"])

    def test_fullWorkflow(self, tmp_path):
        """测试完整工作流：归档 → 索引 → 检索 → 版本管理。"""
        from report_engine.api.reports import ReportApi
        from report_engine.search_engine import SearchEngine
        from report_engine.version_manager import VersionManager

        dbPath = str(tmp_path / "test.db")
        insertTestReports(dbPath)

        # 1. 初始化引擎
        searchEngine = SearchEngine(dbPath)
        api = ReportApi(dbPath)
        versionManager = VersionManager(dbPath)

        # 2. 建立索引
        indexed = searchEngine.indexAllReports()
        assert indexed > 0 or not searchEngine._fts5Available

        # 3. 检索
        response = api.searchReports("NVIDIA")
        assert response["total"] > 0

        # 4. 创建版本
        version = versionManager.createVersion(
            "rpt_search_001", "# 新版本", "测试版本"
        )
        assert version is not None

        # 5. 查询版本历史
        versions = versionManager.listVersions("rpt_search_001")
        assert len(versions) > 0

        # 6. 获取统计
        stats = api.getStats()
        assert stats["totalReports"] == len(TEST_REPORTS)
