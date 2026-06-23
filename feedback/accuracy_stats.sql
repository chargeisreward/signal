-- =============================================================================
-- Layer 5 准确率统计物化视图（T11.8）
--
-- 职责：
--   - 按预测类型 + 时间周期聚合准确率统计
--   - 按信源 + 时间周期聚合准确率统计（供 T12.1 信源反馈使用）
--   - 按错误类型 + 时间周期聚合错误模式统计（供 T12.2 推理反馈使用）
--
-- 刷新策略：
--   - 每日 2:00 由 refreshAccuracyStats() 刷新（cron: 0 2 * * *）
--   - 采用 "删除当前周期 + 重新插入" 模式模拟物化视图刷新
--   - 历史周期数据保留不变
--
-- 表结构：
--   1. prediction_accuracy_stats — 按类型 + 周期统计
--   2. source_accuracy_stats — 按信源 + 周期统计
--   3. error_type_stats — 按错误类型 + 周期统计
-- =============================================================================

-- =============================================================================
-- 1. 预测准确率统计表（按类型 + 周期）
-- =============================================================================
CREATE TABLE IF NOT EXISTS prediction_accuracy_stats (
    statId             INTEGER PRIMARY KEY AUTOINCREMENT,
    predictionType     TEXT NOT NULL,                  -- company_impact/supply_constraint/tech_shift
    period             TEXT NOT NULL,                  -- weekly/monthly
    periodStart        TEXT NOT NULL,                  -- 周期开始日期（ISO-8601）
    periodEnd          TEXT NOT NULL,                  -- 周期结束日期（ISO-8601）
    totalPredictions   INTEGER NOT NULL DEFAULT 0,     -- 总预测数（verified + falsified）
    verifiedCount      INTEGER NOT NULL DEFAULT 0,     -- 验证通过数
    falsifiedCount     INTEGER NOT NULL DEFAULT 0,     -- 验证失败数
    expiredCount       INTEGER NOT NULL DEFAULT 0,     -- 过期数
    accuracyRate       REAL NOT NULL DEFAULT 0.0,      -- 准确率 = verified / total
    avgAccuracyScore   REAL,                           -- 平均准确度分数
    avgConfidence      REAL,                           -- 平均预测置信度
    calculatedAt       TEXT NOT NULL                   -- 计算时间（ISO-8601）
);

-- 唯一索引：类型 + 周期 + 周期开始日期
CREATE UNIQUE INDEX IF NOT EXISTS idx_pred_stats_unique
    ON prediction_accuracy_stats(predictionType, period, periodStart);

-- 查询索引：按周期查询
CREATE INDEX IF NOT EXISTS idx_pred_stats_period
    ON prediction_accuracy_stats(period, periodStart DESC);

-- 查询索引：按类型查询
CREATE INDEX IF NOT EXISTS idx_pred_stats_type
    ON prediction_accuracy_stats(predictionType, periodStart DESC);


-- =============================================================================
-- 2. 信源准确率统计表（按信源 + 周期）
-- =============================================================================
CREATE TABLE IF NOT EXISTS source_accuracy_stats (
    statId             INTEGER PRIMARY KEY AUTOINCREMENT,
    sourceId           TEXT NOT NULL,                  -- 信源 ID（如 "src_001"）
    sourceName         TEXT,                           -- 信源名称
    period             TEXT NOT NULL,                  -- weekly/monthly
    periodStart        TEXT NOT NULL,                  -- 周期开始日期
    periodEnd          TEXT NOT NULL,                  -- 周期结束日期
    totalPredictions   INTEGER NOT NULL DEFAULT 0,
    verifiedCount      INTEGER NOT NULL DEFAULT 0,
    falsifiedCount     INTEGER NOT NULL DEFAULT 0,
    accuracyRate       REAL NOT NULL DEFAULT 0.0,
    avgConfidence      REAL,
    calculatedAt       TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_source_stats_unique
    ON source_accuracy_stats(sourceId, period, periodStart);

CREATE INDEX IF NOT EXISTS idx_source_stats_period
    ON source_accuracy_stats(period, periodStart DESC);

CREATE INDEX IF NOT EXISTS idx_source_stats_source
    ON source_accuracy_stats(sourceId, periodStart DESC);


-- =============================================================================
-- 3. 错误类型统计表（按错误类型 + 周期）
-- =============================================================================
CREATE TABLE IF NOT EXISTS error_type_stats (
    statId             INTEGER PRIMARY KEY AUTOINCREMENT,
    errorType          TEXT NOT NULL,                  -- direction/magnitude_over/magnitude_under/timing_early/timing_late/none
    period             TEXT NOT NULL,                  -- weekly/monthly
    periodStart        TEXT NOT NULL,
    periodEnd          TEXT NOT NULL,
    count              INTEGER NOT NULL DEFAULT 0,     -- 出现次数
    percentage         REAL NOT NULL DEFAULT 0.0,      -- 占比（%）
    avgAccuracyScore   REAL,                           -- 该错误类型的平均准确度
    examples           TEXT,                           -- 示例预测 ID（JSON 数组）
    calculatedAt       TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_error_stats_unique
    ON error_type_stats(errorType, period, periodStart);

CREATE INDEX IF NOT EXISTS idx_error_stats_period
    ON error_type_stats(period, periodStart DESC);

CREATE INDEX IF NOT EXISTS idx_error_stats_type
    ON error_type_stats(errorType, periodStart DESC);


-- =============================================================================
-- 4. 刷新日志表（记录每次刷新操作）
-- =============================================================================
CREATE TABLE IF NOT EXISTS accuracy_stats_refresh_log (
    logId              INTEGER PRIMARY KEY AUTOINCREMENT,
    refreshType        TEXT NOT NULL,                  -- prediction/source/error_type/all
    period             TEXT,                           -- weekly/monthly
    periodStart        TEXT,                           -- 刷新的周期开始日期
    recordsUpdated     INTEGER NOT NULL DEFAULT 0,     -- 更新的记录数
    status             TEXT NOT NULL DEFAULT 'success', -- success/failed
    errorMessage       TEXT,                           -- 错误信息（失败时）
    startedAt          TEXT NOT NULL,
    completedAt        TEXT
);

CREATE INDEX IF NOT EXISTS idx_refresh_log_time
    ON accuracy_stats_refresh_log(startedAt DESC);
