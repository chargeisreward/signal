"""
S3 Service — 冲突检测模块（Conflict Detector）

职责：检测同一 metric 下方向/幅度/时点冲突的信号对，写入 SignalConflict 表。

冲突类型：
  - direction: 方向冲突（expansion vs contraction）
  - magnitude: 幅度冲突（同方向但幅度差异显著）
  - timing: 时点冲突（同方向但时点矛盾，如"已发生"vs"将发生"）

冲突严重度（severity, 0-1）：
  - direction: 1.0（最严重）
  - magnitude: 0.6
  - timing: 0.4

Loop Engineering 核心理念：
  - 不强制合并冲突信号
  - 保留竞争假设（Competing Hypotheses）
  - 通过后续证据积累动态解决冲突
"""

from datetime import datetime, timedelta, timezone
from typing import Optional, List, Dict, Any, Tuple
from collections import defaultdict

from sqlalchemy import select, func, and_, or_
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import Signal, SignalScore, SignalConflict, SignalEvent, SignalEventMap
from src.crud.conflict import conflictCrud

import structlog

logger = structlog.get_logger(__name__)


# =============================================================================
# 默认参数
# =============================================================================
DEFAULT_LOOKBACK_HOURS = 72          # 默认回溯时间（小时）
DEFAULT_BATCH_LIMIT = 500            # 单次检测信号上限
DEFAULT_TIME_WINDOW_HOURS = 168      # 同 metric 信号匹配时间窗口（7 天）

# 方向冲突矩阵
# expansion 与 contraction 视为冲突；neutral 与任何方向都不冲突
CONFLICTING_DIRECTIONS = {
    frozenset({"expansion", "contraction"}),
    frozenset({"increase", "decrease"}),
    frozenset({"growth", "decline"}),
    frozenset({"positive", "negative"}),
}

# 冲突类型对应的严重度
SEVERITY_BY_TYPE = {
    "direction": 1.0,
    "magnitude": 0.6,
    "timing": 0.4,
}

# 幅度冲突阈值（同方向但 magnitude 差异 >= 此值视为冲突）
MAGNITUDE_CONFLICT_RATIO = 2.0


class ConflictDetector:
    """
    冲突检测器。

    检测同一 metric 下的冲突信号对，写入 SignalConflict 表。
    支持增量检测（只处理新信号）和全量扫描两种模式。
    """

    def __init__(
        self,
        *,
        lookbackHours: int = DEFAULT_LOOKBACK_HOURS,
        timeWindowHours: int = DEFAULT_TIME_WINDOW_HOURS,
    ):
        """
        初始化冲突检测器。

        Args:
            lookbackHours: 回溯时间（小时），只检测最近 N 小时内的信号
            timeWindowHours: 同 metric 信号匹配时间窗口（小时）
        """
        self.lookbackHours = lookbackHours
        self.timeWindowHours = timeWindowHours
        self.timeWindowSeconds = timeWindowHours * 3600

        logger.info(
            "conflict_detector_init",
            lookbackHours=lookbackHours,
            timeWindowHours=timeWindowHours,
        )

    # =========================================================================
    # 主入口
    # =========================================================================
    async def detectConflicts(
        self,
        db: AsyncSession,
        *,
        sinceHours: Optional[int] = None,
        limit: int = DEFAULT_BATCH_LIMIT,
    ) -> Dict[str, Any]:
        """
        冲突检测主入口。

        流程：
          1. 查询最近 N 小时内的信号
          2. 按 metric 分组
          3. 组内两两比较，检测 direction/magnitude/timing 冲突
          4. 写入 SignalConflict 表（去重：已存在的冲突对不重复写入）

        Args:
            db: 异步数据库会话
            sinceHours: 回溯时间（小时），None 时使用默认值
            limit: 单次处理上限

        Returns:
            Dict[str, Any]: 检测统计
        """
        startTime = datetime.now(timezone.utc)
        lookback = sinceHours if sinceHours is not None else self.lookbackHours

        # 1. 查询待检测信号
        signals = await self._fetchRecentSignals(db, sinceHours=lookback, limit=limit)

        if not signals:
            logger.info("conflict_detection_no_signals")
            return {
                "processed": 0,
                "conflictsDetected": 0,
                "byType": {},
                "durationMs": 0,
            }

        logger.info("conflict_detection_start", signalCount=len(signals), sinceHours=lookback)

        # 2. 按 metric 分组
        metricGroups = self._groupByMetric(signals)

        # 3. 查询已存在的冲突对，避免重复
        existingPairs = await self._fetchExistingConflictPairs(db, signals)

        # 4. 组内两两检测
        conflictsDetected = 0
        byType: Dict[str, int] = defaultdict(int)

        for metric, groupSignals in metricGroups.items():
            if len(groupSignals) < 2:
                continue

            for i in range(len(groupSignals)):
                for j in range(i + 1, len(groupSignals)):
                    signalA = groupSignals[i]
                    signalB = groupSignals[j]

                    # 跳过已存在的冲突对
                    pairKey = frozenset({signalA.signalId, signalB.signalId})
                    if pairKey in existingPairs:
                        continue

                    conflict = self._detectPair(signalA, signalB)
                    if conflict is None:
                        continue

                    conflictType, severity = conflict

                    # 写入冲突记录
                    await conflictCrud.create(
                        db,
                        signalIdA=signalA.signalId,
                        signalIdB=signalB.signalId,
                        metric=metric,
                        conflictType=conflictType,
                        severity=severity,
                    )

                    conflictsDetected += 1
                    byType[conflictType] += 1
                    existingPairs.add(pairKey)

        durationMs = int((datetime.now(timezone.utc) - startTime).total_seconds() * 1000)

        logger.info(
            "conflict_detection_done",
            processed=len(signals),
            conflictsDetected=conflictsDetected,
            byType=dict(byType),
            durationMs=durationMs,
        )

        return {
            "processed": len(signals),
            "conflictsDetected": conflictsDetected,
            "byType": dict(byType),
            "durationMs": durationMs,
        }

    # =========================================================================
    # 事件级冲突检测
    # =========================================================================
    async def detectEventConflicts(
        self,
        db: AsyncSession,
        *,
        eventId: str,
    ) -> Dict[str, Any]:
        """
        检测指定事件内的信号冲突。

        用于事件状态机升级（emerging → contested）。

        Args:
            db: 异步数据库会话
            eventId: 事件 ID

        Returns:
            Dict[str, Any]: 检测统计
        """
        # 查询事件关联的信号
        stmt = (
            select(Signal)
            .join(SignalEventMap, SignalEventMap.signalId == Signal.signalId)
            .where(SignalEventMap.eventId == eventId)
        )
        result = await db.execute(stmt)
        signals = list(result.scalars().all())

        if len(signals) < 2:
            return {"eventId": eventId, "conflictsDetected": 0, "byType": {}}

        # 查询已存在的冲突对
        existingPairs = await self._fetchExistingConflictPairs(db, signals)

        conflictsDetected = 0
        byType: Dict[str, int] = defaultdict(int)

        for i in range(len(signals)):
            for j in range(i + 1, len(signals)):
                signalA = signals[i]
                signalB = signals[j]

                pairKey = frozenset({signalA.signalId, signalB.signalId})
                if pairKey in existingPairs:
                    continue

                conflict = self._detectPair(signalA, signalB)
                if conflict is None:
                    continue

                conflictType, severity = conflict
                await conflictCrud.create(
                    db,
                    signalIdA=signalA.signalId,
                    signalIdB=signalB.signalId,
                    metric=signalA.metric,
                    conflictType=conflictType,
                    severity=severity,
                )

                conflictsDetected += 1
                byType[conflictType] += 1
                existingPairs.add(pairKey)

        logger.info(
            "event_conflict_detection_done",
            eventId=eventId,
            signalCount=len(signals),
            conflictsDetected=conflictsDetected,
            byType=dict(byType),
        )

        return {
            "eventId": eventId,
            "signalCount": len(signals),
            "conflictsDetected": conflictsDetected,
            "byType": dict(byType),
        }

    # =========================================================================
    # 数据查询
    # =========================================================================
    async def _fetchRecentSignals(
        self,
        db: AsyncSession,
        *,
        sinceHours: int,
        limit: int,
    ) -> List[Signal]:
        """
        查询最近 N 小时内的信号。

        Args:
            db: 异步数据库会话
            sinceHours: 回溯时间（小时）
            limit: 返回上限

        Returns:
            List[Signal]: 信号列表
        """
        cutoff = datetime.now(timezone.utc) - timedelta(hours=sinceHours)

        stmt = (
            select(Signal)
            .where(Signal.extractedAt >= cutoff)
            .order_by(Signal.extractedAt.desc())
            .limit(limit)
        )

        result = await db.execute(stmt)
        return list(result.scalars().all())

    async def _fetchExistingConflictPairs(
        self,
        db: AsyncSession,
        signals: List[Signal],
    ) -> set:
        """
        查询已存在的冲突对，避免重复检测。

        Args:
            db: 异步数据库会话
            signals: 信号列表

        Returns:
            set: 已存在冲突对的 frozenset 集合
        """
        if not signals:
            return set()

        signalIds = [s.signalId for s in signals]

        stmt = (
            select(SignalConflict.signalIdA, SignalConflict.signalIdB)
            .where(
                or_(
                    SignalConflict.signalIdA.in_(signalIds),
                    SignalConflict.signalIdB.in_(signalIds),
                )
            )
        )
        result = await db.execute(stmt)

        existingPairs = set()
        for row in result:
            existingPairs.add(frozenset({row[0], row[1]}))

        return existingPairs

    # =========================================================================
    # 冲突检测算法
    # =========================================================================
    def _groupByMetric(self, signals: List[Signal]) -> Dict[str, List[Signal]]:
        """
        按 metric 分组。

        Args:
            signals: 信号列表

        Returns:
            Dict[str, List[Signal]]: 分组结果
        """
        groups: Dict[str, List[Signal]] = defaultdict(list)
        for signal in signals:
            groups[signal.metric].append(signal)
        return groups

    def _detectPair(
        self,
        signalA: Signal,
        signalB: Signal,
    ) -> Optional[Tuple[str, float]]:
        """
        检测两条信号是否存在冲突。

        优先级：direction > magnitude > timing
        返回第一个检测到的冲突类型。

        Args:
            signalA: 信号 A
            signalB: 信号 B

        Returns:
            Optional[Tuple[str, float]]: (冲突类型, 严重度)，无冲突返回 None
        """
        # 时间窗口检查：超过时间窗口的信号对不检测
        timeDelta = abs((signalA.timestamp - signalB.timestamp).total_seconds())
        if timeDelta > self.timeWindowSeconds:
            return None

        # 1. 方向冲突检测
        if self._isDirectionConflict(signalA.direction, signalB.direction):
            severity = self._calcDirectionSeverity(signalA, signalB)
            return "direction", severity

        # 2. 幅度冲突检测（同方向但幅度差异显著）
        if self._isMagnitudeConflict(signalA, signalB):
            severity = self._calcMagnitudeSeverity(signalA, signalB)
            return "magnitude", severity

        # 3. 时点冲突检测
        if self._isTimingConflict(signalA, signalB):
            severity = SEVERITY_BY_TYPE["timing"]
            return "timing", severity

        return None

    def _isDirectionConflict(self, directionA: str, directionB: str) -> bool:
        """
        判断两个方向是否冲突。

        规则：
          - 任一方向为 neutral/unclear：不视为冲突
          - 方向相同：不视为冲突
          - 方向在 CONFLICTING_DIRECTIONS 矩阵中：视为冲突

        Args:
            directionA: 方向 A
            directionB: 方向 B

        Returns:
            bool: True 表示方向冲突
        """
        if not directionA or not directionB:
            return False

        # neutral/unclear 不参与冲突
        nonConflictDirections = {"neutral", "unclear", "unknown", ""}
        if directionA in nonConflictDirections or directionB in nonConflictDirections:
            return False

        # 方向相同：不冲突
        if directionA == directionB:
            return False

        # 检查冲突矩阵
        pair = frozenset({directionA, directionB})
        return pair in CONFLICTING_DIRECTIONS

    def _isMagnitudeConflict(self, signalA: Signal, signalB: Signal) -> bool:
        """
        判断两条信号是否存在幅度冲突。

        规则：
          - 方向必须相同（不同方向由 direction 冲突处理）
          - 两条信号都有 magnitude/value 元数据
          - 幅度比值 >= MAGNITUDE_CONFLICT_RATIO

        Args:
            signalA: 信号 A
            signalB: 信号 B

        Returns:
            bool: True 表示幅度冲突
        """
        # 方向必须相同
        if signalA.direction != signalB.direction:
            return False

        # 提取 magnitude/value
        magA = self._extractMagnitude(signalA)
        magB = self._extractMagnitude(signalB)

        if magA is None or magB is None:
            return False

        # 避免除零
        if magA == 0 or magB == 0:
            return False

        ratio = max(magA, magB) / min(magA, magB)
        return ratio >= MAGNITUDE_CONFLICT_RATIO

    def _isTimingConflict(self, signalA: Signal, signalB: Signal) -> bool:
        """
        判断两条信号是否存在时点冲突。

        规则：
          - 方向相同
          - meta 中包含 timing 字段（如 "occurred" / "forecasted"）
          - 两条信号的 timing 字段矛盾

        Args:
            signalA: 信号 A
            signalB: 信号 B

        Returns:
            bool: True 表示时点冲突
        """
        # 方向必须相同
        if signalA.direction != signalB.direction:
            return False

        timingA = self._extractTiming(signalA)
        timingB = self._extractTiming(signalB)

        if timingA is None or timingB is None:
            return False

        # "occurred" 与 "forecasted" 视为时点冲突
        conflictingPairs = {
            frozenset({"occurred", "forecasted"}),
            frozenset({"past", "future"}),
            frozenset({"confirmed", "rumored"}),
        }

        pair = frozenset({timingA, timingB})
        return pair in conflictingPairs

    # =========================================================================
    # 严重度计算
    # =========================================================================
    def _calcDirectionSeverity(self, signalA: Signal, signalB: Signal) -> float:
        """
        计算方向冲突的严重度。

        公式：base_severity × (1 - avg_confidence)
        即信号置信度越低，冲突严重度越高（更不确定）。

        Args:
            signalA: 信号 A
            signalB: 信号 B

        Returns:
            float: 严重度 (0-1)
        """
        baseSeverity = SEVERITY_BY_TYPE["direction"]
        avgConfidence = ((signalA.confidence or 0.5) + (signalB.confidence or 0.5)) / 2
        severity = baseSeverity * (1.0 - avgConfidence * 0.3)  # 置信度折扣较小
        return round(max(0.0, min(1.0, severity)), 4)

    def _calcMagnitudeSeverity(self, signalA: Signal, signalB: Signal) -> float:
        """
        计算幅度冲突的严重度。

        公式：base_severity × min(1.0, log(ratio) / log(10))
        即幅度差异越大，严重度越高（上限 1.0）。

        Args:
            signalA: 信号 A
            signalB: 信号 B

        Returns:
            float: 严重度 (0-1)
        """
        import math

        baseSeverity = SEVERITY_BY_TYPE["magnitude"]
        magA = self._extractMagnitude(signalA)
        magB = self._extractMagnitude(signalB)

        if magA is None or magB is None or magA == 0 or magB == 0:
            return baseSeverity

        ratio = max(magA, magB) / min(magA, magB)
        severity = baseSeverity * min(1.0, math.log(ratio) / math.log(10))
        return round(max(0.0, min(1.0, severity)), 4)

    # =========================================================================
    # 元数据提取
    # =========================================================================
    def _extractMagnitude(self, signal: Signal) -> Optional[float]:
        """
        从信号元数据中提取幅度值。

        优先级：meta.magnitude > meta.value

        Args:
            signal: 信号对象

        Returns:
            Optional[float]: 幅度值，无则返回 None
        """
        meta = signal.meta or {}
        magnitude = meta.get("magnitude")
        if magnitude is not None:
            try:
                return float(magnitude)
            except (ValueError, TypeError):
                pass

        value = meta.get("value")
        if value is not None:
            try:
                return float(value)
            except (ValueError, TypeError):
                pass

        return None

    def _extractTiming(self, signal: Signal) -> Optional[str]:
        """
        从信号元数据中提取时点信息。

        Args:
            signal: 信号对象

        Returns:
            Optional[str]: 时点信息（occurred/forecasted/past/future 等）
        """
        meta = signal.meta or {}
        return meta.get("timing")


# 全局冲突检测器单例
conflictDetector = ConflictDetector()
