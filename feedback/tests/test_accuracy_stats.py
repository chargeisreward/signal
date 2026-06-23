"""
Layer 5 准确率统计物化视图 — T11.8 测试。

覆盖：
  - TestPeriodRange: 周期范围计算工具
  - TestPredictionStat: PredictionStat 数据类
  - TestErrorTypeStat: ErrorTypeStat 数据类
  - TestAccuracyStatsRefresher: 刷新器主流程
  - TestRefreshPredictionStats: 预测统计刷新
  - TestRefreshErrorTypeStats: 错误类型统计刷新
  - TestQueryMethods: 查询方法
  - TestRefreshLog: 刷新日志
  - TestModuleLevelFunctions: 模块级便捷函数
  - TestConstants: 常量验证
"""

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

import pytest

from feedback.accuracy_stats import (
    DAILY_REFRESH_CRON,
    PERIOD_MONTHLY,
    PERIOD_WEEKLY,
    VALID_PERIODS,
    AccuracyStatsRefresher,
    ErrorTypeStat,
    PredictionStat,
    getAccuracyStats,
    getMonthRange,
    getWeekRange,
    initAccuracyStatsTables,
    refreshAccuracyStats,
    refreshAllAccuracyStats,
)


# =============================================================================
# 测试辅助函数
# =============================================================================
def createTestDb(dbPath: str) -> None:
    """创建测试数据库并初始化 predictions 表。"""
    conn = sqlite3.connect(dbPath)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS reports (
                reportId TEXT PRIMARY KEY,
                title TEXT NOT NULL
            );
            INSERT INTO reports (reportId, title) VALUES ('rpt_001', '测试报告');

            CREATE TABLE IF NOT EXISTS predictions (
                predictionId       TEXT PRIMARY KEY,
                reportId           TEXT NOT NULL,
                type               TEXT NOT NULL,
                prediction         TEXT NOT NULL,
                direction          TEXT,
                predictedTiming    TEXT,
                confidence         REAL NOT NULL,
                verificationMethod TEXT,
                status             TEXT NOT NULL DEFAULT 'pending',
                actualOutcome      TEXT,
                accuracyScore      REAL,
                verifiedAt         TEXT,
                expiresAt          TEXT NOT NULL,
                createdAt          TEXT NOT NULL,
                FOREIGN KEY (reportId) REFERENCES reports(reportId)
            );
            """
        )
        conn.commit()
    finally:
        conn.close()


def insertPrediction(
    dbPath: str,
    predictionId: str,
    status: str = "verified",
    type: str = "company_impact",
    accuracyScore: Optional[float] = 0.85,
    confidence: float = 0.8,
    actualOutcome: Optional[Dict[str, Any]] = None,
    createdAt: Optional[str] = None,
) -> None:
    """插入测试预测项。"""
    now = datetime.now(timezone.utc)
    outcomeJson = json.dumps(actualOutcome) if actualOutcome else None
    conn = sqlite3.connect(dbPath)
    try:
        conn.execute(
            """
            INSERT INTO predictions (
                predictionId, reportId, type, prediction, direction,
                predictedTiming, confidence, verificationMethod,
                status, actualOutcome, accuracyScore, verifiedAt,
                expiresAt, createdAt
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                predictionId,
                "rpt_001",
                type,
                f"测试预测 {predictionId}",
                "up",
                "2026 Q3",
                confidence,
                "财报数据",
                status,
                outcomeJson,
                accuracyScore,
                now.isoformat(),
                (now + timedelta(days=90)).isoformat(),
                createdAt or now.isoformat(),
            ),
        )
        conn.commit()
    finally:
        conn.close()


@pytest.fixture
def tempDb(tmp_path) -> str:
    """创建临时测试数据库。"""
    dbPath = str(tmp_path / "test_stats.db")
    createTestDb(dbPath)
    return dbPath


@pytest.fixture
def refresher(tempDb) -> AccuracyStatsRefresher:
    """创建使用临时数据库的刷新器。"""
    r = AccuracyStatsRefresher(dbPath=tempDb)
    r.initStatsTables()
    return r


# =============================================================================
# 测试 1：周期范围计算
# =============================================================================
class TestPeriodRange:
    """测试周期范围计算工具。"""

    def test_getWeekRange_monday(self):
        """测试周一的周范围。"""
        # 2026-06-22 是周一
        date = datetime(2026, 6, 22, tzinfo=timezone.utc)
        start, end = getWeekRange(date)
        assert start == "2026-06-22"
        assert end == "2026-06-28"

    def test_getWeekRange_wednesday(self):
        """测试周三的周范围。"""
        # 2026-06-24 是周三
        date = datetime(2026, 6, 24, tzinfo=timezone.utc)
        start, end = getWeekRange(date)
        assert start == "2026-06-22"
        assert end == "2026-06-28"

    def test_getWeekRange_sunday(self):
        """测试周日的周范围。"""
        # 2026-06-28 是周日
        date = datetime(2026, 6, 28, tzinfo=timezone.utc)
        start, end = getWeekRange(date)
        assert start == "2026-06-22"
        assert end == "2026-06-28"

    def test_getWeekRange_default(self):
        """测试默认日期（当前时间）。"""
        start, end = getWeekRange()
        assert start is not None
        assert end is not None
        # start 应该是周一
        startDate = datetime.fromisoformat(start)
        assert startDate.weekday() == 0

    def test_getMonthRange_january(self):
        """测试 1 月的范围。"""
        date = datetime(2026, 1, 15, tzinfo=timezone.utc)
        start, end = getMonthRange(date)
        assert start == "2026-01-01"
        assert end == "2026-01-31"

    def test_getMonthRange_february(self):
        """测试 2 月的范围（非闰年）。"""
        date = datetime(2026, 2, 15, tzinfo=timezone.utc)
        start, end = getMonthRange(date)
        assert start == "2026-02-01"
        assert end == "2026-02-28"

    def test_getMonthRange_december(self):
        """测试 12 月的范围。"""
        date = datetime(2026, 12, 15, tzinfo=timezone.utc)
        start, end = getMonthRange(date)
        assert start == "2026-12-01"
        assert end == "2026-12-31"

    def test_getMonthRange_default(self):
        """测试默认日期。"""
        start, end = getMonthRange()
        assert start is not None
        assert end is not None


# =============================================================================
# 测试 2：PredictionStat 数据类
# =============================================================================
class TestPredictionStat:
    """测试 PredictionStat 数据类。"""

    def test_create(self):
        """测试创建统计项。"""
        stat = PredictionStat(
            predictionType="company_impact",
            period="weekly",
            periodStart="2026-06-22",
            periodEnd="2026-06-28",
            totalPredictions=10,
            verifiedCount=7,
            falsifiedCount=3,
            accuracyRate=0.7,
        )
        assert stat.predictionType == "company_impact"
        assert stat.totalPredictions == 10
        assert stat.verifiedCount == 7
        assert stat.accuracyRate == 0.7

    def test_defaults(self):
        """测试默认值。"""
        stat = PredictionStat(
            predictionType="supply_constraint",
            period="weekly",
            periodStart="2026-06-22",
            periodEnd="2026-06-28",
        )
        assert stat.totalPredictions == 0
        assert stat.verifiedCount == 0
        assert stat.falsifiedCount == 0
        assert stat.accuracyRate == 0.0
        assert stat.avgAccuracyScore is None

    def test_toDict(self):
        """测试转字典。"""
        stat = PredictionStat(
            predictionType="tech_shift",
            period="monthly",
            periodStart="2026-06-01",
            periodEnd="2026-06-30",
            totalPredictions=5,
        )
        d = stat.toDict()
        assert d["predictionType"] == "tech_shift"
        assert d["totalPredictions"] == 5


# =============================================================================
# 测试 3：ErrorTypeStat 数据类
# =============================================================================
class TestErrorTypeStat:
    """测试 ErrorTypeStat 数据类。"""

    def test_create(self):
        """测试创建错误类型统计。"""
        stat = ErrorTypeStat(
            errorType="direction",
            period="weekly",
            periodStart="2026-06-22",
            periodEnd="2026-06-28",
            count=3,
            percentage=30.0,
        )
        assert stat.errorType == "direction"
        assert stat.count == 3
        assert stat.percentage == 30.0

    def test_defaults(self):
        """测试默认值。"""
        stat = ErrorTypeStat(
            errorType="none",
            period="weekly",
            periodStart="2026-06-22",
            periodEnd="2026-06-28",
        )
        assert stat.count == 0
        assert stat.percentage == 0.0
        assert stat.examples == []

    def test_toDict(self):
        """测试转字典。"""
        stat = ErrorTypeStat(
            errorType="timing_early",
            period="monthly",
            periodStart="2026-06-01",
            periodEnd="2026-06-30",
            count=2,
        )
        d = stat.toDict()
        assert d["errorType"] == "timing_early"
        assert d["count"] == 2


# =============================================================================
# 测试 4：刷新器主流程
# =============================================================================
class TestAccuracyStatsRefresher:
    """测试准确率统计刷新器。"""

    def test_initStatsTables(self, tempDb):
        """测试初始化统计表。"""
        refresher = AccuracyStatsRefresher(dbPath=tempDb)
        refresher.initStatsTables()

        # 验证表已创建
        conn = sqlite3.connect(tempDb)
        try:
            cursor = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE '%stats%'"
            )
            tables = [row[0] for row in cursor.fetchall()]
            assert "prediction_accuracy_stats" in tables
            assert "source_accuracy_stats" in tables
            assert "error_type_stats" in tables
            assert "accuracy_stats_refresh_log" in tables
        finally:
            conn.close()

    def test_initStatsTables_idempotent(self, tempDb):
        """测试初始化表幂等性。"""
        refresher = AccuracyStatsRefresher(dbPath=tempDb)
        refresher.initStatsTables()
        refresher.initStatsTables()  # 重复调用不应报错

    def test_invalidPeriod_raises(self, refresher):
        """测试无效周期报错。"""
        with pytest.raises(ValueError):
            refresher.refreshPredictionStats(period="invalid")

    def test_refreshEmptyDb(self, refresher):
        """测试空数据库刷新。"""
        count = refresher.refreshPredictionStats()
        assert count == 0  # 无数据，0 条记录


# =============================================================================
# 测试 5：预测统计刷新
# =============================================================================
class TestRefreshPredictionStats:
    """测试预测准确率统计刷新。"""

    def test_refresh_singleType(self, tempDb, refresher):
        """测试单类型刷新。"""
        insertPrediction(tempDb, "pred_001", status="verified", type="company_impact", accuracyScore=0.9)
        insertPrediction(tempDb, "pred_002", status="verified", type="company_impact", accuracyScore=0.8)
        insertPrediction(tempDb, "pred_003", status="falsified", type="company_impact", accuracyScore=0.3)

        count = refresher.refreshPredictionStats()
        assert count == 1  # 1 种类型

        stats = refresher.getPredictionStats("company_impact", "weekly")
        assert len(stats) == 1
        assert stats[0]["predictionType"] == "company_impact"
        assert stats[0]["totalPredictions"] == 3
        assert stats[0]["verifiedCount"] == 2
        assert stats[0]["falsifiedCount"] == 1
        assert stats[0]["accuracyRate"] == round(2 / 3, 4)

    def test_refresh_multipleTypes(self, tempDb, refresher):
        """测试多类型刷新。"""
        insertPrediction(tempDb, "pred_001", status="verified", type="company_impact", accuracyScore=0.9)
        insertPrediction(tempDb, "pred_002", status="falsified", type="supply_constraint", accuracyScore=0.2)
        insertPrediction(tempDb, "pred_003", status="verified", type="tech_shift", accuracyScore=0.85)

        count = refresher.refreshPredictionStats()
        assert count == 3  # 3 种类型

    def test_refresh_includesExpired(self, tempDb, refresher):
        """测试包含过期预测。"""
        insertPrediction(tempDb, "pred_001", status="verified", type="company_impact", accuracyScore=0.9)
        insertPrediction(tempDb, "pred_002", status="expired", type="company_impact", accuracyScore=None)

        count = refresher.refreshPredictionStats()
        assert count == 1

        stats = refresher.getPredictionStats("company_impact", "weekly")
        assert stats[0]["totalPredictions"] == 2
        assert stats[0]["expiredCount"] == 1

    def test_refresh_overwritesSamePeriod(self, tempDb, refresher):
        """测试同周期刷新覆盖旧数据。"""
        insertPrediction(tempDb, "pred_001", status="verified", type="company_impact", accuracyScore=0.9)

        # 第一次刷新
        refresher.refreshPredictionStats()
        stats1 = refresher.getPredictionStats("company_impact", "weekly")
        assert len(stats1) == 1

        # 添加更多数据后再次刷新
        insertPrediction(tempDb, "pred_002", status="falsified", type="company_impact", accuracyScore=0.3)
        refresher.refreshPredictionStats()
        stats2 = refresher.getPredictionStats("company_impact", "weekly")
        assert len(stats2) == 1  # 仍然只有 1 条（覆盖了）
        assert stats2[0]["totalPredictions"] == 2  # 但数据更新了

    def test_refresh_monthly(self, tempDb, refresher):
        """测试月度刷新。"""
        insertPrediction(tempDb, "pred_001", status="verified", type="company_impact", accuracyScore=0.9)

        count = refresher.refreshPredictionStats(period="monthly")
        assert count == 1

        stats = refresher.getPredictionStats("company_impact", "monthly")
        assert len(stats) == 1

    def test_refresh_avgAccuracyScore(self, tempDb, refresher):
        """测试平均准确度计算。"""
        insertPrediction(tempDb, "pred_001", status="verified", type="company_impact", accuracyScore=0.9)
        insertPrediction(tempDb, "pred_002", status="verified", type="company_impact", accuracyScore=0.7)
        insertPrediction(tempDb, "pred_003", status="falsified", type="company_impact", accuracyScore=0.3)

        refresher.refreshPredictionStats()
        stats = refresher.getPredictionStats("company_impact", "weekly")
        # 平均准确度 = (0.9 + 0.7 + 0.3) / 3 = 0.6333
        assert stats[0]["avgAccuracyScore"] == round((0.9 + 0.7 + 0.3) / 3, 4)

    def test_refresh_avgConfidence(self, tempDb, refresher):
        """测试平均置信度计算。"""
        insertPrediction(tempDb, "pred_001", status="verified", type="company_impact", confidence=0.8)
        insertPrediction(tempDb, "pred_002", status="verified", type="company_impact", confidence=0.6)

        refresher.refreshPredictionStats()
        stats = refresher.getPredictionStats("company_impact", "weekly")
        assert stats[0]["avgConfidence"] == round((0.8 + 0.6) / 2, 4)


# =============================================================================
# 测试 6：错误类型统计刷新
# =============================================================================
class TestRefreshErrorTypeStats:
    """测试错误类型统计刷新。"""

    def test_refresh_errorTypes(self, tempDb, refresher):
        """测试错误类型统计。"""
        insertPrediction(
            tempDb, "pred_001", status="verified", type="company_impact",
            accuracyScore=0.9,
            actualOutcome={"errorType": "none", "direction": "up"},
        )
        insertPrediction(
            tempDb, "pred_002", status="falsified", type="company_impact",
            accuracyScore=0.3,
            actualOutcome={"errorType": "direction", "direction": "down"},
        )
        insertPrediction(
            tempDb, "pred_003", status="falsified", type="company_impact",
            accuracyScore=0.2,
            actualOutcome={"errorType": "magnitude_over", "direction": "up"},
        )

        count = refresher.refreshErrorTypeStats()
        assert count == 3  # 3 种错误类型

        stats = refresher.getErrorTypeStats("weekly")
        assert len(stats) == 3

        # 按出现次数排序
        errorTypes = {s["errorType"]: s for s in stats}
        assert errorTypes["none"]["count"] == 1
        assert errorTypes["direction"]["count"] == 1
        assert errorTypes["magnitude_over"]["count"] == 1

    def test_refresh_errorTypes_percentage(self, tempDb, refresher):
        """测试错误类型百分比。"""
        insertPrediction(
            tempDb, "pred_001", status="verified",
            actualOutcome={"errorType": "none"},
        )
        insertPrediction(
            tempDb, "pred_002", status="verified",
            actualOutcome={"errorType": "none"},
        )
        insertPrediction(
            tempDb, "pred_003", status="falsified",
            actualOutcome={"errorType": "direction"},
        )

        refresher.refreshErrorTypeStats()
        stats = refresher.getErrorTypeStats("weekly")
        errorTypes = {s["errorType"]: s for s in stats}
        assert errorTypes["none"]["percentage"] == round(2 / 3 * 100, 2)
        assert errorTypes["direction"]["percentage"] == round(1 / 3 * 100, 2)

    def test_refresh_errorTypes_examples(self, tempDb, refresher):
        """测试错误类型示例。"""
        insertPrediction(
            tempDb, "pred_001", status="falsified",
            actualOutcome={"errorType": "direction"},
        )

        refresher.refreshErrorTypeStats()
        stats = refresher.getErrorTypeStats("weekly")
        assert len(stats) == 1
        examples = json.loads(stats[0]["examples"])
        assert "pred_001" in examples

    def test_refresh_errorTypes_noOutcome(self, tempDb, refresher):
        """测试无 actualOutcome 的预测。"""
        insertPrediction(tempDb, "pred_001", status="verified", actualOutcome=None)

        count = refresher.refreshErrorTypeStats()
        assert count == 1  # 默认 "none"

        stats = refresher.getErrorTypeStats("weekly")
        assert stats[0]["errorType"] == "none"

    def test_refresh_errorTypes_empty(self, refresher):
        """测试空数据库刷新错误类型。"""
        count = refresher.refreshErrorTypeStats()
        assert count == 0


# =============================================================================
# 测试 7：查询方法
# =============================================================================
class TestQueryMethods:
    """测试查询方法。"""

    def test_getPredictionStats_byType(self, tempDb, refresher):
        """测试按类型查询。"""
        insertPrediction(tempDb, "pred_001", status="verified", type="company_impact")
        insertPrediction(tempDb, "pred_002", status="verified", type="supply_constraint")

        refresher.refreshPredictionStats()

        stats = refresher.getPredictionStats("company_impact", "weekly")
        assert len(stats) == 1
        assert stats[0]["predictionType"] == "company_impact"

    def test_getPredictionStats_allTypes(self, tempDb, refresher):
        """测试查询所有类型。"""
        insertPrediction(tempDb, "pred_001", status="verified", type="company_impact")
        insertPrediction(tempDb, "pred_002", status="verified", type="supply_constraint")

        refresher.refreshPredictionStats()

        stats = refresher.getPredictionStats(None, "weekly")
        assert len(stats) == 2

    def test_getPredictionStats_empty(self, refresher):
        """测试空查询。"""
        stats = refresher.getPredictionStats("company_impact", "weekly")
        assert stats == []

    def test_getErrorTypeStats(self, tempDb, refresher):
        """测试查询错误类型统计。"""
        insertPrediction(
            tempDb, "pred_001", status="falsified",
            actualOutcome={"errorType": "direction"},
        )

        refresher.refreshErrorTypeStats()
        stats = refresher.getErrorTypeStats("weekly")
        assert len(stats) == 1
        assert stats[0]["errorType"] == "direction"

    def test_getLatestAccuracyRate(self, tempDb, refresher):
        """测试获取最新准确率。"""
        insertPrediction(tempDb, "pred_001", status="verified", type="company_impact")
        insertPrediction(tempDb, "pred_002", status="falsified", type="company_impact")

        refresher.refreshPredictionStats()
        rate = refresher.getLatestAccuracyRate("company_impact", "weekly")
        assert rate == 0.5

    def test_getLatestAccuracyRate_noData(self, refresher):
        """测试无数据时获取准确率。"""
        rate = refresher.getLatestAccuracyRate("company_impact", "weekly")
        assert rate is None


# =============================================================================
# 测试 8：刷新日志
# =============================================================================
class TestRefreshLog:
    """测试刷新日志。"""

    def test_refreshLog_recorded(self, tempDb, refresher):
        """测试刷新日志被记录。"""
        insertPrediction(tempDb, "pred_001", status="verified", type="company_impact")

        refresher.refreshPredictionStats()

        logs = refresher.getRefreshLog()
        assert len(logs) >= 1
        assert logs[0]["refreshType"] == "prediction"
        assert logs[0]["status"] == "success"
        assert logs[0]["recordsUpdated"] == 1

    def test_refreshLog_multipleEntries(self, tempDb, refresher):
        """测试多条刷新日志。"""
        insertPrediction(tempDb, "pred_001", status="verified", type="company_impact")

        refresher.refreshPredictionStats()
        refresher.refreshErrorTypeStats()

        logs = refresher.getRefreshLog()
        assert len(logs) >= 2

    def test_refreshLog_limit(self, tempDb, refresher):
        """测试日志数量限制。"""
        insertPrediction(tempDb, "pred_001", status="verified", type="company_impact")

        # 刷新多次
        for _ in range(5):
            refresher.refreshPredictionStats()

        logs = refresher.getRefreshLog(limit=3)
        assert len(logs) <= 3


# =============================================================================
# 测试 9：模块级便捷函数
# =============================================================================
class TestModuleLevelFunctions:
    """测试模块级便捷函数。"""

    def test_refreshAccuracyStats(self, tempDb):
        """测试模块级 refreshAccuracyStats。"""
        insertPrediction(tempDb, "pred_001", status="verified", type="company_impact")

        count = refreshAccuracyStats(period="weekly", dbPath=tempDb)
        assert count == 1

    def test_refreshAllAccuracyStats(self, tempDb):
        """测试模块级 refreshAllAccuracyStats。"""
        insertPrediction(tempDb, "pred_001", status="verified", type="company_impact")

        results = refreshAllAccuracyStats(dbPath=tempDb)
        assert "weeklyPrediction" in results
        assert "monthlyPrediction" in results
        assert "weeklyErrorType" in results
        assert "monthlyErrorType" in results

    def test_getAccuracyStats(self, tempDb):
        """测试模块级 getAccuracyStats。"""
        insertPrediction(tempDb, "pred_001", status="verified", type="company_impact")

        refreshAccuracyStats(period="weekly", dbPath=tempDb)
        stats = getAccuracyStats("company_impact", "weekly", dbPath=tempDb)
        assert len(stats) == 1

    def test_initAccuracyStatsTables(self, tempDb):
        """测试模块级 initAccuracyStatsTables。"""
        initAccuracyStatsTables(dbPath=tempDb)

        # 验证表已创建
        conn = sqlite3.connect(tempDb)
        try:
            cursor = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='prediction_accuracy_stats'"
            )
            assert cursor.fetchone() is not None
        finally:
            conn.close()


# =============================================================================
# 测试 10：常量验证
# =============================================================================
class TestConstants:
    """测试常量配置。"""

    def test_cronExpression(self):
        """测试 cron 表达式。"""
        assert DAILY_REFRESH_CRON == "0 2 * * *"

    def test_periodConstants(self):
        """测试周期常量。"""
        assert PERIOD_WEEKLY == "weekly"
        assert PERIOD_MONTHLY == "monthly"

    def test_validPeriods(self):
        """测试合法周期集合。"""
        assert PERIOD_WEEKLY in VALID_PERIODS
        assert PERIOD_MONTHLY in VALID_PERIODS
        assert len(VALID_PERIODS) == 2

    def test_refreshAll_returnsAllKeys(self, tempDb):
        """测试 refreshAll 返回所有键。"""
        results = refreshAllAccuracyStats(dbPath=tempDb)
        expectedKeys = {
            "weeklyPrediction", "monthlyPrediction",
            "weeklyErrorType", "monthlyErrorType",
        }
        assert set(results.keys()) == expectedKeys
