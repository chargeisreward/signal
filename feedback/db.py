"""
Layer 5 反馈闭环 — 反馈数据库初始化与连接管理。

职责：
  - 创建 Layer 5 反馈闭环所需的 5 张表
  - 提供连接管理与表结构初始化（幂等）
  - 使用 SQLite（与 report_engine 共享数据库，便于外键关联）

表结构：
  - feedback_records: 反馈记录表（预测验证结果 → 反馈动作）
  - source_accuracy_stats: 信源准确率统计表（物化视图，每日刷新）
  - reasoning_error_patterns: 推理错误模式表（按周期识别）
  - prompt_ab_tests: Prompt A/B 测试表（版本对比）
  - user_feedback: 用户反馈表（人工评分与评论）

与 report_engine 的关系：
  - feedback_records.predictionId → predictions.predictionId（外键）
  - user_feedback.reportId → reports.reportId（外键）
  - 共享同一个 SQLite 数据库文件

使用示例：
    from feedback.db import initFeedbackDb, getFeedbackDb

    initFeedbackDb()  # 初始化表结构（幂等）
    with getFeedbackDb() as conn:
        cursor = conn.execute("SELECT COUNT(*) FROM feedback_records")
        count = cursor.fetchone()[0]
"""

import json
import os
import sqlite3
from typing import Any, Dict, Optional

import structlog

logger = structlog.get_logger(__name__)


# =============================================================================
# 默认数据库路径（与 report_engine 共享同一数据库，便于外键关联）
# =============================================================================
DEFAULT_FEEDBACK_DB_PATH = os.environ.get(
    "FEEDBACK_DB_PATH",
    os.environ.get(
        "REPORT_DB_PATH",
        os.path.join(os.path.dirname(__file__), "..", "report_engine", "data", "reports.db"),
    ),
)


# =============================================================================
# 表结构定义（DDL）
# =============================================================================
SCHEMA_SQL = """
-- =============================================================================
-- 1. 反馈记录表（预测验证结果 → 反馈动作）
-- =============================================================================
CREATE TABLE IF NOT EXISTS feedback_records (
    feedbackId         TEXT PRIMARY KEY,               -- 如 "fb_001"
    predictionId       TEXT,                            -- 关联预测项（可空，非预测类反馈无此字段）
    feedbackType       TEXT NOT NULL,                   -- source/reasoning/graph/prompt
    targetSystem       TEXT NOT NULL,                   -- s3/kg/layer3
    targetId           TEXT,                            -- 信源ID/边ID/prompt版本
    action             TEXT NOT NULL,                   -- weight_adjust/prompt_iterate/edge_calibrate
    beforeValue        REAL,                            -- 调整前值
    afterValue         REAL,                            -- 调整后值
    reason             TEXT,                            -- 变更原因
    accuracyScore      REAL,                            -- 关联的预测准确度
    appliedAt          TEXT NOT NULL,                   -- 应用时间（ISO-8601）
    status             TEXT NOT NULL DEFAULT 'applied', -- applied/rolled_back/pending
    FOREIGN KEY (predictionId) REFERENCES predictions(predictionId)
);

CREATE INDEX IF NOT EXISTS idx_feedback_records_target ON feedback_records(targetSystem, targetId);
CREATE INDEX IF NOT EXISTS idx_feedback_records_type ON feedback_records(feedbackType, appliedAt DESC);
CREATE INDEX IF NOT EXISTS idx_feedback_records_prediction ON feedback_records(predictionId);

-- =============================================================================
-- 2. 信源准确率统计表（物化视图，每日/每周刷新）
-- =============================================================================
CREATE TABLE IF NOT EXISTS source_accuracy_stats (
    sourceId           TEXT NOT NULL,                   -- 信源 ID
    period             TEXT NOT NULL,                   -- weekly/monthly
    periodStart        TEXT NOT NULL,                   -- 周期起始日期（ISO-8601）
    periodEnd          TEXT NOT NULL,                   -- 周期结束日期
    totalPredictions   INTEGER NOT NULL DEFAULT 0,      -- 总预测数
    verifiedCount      INTEGER NOT NULL DEFAULT 0,      -- 已验证数
    falsifiedCount     INTEGER NOT NULL DEFAULT 0,      -- 已证伪数
    accuracyRate       REAL NOT NULL DEFAULT 0.0,       -- 准确率（0-1）
    avgConfidence      REAL,                             -- 平均置信度
    calculatedAt       TEXT NOT NULL,                   -- 计算时间
    PRIMARY KEY (sourceId, period, periodStart)
);

CREATE INDEX IF NOT EXISTS idx_source_stats_period ON source_accuracy_stats(period, periodStart DESC);
CREATE INDEX IF NOT EXISTS idx_source_stats_source ON source_accuracy_stats(sourceId, periodStart DESC);

-- =============================================================================
-- 3. 推理错误模式表（按周期识别错误模式）
-- =============================================================================
CREATE TABLE IF NOT EXISTS reasoning_error_patterns (
    patternId          INTEGER PRIMARY KEY AUTOINCREMENT,
    periodStart        TEXT NOT NULL,                   -- 周期起始日期
    periodEnd          TEXT NOT NULL,                   -- 周期结束日期
    errorType          TEXT NOT NULL,                   -- direction/magnitude_over/magnitude_under/timing_early/timing_late
    count              INTEGER NOT NULL DEFAULT 0,      -- 出现次数
    commonFactor       TEXT,                            -- 共同因素描述
    examples           TEXT,                            -- 示例（JSON 数组）
    recommendations    TEXT,                            -- 改进建议（JSON 数组）
    createdAt          TEXT NOT NULL                    -- 创建时间
);

CREATE INDEX IF NOT EXISTS idx_error_patterns_period ON reasoning_error_patterns(periodStart DESC);
CREATE INDEX IF NOT EXISTS idx_error_patterns_type ON reasoning_error_patterns(errorType, periodStart DESC);

-- =============================================================================
-- 4. Prompt A/B 测试表（版本对比）
-- =============================================================================
CREATE TABLE IF NOT EXISTS prompt_ab_tests (
    testId             TEXT PRIMARY KEY,                -- 如 "abt_001"
    promptType         TEXT NOT NULL,                   -- supply_demand/tech_roadmap/impact/company
    controlVersion     TEXT NOT NULL,                   -- 对照组版本
    treatmentVersion   TEXT NOT NULL,                   -- 实验组版本
    trafficSplit       REAL NOT NULL DEFAULT 0.2,       -- 流量分配比例（0-1）
    startTime          TEXT NOT NULL,                   -- 开始时间
    endTime            TEXT,                            -- 结束时间
    controlAccuracy    REAL,                            -- 对照组准确率
    treatmentAccuracy  REAL,                            -- 实验组准确率
    controlSampleSize  INTEGER,                         -- 对照组样本量
    treatmentSampleSize INTEGER,                        -- 实验组样本量
    result             TEXT,                            -- activated/deprecated/continue/insufficient
    decidedAt          TEXT                             -- 决策时间
);

CREATE INDEX IF NOT EXISTS idx_ab_tests_prompt ON prompt_ab_tests(promptType, startTime DESC);
CREATE INDEX IF NOT EXISTS idx_ab_tests_result ON prompt_ab_tests(result, startTime DESC);

-- =============================================================================
-- 5. 用户反馈表（人工评分与评论）
-- =============================================================================
CREATE TABLE IF NOT EXISTS user_feedback (
    feedbackId         TEXT PRIMARY KEY,                -- 如 "uf_001"
    reportId           TEXT,                            -- 关联报告（可空）
    userId             TEXT NOT NULL,                   -- 用户 ID
    feedbackType       TEXT NOT NULL,                   -- rating/comment/issue/suggestion
    rating             INTEGER,                         -- 评分（1-5）
    comments           TEXT,                            -- 文字评论
    specificIssues     TEXT,                            -- 具体问题（JSON 数组）
    submittedAt        TEXT NOT NULL,                   -- 提交时间
    FOREIGN KEY (reportId) REFERENCES reports(reportId)
);

CREATE INDEX IF NOT EXISTS idx_user_feedback_report ON user_feedback(reportId, submittedAt DESC);
CREATE INDEX IF NOT EXISTS idx_user_feedback_user ON user_feedback(userId, submittedAt DESC);
CREATE INDEX IF NOT EXISTS idx_user_feedback_type ON user_feedback(feedbackType, submittedAt DESC);

-- =============================================================================
-- 6. 财报日历表（监控重要产业链上市公司的财报发布日期）
-- =============================================================================
CREATE TABLE IF NOT EXISTS earnings_calendar (
    eventId        TEXT PRIMARY KEY,                -- 如 "earn_001"
    company        TEXT NOT NULL,                   -- 公司名称
    ticker         TEXT,                            -- 股票代码
    reportDate     TEXT NOT NULL,                   -- 财报发布日期（ISO-8601）
    quarter        TEXT,                            -- 季度（如 "Q1 2026"）
    fiscalYear     INTEGER,                         -- 财年
    status         TEXT NOT NULL DEFAULT 'upcoming', -- upcoming/reported/cancelled
    actualRevenue  REAL,                            -- 实际营收（亿美元）
    actualEps      REAL,                            -- 实际 EPS
    actualGrowth   REAL,                            -- 实际同比增长率（%）
    fetchedAt      TEXT NOT NULL                    -- 抓取时间
);

CREATE INDEX IF NOT EXISTS idx_earnings_calendar_date ON earnings_calendar(reportDate DESC);
CREATE INDEX IF NOT EXISTS idx_earnings_calendar_company ON earnings_calendar(company, reportDate DESC);
CREATE INDEX IF NOT EXISTS idx_earnings_calendar_status ON earnings_calendar(status, reportDate DESC);
"""


# =============================================================================
# 初始化与连接管理
# =============================================================================
def initFeedbackDb(dbPath: Optional[str] = None) -> str:
    """
    初始化反馈数据库表结构（幂等）。

    会先调用 report_engine.initDb() 确保 reports/predictions 表存在（外键依赖），
    然后创建 Layer 5 的 5 张反馈表。

    Args:
        dbPath: 数据库路径（默认使用 DEFAULT_FEEDBACK_DB_PATH）

    Returns:
        str: 实际使用的数据库路径
    """
    actualPath = dbPath or DEFAULT_FEEDBACK_DB_PATH

    # 确保目录存在
    dbDir = os.path.dirname(actualPath)
    if dbDir and not os.path.exists(dbDir):
        os.makedirs(dbDir, exist_ok=True)

    # 先初始化 report_engine 的表（外键依赖）
    from report_engine.db import initDb

    initDb(actualPath)

    # 再创建 Layer 5 的反馈表
    conn = sqlite3.connect(actualPath)
    try:
        conn.executescript(SCHEMA_SQL)
        conn.commit()

        # 迁移：为 predictions 表添加 sourceId 列（如果不存在）
        _migratePredictionsSourceId(conn)

        # 迁移：为 predictions 表添加 pathId 列（如果不存在）
        _migratePredictionsPathId(conn)

        # 迁移：为 predictions 表添加 conflictingPredictionId 列（如果不存在）
        _migratePredictionsConflictingId(conn)

        logger.info("feedback_db_initialized", dbPath=actualPath)
    finally:
        conn.close()

    return actualPath


def _migratePredictionsSourceId(conn: sqlite3.Connection) -> None:
    """迁移：为 predictions 表添加 sourceId 列（如果不存在）。

    Args:
        conn: 数据库连接
    """
    # 检查 predictions 表是否有 sourceId 列
    cursor = conn.execute("PRAGMA table_info(predictions)")
    columns = {row[1] for row in cursor.fetchall()}
    if "sourceId" not in columns:
        conn.execute("ALTER TABLE predictions ADD COLUMN sourceId TEXT")
        conn.commit()
        logger.info("migration_applied", migration="add_predictions_sourceId")


def _migratePredictionsPathId(conn: sqlite3.Connection) -> None:
    """迁移：为 predictions 表添加 pathId 列（如果不存在）。

    用于图谱反馈通道关联预测与 KG 传导路径。

    Args:
        conn: 数据库连接
    """
    cursor = conn.execute("PRAGMA table_info(predictions)")
    columns = {row[1] for row in cursor.fetchall()}
    if "pathId" not in columns:
        conn.execute("ALTER TABLE predictions ADD COLUMN pathId TEXT")
        conn.commit()
        logger.info("migration_applied", migration="add_predictions_pathId")


def _migratePredictionsConflictingId(conn: sqlite3.Connection) -> None:
    """迁移：为 predictions 表添加 conflictingPredictionId 列（如果不存在）。

    用于关联对立预测，实现双向跳转。当不同信源对同一指标预测差异大或方向相反时，
    提取为2条预测并互设 conflictingPredictionId。

    Args:
        conn: 数据库连接
    """
    cursor = conn.execute("PRAGMA table_info(predictions)")
    columns = {row[1] for row in cursor.fetchall()}
    if "conflictingPredictionId" not in columns:
        conn.execute("ALTER TABLE predictions ADD COLUMN conflictingPredictionId TEXT")
        conn.commit()
        logger.info("migration_applied", migration="add_predictions_conflictingPredictionId")


def getFeedbackDb(dbPath: Optional[str] = None) -> sqlite3.Connection:
    """
    获取反馈数据库连接。

    Args:
        dbPath: 数据库路径（默认使用 DEFAULT_FEEDBACK_DB_PATH）

    Returns:
        sqlite3.Connection: 数据库连接（启用外键 + Row factory）
    """
    actualPath = dbPath or DEFAULT_FEEDBACK_DB_PATH
    conn = sqlite3.connect(actualPath)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def dropAllFeedbackTables(dbPath: Optional[str] = None) -> None:
    """
    删除所有反馈表（仅用于测试）。

    Args:
        dbPath: 数据库路径
    """
    actualPath = dbPath or DEFAULT_FEEDBACK_DB_PATH
    conn = sqlite3.connect(actualPath)
    try:
        tables = [
            "feedback_records",
            "source_accuracy_stats",
            "reasoning_error_patterns",
            "prompt_ab_tests",
            "user_feedback",
        ]
        for table in tables:
            conn.execute(f"DROP TABLE IF EXISTS {table}")
        # 删除索引
        conn.execute("DROP INDEX IF EXISTS idx_feedback_records_target")
        conn.execute("DROP INDEX IF EXISTS idx_feedback_records_type")
        conn.execute("DROP INDEX IF EXISTS idx_feedback_records_prediction")
        conn.execute("DROP INDEX IF EXISTS idx_source_stats_period")
        conn.execute("DROP INDEX IF EXISTS idx_source_stats_source")
        conn.execute("DROP INDEX IF EXISTS idx_error_patterns_period")
        conn.execute("DROP INDEX IF EXISTS idx_error_patterns_type")
        conn.execute("DROP INDEX IF EXISTS idx_ab_tests_prompt")
        conn.execute("DROP INDEX IF EXISTS idx_ab_tests_result")
        conn.execute("DROP INDEX IF EXISTS idx_user_feedback_report")
        conn.execute("DROP INDEX IF EXISTS idx_user_feedback_user")
        conn.execute("DROP INDEX IF EXISTS idx_user_feedback_type")
        conn.commit()
        logger.info("feedback_tables_dropped", dbPath=actualPath)
    finally:
        conn.close()


# =============================================================================
# JSON 辅助函数（SQLite 不支持 JSONB，用 TEXT 存储 JSON）
# =============================================================================
def dumpsJson(obj: Any) -> str:
    """
    将对象序列化为 JSON 字符串。

    Args:
        obj: 待序列化对象

    Returns:
        str: JSON 字符串
    """
    return json.dumps(obj, ensure_ascii=False)


def loadsJson(s: Optional[str]) -> Any:
    """
    从 JSON 字符串反序列化对象。

    Args:
        s: JSON 字符串（None 返回 None）

    Returns:
        Any: 反序列化对象
    """
    if not s:
        return None
    try:
        return json.loads(s)
    except (json.JSONDecodeError, TypeError):
        return None
