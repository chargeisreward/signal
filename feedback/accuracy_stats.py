"""
Layer 5 准确率统计物化视图（T11.8）。

职责：
  - 初始化准确率统计表（prediction_accuracy_stats / source_accuracy_stats / error_type_stats）
  - 每日刷新统计数据（模拟物化视图刷新）
  - 提供统计查询接口

刷新策略：
  - 每日 2:00 由 refreshAccuracyStats() 刷新（cron: 0 2 * * *）
  - 采用 "删除当前周期 + 重新插入" 模式
  - 历史周期数据保留不变

使用示例：
    from feedback.accuracy_stats import AccuracyStatsRefresher

    refresher = AccuracyStatsRefresher()

    # 刷新本周统计
    refresher.refreshWeeklyStats()

    # 刷新本月统计
    refresher.refreshMonthlyStats()

    # 查询统计
    stats = refresher.getPredictionStats("company_impact", "weekly")
"""

import json
import os
import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import structlog

from feedback.db import DEFAULT_FEEDBACK_DB_PATH, getFeedbackDb

logger = structlog.get_logger(__name__)


# =============================================================================
# 常量
# =============================================================================
# 每日刷新 cron 表达式
DAILY_REFRESH_CRON = "0 2 * * *"

# 周期类型
PERIOD_WEEKLY = "weekly"
PERIOD_MONTHLY = "monthly"

VALID_PERIODS = frozenset({PERIOD_WEEKLY, PERIOD_MONTHLY})

# SQL 文件路径
SQL_FILE_PATH = os.path.join(os.path.dirname(__file__), "accuracy_stats.sql")


# =============================================================================
# 数据类
# =============================================================================
@dataclass
class PredictionStat:
    """
    预测准确率统计项。

    Attributes:
        predictionType: 预测类型（company_impact/supply_constraint/tech_shift）
        period: 周期（weekly/monthly）
        periodStart: 周期开始日期
        periodEnd: 周期结束日期
        totalPredictions: 总预测数
        verifiedCount: 验证通过数
        falsifiedCount: 验证失败数
        expiredCount: 过期数
        accuracyRate: 准确率
        avgAccuracyScore: 平均准确度分数
        avgConfidence: 平均置信度
        calculatedAt: 计算时间
    """

    predictionType: str
    period: str
    periodStart: str
    periodEnd: str
    totalPredictions: int = 0
    verifiedCount: int = 0
    falsifiedCount: int = 0
    expiredCount: int = 0
    accuracyRate: float = 0.0
    avgAccuracyScore: Optional[float] = None
    avgConfidence: Optional[float] = None
    calculatedAt: str = ""

    def toDict(self) -> Dict[str, Any]:
        """转换为字典。"""
        return asdict(self)


@dataclass
class ErrorTypeStat:
    """
    错误类型统计项。

    Attributes:
        errorType: 错误类型
        period: 周期
        periodStart: 周期开始日期
        periodEnd: 周期结束日期
        count: 出现次数
        percentage: 占比（%）
        avgAccuracyScore: 平均准确度
        examples: 示例预测 ID 列表
        calculatedAt: 计算时间
    """

    errorType: str
    period: str
    periodStart: str
    periodEnd: str
    count: int = 0
    percentage: float = 0.0
    avgAccuracyScore: Optional[float] = None
    examples: List[str] = field(default_factory=list)
    calculatedAt: str = ""

    def toDict(self) -> Dict[str, Any]:
        """转换为字典。"""
        return asdict(self)


# =============================================================================
# 周期计算工具
# =============================================================================
def getWeekRange(date: Optional[datetime] = None) -> Tuple[str, str]:
    """
    获取指定日期所在周的范围（周一到周日）。

    Args:
        date: 指定日期（默认当前时间）

    Returns:
        tuple: (periodStart, periodEnd) ISO-8601 格式
    """
    if date is None:
        date = datetime.now(timezone.utc)
    # 周一 = 0，周日 = 6
    weekday = date.weekday()
    weekStart = date - timedelta(days=weekday)
    weekEnd = weekStart + timedelta(days=6)
    return weekStart.date().isoformat(), weekEnd.date().isoformat()


def getMonthRange(date: Optional[datetime] = None) -> Tuple[str, str]:
    """
    获取指定日期所在月的范围。

    Args:
        date: 指定日期（默认当前时间）

    Returns:
        tuple: (periodStart, periodEnd) ISO-8601 格式
    """
    if date is None:
        date = datetime.now(timezone.utc)
    monthStart = date.replace(day=1)
    # 下个月第一天减一天 = 本月最后一天
    if date.month == 12:
        monthEnd = date.replace(year=date.year + 1, month=1, day=1) - timedelta(days=1)
    else:
        monthEnd = date.replace(month=date.month + 1, day=1) - timedelta(days=1)
    return monthStart.date().isoformat(), monthEnd.date().isoformat()


# =============================================================================
# 准确率统计刷新器
# =============================================================================
class AccuracyStatsRefresher:
    """
    准确率统计刷新器 — 每日刷新物化视图数据。

    刷新策略：
      1. 计算当前周期范围（周/月）
      2. 删除当前周期的旧统计数据
      3. 从 predictions 表聚合计算新统计数据
      4. 插入新统计数据
    """

    def __init__(self, dbPath: Optional[str] = None):
        """
        初始化刷新器。

        Args:
            dbPath: 数据库路径（默认使用 DEFAULT_FEEDBACK_DB_PATH）
        """
        self.dbPath = dbPath or DEFAULT_FEEDBACK_DB_PATH

    # -------------------------------------------------------------------------
    # 初始化表结构
    # -------------------------------------------------------------------------
    def initStatsTables(self) -> None:
        """初始化统计表（幂等操作）。"""
        sqlContent = self._loadSqlFile()
        conn = getFeedbackDb(self.dbPath)
        try:
            conn.executescript(sqlContent)
            conn.commit()
            logger.info("accuracy_stats_tables_initialized")
        except sqlite3.Error as e:
            logger.exception("init_stats_tables_error", error=str(e))
            raise
        finally:
            conn.close()

    def _loadSqlFile(self) -> str:
        """加载 SQL 文件内容。"""
        try:
            with open(SQL_FILE_PATH, "r", encoding="utf-8") as f:
                return f.read()
        except FileNotFoundError:
            logger.warning("sql_file_not_found", path=SQL_FILE_PATH)
            # 返回内联 SQL 作为后备
            return self._getInlineSql()

    def _getInlineSql(self) -> str:
        """内联 SQL（当 SQL 文件不可用时使用）。"""
        return """
        CREATE TABLE IF NOT EXISTS prediction_accuracy_stats (
            statId             INTEGER PRIMARY KEY AUTOINCREMENT,
            predictionType     TEXT NOT NULL,
            period             TEXT NOT NULL,
            periodStart        TEXT NOT NULL,
            periodEnd          TEXT NOT NULL,
            totalPredictions   INTEGER NOT NULL DEFAULT 0,
            verifiedCount      INTEGER NOT NULL DEFAULT 0,
            falsifiedCount     INTEGER NOT NULL DEFAULT 0,
            expiredCount       INTEGER NOT NULL DEFAULT 0,
            accuracyRate       REAL NOT NULL DEFAULT 0.0,
            avgAccuracyScore   REAL,
            avgConfidence      REAL,
            calculatedAt       TEXT NOT NULL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_pred_stats_unique
            ON prediction_accuracy_stats(predictionType, period, periodStart);
        CREATE INDEX IF NOT EXISTS idx_pred_stats_period
            ON prediction_accuracy_stats(period, periodStart DESC);

        CREATE TABLE IF NOT EXISTS source_accuracy_stats (
            statId             INTEGER PRIMARY KEY AUTOINCREMENT,
            sourceId           TEXT NOT NULL,
            sourceName         TEXT,
            period             TEXT NOT NULL,
            periodStart        TEXT NOT NULL,
            periodEnd          TEXT NOT NULL,
            totalPredictions   INTEGER NOT NULL DEFAULT 0,
            verifiedCount      INTEGER NOT NULL DEFAULT 0,
            falsifiedCount     INTEGER NOT NULL DEFAULT 0,
            accuracyRate       REAL NOT NULL DEFAULT 0.0,
            avgConfidence      REAL,
            calculatedAt       TEXT NOT NULL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_source_stats_unique
            ON source_accuracy_stats(sourceId, period, periodStart);

        CREATE TABLE IF NOT EXISTS error_type_stats (
            statId             INTEGER PRIMARY KEY AUTOINCREMENT,
            errorType          TEXT NOT NULL,
            period             TEXT NOT NULL,
            periodStart        TEXT NOT NULL,
            periodEnd          TEXT NOT NULL,
            count              INTEGER NOT NULL DEFAULT 0,
            percentage         REAL NOT NULL DEFAULT 0.0,
            avgAccuracyScore   REAL,
            examples           TEXT,
            calculatedAt       TEXT NOT NULL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_error_stats_unique
            ON error_type_stats(errorType, period, periodStart);

        CREATE TABLE IF NOT EXISTS accuracy_stats_refresh_log (
            logId              INTEGER PRIMARY KEY AUTOINCREMENT,
            refreshType        TEXT NOT NULL,
            period             TEXT,
            periodStart        TEXT,
            recordsUpdated     INTEGER NOT NULL DEFAULT 0,
            status             TEXT NOT NULL DEFAULT 'success',
            errorMessage       TEXT,
            startedAt          TEXT NOT NULL,
            completedAt        TEXT
        );
        """

    # -------------------------------------------------------------------------
    # 刷新预测准确率统计
    # -------------------------------------------------------------------------
    def refreshPredictionStats(
        self,
        period: str = PERIOD_WEEKLY,
        date: Optional[datetime] = None,
    ) -> int:
        """
        刷新预测准确率统计。

        Args:
            period: 周期类型（weekly/monthly）
            date: 参考日期（默认当前时间）

        Returns:
            int: 更新的记录数
        """
        if period not in VALID_PERIODS:
            raise ValueError(f"无效周期: {period}，支持: {VALID_PERIODS}")

        # 计算周期范围
        if period == PERIOD_WEEKLY:
            periodStart, periodEnd = getWeekRange(date)
        else:
            periodStart, periodEnd = getMonthRange(date)

        nowIso = datetime.now(timezone.utc).isoformat()
        startedAt = nowIso

        logger.info(
            "refreshing_prediction_stats",
            period=period,
            periodStart=periodStart,
            periodEnd=periodEnd,
        )

        conn = getFeedbackDb(self.dbPath)
        try:
            # 确保表存在
            conn.executescript(self._getInlineSql())

            # 删除当前周期的旧数据
            conn.execute(
                """
                DELETE FROM prediction_accuracy_stats
                WHERE period = ? AND periodStart = ?
                """,
                (period, periodStart),
            )

            # 聚合计算新数据（按类型分组）
            cursor = conn.execute(
                """
                SELECT
                    type AS predictionType,
                    COUNT(*) as total,
                    SUM(CASE WHEN status = 'verified' THEN 1 ELSE 0 END) as verified,
                    SUM(CASE WHEN status = 'falsified' THEN 1 ELSE 0 END) as falsified,
                    SUM(CASE WHEN status = 'expired' THEN 1 ELSE 0 END) as expired,
                    AVG(CASE WHEN status IN ('verified', 'falsified')
                        THEN accuracyScore END) as avgAccuracy,
                    AVG(confidence) as avgConfidence
                FROM predictions
                WHERE createdAt >= ? AND createdAt <= ?
                    AND status IN ('verified', 'falsified', 'expired')
                GROUP BY type
                """,
                (periodStart, periodEnd + "T23:59:59"),
            )

            recordsUpdated = 0
            for row in cursor.fetchall():
                predType, total, verified, falsified, expired, avgAccuracy, avgConfidence = row
                totalVerified = verified + falsified
                accuracyRate = (verified / totalVerified) if totalVerified > 0 else 0.0

                conn.execute(
                    """
                    INSERT INTO prediction_accuracy_stats (
                        predictionType, period, periodStart, periodEnd,
                        totalPredictions, verifiedCount, falsifiedCount, expiredCount,
                        accuracyRate, avgAccuracyScore, avgConfidence, calculatedAt
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        predType, period, periodStart, periodEnd,
                        total or 0, verified or 0, falsified or 0, expired or 0,
                        round(accuracyRate, 4),
                        round(avgAccuracy, 4) if avgAccuracy else None,
                        round(avgConfidence, 4) if avgConfidence else None,
                        nowIso,
                    ),
                )
                recordsUpdated += 1

            conn.commit()

            # 记录刷新日志
            completedAt = datetime.now(timezone.utc).isoformat()
            conn.execute(
                """
                INSERT INTO accuracy_stats_refresh_log (
                    refreshType, period, periodStart, recordsUpdated,
                    status, startedAt, completedAt
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                ("prediction", period, periodStart, recordsUpdated, "success", startedAt, completedAt),
            )
            conn.commit()

            logger.info(
                "prediction_stats_refreshed",
                period=period,
                periodStart=periodStart,
                recordsUpdated=recordsUpdated,
            )
            return recordsUpdated
        except sqlite3.Error as e:
            logger.exception("refresh_prediction_stats_error", error=str(e))
            # 记录失败日志
            try:
                conn.execute(
                    """
                    INSERT INTO accuracy_stats_refresh_log (
                        refreshType, period, periodStart, recordsUpdated,
                        status, errorMessage, startedAt, completedAt
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    ("prediction", period, periodStart, 0, "failed", str(e), startedAt,
                     datetime.now(timezone.utc).isoformat()),
                )
                conn.commit()
            except Exception:
                pass
            raise
        finally:
            conn.close()

    # -------------------------------------------------------------------------
    # 刷新错误类型统计
    # -------------------------------------------------------------------------
    def refreshErrorTypeStats(
        self,
        period: str = PERIOD_WEEKLY,
        date: Optional[datetime] = None,
    ) -> int:
        """
        刷新错误类型统计。

        从 predictions 表的 actualOutcome 字段中提取 errorType 进行统计。

        Args:
            period: 周期类型
            date: 参考日期

        Returns:
            int: 更新的记录数
        """
        if period not in VALID_PERIODS:
            raise ValueError(f"无效周期: {period}")

        if period == PERIOD_WEEKLY:
            periodStart, periodEnd = getWeekRange(date)
        else:
            periodStart, periodEnd = getMonthRange(date)

        nowIso = datetime.now(timezone.utc).isoformat()
        startedAt = nowIso

        conn = getFeedbackDb(self.dbPath)
        try:
            conn.executescript(self._getInlineSql())

            # 删除旧数据
            conn.execute(
                "DELETE FROM error_type_stats WHERE period = ? AND periodStart = ?",
                (period, periodStart),
            )

            # 查询已验证预测的错误类型
            cursor = conn.execute(
                """
                SELECT predictionId, actualOutcome, accuracyScore
                FROM predictions
                WHERE createdAt >= ? AND createdAt <= ?
                    AND status IN ('verified', 'falsified')
                """,
                (periodStart, periodEnd + "T23:59:59"),
            )

            # 在 Python 中解析 actualOutcome 提取 errorType
            errorTypeCounts: Dict[str, List[Any]] = {}
            totalVerified = 0

            for row in cursor.fetchall():
                predId, outcomeJson, accuracyScore = row
                totalVerified += 1
                errorType = "none"

                if outcomeJson:
                    try:
                        outcome = json.loads(outcomeJson)
                        errorType = outcome.get("errorType", "none")
                    except (json.JSONDecodeError, TypeError):
                        pass

                if errorType not in errorTypeCounts:
                    errorTypeCounts[errorType] = {
                        "count": 0,
                        "accuracySum": 0.0,
                        "accuracyCount": 0,
                        "examples": [],
                    }
                errorTypeCounts[errorType]["count"] += 1
                if accuracyScore is not None:
                    errorTypeCounts[errorType]["accuracySum"] += accuracyScore
                    errorTypeCounts[errorType]["accuracyCount"] += 1
                if len(errorTypeCounts[errorType]["examples"]) < 5:
                    errorTypeCounts[errorType]["examples"].append(predId)

            # 插入统计结果
            recordsUpdated = 0
            for errorType, data in errorTypeCounts.items():
                percentage = (data["count"] / totalVerified * 100) if totalVerified > 0 else 0.0
                avgAccuracy = (
                    data["accuracySum"] / data["accuracyCount"]
                    if data["accuracyCount"] > 0
                    else None
                )

                conn.execute(
                    """
                    INSERT INTO error_type_stats (
                        errorType, period, periodStart, periodEnd,
                        count, percentage, avgAccuracyScore, examples, calculatedAt
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        errorType, period, periodStart, periodEnd,
                        data["count"],
                        round(percentage, 2),
                        round(avgAccuracy, 4) if avgAccuracy else None,
                        json.dumps(data["examples"]),
                        nowIso,
                    ),
                )
                recordsUpdated += 1

            conn.commit()

            # 记录日志
            completedAt = datetime.now(timezone.utc).isoformat()
            conn.execute(
                """
                INSERT INTO accuracy_stats_refresh_log (
                    refreshType, period, periodStart, recordsUpdated,
                    status, startedAt, completedAt
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                ("error_type", period, periodStart, recordsUpdated, "success", startedAt, completedAt),
            )
            conn.commit()

            logger.info(
                "error_type_stats_refreshed",
                period=period,
                periodStart=periodStart,
                recordsUpdated=recordsUpdated,
            )
            return recordsUpdated
        except sqlite3.Error as e:
            logger.exception("refresh_error_type_stats_error", error=str(e))
            raise
        finally:
            conn.close()

    # -------------------------------------------------------------------------
    # 刷新所有统计
    # -------------------------------------------------------------------------
    def refreshAll(
        self,
        date: Optional[datetime] = None,
    ) -> Dict[str, int]:
        """
        刷新所有统计（周 + 月）。

        Args:
            date: 参考日期

        Returns:
            dict: {"weeklyPrediction": N, "monthlyPrediction": N, ...}
        """
        results = {}
        for period in VALID_PERIODS:
            results[f"{period}Prediction"] = self.refreshPredictionStats(period, date)
            results[f"{period}ErrorType"] = self.refreshErrorTypeStats(period, date)
        return results

    # -------------------------------------------------------------------------
    # 查询方法
    # -------------------------------------------------------------------------
    def getPredictionStats(
        self,
        predictionType: Optional[str] = None,
        period: str = PERIOD_WEEKLY,
        limit: int = 10,
    ) -> List[Dict[str, Any]]:
        """
        查询预测准确率统计。

        Args:
            predictionType: 预测类型（None = 所有类型）
            period: 周期类型
            limit: 返回记录数

        Returns:
            List[dict]: 统计记录列表
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            if predictionType:
                cursor = conn.execute(
                    """
                    SELECT * FROM prediction_accuracy_stats
                    WHERE predictionType = ? AND period = ?
                    ORDER BY periodStart DESC
                    LIMIT ?
                    """,
                    (predictionType, period, limit),
                )
            else:
                cursor = conn.execute(
                    """
                    SELECT * FROM prediction_accuracy_stats
                    WHERE period = ?
                    ORDER BY periodStart DESC, predictionType
                    LIMIT ?
                    """,
                    (period, limit),
                )

            columns = [desc[0] for desc in cursor.description]
            return [dict(zip(columns, row)) for row in cursor.fetchall()]
        finally:
            conn.close()

    def getErrorTypeStats(
        self,
        period: str = PERIOD_WEEKLY,
        limit: int = 10,
    ) -> List[Dict[str, Any]]:
        """
        查询错误类型统计。

        Args:
            period: 周期类型
            limit: 返回记录数

        Returns:
            List[dict]: 统计记录列表
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            cursor = conn.execute(
                """
                SELECT * FROM error_type_stats
                WHERE period = ?
                ORDER BY periodStart DESC, count DESC
                LIMIT ?
                """,
                (period, limit),
            )
            columns = [desc[0] for desc in cursor.description]
            return [dict(zip(columns, row)) for row in cursor.fetchall()]
        finally:
            conn.close()

    def getRefreshLog(
        self,
        limit: int = 20,
    ) -> List[Dict[str, Any]]:
        """
        查询刷新日志。

        Args:
            limit: 返回记录数

        Returns:
            List[dict]: 日志记录列表
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            cursor = conn.execute(
                """
                SELECT * FROM accuracy_stats_refresh_log
                ORDER BY startedAt DESC
                LIMIT ?
                """,
                (limit,),
            )
            columns = [desc[0] for desc in cursor.description]
            return [dict(zip(columns, row)) for row in cursor.fetchall()]
        finally:
            conn.close()

    def getLatestAccuracyRate(
        self,
        predictionType: Optional[str] = None,
        period: str = PERIOD_WEEKLY,
    ) -> Optional[float]:
        """
        获取最新的准确率。

        Args:
            predictionType: 预测类型（None = 所有类型平均）
            period: 周期类型

        Returns:
            float: 准确率（0-1），无数据返回 None
        """
        stats = self.getPredictionStats(predictionType, period, limit=1)
        if not stats:
            return None
        return stats[0].get("accuracyRate")


# =============================================================================
# 模块级便捷函数
# =============================================================================
def refreshAccuracyStats(
    period: str = PERIOD_WEEKLY,
    dbPath: Optional[str] = None,
) -> int:
    """
    刷新准确率统计（模块级便捷函数）。

    Args:
        period: 周期类型
        dbPath: 数据库路径

    Returns:
        int: 更新的记录数
    """
    refresher = AccuracyStatsRefresher(dbPath=dbPath)
    return refresher.refreshPredictionStats(period=period)


def refreshAllAccuracyStats(
    dbPath: Optional[str] = None,
) -> Dict[str, int]:
    """
    刷新所有准确率统计（模块级便捷函数）。

    Args:
        dbPath: 数据库路径

    Returns:
        dict: 各统计类型的更新记录数
    """
    refresher = AccuracyStatsRefresher(dbPath=dbPath)
    return refresher.refreshAll()


def getAccuracyStats(
    predictionType: Optional[str] = None,
    period: str = PERIOD_WEEKLY,
    dbPath: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    查询准确率统计（模块级便捷函数）。

    Args:
        predictionType: 预测类型
        period: 周期类型
        dbPath: 数据库路径

    Returns:
        List[dict]: 统计记录列表
    """
    refresher = AccuracyStatsRefresher(dbPath=dbPath)
    return refresher.getPredictionStats(predictionType, period)


def initAccuracyStatsTables(dbPath: Optional[str] = None) -> None:
    """
    初始化准确率统计表（模块级便捷函数）。

    Args:
        dbPath: 数据库路径
    """
    refresher = AccuracyStatsRefresher(dbPath=dbPath)
    refresher.initStatsTables()
