"""
S3 Service — Score Engine（评分引擎）

职责：对每条 Signal 计算 0-100 综合分 + 6 维子分。

6 维评分模型：
  | 维度                   | 权重 | 计算方式                                    |
  |------------------------|------|---------------------------------------------|
  | Authority（权威性）    | 25%  | source.authorityScore × reliabilityScore    |
  | Freshness（时效性）    | 20%  | exp(-Δt / τ)，τ 按 tier 分层                |
  | Specificity（具体性）  | 15%  | LLM 评估：是否含具体数字/日期/公司          |
  | Corroboration（佐证度）| 20%  | 同指标多源佐证数 × 佐证源平均权威性         |
  | Conflict（冲突度）     | 10%  | 1 - max(conflictingSignalScores) / 100      |
  | ExtractionConfidence   | 10%  | LLM 自评 confidence                         |

综合分公式：
  compositeScore = Σ(weight_i × score_i × 100)

有效权重（随时间衰减）：
  effectiveWeight = compositeScore × exp(-Δt / τ)
"""

import math
from datetime import datetime, timezone
from typing import Optional, Dict, Any, List
from dataclasses import dataclass

from sqlalchemy import select, func, and_
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.db.models import Signal, Source, SignalScore, SignalConflict
from src.crud.signal import signalCrud

import structlog

logger = structlog.get_logger(__name__)


# =============================================================================
# 评分结果数据类
# =============================================================================
@dataclass
class ScoreResult:
    """
    评分结果数据类。

    包含 6 维子分、综合分、有效权重。
    """

    authorityScore: float       # 权威性 (0-100)
    freshnessScore: float       # 时效性 (0-100)
    specificityScore: float     # 具体性 (0-100)
    corroborationScore: float   # 佐证度 (0-100)
    conflictScore: float        # 冲突度 (0-100, 越高表示冲突越小)
    extractionScore: float      # 提取置信度 (0-100)
    compositeScore: float       # 综合分 (0-100)
    effectiveWeight: float      # 有效权重（衰减后）
    decayedAt: Optional[datetime] = None  # 衰减计算时间


# =============================================================================
# 评分引擎
# =============================================================================
class ScoreEngine:
    """
    评分引擎。

    对每条 Signal 计算 6 维评分和综合分。
    评分维度和权重可通过配置调整。
    """

    def __init__(self):
        """初始化评分引擎，从配置读取权重和衰减参数。"""
        # 评分权重
        self.weightAuthority = settings.scoreWeightAuthority       # 0.25
        self.weightFreshness = settings.scoreWeightFreshness       # 0.20
        self.weightSpecificity = settings.scoreWeightSpecificity   # 0.15
        self.weightCorroboration = settings.scoreWeightCorroboration  # 0.20
        self.weightConflict = settings.scoreWeightConflict         # 0.10
        self.weightExtraction = settings.scoreWeightExtraction     # 0.10

        # 衰减时间常数（秒）
        self.decayTau = {
            1: settings.signalDecayTauTier1,  # 43200 (12h)
            2: settings.signalDecayTauTier2,  # 86400 (24h)
            3: settings.signalDecayTauTier3,  # 21600 (6h)
        }

    async def scoreSignal(
        self,
        db: AsyncSession,
        signal: Signal,
        *,
        source: Optional[Source] = None,
    ) -> ScoreResult:
        """
        对单条信号计算评分。

        Args:
            db: 异步数据库会话
            signal: 待评分的信号
            source: 信号来源（可选，若不提供则从 DB 查询）

        Returns:
            ScoreResult: 评分结果
        """
        # 获取信源信息
        if source is None:
            from src.crud.source import sourceCrud
            source = await sourceCrud.getById(db, signal.sourceId)

        tier = source.tier if source else 2

        # 1. Authority（权威性）
        authorityScore = self._calcAuthorityScore(source)

        # 2. Freshness（时效性）
        freshnessScore = self._calcFreshnessScore(signal.timestamp, tier)

        # 3. Specificity（具体性）
        specificityScore = self._calcSpecificityScore(signal)

        # 4. Corroboration（佐证度）
        corroborationScore = await self._calcCorroborationScore(db, signal)

        # 5. Conflict（冲突度）
        conflictScore = await self._calcConflictScore(db, signal)

        # 6. ExtractionConfidence（提取置信度）
        extractionScore = self._calcExtractionScore(signal)

        # 综合分
        compositeScore = (
            self.weightAuthority * authorityScore
            + self.weightFreshness * freshnessScore
            + self.weightSpecificity * specificityScore
            + self.weightCorroboration * corroborationScore
            + self.weightConflict * conflictScore
            + self.weightExtraction * extractionScore
        )

        # 有效权重（衰减后）
        effectiveWeight = self._calcEffectiveWeight(compositeScore, signal.timestamp, tier)

        logger.info(
            "signal_scored",
            signalId=signal.signalId,
            authority=authorityScore,
            freshness=freshnessScore,
            specificity=specificityScore,
            corroboration=corroborationScore,
            conflict=conflictScore,
            extraction=extractionScore,
            composite=compositeScore,
            effective=effectiveWeight,
        )

        return ScoreResult(
            authorityScore=authorityScore,
            freshnessScore=freshnessScore,
            specificityScore=specificityScore,
            corroborationScore=corroborationScore,
            conflictScore=conflictScore,
            extractionScore=extractionScore,
            compositeScore=compositeScore,
            effectiveWeight=effectiveWeight,
            decayedAt=datetime.now(timezone.utc),
        )

    async def scoreAndSave(
        self,
        db: AsyncSession,
        signal: Signal,
        *,
        source: Optional[Source] = None,
    ) -> ScoreResult:
        """
        对信号评分并写入数据库。

        Args:
            db: 异步数据库会话
            signal: 待评分的信号
            source: 信号来源

        Returns:
            ScoreResult: 评分结果
        """
        result = await self.scoreSignal(db, signal, source=source)

        # 写入 signal_scores 表（upsert）
        from sqlalchemy.dialects.postgresql import insert as pg_insert
        stmt = (
            pg_insert(SignalScore)
            .values(
                signalId=signal.signalId,
                authorityScore=result.authorityScore,
                freshnessScore=result.freshnessScore,
                specificityScore=result.specificityScore,
                corroborationScore=result.corroborationScore,
                conflictScore=result.conflictScore,
                extractionScore=result.extractionScore,
                compositeScore=result.compositeScore,
                effectiveWeight=result.effectiveWeight,
                decayedAt=result.decayedAt,
            )
            .on_conflict_do_update(
                index_elements=["signalId"],
                set_={
                    "authorityScore": result.authorityScore,
                    "freshnessScore": result.freshnessScore,
                    "specificityScore": result.specificityScore,
                    "corroborationScore": result.corroborationScore,
                    "conflictScore": result.conflictScore,
                    "extractionScore": result.extractionScore,
                    "compositeScore": result.compositeScore,
                    "effectiveWeight": result.effectiveWeight,
                    "decayedAt": result.decayedAt,
                },
            )
        )
        await db.execute(stmt)
        await db.flush()

        logger.info(
            "score_saved",
            signalId=signal.signalId,
            compositeScore=result.compositeScore,
        )

        return result

    async def batchScore(
        self,
        db: AsyncSession,
        *,
        sourceId: Optional[str] = None,
        limit: int = 100,
    ) -> Dict[str, Any]:
        """
        批量评分：获取未评分的信号，逐个评分并写入数据库。

        Args:
            db: 异步数据库会话
            sourceId: 指定信源（可选）
            limit: 单次处理上限

        Returns:
            Dict: 批量评分结果统计
        """
        # 查找未评分的信号（signals 表中存在但 signal_scores 表中不存在）
        from src.db.models import SignalScore as SS
        subquery = select(SS.signalId)
        stmt = (
            select(Signal)
            .where(~Signal.signalId.in_(subquery))
            .order_by(Signal.extractedAt.desc())
            .limit(limit)
        )
        if sourceId is not None:
            stmt = stmt.where(Signal.sourceId == sourceId)

        result = await db.execute(stmt)
        signals = list(result.scalars().all())

        logger.info(
            "batch_score_start",
            signalCount=len(signals),
            sourceId=sourceId,
        )

        # 批量加载信源（避免逐条查询）
        sourceIds = list({s.sourceId for s in signals})
        sourcesMap: Dict[str, Source] = {}
        if sourceIds:
            from src.db.models import Source as SrcModel
            srcStmt = select(SrcModel).where(SrcModel.sourceId.in_(sourceIds))
            srcResult = await db.execute(srcStmt)
            for src in srcResult.scalars().all():
                sourcesMap[src.sourceId] = src

        scored = 0
        errors = 0
        totalComposite = 0.0

        for signal in signals:
            try:
                source = sourcesMap.get(signal.sourceId)
                result = await self.scoreAndSave(db, signal, source=source)
                scored += 1
                totalComposite += result.compositeScore
            except Exception as e:
                errors += 1
                logger.error(
                    "batch_score_item_error",
                    signalId=signal.signalId,
                    error=str(e),
                )

        avgScore = totalComposite / scored if scored > 0 else 0

        logger.info(
            "batch_score_done",
            scored=scored,
            errors=errors,
            avgScore=avgScore,
        )

        return {
            "processed": len(signals),
            "scored": scored,
            "errors": errors,
            "avgCompositeScore": round(avgScore, 2),
        }

    # =========================================================================
    # 6 维评分计算方法
    # =========================================================================
    def _calcAuthorityScore(self, source: Optional[Source]) -> float:
        """
        计算权威性评分（0-100）。

        公式：source.authorityScore × source.reliabilityScore × 100

        Args:
            source: 信源对象

        Returns:
            float: 权威性评分 (0-100)
        """
        if source is None:
            return 50.0  # 默认中等

        authority = source.authorityScore or 0.7
        reliability = source.reliabilityScore or 0.7
        return authority * reliability * 100

    def _calcFreshnessScore(self, timestamp: datetime, tier: int) -> float:
        """
        计算时效性评分（0-100）。

        公式：exp(-Δt / τ) × 100
        其中 Δt 是信号时间到现在的秒数，τ 是按 tier 分层的衰减常数。

        Args:
            timestamp: 信号发生时间
            tier: 信源层级

        Returns:
            float: 时效性评分 (0-100)
        """
        if timestamp is None:
            return 0.0

        # 确保 timestamp 有时区信息
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)

        now = datetime.now(timezone.utc)
        deltaSeconds = (now - timestamp).total_seconds()

        # 获取 tier 对应的衰减常数
        tau = self.decayTau.get(tier, self.decayTau[2])

        # exp(-Δt / τ) × 100
        score = math.exp(-deltaSeconds / tau) * 100

        # 限制在 0-100
        return max(0.0, min(100.0, score))

    def _calcSpecificityScore(self, signal: Signal) -> float:
        """
        计算具体性评分（0-100）。

        基于 LLM 提取的信号内容评估具体性：
        - 有具体公司名：+30
        - 有具体指标值（value 字段）：+25
        - 有区域信息：+15
        - 有 magnitude：+15
        - 有 entities 列表：+15

        Args:
            signal: 信号对象

        Returns:
            float: 具体性评分 (0-100)
        """
        score = 0.0

        # 有具体公司名（非 Unknown）
        if signal.company and signal.company.lower() not in ("unknown", ""):
            score += 30

        # 从 meta 中检查其他字段
        meta = signal.meta or {}

        # 有具体值
        if meta.get("value"):
            score += 25

        # 有区域信息
        if signal.region:
            score += 15

        # 有 magnitude
        if meta.get("magnitude"):
            score += 15

        # 有 entities 列表
        entities = meta.get("entities", [])
        if entities and len(entities) > 0:
            score += 15

        return min(100.0, score)

    async def _calcCorroborationScore(
        self,
        db: AsyncSession,
        signal: Signal,
    ) -> float:
        """
        计算佐证度评分（0-100）。

        公式：min(100, 佐证源数 × 25 + 佐证源平均权威性 × 50)

        查找同 metric、不同 sourceId 的其他信号作为佐证。

        Args:
            db: 异步数据库会话
            signal: 信号对象

        Returns:
            float: 佐证度评分 (0-100)
        """
        # 查找同 metric 的其他信号（不同信源）
        stmt = (
            select(Signal, Source)
            .join(Source, Signal.sourceId == Source.sourceId)
            .where(
                and_(
                    Signal.metric == signal.metric,
                    Signal.signalId != signal.signalId,
                )
            )
            .limit(10)
        )
        result = await db.execute(stmt)
        rows = result.all()

        if not rows:
            return 0.0

        # 佐证源数 × 25
        corroborCount = len(rows)
        countScore = min(100, corroborCount * 25)

        # 佐证源平均权威性 × 50
        avgAuthority = sum(
            (r[1].authorityScore or 0.7) * (r[1].reliabilityScore or 0.7)
            for r in rows
        ) / len(rows)
        authorityScore = avgAuthority * 50

        # 取较小值，避免过度加权
        return min(100.0, countScore * 0.5 + authorityScore)

    async def _calcConflictScore(
        self,
        db: AsyncSession,
        signal: Signal,
    ) -> float:
        """
        计算冲突度评分（0-100，越高表示冲突越小）。

        公式：
          - 无冲突：100
          - 有冲突：100 - conflictSeverity × 50

        查找 signal_conflicts 表中涉及该信号的未解决冲突。

        Args:
            db: 异步数据库会话
            signal: 信号对象

        Returns:
            float: 冲突度评分 (0-100)
        """
        from sqlalchemy import or_

        # 查找涉及该信号的未解决冲突
        stmt = (
            select(SignalConflict)
            .where(
                and_(
                    or_(
                        SignalConflict.signalIdA == signal.signalId,
                        SignalConflict.signalIdB == signal.signalId,
                    ),
                    SignalConflict.resolved == False,
                )
            )
        )
        result = await db.execute(stmt)
        conflicts = list(result.scalars().all())

        if not conflicts:
            return 100.0  # 无冲突，满分

        # 取最严重的冲突
        maxSeverity = max(
            (c.severity or 0.5 for c in conflicts),
            default=0.5,
        )

        # 100 - severity × 50（severity 0.5 → 75, severity 1.0 → 50）
        return max(0.0, 100.0 - maxSeverity * 50)

    def _calcExtractionScore(self, signal: Signal) -> float:
        """
        计算提取置信度评分（0-100）。

        直接使用 LLM 自评的 confidence × 100。

        Args:
            signal: 信号对象

        Returns:
            float: 提取置信度评分 (0-100)
        """
        confidence = signal.confidence or 0.5
        return confidence * 100

    def _calcEffectiveWeight(
        self,
        compositeScore: float,
        timestamp: datetime,
        tier: int,
    ) -> float:
        """
        计算有效权重（随时间衰减）。

        公式：compositeScore × exp(-Δt / τ)

        Args:
            compositeScore: 综合分
            timestamp: 信号时间
            tier: 信源层级

        Returns:
            float: 有效权重
        """
        if timestamp is None:
            return 0.0

        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)

        now = datetime.now(timezone.utc)
        deltaSeconds = (now - timestamp).total_seconds()

        tau = self.decayTau.get(tier, self.decayTau[2])
        decayFactor = math.exp(-deltaSeconds / tau)

        return compositeScore * decayFactor


# 全局评分引擎单例
scoreEngine = ScoreEngine()
