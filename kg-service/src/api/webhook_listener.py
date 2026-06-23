"""
KG Service — S3 Webhook 监听模块。

接收 S3 推送的 SignalEvent webhook，触发：
  1. 创建/更新 Event 节点
  2. 根据 signalType 映射到 edge
  3. 更新 edge 的 supportingSignals
  4. 重算 edge weight
  5. 若有冲突，更新 competingHypotheses
  6. 触发下游 Reasoning Loop（通过 webhook）

Webhook 接口：
  POST /webhooks/s3/signal-event
  POST /webhooks/s3/conflict-detected
  POST /webhooks/s3/hypothesis-resolved

安全：
  - HMAC-SHA256 签名验证
  - 时间戳防重放（5 分钟窗口）
"""

import hashlib
import hmac
import json
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

import structlog
from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from src.config import settings
from src.db.neo4j_client import neo4jClient
from src.engine.weight_engine import weightEngine
from src.models.node_models import EventNode

logger = structlog.get_logger(__name__)


# =============================================================================
# Webhook 事件类型
# =============================================================================
class S3WebhookEventType(str, Enum):
    """S3 Webhook 事件类型。"""
    SIGNAL_EVENT_UPDATED = "signal_event_updated"
    SIGNAL_EVENT_CREATED = "signal_event_created"
    CONFLICT_DETECTED = "conflict_detected"
    HYPOTHESIS_RESOLVED = "hypothesis_resolved"
    EVENT_EXPIRED = "event_expired"


# =============================================================================
# Webhook Payload 模型
# =============================================================================
class S3SignalData(BaseModel):
    """S3 信号数据。"""
    model_config = ConfigDict(extra="allow")

    signalId: str
    signalType: str
    company: Optional[str] = None
    metric: Optional[str] = None
    direction: Optional[str] = None
    compositeScore: Optional[float] = None
    effectiveWeight: Optional[float] = None
    uncertainty: Optional[float] = None
    timestamp: Optional[str] = None
    entities: List[str] = Field(default_factory=list)
    meta: Dict[str, Any] = Field(default_factory=dict)


class S3EventData(BaseModel):
    """S3 事件数据。"""
    model_config = ConfigDict(extra="allow")

    eventId: str
    metric: Optional[str] = None
    company: Optional[str] = None
    status: str = "emerging"
    dominantDirection: Optional[str] = None
    directionConsensus: Optional[float] = None
    eventScore: Optional[float] = None
    cluster: List[str] = Field(default_factory=list)
    competingHypotheses: Optional[List[Dict[str, Any]]] = None
    firstSignalAt: Optional[str] = None
    lastSignalAt: Optional[str] = None
    signalCount: Optional[int] = None


class S3WebhookPayload(BaseModel):
    """S3 Webhook Payload。"""
    model_config = ConfigDict(extra="allow")

    eventType: str
    event: Optional[S3EventData] = None
    signals: List[S3SignalData] = Field(default_factory=list)
    timestamp: Optional[str] = None
    signature: Optional[str] = None


# =============================================================================
# Webhook 处理器
# =============================================================================
class S3WebhookListener:
    """
    S3 Webhook 监听器。

    处理 S3 推送的事件，更新 KG 图谱：
      - 创建/更新 Event 节点
      - 映射信号到边
      - 重算边权重
      - 更新竞争假设

    使用方式：
        listener = S3WebhookListener()
        result = await listener.handleSignalEvent(payload)
    """

    def __init__(
        self,
        *,
        webhookSecret: Optional[str] = None,
        maxTimestampSkewSeconds: int = 300,
    ):
        """
        初始化 Webhook 监听器。

        Args:
            webhookSecret: Webhook 签名密钥
            maxTimestampSkewSeconds: 时间戳最大偏差（秒，防重放）
        """
        self.webhookSecret = webhookSecret or settings.webhookSecret
        self.maxTimestampSkewSeconds = maxTimestampSkewSeconds

    # =========================================================================
    # 签名验证
    # =========================================================================
    def verifySignature(
        self,
        payload: bytes,
        signature: str,
        timestamp: Optional[str] = None,
    ) -> bool:
        """
        验证 Webhook 签名。

        使用 HMAC-SHA256 算法验证 payload 签名。

        Args:
            payload: 原始 payload 字节
            signature: 签名（hex）
            timestamp: 时间戳（用于防重放）

        Returns:
            bool: True 表示验证通过
        """
        if not self.webhookSecret:
            # 未配置密钥，跳过验证
            return True

        # 时间戳验证（防重放）
        if timestamp:
            try:
                ts = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
                now = datetime.now(timezone.utc)
                skew = abs((now - ts).total_seconds())
                if skew > self.maxTimestampSkewSeconds:
                    logger.warning("webhookTimestampSkew", skew=skew, maxAllowed=self.maxTimestampSkewSeconds)
                    return False
            except (ValueError, TypeError):
                logger.warning("webhookInvalidTimestamp", timestamp=timestamp)
                return False

        # HMAC 验证
        expectedSig = hmac.new(
            self.webhookSecret.encode("utf-8"),
            payload,
            hashlib.sha256,
        ).hexdigest()

        return hmac.compare_digest(expectedSig, signature)

    # =========================================================================
    # 事件处理
    # =========================================================================
    async def handleSignalEvent(
        self,
        payload: S3WebhookPayload,
    ) -> Dict[str, Any]:
        """
        处理 SignalEvent webhook。

        步骤：
          1. 创建/更新 Event 节点
          2. 对每个信号调用 signalEdgeMapper 映射到边
          3. 重算受影响的边权重
          4. 更新 competingHypotheses

        Args:
            payload: Webhook payload

        Returns:
            Dict: 处理结果
        """
        startTime = datetime.now(timezone.utc)
        result: Dict[str, Any] = {
            "eventType": payload.eventType,
            "eventId": payload.event.eventId if payload.event else None,
            "eventNodeUpdated": False,
            "edgesUpdated": 0,
            "edgesRecalculated": 0,
            "errors": [],
        }

        try:
            # 1. 创建/更新 Event 节点
            if payload.event:
                eventNodeResult = await self._upsertEventNode(payload.event, payload.signals)
                result["eventNodeUpdated"] = eventNodeResult

            # 2. 映射信号到边并更新
            from src.engine.signal_edge_mapper import signalEdgeMapper

            for signal in payload.signals:
                try:
                    mappingResult = await signalEdgeMapper.mapSignalToEdges(signal, payload.event)
                    result["edgesUpdated"] += mappingResult.get("edgesUpdated", 0)

                    # 3. 重算受影响的边
                    for edgeInfo in mappingResult.get("edges", []):
                        try:
                            recalcResult = await weightEngine.recalculateEdge(
                                fromNode=edgeInfo["fromNode"],
                                toNode=edgeInfo["toNode"],
                                edgeType=edgeInfo["edgeType"],
                                signals=[{
                                    "signalId": signal.signalId,
                                    "effectiveWeight": signal.effectiveWeight or 0.0,
                                    "direction": signal.direction or "neutral",
                                    "compositeScore": signal.compositeScore or 0.0,
                                    "timestamp": signal.timestamp,
                                }],
                                competingHypotheses=payload.event.competingHypotheses if payload.event else None,
                            )
                            result["edgesRecalculated"] += 1
                        except Exception as exc:
                            result["errors"].append(f"recalc_failed: {edgeInfo}: {exc}")
                            logger.error("edgeRecalcFailed", edgeInfo=edgeInfo, error=str(exc))

                except Exception as exc:
                    result["errors"].append(f"mapping_failed: {signal.signalId}: {exc}")
                    logger.error("signalMappingFailed", signalId=signal.signalId, error=str(exc))

        except Exception as exc:
            result["errors"].append(f"handler_failed: {exc}")
            logger.error("webhookHandlerFailed", error=str(exc))

        duration = (datetime.now(timezone.utc) - startTime).total_seconds()
        result["durationSeconds"] = duration

        logger.info(
            "webhookHandled",
            eventType=payload.eventType,
            eventId=result.get("eventId"),
            edgesUpdated=result["edgesUpdated"],
            edgesRecalculated=result["edgesRecalculated"],
            errors=len(result["errors"]),
            duration=duration,
        )

        return result

    async def handleConflictDetected(
        self,
        payload: S3WebhookPayload,
    ) -> Dict[str, Any]:
        """
        处理冲突检测 webhook。

        更新相关边的 competingHypotheses。

        Args:
            payload: Webhook payload

        Returns:
            Dict: 处理结果
        """
        result = {"eventType": payload.eventType, "edgesUpdated": 0}

        if not payload.event:
            return result

        # 查询受影响的边
        from src.engine.signal_edge_mapper import signalEdgeMapper
        edges = await signalEdgeMapper.findEdgesByEvent(payload.event.eventId)

        # 更新 competingHypotheses
        for edge in edges:
            try:
                await self._updateEdgeHypotheses(
                    edge["fromNode"],
                    edge["toNode"],
                    edge["type"],
                    payload.event.competingHypotheses or [],
                )
                result["edgesUpdated"] += 1
            except Exception as exc:
                logger.error("hypothesisUpdateFailed", edge=edge, error=str(exc))

        return result

    async def handleHypothesisResolved(
        self,
        payload: S3WebhookPayload,
    ) -> Dict[str, Any]:
        """
        处理假设解决 webhook。

        触发相关边的全量重算。

        Args:
            payload: Webhook payload

        Returns:
            Dict: 处理结果
        """
        result = {"eventType": payload.eventType, "edgesRecalculated": 0}

        if not payload.event:
            return result

        # 重算与事件相关的所有边
        from src.engine.signal_edge_mapper import signalEdgeMapper
        edges = await signalEdgeMapper.findEdgesByEvent(payload.event.eventId)

        for edge in edges:
            try:
                await weightEngine.recalculateEdge(
                    fromNode=edge["fromNode"],
                    toNode=edge["toNode"],
                    edgeType=edge["type"],
                    signals=[],  # 重算时使用已有信号
                    competingHypotheses=payload.event.competingHypotheses,
                )
                result["edgesRecalculated"] += 1
            except Exception as exc:
                logger.error("recalcOnResolveFailed", edge=edge, error=str(exc))

        return result

    # =========================================================================
    # 内部方法
    # =========================================================================
    async def _upsertEventNode(
        self,
        event: S3EventData,
        signals: List[S3SignalData],
    ) -> bool:
        """
        创建或更新 Event 节点。

        Args:
            event: S3 事件数据
            signals: 关联信号列表

        Returns:
            bool: True 表示成功
        """
        now = datetime.now(timezone.utc).isoformat()

        # 构建 Event 节点属性
        eventNode = EventNode(
            eventId=event.eventId,
            nodeId=f"evt_{event.eventId}",
            metric=event.metric,
            company=event.company,
            status=event.status,
            dominantDirection=event.dominantDirection,
            directionConsensus=event.directionConsensus,
            eventScore=event.eventScore,
            firstSignalAt=event.firstSignalAt,
            lastSignalAt=event.lastSignalAt,
            signalCount=event.signalCount or len(signals),
            competingHypotheses=event.competingHypotheses,
            updatedAt=now,
        )

        cypher = (
            "MERGE (n:Event {nodeId: $nodeId}) "
            "SET n += $props, n.updatedAt = datetime() "
            "RETURN n.nodeId AS nodeId"
        )

        params = {
            "nodeId": eventNode.nodeId,
            "props": eventNode.toCypherParams(),
        }

        try:
            await neo4jClient.run(cypher, params)
            return True
        except Exception as exc:
            logger.error("eventNodeUpsertFailed", eventId=event.eventId, error=str(exc))
            return False

    async def _updateEdgeHypotheses(
        self,
        fromNode: str,
        toNode: str,
        edgeType: str,
        hypotheses: List[Dict[str, Any]],
    ) -> None:
        """更新边的竞争假设。"""
        now = datetime.now(timezone.utc).isoformat()
        cypher = (
            f"MATCH (a)-[r:{edgeType}]->(b) "
            "WHERE a.nodeId = $fromNode AND b.nodeId = $toNode "
            "SET r.competingHypotheses = $hypotheses, r.updatedAt = $now "
            "RETURN r"
        )
        await neo4jClient.run(cypher, {
            "fromNode": fromNode,
            "toNode": toNode,
            "hypotheses": hypotheses,
            "now": now,
        })


# =============================================================================
# 全局监听器单例
# =============================================================================
s3WebhookListener = S3WebhookListener()


# =============================================================================
# FastAPI 路由
# =============================================================================
router = APIRouter(prefix="/webhooks/s3", tags=["s3-webhooks"])


@router.post("/signal-event")
async def receiveSignalEvent(request: Request) -> Dict[str, Any]:
    """
    接收 S3 SignalEvent webhook。

    Headers:
        X-S3-Signature: HMAC-SHA256 签名
        X-S3-Timestamp: 时间戳

    Body:
        S3WebhookPayload JSON
    """
    body = await request.body()
    signature = request.headers.get("X-S3-Signature", "")
    timestamp = request.headers.get("X-S3-Timestamp")

    # 签名验证
    if not s3WebhookListener.verifySignature(body, signature, timestamp):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid signature",
        )

    # 解析 payload
    try:
        payloadData = json.loads(body)
        payload = S3WebhookPayload.model_validate(payloadData)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid payload: {exc}",
        )

    # 路由到对应处理器
    eventType = payload.eventType
    if eventType in (
        S3WebhookEventType.SIGNAL_EVENT_UPDATED.value,
        S3WebhookEventType.SIGNAL_EVENT_CREATED.value,
    ):
        result = await s3WebhookListener.handleSignalEvent(payload)
    elif eventType == S3WebhookEventType.CONFLICT_DETECTED.value:
        result = await s3WebhookListener.handleConflictDetected(payload)
    elif eventType == S3WebhookEventType.HYPOTHESIS_RESOLVED.value:
        result = await s3WebhookListener.handleHypothesisResolved(payload)
    elif eventType == S3WebhookEventType.EVENT_EXPIRED.value:
        result = await s3WebhookListener.handleHypothesisResolved(payload)
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown event type: {eventType}",
        )

    return result


@router.post("/conflict-detected")
async def receiveConflictDetected(request: Request) -> Dict[str, Any]:
    """接收 S3 冲突检测 webhook。"""
    body = await request.body()
    signature = request.headers.get("X-S3-Signature", "")
    timestamp = request.headers.get("X-S3-Timestamp")

    if not s3WebhookListener.verifySignature(body, signature, timestamp):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid signature")

    try:
        payloadData = json.loads(body)
        payload = S3WebhookPayload.model_validate(payloadData)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid payload: {exc}")

    return await s3WebhookListener.handleConflictDetected(payload)


@router.get("/health")
async def webhookHealth() -> Dict[str, Any]:
    """Webhook 服务健康检查。"""
    return {
        "status": "ok",
        "service": "kg-webhook-listener",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
