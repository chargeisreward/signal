"""
S3 Service — ORM 模型定义

定义 Layer 1 (Signal Scoring System) 的 7 张数据库表对应的 SQLAlchemy 模型：
  1. Source          — 信源表
  2. RawItem         — 原始内容表
  3. Signal          — 信号表
  4. SignalScore     — 信号评分表
  5. SignalEvent     — 信号事件表（聚类后）
  6. SignalEventMap  — 信号-事件关联表
  7. SignalConflict  — 冲突信号表

所有模型与 docker/postgres/init.sql 中的表结构一一对应。
"""

from datetime import datetime
from typing import Optional, List
from uuid import uuid4
from sqlalchemy import (
    String, Text, Integer, Float, Boolean, DateTime, ForeignKey, Index, func,
)
from sqlalchemy.dialects.postgresql import JSONB, ARRAY
from sqlalchemy.orm import Mapped, mapped_column, relationship
from pgvector.sqlalchemy import Vector

from src.db.database import Base


def _uuid() -> str:
    """生成 32 位无连字符 UUID 字符串，作为主键默认值。"""
    return uuid4().hex


# =============================================================================
# 1. 信源表
# =============================================================================
class Source(Base):
    """
    信源表 — 记录所有数据来源及其权威性评分。

    authorityScore 和 reliabilityScore 由 Layer 5 Feedback Loop 动态调整。
    tier 分层：1=一手信源(财报/公告) 2=二手专业(研报) 3=高频弱信号(社交媒体)
    """

    __tablename__ = "sources"

    sourceId: Mapped[str] = mapped_column(String(64), primary_key=True)
    sourceName: Mapped[str] = mapped_column(String(256), nullable=False)
    sourceType: Mapped[str] = mapped_column(String(32), nullable=False)
    tier: Mapped[int] = mapped_column(Integer, nullable=False)
    url: Mapped[Optional[str]] = mapped_column(Text)
    authorityScore: Mapped[float] = mapped_column(Float, default=0.7)
    reliabilityScore: Mapped[float] = mapped_column(Float, default=0.7)
    fetchInterval: Mapped[int] = mapped_column(Integer, default=3600)
    lastFetchedAt: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    config: Mapped[Optional[dict]] = mapped_column(JSONB)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    createdAt: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updatedAt: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # 关系
    rawItems: Mapped[List["RawItem"]] = relationship(back_populates="source")
    signals: Mapped[List["Signal"]] = relationship(back_populates="source")

    def __repr__(self) -> str:
        return f"<Source(sourceId={self.sourceId}, name={self.sourceName}, tier={self.tier})>"


# =============================================================================
# 2. 原始内容表
# =============================================================================
class RawItem(Base):
    """
    原始内容表 — 存储从信源抓取的原始内容。

    hash 字段用于去重，相同 hash 的内容不会重复处理。
    processed 标记是否已被 Extract Agent 处理。
    """

    __tablename__ = "raw_items"

    rawItemId: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    sourceId: Mapped[str] = mapped_column(String(64), ForeignKey("sources.sourceId"), nullable=False)
    title: Mapped[Optional[str]] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[Optional[str]] = mapped_column(Text)
    author: Mapped[Optional[str]] = mapped_column(String(256))
    publishedAt: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    fetchedAt: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    hash: Mapped[Optional[str]] = mapped_column(String(64), unique=True)
    processed: Mapped[bool] = mapped_column(Boolean, default=False)
    meta: Mapped[Optional[dict]] = mapped_column("metadata", JSONB)

    # 关系
    source: Mapped["Source"] = relationship(back_populates="rawItems")
    signals: Mapped[List["Signal"]] = relationship(back_populates="rawItem")

    def __repr__(self) -> str:
        return f"<RawItem(rawItemId={self.rawItemId[:8]}, title={self.title[:30] if self.title else 'None'})>"


# =============================================================================
# 3. 信号表
# =============================================================================
class Signal(Base):
    """
    信号表 — 存储从原始内容中提取的结构化信号。

    每条信号代表一个具体的产业事件/指标变化，如 "H100 供应缓解"。
    embedding 字段用于语义去重和相似信号检索。
    """

    __tablename__ = "signals"

    signalId: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    rawItemId: Mapped[Optional[str]] = mapped_column(String(64), ForeignKey("raw_items.rawItemId"))
    sourceId: Mapped[str] = mapped_column(String(64), ForeignKey("sources.sourceId"), nullable=False)
    company: Mapped[Optional[str]] = mapped_column(String(128))
    metric: Mapped[str] = mapped_column(String(256), nullable=False)
    direction: Mapped[str] = mapped_column(String(32), nullable=False)
    signalType: Mapped[str] = mapped_column(String(32), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    region: Mapped[Optional[str]] = mapped_column(String(32))
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    extractedAt: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    meta: Mapped[Optional[dict]] = mapped_column("metadata", JSONB)
    embedding: Mapped[Optional[list]] = mapped_column(Vector(1536))

    # 关系
    rawItem: Mapped[Optional["RawItem"]] = relationship(back_populates="signals")
    source: Mapped["Source"] = relationship(back_populates="signals")
    score: Mapped[Optional["SignalScore"]] = relationship(back_populates="signal", uselist=False)
    eventMaps: Mapped[List["SignalEventMap"]] = relationship(back_populates="signal")

    def __repr__(self) -> str:
        return f"<Signal(signalId={self.signalId[:8]}, metric={self.metric}, direction={self.direction})>"


# =============================================================================
# 4. 信号评分表
# =============================================================================
class SignalScore(Base):
    """
    信号评分表 — 存储每条信号的 6 维评分和综合分。

    6 个维度：
      - authorityScore:     信源权威性 (0.25)
      - freshnessScore:     新鲜度 (0.20)
      - specificityScore:   具体性 (0.15)
      - corroborationScore: 多源佐证 (0.20)
      - conflictScore:      冲突折扣 (0.10)
      - extractionScore:    LLM 提取置信度 (0.10)

    compositeScore: 加权综合分
    effectiveWeight: 衰减后有效权重（随时间衰减）
    """

    __tablename__ = "signal_scores"

    signalId: Mapped[str] = mapped_column(String(64), ForeignKey("signals.signalId"), primary_key=True)
    authorityScore: Mapped[float] = mapped_column(Float, nullable=False)
    freshnessScore: Mapped[float] = mapped_column(Float, nullable=False)
    specificityScore: Mapped[float] = mapped_column(Float, nullable=False)
    corroborationScore: Mapped[float] = mapped_column(Float, nullable=False)
    conflictScore: Mapped[float] = mapped_column(Float, nullable=False)
    extractionScore: Mapped[float] = mapped_column(Float, nullable=False)
    compositeScore: Mapped[float] = mapped_column(Float, nullable=False)
    effectiveWeight: Mapped[float] = mapped_column(Float, nullable=False)
    scoredAt: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    decayedAt: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    # 关系
    signal: Mapped["Signal"] = relationship(back_populates="score")

    def __repr__(self) -> str:
        return f"<SignalScore(signalId={self.signalId[:8]}, composite={self.compositeScore:.2f}, effective={self.effectiveWeight:.2f})>"


# =============================================================================
# 5. 信号事件表（聚类后的事件）
# =============================================================================
class SignalEvent(Base):
    """
    信号事件表 — 多条相关信号聚类后形成的事件。

    一个事件包含多条同主题信号，如 "HBM 供应短缺" 事件可能包含 10 条信号。
    status 生命周期：emerging → contested → resolved → expired
    competingHypotheses: 当信号方向冲突时，保留竞争假设（不强制合并）
    """

    __tablename__ = "signal_events"

    eventId: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    summary: Mapped[Optional[str]] = mapped_column(Text)
    metric: Mapped[str] = mapped_column(String(256), nullable=False)
    dominantDirection: Mapped[Optional[str]] = mapped_column(String(32))
    directionConsensus: Mapped[Optional[float]] = mapped_column(Float)
    signalCount: Mapped[int] = mapped_column(Integer, default=0)
    signalIds: Mapped[Optional[List[str]]] = mapped_column(ARRAY(Text))
    eventScore: Mapped[Optional[float]] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(32), default="emerging")
    competingHypotheses: Mapped[Optional[dict]] = mapped_column(JSONB)
    firstSignalAt: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    lastSignalAt: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    createdAt: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updatedAt: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # 关系
    signalMaps: Mapped[List["SignalEventMap"]] = relationship(back_populates="event")

    def __repr__(self) -> str:
        return f"<SignalEvent(eventId={self.eventId[:8]}, title={self.title[:30]}, status={self.status})>"


# =============================================================================
# 6. 信号-事件关联表
# =============================================================================
class SignalEventMap(Base):
    """
    信号-事件关联表 — 多对多关系映射。

    contributionWeight: 该信号对事件的贡献权重（0-1），
    高质量信号贡献更大，低质量信号贡献较小。
    """

    __tablename__ = "signal_event_map"

    signalId: Mapped[str] = mapped_column(String(64), ForeignKey("signals.signalId"), primary_key=True)
    eventId: Mapped[str] = mapped_column(String(64), ForeignKey("signal_events.eventId"), primary_key=True)
    contributionWeight: Mapped[Optional[float]] = mapped_column(Float)

    # 关系
    signal: Mapped["Signal"] = relationship(back_populates="eventMaps")
    event: Mapped["SignalEvent"] = relationship(back_populates="signalMaps")

    def __repr__(self) -> str:
        return f"<SignalEventMap(signalId={self.signalId[:8]}, eventId={self.eventId[:8]}, weight={self.contributionWeight})>"


# =============================================================================
# 7. 冲突信号表
# =============================================================================
class SignalConflict(Base):
    """
    冲突信号表 — 记录方向/幅度/时点冲突的信号对。

    Loop Engineering 核心能力：同一指标多源冲突时，不强制合并，
    而是保留竞争假设，直到证据压倒一方。

    conflictType: direction(方向冲突) / magnitude(幅度冲突) / timing(时点冲突)
    resolution: signal_a_wins / signal_b_wins / both_uncertain
    """

    __tablename__ = "signal_conflicts"

    conflictId: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    signalIdA: Mapped[str] = mapped_column(String(64), ForeignKey("signals.signalId"), nullable=False)
    signalIdB: Mapped[str] = mapped_column(String(64), ForeignKey("signals.signalId"), nullable=False)
    metric: Mapped[str] = mapped_column(String(256), nullable=False)
    conflictType: Mapped[Optional[str]] = mapped_column(String(32))
    severity: Mapped[Optional[float]] = mapped_column(Float)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False)
    resolution: Mapped[Optional[str]] = mapped_column(String(32))
    createdAt: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    resolvedAt: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    def __repr__(self) -> str:
        return f"<SignalConflict(conflictId={self.conflictId[:8]}, metric={self.metric}, type={self.conflictType})>"
