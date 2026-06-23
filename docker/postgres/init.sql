-- =============================================================================
-- Loop Engineering 产业版 — Postgres 数据库初始化脚本
-- 包含：S3 (Layer 1) + Report (Layer 4) + Feedback (Layer 5) 所有表
-- =============================================================================

-- 启用必要扩展
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS "vector";
CREATE EXTENSION IF NOT EXISTS "pg_trgm";

-- =============================================================================
-- Layer 1: Signal Scoring System (S3)
-- =============================================================================

-- 信源表
CREATE TABLE IF NOT EXISTS sources (
    "sourceId"           VARCHAR(64) PRIMARY KEY,
    "sourceName"         VARCHAR(256) NOT NULL,
    "sourceType"         VARCHAR(32) NOT NULL,          -- rss/api/web/newsletter/social
    tier               INTEGER NOT NULL,              -- 1=一手 2=二手 3=高频弱信号
    url                TEXT,
    "authorityScore"     FLOAT DEFAULT 0.7,             -- 信源权威性（Feedback Loop 调整）
    "reliabilityScore"   FLOAT DEFAULT 0.7,             -- 历史准确率
    "fetchInterval"      INTEGER DEFAULT 3600,          -- 抓取间隔（秒）
    "lastFetchedAt"      TIMESTAMPTZ,
    config             JSONB,                         -- 信源特定配置
    active             BOOLEAN DEFAULT true,
    "createdAt"          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    "updatedAt"          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 原始内容表
CREATE TABLE IF NOT EXISTS raw_items (
    "rawItemId"          VARCHAR(64) PRIMARY KEY DEFAULT uuid_generate_v4()::text,
    "sourceId"           VARCHAR(64) NOT NULL REFERENCES sources("sourceId"),
    title              TEXT,
    content            TEXT NOT NULL,
    url                TEXT,
    author             VARCHAR(256),
    "publishedAt"        TIMESTAMPTZ,
    "fetchedAt"          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    hash               VARCHAR(64) UNIQUE,            -- 内容哈希（去重）
    processed          BOOLEAN DEFAULT false,
    metadata           JSONB
);

-- 信号表
CREATE TABLE IF NOT EXISTS signals (
    "signalId"           VARCHAR(64) PRIMARY KEY DEFAULT uuid_generate_v4()::text,
    "rawItemId"          VARCHAR(64) REFERENCES raw_items("rawItemId"),
    "sourceId"           VARCHAR(64) NOT NULL REFERENCES sources("sourceId"),
    company            VARCHAR(128),
    metric             VARCHAR(256) NOT NULL,         -- H100 supply / HBM price / cloud capex
    direction          VARCHAR(32) NOT NULL,          -- expansion/contraction/stable/uncertain
    "signalType"         VARCHAR(32) NOT NULL,          -- supply/demand/tech/pricing/policy
    confidence         FLOAT NOT NULL,                -- LLM 提取置信度 0-1
    region             VARCHAR(32),                   -- US/CN/TW/KR/JP/EU/global
    timestamp          TIMESTAMPTZ NOT NULL,
    "extractedAt"        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    metadata           JSONB,
    embedding          vector(1536)                   -- 语义向量（去重+检索）
);

-- 信号评分表
CREATE TABLE IF NOT EXISTS signal_scores (
    "signalId"           VARCHAR(64) PRIMARY KEY REFERENCES signals("signalId"),
    "authorityScore"     FLOAT NOT NULL,                -- 信源权威性
    "freshnessScore"     FLOAT NOT NULL,                -- 新鲜度
    "specificityScore"   FLOAT NOT NULL,                -- 具体性
    "corroborationScore" FLOAT NOT NULL,                -- 多源佐证
    "conflictScore"      FLOAT NOT NULL,                -- 冲突折扣
    "extractionScore"    FLOAT NOT NULL,                -- LLM 提取置信度
    "compositeScore"     FLOAT NOT NULL,                -- 加权综合分
    "effectiveWeight"    FLOAT NOT NULL,                -- 衰减后有效权重
    "scoredAt"           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    "decayedAt"          TIMESTAMPTZ                     -- 最后衰减时间
);

-- 信号事件表（聚类后的事件）
CREATE TABLE IF NOT EXISTS signal_events (
    "eventId"            VARCHAR(64) PRIMARY KEY DEFAULT uuid_generate_v4()::text,
    title              TEXT NOT NULL,
    summary            TEXT,
    metric             VARCHAR(256) NOT NULL,
    "dominantDirection"  VARCHAR(32),                   -- expansion/contraction/mixed
    "directionConsensus" FLOAT,                         -- 方向共识度 0-1
    "signalCount"        INTEGER DEFAULT 0,
    "signalIds"          TEXT[],                        -- 关联信号 ID 列表
    "eventScore"         FLOAT,                         -- 事件综合分
    status             VARCHAR(32) DEFAULT 'emerging', -- emerging/contested/resolved/expired
    "competingHypotheses" JSONB,                        -- 竞争假设
    "firstSignalAt"      TIMESTAMPTZ,
    "lastSignalAt"       TIMESTAMPTZ,
    "createdAt"          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    "updatedAt"          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 信号-事件关联表
CREATE TABLE IF NOT EXISTS signal_event_map (
    "signalId"           VARCHAR(64) REFERENCES signals("signalId"),
    "eventId"            VARCHAR(64) REFERENCES signal_events("eventId"),
    "contributionWeight" FLOAT,                         -- 该信号对事件的贡献权重
    PRIMARY KEY ("signalId", "eventId")
);

-- 冲突信号表
CREATE TABLE IF NOT EXISTS signal_conflicts (
    "conflictId"         VARCHAR(64) PRIMARY KEY DEFAULT uuid_generate_v4()::text,
    "signalIdA"          VARCHAR(64) NOT NULL REFERENCES signals("signalId"),
    "signalIdB"          VARCHAR(64) NOT NULL REFERENCES signals("signalId"),
    metric             VARCHAR(256) NOT NULL,
    "conflictType"       VARCHAR(32),                   -- direction/magnitude/timing
    severity           FLOAT,                         -- 冲突严重度 0-1
    resolved           BOOLEAN DEFAULT false,
    resolution         VARCHAR(32),                   -- signal_a_wins/signal_b_wins/both_uncertain
    "createdAt"          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    "resolvedAt"         TIMESTAMPTZ
);

-- S3 索引
CREATE INDEX IF NOT EXISTS idx_signals_metric_time ON signals(metric, timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_signals_company ON signals(company);
CREATE INDEX IF NOT EXISTS idx_signals_type ON signals("signalType");
CREATE INDEX IF NOT EXISTS idx_signals_embedding ON signals USING ivfflat (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS idx_scores_composite ON signal_scores("compositeScore" DESC);
CREATE INDEX IF NOT EXISTS idx_scores_effective ON signal_scores("effectiveWeight" DESC);
CREATE INDEX IF NOT EXISTS idx_events_status ON signal_events(status, "updatedAt" DESC);
CREATE INDEX IF NOT EXISTS idx_events_metric ON signal_events(metric);
CREATE INDEX IF NOT EXISTS idx_raw_items_hash ON raw_items(hash);
CREATE INDEX IF NOT EXISTS idx_raw_items_processed ON raw_items(processed, "fetchedAt");

-- =============================================================================
-- Layer 4: Report Generator
-- =============================================================================

-- 报告主表
CREATE TABLE IF NOT EXISTS reports (
    "reportId"           VARCHAR(64) PRIMARY KEY DEFAULT uuid_generate_v4()::text,
    "reportType"         VARCHAR(32) NOT NULL,          -- daily/weekly/event/monthly/topic
    title              TEXT NOT NULL,
    markdown           TEXT NOT NULL,
    html               TEXT,
    "triggerEventId"     VARCHAR(64),
    deltas             JSONB NOT NULL,                -- 4 个 model_delta
    "overallScore"       FLOAT NOT NULL,
    "overallConfidence"  FLOAT NOT NULL,
    "templateVersion"    VARCHAR(16) NOT NULL,
    "generatedAt"        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    "generatedBy"        VARCHAR(64),
    status             VARCHAR(32) DEFAULT 'published',
    embedding          vector(1536)
);

-- 报告版本表
CREATE TABLE IF NOT EXISTS report_versions (
    "versionId"          BIGSERIAL PRIMARY KEY,
    "reportId"           VARCHAR(64) NOT NULL REFERENCES reports("reportId"),
    version            INTEGER NOT NULL,
    markdown           TEXT NOT NULL,
    "changeReason"       TEXT,
    "createdAt"          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE("reportId", version)
);

-- 预测项表
CREATE TABLE IF NOT EXISTS predictions (
    "predictionId"       VARCHAR(64) PRIMARY KEY DEFAULT uuid_generate_v4()::text,
    "reportId"           VARCHAR(64) NOT NULL REFERENCES reports("reportId"),
    type               VARCHAR(32) NOT NULL,          -- company_impact/supply_constraint/tech_shift/price_change
    prediction         TEXT NOT NULL,
    direction          VARCHAR(32),
    magnitude          VARCHAR(64),
    "predictedTiming"    VARCHAR(64),
    confidence         FLOAT NOT NULL,
    "verificationMethod" VARCHAR(128),
    status             VARCHAR(32) DEFAULT 'pending', -- pending/verified/falsified/expired
    "actualOutcome"      TEXT,
    "accuracyScore"      FLOAT,
    "verifiedAt"         TIMESTAMPTZ,
    "expiresAt"          TIMESTAMPTZ NOT NULL,
    "createdAt"          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 推送记录表
CREATE TABLE IF NOT EXISTS report_deliveries (
    "deliveryId"         BIGSERIAL PRIMARY KEY,
    "reportId"           VARCHAR(64) NOT NULL REFERENCES reports("reportId"),
    "subscriberId"       VARCHAR(64) NOT NULL,
    channel            VARCHAR(32) NOT NULL,
    status             VARCHAR(32) NOT NULL,          -- sent/failed/retry
    "sentAt"             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    "errorMessage"       TEXT,
    "responsePayload"    JSONB
);

-- 订阅者表
CREATE TABLE IF NOT EXISTS subscribers (
    "subscriberId"       VARCHAR(64) PRIMARY KEY,
    name               VARCHAR(128),
    channels           JSONB NOT NULL,
    subscriptions      JSONB NOT NULL,
    timezone           VARCHAR(64) DEFAULT 'Asia/Shanghai',
    active             BOOLEAN DEFAULT true,
    "createdAt"          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    "updatedAt"          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Layer 4 索引
CREATE INDEX IF NOT EXISTS idx_reports_type_date ON reports("reportType", "generatedAt" DESC);
CREATE INDEX IF NOT EXISTS idx_reports_event ON reports("triggerEventId");
CREATE INDEX IF NOT EXISTS idx_reports_score ON reports("overallScore" DESC);
CREATE INDEX IF NOT EXISTS idx_reports_embedding ON reports USING ivfflat (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS idx_predictions_status ON predictions(status, "expiresAt");
CREATE INDEX IF NOT EXISTS idx_predictions_report ON predictions("reportId");
CREATE INDEX IF NOT EXISTS idx_deliveries_report ON report_deliveries("reportId");

-- =============================================================================
-- Layer 5: Feedback Loop
-- =============================================================================

-- 反馈记录表
CREATE TABLE IF NOT EXISTS feedback_records (
    "feedbackId"         VARCHAR(64) PRIMARY KEY DEFAULT uuid_generate_v4()::text,
    "predictionId"       VARCHAR(64) REFERENCES predictions("predictionId"),
    "feedbackType"       VARCHAR(32) NOT NULL,          -- source/reasoning/graph/prompt
    "targetSystem"       VARCHAR(32) NOT NULL,          -- s3/kg/layer3
    "targetId"           VARCHAR(64),
    action             VARCHAR(32) NOT NULL,
    "beforeValue"        FLOAT,
    "afterValue"         FLOAT,
    reason             TEXT,
    "accuracyScore"      FLOAT,
    "appliedAt"          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    status             VARCHAR(32) DEFAULT 'applied'
);

-- 信源准确率统计表
CREATE TABLE IF NOT EXISTS source_accuracy_stats (
    "sourceId"           VARCHAR(64) NOT NULL,
    period             VARCHAR(16) NOT NULL,          -- weekly/monthly
    "periodStart"        DATE NOT NULL,
    "periodEnd"          DATE NOT NULL,
    "totalPredictions"   INTEGER NOT NULL,
    "verifiedCount"      INTEGER NOT NULL,
    "falsifiedCount"     INTEGER NOT NULL,
    "accuracyRate"       FLOAT NOT NULL,
    "avgConfidence"      FLOAT,
    "calculatedAt"       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY ("sourceId", period, "periodStart")
);

-- 推理错误模式表
CREATE TABLE IF NOT EXISTS reasoning_error_patterns (
    "patternId"          BIGSERIAL PRIMARY KEY,
    "periodStart"        DATE NOT NULL,
    "periodEnd"          DATE NOT NULL,
    "errorType"          VARCHAR(32) NOT NULL,
    count              INTEGER NOT NULL,
    "commonFactor"       TEXT,
    examples           JSONB,
    recommendations    JSONB,
    "createdAt"          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Prompt A/B 测试表
CREATE TABLE IF NOT EXISTS prompt_ab_tests (
    "testId"             VARCHAR(64) PRIMARY KEY,
    "promptType"         VARCHAR(32) NOT NULL,
    "controlVersion"     VARCHAR(64) NOT NULL,
    "treatmentVersion"   VARCHAR(64) NOT NULL,
    "trafficSplit"       FLOAT DEFAULT 0.2,
    "startTime"          TIMESTAMPTZ NOT NULL,
    "endTime"            TIMESTAMPTZ,
    "controlAccuracy"    FLOAT,
    "treatmentAccuracy"  FLOAT,
    "controlSampleSize"  INTEGER,
    "treatmentSampleSize" INTEGER,
    result             VARCHAR(32),
    "decidedAt"          TIMESTAMPTZ
);

-- Prompt 版本表
CREATE TABLE IF NOT EXISTS prompt_versions (
    "versionId"          VARCHAR(64) PRIMARY KEY,
    "promptType"         VARCHAR(32) NOT NULL,
    version            VARCHAR(16) NOT NULL,
    content            TEXT NOT NULL,
    "changeReason"       TEXT,
    "parentVersion"      VARCHAR(64),
    status             VARCHAR(32) DEFAULT 'draft',
    "accuracyBefore"     FLOAT,
    "accuracyAfter"      FLOAT,
    "createdAt"          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    "activatedAt"        TIMESTAMPTZ,
    UNIQUE("promptType", version)
);

-- 用户反馈表
CREATE TABLE IF NOT EXISTS user_feedback (
    "feedbackId"         VARCHAR(64) PRIMARY KEY DEFAULT uuid_generate_v4()::text,
    "reportId"           VARCHAR(64) REFERENCES reports("reportId"),
    "userId"             VARCHAR(64) NOT NULL,
    "feedbackType"       VARCHAR(32) NOT NULL,
    rating             INTEGER,
    comments           TEXT,
    "specificIssues"     JSONB,
    "submittedAt"        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Layer 5 索引
CREATE INDEX IF NOT EXISTS idx_feedback_records_target ON feedback_records("targetSystem", "targetId");
CREATE INDEX IF NOT EXISTS idx_feedback_records_type ON feedback_records("feedbackType", "appliedAt" DESC);
CREATE INDEX IF NOT EXISTS idx_source_stats_period ON source_accuracy_stats(period, "periodStart" DESC);
CREATE INDEX IF NOT EXISTS idx_error_patterns_period ON reasoning_error_patterns("periodStart" DESC);
CREATE INDEX IF NOT EXISTS idx_ab_tests_prompt ON prompt_ab_tests("promptType", "startTime" DESC);

-- =============================================================================
-- 初始化完成
-- =============================================================================
DO $$
BEGIN
    RAISE NOTICE 'Loop Engineering 数据库初始化完成';
    RAISE NOTICE '已创建表：sources, raw_items, signals, signal_scores, signal_events, signal_event_map, signal_conflicts';
    RAISE NOTICE '已创建表：reports, report_versions, predictions, report_deliveries, subscribers';
    RAISE NOTICE '已创建表：feedback_records, source_accuracy_stats, reasoning_error_patterns, prompt_ab_tests, prompt_versions, user_feedback';
END $$;
