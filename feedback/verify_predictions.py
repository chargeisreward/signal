"""
Layer 5 预测验证引擎 — 定时验证待验证预测。

职责（T11.2）：
  - Step 1: 查询待验证预测（status='pending' AND expiresAt > now AND createdAt < now - 7d）
  - Step 2: 按预测类型分发到对应验证器（通过 VerifierRegistry）
  - Step 3: 计算准确度（方向 0.5 + 幅度 0.3 + 时点 0.2）—— 委托给 accuracy_calculator
  - Step 4: 更新预测状态（accuracy > 0.6 → verified，≤ 0.6 → falsified，过期 → expired）
  - Step 5: 触发反馈分发（占位，T12.5 实现）

定时任务：每周一 9:00 执行（cron: 0 9 * * 1）

使用示例：
    from feedback.verify_predictions import verifyPredictions

    # 执行一次验证
    summary = verifyPredictions()

    # 干跑模式（不写入数据库）
    summary = verifyPredictions(dryRun=True)

    # 手动指定验证器注册表
    from feedback.verifiers import VerifierRegistry, BaseVerifier
    registry = VerifierRegistry()
    registry.register(MyVerifier())
    from feedback.verify_predictions import PredictionVerifier
    verifier = PredictionVerifier(registry=registry)
    summary = verifier.runVerification()
"""

import os
import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import structlog

from feedback.accuracy_calculator import (
    DEFAULT_ACCURACY_THRESHOLD,
    DEFAULT_WEIGHT_DIRECTION,
    DEFAULT_WEIGHT_MAGNITUDE,
    DEFAULT_WEIGHT_TIMING,
    AccuracyCalculator,
    AccuracyResult,
    calculateAccuracy as _calculateAccuracy,
    calculateMagnitudeAccuracy as _calculateMagnitudeAccuracy,
    calculateTimingAccuracy as _calculateTimingAccuracy,
    identifyErrorType as _identifyErrorType,
    parseMagnitudeRange as _parseMagnitudeRange,
    parseQuarter as _parseQuarter,
)
from feedback.db import getFeedbackDb, initFeedbackDb
from feedback.verifiers import (
    BaseVerifier,
    VerificationResult,
    VerifierRegistry,
    getGlobalRegistry,
)

logger = structlog.get_logger(__name__)


# =============================================================================
# 常量
# =============================================================================
# 待验证预测的最小年龄（天）—— 创建超过此天数才进入验证队列
DEFAULT_MIN_AGE_DAYS = 7

# 准确度阈值 —— 大于此值标记为 verified，否则 falsified
# 从 accuracy_calculator 模块导入（保持向后兼容）
ACCURACY_THRESHOLD = DEFAULT_ACCURACY_THRESHOLD

# 准确度权重（从 accuracy_calculator 模块导入，保持向后兼容）
WEIGHT_DIRECTION = DEFAULT_WEIGHT_DIRECTION
WEIGHT_MAGNITUDE = DEFAULT_WEIGHT_MAGNITUDE
WEIGHT_TIMING = DEFAULT_WEIGHT_TIMING

# 每周一 9:00 的 cron 表达式
WEEKLY_CRON = "0 9 * * 1"


# =============================================================================
# 数据类
# =============================================================================
@dataclass
class VerificationSummary:
    """
    验证批次汇总报告。

    Attributes:
        total: 待验证预测总数
        verified: 已验证（获取到实际结果）数量
        falsified: 已证伪数量
        expired: 已过期数量
        skipped: 跳过数量（无匹配验证器或数据不足）
        errors: 处理出错数量
        results: 所有验证结果列表
        startedAt: 批次开始时间
        finishedAt: 批次结束时间
        durationSeconds: 耗时（秒）
    """

    total: int = 0
    verified: int = 0
    falsified: int = 0
    expired: int = 0
    skipped: int = 0
    errors: int = 0
    results: List[VerificationResult] = field(default_factory=list)
    startedAt: Optional[str] = None
    finishedAt: Optional[str] = None
    durationSeconds: float = 0.0

    def toDict(self) -> Dict[str, Any]:
        """转换为字典。"""
        d = asdict(self)
        d["results"] = [r.toDict() for r in self.results]
        return d


# =============================================================================
# 准确度计算 — 委托给 accuracy_calculator 模块（T11.6）
# =============================================================================
# 以下函数为向后兼容的重新导出，实际实现见 feedback/accuracy_calculator.py
calculateAccuracy = _calculateAccuracy
calculateMagnitudeAccuracy = _calculateMagnitudeAccuracy
calculateTimingAccuracy = _calculateTimingAccuracy
parseMagnitudeRange = _parseMagnitudeRange
parseQuarter = _parseQuarter
identifyErrorType = _identifyErrorType


# =============================================================================
# 主验证引擎
# =============================================================================
class PredictionVerifier:
    """
    预测验证引擎 — 协调验证流程的主类。

    职责：
      1. 查询待验证预测
      2. 分发到验证器
      3. 计算准确度
      4. 更新预测状态
      5. 触发反馈分发（占位）
    """

    def __init__(
        self,
        dbPath: Optional[str] = None,
        registry: Optional[VerifierRegistry] = None,
    ):
        """
        初始化预测验证引擎。

        Args:
            dbPath: 数据库路径（默认使用 DEFAULT_FEEDBACK_DB_PATH）
            registry: 验证器注册表（默认使用全局注册表）
        """
        from feedback.db import DEFAULT_FEEDBACK_DB_PATH

        self.dbPath = dbPath or DEFAULT_FEEDBACK_DB_PATH
        self.registry = registry or getGlobalRegistry()

    # -------------------------------------------------------------------------
    # Step 1: 查询待验证预测
    # -------------------------------------------------------------------------
    def findPendingPredictions(
        self,
        minAgeDays: int = DEFAULT_MIN_AGE_DAYS,
        now: Optional[datetime] = None,
    ) -> List[Dict[str, Any]]:
        """
        查询待验证预测项。

        筛选条件：
          - status = 'pending'
          - expiresAt > now（未过期）
          - createdAt < now - minAgeDays（创建超过 minAgeDays 天）

        Args:
            minAgeDays: 最小年龄（天），默认 7
            now: 当前时间（测试用，默认系统时间）

        Returns:
            List[Dict]: 待验证预测列表
        """
        if now is None:
            now = datetime.now(timezone.utc)
        cutoff = now - timedelta(days=minAgeDays)
        nowIso = now.isoformat()
        cutoffIso = cutoff.isoformat()

        conn = getFeedbackDb(self.dbPath)
        try:
            cursor = conn.execute(
                """
                SELECT * FROM predictions
                WHERE status = 'pending'
                  AND expiresAt > ?
                  AND createdAt < ?
                ORDER BY createdAt ASC
                """,
                (nowIso, cutoffIso),
            )
            rows = [dict(row) for row in cursor.fetchall()]
            logger.info(
                "found_pending_predictions",
                count=len(rows),
                minAgeDays=minAgeDays,
                cutoff=cutoffIso,
            )
            return rows
        finally:
            conn.close()

    # -------------------------------------------------------------------------
    # Step 2 + 3: 验证单个预测 + 计算准确度
    # -------------------------------------------------------------------------
    def verifyPrediction(self, prediction: Dict[str, Any]) -> VerificationResult:
        """
        验证单个预测项。

        流程：
          1. 从注册表获取对应验证器
          2. 调用验证器获取实际结果
          3. 计算准确度
          4. 确定新状态

        Args:
            prediction: 预测项字典

        Returns:
            VerificationResult: 验证结果
        """
        predictionId = prediction.get("predictionId", "unknown")
        predictionType = prediction.get("type", "unknown")
        nowIso = datetime.now(timezone.utc).isoformat()

        # 检查是否已过期
        expiresAt = prediction.get("expiresAt")
        if expiresAt and self._isExpired(expiresAt):
            return VerificationResult(
                predictionId=predictionId,
                verified=False,
                status="expired",
                reason="预测已过期",
                verifiedAt=nowIso,
            )

        # 从注册表获取验证器
        verifier = self.registry.get(predictionType)
        if verifier is None:
            return VerificationResult(
                predictionId=predictionId,
                verified=False,
                status="pending",
                reason=f"无匹配验证器（type={predictionType}）",
                verifiedAt=nowIso,
            )

        # 调用验证器
        try:
            result = verifier.verify(prediction)
        except Exception as e:
            logger.exception(
                "verifier_error",
                predictionId=predictionId,
                predictionType=predictionType,
                error=str(e),
            )
            return VerificationResult(
                predictionId=predictionId,
                verified=False,
                status="pending",
                reason=f"验证器异常: {type(e).__name__}: {str(e)}",
                verifiedAt=nowIso,
            )

        if not result.verified or result.actualOutcome is None:
            # 验证器无法获取实际结果
            return result

        # 计算准确度
        accuracy = calculateAccuracy(prediction, result.actualOutcome)
        result.accuracy = accuracy["composite"]
        result.directionAccuracy = accuracy["direction"]
        result.magnitudeAccuracy = accuracy["magnitude"]
        result.timingAccuracy = accuracy["timing"]
        result.errorType = accuracy["errorType"]

        # 确定新状态
        if result.accuracy > ACCURACY_THRESHOLD:
            result.status = "verified"
        else:
            result.status = "falsified"

        result.verifiedAt = nowIso
        return result

    # -------------------------------------------------------------------------
    # Step 4: 更新预测状态
    # -------------------------------------------------------------------------
    def updatePredictionStatus(
        self,
        predictionId: str,
        result: VerificationResult,
        dryRun: bool = False,
    ) -> bool:
        """
        更新预测项状态到数据库。

        Args:
            predictionId: 预测项 ID
            result: 验证结果
            dryRun: 干跑模式（不写入数据库）

        Returns:
            bool: 是否成功更新
        """
        if dryRun:
            logger.info(
                "dry_run_update_prediction",
                predictionId=predictionId,
                status=result.status,
                accuracy=result.accuracy,
            )
            return True

        conn = getFeedbackDb(self.dbPath)
        try:
            nowIso = result.verifiedAt or datetime.now(timezone.utc).isoformat()
            conn.execute(
                """
                UPDATE predictions
                SET status = ?,
                    accuracyScore = ?,
                    actualOutcome = ?,
                    verifiedAt = ?
                WHERE predictionId = ? AND status = 'pending'
                """,
                (
                    result.status,
                    result.accuracy,
                    self._serializeOutcome(result),
                    nowIso,
                    predictionId,
                ),
            )
            conn.commit()
            logger.info(
                "prediction_status_updated",
                predictionId=predictionId,
                status=result.status,
                accuracy=result.accuracy,
            )
            return True
        except sqlite3.Error as e:
            logger.exception(
                "update_prediction_error",
                predictionId=predictionId,
                error=str(e),
            )
            return False
        finally:
            conn.close()

    # -------------------------------------------------------------------------
    # Step 5: 触发反馈分发（路径A：即时触发，仅信源通道）
    # -------------------------------------------------------------------------
    def triggerFeedbackDispatch(self, results: List[VerificationResult]) -> None:
        """触发反馈分发（即时路径A，仅信源通道）。

        路径A：预测验证完成后即时触发，只触发信源反馈通道（避免耗时长的图谱/推理/Prompt 通道）。
        路径B：由 FeedbackScheduler 每周一10:00 UTC 定时调度所有通道。

        Args:
            results: 验证结果列表
        """
        verifiedResults = [
            r for r in results
            if r.verified and r.status in ("verified", "falsified")
        ]
        if not verifiedResults:
            logger.info("feedback_dispatch_skipped", reason="无已验证预测")
            return

        try:
            from feedback.feedback_dispatcher import FeedbackDispatcher, CHANNEL_SOURCE
            dispatcher = FeedbackDispatcher(
                dbPath=self.dbPath,
                dryRun=False,
                channels=[CHANNEL_SOURCE],  # 即时分发只触发信源通道
            )
            dispatchResult = dispatcher.dispatch()
            logger.info(
                "feedback_dispatched",
                dispatchId=dispatchResult.dispatchId,
                successChannels=dispatchResult.successChannels,
                totalResults=len(results),
                dispatchable=len(verifiedResults),
            )
        except Exception as e:
            logger.error("feedback_dispatch_failed", error=str(e))

    # -------------------------------------------------------------------------
    # 完整验证流程
    # -------------------------------------------------------------------------
    def runVerification(
        self,
        minAgeDays: int = DEFAULT_MIN_AGE_DAYS,
        dryRun: bool = False,
        now: Optional[datetime] = None,
    ) -> VerificationSummary:
        """
        执行完整验证流程（Step 1-5）。

        Args:
            minAgeDays: 待验证预测的最小年龄（天）
            dryRun: 干跑模式（不写入数据库）
            now: 当前时间（测试用）

        Returns:
            VerificationSummary: 验证批次汇总
        """
        startedAt = datetime.now(timezone.utc)
        summary = VerificationSummary(startedAt=startedAt.isoformat())

        logger.info(
            "verification_batch_started",
            dryRun=dryRun,
            minAgeDays=minAgeDays,
        )

        # Step 1: 查询待验证预测
        pendingPredictions = self.findPendingPredictions(minAgeDays=minAgeDays, now=now)
        summary.total = len(pendingPredictions)

        if not pendingPredictions:
            logger.info("no_pending_predictions")
            self._finalizeSummary(summary, startedAt)
            return summary

        # Step 2-4: 逐个验证
        for prediction in pendingPredictions:
            predictionId = prediction.get("predictionId", "unknown")
            try:
                result = self.verifyPrediction(prediction)
                summary.results.append(result)

                if result.status == "verified":
                    summary.verified += 1
                elif result.status == "falsified":
                    summary.falsified += 1
                elif result.status == "expired":
                    summary.expired += 1
                elif result.status == "pending":
                    # 区分验证器异常（errors）和其他跳过原因（skipped）
                    if result.reason and result.reason.startswith("验证器异常"):
                        summary.errors += 1
                    else:
                        summary.skipped += 1

                # Step 4: 更新状态
                if result.status in ("verified", "falsified", "expired"):
                    self.updatePredictionStatus(predictionId, result, dryRun=dryRun)

            except Exception as e:
                summary.errors += 1
                logger.exception(
                    "prediction_verification_failed",
                    predictionId=predictionId,
                    error=str(e),
                )
                summary.results.append(
                    VerificationResult(
                        predictionId=predictionId,
                        verified=False,
                        status="pending",
                        reason=f"处理异常: {type(e).__name__}: {str(e)}",
                        verifiedAt=datetime.now(timezone.utc).isoformat(),
                    )
                )

        # Step 5: 触发反馈分发
        if not dryRun:
            self.triggerFeedbackDispatch(summary.results)

        self._finalizeSummary(summary, startedAt)
        logger.info(
            "verification_batch_finished",
            total=summary.total,
            verified=summary.verified,
            falsified=summary.falsified,
            expired=summary.expired,
            skipped=summary.skipped,
            errors=summary.errors,
            durationSeconds=summary.durationSeconds,
        )
        return summary

    # -------------------------------------------------------------------------
    # 辅助方法
    # -------------------------------------------------------------------------
    def _isExpired(self, expiresAt: str) -> bool:
        """判断预测是否已过期。"""
        try:
            expTime = self._parseIso(expiresAt)
            now = datetime.now(timezone.utc)
            return expTime < now
        except (ValueError, TypeError):
            return False

    def _parseIso(self, isoStr: str) -> datetime:
        """解析 ISO-8601 时间字符串（兼容带/不带时区）。"""
        # 尝试带时区解析
        try:
            return datetime.fromisoformat(isoStr)
        except ValueError:
            pass
        # 不带时区则视为 UTC
        return datetime.fromisoformat(isoStr).replace(tzinfo=timezone.utc)

    def _serializeOutcome(self, result: VerificationResult) -> str:
        """将实际结果序列化为 JSON 字符串（存入 actualOutcome 字段）。

        包含 actualOutcome 数据和 errorType（供 accuracy_stats 统计使用）。
        """
        import json

        if result.actualOutcome is None:
            return ""
        # 将 errorType 合并到 actualOutcome 中，便于统计查询
        outcome = dict(result.actualOutcome)
        if result.errorType:
            outcome["errorType"] = result.errorType
        return json.dumps(outcome, ensure_ascii=False)

    def _finalizeSummary(self, summary: VerificationSummary, startedAt: datetime) -> None:
        """完成汇总报告。"""
        finishedAt = datetime.now(timezone.utc)
        summary.finishedAt = finishedAt.isoformat()
        summary.durationSeconds = round((finishedAt - startedAt).total_seconds(), 3)


# =============================================================================
# 模块级入口函数
# =============================================================================
def verifyPredictions(
    dbPath: Optional[str] = None,
    registry: Optional[VerifierRegistry] = None,
    minAgeDays: int = DEFAULT_MIN_AGE_DAYS,
    dryRun: bool = False,
) -> VerificationSummary:
    """
    执行一次预测验证（模块级入口）。

    Args:
        dbPath: 数据库路径（默认使用 DEFAULT_FEEDBACK_DB_PATH）
        registry: 验证器注册表（默认使用全局注册表）
        minAgeDays: 待验证预测的最小年龄（天）
        dryRun: 干跑模式（不写入数据库）

    Returns:
        VerificationSummary: 验证批次汇总
    """
    # 确保数据库已初始化
    initFeedbackDb(dbPath)

    verifier = PredictionVerifier(dbPath=dbPath, registry=registry)
    return verifier.runVerification(minAgeDays=minAgeDays, dryRun=dryRun)


def runWeeklyVerification() -> VerificationSummary:
    """
    每周一 9:00 定时验证任务入口。

    cron: 0 9 * * 1

    Returns:
        VerificationSummary: 验证批次汇总
    """
    logger.info("weekly_verification_started", cron=WEEKLY_CRON)
    summary = verifyPredictions()
    logger.info(
        "weekly_verification_finished",
        total=summary.total,
        verified=summary.verified,
        falsified=summary.falsified,
        durationSeconds=summary.durationSeconds,
    )
    return summary


# =============================================================================
# CLI 入口（用于手动触发验证）
# =============================================================================
def main():
    """命令行入口：手动触发预测验证。"""
    import argparse
    import json

    parser = argparse.ArgumentParser(description="预测验证引擎 — 验证待验证预测")
    parser.add_argument(
        "--db-path",
        default=None,
        help="数据库路径（默认使用 DEFAULT_FEEDBACK_DB_PATH）",
    )
    parser.add_argument(
        "--min-age-days",
        type=int,
        default=DEFAULT_MIN_AGE_DAYS,
        help=f"待验证预测的最小年龄（天，默认 {DEFAULT_MIN_AGE_DAYS}）",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="干跑模式（不写入数据库）",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="以 JSON 格式输出结果",
    )

    args = parser.parse_args()

    summary = verifyPredictions(
        dbPath=args.db_path,
        minAgeDays=args.min_age_days,
        dryRun=args.dry_run,
    )

    if args.json:
        print(json.dumps(summary.toDict(), ensure_ascii=False, indent=2))
    else:
        print(f"\n{'=' * 60}")
        print(f"预测验证批次报告")
        print(f"{'=' * 60}")
        print(f"开始时间: {summary.startedAt}")
        print(f"完成时间: {summary.finishedAt}")
        print(f"耗时: {summary.durationSeconds}s")
        print(f"{'─' * 60}")
        print(f"待验证总数: {summary.total}")
        print(f"  已验证 (verified): {summary.verified}")
        print(f"  已证伪 (falsified): {summary.falsified}")
        print(f"  已过期 (expired): {summary.expired}")
        print(f"  跳过 (skipped): {summary.skipped}")
        print(f"  出错 (errors): {summary.errors}")
        print(f"{'─' * 60}")

        if summary.results:
            print(f"\n详细结果:")
            for r in summary.results:
                status = f"[{r.status.upper()}]"
                acc = f"准确度={r.accuracy:.2f}" if r.accuracy is not None else "无准确度"
                reason = f"原因={r.reason}" if r.reason else ""
                print(f"  {r.predictionId}: {status} {acc} {reason}")

        print(f"{'=' * 60}\n")


if __name__ == "__main__":
    main()
