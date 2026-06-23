"""
信源反馈通道（→ S3）

根据信源历史预测准确率，自动调整 S3 的 authorityScore，让准确率高的信源获得更高权重。

权重调整规则：
    - 准确率 > 0.7 且样本 ≥ 5：权重提升（+0.05 ~ +0.10）
    - 准确率 0.5-0.7 且样本 ≥ 5：不变
    - 准确率 < 0.5 且样本 ≥ 5：权重降低（-0.05 ~ -0.20）
    - 样本 < 5：不调整

数据流：
    1. 从 predictions 表获取已验证预测（含 sourceId）
    2. 按信源聚合准确率
    3. 计算权重调整
    4. 调用 S3 API 更新信源权重
    5. 记录到 feedback_records 表
"""

import json
import os
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from urllib import error, request

from feedback.db import getFeedbackDb

import structlog

logger = structlog.get_logger(__name__)


# =============================================================================
# 常量
# =============================================================================

# 最小样本量（低于此值不调整权重）
MIN_SAMPLE_SIZE = 5

# 准确率阈值
HIGH_ACCURACY_THRESHOLD = 0.7
LOW_ACCURACY_THRESHOLD = 0.5

# 权重调整范围
MAX_INCREASE = 0.1
MAX_DECREASE = 0.2
MIN_AUTHORITY = 0.1
MAX_AUTHORITY = 1.0

# 调整系数
INCREASE_FACTOR = 0.3
DECREASE_FACTOR = 0.4

# S3 API 配置
DEFAULT_S3_API_BASE = os.environ.get("S3_API_BASE", "http://localhost:8000/api/v1")
S3_SOURCES_PATH = "/sources/{sourceId}"
S3_API_TIMEOUT = 10  # 秒

# 反馈类型
FEEDBACK_TYPE = "source"
TARGET_SYSTEM = "s3"
ACTION_WEIGHT_ADJUST = "weight_adjust"


# =============================================================================
# 数据类
# =============================================================================

@dataclass
class SourceStat:
    """信源准确率统计项。"""

    sourceId: str
    total: int
    verified: int
    falsified: int
    accuracy: float
    avgConfidence: float = 0.0
    avgAccuracyScore: float = 0.0
    avgTimelinessScore: float = 0.0  # 时效性评分（0-1，越早越准越高）

    def toDict(self) -> Dict[str, Any]:
        """转换为字典。"""
        return {
            "sourceId": self.sourceId,
            "total": self.total,
            "verified": self.verified,
            "falsified": self.falsified,
            "accuracy": self.accuracy,
            "avgConfidence": self.avgConfidence,
            "avgAccuracyScore": self.avgAccuracyScore,
            "avgTimelinessScore": self.avgTimelinessScore,
        }


@dataclass
class FeedbackAction:
    """信源反馈动作。"""

    feedbackId: str
    sourceId: str
    beforeValue: float
    afterValue: float
    adjustment: float
    reason: str
    sampleSize: int
    accuracy: float
    appliedAt: str = ""
    skipped: bool = False  # 是否跳过（样本不足或准确率在中间区间）

    def toDict(self) -> Dict[str, Any]:
        """转换为字典。"""
        return {
            "feedbackId": self.feedbackId,
            "sourceId": self.sourceId,
            "beforeValue": self.beforeValue,
            "afterValue": self.afterValue,
            "adjustment": self.adjustment,
            "reason": self.reason,
            "sampleSize": self.sampleSize,
            "accuracy": self.accuracy,
            "appliedAt": self.appliedAt,
            "skipped": self.skipped,
        }


@dataclass
class SourceFeedbackResult:
    """信源反馈结果。"""

    totalSources: int = 0
    adjustedSources: int = 0
    skippedSources: int = 0
    actions: List[FeedbackAction] = field(default_factory=list)

    def toDict(self) -> Dict[str, Any]:
        """转换为字典。"""
        return {
            "totalSources": self.totalSources,
            "adjustedSources": self.adjustedSources,
            "skippedSources": self.skippedSources,
            "actions": [a.toDict() for a in self.actions],
        }


# =============================================================================
# 核心类
# =============================================================================

class SourceFeedbackChannel:
    """信源反馈通道。

    根据信源历史预测准确率，自动调整 S3 的 authorityScore。

    Attributes:
        dbPath: 数据库路径
        s3ApiBase: S3 API 基础 URL
        dryRun: 干跑模式（不实际调用 S3 API，不写入 feedback_records）
    """

    def __init__(
        self,
        dbPath: Optional[str] = None,
        s3ApiBase: Optional[str] = None,
        dryRun: bool = False,
    ) -> None:
        """初始化信源反馈通道。

        Args:
            dbPath: 数据库路径（默认使用 feedback.db.DEFAULT_FEEDBACK_DB_PATH）
            s3ApiBase: S3 API 基础 URL（默认使用 DEFAULT_S3_API_BASE）
            dryRun: 干跑模式
        """
        self.dbPath = dbPath
        self.s3ApiBase = s3ApiBase or DEFAULT_S3_API_BASE
        self.dryRun = dryRun

    # =========================================================================
    # 公开方法
    # =========================================================================

    def applyFeedback(self) -> SourceFeedbackResult:
        """应用信源反馈（主入口）。

        流程：
            1. 聚合信源准确率
            2. 对每个信源计算权重调整
            3. 调用 S3 API 更新权重
            4. 记录到 feedback_records 表

        Returns:
            SourceFeedbackResult: 反馈结果
        """
        logger.info("source_feedback_started", dryRun=self.dryRun)

        # 1. 聚合信源准确率
        sourceStats = self.aggregateAccuracyBySource()
        logger.info(
            "source_feedback_aggregated",
            totalSources=len(sourceStats),
        )

        result = SourceFeedbackResult(totalSources=len(sourceStats))

        # 2. 对每个信源计算权重调整
        for sourceId, stat in sourceStats.items():
            action = self._processSource(sourceId, stat)
            result.actions.append(action)

            if action.skipped:
                result.skippedSources += 1
            else:
                result.adjustedSources += 1

        # 3. 记录结果
        logger.info(
            "source_feedback_completed",
            totalSources=result.totalSources,
            adjustedSources=result.adjustedSources,
            skippedSources=result.skippedSources,
            dryRun=self.dryRun,
        )

        return result

    def aggregateAccuracyBySource(self) -> Dict[str, SourceStat]:
        """按信源聚合已验证预测的准确率。

        Returns:
            Dict[str, SourceStat]: 信源ID → 统计项
        """
        import json as _json

        conn = getFeedbackDb(self.dbPath)
        try:
            # 查询所有已验证/已证伪的预测（含 sourceId 和时效性相关字段）
            cursor = conn.execute(
                """
                SELECT sourceId, status, accuracyScore, confidence,
                       createdAt, expiresAt, verifiedAt, actualOutcome
                FROM predictions
                WHERE status IN ('verified', 'falsified')
                  AND sourceId IS NOT NULL
                  AND sourceId != ''
                """
            )

            stats: Dict[str, SourceStat] = {}
            # 用于累计每个信源的 timelinessScore
            timelinessScores: Dict[str, List[float]] = {}

            for row in cursor:
                sourceId = row["sourceId"]
                status = row["status"]
                accuracyScore = row["accuracyScore"] or 0.0
                confidence = row["confidence"] or 0.0

                if sourceId not in stats:
                    stats[sourceId] = SourceStat(
                        sourceId=sourceId,
                        total=0,
                        verified=0,
                        falsified=0,
                        accuracy=0.0,
                    )
                    timelinessScores[sourceId] = []

                stat = stats[sourceId]
                stat.total += 1
                if status == "verified":
                    stat.verified += 1
                else:
                    stat.falsified += 1

                stat.avgConfidence += confidence
                stat.avgAccuracyScore += accuracyScore

                # 计算该预测的时效性评分
                createdAt = row["createdAt"] or ""
                expiresAt = row["expiresAt"] or ""
                verifiedAt = row["verifiedAt"] or ""
                actualOutcome = row["actualOutcome"]

                directionMatch = False
                magnitudeMatch = False
                if actualOutcome:
                    try:
                        outcome = (
                            _json.loads(actualOutcome)
                            if isinstance(actualOutcome, str)
                            else actualOutcome
                        )
                        directionMatch = bool(outcome.get("directionMatch", False))
                        magnitudeMatch = bool(outcome.get("magnitudeMatch", False))
                    except (_json.JSONDecodeError, TypeError):
                        pass

                if createdAt and expiresAt and verifiedAt:
                    ts = self.calculateTimelinessScore(
                        createdAt,
                        expiresAt,
                        verifiedAt,
                        directionMatch,
                        magnitudeMatch,
                    )
                    timelinessScores[sourceId].append(ts)

            # 计算平均值
            for sourceId, stat in stats.items():
                if stat.total > 0:
                    stat.accuracy = stat.verified / stat.total
                    stat.avgConfidence /= stat.total
                    stat.avgAccuracyScore /= stat.total
                    scores = timelinessScores.get(sourceId, [])
                    stat.avgTimelinessScore = (
                        sum(scores) / len(scores) if scores else 0.0
                    )

            return stats
        finally:
            conn.close()

    def getSourceAuthority(self, sourceId: str) -> Optional[float]:
        """获取信源当前的 authorityScore。

        优先从 S3 API 获取，如果 API 不可用则从本地缓存读取。

        Args:
            sourceId: 信源 ID

        Returns:
            Optional[float]: authorityScore（0-1），如果信源不存在返回 None
        """
        if self.dryRun:
            # 干跑模式：从本地缓存读取
            return self._getCachedAuthority(sourceId)

        try:
            url = self.s3ApiBase + S3_SOURCES_PATH.format(sourceId=sourceId)
            req = request.Request(url, method="GET")
            with request.urlopen(req, timeout=S3_API_TIMEOUT) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return float(data.get("authorityScore", 0.7))
        except (error.URLError, error.HTTPError, json.JSONDecodeError, KeyError) as e:
            logger.warning(
                "source_authority_fetch_failed",
                sourceId=sourceId,
                error=str(e),
            )
            # API 不可用时从本地缓存读取
            return self._getCachedAuthority(sourceId)

    def updateSourceAuthority(
        self,
        sourceId: str,
        newAuthority: float,
        metadata: Dict[str, Any],
    ) -> bool:
        """更新信源的 authorityScore。

        Args:
            sourceId: 信源 ID
            newAuthority: 新的 authorityScore（0-1）
            metadata: 元数据（reason, sampleSize, previousValue, newValue, adjustedAt）

        Returns:
            bool: 是否成功更新
        """
        if self.dryRun:
            logger.info(
                "source_authority_update_skipped",
                sourceId=sourceId,
                newAuthority=newAuthority,
                dryRun=True,
            )
            return True

        try:
            url = self.s3ApiBase + S3_SOURCES_PATH.format(sourceId=sourceId)
            payload = json.dumps({"authorityScore": newAuthority}).encode("utf-8")
            req = request.Request(
                url,
                data=payload,
                method="PATCH",
                headers={"Content-Type": "application/json"},
            )
            with request.urlopen(req, timeout=S3_API_TIMEOUT) as resp:
                resp.read()
                logger.info(
                    "source_authority_updated",
                    sourceId=sourceId,
                    newAuthority=newAuthority,
                )
                return True
        except (error.URLError, error.HTTPError, json.JSONDecodeError) as e:
            logger.error(
                "source_authority_update_failed",
                sourceId=sourceId,
                error=str(e),
            )
            return False

    def calculateTimelinessScore(
        self,
        predictionCreatedAt: str,
        predictionExpiresAt: str,
        verifiedAt: str,
        directionMatch: bool,
        magnitudeMatch: bool,
    ) -> float:
        """计算信源时效性评分。

        规则：
            - 越早越准（提前 >90天 + 方向正确 + 幅度匹配）：1.0
            - 早且方向准但值不对（提前 >30天 + 方向正确 + 幅度偏差）：0.4
            - 晚但准（提前 7-30天 + 方向正确）：0.6
            - 很晚或错误大（提前 <7天 或 方向错误）：0.0

        Args:
            predictionCreatedAt: 预测创建时间（ISO 格式）
            predictionExpiresAt: 预测验证截止时间（ISO 格式）
            verifiedAt: 实际验证时间（ISO 格式）
            directionMatch: 方向是否匹配
            magnitudeMatch: 幅度是否匹配

        Returns:
            float: 时效性评分（0.0-1.0）
        """
        try:
            createdAt = datetime.fromisoformat(
                predictionCreatedAt.replace("Z", "+00:00")
            )
            expiresAt = datetime.fromisoformat(
                predictionExpiresAt.replace("Z", "+00:00")
            )
            # verifiedAt 参数名与模块级 verifiedAt 变量冲突，使用字符串处理
            verifiedAtDt = datetime.fromisoformat(
                verifiedAt.replace("Z", "+00:00")
            )
        except (ValueError, TypeError, AttributeError):
            return 0.0

        # 计算提前天数（预测提前量 = 验证截止 - 创建时间）
        leadDays = (expiresAt - createdAt).total_seconds() / 86400

        # 方向错误 → 0.0
        if not directionMatch:
            return 0.0

        # 越早越准：提前 >90天 + 方向正确
        if leadDays > 90:
            if magnitudeMatch:
                return 1.0
            else:
                # 早且方向准但值不对
                return 0.4

        # 晚但准：提前 7-30天 + 方向正确
        if 7 <= leadDays <= 30:
            return 0.6

        # 提前 31-90天 + 方向正确
        if 31 <= leadDays <= 90:
            return 0.6 if magnitudeMatch else 0.4

        # 很晚（提前 <7天）
        return 0.0

    def calculateAdjustment(
        self,
        accuracy: float,
        sampleSize: int,
        avgTimelinessScore: float = 0.0,
    ) -> float:
        """计算权重调整值。

        规则：
            - 准确率 > 0.7 且样本 ≥ 5：权重提升（+0.05 ~ +0.10）
            - 准确率 0.5-0.7 且样本 ≥ 5：不变（0）
            - 准确率 < 0.5 且样本 ≥ 5：权重降低（-0.05 ~ -0.20）
            - 样本 < 5：不变（0）
            - 时效性奖励：avgTimelinessScore * 0.05（最多 +0.05）
            - 时效性惩罚：avgTimelinessScore < 0.2 时 -0.05

        Args:
            accuracy: 准确率（0-1）
            sampleSize: 样本量
            avgTimelinessScore: 平均时效性评分（0-1，越早越准越高）

        Returns:
            float: 调整值（正=提升，负=降低，0=不变）
        """
        if sampleSize < MIN_SAMPLE_SIZE:
            return 0.0

        # 原有准确率调整
        accuracyAdjustment = 0.0
        if accuracy > HIGH_ACCURACY_THRESHOLD:
            # 准确率 > 0.7：权重提升（最多 +0.1）
            accuracyAdjustment = min(
                MAX_INCREASE,
                (accuracy - HIGH_ACCURACY_THRESHOLD) * INCREASE_FACTOR,
            )
        elif accuracy < LOW_ACCURACY_THRESHOLD:
            # 准确率 < 0.5：权重降低（最多 -0.2）
            accuracyAdjustment = max(
                -MAX_DECREASE,
                (LOW_ACCURACY_THRESHOLD - accuracy) * -DECREASE_FACTOR,
            )
        accuracyAdjustment = round(accuracyAdjustment, 4)

        # 新增：时效性奖励（最多 +0.05）
        timelinessBonus = avgTimelinessScore * 0.05

        # 新增：时效性惩罚（评分 < 0.2 时惩罚 -0.05）
        timelinessPenalty = 0.0
        if avgTimelinessScore < 0.2:
            timelinessPenalty = -0.05

        return round(accuracyAdjustment + timelinessBonus + timelinessPenalty, 4)

    def getFeedbackRecords(
        self,
        sourceId: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        """获取反馈记录。

        Args:
            sourceId: 信源 ID（可选，不指定则返回所有）
            limit: 返回条数上限

        Returns:
            List[Dict[str, Any]]: 反馈记录列表
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            if sourceId:
                cursor = conn.execute(
                    """
                    SELECT * FROM feedback_records
                    WHERE feedbackType = ? AND targetId = ?
                    ORDER BY appliedAt DESC
                    LIMIT ?
                    """,
                    (FEEDBACK_TYPE, sourceId, limit),
                )
            else:
                cursor = conn.execute(
                    """
                    SELECT * FROM feedback_records
                    WHERE feedbackType = ?
                    ORDER BY appliedAt DESC
                    LIMIT ?
                    """,
                    (FEEDBACK_TYPE, limit),
                )
            return [dict(row) for row in cursor.fetchall()]
        finally:
            conn.close()

    # =========================================================================
    # 内部方法
    # =========================================================================

    def _processSource(self, sourceId: str, stat: SourceStat) -> FeedbackAction:
        """处理单个信源的反馈。

        Args:
            sourceId: 信源 ID
            stat: 信源统计项

        Returns:
            FeedbackAction: 反馈动作
        """
        feedbackId = f"fb_{uuid.uuid4().hex[:12]}"
        nowIso = datetime.now(timezone.utc).isoformat()

        # 样本量不足，跳过
        if stat.total < MIN_SAMPLE_SIZE:
            return FeedbackAction(
                feedbackId=feedbackId,
                sourceId=sourceId,
                beforeValue=0.0,
                afterValue=0.0,
                adjustment=0.0,
                reason=f"样本量不足（{stat.total} < {MIN_SAMPLE_SIZE}）",
                sampleSize=stat.total,
                accuracy=stat.accuracy,
                appliedAt=nowIso,
                skipped=True,
            )

        # 计算权重调整（含时效性奖励/惩罚）
        adjustment = self.calculateAdjustment(
            stat.accuracy,
            stat.total,
            stat.avgTimelinessScore,
        )

        # 获取当前权重
        currentAuthority = self.getSourceAuthority(sourceId)
        if currentAuthority is None:
            currentAuthority = 0.7  # 默认权重

        # 准确率在中间区间且无时效性奖励，不调整
        if adjustment == 0.0:
            return FeedbackAction(
                feedbackId=feedbackId,
                sourceId=sourceId,
                beforeValue=currentAuthority,
                afterValue=currentAuthority,
                adjustment=0.0,
                reason=f"准确率 {stat.accuracy:.2f} 在中间区间（0.5-0.7），时效性评分 {stat.avgTimelinessScore:.2f}，不调整",
                sampleSize=stat.total,
                accuracy=stat.accuracy,
                appliedAt=nowIso,
                skipped=True,
            )

        # 计算新权重
        newAuthority = max(
            MIN_AUTHORITY,
            min(MAX_AUTHORITY, currentAuthority + adjustment),
        )
        newAuthority = round(newAuthority, 4)

        # 如果调整后与调整前相同（已到边界），跳过
        if newAuthority == currentAuthority:
            return FeedbackAction(
                feedbackId=feedbackId,
                sourceId=sourceId,
                beforeValue=currentAuthority,
                afterValue=currentAuthority,
                adjustment=0.0,
                reason=f"权重已达边界（{currentAuthority}），无需调整",
                sampleSize=stat.total,
                accuracy=stat.accuracy,
                appliedAt=nowIso,
                skipped=True,
            )

        # 调用 S3 API 更新权重
        reason = f"历史准确率 {stat.accuracy:.2f}（样本 {stat.total}），时效性评分 {stat.avgTimelinessScore:.2f}"
        metadata = {
            "reason": reason,
            "sampleSize": stat.total,
            "previousValue": currentAuthority,
            "newValue": newAuthority,
            "adjustedAt": nowIso,
        }

        success = self.updateSourceAuthority(sourceId, newAuthority, metadata)

        action = FeedbackAction(
            feedbackId=feedbackId,
            sourceId=sourceId,
            beforeValue=currentAuthority,
            afterValue=newAuthority if success else currentAuthority,
            adjustment=adjustment if success else 0.0,
            reason=reason,
            sampleSize=stat.total,
            accuracy=stat.accuracy,
            appliedAt=nowIso,
            skipped=not success,
        )

        # 记录到 feedback_records 表
        if success and not self.dryRun:
            self._recordFeedback(action)
        elif success and self.dryRun:
            logger.info(
                "feedback_record_skipped",
                feedbackId=feedbackId,
                sourceId=sourceId,
                dryRun=True,
            )

        return action

    def _recordFeedback(self, action: FeedbackAction) -> None:
        """记录反馈到 feedback_records 表。

        Args:
            action: 反馈动作
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            conn.execute(
                """
                INSERT INTO feedback_records
                    (feedbackId, predictionId, feedbackType, targetSystem, targetId,
                     action, beforeValue, afterValue, reason, accuracyScore, appliedAt, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    action.feedbackId,
                    None,  # 信源反馈不关联单个预测
                    FEEDBACK_TYPE,
                    TARGET_SYSTEM,
                    action.sourceId,
                    ACTION_WEIGHT_ADJUST,
                    action.beforeValue,
                    action.afterValue,
                    action.reason,
                    action.accuracy,
                    action.appliedAt,
                    "applied",
                ),
            )
            conn.commit()
        except sqlite3.Error as e:
            logger.error("feedback_record_failed", error=str(e))
        finally:
            conn.close()

    def _getCachedAuthority(self, sourceId: str) -> Optional[float]:
        """从 feedback_records 表获取信源最近一次的 authorityScore。

        Args:
            sourceId: 信源 ID

        Returns:
            Optional[float]: 缓存的 authorityScore，如果没有返回 0.7（默认值）
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            cursor = conn.execute(
                """
                SELECT afterValue FROM feedback_records
                WHERE feedbackType = ? AND targetId = ?
                ORDER BY appliedAt DESC LIMIT 1
                """,
                (FEEDBACK_TYPE, sourceId),
            )
            row = cursor.fetchone()
            if row:
                return float(row["afterValue"])
            return 0.7  # 默认权重
        except sqlite3.Error:
            return 0.7
        finally:
            conn.close()


# =============================================================================
# 模块级便捷函数
# =============================================================================

def applySourceFeedback(
    dbPath: Optional[str] = None,
    s3ApiBase: Optional[str] = None,
    dryRun: bool = False,
) -> SourceFeedbackResult:
    """应用信源反馈（模块级便捷函数）。

    Args:
        dbPath: 数据库路径
        s3ApiBase: S3 API 基础 URL
        dryRun: 干跑模式

    Returns:
        SourceFeedbackResult: 反馈结果
    """
    channel = SourceFeedbackChannel(
        dbPath=dbPath,
        s3ApiBase=s3ApiBase,
        dryRun=dryRun,
    )
    return channel.applyFeedback()


def aggregateAccuracyBySource(
    dbPath: Optional[str] = None,
) -> Dict[str, SourceStat]:
    """按信源聚合准确率（模块级便捷函数）。

    Args:
        dbPath: 数据库路径

    Returns:
        Dict[str, SourceStat]: 信源ID → 统计项
    """
    channel = SourceFeedbackChannel(dbPath=dbPath)
    return channel.aggregateAccuracyBySource()


def calculateSourceAdjustment(
    accuracy: float,
    sampleSize: int,
    avgTimelinessScore: float = 0.0,
) -> float:
    """计算信源权重调整值（模块级便捷函数）。

    Args:
        accuracy: 准确率（0-1）
        sampleSize: 样本量
        avgTimelinessScore: 平均时效性评分（0-1，越早越准越高）

    Returns:
        float: 调整值
    """
    channel = SourceFeedbackChannel()
    return channel.calculateAdjustment(accuracy, sampleSize, avgTimelinessScore)
