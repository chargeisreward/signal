"""
S3 Service — 事件状态机（Event State Machine）

职责：管理 SignalEvent 的状态流转，触发状态变更时的副作用（如 Webhook 推送）。

状态流转图：
  emerging → contested → resolved
  emerging → resolved（直接解决，无冲突）
  contested → emerging（冲突消除，回退）
  any → expired（过期，无新证据）

状态定义：
  - emerging: 新事件，信号数少，方向一致
  - contested: 存在方向冲突，多假设竞争
  - resolved: 主导假设达到解决阈值，证据充分
  - expired: 长时间无新证据，事件过期

状态转换条件：
  emerging → contested:
    - 检测到方向冲突（conflictDetector 检测到 direction 类型冲突）
    - 或方向共识度 < 0.6

  contested → resolved:
    - 主导假设权重 >= 0.7
    - 主导假设证据数 >= 3
    - 持续 N 个观测周期（默认 2）

  contested → emerging:
    - 冲突已解决（所有 conflict 标记为 resolved）
    - 或方向共识度 >= 0.8

  any → expired:
    - lastSignalAt 距今 > expiryDays（默认 30 天）
    - 且 status 不是 resolved

副作用：
  - 状态变更时触发 webhookSender 推送通知
  - resolved 状态写入 competingHypotheses.resolvedHypothesisId
"""

from datetime import datetime, timedelta, timezone
from typing import Optional, List, Dict, Any, Callable
from enum import Enum

from sqlalchemy import select, update, func, and_, or_
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import Signal, SignalScore, SignalEvent, SignalEventMap, SignalConflict
from src.crud.event import eventCrud
from src.crud.conflict import conflictCrud
from src.core.hypothesesManager import hypothesesManager

import structlog

logger = structlog.get_logger(__name__)


# =============================================================================
# 状态枚举与转换规则
# =============================================================================
class EventStatus(str, Enum):
    """事件状态枚举。"""

    EMERGING = "emerging"
    CONTESTED = "contested"
    RESOLVED = "resolved"
    EXPIRED = "expired"


# 合法的状态转换路径
VALID_TRANSITIONS = {
    EventStatus.EMERGING: {EventStatus.CONTESTED, EventStatus.RESOLVED, EventStatus.EXPIRED},
    EventStatus.CONTESTED: {EventStatus.RESOLVED, EventStatus.EMERGING, EventStatus.EXPIRED},
    EventStatus.RESOLVED: {EventStatus.EXPIRED},  # resolved 是终态，只能过期
    EventStatus.EXPIRED: set(),  # expired 是终态
}


# =============================================================================
# 默认参数
# =============================================================================
DEFAULT_CONSENSUS_THRESHOLD = 0.6     # 共识度阈值，低于此值视为冲突
DEFAULT_RESOLUTION_CONSENSUS = 0.8    # 解决共识度阈值
DEFAULT_EXPIRY_DAYS = 30              # 事件过期天数
DEFAULT_MIN_SIGNALS_FOR_CONTESTED = 3 # 进入 contested 状态所需最少信号数
DEFAULT_OBSERVATION_PERIODS = 2       # 解决所需持续观测周期


class EventStateMachine:
    """
    事件状态机。

    管理事件状态流转，触发状态变更副作用。
    """

    def __init__(
        self,
        *,
        consensusThreshold: float = DEFAULT_CONSENSUS_THRESHOLD,
        resolutionConsensus: float = DEFAULT_RESOLUTION_CONSENSUS,
        expiryDays: int = DEFAULT_EXPIRY_DAYS,
        minSignalsForContested: int = DEFAULT_MIN_SIGNALS_FOR_CONTESTED,
    ):
        """
        初始化事件状态机。

        Args:
            consensusThreshold: 共识度阈值（低于此值进入 contested）
            resolutionConsensus: 解决共识度阈值
            expiryDays: 事件过期天数
            minSignalsForContested: 进入 contested 所需最少信号数
        """
        self.consensusThreshold = consensusThreshold
        self.resolutionConsensus = resolutionConsensus
        self.expiryDays = expiryDays
        self.minSignalsForContested = minSignalsForContested

        # 状态变更回调列表（用于注册 webhook 等副作用）
        self._transitionCallbacks: List[Callable] = []

        logger.info(
            "event_state_machine_init",
            consensusThreshold=consensusThreshold,
            expiryDays=expiryDays,
        )

    # =========================================================================
    # 回调注册
    # =========================================================================
    def onTransition(self, callback: Callable) -> None:
        """
        注册状态变更回调函数。

        回调签名：async def callback(eventId, oldStatus, newStatus, context: Dict)

        Args:
            callback: 异步回调函数
        """
        self._transitionCallbacks.append(callback)

    async def _notifyTransition(
        self,
        eventId: str,
        oldStatus: str,
        newStatus: str,
        context: Dict[str, Any],
    ) -> None:
        """
        通知所有注册的回调函数。

        Args:
            eventId: 事件 ID
            oldStatus: 旧状态
            newStatus: 新状态
            context: 上下文信息
        """
        for callback in self._transitionCallbacks:
            try:
                await callback(eventId, oldStatus, newStatus, context)
            except Exception as e:
                logger.error(
                    "transition_callback_error",
                    eventId=eventId,
                    callback=getattr(callback, "__name__", str(callback)),
                    error=str(e),
                )

    # =========================================================================
    # 主入口
    # =========================================================================
    async def transition(
        self,
        db: AsyncSession,
        *,
        eventId: str,
        targetStatus: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        触发事件状态转换。

        如果指定 targetStatus，则尝试转换到目标状态；
        否则根据当前事件特征自动判断目标状态。

        Args:
            db: 异步数据库会话
            eventId: 事件 ID
            targetStatus: 目标状态（可选）

        Returns:
            Dict[str, Any]: 转换结果
        """
        event = await eventCrud.getById(db, eventId)
        if event is None:
            return {"eventId": eventId, "error": "event_not_found"}

        currentStatus = EventStatus(event.status)

        # 自动判断目标状态
        if targetStatus is None:
            targetStatus = await self._determineTargetStatus(db, event)

        if targetStatus is None or targetStatus == currentStatus.value:
            return {
                "eventId": eventId,
                "oldStatus": currentStatus.value,
                "newStatus": currentStatus.value,
                "transitioned": False,
                "reason": "no_transition_needed",
            }

        targetStatusEnum = EventStatus(targetStatus)

        # 校验转换合法性
        if not self._isValidTransition(currentStatus, targetStatusEnum):
            logger.warning(
                "invalid_transition",
                eventId=eventId,
                currentStatus=currentStatus.value,
                targetStatus=targetStatus,
            )
            return {
                "eventId": eventId,
                "oldStatus": currentStatus.value,
                "newStatus": currentStatus.value,
                "transitioned": False,
                "reason": f"invalid_transition_from_{currentStatus.value}_to_{targetStatus}",
            }

        # 执行状态转换
        context = await self._buildTransitionContext(db, event, targetStatusEnum)

        # 更新事件状态
        await eventCrud.updateStatus(db, eventId, targetStatusEnum.value)
        await db.flush()

        # 触发回调
        await self._notifyTransition(
            eventId,
            currentStatus.value,
            targetStatusEnum.value,
            context,
        )

        logger.info(
            "event_transitioned",
            eventId=eventId,
            oldStatus=currentStatus.value,
            newStatus=targetStatusEnum.value,
            reason=context.get("reason"),
        )

        return {
            "eventId": eventId,
            "oldStatus": currentStatus.value,
            "newStatus": targetStatusEnum.value,
            "transitioned": True,
            "context": context,
        }

    async def batchTransition(
        self,
        db: AsyncSession,
        *,
        limit: int = 100,
    ) -> Dict[str, Any]:
        """
        批量扫描所有非终态事件，触发状态转换。

        Args:
            db: 异步数据库会话
            limit: 单次处理上限

        Returns:
            Dict[str, Any]: 批量转换统计
        """
        # 查询所有非终态事件（emerging/contested）
        stmt = (
            select(SignalEvent)
            .where(SignalEvent.status.in_([EventStatus.EMERGING.value, EventStatus.CONTESTED.value]))
            .order_by(SignalEvent.updatedAt.desc())
            .limit(limit)
        )
        result = await db.execute(stmt)
        events = list(result.scalars().all())

        transitions = 0
        byTransition: Dict[str, int] = {}
        errors = 0

        for event in events:
            try:
                transitionResult = await self.transition(db, eventId=event.eventId)
                if transitionResult.get("transitioned"):
                    transitions += 1
                    key = f"{transitionResult['oldStatus']}_to_{transitionResult['newStatus']}"
                    byTransition[key] = byTransition.get(key, 0) + 1
            except Exception as e:
                errors += 1
                logger.error(
                    "batch_transition_error",
                    eventId=event.eventId,
                    error=str(e),
                )

        logger.info(
            "batch_transition_done",
            total=len(events),
            transitions=transitions,
            byTransition=byTransition,
            errors=errors,
        )

        return {
            "total": len(events),
            "transitions": transitions,
            "byTransition": byTransition,
            "errors": errors,
        }

    # =========================================================================
    # 状态判断
    # =========================================================================
    async def _determineTargetStatus(
        self,
        db: AsyncSession,
        event: SignalEvent,
    ) -> Optional[str]:
        """
        根据事件特征自动判断目标状态。

        判断顺序：
          1. 是否过期（lastSignalAt 距今 > expiryDays）
          2. 是否解决（主导假设权重 >= 阈值）
          3. 是否需要进入 contested（存在方向冲突）
          4. 是否需要回退到 emerging（冲突消除）

        Args:
            db: 异步数据库会话
            event: 事件对象

        Returns:
            Optional[str]: 目标状态，None 表示无需转换
        """
        # 1. 过期检查
        if self._isExpired(event):
            return EventStatus.EXPIRED.value

        # 2. 解决检查（仅 contested 状态可解决）
        if event.status == EventStatus.CONTESTED.value:
            if await self._isResolved(db, event):
                return EventStatus.RESOLVED.value

            # 检查是否冲突消除，回退到 emerging
            if await self._isConflictResolved(db, event):
                return EventStatus.EMERGING.value

        # 3. 进入 contested 检查（仅 emerging 状态可升级）
        if event.status == EventStatus.EMERGING.value:
            if await self._shouldUpgradeToContested(db, event):
                return EventStatus.CONTESTED.value

        return None

    def _isExpired(self, event: SignalEvent) -> bool:
        """
        判断事件是否过期。

        条件：lastSignalAt 距今 > expiryDays，且状态非 resolved。

        Args:
            event: 事件对象

        Returns:
            bool: True 表示已过期
        """
        if event.status == EventStatus.RESOLVED.value:
            return False

        if event.lastSignalAt is None:
            return False

        lastSignalAt = event.lastSignalAt
        if lastSignalAt.tzinfo is None:
            lastSignalAt = lastSignalAt.replace(tzinfo=timezone.utc)

        expiryThreshold = datetime.now(timezone.utc) - timedelta(days=self.expiryDays)
        return lastSignalAt < expiryThreshold

    async def _isResolved(
        self,
        db: AsyncSession,
        event: SignalEvent,
    ) -> bool:
        """
        判断事件是否已解决。

        条件：主导假设权重 >= resolutionThreshold 且证据数 >= minEvidenceCount。

        Args:
            db: 异步数据库会话
            event: 事件对象

        Returns:
            bool: True 表示已解决
        """
        # 更新假设
        await hypothesesManager.updateHypotheses(db, eventId=event.eventId)

        # 重新加载事件
        event = await eventCrud.getById(db, event.eventId)
        if event is None:
            return False

        # 检查假设管理器是否已标记为 resolved
        if event.competingHypotheses and event.competingHypotheses.get("resolvedHypothesisId"):
            return True

        return False

    async def _isConflictResolved(
        self,
        db: AsyncSession,
        event: SignalEvent,
    ) -> bool:
        """
        判断事件的冲突是否已消除。

        条件：
          - 所有相关冲突已 resolved
          - 或方向共识度 >= resolutionConsensus

        Args:
            db: 异步数据库会话
            event: 事件对象

        Returns:
            bool: True 表示冲突已消除
        """
        # 检查方向共识度
        if event.directionConsensus is not None:
            if event.directionConsensus >= self.resolutionConsensus:
                return True

        # 检查相关冲突是否已解决
        signalIds = event.signalIds or []
        if not signalIds:
            return False

        stmt = (
            select(func.count())
            .select_from(SignalConflict)
            .where(
                and_(
                    or_(
                        SignalConflict.signalIdA.in_(signalIds),
                        SignalConflict.signalIdB.in_(signalIds),
                    ),
                    SignalConflict.resolved == False,
                )
            )
        )
        result = await db.execute(stmt)
        unresolvedCount = result.scalar_one()

        return unresolvedCount == 0

    async def _shouldUpgradeToContested(
        self,
        db: AsyncSession,
        event: SignalEvent,
    ) -> bool:
        """
        判断事件是否应从 emerging 升级到 contested。

        条件：
          - 信号数 >= minSignalsForContested
          - 方向共识度 < consensusThreshold
          - 或存在未解决的方向冲突

        Args:
            db: 异步数据库会话
            event: 事件对象

        Returns:
            bool: True 表示应升级
        """
        # 信号数检查
        if event.signalCount < self.minSignalsForContested:
            return False

        # 方向共识度检查
        if event.directionConsensus is not None:
            if event.directionConsensus < self.consensusThreshold:
                return True

        # 检查是否存在未解决的方向冲突
        signalIds = event.signalIds or []
        if not signalIds:
            return False

        stmt = (
            select(func.count())
            .select_from(SignalConflict)
            .where(
                and_(
                    or_(
                        SignalConflict.signalIdA.in_(signalIds),
                        SignalConflict.signalIdB.in_(signalIds),
                    ),
                    SignalConflict.resolved == False,
                    SignalConflict.conflictType == "direction",
                )
            )
        )
        result = await db.execute(stmt)
        conflictCount = result.scalar_one()

        return conflictCount > 0

    # =========================================================================
    # 辅助方法
    # =========================================================================
    def _isValidTransition(
        self,
        fromStatus: EventStatus,
        toStatus: EventStatus,
    ) -> bool:
        """
        校验状态转换是否合法。

        Args:
            fromStatus: 起始状态
            toStatus: 目标状态

        Returns:
            bool: True 表示转换合法
        """
        if fromStatus == toStatus:
            return True

        allowedTargets = VALID_TRANSITIONS.get(fromStatus, set())
        return toStatus in allowedTargets

    async def _buildTransitionContext(
        self,
        db: AsyncSession,
        event: SignalEvent,
        targetStatus: EventStatus,
    ) -> Dict[str, Any]:
        """
        构建状态转换的上下文信息。

        用于回调函数获取转换详情。

        Args:
            db: 异步数据库会话
            event: 事件对象
            targetStatus: 目标状态

        Returns:
            Dict[str, Any]: 上下文信息
        """
        context: Dict[str, Any] = {
            "eventId": event.eventId,
            "title": event.title,
            "metric": event.metric,
            "signalCount": event.signalCount,
            "eventScore": event.eventScore,
            "directionConsensus": event.directionConsensus,
            "oldStatus": event.status,
            "newStatus": targetStatus.value,
        }

        # 根据目标状态添加特定信息
        if targetStatus == EventStatus.EXPIRED:
            context["reason"] = "no_new_evidence"
            if event.lastSignalAt:
                context["lastSignalAt"] = event.lastSignalAt.isoformat()

        elif targetStatus == EventStatus.RESOLVED:
            context["reason"] = "hypothesis_resolved"
            if event.competingHypotheses:
                context["resolvedHypothesisId"] = event.competingHypotheses.get("resolvedHypothesisId")

        elif targetStatus == EventStatus.CONTESTED:
            context["reason"] = "direction_conflict_detected"

        elif targetStatus == EventStatus.EMERGING:
            context["reason"] = "conflict_resolved"

        return context


# 全局事件状态机单例
eventStateMachine = EventStateMachine()
