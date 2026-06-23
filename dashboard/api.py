"""
Signal 可视化仪表盘 — 后端 API

提供数据查询接口，供前端 signal 页面调用。

路由前缀：/api/v1/dashboard
端口：8005（可通过环境变量 DASHBOARD_PORT 覆盖）

接口列表：
    - GET /api/v1/dashboard/overview — 总览统计
    - GET /api/v1/dashboard/reports — 报告列表（支持搜索/筛选/分页）
    - GET /api/v1/dashboard/reports/{reportId} — 报告详情
    - GET /api/v1/dashboard/predictions — 预测列表（支持状态筛选）
    - GET /api/v1/dashboard/feedback — 反馈记录列表
    - GET /api/v1/dashboard/source-stats — 信源准确率统计
    - GET /api/v1/dashboard/error-patterns — 推理错误模式
    - GET /api/v1/dashboard/health — 健康检查
"""

import json
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import psycopg2
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

from feedback.db import getFeedbackDb, DEFAULT_FEEDBACK_DB_PATH
from feedback.feedback_logger import FeedbackLogger

import structlog

logger = structlog.get_logger(__name__)


# =============================================================================
# PostgreSQL 连接配置
# =============================================================================
def getPostgresConn():
    """获取 PostgreSQL 连接（S3 信源数据）。"""
    return psycopg2.connect(
        host=os.environ.get("POSTGRES_HOST", "localhost"),
        port=int(os.environ.get("POSTGRES_PORT", "5432")),
        dbname=os.environ.get("POSTGRES_DB", "loopengneering"),
        user=os.environ.get("POSTGRES_USER", "loop"),
        password=os.environ.get("POSTGRES_PASSWORD", "change_me"),
    )


# =============================================================================
# FastAPI 应用
# =============================================================================

app = FastAPI(
    title="Signal Dashboard API",
    description="Loop Engineering 产业认知闭环 — 可视化仪表盘",
    version="1.0.0",
)

# CORS 配置（允许前端跨域访问）
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# =============================================================================
# 辅助函数
# =============================================================================

def getDbPath() -> str:
    """获取数据库路径。"""
    return os.environ.get("FEEDBACK_DB_PATH", DEFAULT_FEEDBACK_DB_PATH)


def rowToDict(row: sqlite3.Row) -> Dict[str, Any]:
    """将 sqlite3.Row 转换为字典。"""
    return dict(row)


def safeJson(value: Optional[str]) -> Any:
    """安全解析 JSON 字符串。"""
    if not value:
        return None
    try:
        return json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return None


# =============================================================================
# API 路由
# =============================================================================

@app.get("/api/v1/dashboard/health")
async def healthCheck() -> Dict[str, Any]:
    """健康检查。"""
    return {
        "status": "ok",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "service": "signal-dashboard",
    }


@app.get("/api/v1/dashboard/overview")
async def getOverview() -> Dict[str, Any]:
    """获取总览统计。

    返回：
        - reports: 报告总数
        - predictions: 预测总数
        - verified: 已验证预测数
        - falsified: 已证伪预测数
        - pending: 待验证预测数
        - expired: 已过期预测数
        - feedbackRecords: 反馈记录总数
        - avgAccuracy: 平均准确率
        - recentReports: 最近 5 条报告
        - predictionStatusDist: 预测状态分布
        - feedbackTypeDist: 反馈类型分布
    """
    dbPath = getDbPath()
    conn = getFeedbackDb(dbPath)
    try:
        # 报告总数
        cursor = conn.execute("SELECT COUNT(*) FROM reports")
        reportsCount = cursor.fetchone()[0]

        # 预测统计
        cursor = conn.execute(
            """
            SELECT
                COUNT(*) as total,
                SUM(CASE WHEN status = 'verified' THEN 1 ELSE 0 END) as verified,
                SUM(CASE WHEN status = 'falsified' THEN 1 ELSE 0 END) as falsified,
                SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END) as pending,
                SUM(CASE WHEN status = 'expired' THEN 1 ELSE 0 END) as expired,
                AVG(CASE WHEN accuracyScore IS NOT NULL THEN accuracyScore ELSE NULL END) as avgAccuracy
            FROM predictions
            """
        )
        predRow = cursor.fetchone()
        predictionsCount = predRow["total"] or 0
        verifiedCount = predRow["verified"] or 0
        falsifiedCount = predRow["falsified"] or 0
        pendingCount = predRow["pending"] or 0
        expiredCount = predRow["expired"] or 0
        avgAccuracy = predRow["avgAccuracy"]

        # 反馈记录总数
        cursor = conn.execute("SELECT COUNT(*) FROM feedback_records")
        feedbackCount = cursor.fetchone()[0]

        # 最近 5 条分析类报告（排除信源拉取报告 ingest_report、信源聚合日报 daily_brief/daily）
        cursor = conn.execute(
            """
            SELECT reportId, reportType, title, overallScore, overallConfidence, generatedAt
            FROM reports
            WHERE reportType NOT IN ('ingest_report', 'daily_brief', 'daily')
            ORDER BY generatedAt DESC
            LIMIT 5
            """
        )
        recentReports = [rowToDict(r) for r in cursor.fetchall()]

        # 预测状态分布
        cursor = conn.execute(
            """
            SELECT status, COUNT(*) as count
            FROM predictions
            GROUP BY status
            """
        )
        predStatusDist = {r["status"]: r["count"] for r in cursor.fetchall()}

        # 反馈类型分布
        cursor = conn.execute(
            """
            SELECT feedbackType, COUNT(*) as count
            FROM feedback_records
            GROUP BY feedbackType
            """
        )
        feedbackTypeDist = {r["feedbackType"]: r["count"] for r in cursor.fetchall()}

        return {
            "reports": reportsCount,
            "predictions": predictionsCount,
            "verified": verifiedCount,
            "falsified": falsifiedCount,
            "pending": pendingCount,
            "expired": expiredCount,
            "feedbackRecords": feedbackCount,
            "avgAccuracy": round(avgAccuracy, 4) if avgAccuracy else None,
            "recentReports": recentReports,
            "predictionStatusDist": predStatusDist,
            "feedbackTypeDist": feedbackTypeDist,
        }
    except sqlite3.Error as e:
        logger.error("overview_query_failed", error=str(e))
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()


@app.get("/api/v1/dashboard/reports")
async def listReports(
    reportType: Optional[str] = Query(None, description="报告类型筛选"),
    keyword: Optional[str] = Query(None, description="关键词搜索"),
    limit: int = Query(20, ge=1, le=100, description="返回条数"),
    offset: int = Query(0, ge=0, description="偏移量"),
) -> Dict[str, Any]:
    """获取报告列表。

    支持按类型筛选、关键词搜索、分页。
    默认排除 ingest_report、daily_brief 和 daily（信源拉取报告和信源聚合日报属于 health check，在信源相关页面展示）。
    """
    dbPath = getDbPath()
    conn = getFeedbackDb(dbPath)
    try:
        # 默认排除 ingest_report、daily_brief、daily（信源相关报告属于 health check）
        sql = "SELECT * FROM reports WHERE reportType NOT IN ('ingest_report', 'daily_brief', 'daily')"
        countSql = "SELECT COUNT(*) FROM reports WHERE reportType NOT IN ('ingest_report', 'daily_brief', 'daily')"
        params: List[Any] = []

        if reportType:
            sql += " AND reportType = ?"
            countSql += " AND reportType = ?"
            params.append(reportType)

        if keyword:
            sql += " AND (title LIKE ? OR markdown LIKE ?)"
            countSql += " AND (title LIKE ? OR markdown LIKE ?)"
            params.extend([f"%{keyword}%", f"%{keyword}%"])

        # 总数
        cursor = conn.execute(countSql, params)
        total = cursor.fetchone()[0]

        # 分页查询
        sql += " ORDER BY generatedAt DESC LIMIT ? OFFSET ?"
        cursor = conn.execute(sql, params + [limit, offset])
        reports = [rowToDict(r) for r in cursor.fetchall()]

        # 解析 deltas JSON
        for r in reports:
            r["deltas"] = safeJson(r.get("deltas"))

        return {
            "total": total,
            "limit": limit,
            "offset": offset,
            "reports": reports,
        }
    except sqlite3.Error as e:
        logger.error("list_reports_failed", error=str(e))
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()


@app.get("/api/v1/dashboard/reports/{reportId}")
async def getReport(reportId: str) -> Dict[str, Any]:
    """获取报告详情。"""
    dbPath = getDbPath()
    conn = getFeedbackDb(dbPath)
    try:
        cursor = conn.execute(
            "SELECT * FROM reports WHERE reportId = ?",
            (reportId,),
        )
        row = cursor.fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="报告不存在")

        report = rowToDict(row)
        report["deltas"] = safeJson(report.get("deltas"))

        # 获取关联的预测
        cursor = conn.execute(
            "SELECT * FROM predictions WHERE reportId = ? ORDER BY createdAt",
            (reportId,),
        )
        predictions = [rowToDict(r) for r in cursor.fetchall()]
        for p in predictions:
            p["actualOutcome"] = safeJson(p.get("actualOutcome"))

        report["predictions"] = predictions

        return report
    except sqlite3.Error as e:
        logger.error("get_report_failed", error=str(e))
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()


@app.get("/api/v1/dashboard/prediction-sources")
async def listPredictionSources(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> Dict[str, Any]:
    """获取预测来源报告（Layer 5 预测验证引擎的输入）。

    Layer 5 设计意图：Layer 4 报告生成时应输出结构化预测项到 predictions 表。
    当前 Layer 4 仅生成叙述性报告（incremental_analysis / daily_brief），
    尚未提取结构化预测。此接口返回包含前瞻性分析的报告，作为预测来源。

    返回：
        - total: 预测来源报告总数
        - sources: 报告列表（含 reportId / reportType / title / generatedAt / overallConfidence）
    """
    dbPath = getDbPath()
    conn = getFeedbackDb(dbPath)
    try:
        # 查询包含前瞻性分析的报告类型
        cursor = conn.execute(
            """
            SELECT COUNT(*) FROM reports
            WHERE reportType IN ('incremental_analysis', 'daily_brief', 'daily', 'event_analysis')
            """
        )
        total = cursor.fetchone()[0]

        cursor = conn.execute(
            """
            SELECT reportId, reportType, title, overallScore, overallConfidence, generatedAt
            FROM reports
            WHERE reportType IN ('incremental_analysis', 'daily_brief', 'daily', 'event_analysis')
            ORDER BY generatedAt DESC
            LIMIT ? OFFSET ?
            """,
            (limit, offset),
        )
        sources = [rowToDict(r) for r in cursor.fetchall()]

        return {
            "total": total,
            "limit": limit,
            "offset": offset,
            "sources": sources,
        }
    except sqlite3.Error as e:
        logger.error("prediction_sources_failed", error=str(e))
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()


@app.get("/api/v1/dashboard/predictions")
async def listPredictions(
    status: Optional[str] = Query(None, description="状态筛选"),
    predictionType: Optional[str] = Query(None, description="预测类型筛选"),
    keyword: Optional[str] = Query(None, description="关键词搜索"),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> Dict[str, Any]:
    """获取预测列表（含信源名称和对立预测）。

    在原有预测数据基础上增强：
        - sourceName：通过 sourceId 关联 PostgreSQL sources 表查询信源名称
        - conflictingPrediction：通过 conflictingPredictionId 查询对立预测摘要
    """
    dbPath = getDbPath()
    conn = getFeedbackDb(dbPath)
    try:
        sql = "SELECT * FROM predictions WHERE 1=1"
        countSql = "SELECT COUNT(*) FROM predictions WHERE 1=1"
        params: List[Any] = []

        if status:
            sql += " AND status = ?"
            countSql += " AND status = ?"
            params.append(status)

        if predictionType:
            sql += " AND type = ?"
            countSql += " AND type = ?"
            params.append(predictionType)

        if keyword:
            sql += " AND prediction LIKE ?"
            countSql += " AND prediction LIKE ?"
            params.append(f"%{keyword}%")

        cursor = conn.execute(countSql, params)
        total = cursor.fetchone()[0]

        sql += " ORDER BY createdAt DESC LIMIT ? OFFSET ?"
        cursor = conn.execute(sql, params + [limit, offset])
        predictions = [rowToDict(r) for r in cursor.fetchall()]
    except sqlite3.Error as e:
        logger.error("list_predictions_failed", error=str(e))
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()

    # 批量查询 sourceName（从 PostgreSQL sources 表）
    sourceIds = {p.get("sourceId") for p in predictions if p.get("sourceId")}
    sourceNameMap: Dict[str, str] = {}
    if sourceIds:
        try:
            pgConn = getPostgresConn()
            cursor = pgConn.cursor()
            cursor.execute(
                'SELECT "sourceId", "sourceName" FROM sources WHERE "sourceId" = ANY(%s)',
                (list(sourceIds),),
            )
            for row in cursor.fetchall():
                sourceNameMap[row[0]] = row[1]
            pgConn.close()
        except Exception as e:
            logger.error("list_predictions_source_names_failed", error=str(e))

    # 批量查询对立预测（conflictingPredictionId）
    conflictIds = {p.get("conflictingPredictionId") for p in predictions if p.get("conflictingPredictionId")}
    conflictMap: Dict[str, Dict[str, Any]] = {}
    if conflictIds:
        try:
            conn2 = getFeedbackDb(dbPath)
            placeholders = ",".join("?" * len(conflictIds))
            cursor = conn2.execute(
                f"SELECT predictionId, prediction, direction, type FROM predictions WHERE predictionId IN ({placeholders})",
                list(conflictIds),
            )
            for row in cursor.fetchall():
                conflictMap[row["predictionId"]] = {
                    "predictionId": row["predictionId"],
                    "prediction": row["prediction"],
                    "direction": row["direction"],
                    "type": row["type"],
                }
            conn2.close()
        except sqlite3.Error as e:
            logger.error("list_predictions_conflicts_failed", error=str(e))

    # 填充 sourceName 和 conflictingPrediction
    for p in predictions:
        p["actualOutcome"] = safeJson(p.get("actualOutcome"))
        p["sourceName"] = sourceNameMap.get(p.get("sourceId", ""), "")
        conflictId = p.get("conflictingPredictionId", "")
        p["conflictingPrediction"] = conflictMap.get(conflictId) if conflictId else None

    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "predictions": predictions,
    }


@app.get("/api/v1/dashboard/feedback")
async def listFeedback(
    feedbackType: Optional[str] = Query(None, description="反馈类型筛选"),
    targetSystem: Optional[str] = Query(None, description="目标系统筛选"),
    status: Optional[str] = Query(None, description="状态筛选"),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> Dict[str, Any]:
    """获取反馈记录列表。"""
    dbPath = getDbPath()
    logger_ = FeedbackLogger(dbPath=dbPath)

    records = logger_.getRecords(
        feedbackType=feedbackType,
        targetSystem=targetSystem,
        status=status,
        limit=limit,
    )

    return {
        "total": len(records),
        "limit": limit,
        "offset": offset,
        "records": records,
    }


@app.get("/api/v1/dashboard/source-stats")
async def getSourceStats() -> Dict[str, Any]:
    """获取信源统计（Layer 5 信源排行榜）。

    返回两部分数据：
        - predictionStats: 基于预测验证的准确率统计（来自 SQLite predictions 表，可能为空）
        - sourceQuality: 信源质量统计（来自 PostgreSQL sources 表，包含 authorityScore/reliabilityScore/signalCount）

    Layer 5 设计意图：信源排行榜展示各信源的质量指标，用于指导 S3 权重调整。
    当预测验证闭环尚未运行时，仍可展示信源的基础质量指标。
    """
    dbPath = getDbPath()
    conn = getFeedbackDb(dbPath)
    predictionStats = []
    try:
        # 按信源聚合预测准确率（可能为空）
        cursor = conn.execute(
            """
            SELECT
                sourceId,
                COUNT(*) as total,
                SUM(CASE WHEN status = 'verified' THEN 1 ELSE 0 END) as verified,
                SUM(CASE WHEN status = 'falsified' THEN 1 ELSE 0 END) as falsified,
                AVG(accuracyScore) as avgAccuracy,
                AVG(confidence) as avgConfidence
            FROM predictions
            WHERE sourceId IS NOT NULL AND sourceId != ''
              AND status IN ('verified', 'falsified')
            GROUP BY sourceId
            ORDER BY total DESC
            """
        )
        for row in cursor.fetchall():
            total = row["total"]
            verified = row["verified"]
            accuracy = verified / total if total > 0 else 0
            predictionStats.append({
                "sourceId": row["sourceId"],
                "total": total,
                "verified": verified,
                "falsified": row["falsified"],
                "accuracy": round(accuracy, 4),
                "avgAccuracyScore": round(row["avgAccuracy"], 4) if row["avgAccuracy"] else None,
                "avgConfidence": round(row["avgConfidence"], 4) if row["avgConfidence"] else None,
            })
    except sqlite3.Error as e:
        logger.error("source_stats_prediction_failed", error=str(e))
    finally:
        conn.close()

    # 获取最近的信源拉取健康检查报告（ingest_report + daily_brief + daily）
    healthChecks = []
    try:
        conn2 = getFeedbackDb(dbPath)
        cursor = conn2.execute(
            """
            SELECT reportId, reportType, title, overallScore, generatedAt, generatedBy
            FROM reports
            WHERE reportType IN ('ingest_report', 'daily_brief', 'daily')
            ORDER BY generatedAt DESC
            LIMIT 20
            """
        )
        for row in cursor.fetchall():
            reportType = row["reportType"]
            # 根据报告类型判断频率：ingest_report=hour，daily_brief/daily=day
            frequency = "hour" if reportType == "ingest_report" else "day"
            healthChecks.append({
                "reportId": row["reportId"],
                "reportType": reportType,
                "frequency": frequency,
                "title": row["title"],
                "successRate": round(row["overallScore"], 4) if row["overallScore"] is not None else None,
                "generatedAt": row["generatedAt"],
                "generatedBy": row["generatedBy"],
            })
        conn2.close()
    except sqlite3.Error as e:
        logger.error("source_stats_health_check_failed", error=str(e))

    # 从 PostgreSQL 读取信源质量统计
    sourceQuality = []
    try:
        pgConn = getPostgresConn()
        cursor = pgConn.cursor()
        cursor.execute(
            """
            SELECT
                s."sourceId", s."sourceName", s."sourceType", s.tier,
                s."authorityScore", s."reliabilityScore",
                s."lastFetchedAt",
                s.config,
                (SELECT COUNT(*) FROM signals sig WHERE sig."sourceId" = s."sourceId") as "signalCount"
            FROM sources s
            ORDER BY s.tier, s."authorityScore" DESC NULLS LAST
            """
        )
        for row in cursor.fetchall():
            config = row[7] if row[7] else {}
            # 检测信源是否被修复过（有 originalFeedUrl 字段）
            isFixed = "originalFeedUrl" in config if isinstance(config, dict) else False
            sourceQuality.append({
                "sourceId": row[0],
                "sourceName": row[1],
                "sourceType": row[2],
                "tier": row[3],
                "authorityScore": float(row[4]) if row[4] else None,
                "reliabilityScore": float(row[5]) if row[5] else None,
                "lastFetchedAt": row[6].isoformat() if row[6] else None,
                "signalCount": row[8],
                "isFixed": isFixed,
            })
        pgConn.close()
    except Exception as e:
        logger.error("source_stats_quality_failed", error=str(e))

    return {
        "totalSources": len(sourceQuality),
        "predictionStatsCount": len(predictionStats),
        "predictionStats": predictionStats,
        "sourceQuality": sourceQuality,
        "healthChecks": healthChecks,
    }


@app.get("/api/v1/dashboard/source-feedback")
async def getSourceFeedback() -> Dict[str, Any]:
    """获取信源反馈记录（Layer 5 信源反馈通道）。

    Layer 5 设计意图：信源反馈通道调整 S3 信源权重。
    当前系统通过 fix_failed_sources.py 脚本对失败信源进行修复（改用 Google News RSS），
    这是一种信源反馈行为。此接口从 PostgreSQL sources 表中提取被修复的信源记录。

    返回：
        - total: 反馈记录总数
        - records: 反馈记录列表
    """
    records = []
    try:
        pgConn = getPostgresConn()
        cursor = pgConn.cursor()
        cursor.execute(
            """
            SELECT
                s."sourceId", s."sourceName", s."sourceType", s.tier,
                s."authorityScore", s."reliabilityScore",
                s.config, s."lastFetchedAt"
            FROM sources s
            WHERE s.config ? 'originalFeedUrl'
            ORDER BY s.tier, s."sourceName"
            """
        )
        for row in cursor.fetchall():
            config = row[6] if row[6] else {}
            if not isinstance(config, dict):
                continue
            originalUrl = config.get("originalFeedUrl", "")
            currentUrl = config.get("feedUrl", "")
            records.append({
                "feedbackId": f"fb_src_{row[0]}",
                "feedbackType": "source",
                "targetSystem": "s3",
                "targetId": row[0],
                "sourceName": row[1],
                "sourceType": row[2],
                "tier": row[3],
                "action": "feedUrl_replace",
                "beforeValue": originalUrl,
                "afterValue": currentUrl,
                "reason": "原适配器拉取失败，改用 Google News RSS 作为替代信源",
                "authorityScore": float(row[4]) if row[4] else None,
                "reliabilityScore": float(row[5]) if row[5] else None,
                "appliedAt": row[7].isoformat() if row[7] else None,
                "status": "applied",
            })
        pgConn.close()
    except Exception as e:
        logger.error("source_feedback_failed", error=str(e))

    return {
        "total": len(records),
        "records": records,
    }


@app.get("/api/v1/dashboard/error-patterns")
async def getErrorPatterns() -> Dict[str, Any]:
    """获取错误模式统计（Layer 5 推理错误模式 + 信源拉取失败模式）。

    Layer 5 设计意图：推理错误模式识别用于指导 Layer 3 prompt 优化。
    当前系统尚未运行推理错误模式识别，但已积累信源拉取失败模式数据。

    返回：
        - reasoningPatterns: 推理错误模式（来自 SQLite reasoning_error_patterns 表，可能为空）
        - sourceFailurePatterns: 信源拉取失败模式（来自 PostgreSQL sources 表，按失败类型聚合）
    """
    dbPath = getDbPath()
    conn = getFeedbackDb(dbPath)
    reasoningPatterns = []
    try:
        cursor = conn.execute(
            """
            SELECT errorType, count, periodStart, periodEnd, commonFactor, examples, recommendations
            FROM reasoning_error_patterns
            ORDER BY periodStart DESC, count DESC
            LIMIT 50
            """
        )
        for row in cursor.fetchall():
            reasoningPatterns.append({
                "errorType": row["errorType"],
                "count": row["count"],
                "periodStart": row["periodStart"],
                "periodEnd": row["periodEnd"],
                "commonFactor": row["commonFactor"],
                "examples": safeJson(row["examples"]),
                "recommendations": safeJson(row["recommendations"]),
            })
    except sqlite3.Error as e:
        logger.error("error_patterns_reasoning_failed", error=str(e))
    finally:
        conn.close()

    # 从 PostgreSQL 读取信源拉取失败模式
    sourceFailurePatterns = []
    try:
        pgConn = getPostgresConn()
        cursor = pgConn.cursor()
        # 查询被修复的信源（有 originalFeedUrl 字段），按 sourceType 聚合
        cursor.execute(
            """
            SELECT
                s."sourceType",
                COUNT(*) as failure_count,
                array_agg(s."sourceId" ORDER BY s."sourceId") as source_ids,
                array_agg(s."sourceName" ORDER BY s."sourceId") as source_names
            FROM sources s
            WHERE s.config ? 'originalFeedUrl'
            GROUP BY s."sourceType"
            ORDER BY failure_count DESC
            """
        )
        for row in cursor.fetchall():
            sourceType = row[0]
            count = row[1]
            sourceIds = row[2] if row[2] else []
            sourceNames = row[3] if row[3] else []
            # 根据 sourceType 推断失败原因
            failureReason = {
                "web": "Web 适配器解析失败（页面结构变化/反爬机制）",
                "rss": "RSS feed 不可用或格式错误",
                "api": "API 接口变更或鉴权失败",
                "newsletter": "Newsletter 解析失败",
                "social": "Social 信源访问受限",
            }.get(sourceType, "未知失败原因")

            examples = [f"{sid} ({sname})" for sid, sname in zip(sourceIds[:5], sourceNames[:5])]
            recommendations = [
                "已修复：改用 Google News RSS 作为替代信源",
                "建议：定期检查原信源是否恢复，如恢复则切回原适配器",
                "建议：对同类信源增加监控告警",
            ]

            sourceFailurePatterns.append({
                "errorType": f"source_fetch_failure_{sourceType}",
                "sourceType": sourceType,
                "count": count,
                "failureReason": failureReason,
                "commonFactor": f"{sourceType} 类型信源适配器失败",
                "examples": examples,
                "recommendations": recommendations,
                "sourceIds": sourceIds,
            })
        pgConn.close()
    except Exception as e:
        logger.error("error_patterns_source_failed", error=str(e))

    return {
        "totalPatterns": len(reasoningPatterns) + len(sourceFailurePatterns),
        "reasoningPatternsCount": len(reasoningPatterns),
        "sourceFailurePatternsCount": len(sourceFailurePatterns),
        "reasoningPatterns": reasoningPatterns,
        "sourceFailurePatterns": sourceFailurePatterns,
    }


@app.get("/api/v1/dashboard/feedback-stats")
async def getFeedbackStats() -> Dict[str, Any]:
    """获取反馈统计。"""
    dbPath = getDbPath()
    logger_ = FeedbackLogger(dbPath=dbPath)
    stats = logger_.getStats()
    return stats.toDict()


# =============================================================================
# 信源管理 API（从 PostgreSQL 读取）
# =============================================================================

@app.get("/api/v1/dashboard/sources")
async def listSources(
    tier: Optional[int] = Query(None, description="按 Tier 筛选 (1/2/3)"),
    sourceType: Optional[str] = Query(None, description="按类型筛选 (rss/api/web/social)"),
) -> Dict[str, Any]:
    """获取信源列表（从 PostgreSQL sources 表读取）。

    返回所有已配置的信源，包括：
        - sourceId / sourceName / sourceType / tier
        - authorityScore / reliabilityScore
        - config（RSS URL 等）
        - lastFetchedAt（最后抓取时间）
        - signalCount（该信源的信号数）
    """
    try:
        conn = getPostgresConn()
        cursor = conn.cursor()

        sql = """
            SELECT
                s."sourceId", s."sourceName", s."sourceType", s.tier,
                s."authorityScore", s."reliabilityScore",
                s.config, s."lastFetchedAt",
                (SELECT COUNT(*) FROM signals sig WHERE sig."sourceId" = s."sourceId") as "signalCount"
            FROM sources s
            WHERE 1=1
        """
        params: List[Any] = []

        if tier is not None:
            sql += ' AND s.tier = %s'
            params.append(tier)
        if sourceType:
            sql += ' AND s."sourceType" = %s'
            params.append(sourceType)

        sql += ' ORDER BY s.tier, s."sourceName"'
        cursor.execute(sql, params)

        sources = []
        for row in cursor.fetchall():
            sources.append({
                "sourceId": row[0],
                "sourceName": row[1],
                "sourceType": row[2],
                "tier": row[3],
                "authorityScore": float(row[4]) if row[4] else None,
                "reliabilityScore": float(row[5]) if row[5] else None,
                "config": row[6] if row[6] else {},
                "lastFetchedAt": row[7].isoformat() if row[7] else None,
                "signalCount": row[8],
            })

        conn.close()

        return {
            "totalSources": len(sources),
            "sources": sources,
        }
    except Exception as e:
        logger.error("list_sources_failed", error=str(e))
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/v1/dashboard/signal-stats")
async def getSignalStats() -> Dict[str, Any]:
    """获取信号统计（从 PostgreSQL signals 表读取）。

    返回：
        - totalSignals: 信号总数
        - bySourceType: 按信源类型分组
        - byCompany: 按公司分组（Top 10）
        - byMetric: 按指标分组（Top 10）
        - recentSignals: 最近 10 条信号
    """
    try:
        conn = getPostgresConn()
        cursor = conn.cursor()

        # 信号总数
        cursor.execute("SELECT COUNT(*) FROM signals")
        totalSignals = cursor.fetchone()[0]

        # 按信源类型分组
        cursor.execute("""
            SELECT s."sourceType", COUNT(*) as cnt
            FROM signals sig
            JOIN sources s ON sig."sourceId" = s."sourceId"
            GROUP BY s."sourceType"
            ORDER BY cnt DESC
        """)
        bySourceType = {row[0]: row[1] for row in cursor.fetchall()}

        # 按公司分组（Top 10）
        cursor.execute("""
            SELECT company, COUNT(*) as cnt
            FROM signals
            WHERE company IS NOT NULL AND company != ''
            GROUP BY company
            ORDER BY cnt DESC
            LIMIT 10
        """)
        byCompany = {row[0]: row[1] for row in cursor.fetchall()}

        # 按指标分组（Top 10）
        cursor.execute("""
            SELECT metric, COUNT(*) as cnt
            FROM signals
            WHERE metric IS NOT NULL AND metric != ''
            GROUP BY metric
            ORDER BY cnt DESC
            LIMIT 10
        """)
        byMetric = {row[0]: row[1] for row in cursor.fetchall()}

        # 最近 10 条信号
        cursor.execute("""
            SELECT sig."signalId", sig."sourceId", s."sourceName",
                   sig.company, sig.metric, sig.direction, sig.confidence,
                   sig."signalType", sig.timestamp
            FROM signals sig
            LEFT JOIN sources s ON sig."sourceId" = s."sourceId"
            ORDER BY sig.timestamp DESC
            LIMIT 10
        """)
        recentSignals = []
        for row in cursor.fetchall():
            recentSignals.append({
                "signalId": row[0],
                "sourceId": row[1],
                "sourceName": row[2],
                "company": row[3],
                "metric": row[4],
                "direction": row[5],
                "confidence": float(row[6]) if row[6] else None,
                "signalType": row[7],
                "timestamp": row[8].isoformat() if row[8] else None,
            })

        conn.close()

        return {
            "totalSignals": totalSignals,
            "bySourceType": bySourceType,
            "byCompany": byCompany,
            "byMetric": byMetric,
            "recentSignals": recentSignals,
        }
    except Exception as e:
        logger.error("signal_stats_failed", error=str(e))
        raise HTTPException(status_code=500, detail=str(e))


# =============================================================================
# 静态文件服务（前端页面）
# =============================================================================

staticDir = os.path.join(os.path.dirname(__file__), "static")
if os.path.exists(staticDir):
    app.mount("/signal", StaticFiles(directory=staticDir, html=True), name="signal")


@app.get("/")
async def root():
    """根路由重定向到 /signal。"""
    return {"message": "Signal Dashboard", "url": "/signal"}


# =============================================================================
# 启动入口
# =============================================================================

if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("DASHBOARD_PORT", "8005"))
    uvicorn.run(
        "dashboard.api:app",
        host="0.0.0.0",
        port=port,
        reload=False,
    )
