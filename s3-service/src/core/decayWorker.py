"""
S3 Service — 信号衰减 Worker（Decay Worker）

职责：定期重新计算所有信号的 effectiveWeight，反映信号随时间的衰减。

衰减公式：
  effectiveWeight = compositeScore × exp(-Δt / τ) × corroborationBoost / 100

其中：
  - Δt: 信号时间戳到当前的时间差（秒）
  - τ: 衰减时间常数，按信源 Tier 分层
      Tier 1（一手信源）: 43200 秒 (12h)  — 衰减慢，权威性高
      Tier 2（二手专业）: 86400 秒 (24h)  — 中等衰减
      Tier 3（高频弱信号）: 21600 秒 (6h) — 衰减快，时效性强
  - corroborationBoost: 证据强化因子 = 1 + 0.5 × corroborationScore / 100

调度策略：
  - 每小时执行一次（通过 Celery Beat 调度）
  - 只更新 scoredAt > now - 30天 的信号（避免更新过旧信号）
  - 批量处理，单次最多 N 条

依赖：
  - scoreEngine._calcEffectiveWeight: 复用现有衰减计算逻辑
  - SignalScore + Signal + Source 表联查
"""

import math
from datetime import datetime, timedelta, timezone
from typing import Optional, List, Dict, Any

from sqlalchemy import select, update, func, and_
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.db.models import Signal, SignalScore, Source
from src.core.scoreEngine import scoreEngine

import structlog

logger = structlog.get_logger(__name__)


# =============================================================================
# 默认参数
# =============================================================================
DEFAULT_LOOKBACK_DAYS = 30             # 只更新最近 N 天内评分的信号
DEFAULT_BATCH_LIMIT = 1000             # 单次处理上限
DEFAULT_CORROBORATION_BOOST_FACTOR = 0.5  # 证据强化因子系数


class DecayWorker:
    """
    信号衰减 Worker。

    定期重新计算信号的 effectiveWeight，反映信号随时间的衰减。
    """

    def __init__(
        self,
        *,
        lookbackDays: int = DEFAULT_LOOKBACK_DAYS,
        batchSize: int = DEFAULT_BATCH_LIMIT,
    ):
        """
        初始化衰减 Worker。

        Args:
            lookbackDays: 回溯天数（只更新最近 N 天评分的信号）
            batchSize: 单次处理上限
        """
        self.lookbackDays = lookbackDays
        self.batchSize = batchSize

        # 衰减时间常数（秒），从 scoreEngine 复用
        self.decayTau = scoreEngine.decayTau

        logger.info(
            "decay_worker_init",
            lookbackDays=lookbackDays,
            batchSize=batchSize,
            decayTau=self.decayTau,
        )

    # =========================================================================
    # 主入口
    # =========================================================================
    async def runDecay(
        self,
        db: AsyncSession,
        *,
        lookbackDays: Optional[int] = None,
        limit: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        衰减计算主入口。

        流程：
          1. 查询待衰减的信号评分（最近 N 天内评分的信号）
          2. 批量加载信号和信源信息
          3. 重新计算每条信号的 effectiveWeight
          4. 批量更新 SignalScore.effectiveWeight 和 decayedAt

        Args:
            db: 异步数据库会话
            lookbackDays: 回溯天数，None 时使用默认值
            limit: 单次处理上限，None 时使用默认值

        Returns:
            Dict[str, Any]: 衰减统计
        """
        startTime = datetime.now(timezone.utc)
        lookback = lookbackDays if lookbackDays is not None else self.lookbackDays
        batchLimit = limit if limit is not None else self.batchSize

        # 1. 查询待衰减的信号评分
        scoresWithSignals = await self._fetchScoresForDecay(
            db, lookbackDays=lookback, limit=batchLimit
        )

        if not scoresWithSignals:
            logger.info("decay_no_signals")
            return {
                "processed": 0,
                "updated": 0,
                "errors": 0,
                "avgEffectiveWeight": 0.0,
                "durationMs": 0,
            }

        logger.info(
            "decay_start",
            signalCount=len(scoresWithSignals),
            lookbackDays=lookback,
        )

        # 2. 批量更新 effectiveWeight
        updated = 0
        errors = 0
        totalEffectiveWeight = 0.0
        now = datetime.now(timezone.utc)

        for score, signal, source in scoresWithSignals:
            try:
                newEffectiveWeight = self._calcDecayedWeight(score, signal, source, now)

                # 批量更新（单条 UPDATE，避免构建过大 IN 查询）
                stmt = (
                    update(SignalScore)
                    .where(SignalScore.signalId == score.signalId)
                    .values(
                        effectiveWeight=newEffectiveWeight,
                        decayedAt=now,
                    )
                )
                await db.execute(stmt)

                updated += 1
                totalEffectiveWeight += newEffectiveWeight
            except Exception as e:
                errors += 1
                logger.error(
                    "decay_item_error",
                    signalId=score.signalId,
                    error=str(e),
                )

        await db.flush()

        avgEffectiveWeight = totalEffectiveWeight / updated if updated > 0 else 0.0
        durationMs = int((datetime.now(timezone.utc) - startTime).total_seconds() * 1000)

        logger.info(
            "decay_done",
            processed=len(scoresWithSignals),
            updated=updated,
            errors=errors,
            avgEffectiveWeight=round(avgEffectiveWeight, 2),
            durationMs=durationMs,
        )

        return {
            "processed": len(scoresWithSignals),
            "updated": updated,
            "errors": errors,
            "avgEffectiveWeight": round(avgEffectiveWeight, 4),
            "durationMs": durationMs,
        }

    # =========================================================================
    # 数据查询
    # =========================================================================
    async def _fetchScoresForDecay(
        self,
        db: AsyncSession,
        *,
        lookbackDays: int,
        limit: int,
    ) -> List[tuple]:
        """
        查询待衰减的信号评分（联查 Signal 和 Source）。

        Args:
            db: 异步数据库会话
            lookbackDays: 回溯天数
            limit: 返回上限

        Returns:
            List[tuple]: (SignalScore, Signal, Source) 元组列表
        """
        cutoff = datetime.now(timezone.utc) - timedelta(days=lookbackDays)

        stmt = (
            select(SignalScore, Signal, Source)
            .join(Signal, SignalScore.signalId == Signal.signalId)
            .join(Source, Signal.sourceId == Source.sourceId)
            .where(SignalScore.scoredAt >= cutoff)
            .order_by(SignalScore.scoredAt.desc())
            .limit(limit)
        )

        result = await db.execute(stmt)
        return list(result.all())

    # =========================================================================
    # 衰减计算
    # =========================================================================
    def _calcDecayedWeight(
        self,
        score: SignalScore,
        signal: Signal,
        source: Source,
        now: datetime,
    ) -> float:
        """
        计算衰减后的有效权重。

        公式：compositeScore × exp(-Δt / τ) × corroborationBoost / 100

        其中：
          - corroborationBoost = 1 + 0.5 × corroborationScore / 100
          - τ 按 source.tier 分层

        Args:
            score: 信号评分
            signal: 信号对象
            source: 信源对象
            now: 当前时间

        Returns:
            float: 衰减后的有效权重
        """
        # 获取信号时间戳
        timestamp = signal.timestamp
        if timestamp is None:
            return 0.0

        # 确保时间戳有时区信息
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)

        # 计算 Δt（秒）
        deltaSeconds = (now - timestamp).total_seconds()

        # 获取 tier 对应的衰减常数
        tier = source.tier if source else 2
        tau = self.decayTau.get(tier, self.decayTau[2])

        # 衰减因子
        decayFactor = math.exp(-deltaSeconds / tau)

        # 证据强化因子
        corroborationBoost = 1.0 + DEFAULT_CORROBORATION_BOOST_FACTOR * (score.corroborationScore or 0) / 100.0

        # 综合分（0-100）× 衰减因子 × 强化因子 / 100
        compositeScore = score.compositeScore or 0.0
        effectiveWeight = compositeScore * decayFactor * corroborationBoost / 100.0

        # 限制在合理范围
        return round(max(0.0, effectiveWeight), 4)

    # =========================================================================
    # 统计接口
    # =========================================================================
    async def getDecayStats(
        self,
        db: AsyncSession,
        *,
        lookbackDays: int = DEFAULT_LOOKBACK_DAYS,
    ) -> Dict[str, Any]:
        """
        获取衰减统计信息。

        Args:
            db: 异步数据库会话
            lookbackDays: 统计时间范围（天）

        Returns:
            Dict[str, Any]: 衰减统计
        """
        cutoff = datetime.now(timezone.utc) - timedelta(days=lookbackDays)

        # 总信号数
        totalCountResult = await db.execute(
            select(func.count()).select_from(SignalScore)
            .where(SignalScore.scoredAt >= cutoff)
        )
        totalCount = totalCountResult.scalar_one()

        # 已衰减信号数（decayedAt 不为空）
        decayedCountResult = await db.execute(
            select(func.count()).select_from(SignalScore)
            .where(
                and_(
                    SignalScore.scoredAt >= cutoff,
                    SignalScore.decayedAt.isnot(None),
                )
            )
        )
        decayedCount = decayedCountResult.scalar_one()

        # 平均 effectiveWeight
        avgResult = await db.execute(
            select(func.avg(SignalScore.effectiveWeight))
            .where(SignalScore.scoredAt >= cutoff)
        )
        avgEffectiveWeight = avgResult.scalar_one() or 0.0

        # 按 tier 统计
        tierStats = await self._getTierStats(db, cutoff)

        return {
            "lookbackDays": lookbackDays,
            "totalSignals": totalCount,
            "decayedSignals": decayedCount,
            "avgEffectiveWeight": round(float(avgEffectiveWeight), 4),
            "tierStats": tierStats,
        }

    async def _getTierStats(
        self,
        db: AsyncSession,
        cutoff: datetime,
    ) -> List[Dict[str, Any]]:
        """
        按 tier 统计衰减情况。

        Args:
            db: 异步数据库会话
            cutoff: 截止时间

        Returns:
            List[Dict[str, Any]]: 按 tier 分组的统计
        """
        stmt = (
            select(
                Source.tier,
                func.count().label("count"),
                func.avg(SignalScore.effectiveWeight).label("avgWeight"),
                func.avg(SignalScore.compositeScore).label("avgComposite"),
            )
            .select_from(SignalScore)
            .join(Signal, SignalScore.signalId == Signal.signalId)
            .join(Source, Signal.sourceId == Source.sourceId)
            .where(SignalScore.scoredAt >= cutoff)
            .group_by(Source.tier)
            .order_by(Source.tier)
        )

        result = await db.execute(stmt)

        tierStats = []
        for row in result:
            tierStats.append({
                "tier": row.tier,
                "count": row.count,
                "avgEffectiveWeight": round(float(row.avgWeight or 0), 4),
                "avgCompositeScore": round(float(row.avgComposite or 0), 4),
                "decayRatio": round(
                    float(row.avgWeight or 0) / float(row.avgComposite or 1), 4
                ),
            })

        return tierStats


# 全局衰减 Worker 单例
decayWorker = DecayWorker()
