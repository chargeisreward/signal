#!/usr/bin/env python3
"""周期报告生成脚本 — 生成周报/双周报/月报。

报告类型：
    - weekly_report: 周报，整合本周的 daily_brief + incremental_analysis
    - biweekly_report: 双周报，整合两周的报告
    - monthly_report: 月报，整合本月报告 + 预测追踪 + 信源/分析错误评估 + 信息获取缺口

推送策略：
    - 周报/双周报/月报：推送飞书 + 微信（ServerFan）
    - 增量分析：不推送 IM（仅 web 端可见）
    - 信源拉取报告(ingest_report)：不推送 IM（health check）

用法:
    python3 -m scripts.generate_periodic_report --type weekly
    python3 -m scripts.generate_periodic_report --type biweekly
    python3 -m scripts.generate_periodic_report --type monthly
    python3 -m scripts.generate_periodic_report --type monthly --no-push

环境变量:
    AGNISAI_API_KEY — agnisai API 密钥
    POSTGRES_PASSWORD — PostgreSQL 密码
    SERVERFAN_TOKEN — ServerFan 推送 token
    FEEDBACK_DB_PATH — SQLite 数据库路径
"""
import argparse
import asyncio
import json
import os
import sqlite3
import sys
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx
import psycopg2
import structlog

# 项目根目录
projectRoot = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, projectRoot)

# 加载 .env 文件中的环境变量
try:
    from dotenv import load_dotenv
    envPath = os.path.expanduser("~/.openclaw/.env")
    if os.path.exists(envPath):
        load_dotenv(envPath)
except ImportError:
    pass

# structlog 配置
structlog.configure(
    processors=[
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.add_log_level,
        structlog.processors.JSONRenderer(),
    ],
)
logger = structlog.get_logger(__name__)

# agnisai API 配置
AGNISAI_API_BASE = "https://apihub.agnes-ai.com/v1"
AGNISAI_MODEL = "agnes-2.0-flash"
AGNISAI_TIMEOUT = 90

# PostgreSQL 配置
PG_HOST = os.environ.get("POSTGRES_HOST", "localhost")
PG_PORT = int(os.environ.get("POSTGRES_PORT", "5432"))
PG_USER = os.environ.get("POSTGRES_USER", "loop")
PG_PASSWORD = os.environ.get("POSTGRES_PASSWORD", "change_me_in_production")
PG_DB = os.environ.get("POSTGRES_DB", "loopengneering")

# SQLite 配置
SQLITE_DB_PATH = os.environ.get(
    "FEEDBACK_DB_PATH",
    os.path.join(projectRoot, "report_engine/data/reports.db"),
)

# 报告类型配置
REPORT_CONFIG = {
    "daily": {
        "reportType": "daily_analysis",
        "displayName": "日报",
        "days": 1,
        "sourceReportTypes": ["incremental_analysis"],  # 日报只整合当天的增量分析
    },
    "weekly": {
        "reportType": "weekly_report",
        "displayName": "周报",
        "days": 7,
        "sourceReportTypes": ["daily_analysis", "incremental_analysis"],  # 周报整合日报+增量分析
    },
    "biweekly": {
        "reportType": "biweekly_report",
        "displayName": "双周报",
        "days": 14,
        "sourceReportTypes": ["daily_analysis", "incremental_analysis"],
    },
    "monthly": {
        "reportType": "monthly_report",
        "displayName": "月报",
        "days": 30,
        "sourceReportTypes": ["daily_analysis", "incremental_analysis"],
    },
}


# =============================================================================
# LLM 调用
# =============================================================================
async def callAgnisai(
    systemPrompt: str,
    userPrompt: str,
    apiKey: str,
    maxTokens: int = 6000,
) -> str:
    """调用 agnisai API（OpenAI 兼容格式）。

    Args:
        systemPrompt: 系统提示词
        userPrompt: 用户提示词
        apiKey: agnisai API Key
        maxTokens: 最大输出 token 数

    Returns:
        str: LLM 返回的文本
    """
    headers = {
        "Authorization": f"Bearer {apiKey}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": AGNISAI_MODEL,
        "messages": [
            {"role": "system", "content": systemPrompt},
            {"role": "user", "content": userPrompt},
        ],
        "max_tokens": maxTokens,
        "temperature": 0.3,
    }

    async with httpx.AsyncClient(timeout=AGNISAI_TIMEOUT) as client:
        response = await client.post(
            f"{AGNISAI_API_BASE}/chat/completions",
            json=payload,
            headers=headers,
        )
        response.raise_for_status()
        data = response.json()
        return data["choices"][0]["message"]["content"]


# =============================================================================
# 数据库操作
# =============================================================================
def fetchReportsInPeriod(days: int, sourceReportTypes: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """从 SQLite 读取指定天数内的分析类报告。

    Args:
        days: 天数（1=日报，7=周报，14=双周报，30=月报）
        sourceReportTypes: 要查询的报告类型列表，默认为 incremental_analysis

    Returns:
        List[Dict]: 报告列表（含 reportId/reportType/title/markdown/generatedAt）
    """
    if sourceReportTypes is None:
        sourceReportTypes = ["incremental_analysis"]

    conn = sqlite3.connect(SQLITE_DB_PATH)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()

    sinceDate = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()

    # 构造 IN 子句的占位符
    placeholders = ",".join("?" * len(sourceReportTypes))
    cursor.execute(
        f"""
        SELECT reportId, reportType, title, markdown, generatedAt, overallScore
        FROM reports
        WHERE reportType IN ({placeholders})
          AND generatedAt >= ?
        ORDER BY generatedAt ASC
        """,
        sourceReportTypes + [sinceDate],
    )

    reports = [dict(row) for row in cursor.fetchall()]
    conn.close()

    logger.info("reports_fetched", period_days=days, count=len(reports))
    return reports


def fetchSourceErrorsInPeriod(days: int) -> List[Dict[str, Any]]:
    """从 PostgreSQL 读取指定天数内的信源错误信息。

    检查被修复的信源（有 originalFeedUrl 字段），作为信源错误评估的输入。

    Args:
        days: 天数

    Returns:
        List[Dict]: 信源错误列表
    """
    errors = []
    try:
        conn = psycopg2.connect(
            host=PG_HOST,
            port=PG_PORT,
            user=PG_USER,
            password=PG_PASSWORD,
            dbname=PG_DB,
        )
        cursor = conn.cursor()

        # 查询被修复的信源
        cursor.execute(
            """
            SELECT
                s."sourceId", s."sourceName", s."sourceType", s.tier,
                s.config->>'originalFeedUrl' as original_url,
                s.config->>'feedUrl' as current_url,
                s."lastFetchedAt"
            FROM sources s
            WHERE s.config ? 'originalFeedUrl'
            ORDER BY s.tier, s."sourceName"
            """
        )

        for row in cursor.fetchall():
            errors.append({
                "sourceId": row[0],
                "sourceName": row[1],
                "sourceType": row[2],
                "tier": row[3],
                "originalUrl": row[4],
                "currentUrl": row[5],
                "lastFetchedAt": row[6].isoformat() if row[6] else None,
                "errorType": "adapter_failure",
                "fixAction": "改用 Google News RSS 替代",
            })

        conn.close()
    except Exception as e:
        logger.error("source_errors_fetch_failed", error=str(e))

    return errors


def fetchSignalStatsInPeriod(days: int) -> Dict[str, Any]:
    """从 PostgreSQL 读取指定天数内的信号统计。

    Args:
        days: 天数

    Returns:
        Dict: 信号统计信息
    """
    stats = {
        "totalSignals": 0,
        "bySource": [],
        "byMetric": {},
    }
    try:
        conn = psycopg2.connect(
            host=PG_HOST,
            port=PG_PORT,
            user=PG_USER,
            password=PG_PASSWORD,
            dbname=PG_DB,
        )
        cursor = conn.cursor()

        sinceDate = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()

        # 总信号数
        cursor.execute(
            'SELECT COUNT(*) FROM signals WHERE "extractedAt" >= %s',
            (sinceDate,),
        )
        stats["totalSignals"] = cursor.fetchone()[0]

        # 按信源统计
        cursor.execute(
            """
            SELECT s."sourceName", COUNT(*) as cnt
            FROM signals sig
            JOIN sources s ON sig."sourceId" = s."sourceId"
            WHERE sig."extractedAt" >= %s
            GROUP BY s."sourceName"
            ORDER BY cnt DESC
            LIMIT 20
            """,
            (sinceDate,),
        )
        for row in cursor.fetchall():
            stats["bySource"].append({"sourceName": row[0], "count": row[1]})

        conn.close()
    except Exception as e:
        logger.error("signal_stats_fetch_failed", error=str(e))

    return stats


def saveReportToDb(reportMd: str, reportType: str, title: str, overallScore: float = 0.0) -> str:
    """将报告写入 SQLite reports 表。

    Args:
        reportMd: Markdown 格式报告
        reportType: 报告类型
        title: 报告标题
        overallScore: 综合评分

    Returns:
        str: 报告 ID
    """
    reportId = f"rpt_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:6]}"

    conn = sqlite3.connect(SQLITE_DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO reports
            ("reportId", "reportType", title, markdown, deltas,
             "overallScore", "overallConfidence", "templateVersion",
             "generatedAt", "generatedBy", status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            reportId,
            reportType,
            title,
            reportMd,
            "[]",
            overallScore,
            0.0,
            "1.0",
            datetime.now(timezone.utc).isoformat(),
            "periodic_script",
            "published",
        ),
    )
    conn.commit()
    conn.close()

    logger.info("report_saved", reportId=reportId, reportType=reportType)
    return reportId


# =============================================================================
# 预测提取与保存
# =============================================================================
PREDICTION_EXTRACTION_PROMPT = """你是一位 AI 算力产业分析师。从给定的报告中提取可验证的预测项。

预测项是报告中明确提出的、可以在未来验证的判断或预测，例如：
- 某公司营收/出货量将增长/下降 X%
- 某产品将在某时点发布/量产
- 某技术路线将取代另一技术路线
- 某市场价格将上涨/下跌
- 某公司产能将扩张/收缩

每个预测项包含：
- type: 预测类型（company_impact=公司影响/supply_constraint=供需约束/tech_shift=技术切换/propagation=传导效应）
- prediction: 预测内容（中文，一句话描述）
- direction: 方向（up=增长/down=下降/flat=持平/shortage=短缺/oversupply=过剩）
- predictedValue: 预测值（如 "30%"、"500亿美元"，无则填 ""）
- predictedTiming: 预测时点（如 "2026 Q3"、"2026年下半年"、"3个月内"）
- confidence: 置信度（0.0-1.0，基于报告中的证据强度）
- verificationMethod: 验证方式（如 "财报数据"、"产品发布会"、"市场报价"）
- sourceNames: 提出该预测的信源名称列表（从报告中信源信息分析，如 ["NVIDIA 官方","TSMC 财报"]，无明确信源则填 []）
- conflictMarker: 对立预测标记（如果存在相反预测，填 "conflict_A"/"conflict_B" 等相同标记，无则填 ""）

对立预测处理：如果不同信源对同一指标预测差异大或方向相反，提取为2条预测，关联不同的信源，并设置相同的 conflictMarker。

返回 JSON 数组，格式：
[
  {
    "type": "company_impact",
    "prediction": "NVIDIA 2026 Q3 营收将同比增长 30%",
    "direction": "up",
    "predictedValue": "30%",
    "predictedTiming": "2026 Q3",
    "confidence": 0.8,
    "verificationMethod": "财报数据",
    "sourceNames": ["NVIDIA 官方"],
    "conflictMarker": ""
  }
]

如果报告中没有可验证的预测，返回空数组 []。只返回 JSON，不要其他文字。"""


def parseTimingToExpiry(timing: str) -> str:
    """将预测时点转换为过期时间（ISO 格式）。

    Args:
        timing: 预测时点（如 "2026 Q3"、"2026年下半年"、"3个月内"）

    Returns:
        str: 过期时间 ISO 字符串
    """
    now = datetime.now(timezone.utc)
    timing = timing.strip()

    # 匹配 "N个月内"
    import re
    m = re.match(r"(\d+)\s*个?月", timing)
    if m:
        months = int(m.group(1))
        return (now + timedelta(days=months * 30)).isoformat()

    # 匹配 "N周内"
    m = re.match(r"(\d+)\s*周", timing)
    if m:
        weeks = int(m.group(1))
        return (now + timedelta(weeks=weeks)).isoformat()

    # 匹配 "N天内"
    m = re.match(r"(\d+)\s*天", timing)
    if m:
        days = int(m.group(1))
        return (now + timedelta(days=days)).isoformat()

    # 匹配 "2026 Q3" 等季度格式
    m = re.match(r"(\d{4})\s*Q([1-4])", timing)
    if m:
        year = int(m.group(1))
        quarter = int(m.group(2))
        # Q1=3月31, Q2=6月30, Q3=9月30, Q4=12月31
        month = quarter * 3
        day = 30 if month in (6, 9) else 31
        expiry = datetime(year, month, day, 23, 59, 59, tzinfo=timezone.utc)
        # 如果过期时间已过，延长到未来
        if expiry < now:
            expiry = now + timedelta(days=90)
        return expiry.isoformat()

    # 匹配 "2026年上半年/下半年"
    m = re.match(r"(\d{4})\s*年?(上|下)半年", timing)
    if m:
        year = int(m.group(1))
        half = m.group(2)
        if half == "上":
            expiry = datetime(year, 6, 30, 23, 59, 59, tzinfo=timezone.utc)
        else:
            expiry = datetime(year, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
        if expiry < now:
            expiry = now + timedelta(days=90)
        return expiry.isoformat()

    # 匹配 "2026年底"
    m = re.match(r"(\d{4})\s*年底", timing)
    if m:
        year = int(m.group(1))
        expiry = datetime(year, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
        if expiry < now:
            expiry = now + timedelta(days=90)
        return expiry.isoformat()

    # 默认 90 天后过期
    return (now + timedelta(days=90)).isoformat()


def resolveSourceNamesToIds(sourceNames: List[str]) -> Tuple[str, List[str]]:
    """将信源名称列表映射到 PostgreSQL sources 表的 sourceId。

    通过模糊匹配 sourceName，返回主信源ID（第一个匹配的）和所有匹配的信源ID列表。

    Args:
        sourceNames: LLM 返回的信源名称列表

    Returns:
        Tuple[primarySourceId, allSourceIds]: 主信源ID（第一个匹配的，无匹配则空字符串）和所有匹配的信源ID列表
    """
    if not sourceNames:
        return "", []

    try:
        conn = psycopg2.connect(
            host=PG_HOST,
            port=PG_PORT,
            user=PG_USER,
            password=PG_PASSWORD,
            dbname=PG_DB,
        )
        cursor = conn.cursor()

        allSourceIds = []
        primarySourceId = ""

        for name in sourceNames:
            if not name or not name.strip():
                continue
            # 模糊匹配 sourceName（ILIKE 不区分大小写）
            cursor.execute(
                'SELECT "sourceId" FROM sources WHERE "sourceName" ILIKE %s ORDER BY tier LIMIT 1',
                (f"%{name.strip()}%",),
            )
            row = cursor.fetchone()
            if row:
                sourceId = row[0]
                if sourceId not in allSourceIds:
                    allSourceIds.append(sourceId)
                if not primarySourceId:
                    primarySourceId = sourceId

        conn.close()
        logger.info(
            "source_names_resolved",
            inputNames=sourceNames,
            matched=len(allSourceIds),
            primaryId=primarySourceId,
        )
        return primarySourceId, allSourceIds

    except Exception as e:
        logger.error("source_names_resolve_failed", error=str(e))
        return "", []


async def extractPredictionsFromReport(
    reportId: str,
    reportMd: str,
    apiKey: str,
) -> List[Dict[str, Any]]:
    """使用 LLM 从报告内容中提取可验证预测项。

    增强功能：
    - LLM 返回的预测项包含 sourceNames 字段（信源名称列表）
    - 调用 resolveSourceNamesToIds() 将信源名称映射到 sourceId
    - 处理对立预测：相同 conflictMarker 的预测互设 conflictingPredictionId

    Args:
        reportId: 关联报告 ID
        reportMd: 报告 Markdown 内容
        apiKey: agnisai API Key

    Returns:
        List[Dict]: 预测项列表
    """
    # 截取报告前 4000 字符（避免 token 过多）
    content = reportMd[:4000]

    userPrompt = f"请从以下报告中提取可验证的预测项：\n\n{content}"

    try:
        result = await callAgnisai(
            systemPrompt=PREDICTION_EXTRACTION_PROMPT,
            userPrompt=userPrompt,
            apiKey=apiKey,
            maxTokens=2500,
        )

        # 解析 JSON
        result = result.strip()
        if result.startswith("```"):
            # 移除 markdown 代码块标记
            result = result.split("\n", 1)[1] if "\n" in result else result
            result = result.rsplit("```", 1)[0]

        predictions = json.loads(result)

        # 为每个预测添加 ID 和时间信息
        now = datetime.now(timezone.utc).isoformat()
        for pred in predictions:
            pred["predictionId"] = f"pred_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:6]}"
            pred["reportId"] = reportId
            pred["status"] = "pending"
            pred["createdAt"] = now
            pred["expiresAt"] = parseTimingToExpiry(pred.get("predictedTiming", ""))
            # 确保 confidence 在 0-1 之间
            conf = pred.get("confidence", 0.5)
            pred["confidence"] = max(0.0, min(1.0, float(conf)))

            # 解析信源名称到 sourceId
            sourceNames = pred.get("sourceNames", []) or []
            primarySourceId, allSourceIds = resolveSourceNamesToIds(sourceNames)
            pred["sourceId"] = primarySourceId
            pred["allSourceIds"] = allSourceIds  # 保存所有匹配的信源ID（用于后续分析）
            pred["sourceNames"] = sourceNames  # 保留原始信源名称

        # 处理对立预测：相同 conflictMarker 的预测互设 conflictingPredictionId
        conflictGroups: Dict[str, List[Dict[str, Any]]] = {}
        for pred in predictions:
            marker = pred.get("conflictMarker", "")
            if marker:
                if marker not in conflictGroups:
                    conflictGroups[marker] = []
                conflictGroups[marker].append(pred)

        for marker, group in conflictGroups.items():
            if len(group) >= 2:
                # 取前两条作为对立预测，互设 conflictingPredictionId
                predA = group[0]
                predB = group[1]
                predA["conflictingPredictionId"] = predB["predictionId"]
                predB["conflictingPredictionId"] = predA["predictionId"]
                logger.info(
                    "conflict_predictions_linked",
                    marker=marker,
                    predA=predA["predictionId"],
                    predB=predB["predictionId"],
                )

        logger.info("predictions_extracted", reportId=reportId, count=len(predictions))
        return predictions

    except json.JSONDecodeError as e:
        logger.error("prediction_parse_failed", error=str(e))
        return []
    except Exception as e:
        logger.error("prediction_extraction_failed", error=str(e))
        return []


def savePredictionsToDb(predictions: List[Dict[str, Any]]) -> int:
    """将预测项写入 SQLite predictions 表。

    增强功能：
    - 写入 sourceId 字段（从信源名称解析得到）
    - 写入 conflictingPredictionId 字段（对立预测互引）

    Args:
        predictions: 预测项列表

    Returns:
        int: 成功写入的数量
    """
    if not predictions:
        return 0

    conn = sqlite3.connect(SQLITE_DB_PATH)
    cursor = conn.cursor()

    count = 0
    for pred in predictions:
        try:
            cursor.execute(
                """
                INSERT INTO predictions
                    (predictionId, reportId, type, prediction, direction,
                     predictedTiming, confidence, verificationMethod,
                     status, actualOutcome, accuracyScore, verifiedAt,
                     expiresAt, createdAt, sourceId, conflictingPredictionId)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pred["predictionId"],
                    pred["reportId"],
                    pred.get("type", "company_impact"),
                    pred.get("prediction", ""),
                    pred.get("direction", "flat"),
                    pred.get("predictedTiming", ""),
                    pred.get("confidence", 0.5),
                    pred.get("verificationMethod", ""),
                    pred.get("status", "pending"),
                    None,  # actualOutcome — 验证后填入
                    None,  # accuracyScore — 验证后填入
                    None,  # verifiedAt — 验证后填入
                    pred.get("expiresAt", ""),
                    pred.get("createdAt", ""),
                    pred.get("sourceId", ""),  # 信源ID（从信源名称解析）
                    pred.get("conflictingPredictionId", ""),  # 对立预测ID（互引）
                ),
            )
            count += 1
        except sqlite3.IntegrityError:
            logger.warning("prediction_duplicate_skipped", predictionId=pred.get("predictionId"))

    conn.commit()
    conn.close()

    logger.info("predictions_saved", count=count)
    return count


# =============================================================================
# 报告生成
# =============================================================================
DAILY_SYSTEM_PROMPT = """你是一位 AI 算力产业分析师。请基于今天的增量分析报告，生成一份信息汇总分析日报。

日报要求：
1. 整合今天所有增量分析的关键信息，避免简单拼接
2. 按主题分类归纳（供需动态/技术路线/公司动态/资本开支/政策法规）
3. 识别今天的重点事件和趋势变化
4. 提取可验证的预测项（明确预测内容、方向、预期时点）

输出格式（Markdown）：
# AI 算力产业日报 {date}

## 今日概览
（今天最重要的 3-5 个变化）

## 供需动态
（GPU/HBM/晶圆代工等供需变化）

## 技术路线
（新技术/新工艺/新产品动态）

## 公司动态
（财报/高管变动/战略合作等）

## 资本开支
（建厂/扩产/设备投资等）

## 预测追踪
（从今日信息中提取的可验证预测，每条含预测内容、方向、预期验证时点）

## 明日关注
（明天需关注的重点）

---
*本日报基于今日 {report_count} 份增量分析报告自动整合生成*

只基于给定的报告内容进行整合分析，不要编造信息。如果信息不足，如实说明。"""


WEEKLY_SYSTEM_PROMPT = """你是一位 AI 算力产业分析师。请基于本周内的日报和增量分析报告，生成一份周报。

周报要求：
1. 整合本周所有报告的关键信息，避免简单拼接
2. 按主题分类归纳（供需动态/技术路线/公司动态/资本开支/政策法规）
3. 识别本周的趋势变化和重要事件
4. 提供下周展望

输出格式（Markdown）：
# AI 算力产业周报 {week_range}

## 本周概览
（本周最重要的 3-5 个变化）

## 供需动态
（GPU/HBM/晶圆代工等供需变化汇总）

## 技术路线
（新技术/新工艺/新产品动态汇总）

## 公司动态
（财报/高管变动/战略合作等汇总）

## 资本开支
（建厂/扩产/设备投资等汇总）

## 趋势分析
（本周趋势变化分析）

## 下周展望
（下周需关注的重点）

---
*本报告基于本周 {report_count} 份日报/增量分析报告自动整合生成*

只基于给定的报告内容进行整合分析，不要编造信息。如果信息不足，如实说明。"""


BIWEEKLY_SYSTEM_PROMPT = """你是一位 AI 算力产业分析师。请基于过去两周的日报和增量分析报告，生成一份双周报。

双周报要求：
1. 整合两周内的关键信息，识别持续性的趋势和短期波动
2. 按主题分类归纳（供需动态/技术路线/公司动态/资本开支/政策法规）
3. 对比两周变化，识别加速/减速/反转的趋势
4. 提供未来两周展望

输出格式（Markdown）：
# AI 算力产业双周报 {period_range}

## 双周概览
（双周内最重要的 5-8 个变化）

## 趋势对比
（第一周 vs 第二周的变化对比）

## 供需动态
（供需变化汇总及趋势）

## 技术路线
（技术动态汇总及趋势）

## 公司动态
（公司动态汇总）

## 资本开支
（资本开支汇总）

## 持续关注项
（需要持续跟踪的重要事项）

## 未来两周展望

---
*本报告基于双周内 {report_count} 份日报/增量分析报告自动整合生成*

只基于给定的报告内容进行整合分析，不要编造信息。"""


MONTHLY_SYSTEM_PROMPT = """你是一位 AI 算力产业分析师。请基于本月内的日报和增量分析报告，生成一份月报。

月报是 Loop Engineering 闭环系统的自评估报告，除了整合本月信息外，还需要进行预测追踪和系统自评估。

月报要求：
1. 整合本月所有报告的关键信息
2. 追踪本月内的预测准确性（哪些预测被验证/证伪）
3. 评估信源质量（哪些信源有误/失败）
4. 评估分析质量（哪些分析有误/偏差）
5. 识别信息获取缺口（哪些重要信息存在获取渠道但没有第一时间获取）

输出格式（Markdown）：
# AI 算力产业月报 {month_range}

## 一、本月概览
（本月最重要的 5-10 个变化）

## 二、供需动态
（GPU/HBM/晶圆代工等供需变化汇总）

## 三、技术路线
（新技术/新工艺/新产品动态汇总）

## 四、公司动态
（财报/高管变动/战略合作等汇总）

## 五、资本开支与市场趋势
（建厂/扩产/设备投资/市场份额变化）

## 六、预测追踪与自评估
### 6.1 本月预测回顾
（回顾本月增量分析中的预测，评估准确性）
### 6.2 预测验证结果
（哪些预测被验证/证伪/待验证）

## 七、信源质量评估
### 7.1 信源错误清单
（哪些信源本月出现错误/失败，原因分析）
### 7.2 信源改进建议
（针对失败信源的改进措施）

## 八、分析质量评估
### 8.1 分析偏差识别
（哪些分析存在偏差/错误，原因分析）
### 8.2 分析改进建议
（如何提升分析质量）

## 九、信息获取缺口分析
### 9.1 重要信息缺口
（哪些重要信息存在获取渠道但没有第一时间获取）
### 9.2 获取渠道改进
（如何改进信息获取的及时性和完整性）

## 十、下月展望
（下月需关注的重点和跟踪事项）

---
*本报告基于本月 {report_count} 份日报/增量分析报告自动整合生成*
*信源错误数: {source_error_count}*
*信号总数: {signal_count}*

只基于给定的报告内容进行整合分析，不要编造信息。如果信息不足，如实说明。对于信源错误和分析偏差，基于提供的客观数据进行评估。"""


async def generatePeriodicReport(
    reportType: str,
    days: int,
    reports: List[Dict[str, Any]],
    sourceErrors: List[Dict[str, Any]],
    signalStats: Dict[str, Any],
    apiKey: str,
) -> str:
    """使用 agnisai API 生成周期报告。

    Args:
        reportType: 报告类型（weekly/biweekly/monthly）
        days: 天数
        reports: 区间内的报告列表
        sourceErrors: 信源错误列表
        signalStats: 信号统计
        apiKey: agnisai API Key

    Returns:
        str: Markdown 格式报告
    """
    if not reports:
        now = datetime.now(timezone.utc)
        periodEnd = now.strftime("%Y-%m-%d")
        periodStart = (now - timedelta(days=days)).strftime("%Y-%m-%d")
        return f"""# AI 算力产业{REPORT_CONFIG[reportType]["displayName"]}

**报告区间**: {periodStart} ~ {periodEnd}

## 说明

本周期内无分析类报告（日报/增量分析），无法生成{REPORT_CONFIG[reportType]["displayName"]}。

可能原因：
- 信源拉取正常运行，但未触发增量分析
- 增量分析脚本未执行或无未处理内容

请在下次有分析报告后重新生成。"""

    # 计算报告区间
    now = datetime.now(timezone.utc)
    periodEnd = now.strftime("%Y-%m-%d")
    periodStart = (now - timedelta(days=days)).strftime("%Y-%m-%d")
    periodRange = f"{periodStart} ~ {periodEnd}"

    # 提取报告内容摘要（避免 token 过多，每份报告取前 2000 字符）
    reportSummaries = []
    for r in reports:
        md = r.get("markdown", "")
        # 截取关键内容
        summary = md[:2000] if len(md) > 2000 else md
        reportSummaries.append({
            "reportId": r["reportId"],
            "reportType": r["reportType"],
            "title": r["title"],
            "generatedAt": r["generatedAt"],
            "content": summary,
        })

    # 选择系统提示
    if reportType == "daily":
        systemPrompt = DAILY_SYSTEM_PROMPT
    elif reportType == "weekly":
        systemPrompt = WEEKLY_SYSTEM_PROMPT
    elif reportType == "biweekly":
        systemPrompt = BIWEEKLY_SYSTEM_PROMPT
    else:  # monthly
        systemPrompt = MONTHLY_SYSTEM_PROMPT

    # 替换模板变量
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    systemPrompt = systemPrompt.replace("{date}", today)
    systemPrompt = systemPrompt.replace("{week_range}", periodRange)
    systemPrompt = systemPrompt.replace("{period_range}", periodRange)
    systemPrompt = systemPrompt.replace("{month_range}", periodRange)
    systemPrompt = systemPrompt.replace("{report_count}", str(len(reports)))
    systemPrompt = systemPrompt.replace("{source_error_count}", str(len(sourceErrors)))
    systemPrompt = systemPrompt.replace("{signal_count}", str(signalStats.get("totalSignals", 0)))

    # 构造用户提示
    userPromptParts = [
        f"报告区间: {periodRange}",
        f"报告数量: {len(reports)}",
        f"信源错误数: {len(sourceErrors)}",
        f"信号总数: {signalStats.get('totalSignals', 0)}",
        "",
        "=== 区间内报告内容 ===",
    ]

    for i, r in enumerate(reportSummaries, 1):
        userPromptParts.append(f"\n--- 报告 {i}: {r['title']} ({r['reportType']}) ---")
        userPromptParts.append(r["content"])

    # 月报额外添加信源错误和信号统计信息
    if reportType == "monthly":
        userPromptParts.append("\n=== 信源错误清单 ===")
        if sourceErrors:
            for err in sourceErrors:
                userPromptParts.append(
                    f"- {err['sourceName']} ({err['sourceId']}, T{err['tier']}): "
                    f"原适配器失败，{err['fixAction']}，原URL: {err['originalUrl']}"
                )
        else:
            userPromptParts.append("本月无信源错误记录")

        userPromptParts.append("\n=== 信号统计 ===")
        userPromptParts.append(f"总信号数: {signalStats.get('totalSignals', 0)}")
        if signalStats.get("bySource"):
            userPromptParts.append("按信源分布（Top 20）:")
            for s in signalStats["bySource"]:
                userPromptParts.append(f"  - {s['sourceName']}: {s['count']} 条")

    userPrompt = "\n".join(userPromptParts)

    result = await callAgnisai(
        systemPrompt=systemPrompt,
        userPrompt=userPrompt,
        apiKey=apiKey,
        maxTokens=8000,
    )

    return result


# =============================================================================
# 推送
# =============================================================================
async def pushViaServerFan(content: str, title: str) -> bool:
    """通过 ServerFan 推送摘要到微信。

    Args:
        content: 推送内容
        title: 标题

    Returns:
        bool: 是否推送成功
    """
    token = os.environ.get("SERVERFAN_TOKEN", "")
    if not token:
        logger.error("serverfan_token_not_set")
        return False

    try:
        from report_engine.channels.serverfan_adapter import sendServerFanMessage
        # sendServerFanMessage 签名: (token, message, source, color)
        result = await sendServerFanMessage(
            token=token,
            message=content,
            source=f"Loop Engineering",
        )
        if result.success:
            logger.info("serverfan_push_ok", title=title, contentLen=len(content))
            return True
        else:
            logger.error("serverfan_push_failed", error=result.errorMessage)
            return False
    except Exception as e:
        logger.error("serverfan_push_error", error=str(e))
        return False


async def pushViaFeishu(reportMd: str, title: str, reportType: str = "weekly_report") -> bool:
    """通过飞书推送完整报告。

    使用 FeishuAdapter.deliver(report, reportContext, recipient) 接口，
    report 字典需包含 markdown/title/reportType 等字段。

    Args:
        reportMd: Markdown 格式报告
        title: 消息标题
        reportType: 报告类型（weekly_report/biweekly_report/monthly_report）

    Returns:
        bool: 是否推送成功
    """
    try:
        from report_engine.channels.feishu_adapter import FeishuAdapter
        adapter = FeishuAdapter()
        # 构造 report 字典，FeishuAdapter._formatImpl 会读取这些字段
        report = {
            "markdown": reportMd,
            "title": title,
            "reportType": reportType,
            "reportId": "",
        }
        # deliver(report, reportContext, recipient) — recipient 留空，使用默认配置
        result = await adapter.deliver(report, {}, {})
        if result.success:
            logger.info("feishu_periodic_push_ok", title=title, messageId=result.messageId)
            return True
        else:
            logger.error("feishu_periodic_push_failed", error=result.errorMessage)
            return False
    except Exception as e:
        logger.error("feishu_periodic_push_error", error=str(e))
        return False


def generatePushSummary(reportType: str, reportMd: str, reportCount: int) -> str:
    """生成 ServerFan 推送摘要（纯文本）。

    Args:
        reportType: 报告类型
        reportMd: 完整报告
        reportCount: 报告数量

    Returns:
        str: 纯文本摘要
    """
    displayName = REPORT_CONFIG[reportType]["displayName"]
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    # 提取报告前 500 字符作为摘要
    summary = reportMd[:500].replace("#", "").replace("*", "")
    if len(reportMd) > 500:
        summary += "..."

    lines = [
        f"AI算力产业{displayName} {now}",
        "",
        f"基于 {reportCount} 份分析报告整合生成",
        "",
        summary,
    ]

    return "\n".join(lines)


# =============================================================================
# 主流程
# =============================================================================
async def runGenerate(reportType: str, push: bool = True) -> None:
    """生成周期报告主流程。

    Args:
        reportType: 报告类型（daily/weekly/biweekly/monthly）
        push: 是否推送 IM
    """
    config = REPORT_CONFIG.get(reportType)
    if not config:
        print(f"错误：未知报告类型 {reportType}，支持: daily/weekly/biweekly/monthly")
        return

    days = config["days"]
    displayName = config["displayName"]
    sourceReportTypes = config.get("sourceReportTypes", ["incremental_analysis"])
    dbReportType = config["reportType"]

    print(f"=== 生成{displayName} ===")
    print(f"时间: {datetime.now(timezone.utc).isoformat()}")
    print(f"区间: 过去 {days} 天")
    print()

    # 获取 API Key
    apiKey = os.environ.get("AGNISAI_API_KEY", "")
    if not apiKey:
        envPath = os.path.expanduser("~/.openclaw/.env")
        if os.path.exists(envPath):
            with open(envPath) as f:
                for line in f:
                    if line.startswith("AGNISAI_API_KEY="):
                        apiKey = line.split("=", 1)[1].strip()
                        break

    if not apiKey:
        print("错误：未找到 AGNISAI_API_KEY")
        return

    # 1. 读取区间内报告
    print(f"1. 读取过去 {days} 天的分析报告...")
    reports = fetchReportsInPeriod(days, sourceReportTypes)
    print(f"   读取 {len(reports)} 份报告")
    for r in reports:
        print(f"   - {r['reportType']} | {r['title'][:40]} | {r['generatedAt']}")

    # 2. 读取信源错误（月报需要）
    sourceErrors = []
    signalStats = {"totalSignals": 0, "bySource": []}
    if reportType == "monthly":
        print("\n2. 读取信源错误信息...")
        sourceErrors = fetchSourceErrorsInPeriod(days)
        print(f"   发现 {len(sourceErrors)} 个信源错误")

        print("\n3. 读取信号统计...")
        signalStats = fetchSignalStatsInPeriod(days)
        print(f"   总信号数: {signalStats['totalSignals']}")

    # 3. 生成报告
    print(f"\n{'4' if reportType == 'monthly' else '2'}. 调用 LLM 生成{displayName}...")
    reportMd = await generatePeriodicReport(
        reportType=reportType,
        days=days,
        reports=reports,
        sourceErrors=sourceErrors,
        signalStats=signalStats,
        apiKey=apiKey,
    )
    print(f"   报告生成完成，长度: {len(reportMd)} 字符")

    # 4. 保存报告到文件
    reportDir = os.path.join(projectRoot, "reports")
    os.makedirs(reportDir, exist_ok=True)
    reportFile = os.path.join(
        reportDir,
        f"{reportType}_{datetime.now(timezone.utc).strftime('%Y%m%d')}.md",
    )
    with open(reportFile, "w", encoding="utf-8") as f:
        f.write(reportMd)
    print(f"\n{'5' if reportType == 'monthly' else '3'}. 报告已保存: {reportFile}")

    # 5. 写入数据库
    print(f"\n{'6' if reportType == 'monthly' else '4'}. 写入数据库...")
    try:
        title = f"AI算力产业{displayName} {datetime.now(timezone.utc).strftime('%Y-%m-%d')}"
        reportId = saveReportToDb(
            reportMd=reportMd,
            reportType=dbReportType,
            title=title,
            overallScore=len(reports) / 10.0,  # 报告数量作为评分参考
        )
        print(f"   报告已写入数据库: {reportId}")
    except Exception as e:
        print(f"   写入数据库失败: {e}")

    # 5.5 提取预测项（日报/周报/月报都提取）
    if reportId:
        print(f"\n提取预测项...")
        try:
            predictions = await extractPredictionsFromReport(
                reportId=reportId,
                reportMd=reportMd,
                apiKey=apiKey,
            )
            print(f"   提取 {len(predictions)} 个预测项")
            if predictions:
                saved = savePredictionsToDb(predictions)
                print(f"   写入数据库 {saved} 个预测项")
                for p in predictions:
                    print(f"   - [{p.get('direction','?')}] {p.get('prediction','')[:50]} | 验证时点: {p.get('predictedTiming','')} | 置信度: {p.get('confidence',0):.1f}")
        except Exception as e:
            print(f"   提取预测失败: {e}")

    # 6. 推送 IM
    if push:
        print(f"\n{'7' if reportType == 'monthly' else '5'}. 推送到微信（ServerFan）...")
        summary = generatePushSummary(reportType, reportMd, len(reports))
        successSf = await pushViaServerFan(summary, title=f"AI算力产业{displayName}")
        if successSf:
            print("   ServerFan 推送成功！")
        else:
            print("   ServerFan 推送失败！")

        print(f"\n{'8' if reportType == 'monthly' else '6'}. 推送到飞书...")
        successFs = await pushViaFeishu(
            reportMd,
            title=f"AI算力产业{displayName} {datetime.now(timezone.utc).strftime('%Y-%m-%d')}",
            reportType=dbReportType,
        )
        if successFs:
            print("   飞书推送成功！")
        else:
            print("   飞书推送失败！")

    print(f"\n=== {displayName}生成完成 ===")
    print(f"报告文件: {reportFile}")
    print(f"Dashboard: https://chargeye133.duckdns.org/signal/")


def main():
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="生成周期报告（日报/周报/双周报/月报）")
    parser.add_argument(
        "--type",
        required=True,
        choices=["daily", "weekly", "biweekly", "monthly"],
        help="报告类型: daily=日报, weekly=周报, biweekly=双周报, monthly=月报",
    )
    parser.add_argument(
        "--no-push",
        action="store_true",
        help="不推送 IM（默认推送）",
    )

    args = parser.parse_args()

    asyncio.run(runGenerate(
        reportType=args.type,
        push=not args.no_push,
    ))


if __name__ == "__main__":
    main()
