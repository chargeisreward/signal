"""
推理反馈通道（→ Layer 3）

识别 Layer 3 推理的系统性错误模式，为 prompt 优化提供依据。

5 类错误模式：
    - direction_errors: 方向预测错误（errorType = direction）
    - magnitude_overestimate: 幅度高估（errorType = magnitude_over）
    - magnitude_underestimate: 幅度低估（errorType = magnitude_under）
    - timing_too_early: 时点过早（errorType = timing_early）
    - timing_too_late: 时点过晚（errorType = timing_late）

数据流：
    1. 从 predictions 表获取已验证预测（含 actualOutcome JSON）
    2. 从 actualOutcome JSON 提取 errorType 进行分类
    3. 聚合错误模式，生成统计报告
    4. 记录到 reasoning_error_patterns 表
    5. 记录到 feedback_records 表
"""

import json
import os
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from feedback.db import getFeedbackDb

import structlog

logger = structlog.get_logger(__name__)


# =============================================================================
# 常量
# =============================================================================

# 错误类型
ERROR_TYPE_DIRECTION = "direction"
ERROR_TYPE_MAGNITUDE_OVER = "magnitude_over"
ERROR_TYPE_MAGNITUDE_UNDER = "magnitude_under"
ERROR_TYPE_TIMING_EARLY = "timing_early"
ERROR_TYPE_TIMING_LATE = "timing_late"
ERROR_TYPE_NONE = "none"

# 有效错误类型集合（不含 none）
VALID_ERROR_TYPES = {
    ERROR_TYPE_DIRECTION,
    ERROR_TYPE_MAGNITUDE_OVER,
    ERROR_TYPE_MAGNITUDE_UNDER,
    ERROR_TYPE_TIMING_EARLY,
    ERROR_TYPE_TIMING_LATE,
}

# 错误模式中文名称映射
ERROR_TYPE_LABELS = {
    ERROR_TYPE_DIRECTION: "方向预测错误",
    ERROR_TYPE_MAGNITUDE_OVER: "幅度高估",
    ERROR_TYPE_MAGNITUDE_UNDER: "幅度低估",
    ERROR_TYPE_TIMING_EARLY: "时点过早",
    ERROR_TYPE_TIMING_LATE: "时点过晚",
    ERROR_TYPE_NONE: "无错误",
}

# 反馈类型
FEEDBACK_TYPE = "reasoning"
TARGET_SYSTEM = "layer3"
ACTION_ERROR_IDENTIFY = "error_identify"

# 默认周期（天）
DEFAULT_PERIOD_DAYS = 30

# 最大示例数量
MAX_EXAMPLES_PER_PATTERN = 5


# =============================================================================
# 数据类
# =============================================================================

@dataclass
class ErrorPattern:
    """错误模式统计项。"""

    errorType: str
    count: int = 0
    examples: List[Dict[str, Any]] = field(default_factory=list)
    commonFactor: str = ""

    def addExample(self, example: Dict[str, Any]) -> None:
        """添加示例（超过上限则忽略）。"""
        if len(self.examples) < MAX_EXAMPLES_PER_PATTERN:
            self.examples.append(example)

    def toDict(self) -> Dict[str, Any]:
        """转换为字典。"""
        return {
            "errorType": self.errorType,
            "label": ERROR_TYPE_LABELS.get(self.errorType, self.errorType),
            "count": self.count,
            "examples": self.examples,
            "commonFactor": self.commonFactor,
        }


@dataclass
class ReasoningFeedbackResult:
    """推理反馈结果。"""

    totalPredictions: int = 0
    verifiedCount: int = 0
    falsifiedCount: int = 0
    expiredCount: int = 0
    overallAccuracy: float = 0.0
    errorPatterns: Dict[str, ErrorPattern] = field(default_factory=dict)
    recommendations: List[str] = field(default_factory=list)
    periodStart: str = ""
    periodEnd: str = ""
    appliedAt: str = ""

    def getErrorCount(self, errorType: str) -> int:
        """获取指定错误类型的数量。"""
        pattern = self.errorPatterns.get(errorType)
        return pattern.count if pattern else 0

    def toDict(self) -> Dict[str, Any]:
        """转换为字典。"""
        return {
            "totalPredictions": self.totalPredictions,
            "verifiedCount": self.verifiedCount,
            "falsifiedCount": self.falsifiedCount,
            "expiredCount": self.expiredCount,
            "overallAccuracy": self.overallAccuracy,
            "errorPatterns": {
                k: v.toDict() for k, v in self.errorPatterns.items()
            },
            "recommendations": self.recommendations,
            "periodStart": self.periodStart,
            "periodEnd": self.periodEnd,
            "appliedAt": self.appliedAt,
        }


# =============================================================================
# 核心类
# =============================================================================

class ReasoningFeedbackChannel:
    """推理反馈通道。

    识别 Layer 3 推理的系统性错误模式，为 prompt 优化提供依据。

    Attributes:
        dbPath: 数据库路径
        dryRun: 干跑模式（不写入 reasoning_error_patterns 和 feedback_records）
    """

    def __init__(
        self,
        dbPath: Optional[str] = None,
        dryRun: bool = False,
    ) -> None:
        """初始化推理反馈通道。

        Args:
            dbPath: 数据库路径
            dryRun: 干跑模式
        """
        self.dbPath = dbPath
        self.dryRun = dryRun

    # =========================================================================
    # 公开方法
    # =========================================================================

    def identifyReasoningErrors(
        self,
        periodStart: Optional[str] = None,
        periodEnd: Optional[str] = None,
    ) -> ReasoningFeedbackResult:
        """识别推理错误模式（主入口）。

        流程：
            1. 查询指定周期内已验证的预测
            2. 从 actualOutcome JSON 提取 errorType 进行分类
            3. 聚合错误模式，生成统计报告
            4. 生成改进建议
            5. 记录到 reasoning_error_patterns 表

        Args:
            periodStart: 周期起始日期（ISO-8601），默认 30 天前
            periodEnd: 周期结束日期（ISO-8601），默认当前时间

        Returns:
            ReasoningFeedbackResult: 推理反馈结果
        """
        # 计算周期范围
        now = datetime.now(timezone.utc)
        if periodEnd is None:
            periodEnd = now.isoformat()
        if periodStart is None:
            periodStart = (now - timedelta(days=DEFAULT_PERIOD_DAYS)).isoformat()

        logger.info(
            "reasoning_feedback_started",
            periodStart=periodStart,
            periodEnd=periodEnd,
            dryRun=self.dryRun,
        )

        # 1. 查询已验证预测
        predictions = self._fetchVerifiedPredictions(periodStart, periodEnd)
        logger.info(
            "reasoning_feedback_fetched",
            totalPredictions=len(predictions),
        )

        # 2. 初始化结果
        result = ReasoningFeedbackResult(
            periodStart=periodStart,
            periodEnd=periodEnd,
            appliedAt=now.isoformat(),
        )

        # 3. 统计总数和准确率
        result.totalPredictions = len(predictions)
        for pred in predictions:
            status = pred["status"]
            if status == "verified":
                result.verifiedCount += 1
            elif status == "falsified":
                result.falsifiedCount += 1
            elif status == "expired":
                result.expiredCount += 1

        if result.totalPredictions > 0:
            result.overallAccuracy = result.verifiedCount / result.totalPredictions

        # 4. 初始化错误模式
        for errorType in VALID_ERROR_TYPES:
            result.errorPatterns[errorType] = ErrorPattern(errorType=errorType)

        # 5. 分类错误
        for pred in predictions:
            if pred["status"] != "falsified":
                continue
            errorType = self._classifyError(pred)
            if errorType in VALID_ERROR_TYPES:
                pattern = result.errorPatterns[errorType]
                pattern.count += 1
                pattern.addExample(self._extractExample(pred))

        # 6. 生成共同因素分析
        self._analyzeCommonFactors(result)

        # 7. 生成改进建议
        result.recommendations = self._generateRecommendations(result)

        # 8. 记录到数据库
        if not self.dryRun:
            self._saveErrorPatterns(result)
            self._recordFeedback(result)
        else:
            logger.info("reasoning_feedback_dry_run", skipped=True)

        logger.info(
            "reasoning_feedback_completed",
            totalPredictions=result.totalPredictions,
            falsifiedCount=result.falsifiedCount,
            overallAccuracy=result.overallAccuracy,
            errorPatternCount=len([p for p in result.errorPatterns.values() if p.count > 0]),
        )

        return result

    def getErrorPatterns(
        self,
        periodStart: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        """获取错误模式记录。

        Args:
            periodStart: 周期起始日期（可选，不指定则返回所有）
            limit: 返回条数上限

        Returns:
            List[Dict[str, Any]]: 错误模式记录列表
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            if periodStart:
                cursor = conn.execute(
                    """
                    SELECT * FROM reasoning_error_patterns
                    WHERE periodStart >= ?
                    ORDER BY periodStart DESC, count DESC
                    LIMIT ?
                    """,
                    (periodStart, limit),
                )
            else:
                cursor = conn.execute(
                    """
                    SELECT * FROM reasoning_error_patterns
                    ORDER BY periodStart DESC, count DESC
                    LIMIT ?
                    """,
                    (limit,),
                )
            return [dict(row) for row in cursor.fetchall()]
        finally:
            conn.close()

    def getRecommendations(
        self,
        periodStart: Optional[str] = None,
        limit: int = 10,
    ) -> List[str]:
        """获取改进建议。

        Args:
            periodStart: 周期起始日期
            limit: 返回条数上限

        Returns:
            List[str]: 改进建议列表
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            if periodStart:
                cursor = conn.execute(
                    """
                    SELECT recommendations FROM reasoning_error_patterns
                    WHERE periodStart >= ? AND recommendations IS NOT NULL
                    ORDER BY periodStart DESC
                    LIMIT ?
                    """,
                    (periodStart, limit),
                )
            else:
                cursor = conn.execute(
                    """
                    SELECT recommendations FROM reasoning_error_patterns
                    WHERE recommendations IS NOT NULL
                    ORDER BY periodStart DESC
                    LIMIT ?
                    """,
                    (limit,),
                )

            recommendations = []
            for row in cursor.fetchall():
                try:
                    recs = json.loads(row["recommendations"])
                    if isinstance(recs, list):
                        recommendations.extend(recs)
                except (json.JSONDecodeError, TypeError):
                    continue

            return recommendations[:limit]
        finally:
            conn.close()

    # =========================================================================
    # 内部方法
    # =========================================================================

    def _fetchVerifiedPredictions(
        self,
        periodStart: str,
        periodEnd: str,
    ) -> List[sqlite3.Row]:
        """查询指定周期内已验证的预测。

        Args:
            periodStart: 周期起始日期
            periodEnd: 周期结束日期

        Returns:
            List[sqlite3.Row]: 预测记录列表
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            cursor = conn.execute(
                """
                SELECT predictionId, type, prediction, direction, predictedTiming,
                       confidence, status, actualOutcome, accuracyScore,
                       verifiedAt, createdAt
                FROM predictions
                WHERE status IN ('verified', 'falsified', 'expired')
                  AND verifiedAt >= ?
                  AND verifiedAt <= ?
                ORDER BY verifiedAt DESC
                """,
                (periodStart, periodEnd),
            )
            return cursor.fetchall()
        finally:
            conn.close()

    def _classifyError(self, prediction: sqlite3.Row) -> str:
        """分类预测错误类型。

        从 actualOutcome JSON 中提取 errorType 字段。
        如果没有 errorType 字段，则根据 accuracyScore 推断。

        Args:
            prediction: 预测记录

        Returns:
            str: 错误类型（direction/magnitude_over/magnitude_under/timing_early/timing_late/none）
        """
        actualOutcomeStr = prediction["actualOutcome"]
        if actualOutcomeStr:
            try:
                outcome = json.loads(actualOutcomeStr)
                errorType = outcome.get("errorType", "")
                if errorType and errorType in VALID_ERROR_TYPES:
                    return errorType
            except (json.JSONDecodeError, TypeError):
                pass

        # 如果没有 errorType，根据 accuracyScore 推断
        accuracyScore = prediction["accuracyScore"] or 0.0
        if accuracyScore >= 0.5:
            return ERROR_TYPE_NONE

        # 准确度很低，但无法确定具体错误类型
        # 默认归类为方向错误（最常见的错误类型）
        return ERROR_TYPE_DIRECTION

    def _extractExample(self, prediction: sqlite3.Row) -> Dict[str, Any]:
        """从预测记录中提取示例信息。

        Args:
            prediction: 预测记录

        Returns:
            Dict[str, Any]: 示例信息
        """
        actualOutcome = {}
        if prediction["actualOutcome"]:
            try:
                actualOutcome = json.loads(prediction["actualOutcome"])
            except (json.JSONDecodeError, TypeError):
                pass

        return {
            "predictionId": prediction["predictionId"],
            "prediction": prediction["prediction"],
            "type": prediction["type"],
            "predictedDirection": prediction["direction"],
            "actualDirection": actualOutcome.get("direction", ""),
            "predictedTiming": prediction["predictedTiming"],
            "actualTiming": actualOutcome.get("timing", ""),
            "accuracyScore": prediction["accuracyScore"],
        }

    def _analyzeCommonFactors(self, result: ReasoningFeedbackResult) -> None:
        """分析错误模式的共同因素。

        Args:
            result: 推理反馈结果（会修改 errorPatterns 中的 commonFactor）
        """
        for errorType, pattern in result.errorPatterns.items():
            if pattern.count == 0:
                continue

            # 按预测类型分组统计
            typeCounts: Dict[str, int] = {}
            for example in pattern.examples:
                predType = example.get("type", "unknown")
                typeCounts[predType] = typeCounts.get(predType, 0) + 1

            # 找出最常见的预测类型
            if typeCounts:
                mostCommonType = max(typeCounts, key=typeCounts.get)
                label = ERROR_TYPE_LABELS.get(errorType, errorType)
                pattern.commonFactor = f"{label}主要集中在 {mostCommonType} 类型预测（{typeCounts[mostCommonType]}/{pattern.count}）"

    def _generateRecommendations(self, result: ReasoningFeedbackResult) -> List[str]:
        """生成改进建议。

        Args:
            result: 推理反馈结果

        Returns:
            List[str]: 改进建议列表
        """
        recommendations = []

        # 方向错误建议
        directionCount = result.getErrorCount(ERROR_TYPE_DIRECTION)
        if directionCount >= 3:
            recommendations.append(
                f"方向预测错误 {directionCount} 次，建议检查方向判断逻辑，"
                f"特别关注信号方向与预测方向的一致性"
            )

        # 幅度高估建议
        overCount = result.getErrorCount(ERROR_TYPE_MAGNITUDE_OVER)
        if overCount >= 3:
            recommendations.append(
                f"幅度高估 {overCount} 次，建议在幅度预测中增加保守因子，"
                f"降低高估倾向"
            )

        # 幅度低估建议
        underCount = result.getErrorCount(ERROR_TYPE_MAGNITUDE_UNDER)
        if underCount >= 3:
            recommendations.append(
                f"幅度低估 {underCount} 次，建议在幅度预测中考虑更多上行因素，"
                f"提高对变化幅度的敏感度"
            )

        # 时点过早建议
        earlyCount = result.getErrorCount(ERROR_TYPE_TIMING_EARLY)
        if earlyCount >= 3:
            recommendations.append(
                f"时点预测过早 {earlyCount} 次，建议在时点预测中增加缓冲期，"
                f"避免过于乐观的时间估计"
            )

        # 时点过晚建议
        lateCount = result.getErrorCount(ERROR_TYPE_TIMING_LATE)
        if lateCount >= 3:
            recommendations.append(
                f"时点预测过晚 {lateCount} 次，建议在时点预测中加快响应速度，"
                f"提高对早期信号的识别能力"
            )

        # 整体准确率建议
        if result.totalPredictions >= 10:
            if result.overallAccuracy < 0.5:
                recommendations.append(
                    f"整体准确率 {result.overallAccuracy:.1%} 低于 50%，"
                    f"建议全面审查推理逻辑和信号筛选机制"
                )
            elif result.overallAccuracy < 0.7:
                recommendations.append(
                    f"整体准确率 {result.overallAccuracy:.1%} 有提升空间，"
                    f"建议针对高频错误类型优化 prompt"
                )

        # 如果没有建议，添加默认建议
        if not recommendations and result.falsifiedCount > 0:
            recommendations.append(
                f"共 {result.falsifiedCount} 条预测被证伪，"
                f"建议持续监控错误模式变化"
            )

        return recommendations

    def _saveErrorPatterns(self, result: ReasoningFeedbackResult) -> None:
        """保存错误模式到 reasoning_error_patterns 表。

        Args:
            result: 推理反馈结果
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            for errorType, pattern in result.errorPatterns.items():
                if pattern.count == 0:
                    continue

                examplesJson = json.dumps(pattern.examples, ensure_ascii=False)
                recommendationsJson = json.dumps(result.recommendations, ensure_ascii=False)

                conn.execute(
                    """
                    INSERT INTO reasoning_error_patterns
                        (periodStart, periodEnd, errorType, count,
                         commonFactor, examples, recommendations, createdAt)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        result.periodStart,
                        result.periodEnd,
                        errorType,
                        pattern.count,
                        pattern.commonFactor,
                        examplesJson,
                        recommendationsJson,
                        result.appliedAt,
                    ),
                )
            conn.commit()
            logger.info(
                "error_patterns_saved",
                patternCount=len([p for p in result.errorPatterns.values() if p.count > 0]),
            )
        except sqlite3.Error as e:
            logger.error("error_patterns_save_failed", error=str(e))
        finally:
            conn.close()

    def _recordFeedback(self, result: ReasoningFeedbackResult) -> None:
        """记录反馈到 feedback_records 表。

        Args:
            result: 推理反馈结果
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            feedbackId = f"fb_{uuid.uuid4().hex[:12]}"
            reason = (
                f"推理错误模式识别：{result.falsifiedCount}/{result.totalPredictions} 条证伪，"
                f"整体准确率 {result.overallAccuracy:.1%}"
            )

            conn.execute(
                """
                INSERT INTO feedback_records
                    (feedbackId, predictionId, feedbackType, targetSystem, targetId,
                     action, beforeValue, afterValue, reason, accuracyScore,
                     appliedAt, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    feedbackId,
                    None,  # 推理反馈不关联单个预测
                    FEEDBACK_TYPE,
                    TARGET_SYSTEM,
                    None,  # 推理反馈没有特定目标 ID
                    ACTION_ERROR_IDENTIFY,
                    result.overallAccuracy,  # 调整前准确率
                    result.overallAccuracy,  # 调整后准确率（推理反馈不直接调整）
                    reason,
                    result.overallAccuracy,
                    result.appliedAt,
                    "applied",
                ),
            )
            conn.commit()
        except sqlite3.Error as e:
            logger.error("feedback_record_failed", error=str(e))
        finally:
            conn.close()


# =============================================================================
# 模块级便捷函数
# =============================================================================

def identifyReasoningErrors(
    dbPath: Optional[str] = None,
    periodStart: Optional[str] = None,
    periodEnd: Optional[str] = None,
    dryRun: bool = False,
) -> ReasoningFeedbackResult:
    """识别推理错误模式（模块级便捷函数）。

    Args:
        dbPath: 数据库路径
        periodStart: 周期起始日期
        periodEnd: 周期结束日期
        dryRun: 干跑模式

    Returns:
        ReasoningFeedbackResult: 推理反馈结果
    """
    channel = ReasoningFeedbackChannel(dbPath=dbPath, dryRun=dryRun)
    return channel.identifyReasoningErrors(periodStart, periodEnd)


def getReasoningErrorPatterns(
    dbPath: Optional[str] = None,
    periodStart: Optional[str] = None,
    limit: int = 100,
) -> List[Dict[str, Any]]:
    """获取推理错误模式记录（模块级便捷函数）。

    Args:
        dbPath: 数据库路径
        periodStart: 周期起始日期
        limit: 返回条数上限

    Returns:
        List[Dict[str, Any]]: 错误模式记录列表
    """
    channel = ReasoningFeedbackChannel(dbPath=dbPath)
    return channel.getErrorPatterns(periodStart, limit)


def getReasoningRecommendations(
    dbPath: Optional[str] = None,
    periodStart: Optional[str] = None,
    limit: int = 10,
) -> List[str]:
    """获取推理改进建议（模块级便捷函数）。

    Args:
        dbPath: 数据库路径
        periodStart: 周期起始日期
        limit: 返回条数上限

    Returns:
        List[str]: 改进建议列表
    """
    channel = ReasoningFeedbackChannel(dbPath=dbPath)
    return channel.getRecommendations(periodStart, limit)
