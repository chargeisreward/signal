"""
Layer 5 反馈闭环 — T11.1 反馈数据库表结构测试。

覆盖：
  - TestFeedbackDbInit: 数据库初始化（幂等性 + 表创建）
  - TestFeedbackRecords: feedback_records 表 CRUD + 外键
  - TestSourceAccuracyStats: source_accuracy_stats 表 CRUD + 主键
  - TestReasoningErrorPatterns: reasoning_error_patterns 表 CRUD + JSON
  - TestPromptAbTests: prompt_ab_tests 表 CRUD
  - TestUserFeedback: user_feedback 表 CRUD + 外键
  - TestSchemaIntegrity: 索引 + 外键完整性
"""

import os
import sqlite3
import tempfile
from typing import Dict

import pytest

from feedback.db import (
    DEFAULT_FEEDBACK_DB_PATH,
    SCHEMA_SQL,
    dropAllFeedbackTables,
    dumpsJson,
    getFeedbackDb,
    initFeedbackDb,
    loadsJson,
)


# =============================================================================
# 辅助函数
# =============================================================================
def insertTestReport(dbPath: str, reportId: str = "rpt_fb_001") -> None:
    """插入测试报告（满足 user_feedback 外键约束）。"""
    from report_engine.db import getDb, initDb

    initDb(dbPath)
    conn = getDb(dbPath)
    try:
        conn.execute(
            """
            INSERT OR IGNORE INTO reports
            (reportId, reportType, title, markdown, deltas, overallScore, overallConfidence, templateVersion, generatedAt)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (reportId, "daily", "Test Report", "# Test", "{}", 80.0, 0.7, "1.0", "2026-06-22T10:00:00Z"),
        )
        conn.commit()
    finally:
        conn.close()


def insertTestPrediction(dbPath: str, predictionId: str = "pred_fb_001") -> None:
    """插入测试预测项（满足 feedback_records 外键约束）。"""
    from report_engine.db import getDb, initDb

    initDb(dbPath)
    # 先插入 report（predictions 外键依赖 reports）
    insertTestReport(dbPath, "rpt_fb_001")

    conn = getDb(dbPath)
    try:
        conn.execute(
            """
            INSERT OR IGNORE INTO predictions
            (predictionId, reportId, type, prediction, direction, predictedTiming, confidence,
             verificationMethod, status, expiresAt, createdAt)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                predictionId,
                "rpt_fb_001",
                "company_impact",
                "NVDA 营收增长 15%",
                "up",
                "2026 Q3",
                0.85,
                "财报数据",
                "pending",
                "2026-09-30T00:00:00Z",
                "2026-06-22T10:00:00Z",
            ),
        )
        conn.commit()
    finally:
        conn.close()


# =============================================================================
# 测试 1：数据库初始化
# =============================================================================
class TestFeedbackDbInit:
    """测试反馈数据库初始化。"""

    def test_initFeedbackDb_createsAllTables(self, tmp_path):
        """测试初始化创建所有 5 张表。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)

        conn = getFeedbackDb(dbPath)
        try:
            tables = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            ).fetchall()
            tableNames = {row["name"] for row in tables}

            assert "feedback_records" in tableNames
            assert "source_accuracy_stats" in tableNames
            assert "reasoning_error_patterns" in tableNames
            assert "prompt_ab_tests" in tableNames
            assert "user_feedback" in tableNames
            # report_engine 的表也应存在
            assert "reports" in tableNames
            assert "predictions" in tableNames
        finally:
            conn.close()

    def test_initFeedbackDb_isIdempotent(self, tmp_path):
        """测试初始化幂等性（多次调用不报错）。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)
        initFeedbackDb(dbPath)  # 第二次不应报错
        initFeedbackDb(dbPath)  # 第三次也不报错

        conn = getFeedbackDb(dbPath)
        try:
            count = conn.execute("SELECT COUNT(*) as cnt FROM feedback_records").fetchone()["cnt"]
            assert count == 0
        finally:
            conn.close()

    def test_initFeedbackDb_createsIndexes(self, tmp_path):
        """测试创建索引。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)

        conn = getFeedbackDb(dbPath)
        try:
            indexes = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND name LIKE 'idx_%' ORDER BY name"
            ).fetchall()
            indexNames = {row["name"] for row in indexes}

            # feedback_records 索引
            assert "idx_feedback_records_target" in indexNames
            assert "idx_feedback_records_type" in indexNames
            assert "idx_feedback_records_prediction" in indexNames

            # source_accuracy_stats 索引
            assert "idx_source_stats_period" in indexNames
            assert "idx_source_stats_source" in indexNames

            # reasoning_error_patterns 索引
            assert "idx_error_patterns_period" in indexNames
            assert "idx_error_patterns_type" in indexNames

            # prompt_ab_tests 索引
            assert "idx_ab_tests_prompt" in indexNames
            assert "idx_ab_tests_result" in indexNames

            # user_feedback 索引
            assert "idx_user_feedback_report" in indexNames
            assert "idx_user_feedback_user" in indexNames
            assert "idx_user_feedback_type" in indexNames
        finally:
            conn.close()

    def test_initFeedbackDb_defaultPath(self, tmp_path):
        """测试默认路径初始化。"""
        # 使用临时目录覆盖默认路径
        dbPath = str(tmp_path / "default.db")
        initFeedbackDb(dbPath)

        assert os.path.exists(dbPath)

    def test_initFeedbackDb_createsDirectory(self, tmp_path):
        """测试自动创建目录。"""
        dbPath = str(tmp_path / "subdir" / "nested" / "test.db")
        initFeedbackDb(dbPath)

        assert os.path.exists(dbPath)

    def test_dropAllFeedbackTables(self, tmp_path):
        """测试删除所有反馈表。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)

        dropAllFeedbackTables(dbPath)

        conn = getFeedbackDb(dbPath)
        try:
            tables = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'feedback%' OR name LIKE 'source%' OR name LIKE 'reasoning%' OR name LIKE 'prompt_ab%' OR name LIKE 'user_feedback%'"
            ).fetchall()
            tableNames = {row["name"] for row in tables}
            assert len(tableNames) == 0
        finally:
            conn.close()


# =============================================================================
# 测试 2：feedback_records 表
# =============================================================================
class TestFeedbackRecords:
    """测试反馈记录表。"""

    def test_insert_feedbackRecord(self, tmp_path):
        """测试插入反馈记录。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)
        insertTestPrediction(dbPath, "pred_fb_001")

        conn = getFeedbackDb(dbPath)
        try:
            conn.execute(
                """
                INSERT INTO feedback_records
                (feedbackId, predictionId, feedbackType, targetSystem, targetId,
                 action, beforeValue, afterValue, reason, accuracyScore, appliedAt, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "fb_001", "pred_fb_001", "source", "s3", "src_reuters",
                    "weight_adjust", 0.8, 0.6, "准确率低于 50%", 0.45,
                    "2026-06-22T10:00:00Z", "applied",
                ),
            )
            conn.commit()

            row = conn.execute(
                "SELECT * FROM feedback_records WHERE feedbackId = ?",
                ("fb_001",),
            ).fetchone()

            assert row is not None
            assert row["feedbackType"] == "source"
            assert row["targetSystem"] == "s3"
            assert row["action"] == "weight_adjust"
            assert row["beforeValue"] == 0.8
            assert row["afterValue"] == 0.6
            assert row["status"] == "applied"
        finally:
            conn.close()

    def test_feedbackRecord_foreignKeyPrediction(self, tmp_path):
        """测试 feedback_records.predictionId 外键约束。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)

        conn = getFeedbackDb(dbPath)
        try:
            # 插入不存在的 predictionId 应失败
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    """
                    INSERT INTO feedback_records
                    (feedbackId, predictionId, feedbackType, targetSystem, action, appliedAt)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    ("fb_002", "pred_nonexistent", "source", "s3", "weight_adjust", "2026-06-22T10:00:00Z"),
                )
                conn.commit()
        finally:
            conn.close()

    def test_feedbackRecord_nullablePredictionId(self, tmp_path):
        """测试 predictionId 可为空（非预测类反馈）。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)

        conn = getFeedbackDb(dbPath)
        try:
            conn.execute(
                """
                INSERT INTO feedback_records
                (feedbackId, predictionId, feedbackType, targetSystem, targetId,
                 action, appliedAt, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ("fb_003", None, "prompt", "layer3", "supply_demand_v1.2",
                 "prompt_iterate", "2026-06-22T10:00:00Z", "applied"),
            )
            conn.commit()

            row = conn.execute(
                "SELECT * FROM feedback_records WHERE feedbackId = ?",
                ("fb_003",),
            ).fetchone()

            assert row is not None
            assert row["predictionId"] is None
        finally:
            conn.close()

    def test_feedbackRecord_defaultStatus(self, tmp_path):
        """测试 status 默认值为 'applied'。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)

        conn = getFeedbackDb(dbPath)
        try:
            conn.execute(
                """
                INSERT INTO feedback_records
                (feedbackId, feedbackType, targetSystem, action, appliedAt)
                VALUES (?, ?, ?, ?, ?)
                """,
                ("fb_004", "source", "s3", "weight_adjust", "2026-06-22T10:00:00Z"),
            )
            conn.commit()

            row = conn.execute(
                "SELECT status FROM feedback_records WHERE feedbackId = ?",
                ("fb_004",),
            ).fetchone()

            assert row["status"] == "applied"
        finally:
            conn.close()


# =============================================================================
# 测试 3：source_accuracy_stats 表
# =============================================================================
class TestSourceAccuracyStats:
    """测试信源准确率统计表。"""

    def test_insert_sourceStat(self, tmp_path):
        """测试插入信源准确率统计。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)

        conn = getFeedbackDb(dbPath)
        try:
            conn.execute(
                """
                INSERT INTO source_accuracy_stats
                (sourceId, period, periodStart, periodEnd, totalPredictions,
                 verifiedCount, falsifiedCount, accuracyRate, avgConfidence, calculatedAt)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "src_reuters", "weekly", "2026-06-16", "2026-06-22",
                    20, 15, 5, 0.75, 0.78, "2026-06-22T10:00:00Z",
                ),
            )
            conn.commit()

            row = conn.execute(
                "SELECT * FROM source_accuracy_stats WHERE sourceId = ? AND period = ? AND periodStart = ?",
                ("src_reuters", "weekly", "2026-06-16"),
            ).fetchone()

            assert row is not None
            assert row["accuracyRate"] == 0.75
            assert row["totalPredictions"] == 20
            assert row["verifiedCount"] == 15
        finally:
            conn.close()

    def test_sourceStat_compositePrimaryKey(self, tmp_path):
        """测试复合主键（sourceId + period + periodStart）。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)

        conn = getFeedbackDb(dbPath)
        try:
            # 同一信源同一周期不同 periodStart 可插入
            conn.execute(
                """
                INSERT INTO source_accuracy_stats
                (sourceId, period, periodStart, periodEnd, totalPredictions, calculatedAt)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                ("src_reuters", "weekly", "2026-06-16", "2026-06-22", 10, "2026-06-22T10:00:00Z"),
            )
            conn.execute(
                """
                INSERT INTO source_accuracy_stats
                (sourceId, period, periodStart, periodEnd, totalPredictions, calculatedAt)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                ("src_reuters", "weekly", "2026-06-23", "2026-06-29", 12, "2026-06-29T10:00:00Z"),
            )
            conn.commit()

            rows = conn.execute(
                "SELECT * FROM source_accuracy_stats WHERE sourceId = ? ORDER BY periodStart",
                ("src_reuters",),
            ).fetchall()
            assert len(rows) == 2

            # 同一主键重复插入应失败
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    """
                    INSERT INTO source_accuracy_stats
                    (sourceId, period, periodStart, periodEnd, totalPredictions, calculatedAt)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    ("src_reuters", "weekly", "2026-06-16", "2026-06-22", 10, "2026-06-22T10:00:00Z"),
                )
        finally:
            conn.close()

    def test_sourceStat_defaults(self, tmp_path):
        """测试默认值。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)

        conn = getFeedbackDb(dbPath)
        try:
            conn.execute(
                """
                INSERT INTO source_accuracy_stats
                (sourceId, period, periodStart, periodEnd, calculatedAt)
                VALUES (?, ?, ?, ?, ?)
                """,
                ("src_test", "monthly", "2026-06-01", "2026-06-30", "2026-06-30T10:00:00Z"),
            )
            conn.commit()

            row = conn.execute(
                "SELECT * FROM source_accuracy_stats WHERE sourceId = ?",
                ("src_test",),
            ).fetchone()

            assert row["totalPredictions"] == 0
            assert row["verifiedCount"] == 0
            assert row["falsifiedCount"] == 0
            assert row["accuracyRate"] == 0.0
            assert row["avgConfidence"] is None
        finally:
            conn.close()


# =============================================================================
# 测试 4：reasoning_error_patterns 表
# =============================================================================
class TestReasoningErrorPatterns:
    """测试推理错误模式表。"""

    def test_insert_errorPattern(self, tmp_path):
        """测试插入错误模式。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)

        examples = dumpsJson([
            {"predictionId": "pred_001", "error": "方向预测错误"},
            {"predictionId": "pred_002", "error": "方向预测错误"},
        ])
        recommendations = dumpsJson(["增加市场情绪因子", "调整方向判断阈值"])

        conn = getFeedbackDb(dbPath)
        try:
            conn.execute(
                """
                INSERT INTO reasoning_error_patterns
                (periodStart, periodEnd, errorType, count, commonFactor, examples, recommendations, createdAt)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "2026-06-01", "2026-06-30", "direction", 8,
                    "供需预测中方向错误集中", examples, recommendations,
                    "2026-06-30T10:00:00Z",
                ),
            )
            conn.commit()

            row = conn.execute(
                "SELECT * FROM reasoning_error_patterns WHERE errorType = ?",
                ("direction",),
            ).fetchone()

            assert row is not None
            assert row["count"] == 8
            assert row["errorType"] == "direction"

            # 验证 JSON 字段
            examplesParsed = loadsJson(row["examples"])
            assert len(examplesParsed) == 2
            assert examplesParsed[0]["predictionId"] == "pred_001"

            recommendationsParsed = loadsJson(row["recommendations"])
            assert len(recommendationsParsed) == 2
        finally:
            conn.close()

    def test_errorPattern_autoIncrement(self, tmp_path):
        """测试 patternId 自增。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)

        conn = getFeedbackDb(dbPath)
        try:
            for i in range(3):
                conn.execute(
                    """
                    INSERT INTO reasoning_error_patterns
                    (periodStart, periodEnd, errorType, count, createdAt)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    ("2026-06-01", "2026-06-30", "direction", i + 1, "2026-06-30T10:00:00Z"),
                )
            conn.commit()

            rows = conn.execute(
                "SELECT patternId FROM reasoning_error_patterns ORDER BY patternId"
            ).fetchall()

            ids = [row["patternId"] for row in rows]
            assert ids[0] < ids[1] < ids[2]
        finally:
            conn.close()

    def test_errorPattern_jsonNullable(self, tmp_path):
        """测试 JSON 字段可为空。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)

        conn = getFeedbackDb(dbPath)
        try:
            conn.execute(
                """
                INSERT INTO reasoning_error_patterns
                (periodStart, periodEnd, errorType, count, createdAt)
                VALUES (?, ?, ?, ?, ?)
                """,
                ("2026-06-01", "2026-06-30", "timing_early", 3, "2026-06-30T10:00:00Z"),
            )
            conn.commit()

            row = conn.execute(
                "SELECT * FROM reasoning_error_patterns WHERE errorType = ?",
                ("timing_early",),
            ).fetchone()

            assert row["commonFactor"] is None
            assert row["examples"] is None
            assert row["recommendations"] is None
        finally:
            conn.close()


# =============================================================================
# 测试 5：prompt_ab_tests 表
# =============================================================================
class TestPromptAbTests:
    """测试 Prompt A/B 测试表。"""

    def test_insert_abTest(self, tmp_path):
        """测试插入 A/B 测试。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)

        conn = getFeedbackDb(dbPath)
        try:
            conn.execute(
                """
                INSERT INTO prompt_ab_tests
                (testId, promptType, controlVersion, treatmentVersion, trafficSplit,
                 startTime, endTime, controlAccuracy, treatmentAccuracy,
                 controlSampleSize, treatmentSampleSize, result, decidedAt)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "abt_001", "supply_demand", "v1.0", "v1.1", 0.2,
                    "2026-06-01T00:00:00Z", "2026-06-30T00:00:00Z",
                    0.65, 0.78, 50, 50, "activated", "2026-06-30T10:00:00Z",
                ),
            )
            conn.commit()

            row = conn.execute(
                "SELECT * FROM prompt_ab_tests WHERE testId = ?",
                ("abt_001",),
            ).fetchone()

            assert row is not None
            assert row["promptType"] == "supply_demand"
            assert row["controlVersion"] == "v1.0"
            assert row["treatmentVersion"] == "v1.1"
            assert row["trafficSplit"] == 0.2
            assert row["result"] == "activated"
        finally:
            conn.close()

    def test_abTest_defaultTrafficSplit(self, tmp_path):
        """测试 trafficSplit 默认值为 0.2。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)

        conn = getFeedbackDb(dbPath)
        try:
            conn.execute(
                """
                INSERT INTO prompt_ab_tests
                (testId, promptType, controlVersion, treatmentVersion, startTime)
                VALUES (?, ?, ?, ?, ?)
                """,
                ("abt_002", "tech_roadmap", "v1.0", "v1.1", "2026-06-01T00:00:00Z"),
            )
            conn.commit()

            row = conn.execute(
                "SELECT trafficSplit FROM prompt_ab_tests WHERE testId = ?",
                ("abt_002",),
            ).fetchone()

            assert row["trafficSplit"] == 0.2
        finally:
            conn.close()

    def test_abTest_nullableEndFields(self, tmp_path):
        """测试结束字段可为空（测试进行中）。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)

        conn = getFeedbackDb(dbPath)
        try:
            conn.execute(
                """
                INSERT INTO prompt_ab_tests
                (testId, promptType, controlVersion, treatmentVersion, startTime)
                VALUES (?, ?, ?, ?, ?)
                """,
                ("abt_003", "impact", "v1.0", "v1.1", "2026-06-01T00:00:00Z"),
            )
            conn.commit()

            row = conn.execute(
                "SELECT * FROM prompt_ab_tests WHERE testId = ?",
                ("abt_003",),
            ).fetchone()

            assert row["endTime"] is None
            assert row["controlAccuracy"] is None
            assert row["treatmentAccuracy"] is None
            assert row["result"] is None
            assert row["decidedAt"] is None
        finally:
            conn.close()


# =============================================================================
# 测试 6：user_feedback 表
# =============================================================================
class TestUserFeedback:
    """测试用户反馈表。"""

    def test_insert_userFeedback(self, tmp_path):
        """测试插入用户反馈。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)
        insertTestReport(dbPath, "rpt_fb_001")

        specificIssues = dumpsJson(["数据过时", "缺少图表"])

        conn = getFeedbackDb(dbPath)
        try:
            conn.execute(
                """
                INSERT INTO user_feedback
                (feedbackId, reportId, userId, feedbackType, rating, comments, specificIssues, submittedAt)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "uf_001", "rpt_fb_001", "user_001", "rating", 4,
                    "报告质量不错，但部分数据需要更新", specificIssues,
                    "2026-06-22T10:00:00Z",
                ),
            )
            conn.commit()

            row = conn.execute(
                "SELECT * FROM user_feedback WHERE feedbackId = ?",
                ("uf_001",),
            ).fetchone()

            assert row is not None
            assert row["userId"] == "user_001"
            assert row["rating"] == 4
            assert row["feedbackType"] == "rating"

            issues = loadsJson(row["specificIssues"])
            assert len(issues) == 2
        finally:
            conn.close()

    def test_userFeedback_foreignKeyReport(self, tmp_path):
        """测试 user_feedback.reportId 外键约束。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)

        conn = getFeedbackDb(dbPath)
        try:
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    """
                    INSERT INTO user_feedback
                    (feedbackId, reportId, userId, feedbackType, submittedAt)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    ("uf_002", "rpt_nonexistent", "user_001", "comment", "2026-06-22T10:00:00Z"),
                )
                conn.commit()
        finally:
            conn.close()

    def test_userFeedback_nullableReportId(self, tmp_path):
        """测试 reportId 可为空（非报告相关反馈）。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)

        conn = getFeedbackDb(dbPath)
        try:
            conn.execute(
                """
                INSERT INTO user_feedback
                (feedbackId, reportId, userId, feedbackType, comments, submittedAt)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                ("uf_003", None, "user_001", "suggestion", "希望增加周报推送", "2026-06-22T10:00:00Z"),
            )
            conn.commit()

            row = conn.execute(
                "SELECT * FROM user_feedback WHERE feedbackId = ?",
                ("uf_003",),
            ).fetchone()

            assert row["reportId"] is None
        finally:
            conn.close()


# =============================================================================
# 测试 7：Schema 完整性
# =============================================================================
class TestSchemaIntegrity:
    """测试 Schema 完整性。"""

    def test_allFeedbackTypesSupported(self, tmp_path):
        """测试支持所有反馈类型。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)

        conn = getFeedbackDb(dbPath)
        try:
            feedbackTypes = ["source", "reasoning", "graph", "prompt"]
            for i, ft in enumerate(feedbackTypes):
                conn.execute(
                    """
                    INSERT INTO feedback_records
                    (feedbackId, feedbackType, targetSystem, action, appliedAt)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (f"fb_type_{i}", ft, "s3", "weight_adjust", "2026-06-22T10:00:00Z"),
                )
            conn.commit()

            rows = conn.execute(
                "SELECT DISTINCT feedbackType FROM feedback_records ORDER BY feedbackType"
            ).fetchall()
            types = {row["feedbackType"] for row in rows}
            assert types == set(feedbackTypes)
        finally:
            conn.close()

    def test_allErrorTypesSupported(self, tmp_path):
        """测试支持所有错误类型。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)

        conn = getFeedbackDb(dbPath)
        try:
            errorTypes = ["direction", "magnitude_over", "magnitude_under", "timing_early", "timing_late"]
            for i, et in enumerate(errorTypes):
                conn.execute(
                    """
                    INSERT INTO reasoning_error_patterns
                    (periodStart, periodEnd, errorType, count, createdAt)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    ("2026-06-01", "2026-06-30", et, i + 1, "2026-06-30T10:00:00Z"),
                )
            conn.commit()

            rows = conn.execute(
                "SELECT DISTINCT errorType FROM reasoning_error_patterns ORDER BY errorType"
            ).fetchall()
            types = {row["errorType"] for row in rows}
            assert types == set(errorTypes)
        finally:
            conn.close()

    def test_allAbTestResultsSupported(self, tmp_path):
        """测试支持所有 A/B 测试结果。"""
        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)

        conn = getFeedbackDb(dbPath)
        try:
            results = ["activated", "deprecated", "continue", "insufficient"]
            for i, r in enumerate(results):
                conn.execute(
                    """
                    INSERT INTO prompt_ab_tests
                    (testId, promptType, controlVersion, treatmentVersion, startTime, result)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (f"abt_res_{i}", "supply_demand", "v1.0", "v1.1", "2026-06-01T00:00:00Z", r),
                )
            conn.commit()

            rows = conn.execute(
                "SELECT DISTINCT result FROM prompt_ab_tests WHERE result IS NOT NULL ORDER BY result"
            ).fetchall()
            actualResults = {row["result"] for row in rows}
            assert actualResults == set(results)
        finally:
            conn.close()

    def test_jsonHelpers(self):
        """测试 JSON 辅助函数。"""
        # dumpsJson
        assert dumpsJson({"a": 1}) == '{"a": 1}'
        assert dumpsJson([1, 2, 3]) == "[1, 2, 3]"
        assert dumpsJson("中文") == '"中文"'

        # loadsJson
        assert loadsJson('{"a": 1}') == {"a": 1}
        assert loadsJson("[1, 2, 3]") == [1, 2, 3]
        assert loadsJson(None) is None
        assert loadsJson("") is None
        assert loadsJson("invalid json") is None  # 解析失败返回 None

    def test_schemaSqlContainsAllTables(self):
        """测试 SCHEMA_SQL 包含所有 5 张表。"""
        assert "CREATE TABLE IF NOT EXISTS feedback_records" in SCHEMA_SQL
        assert "CREATE TABLE IF NOT EXISTS source_accuracy_stats" in SCHEMA_SQL
        assert "CREATE TABLE IF NOT EXISTS reasoning_error_patterns" in SCHEMA_SQL
        assert "CREATE TABLE IF NOT EXISTS prompt_ab_tests" in SCHEMA_SQL
        assert "CREATE TABLE IF NOT EXISTS user_feedback" in SCHEMA_SQL

    def test_schemaSqlContainsAllIndexes(self):
        """测试 SCHEMA_SQL 包含所有索引。"""
        expectedIndexes = [
            "idx_feedback_records_target",
            "idx_feedback_records_type",
            "idx_feedback_records_prediction",
            "idx_source_stats_period",
            "idx_source_stats_source",
            "idx_error_patterns_period",
            "idx_error_patterns_type",
            "idx_ab_tests_prompt",
            "idx_ab_tests_result",
            "idx_user_feedback_report",
            "idx_user_feedback_user",
            "idx_user_feedback_type",
        ]
        for idx in expectedIndexes:
            assert idx in SCHEMA_SQL, f"SCHEMA_SQL 缺少索引: {idx}"
