"""
Layer 4 报告引擎 — 报告归档模块。

职责：
  - 将生成的报告存入 reports 表
  - 将提取的预测项存入 predictions 表
  - 记录推送结果到 report_deliveries 表
  - 提供报告查询接口（按类型/日期/事件/ID）

使用示例：
    from report_engine.archive import archiveReport
    from report_engine.llm_renderer import RenderResult

    # 归档报告
    archiveResult = archiveReport(
        renderResult=result,
        reportContext=context,
        reportId="rpt_001",
    )
    print(archiveResult.reportId, archiveResult.predictionsArchived)
"""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import structlog

from report_engine.db import (
    DEFAULT_DB_PATH,
    dumpsJson,
    getDb,
    initDb,
    loadsJson,
)
from report_engine.llm_renderer import RenderResult
from report_engine.prediction_tracker import extractPredictions

logger = structlog.get_logger(__name__)


# =============================================================================
# 归档结果
# =============================================================================
class ArchiveResult:
    """报告归档结果。"""

    def __init__(
        self,
        reportId: str,
        predictionsArchived: int = 0,
        success: bool = True,
        error: Optional[str] = None,
    ):
        """
        初始化归档结果。

        Args:
            reportId: 报告 ID
            predictionsArchived: 归档的预测项数量
            success: 是否成功
            error: 错误信息
        """
        self.reportId = reportId
        self.predictionsArchived = predictionsArchived
        self.success = success
        self.error = error

    def toDict(self) -> Dict[str, Any]:
        """转为字典。"""
        return {
            "reportId": self.reportId,
            "predictionsArchived": self.predictionsArchived,
            "success": self.success,
            "error": self.error,
        }


# =============================================================================
# 报告归档
# =============================================================================
def archiveReport(
    renderResult: RenderResult,
    reportContext: Dict[str, Any],
    *,
    reportId: Optional[str] = None,
    dbPath: Optional[str] = None,
    generatedBy: str = "system",
) -> ArchiveResult:
    """
    归档报告与预测项。

    Args:
        renderResult: LLM 渲染结果
        reportContext: 报告上下文（含 deltas）
        reportId: 报告 ID（为 None 时自动生成）
        dbPath: 数据库路径
        generatedBy: 生成者标识

    Returns:
        ArchiveResult: 归档结果
    """
    # 确保数据库已初始化
    actualDbPath = initDb(dbPath)

    # 生成报告 ID
    if reportId is None:
        timestamp = int(datetime.now(timezone.utc).timestamp())
        reportId = f"rpt_{renderResult.reportType}_{timestamp}"

    triggerEvent = reportContext.get("triggerEvent", {})
    deltas = reportContext.get("deltas", {})

    try:
        conn = getDb(actualDbPath)
        try:
            # 1. 存入 reports 表
            conn.execute(
                """
                INSERT INTO reports (
                    reportId, reportType, title, markdown, html,
                    triggerEventId, deltas, overallScore, overallConfidence,
                    templateVersion, generatedAt, generatedBy, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    reportId,
                    renderResult.reportType,
                    _extractTitle(renderResult.markdown),
                    renderResult.markdown,
                    None,  # html 暂不生成
                    triggerEvent.get("eventId"),
                    dumpsJson(deltas),
                    reportContext.get("overallScore", 0.0),
                    reportContext.get("overallConfidence", 0.0),
                    renderResult.templateVersion,
                    renderResult.generatedAt,
                    generatedBy,
                    "published",
                ),
            )

            # 2. 提取并归档预测项
            predictions = extractPredictions(
                reportId=reportId,
                deltas=deltas,
            )

            for pred in predictions:
                conn.execute(
                    """
                    INSERT INTO predictions (
                        predictionId, reportId, type, prediction, direction,
                        predictedTiming, confidence, verificationMethod,
                        status, expiresAt, createdAt
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pred["predictionId"],
                        reportId,
                        pred["type"],
                        pred["prediction"],
                        pred.get("direction"),
                        pred.get("predictedTiming"),
                        pred["confidence"],
                        pred.get("verificationMethod"),
                        pred.get("status", "pending"),
                        pred["expiresAt"],
                        pred["createdAt"],
                    ),
                )

            conn.commit()

            logger.info(
                "report_archived",
                reportId=reportId,
                predictionsCount=len(predictions),
                markdownLength=len(renderResult.markdown),
            )

            return ArchiveResult(
                reportId=reportId,
                predictionsArchived=len(predictions),
                success=True,
            )

        finally:
            conn.close()

    except Exception as e:
        logger.error("report_archive_failed", reportId=reportId, error=str(e))
        return ArchiveResult(
            reportId=reportId,
            success=False,
            error=str(e),
        )


# =============================================================================
# 报告查询
# =============================================================================
def getReport(reportId: str, dbPath: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """
    根据 reportId 获取报告。

    Args:
        reportId: 报告 ID
        dbPath: 数据库路径

    Returns:
        Dict: 报告对象（含 deltas 反序列化），不存在返回 None
    """
    actualDbPath = initDb(dbPath)
    conn = getDb(actualDbPath)
    try:
        cursor = conn.execute(
            "SELECT * FROM reports WHERE reportId = ?",
            (reportId,),
        )
        row = cursor.fetchone()
        if row is None:
            return None

        report = dict(row)
        report["deltas"] = loadsJson(report["deltas"])
        return report
    finally:
        conn.close()


def listReports(
    *,
    reportType: Optional[str] = None,
    limit: int = 20,
    offset: int = 0,
    dbPath: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    列出报告（按生成时间倒序）。

    Args:
        reportType: 报告类型过滤（为 None 时不过滤）
        limit: 返回数量
        offset: 偏移量
        dbPath: 数据库路径

    Returns:
        List[Dict]: 报告列表（不含 markdown 全文，仅含元数据）
    """
    actualDbPath = initDb(dbPath)
    conn = getDb(actualDbPath)
    try:
        if reportType:
            cursor = conn.execute(
                """
                SELECT reportId, reportType, title, triggerEventId,
                       overallScore, overallConfidence, generatedAt, status
                FROM reports
                WHERE reportType = ?
                ORDER BY generatedAt DESC
                LIMIT ? OFFSET ?
                """,
                (reportType, limit, offset),
            )
        else:
            cursor = conn.execute(
                """
                SELECT reportId, reportType, title, triggerEventId,
                       overallScore, overallConfidence, generatedAt, status
                FROM reports
                ORDER BY generatedAt DESC
                LIMIT ? OFFSET ?
                """,
                (limit, offset),
            )

        return [dict(row) for row in cursor.fetchall()]
    finally:
        conn.close()


def getPredictionsByReport(
    reportId: str,
    dbPath: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    获取指定报告的所有预测项。

    Args:
        reportId: 报告 ID
        dbPath: 数据库路径

    Returns:
        List[Dict]: 预测项列表
    """
    actualDbPath = initDb(dbPath)
    conn = getDb(actualDbPath)
    try:
        cursor = conn.execute(
            "SELECT * FROM predictions WHERE reportId = ? ORDER BY createdAt ASC",
            (reportId,),
        )
        return [dict(row) for row in cursor.fetchall()]
    finally:
        conn.close()


def getPendingPredictions(
    limit: int = 50,
    dbPath: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    获取待验证的预测项（供 Layer 5 Feedback Loop 使用）。

    Args:
        limit: 返回数量
        dbPath: 数据库路径

    Returns:
        List[Dict]: 待验证预测项列表
    """
    actualDbPath = initDb(dbPath)
    conn = getDb(actualDbPath)
    try:
        cursor = conn.execute(
            """
            SELECT * FROM predictions
            WHERE status = 'pending'
            ORDER BY expiresAt ASC
            LIMIT ?
            """,
            (limit,),
        )
        return [dict(row) for row in cursor.fetchall()]
    finally:
        conn.close()


# =============================================================================
# 推送记录
# =============================================================================
def recordDelivery(
    *,
    reportId: str,
    subscriberId: str,
    channel: str,
    status: str,
    errorMessage: Optional[str] = None,
    responsePayload: Optional[Dict[str, Any]] = None,
    dbPath: Optional[str] = None,
) -> int:
    """
    记录推送结果。

    Args:
        reportId: 报告 ID
        subscriberId: 订阅者 ID
        channel: 渠道（telegram/wechat/feishu/email/webhook）
        status: 状态（sent/failed/retry）
        errorMessage: 错误信息
        responsePayload: 响应内容
        dbPath: 数据库路径

    Returns:
        int: deliveryId
    """
    actualDbPath = initDb(dbPath)
    conn = getDb(actualDbPath)
    try:
        cursor = conn.execute(
            """
            INSERT INTO report_deliveries (
                reportId, subscriberId, channel, status, sentAt,
                errorMessage, responsePayload
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                reportId,
                subscriberId,
                channel,
                status,
                datetime.now(timezone.utc).isoformat(),
                errorMessage,
                dumpsJson(responsePayload) if responsePayload else None,
            ),
        )
        conn.commit()
        return cursor.lastrowid
    finally:
        conn.close()


# =============================================================================
# 辅助函数
# =============================================================================
def _extractTitle(markdown: str) -> str:
    """
    从 Markdown 提取报告标题（第一个 # 标题）。

    Args:
        markdown: 报告 Markdown

    Returns:
        str: 标题文本
    """
    for line in markdown.split("\n"):
        line = line.strip()
        if line.startswith("# "):
            return line[2:].strip()
    return "Untitled Report"
