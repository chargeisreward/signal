"""
S3 Service — Competing Hypotheses 管理器

职责：当信号方向冲突时，保留竞争假设（不强制合并），动态调整各假设权重。

Loop Engineering 核心理念：
  - 同一事件可能存在多个互斥假设（如 "HBM 短缺加剧" vs "HBM 短缺缓解"）
  - 每个假设由一组同方向信号支撑
  - 假设权重 = Σ(支撑信号的 effectiveWeight) / Σ(所有信号 effectiveWeight)
  - 随着新证据积累，假设权重动态调整
  - 当某假设权重 >= 阈值（默认 0.7）且持续 N 个观测周期，可标记为 resolved

数据结构（存储在 SignalEvent.competingHypotheses JSONB 字段）：
  {
    "hypotheses": [
      {
        "id": "h1",
        "direction": "expansion",
        "statement": "HBM 供应短缺加剧",
        "weight": 0.65,
        "signalIds": ["sig1", "sig2", "sig3"],
        "evidenceCount": 3,
        "lastSupportedAt": "2025-01-15T08:00:00Z",
        "status": "active"
      },
      {
        "id": "h2",
        "direction": "contraction",
        "statement": "HBM 供应短缺缓解",
        "weight": 0.35,
        "signalIds": ["sig4"],
        "evidenceCount": 1,
        "lastSupportedAt": "2025-01-14T10:00:00Z",
        "status": "active"
      }
    ],
    "resolutionThreshold": 0.7,
    "updatedAt": "2025-01-15T08:00:00Z"
  }
"""

from datetime import datetime, timezone
from typing import Optional, List, Dict, Any
from collections import defaultdict

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import Signal, SignalScore, SignalEvent, SignalEventMap, SignalConflict
from src.crud.event import eventCrud

import structlog

logger = structlog.get_logger(__name__)


# =============================================================================
# 默认参数
# =============================================================================
DEFAULT_RESOLUTION_THRESHOLD = 0.7       # 假设解决阈值（权重 >= 0.7 视为主导假设）
DEFAULT_MIN_EVIDENCE_COUNT = 3           # 主导假设所需最少证据数
DEFAULT_HYPOTHESIS_EXPIRY_DAYS = 14      # 假设过期天数（无新证据支持）


class HypothesesManager:
    """
    竞争假设管理器。

    为存在冲突的事件维护竞争假设列表，动态调整权重。
    """

    def __init__(
        self,
        *,
        resolutionThreshold: float = DEFAULT_RESOLUTION_THRESHOLD,
        minEvidenceCount: int = DEFAULT_MIN_EVIDENCE_COUNT,
        hypothesisExpiryDays: int = DEFAULT_HYPOTHESIS_EXPIRY_DAYS,
    ):
        """
        初始化假设管理器。

        Args:
            resolutionThreshold: 假设解决阈值 (0-1)
            minEvidenceCount: 主导假设所需最少证据数
            hypothesisExpiryDays: 假设过期天数
        """
        self.resolutionThreshold = resolutionThreshold
        self.minEvidenceCount = minEvidenceCount
        self.hypothesisExpirySeconds = hypothesisExpiryDays * 86400

        logger.info(
            "hypotheses_manager_init",
            resolutionThreshold=resolutionThreshold,
            minEvidenceCount=minEvidenceCount,
            hypothesisExpiryDays=hypothesisExpiryDays,
        )

    # =========================================================================
    # 主入口
    # =========================================================================
    async def updateHypotheses(
        self,
        db: AsyncSession,
        *,
        eventId: str,
    ) -> Dict[str, Any]:
        """
        更新事件的竞争假设。

        流程：
          1. 查询事件关联的所有信号
          2. 按方向分组，每组形成一个假设
          3. 计算每个假设的权重（基于 effectiveWeight）
          4. 检测过期假设（无新证据支持）
          5. 判断是否达到解决阈值
          6. 更新 SignalEvent.competingHypotheses

        Args:
            db: 异步数据库会话
            eventId: 事件 ID

        Returns:
            Dict[str, Any]: 更新结果
        """
        # 查询事件
        event = await eventCrud.getById(db, eventId)
        if event is None:
            return {"eventId": eventId, "error": "event_not_found"}

        # 查询事件关联的信号
        signals = await self._fetchEventSignals(db, eventId)
        if not signals:
            return {"eventId": eventId, "hypothesesCount": 0, "resolved": False}

        # 查询信号评分
        scoresMap = await self._fetchSignalScores(db, signals)

        # 按方向分组
        directionGroups = self._groupByDirection(signals)

        # 构建假设列表
        hypotheses = self._buildHypotheses(directionGroups, scoresMap, event)

        # 检测过期假设
        self._markExpiredHypotheses(hypotheses)

        # 判断是否解决
        resolvedHypothesis = self._checkResolution(hypotheses)

        # 更新事件
        hypothesesData = {
            "hypotheses": hypotheses,
            "resolutionThreshold": self.resolutionThreshold,
            "updatedAt": datetime.now(timezone.utc).isoformat(),
        }

        # 如果有假设达到解决阈值，更新事件状态
        newStatus = event.status
        if resolvedHypothesis:
            newStatus = "resolved"
            hypothesesData["resolvedHypothesisId"] = resolvedHypothesis["id"]
        elif len(hypotheses) > 1:
            newStatus = "contested"
        elif len(hypotheses) == 1 and event.status == "contested":
            # 只剩一个假设，从 contested 回到 emerging
            newStatus = "emerging"

        # 写入数据库
        stmt = (
            update(SignalEvent)
            .where(SignalEvent.eventId == eventId)
            .values(
                competingHypotheses=hypothesesData,
                status=newStatus,
                directionConsensus=hypotheses[0]["weight"] if hypotheses else None,
                dominantDirection=hypotheses[0]["direction"] if hypotheses else None,
            )
        )
        await db.execute(stmt)
        await db.flush()

        logger.info(
            "hypotheses_updated",
            eventId=eventId,
            hypothesesCount=len(hypotheses),
            resolved=resolvedHypothesis is not None,
            status=newStatus,
        )

        return {
            "eventId": eventId,
            "hypothesesCount": len(hypotheses),
            "resolved": resolvedHypothesis is not None,
            "resolvedHypothesisId": resolvedHypothesis["id"] if resolvedHypothesis else None,
            "status": newStatus,
        }

    async def batchUpdateByStatus(
        self,
        db: AsyncSession,
        *,
        status: str = "contested",
        limit: int = 50,
    ) -> Dict[str, Any]:
        """
        批量更新指定状态的事件的竞争假设。

        Args:
            db: 异步数据库会话
            status: 事件状态（默认 contested）
            limit: 单次处理上限

        Returns:
            Dict[str, Any]: 批量更新统计
        """
        events = await eventCrud.getByStatus(db, status, limit=limit)

        updated = 0
        resolved = 0
        errors = 0

        for event in events:
            try:
                result = await self.updateHypotheses(db, eventId=event.eventId)
                updated += 1
                if result.get("resolved"):
                    resolved += 1
            except Exception as e:
                errors += 1
                logger.error(
                    "hypotheses_update_error",
                    eventId=event.eventId,
                    error=str(e),
                )

        logger.info(
            "hypotheses_batch_update_done",
            status=status,
            total=len(events),
            updated=updated,
            resolved=resolved,
            errors=errors,
        )

        return {
            "status": status,
            "total": len(events),
            "updated": updated,
            "resolved": resolved,
            "errors": errors,
        }

    # =========================================================================
    # 数据查询
    # =========================================================================
    async def _fetchEventSignals(
        self,
        db: AsyncSession,
        eventId: str,
    ) -> List[Signal]:
        """
        查询事件关联的所有信号。

        Args:
            db: 异步数据库会话
            eventId: 事件 ID

        Returns:
            List[Signal]: 信号列表
        """
        stmt = (
            select(Signal)
            .join(SignalEventMap, SignalEventMap.signalId == Signal.signalId)
            .where(SignalEventMap.eventId == eventId)
            .order_by(Signal.timestamp.asc())
        )
        result = await db.execute(stmt)
        return list(result.scalars().all())

    async def _fetchSignalScores(
        self,
        db: AsyncSession,
        signals: List[Signal],
    ) -> Dict[str, SignalScore]:
        """
        查询信号的评分信息。

        Args:
            db: 异步数据库会话
            signals: 信号列表

        Returns:
            Dict[str, SignalScore]: signalId → SignalScore 映射
        """
        if not signals:
            return {}

        signalIds = [s.signalId for s in signals]
        stmt = select(SignalScore).where(SignalScore.signalId.in_(signalIds))
        result = await db.execute(stmt)

        return {score.signalId: score for score in result.scalars().all()}

    # =========================================================================
    # 假设构建
    # =========================================================================
    def _groupByDirection(
        self,
        signals: List[Signal],
    ) -> Dict[str, List[Signal]]:
        """
        按方向分组信号。

        neutral/unclear 方向归为一组，但不参与假设竞争。

        Args:
            signals: 信号列表

        Returns:
            Dict[str, List[Signal]]: direction → signals 映射
        """
        groups: Dict[str, List[Signal]] = defaultdict(list)
        for signal in signals:
            direction = signal.direction or "unclear"
            groups[direction].append(signal)
        return groups

    def _buildHypotheses(
        self,
        directionGroups: Dict[str, List[Signal]],
        scoresMap: Dict[str, SignalScore],
        event: SignalEvent,
    ) -> List[Dict[str, Any]]:
        """
        根据方向分组构建假设列表。

        每个方向对应一个假设，假设权重 = 该方向信号 effectiveWeight 之和 / 所有信号 effectiveWeight 之和。

        Args:
            directionGroups: 方向分组
            scoresMap: 信号评分映射
            event: 事件对象

        Returns:
            List[Dict[str, Any]]: 假设列表
        """
        # 计算每个方向的总 effectiveWeight
        directionWeights: Dict[str, float] = {}
        directionSignals: Dict[str, List[str]] = {}
        directionLastSeen: Dict[str, datetime] = {}

        totalWeight = 0.0

        for direction, signals in directionGroups.items():
            weightSum = 0.0
            signalIds = []
            lastSeen = None

            for signal in signals:
                score = scoresMap.get(signal.signalId)
                effectiveWeight = score.effectiveWeight if score else (signal.confidence or 0.5) * 50
                weightSum += effectiveWeight
                signalIds.append(signal.signalId)

                if signal.timestamp:
                    if lastSeen is None or signal.timestamp > lastSeen:
                        lastSeen = signal.timestamp

            directionWeights[direction] = weightSum
            directionSignals[direction] = signalIds
            directionLastSeen[direction] = lastSeen
            totalWeight += weightSum

        # 构建假设列表
        hypotheses: List[Dict[str, Any]] = []

        # 加载已有假设（保留 id 和 statement）
        existingHypotheses = {}
        if event.competingHypotheses:
            for h in event.competingHypotheses.get("hypotheses", []):
                existingHypotheses[h.get("direction")] = h

        for direction, weight in directionWeights.items():
            weightRatio = weight / totalWeight if totalWeight > 0 else 0.0
            signals = directionGroups[direction]

            # 生成假设陈述
            existing = existingHypotheses.get(direction, {})
            statement = existing.get("statement", self._buildStatement(direction, event))
            hypothesisId = existing.get("id", f"h{len(hypotheses) + 1}")

            hypothesis = {
                "id": hypothesisId,
                "direction": direction,
                "statement": statement,
                "weight": round(weightRatio, 4),
                "signalIds": directionSignals[direction],
                "evidenceCount": len(signals),
                "lastSupportedAt": directionLastSeen[direction].isoformat() if directionLastSeen[direction] else None,
                "status": "active",
            }
            hypotheses.append(hypothesis)

        # 按权重降序排序
        hypotheses.sort(key=lambda h: h["weight"], reverse=True)

        return hypotheses

    def _buildStatement(self, direction: str, event: SignalEvent) -> str:
        """
        根据方向和事件构建假设陈述。

        Args:
            direction: 方向
            event: 事件对象

        Returns:
            str: 假设陈述
        """
        directionText = {
            "expansion": "加剧/扩张",
            "contraction": "缓解/收缩",
            "increase": "上升",
            "decrease": "下降",
            "growth": "增长",
            "decline": "下滑",
            "positive": "正向发展",
            "negative": "负向发展",
            "neutral": "维持稳定",
            "unclear": "方向不明",
        }

        action = directionText.get(direction, direction)
        return f"{event.title} - {action}"

    # =========================================================================
    # 假设状态管理
    # =========================================================================
    def _markExpiredHypotheses(self, hypotheses: List[Dict[str, Any]]) -> None:
        """
        标记过期的假设（无新证据支持超过 expiryDays）。

        Args:
            hypotheses: 假设列表（原地修改）
        """
        now = datetime.now(timezone.utc)

        for hypothesis in hypotheses:
            lastSupportedAt = hypothesis.get("lastSupportedAt")
            if lastSupportedAt is None:
                continue

            try:
                lastTime = datetime.fromisoformat(lastSupportedAt.replace("Z", "+00:00"))
                deltaSeconds = (now - lastTime).total_seconds()

                if deltaSeconds > self.hypothesisExpirySeconds:
                    hypothesis["status"] = "expired"
            except (ValueError, TypeError):
                continue

    def _checkResolution(
        self,
        hypotheses: List[Dict[str, Any]],
    ) -> Optional[Dict[str, Any]]:
        """
        检查是否有假设达到解决阈值。

        解决条件：
          - 假设权重 >= resolutionThreshold
          - 假设证据数 >= minEvidenceCount
          - 假设状态为 active

        Args:
            hypotheses: 假设列表

        Returns:
            Optional[Dict[str, Any]]: 达到解决阈值的假设，无则返回 None
        """
        if not hypotheses:
            return None

        # 只考虑 active 状态的假设
        activeHypotheses = [h for h in hypotheses if h.get("status") == "active"]
        if not activeHypotheses:
            return None

        # 取权重最高的假设
        top = activeHypotheses[0]

        if (
            top["weight"] >= self.resolutionThreshold
            and top["evidenceCount"] >= self.minEvidenceCount
        ):
            return top

        return None

    # =========================================================================
    # 查询接口
    # =========================================================================
    def getHypotheses(self, event: SignalEvent) -> List[Dict[str, Any]]:
        """
        从事件对象中获取假设列表。

        Args:
            event: 事件对象

        Returns:
            List[Dict[str, Any]]: 假设列表
        """
        if not event.competingHypotheses:
            return []

        return event.competingHypotheses.get("hypotheses", [])

    def getDominantHypothesis(self, event: SignalEvent) -> Optional[Dict[str, Any]]:
        """
        获取事件的主导假设（权重最高的 active 假设）。

        Args:
            event: 事件对象

        Returns:
            Optional[Dict[str, Any]]: 主导假设，无则返回 None
        """
        hypotheses = self.getHypotheses(event)
        activeHypotheses = [h for h in hypotheses if h.get("status") == "active"]

        if not activeHypotheses:
            return None

        return max(activeHypotheses, key=lambda h: h.get("weight", 0))


# 全局假设管理器单例
hypothesesManager = HypothesesManager()
