"""
S3 Service — 事件聚类引擎（Clustering Engine）

职责：将相似的 Signal 聚类为 SignalEvent，形成"产业事件"层级的认知。

聚类策略（两阶段）：
  阶段 1：按 (company, metric) + 时间窗口(7d) 初步分组
  阶段 2：组内使用 pgvector 余弦相似度（>= 0.85）二次聚类

事件特征计算：
  - dominantDirection: 组内信号方向投票（按 effectiveWeight 加权）
  - directionConsensus: 主导方向权重占比 (0-1)
  - eventScore: 组内信号 effectiveWeight 加权平均
  - firstSignalAt / lastSignalAt: 时间范围

幂等性：
  - 已聚类信号通过 SignalEventMap 检测，不重复聚类
  - 新信号可增量加入已有事件（若 embedding 相似度达标）
"""

from datetime import datetime, timedelta, timezone
from typing import Optional, List, Dict, Any, Tuple
from collections import defaultdict

from sqlalchemy import select, func, and_
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.db.models import Signal, SignalScore, SignalEvent, SignalEventMap, Source
from src.crud.event import eventCrud

import structlog

logger = structlog.get_logger(__name__)


# =============================================================================
# 默认参数
# =============================================================================
DEFAULT_TIME_WINDOW_DAYS = 7          # 时间窗口（天）
DEFAULT_SIMILARITY_THRESHOLD = 0.85   # embedding 相似度阈值
DEFAULT_SINCE_HOURS = 24              # 默认回溯时间（小时）
DEFAULT_BATCH_LIMIT = 500             # 单次聚类信号上限
MIN_SIGNALS_PER_EVENT = 2             # 形成事件所需最少信号数


class ClusteringEngine:
    """
    事件聚类引擎。

    将相似信号聚类为 SignalEvent，支持增量聚类（新信号加入已有事件）。
    """

    def __init__(
        self,
        *,
        timeWindowDays: int = DEFAULT_TIME_WINDOW_DAYS,
        similarityThreshold: float = DEFAULT_SIMILARITY_THRESHOLD,
    ):
        """
        初始化聚类引擎。

        Args:
            timeWindowDays: 时间窗口（天），同窗口内的信号才可能聚类
            similarityThreshold: embedding 余弦相似度阈值
        """
        self.timeWindowDays = timeWindowDays
        self.similarityThreshold = similarityThreshold
        self.timeWindowSeconds = timeWindowDays * 86400

        logger.info(
            "clustering_engine_init",
            timeWindowDays=timeWindowDays,
            similarityThreshold=similarityThreshold,
        )

    # =========================================================================
    # 主入口
    # =========================================================================
    async def clusterSignals(
        self,
        db: AsyncSession,
        *,
        sinceHours: int = DEFAULT_SINCE_HOURS,
        limit: int = DEFAULT_BATCH_LIMIT,
    ) -> Dict[str, Any]:
        """
        聚类入口：聚类最近 N 小时内的未聚类信号。

        流程：
          1. 查询待聚类信号（最近 sinceHours 小时，且未在 SignalEventMap 中）
          2. 按 (company, metric) 分组
          3. 组内基于 embedding 相似度二次聚类
          4. 为每个聚类创建/更新 SignalEvent
          5. 写入 SignalEventMap

        Args:
            db: 异步数据库会话
            sinceHours: 回溯时间（小时）
            limit: 单次处理上限

        Returns:
            Dict[str, Any]: 聚类统计
        """
        startTime = datetime.now(timezone.utc)

        # 1. 查询待聚类信号
        signals = await self._fetchUnclusteredSignals(db, sinceHours=sinceHours, limit=limit)

        if not signals:
            logger.info("clustering_no_signals")
            return {
                "processed": 0,
                "eventsCreated": 0,
                "eventsUpdated": 0,
                "signalsClustered": 0,
                "durationMs": 0,
            }

        logger.info("clustering_start", signalCount=len(signals), sinceHours=sinceHours)

        # 2. 按 (company, metric) 分组
        groups = self._groupByCompanyMetric(signals)

        eventsCreated = 0
        eventsUpdated = 0
        signalsClustered = 0

        # 3. 对每个分组进行 embedding 二次聚类
        for (company, metric), groupSignals in groups.items():
            clusters = await self._clusterByEmbedding(db, groupSignals)

            for cluster in clusters:
                if len(cluster) < MIN_SIGNALS_PER_EVENT:
                    # 单条信号不形成事件，跳过（保留为孤立信号）
                    continue

                # 4. 尝试匹配已有事件，否则创建新事件
                existingEvent = await self._findMatchingEvent(db, cluster)

                if existingEvent:
                    # 加入已有事件
                    added = await self._addSignalsToEvent(db, existingEvent, cluster)
                    if added > 0:
                        await self._updateEventAggregate(db, existingEvent)
                        eventsUpdated += 1
                        signalsClustered += added
                else:
                    # 创建新事件
                    newEvent = await self._createEventFromCluster(db, cluster)
                    if newEvent is not None:
                        eventsCreated += 1
                        signalsClustered += len(cluster)

        durationMs = int((datetime.now(timezone.utc) - startTime).total_seconds() * 1000)

        logger.info(
            "clustering_done",
            processed=len(signals),
            eventsCreated=eventsCreated,
            eventsUpdated=eventsUpdated,
            signalsClustered=signalsClustered,
            durationMs=durationMs,
        )

        return {
            "processed": len(signals),
            "eventsCreated": eventsCreated,
            "eventsUpdated": eventsUpdated,
            "signalsClustered": signalsClustered,
            "durationMs": durationMs,
        }

    # =========================================================================
    # 数据查询
    # =========================================================================
    async def _fetchUnclusteredSignals(
        self,
        db: AsyncSession,
        *,
        sinceHours: int,
        limit: int,
    ) -> List[Signal]:
        """
        查询未聚类的信号（不在 SignalEventMap 中的信号）。

        Args:
            db: 异步数据库会话
            sinceHours: 回溯时间（小时）
            limit: 返回上限

        Returns:
            List[Signal]: 待聚类信号列表
        """
        cutoff = datetime.now(timezone.utc) - timedelta(hours=sinceHours)

        # 子查询：已聚类的 signalId
        clusteredSubquery = select(SignalEventMap.signalId)

        stmt = (
            select(Signal)
            .where(
                and_(
                    Signal.extractedAt >= cutoff,
                    ~Signal.signalId.in_(clusteredSubquery),
                )
            )
            .order_by(Signal.extractedAt.desc())
            .limit(limit)
        )

        result = await db.execute(stmt)
        return list(result.scalars().all())

    async def _findMatchingEvent(
        self,
        db: AsyncSession,
        cluster: List[Signal],
    ) -> Optional[SignalEvent]:
        """
        查找聚类是否匹配已有事件。

        匹配规则：
          - 同 metric 的事件
          - 事件 lastSignalAt 在时间窗口内
          - 事件状态非 expired

        Args:
            db: 异步数据库会话
            cluster: 信号聚类

        Returns:
            Optional[SignalEvent]: 匹配的事件，无则返回 None
        """
        if not cluster:
            return None

        representative = cluster[0]
        cutoff = datetime.now(timezone.utc) - timedelta(days=self.timeWindowDays)

        stmt = (
            select(SignalEvent)
            .where(
                and_(
                    SignalEvent.metric == representative.metric,
                    SignalEvent.status != "expired",
                    SignalEvent.lastSignalAt >= cutoff,
                )
            )
            .order_by(SignalEvent.updatedAt.desc())
            .limit(1)
        )

        # 如果有公司信息，进一步过滤
        if representative.company:
            stmt = stmt.where(SignalEvent.title.ilike(f"%{representative.company}%"))

        result = await db.execute(stmt)
        return result.scalar_one_or_none()

    # =========================================================================
    # 聚类算法
    # =========================================================================
    def _groupByCompanyMetric(
        self,
        signals: List[Signal],
    ) -> Dict[Tuple[str, str], List[Signal]]:
        """
        按 (company, metric) 分组。

        company 为 None 时使用 "Unknown" 占位。

        Args:
            signals: 信号列表

        Returns:
            Dict[Tuple[company, metric], List[Signal]]: 分组结果
        """
        groups: Dict[Tuple[str, str], List[Signal]] = defaultdict(list)

        for signal in signals:
            company = signal.company or "Unknown"
            metric = signal.metric
            groups[(company, metric)].append(signal)

        return groups

    async def _clusterByEmbedding(
        self,
        db: AsyncSession,
        signals: List[Signal],
    ) -> List[List[Signal]]:
        """
        基于 embedding 相似度对组内信号进行二次聚类。

        使用贪心算法：
          1. 取第一条信号作为种子，建立新聚类
          2. 后续信号计算与已有聚类种子的相似度
          3. 若相似度 >= 阈值，加入该聚类
          4. 否则建立新聚类

        对于无 embedding 的信号，按时间窗口直接归入最近聚类。

        Args:
            db: 异步数据库会话
            signals: 同组信号列表

        Returns:
            List[List[Signal]]: 聚类结果
        """
        if not signals:
            return []

        # 按时间排序，便于时间窗口判断
        sortedSignals = sorted(signals, key=lambda s: s.timestamp)

        clusters: List[List[Signal]] = []
        clusterSeeds: List[Signal] = []  # 每个聚类的种子信号

        for signal in sortedSignals:
            assigned = False

            # 尝试加入已有聚类
            for i, seed in enumerate(clusterSeeds):
                # 时间窗口检查
                timeDelta = abs((signal.timestamp - seed.timestamp).total_seconds())
                if timeDelta > self.timeWindowSeconds:
                    continue

                # embedding 相似度检查
                similarity = self._calcSimilarity(signal, seed)
                if similarity >= self.similarityThreshold:
                    clusters[i].append(signal)
                    assigned = True
                    break

            # 未匹配任何聚类，建立新聚类
            if not assigned:
                clusters.append([signal])
                clusterSeeds.append(signal)

        return clusters

    def _calcSimilarity(self, signalA: Signal, signalB: Signal) -> float:
        """
        计算两条信号的 embedding 余弦相似度。

        若任一信号无 embedding，使用基于文本特征的降级相似度计算。

        Args:
            signalA: 信号 A
            signalB: 信号 B

        Returns:
            float: 相似度 (0-1)
        """
        embA = signalA.embedding
        embB = signalB.embedding

        if embA is None or embB is None:
            # 降级：基于 direction + signalType 的简单匹配
            return self._fallbackSimilarity(signalA, signalB)

        # 余弦相似度：1 - cosine_distance
        # pgvector 存储 embedding，但这里直接在 Python 中计算
        # 注意：embA/embB 可能是 list 或 numpy array
        try:
            import math
            dotProduct = sum(a * b for a, b in zip(embA, embB))
            normA = math.sqrt(sum(a * a for a in embA))
            normB = math.sqrt(sum(b * b for b in embB))

            if normA == 0 or normB == 0:
                return 0.0

            return dotProduct / (normA * normB)
        except Exception as e:
            logger.warning("similarity_calc_failed", error=str(e))
            return self._fallbackSimilarity(signalA, signalB)

    def _fallbackSimilarity(self, signalA: Signal, signalB: Signal) -> float:
        """
        降级相似度计算（无 embedding 时使用）。

        基于 direction + signalType + region 的简单匹配。

        Args:
            signalA: 信号 A
            signalB: 信号 B

        Returns:
            float: 相似度 (0-1)
        """
        score = 0.0
        if signalA.direction == signalB.direction:
            score += 0.4
        if signalA.signalType == signalB.signalType:
            score += 0.3
        if signalA.region and signalB.region and signalA.region == signalB.region:
            score += 0.2
        if signalA.company and signalB.company and signalA.company == signalB.company:
            score += 0.1
        return score

    # =========================================================================
    # 事件创建与更新
    # =========================================================================
    async def _createEventFromCluster(
        self,
        db: AsyncSession,
        cluster: List[Signal],
    ) -> Optional[SignalEvent]:
        """
        从信号聚类创建新事件。

        Args:
            db: 异步数据库会话
            cluster: 信号聚类

        Returns:
            Optional[SignalEvent]: 创建的事件，失败返回 None
        """
        if len(cluster) < MIN_SIGNALS_PER_EVENT:
            return None

        # 计算事件特征
        dominantDirection, consensus = self._calcDirectionConsensus(cluster)
        eventScore = await self._calcEventScore(db, cluster)
        title = self._buildEventTitle(cluster)
        summary = self._buildEventSummary(cluster)
        signalIds = [s.signalId for s in cluster]

        timestamps = [s.timestamp for s in cluster if s.timestamp]
        firstSignalAt = min(timestamps) if timestamps else None
        lastSignalAt = max(timestamps) if timestamps else None

        # 初始状态：emerging（若方向冲突严重则 contested）
        directionSet = {s.direction for s in cluster}
        hasConflict = len(directionSet) > 1 and "neutral" not in directionSet
        initialStatus = "contested" if hasConflict else "emerging"

        event = await eventCrud.create(
            db,
            title=title,
            metric=cluster[0].metric,
            summary=summary,
            dominantDirection=dominantDirection,
            directionConsensus=consensus,
            signalCount=len(cluster),
            signalIds=signalIds,
            eventScore=eventScore,
            status=initialStatus,
            firstSignalAt=firstSignalAt,
            lastSignalAt=lastSignalAt,
        )

        # 写入 SignalEventMap
        for signal in cluster:
            weight = await self._calcContributionWeight(db, signal)
            await eventCrud.addSignal(db, signal.signalId, event.eventId, contributionWeight=weight)

        logger.info(
            "event_created",
            eventId=event.eventId,
            title=title,
            signalCount=len(cluster),
            status=initialStatus,
            eventScore=eventScore,
        )

        return event

    async def _addSignalsToEvent(
        self,
        db: AsyncSession,
        event: SignalEvent,
        cluster: List[Signal],
    ) -> int:
        """
        将信号聚类加入已有事件（增量聚类）。

        跳过已关联的信号，避免重复。

        Args:
            db: 异步数据库会话
            event: 目标事件
            cluster: 待加入的信号聚类

        Returns:
            int: 实际新增的信号数
        """
        # 查询事件已关联的 signalId
        existingIds = set(event.signalIds or [])

        added = 0
        for signal in cluster:
            if signal.signalId in existingIds:
                continue

            weight = await self._calcContributionWeight(db, signal)
            await eventCrud.addSignal(db, signal.signalId, event.eventId, contributionWeight=weight)
            existingIds.add(signal.signalId)
            added += 1

        return added

    async def _updateEventAggregate(self, db: AsyncSession, event: SignalEvent) -> None:
        """
        重新计算事件的聚合特征（信号数、方向、分数、时间范围）。

        Args:
            db: 异步数据库会话
            event: 待更新的事件
        """
        # 查询事件关联的所有信号
        stmt = (
            select(Signal)
            .join(SignalEventMap, SignalEventMap.signalId == Signal.signalId)
            .where(SignalEventMap.eventId == event.eventId)
            .order_by(Signal.timestamp.asc())
        )
        result = await db.execute(stmt)
        signals = list(result.scalars().all())

        if not signals:
            return

        # 重新计算特征
        dominantDirection, consensus = self._calcDirectionConsensus(signals)
        eventScore = await self._calcEventScore(db, signals)
        signalIds = [s.signalId for s in signals]
        timestamps = [s.timestamp for s in signals if s.timestamp]
        firstSignalAt = min(timestamps) if timestamps else None
        lastSignalAt = max(timestamps) if timestamps else None

        # 判断状态是否需要升级为 contested
        directionSet = {s.direction for s in signals}
        hasConflict = len(directionSet) > 1 and "neutral" not in directionSet
        newStatus = event.status
        if hasConflict and event.status == "emerging":
            newStatus = "contested"

        # 更新事件
        from sqlalchemy import update
        stmt = (
            update(SignalEvent)
            .where(SignalEvent.eventId == event.eventId)
            .values(
                signalCount=len(signals),
                signalIds=signalIds,
                dominantDirection=dominantDirection,
                directionConsensus=consensus,
                eventScore=eventScore,
                firstSignalAt=firstSignalAt,
                lastSignalAt=lastSignalAt,
                status=newStatus,
            )
        )
        await db.execute(stmt)
        await db.flush()

        logger.info(
            "event_updated",
            eventId=event.eventId,
            signalCount=len(signals),
            status=newStatus,
            eventScore=eventScore,
        )

    # =========================================================================
    # 特征计算
    # =========================================================================
    def _calcDirectionConsensus(
        self,
        signals: List[Signal],
    ) -> Tuple[Optional[str], float]:
        """
        计算主导方向和共识度。

        使用信号 confidence 作为权重进行投票。
        consensus = max_direction_weight / total_weight

        Args:
            signals: 信号列表

        Returns:
            Tuple[Optional[str], float]: (主导方向, 共识度 0-1)
        """
        if not signals:
            return None, 0.0

        directionWeights: Dict[str, float] = defaultdict(float)
        totalWeight = 0.0

        for signal in signals:
            weight = signal.confidence or 0.5
            direction = signal.direction or "unclear"
            directionWeights[direction] += weight
            totalWeight += weight

        if totalWeight == 0:
            return None, 0.0

        # 找出权重最大的方向
        dominantDirection = max(directionWeights, key=directionWeights.get)
        consensus = directionWeights[dominantDirection] / totalWeight

        return dominantDirection, round(consensus, 4)

    async def _calcEventScore(
        self,
        db: AsyncSession,
        signals: List[Signal],
    ) -> float:
        """
        计算事件综合分。

        公式：组内信号 effectiveWeight 加权平均（权重为 confidence）

        Args:
            db: 异步数据库会话
            signals: 信号列表

        Returns:
            float: 事件综合分 (0-100)
        """
        if not signals:
            return 0.0

        # 查询信号评分
        signalIds = [s.signalId for s in signals]
        stmt = (
            select(SignalScore)
            .where(SignalScore.signalId.in_(signalIds))
        )
        result = await db.execute(stmt)
        scores = {s.signalId: s for s in result.scalars().all()}

        totalWeight = 0.0
        weightedSum = 0.0

        for signal in signals:
            score = scores.get(signal.signalId)
            if score is None:
                continue

            weight = signal.confidence or 0.5
            weightedSum += score.effectiveWeight * weight
            totalWeight += weight

        if totalWeight == 0:
            return 0.0

        return round(weightedSum / totalWeight, 2)

    async def _calcContributionWeight(
        self,
        db: AsyncSession,
        signal: Signal,
    ) -> float:
        """
        计算信号对事件的贡献权重。

        公式：signal.confidence × (effectiveWeight / 100)
        归一化到 0-1。

        Args:
            db: 异步数据库会话
            signal: 信号对象

        Returns:
            float: 贡献权重 (0-1)
        """
        confidence = signal.confidence or 0.5

        # 查询信号评分
        stmt = select(SignalScore).where(SignalScore.signalId == signal.signalId)
        result = await db.execute(stmt)
        score = result.scalar_one_or_none()

        if score is None:
            return round(confidence * 0.5, 4)  # 无评分时降级

        effectiveWeight = score.effectiveWeight or 0.0
        return round(confidence * (effectiveWeight / 100.0), 4)

    def _buildEventTitle(self, cluster: List[Signal]) -> str:
        """
        根据聚类信号构建事件标题。

        格式：[公司] 指标 - 主导方向
        如：[NVIDIA] HBM Supply Shortage - expansion

        Args:
            cluster: 信号聚类

        Returns:
            str: 事件标题
        """
        representative = cluster[0]
        company = representative.company or "Unknown"
        metric = representative.metric

        # 截断过长的 metric
        if len(metric) > 80:
            metric = metric[:77] + "..."

        return f"[{company}] {metric}"

    def _buildEventSummary(self, cluster: List[Signal]) -> str:
        """
        根据聚类信号构建事件摘要。

        包含信号数、时间范围、方向分布。

        Args:
            cluster: 信号聚类

        Returns:
            str: 事件摘要
        """
        directionCounts: Dict[str, int] = defaultdict(int)
        for signal in cluster:
            directionCounts[signal.direction or "unclear"] += 1

        timestamps = [s.timestamp for s in cluster if s.timestamp]
        if timestamps:
            timeRange = f"{min(timestamps).strftime('%Y-%m-%d')} ~ {max(timestamps).strftime('%Y-%m-%d')}"
        else:
            timeRange = "unknown"

        directionSummary = ", ".join(f"{d}: {c}" for d, c in sorted(directionCounts.items()))

        return (
            f"包含 {len(cluster)} 条信号。"
            f"时间范围: {timeRange}。"
            f"方向分布: {directionSummary}。"
        )


# 全局聚类引擎单例
clusteringEngine = ClusteringEngine()
