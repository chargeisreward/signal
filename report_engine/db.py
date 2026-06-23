"""
Layer 4 报告引擎 — 数据库初始化模块。

职责：
  - 创建报告引擎所需的 4 张表（reports/predictions/deliveries/subscribers）
  - 提供连接管理与表结构初始化
  - 使用 SQLite（轻量、零依赖、便于测试）

表结构：
  - reports: 报告主表（reportId/reportType/title/markdown/deltas/...）
  - predictions: 预测项表（从报告提取的可验证预测）
  - report_deliveries: 推送记录表
  - subscribers: 订阅者表

使用示例：
    from report_engine.db import initDb, getDb

    initDb()  # 初始化表结构（幂等）
    with getDb() as conn:
        cursor = conn.execute("SELECT COUNT(*) FROM reports")
        count = cursor.fetchone()[0]
"""

import json
import os
import sqlite3
from typing import Any, Dict, List, Optional

import structlog

logger = structlog.get_logger(__name__)

# =============================================================================
# 默认数据库路径（可通过环境变量 REPORT_DB_PATH 覆盖）
# =============================================================================
DEFAULT_DB_PATH = os.environ.get(
    "REPORT_DB_PATH",
    os.path.join(os.path.dirname(__file__), "data", "reports.db"),
)


# =============================================================================
# 表结构定义（DDL）
# =============================================================================
SCHEMA_SQL = """
-- =============================================================================
-- 报告主表
-- =============================================================================
CREATE TABLE IF NOT EXISTS reports (
    reportId           TEXT PRIMARY KEY,
    reportType         TEXT NOT NULL,                  -- daily/weekly/event/monthly/topic
    title              TEXT NOT NULL,
    markdown           TEXT NOT NULL,                  -- 完整 Markdown
    html               TEXT,                           -- HTML 版本（可选）
    triggerEventId     TEXT,                           -- 触发事件 ID（事件驱动报告）
    deltas             TEXT NOT NULL,                  -- 4 个 model_delta（JSON 字符串）
    overallScore       REAL NOT NULL DEFAULT 0.0,      -- 报告综合分
    overallConfidence  REAL NOT NULL DEFAULT 0.0,
    templateVersion    TEXT NOT NULL DEFAULT '1.0',
    generatedAt       TEXT NOT NULL,                   -- ISO-8601 时间戳
    generatedBy        TEXT NOT NULL DEFAULT 'system', -- 生成者标识
    status             TEXT NOT NULL DEFAULT 'published' -- draft/published/archived
);

CREATE INDEX IF NOT EXISTS idx_reports_type_date ON reports(reportType, generatedAt DESC);
CREATE INDEX IF NOT EXISTS idx_reports_event ON reports(triggerEventId);
CREATE INDEX IF NOT EXISTS idx_reports_score ON reports(overallScore DESC);

-- =============================================================================
-- 报告版本表（修订历史）
-- =============================================================================
CREATE TABLE IF NOT EXISTS report_versions (
    versionId          INTEGER PRIMARY KEY AUTOINCREMENT,
    reportId           TEXT NOT NULL,
    version            INTEGER NOT NULL,
    markdown           TEXT NOT NULL,
    changeReason       TEXT,
    createdAt          TEXT NOT NULL,
    UNIQUE(reportId, version),
    FOREIGN KEY (reportId) REFERENCES reports(reportId)
);

-- =============================================================================
-- 预测项表（从报告提取的可验证预测）
-- =============================================================================
CREATE TABLE IF NOT EXISTS predictions (
    predictionId       TEXT PRIMARY KEY,
    reportId           TEXT NOT NULL,
    type               TEXT NOT NULL,                  -- company_impact/supply_constraint/tech_shift
    prediction         TEXT NOT NULL,
    direction          TEXT,                           -- up/down/flat/shortage/oversupply
    predictedTiming    TEXT,                           -- 预测时点（如 "2026 Q3"）
    confidence         REAL NOT NULL,
    verificationMethod TEXT,                           -- 验证方式（如 "财报数据"）
    status             TEXT NOT NULL DEFAULT 'pending', -- pending/verified/falsified/expired
    actualOutcome      TEXT,                           -- 实际结果
    accuracyScore      REAL,                           -- 准确度 0-1
    verifiedAt         TEXT,                           -- 验证时间
    expiresAt          TEXT NOT NULL,                  -- 过期时间
    createdAt          TEXT NOT NULL,
    FOREIGN KEY (reportId) REFERENCES reports(reportId)
);

CREATE INDEX IF NOT EXISTS idx_predictions_status ON predictions(status, expiresAt);
CREATE INDEX IF NOT EXISTS idx_predictions_report ON predictions(reportId);

-- =============================================================================
-- 推送记录表
-- =============================================================================
CREATE TABLE IF NOT EXISTS report_deliveries (
    deliveryId         INTEGER PRIMARY KEY AUTOINCREMENT,
    reportId           TEXT NOT NULL,
    subscriberId       TEXT NOT NULL,
    channel            TEXT NOT NULL,                  -- telegram/wechat/feishu/email/webhook
    status             TEXT NOT NULL,                  -- sent/failed/retry
    sentAt             TEXT NOT NULL,
    errorMessage       TEXT,
    responsePayload    TEXT,                           -- JSON 字符串
    FOREIGN KEY (reportId) REFERENCES reports(reportId)
);

CREATE INDEX IF NOT EXISTS idx_deliveries_report ON report_deliveries(reportId);

-- =============================================================================
-- 订阅者表
-- =============================================================================
CREATE TABLE IF NOT EXISTS subscribers (
    subscriberId       TEXT PRIMARY KEY,
    name               TEXT,
    channels           TEXT NOT NULL,                  -- JSON 字符串
    subscriptions      TEXT NOT NULL,                  -- JSON 字符串
    timezone           TEXT NOT NULL DEFAULT 'Asia/Shanghai',
    active             INTEGER NOT NULL DEFAULT 1,     -- 0/1
    createdAt          TEXT NOT NULL,
    updatedAt          TEXT NOT NULL
);
"""


# =============================================================================
# 初始化与连接管理
# =============================================================================
def initDb(dbPath: Optional[str] = None) -> str:
    """
    初始化数据库（创建表结构，幂等）。

    Args:
        dbPath: 数据库文件路径，为 None 时使用默认路径

    Returns:
        str: 实际使用的数据库路径
    """
    actualPath = dbPath or DEFAULT_DB_PATH

    # 确保目录存在
    dbDir = os.path.dirname(actualPath)
    if dbDir:
        os.makedirs(dbDir, exist_ok=True)

    # 执行 DDL
    conn = sqlite3.connect(actualPath)
    try:
        conn.executescript(SCHEMA_SQL)
        conn.commit()
        logger.info("db_initialized", dbPath=actualPath)
    finally:
        conn.close()

    return actualPath


def getDb(dbPath: Optional[str] = None) -> sqlite3.Connection:
    """
    获取数据库连接。

    注意：调用方负责关闭连接（建议使用 with 语句）。

    Args:
        dbPath: 数据库文件路径，为 None 时使用默认路径

    Returns:
        sqlite3.Connection: 数据库连接（支持上下文管理器）
    """
    actualPath = dbPath or DEFAULT_DB_PATH
    conn = sqlite3.connect(actualPath)
    # 启用外键约束
    conn.execute("PRAGMA foreign_keys = ON")
    # 允许通过列名访问行
    conn.row_factory = sqlite3.Row
    return conn


def dropAllTables(dbPath: Optional[str] = None) -> None:
    """
    删除所有表（仅用于测试）。

    Args:
        dbPath: 数据库文件路径
    """
    actualPath = dbPath or DEFAULT_DB_PATH
    conn = sqlite3.connect(actualPath)
    try:
        # 按依赖顺序删除（先删依赖表）
        for table in [
            "report_deliveries",
            "predictions",
            "report_versions",
            "subscribers",
            "reports",
        ]:
            conn.execute(f"DROP TABLE IF EXISTS {table}")
        conn.commit()
        logger.info("db_tables_dropped", dbPath=actualPath)
    finally:
        conn.close()


# =============================================================================
# JSON 辅助函数（SQLite 不原生支持 JSON，用 TEXT 存）
# =============================================================================
def dumpsJson(obj: Any) -> str:
    """
    将对象序列化为 JSON 字符串（用于存入 SQLite TEXT 字段）。

    Args:
        obj: 可序列化对象

    Returns:
        str: JSON 字符串
    """
    return json.dumps(obj, ensure_ascii=False, default=str)


def loadsJson(s: str) -> Any:
    """
    从 JSON 字符串反序列化对象。

    Args:
        s: JSON 字符串

    Returns:
        Any: 反序列化后的对象
    """
    return json.loads(s)
