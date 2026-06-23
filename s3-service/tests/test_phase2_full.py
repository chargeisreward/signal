"""
T2.8 S3 进阶测试 — Phase 2 模块单元测试

测试内容：
  - clusteringEngine.py: 事件聚类引擎
  - conflictDetector.py: 冲突检测模块
  - hypothesesManager.py: Competing Hypotheses 管理
  - decayWorker.py: 信号衰减 Worker
  - eventStateMachine.py: 事件状态机
  - webhookSender.py: Webhook 推送接口
  - llmRouter.py: LLM 分层路由

所有数据库、HTTP、LLM 调用均通过 mock 模拟，不发起真实请求。
"""

import math
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
from typing import List, Dict, Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.core.clusteringEngine import (
    ClusteringEngine,
    DEFAULT_TIME_WINDOW_DAYS,
    DEFAULT_SIMILARITY_THRESHOLD,
    MIN_SIGNALS_PER_EVENT,
)
from src.core.conflictDetector import (
    ConflictDetector,
    CONFLICTING_DIRECTIONS,
    SEVERITY_BY_TYPE,
    MAGNITUDE_CONFLICT_RATIO,
)
from src.core.hypothesesManager import (
    HypothesesManager,
    DEFAULT_RESOLUTION_THRESHOLD,
    DEFAULT_MIN_EVIDENCE_COUNT,
)
from src.core.decayWorker import (
    DecayWorker,
    DEFAULT_LOOKBACK_DAYS,
    DEFAULT_CORROBORATION_BOOST_FACTOR,
)
from src.core.eventStateMachine import (
    EventStateMachine,
    EventStatus,
    VALID_TRANSITIONS,
    DEFAULT_CONSENSUS_THRESHOLD,
    DEFAULT_EXPIRY_DAYS,
)
from src.core.webhookSender import (
    WebhookSender,
    WebhookSubscriber,
    WebhookEventType,
    DEFAULT_TIMEOUT_SECONDS,
    DEFAULT_MAX_RETRIES,
)
from src.core.llmRouter import (
    LlmRouter,
    TaskType,
    DEFAULT_TASK_MODEL_MAPPING,
    TIER_MODEL_MAPPING,
    MODEL_COST_PER_1K,
)
from src.core.llmClient import LLMResponse, ModelTier


# =============================================================================
# 测试辅助函数
# =============================================================================
def _makeSignal(
    *,
    signalId: str = "sig-001",
    sourceId: str = "src-001",
    company: str = "NVIDIA",
    metric: str = "HBM supply",
    direction: str = "expansion",
    confidence: float = 0.85,
    signalType: str = "supply",
    region: str = "US",
    timestamp: datetime = None,
    meta: dict = None,
    embedding: list = None,
) -> SimpleNamespace:
    """
    创建测试用 Signal 对象（使用 SimpleNamespace 避免 MagicMock 序列化问题）。

    Args:
        signalId: 信号 ID
        sourceId: 信源 ID
        company: 公司
        metric: 指标
        direction: 方向
        confidence: 置信度
        signalType: 信号类型
        region: 区域
        timestamp: 时间戳
        meta: 元数据
        embedding: 向量

    Returns:
        SimpleNamespace: 测试用信号对象
    """
    return SimpleNamespace(
        signalId=signalId,
        sourceId=sourceId,
        company=company,
        metric=metric,
        direction=direction,
        confidence=confidence,
        signalType=signalType,
        region=region,
        timestamp=timestamp or datetime.now(timezone.utc) - timedelta(hours=2),
        extractedAt=datetime.now(timezone.utc) - timedelta(hours=1),
        meta=meta or {"value": "shortage", "magnitude": "severe"},
        embedding=embedding,
    )


def _makeSource(
    *,
    sourceId: str = "src-001",
    tier: int = 1,
    authorityScore: float = 0.9,
    reliabilityScore: float = 0.85,
) -> SimpleNamespace:
    """
    创建测试用 Source 对象。

    Returns:
        SimpleNamespace: 测试用信源对象
    """
    return SimpleNamespace(
        sourceId=sourceId,
        sourceName="Test Source",
        sourceType="rss",
        tier=tier,
        authorityScore=authorityScore,
        reliabilityScore=reliabilityScore,
        active=True,
    )


def _makeScore(
    *,
    signalId: str = "sig-001",
    compositeScore: float = 75.0,
    effectiveWeight: float = 60.0,
    corroborationScore: float = 50.0,
    scoredAt: datetime = None,
    decayedAt: datetime = None,
) -> SimpleNamespace:
    """
    创建测试用 SignalScore 对象。

    Returns:
        SimpleNamespace: 测试用评分对象
    """
    return SimpleNamespace(
        signalId=signalId,
        authorityScore=80.0,
        freshnessScore=70.0,
        specificityScore=75.0,
        corroborationScore=corroborationScore,
        conflictScore=100.0,
        extractionScore=85.0,
        compositeScore=compositeScore,
        effectiveWeight=effectiveWeight,
        scoredAt=scoredAt or datetime.now(timezone.utc),
        decayedAt=decayedAt,
    )


def _makeEvent(
    *,
    eventId: str = "evt-001",
    title: str = "[NVIDIA] HBM supply",
    metric: str = "HBM supply",
    status: str = "emerging",
    signalCount: int = 3,
    signalIds: list = None,
    directionConsensus: float = 0.8,
    dominantDirection: str = "expansion",
    eventScore: float = 70.0,
    competingHypotheses: dict = None,
    firstSignalAt: datetime = None,
    lastSignalAt: datetime = None,
) -> SimpleNamespace:
    """
    创建测试用 SignalEvent 对象。

    Returns:
        SimpleNamespace: 测试用事件对象
    """
    return SimpleNamespace(
        eventId=eventId,
        title=title,
        summary="test summary",
        metric=metric,
        dominantDirection=dominantDirection,
        directionConsensus=directionConsensus,
        signalCount=signalCount,
        signalIds=signalIds or ["sig-001", "sig-002", "sig-003"],
        eventScore=eventScore,
        status=status,
        competingHypotheses=competingHypotheses,
        firstSignalAt=firstSignalAt or datetime.now(timezone.utc) - timedelta(days=1),
        lastSignalAt=lastSignalAt or datetime.now(timezone.utc) - timedelta(hours=2),
        createdAt=datetime.now(timezone.utc) - timedelta(days=1),
        updatedAt=datetime.now(timezone.utc) - timedelta(hours=2),
    )


def _makeMockResult(rows, oneRow=False):
    """
    创建 Mock 数据库查询结果。

    Args:
        rows: 结果行列表
        oneRow: 是否为单行查询（.scalar_one_or_none / .one）

    Returns:
        MagicMock: Mock 结果对象
    """
    result = MagicMock()
    if oneRow:
        result.scalar_one_or_none.return_value = rows[0] if rows else None
        result.one_or_none.return_value = rows[0] if rows else None
        result.scalar_one.return_value = rows[0] if rows else None
    else:
        # 支持 .scalars().all()
        scalars_mock = MagicMock()
        scalars_mock.all.return_value = rows
        result.scalars.return_value = scalars_mock
        # 支持 .all()
        result.all.return_value = rows
    return result


# =============================================================================
# clusteringEngine.py 测试
# =============================================================================
class TestClusteringEngine:
    """事件聚类引擎测试。"""

    def test_init_defaultParams(self):
        """测试默认参数初始化。"""
        engine = ClusteringEngine()
        assert engine.timeWindowDays == DEFAULT_TIME_WINDOW_DAYS
        assert engine.similarityThreshold == DEFAULT_SIMILARITY_THRESHOLD
        assert engine.timeWindowSeconds == DEFAULT_TIME_WINDOW_DAYS * 86400

    def test_init_customParams(self):
        """测试自定义参数初始化。"""
        engine = ClusteringEngine(timeWindowDays=14, similarityThreshold=0.9)
        assert engine.timeWindowDays == 14
        assert engine.similarityThreshold == 0.9
        assert engine.timeWindowSeconds == 14 * 86400

    def test_groupByCompanyMetric(self):
        """测试按 (company, metric) 分组。"""
        engine = ClusteringEngine()
        signals = [
            _makeSignal(signalId="s1", company="NVIDIA", metric="HBM"),
            _makeSignal(signalId="s2", company="NVIDIA", metric="HBM"),
            _makeSignal(signalId="s3", company="AMD", metric="HBM"),
            _makeSignal(signalId="s4", company="NVIDIA", metric="CoWoS"),
        ]

        groups = engine._groupByCompanyMetric(signals)

        assert len(groups) == 3
        assert len(groups[("NVIDIA", "HBM")]) == 2
        assert len(groups[("AMD", "HBM")]) == 1
        assert len(groups[("NVIDIA", "CoWoS")]) == 1

    def test_groupByCompanyMetric_withNoneCompany(self):
        """测试 company 为 None 时使用 Unknown 占位。"""
        engine = ClusteringEngine()
        signals = [
            _makeSignal(signalId="s1", company=None, metric="HBM"),
            _makeSignal(signalId="s2", company="", metric="HBM"),
        ]

        groups = engine._groupByCompanyMetric(signals)

        assert len(groups) == 1
        assert ("Unknown", "HBM") in groups

    def test_calcSimilarity_withEmbeddings(self):
        """测试有 embedding 时的余弦相似度计算。"""
        engine = ClusteringEngine()
        signalA = _makeSignal(embedding=[1.0, 0.0, 0.0])
        signalB = _makeSignal(embedding=[1.0, 0.0, 0.0])

        similarity = engine._calcSimilarity(signalA, signalB)
        assert similarity == pytest.approx(1.0, rel=1e-3)

    def test_calcSimilarity_orthogonal(self):
        """测试正交向量的相似度为 0。"""
        engine = ClusteringEngine()
        signalA = _makeSignal(embedding=[1.0, 0.0])
        signalB = _makeSignal(embedding=[0.0, 1.0])

        similarity = engine._calcSimilarity(signalA, signalB)
        assert similarity == pytest.approx(0.0, abs=1e-6)

    def test_calcSimilarity_noEmbedding_fallback(self):
        """测试无 embedding 时的降级相似度计算。"""
        engine = ClusteringEngine()
        signalA = _makeSignal(direction="expansion", signalType="supply", region="US", company="NVIDIA")
        signalB = _makeSignal(direction="expansion", signalType="supply", region="US", company="NVIDIA")

        similarity = engine._fallbackSimilarity(signalA, signalB)
        # direction(0.4) + signalType(0.3) + region(0.2) + company(0.1) = 1.0
        assert similarity == pytest.approx(1.0)

    def test_fallbackSimilarity_partialMatch(self):
        """测试部分匹配的降级相似度。"""
        engine = ClusteringEngine()
        signalA = _makeSignal(direction="expansion", signalType="supply", region="US", company="NVIDIA")
        signalB = _makeSignal(direction="expansion", signalType="demand", region="CN", company="AMD")

        similarity = engine._fallbackSimilarity(signalA, signalB)
        # direction(0.4) only
        assert similarity == pytest.approx(0.4)

    def test_calcDirectionConsensus_singleDirection(self):
        """测试单一方向的共识度计算。"""
        engine = ClusteringEngine()
        signals = [
            _makeSignal(signalId="s1", direction="expansion", confidence=0.8),
            _makeSignal(signalId="s2", direction="expansion", confidence=0.9),
        ]

        direction, consensus = engine._calcDirectionConsensus(signals)

        assert direction == "expansion"
        assert consensus == pytest.approx(1.0)

    def test_calcDirectionConsensus_mixedDirections(self):
        """测试混合方向的共识度计算。"""
        engine = ClusteringEngine()
        signals = [
            _makeSignal(signalId="s1", direction="expansion", confidence=0.9),
            _makeSignal(signalId="s2", direction="expansion", confidence=0.9),
            _makeSignal(signalId="s3", direction="contraction", confidence=0.5),
        ]

        direction, consensus = engine._calcDirectionConsensus(signals)

        assert direction == "expansion"
        # expansion weight = 1.8, total = 2.3, consensus = 1.8/2.3 ≈ 0.7826
        assert consensus == pytest.approx(1.8 / 2.3, rel=1e-3)

    def test_calcDirectionConsensus_empty(self):
        """测试空列表的共识度计算。"""
        engine = ClusteringEngine()
        direction, consensus = engine._calcDirectionConsensus([])
        assert direction is None
        assert consensus == 0.0

    def test_buildEventTitle(self):
        """测试事件标题构建。"""
        engine = ClusteringEngine()
        cluster = [_makeSignal(company="NVIDIA", metric="HBM supply shortage")]

        title = engine._buildEventTitle(cluster)

        assert title == "[NVIDIA] HBM supply shortage"

    def test_buildEventTitle_longMetric(self):
        """测试长 metric 的截断。"""
        engine = ClusteringEngine()
        longMetric = "A" * 100
        cluster = [_makeSignal(company="NVIDIA", metric=longMetric)]

        title = engine._buildEventTitle(cluster)

        assert len(title) < len(longMetric) + 20
        assert title.endswith("...")

    def test_buildEventSummary(self):
        """测试事件摘要构建。"""
        engine = ClusteringEngine()
        cluster = [
            _makeSignal(signalId="s1", direction="expansion", timestamp=datetime(2026, 6, 1, tzinfo=timezone.utc)),
            _makeSignal(signalId="s2", direction="expansion", timestamp=datetime(2026, 6, 5, tzinfo=timezone.utc)),
            _makeSignal(signalId="s3", direction="contraction", timestamp=datetime(2026, 6, 3, tzinfo=timezone.utc)),
        ]

        summary = engine._buildEventSummary(cluster)

        assert "3 条信号" in summary
        assert "expansion: 2" in summary
        assert "contraction: 1" in summary
        assert "2026-06-01" in summary
        assert "2026-06-05" in summary

    @pytest.mark.asyncio
    async def test_clusterSignals_noSignals(self):
        """测试无信号时的聚类。"""
        engine = ClusteringEngine()

        with patch.object(engine, "_fetchUnclusteredSignals", new=AsyncMock(return_value=[])):
            db = AsyncMock()
            result = await engine.clusterSignals(db)

            assert result["processed"] == 0
            assert result["eventsCreated"] == 0
            assert result["durationMs"] == 0

    @pytest.mark.asyncio
    async def test_clusterByEmbedding_singleCluster(self):
        """测试 embedding 聚类：相同 embedding 归为一类。"""
        engine = ClusteringEngine(similarityThreshold=0.5)
        signals = [
            _makeSignal(signalId="s1", embedding=[1.0, 0.0, 0.0], timestamp=datetime(2026, 6, 1, tzinfo=timezone.utc)),
            _makeSignal(signalId="s2", embedding=[1.0, 0.0, 0.0], timestamp=datetime(2026, 6, 2, tzinfo=timezone.utc)),
        ]

        db = AsyncMock()
        clusters = await engine._clusterByEmbedding(db, signals)

        assert len(clusters) == 1
        assert len(clusters[0]) == 2

    @pytest.mark.asyncio
    async def test_clusterByEmbedding_multipleClusters(self):
        """测试 embedding 聚类：不同 embedding 分为多类。"""
        engine = ClusteringEngine(similarityThreshold=0.9)
        signals = [
            _makeSignal(signalId="s1", embedding=[1.0, 0.0, 0.0], timestamp=datetime(2026, 6, 1, tzinfo=timezone.utc)),
            _makeSignal(signalId="s2", embedding=[0.0, 1.0, 0.0], timestamp=datetime(2026, 6, 2, tzinfo=timezone.utc)),
        ]

        db = AsyncMock()
        clusters = await engine._clusterByEmbedding(db, signals)

        assert len(clusters) == 2
        assert len(clusters[0]) == 1
        assert len(clusters[1]) == 1


# =============================================================================
# conflictDetector.py 测试
# =============================================================================
class TestConflictDetector:
    """冲突检测模块测试。"""

    def test_init_defaultParams(self):
        """测试默认参数初始化。"""
        detector = ConflictDetector()
        assert detector.lookbackHours == 72
        assert detector.timeWindowHours == 168

    def test_isDirectionConflict_expansionContraction(self):
        """测试 expansion vs contraction 视为冲突。"""
        detector = ConflictDetector()
        assert detector._isDirectionConflict("expansion", "contraction") is True

    def test_isDirectionConflict_sameDirection(self):
        """测试相同方向不冲突。"""
        detector = ConflictDetector()
        assert detector._isDirectionConflict("expansion", "expansion") is False

    def test_isDirectionConflict_neutral(self):
        """测试 neutral 方向不参与冲突。"""
        detector = ConflictDetector()
        assert detector._isDirectionConflict("expansion", "neutral") is False
        assert detector._isDirectionConflict("neutral", "contraction") is False

    def test_isDirectionConflict_unclear(self):
        """测试 unclear 方向不参与冲突。"""
        detector = ConflictDetector()
        assert detector._isDirectionConflict("expansion", "unclear") is False

    def test_isDirectionConflict_empty(self):
        """测试空方向不冲突。"""
        detector = ConflictDetector()
        assert detector._isDirectionConflict("", "expansion") is False
        assert detector._isDirectionConflict(None, "expansion") is False

    def test_isDirectionConflict_increaseDecrease(self):
        """测试 increase vs decrease 视为冲突。"""
        detector = ConflictDetector()
        assert detector._isDirectionConflict("increase", "decrease") is True

    def test_isMagnitudeConflict_sameDirection_largeDiff(self):
        """测试同方向但幅度差异显著视为冲突。"""
        detector = ConflictDetector()
        signalA = _makeSignal(direction="expansion", meta={"magnitude": 100})
        signalB = _makeSignal(direction="expansion", meta={"magnitude": 1})

        assert detector._isMagnitudeConflict(signalA, signalB) is True

    def test_isMagnitudeConflict_sameDirection_smallDiff(self):
        """测试同方向且幅度差异不大不视为冲突。"""
        detector = ConflictDetector()
        signalA = _makeSignal(direction="expansion", meta={"magnitude": 100})
        signalB = _makeSignal(direction="expansion", meta={"magnitude": 80})

        assert detector._isMagnitudeConflict(signalA, signalB) is False

    def test_isMagnitudeConflict_differentDirection(self):
        """测试不同方向不视为幅度冲突（由 direction 冲突处理）。"""
        detector = ConflictDetector()
        signalA = _makeSignal(direction="expansion", meta={"magnitude": 100})
        signalB = _makeSignal(direction="contraction", meta={"magnitude": 1})

        assert detector._isMagnitudeConflict(signalA, signalB) is False

    def test_isMagnitudeConflict_noMagnitude(self):
        """测试无 magnitude 时不视为冲突。"""
        detector = ConflictDetector()
        signalA = _makeSignal(direction="expansion", meta={})
        signalB = _makeSignal(direction="expansion", meta={})

        assert detector._isMagnitudeConflict(signalA, signalB) is False

    def test_isTimingConflict_occurredForecasted(self):
        """测试 occurred vs forecasted 视为时点冲突。"""
        detector = ConflictDetector()
        signalA = _makeSignal(direction="expansion", meta={"timing": "occurred"})
        signalB = _makeSignal(direction="expansion", meta={"timing": "forecasted"})

        assert detector._isTimingConflict(signalA, signalB) is True

    def test_isTimingConflict_sameTiming(self):
        """测试相同时点不冲突。"""
        detector = ConflictDetector()
        signalA = _makeSignal(direction="expansion", meta={"timing": "occurred"})
        signalB = _makeSignal(direction="expansion", meta={"timing": "occurred"})

        assert detector._isTimingConflict(signalA, signalB) is False

    def test_isTimingConflict_differentDirection(self):
        """测试不同方向不视为时点冲突。"""
        detector = ConflictDetector()
        signalA = _makeSignal(direction="expansion", meta={"timing": "occurred"})
        signalB = _makeSignal(direction="contraction", meta={"timing": "forecasted"})

        assert detector._isTimingConflict(signalA, signalB) is False

    def test_detectPair_directionConflict(self):
        """测试检测方向冲突。"""
        detector = ConflictDetector()
        signalA = _makeSignal(direction="expansion", timestamp=datetime(2026, 6, 1, tzinfo=timezone.utc))
        signalB = _makeSignal(direction="contraction", timestamp=datetime(2026, 6, 2, tzinfo=timezone.utc))

        result = detector._detectPair(signalA, signalB)

        assert result is not None
        assert result[0] == "direction"
        assert 0.0 <= result[1] <= 1.0

    def test_detectPair_magnitudeConflict(self):
        """测试检测幅度冲突。"""
        detector = ConflictDetector()
        signalA = _makeSignal(
            direction="expansion",
            meta={"magnitude": 100},
            timestamp=datetime(2026, 6, 1, tzinfo=timezone.utc),
        )
        signalB = _makeSignal(
            direction="expansion",
            meta={"magnitude": 1},
            timestamp=datetime(2026, 6, 2, tzinfo=timezone.utc),
        )

        result = detector._detectPair(signalA, signalB)

        assert result is not None
        assert result[0] == "magnitude"

    def test_detectPair_noConflict(self):
        """测试无冲突返回 None。"""
        detector = ConflictDetector()
        signalA = _makeSignal(direction="expansion", timestamp=datetime(2026, 6, 1, tzinfo=timezone.utc))
        signalB = _makeSignal(direction="expansion", timestamp=datetime(2026, 6, 2, tzinfo=timezone.utc))

        result = detector._detectPair(signalA, signalB)
        assert result is None

    def test_detectPair_timeWindowExceeded(self):
        """测试超过时间窗口不检测。"""
        detector = ConflictDetector(timeWindowHours=1)
        signalA = _makeSignal(direction="expansion", timestamp=datetime(2026, 6, 1, tzinfo=timezone.utc))
        signalB = _makeSignal(direction="contraction", timestamp=datetime(2026, 6, 10, tzinfo=timezone.utc))

        result = detector._detectPair(signalA, signalB)
        assert result is None

    def test_calcDirectionSeverity(self):
        """测试方向冲突严重度计算。"""
        detector = ConflictDetector()
        signalA = _makeSignal(confidence=0.9)
        signalB = _makeSignal(confidence=0.5)

        severity = detector._calcDirectionSeverity(signalA, signalB)

        # base=1.0, avg_confidence=0.7, severity = 1.0 * (1 - 0.7*0.3) = 0.79
        assert 0.0 <= severity <= 1.0
        assert severity == pytest.approx(0.79, rel=0.01)

    def test_calcMagnitudeSeverity(self):
        """测试幅度冲突严重度计算。"""
        detector = ConflictDetector()
        signalA = _makeSignal(meta={"magnitude": 100})
        signalB = _makeSignal(meta={"magnitude": 1})

        severity = detector._calcMagnitudeSeverity(signalA, signalB)

        assert 0.0 <= severity <= 1.0

    def test_extractMagnitude_fromMagnitude(self):
        """测试从 magnitude 字段提取幅度。"""
        detector = ConflictDetector()
        signal = _makeSignal(meta={"magnitude": 50})

        assert detector._extractMagnitude(signal) == 50.0

    def test_extractMagnitude_fromValue(self):
        """测试从 value 字段提取幅度（降级）。"""
        detector = ConflictDetector()
        signal = _makeSignal(meta={"value": "30"})

        assert detector._extractMagnitude(signal) == 30.0

    def test_extractMagnitude_invalid(self):
        """测试无效幅度返回 None。"""
        detector = ConflictDetector()
        signal = _makeSignal(meta={"magnitude": "invalid"})

        assert detector._extractMagnitude(signal) is None

    def test_extractTiming(self):
        """测试时点信息提取。"""
        detector = ConflictDetector()
        signal = _makeSignal(meta={"timing": "occurred"})

        assert detector._extractTiming(signal) == "occurred"

    def test_groupByMetric(self):
        """测试按 metric 分组。"""
        detector = ConflictDetector()
        signals = [
            _makeSignal(signalId="s1", metric="HBM"),
            _makeSignal(signalId="s2", metric="HBM"),
            _makeSignal(signalId="s3", metric="CoWoS"),
        ]

        groups = detector._groupByMetric(signals)

        assert len(groups) == 2
        assert len(groups["HBM"]) == 2
        assert len(groups["CoWoS"]) == 1

    @pytest.mark.asyncio
    async def test_detectConflicts_noSignals(self):
        """测试无信号时的冲突检测。"""
        detector = ConflictDetector()

        with patch.object(detector, "_fetchRecentSignals", new=AsyncMock(return_value=[])):
            db = AsyncMock()
            result = await detector.detectConflicts(db)

            assert result["processed"] == 0
            assert result["conflictsDetected"] == 0


# =============================================================================
# hypothesesManager.py 测试
# =============================================================================
class TestHypothesesManager:
    """Competing Hypotheses 管理器测试。"""

    def test_init_defaultParams(self):
        """测试默认参数初始化。"""
        manager = HypothesesManager()
        assert manager.resolutionThreshold == DEFAULT_RESOLUTION_THRESHOLD
        assert manager.minEvidenceCount == DEFAULT_MIN_EVIDENCE_COUNT

    def test_groupByDirection(self):
        """测试按方向分组。"""
        manager = HypothesesManager()
        signals = [
            _makeSignal(signalId="s1", direction="expansion"),
            _makeSignal(signalId="s2", direction="expansion"),
            _makeSignal(signalId="s3", direction="contraction"),
        ]

        groups = manager._groupByDirection(signals)

        assert len(groups) == 2
        assert len(groups["expansion"]) == 2
        assert len(groups["contraction"]) == 1

    def test_buildStatement_expansion(self):
        """测试 expansion 方向的假设陈述构建。"""
        manager = HypothesesManager()
        event = _makeEvent(title="[NVIDIA] HBM supply")

        statement = manager._buildStatement("expansion", event)

        assert "加剧" in statement or "扩张" in statement

    def test_buildStatement_contraction(self):
        """测试 contraction 方向的假设陈述构建。"""
        manager = HypothesesManager()
        event = _makeEvent(title="[NVIDIA] HBM supply")

        statement = manager._buildStatement("contraction", event)

        assert "缓解" in statement or "收缩" in statement

    def test_buildHypotheses_singleDirection(self):
        """测试单一方向的假设构建。"""
        manager = HypothesesManager()
        event = _makeEvent()
        directionGroups = {
            "expansion": [
                _makeSignal(signalId="s1", direction="expansion", confidence=0.9),
                _makeSignal(signalId="s2", direction="expansion", confidence=0.8),
            ]
        }
        scoresMap = {
            "s1": _makeScore(signalId="s1", effectiveWeight=70.0),
            "s2": _makeScore(signalId="s2", effectiveWeight=60.0),
        }

        hypotheses = manager._buildHypotheses(directionGroups, scoresMap, event)

        assert len(hypotheses) == 1
        assert hypotheses[0]["direction"] == "expansion"
        assert hypotheses[0]["weight"] == pytest.approx(1.0)
        assert hypotheses[0]["evidenceCount"] == 2
        assert hypotheses[0]["status"] == "active"

    def test_buildHypotheses_multipleDirections(self):
        """测试多方向的假设构建（权重计算）。"""
        manager = HypothesesManager()
        event = _makeEvent()
        directionGroups = {
            "expansion": [
                _makeSignal(signalId="s1", direction="expansion", confidence=0.9),
                _makeSignal(signalId="s2", direction="expansion", confidence=0.8),
            ],
            "contraction": [
                _makeSignal(signalId="s3", direction="contraction", confidence=0.7),
            ],
        }
        scoresMap = {
            "s1": _makeScore(signalId="s1", effectiveWeight=80.0),
            "s2": _makeScore(signalId="s2", effectiveWeight=60.0),
            "s3": _makeScore(signalId="s3", effectiveWeight=40.0),
        }

        hypotheses = manager._buildHypotheses(directionGroups, scoresMap, event)

        assert len(hypotheses) == 2
        # expansion 总权重 = 80 + 60 = 140, contraction = 40, total = 180
        # expansion weight = 140/180 ≈ 0.778
        assert hypotheses[0]["direction"] == "expansion"
        assert hypotheses[0]["weight"] == pytest.approx(140 / 180, rel=1e-3)
        assert hypotheses[1]["direction"] == "contraction"
        assert hypotheses[1]["weight"] == pytest.approx(40 / 180, rel=1e-3)

    def test_markExpiredHypotheses(self):
        """测试标记过期假设。"""
        manager = HypothesesManager(hypothesisExpiryDays=1)
        oldTime = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
        recentTime = datetime.now(timezone.utc).isoformat()

        hypotheses = [
            {"id": "h1", "status": "active", "lastSupportedAt": oldTime},
            {"id": "h2", "status": "active", "lastSupportedAt": recentTime},
        ]

        manager._markExpiredHypotheses(hypotheses)

        assert hypotheses[0]["status"] == "expired"
        assert hypotheses[1]["status"] == "active"

    def test_checkResolution_meetsThreshold(self):
        """测试达到解决阈值的假设。"""
        manager = HypothesesManager(resolutionThreshold=0.7, minEvidenceCount=3)
        hypotheses = [
            {"id": "h1", "weight": 0.8, "evidenceCount": 5, "status": "active"},
            {"id": "h2", "weight": 0.2, "evidenceCount": 1, "status": "active"},
        ]

        result = manager._checkResolution(hypotheses)

        assert result is not None
        assert result["id"] == "h1"

    def test_checkResolution_belowThreshold(self):
        """测试未达到解决阈值。"""
        manager = HypothesesManager(resolutionThreshold=0.7, minEvidenceCount=3)
        hypotheses = [
            {"id": "h1", "weight": 0.6, "evidenceCount": 5, "status": "active"},
            {"id": "h2", "weight": 0.4, "evidenceCount": 3, "status": "active"},
        ]

        result = manager._checkResolution(hypotheses)
        assert result is None

    def test_checkResolution_insufficientEvidence(self):
        """测试证据数不足时不解决。"""
        manager = HypothesesManager(resolutionThreshold=0.7, minEvidenceCount=5)
        hypotheses = [
            {"id": "h1", "weight": 0.9, "evidenceCount": 2, "status": "active"},
        ]

        result = manager._checkResolution(hypotheses)
        assert result is None

    def test_checkResolution_noActiveHypotheses(self):
        """测试无 active 假设时不解决。"""
        manager = HypothesesManager()
        hypotheses = [
            {"id": "h1", "weight": 0.9, "evidenceCount": 5, "status": "expired"},
        ]

        result = manager._checkResolution(hypotheses)
        assert result is None

    def test_getHypotheses_empty(self):
        """测试从空事件获取假设。"""
        manager = HypothesesManager()
        event = _makeEvent(competingHypotheses=None)

        assert manager.getHypotheses(event) == []

    def test_getHypotheses_withData(self):
        """测试从事件获取假设列表。"""
        manager = HypothesesManager()
        hypothesesData = {
            "hypotheses": [
                {"id": "h1", "direction": "expansion", "weight": 0.7},
                {"id": "h2", "direction": "contraction", "weight": 0.3},
            ]
        }
        event = _makeEvent(competingHypotheses=hypothesesData)

        result = manager.getHypotheses(event)
        assert len(result) == 2

    def test_getDominantHypothesis(self):
        """测试获取主导假设。"""
        manager = HypothesesManager()
        hypothesesData = {
            "hypotheses": [
                {"id": "h1", "direction": "expansion", "weight": 0.7, "status": "active"},
                {"id": "h2", "direction": "contraction", "weight": 0.3, "status": "active"},
            ]
        }
        event = _makeEvent(competingHypotheses=hypothesesData)

        dominant = manager.getDominantHypothesis(event)
        assert dominant is not None
        assert dominant["id"] == "h1"

    def test_getDominantHypothesis_noActive(self):
        """测试无 active 假设时主导假设为 None。"""
        manager = HypothesesManager()
        hypothesesData = {
            "hypotheses": [
                {"id": "h1", "weight": 0.7, "status": "expired"},
            ]
        }
        event = _makeEvent(competingHypotheses=hypothesesData)

        assert manager.getDominantHypothesis(event) is None


# =============================================================================
# decayWorker.py 测试
# =============================================================================
class TestDecayWorker:
    """信号衰减 Worker 测试。"""

    def test_init_defaultParams(self):
        """测试默认参数初始化。"""
        worker = DecayWorker()
        assert worker.lookbackDays == DEFAULT_LOOKBACK_DAYS
        assert worker.batchSize == 1000
        assert 1 in worker.decayTau
        assert 2 in worker.decayTau
        assert 3 in worker.decayTau

    def test_calcDecayedWeight_tier1(self):
        """测试 Tier 1 信号的衰减计算。"""
        worker = DecayWorker()
        score = _makeScore(compositeScore=80.0, corroborationScore=50.0)
        signal = _makeSignal(timestamp=datetime.now(timezone.utc) - timedelta(hours=6))
        source = _makeSource(tier=1)
        now = datetime.now(timezone.utc)

        result = worker._calcDecayedWeight(score, signal, source, now)

        # Δt = 6h = 21600s, τ_tier1 = 43200s
        # decayFactor = exp(-21600/43200) = exp(-0.5) ≈ 0.6065
        # corroborationBoost = 1 + 0.5 * 50/100 = 1.25
        # effectiveWeight = 80 * 0.6065 * 1.25 / 100 ≈ 0.6065
        assert result > 0
        assert result < 1.0

    def test_calcDecayedWeight_tier3_faster(self):
        """测试 Tier 3 信号衰减更快。"""
        worker = DecayWorker()
        score = _makeScore(compositeScore=80.0, corroborationScore=0)
        signal = _makeSignal(timestamp=datetime.now(timezone.utc) - timedelta(hours=6))
        source = _makeSource(tier=3)
        now = datetime.now(timezone.utc)

        result = worker._calcDecayedWeight(score, signal, source, now)

        # Tier 3 τ=21600s, Δt=21600s, decayFactor = exp(-1) ≈ 0.368
        # effectiveWeight = 80 * 0.368 * 1.0 / 100 ≈ 0.294
        assert result < 0.4

    def test_calcDecayedWeight_noTimestamp(self):
        """测试无时间戳返回 0。"""
        worker = DecayWorker()
        score = _makeScore()
        # 直接构造 timestamp=None 的信号（绕过 _makeSignal 的默认值替换）
        signal = SimpleNamespace(
            signalId="sig-001",
            sourceId="src-001",
            timestamp=None,
            confidence=0.85,
        )
        source = _makeSource()
        now = datetime.now(timezone.utc)

        result = worker._calcDecayedWeight(score, signal, source, now)
        assert result == 0.0

    def test_calcDecayedWeight_withCorroborationBoost(self):
        """测试证据强化因子。"""
        worker = DecayWorker()
        # 高 corroborationScore
        scoreHigh = _makeScore(compositeScore=80.0, corroborationScore=100.0)
        # 低 corroborationScore
        scoreLow = _makeScore(compositeScore=80.0, corroborationScore=0.0)

        signal = _makeSignal(timestamp=datetime.now(timezone.utc))
        source = _makeSource(tier=1)
        now = datetime.now(timezone.utc)

        resultHigh = worker._calcDecayedWeight(scoreHigh, signal, source, now)
        resultLow = worker._calcDecayedWeight(scoreLow, signal, source, now)

        # 高 corroboration 应该有更高的 effectiveWeight
        assert resultHigh > resultLow

    def test_calcDecayedWeight_naiveTimestamp(self):
        """测试无时区信息的时间戳。"""
        worker = DecayWorker()
        score = _makeScore(compositeScore=80.0)
        # 无时区的时间戳
        naiveTimestamp = datetime.utcnow() - timedelta(hours=6)
        signal = _makeSignal(timestamp=naiveTimestamp)
        source = _makeSource(tier=1)
        now = datetime.now(timezone.utc)

        result = worker._calcDecayedWeight(score, signal, source, now)
        # 不应抛出异常
        assert result >= 0.0

    @pytest.mark.asyncio
    async def test_runDecay_noSignals(self):
        """测试无信号时的衰减。"""
        worker = DecayWorker()

        with patch.object(worker, "_fetchScoresForDecay", new=AsyncMock(return_value=[])):
            db = AsyncMock()
            result = await worker.runDecay(db)

            assert result["processed"] == 0
            assert result["updated"] == 0
            assert result["avgEffectiveWeight"] == 0.0

    @pytest.mark.asyncio
    async def test_runDecay_withSignals(self):
        """测试有信号时的衰减更新。"""
        worker = DecayWorker(batchSize=10)

        score = _makeScore(signalId="s1", compositeScore=80.0)
        signal = _makeSignal(signalId="s1", timestamp=datetime.now(timezone.utc) - timedelta(hours=6))
        source = _makeSource(tier=1)

        with patch.object(
            worker,
            "_fetchScoresForDecay",
            new=AsyncMock(return_value=[(score, signal, source)]),
        ):
            db = AsyncMock()
            db.execute = AsyncMock()
            db.flush = AsyncMock()

            result = await worker.runDecay(db)

            assert result["processed"] == 1
            assert result["updated"] == 1
            assert result["errors"] == 0
            assert result["avgEffectiveWeight"] > 0
            # 验证 UPDATE 语句被执行
            db.execute.assert_called()


# =============================================================================
# eventStateMachine.py 测试
# =============================================================================
class TestEventStateMachine:
    """事件状态机测试。"""

    def test_init_defaultParams(self):
        """测试默认参数初始化。"""
        sm = EventStateMachine()
        assert sm.consensusThreshold == DEFAULT_CONSENSUS_THRESHOLD
        assert sm.expiryDays == DEFAULT_EXPIRY_DAYS

    def test_isValidTransition_emergingToContested(self):
        """测试 emerging → contested 合法。"""
        sm = EventStateMachine()
        assert sm._isValidTransition(EventStatus.EMERGING, EventStatus.CONTESTED) is True

    def test_isValidTransition_contestedToResolved(self):
        """测试 contested → resolved 合法。"""
        sm = EventStateMachine()
        assert sm._isValidTransition(EventStatus.CONTESTED, EventStatus.RESOLVED) is True

    def test_isValidTransition_resolvedToContested(self):
        """测试 resolved → contested 非法（resolved 是终态）。"""
        sm = EventStateMachine()
        assert sm._isValidTransition(EventStatus.RESOLVED, EventStatus.CONTESTED) is False

    def test_isValidTransition_expiredToAny(self):
        """测试 expired → any 非法（expired 是终态）。"""
        sm = EventStateMachine()
        assert sm._isValidTransition(EventStatus.EXPIRED, EventStatus.EMERGING) is False
        assert sm._isValidTransition(EventStatus.EXPIRED, EventStatus.RESOLVED) is False

    def test_isValidTransition_sameStatus(self):
        """测试相同状态视为合法（无转换）。"""
        sm = EventStateMachine()
        assert sm._isValidTransition(EventStatus.EMERGING, EventStatus.EMERGING) is True

    def test_isExpired_oldEvent(self):
        """测试旧事件判定为过期。"""
        sm = EventStateMachine(expiryDays=7)
        event = _makeEvent(
            lastSignalAt=datetime.now(timezone.utc) - timedelta(days=10),
            status="emerging",
        )

        assert sm._isExpired(event) is True

    def test_isExpired_recentEvent(self):
        """测试近期事件不过期。"""
        sm = EventStateMachine(expiryDays=30)
        event = _makeEvent(
            lastSignalAt=datetime.now(timezone.utc) - timedelta(days=1),
            status="emerging",
        )

        assert sm._isExpired(event) is False

    def test_isExpired_resolvedEvent(self):
        """测试 resolved 状态事件不过期。"""
        sm = EventStateMachine(expiryDays=1)
        event = _makeEvent(
            lastSignalAt=datetime.now(timezone.utc) - timedelta(days=10),
            status="resolved",
        )

        assert sm._isExpired(event) is False

    def test_isExpired_noLastSignalAt(self):
        """测试无 lastSignalAt 的事件不过期。"""
        sm = EventStateMachine()
        event = _makeEvent(lastSignalAt=None)

        assert sm._isExpired(event) is False

    def test_onTransition_register(self):
        """测试回调注册。"""
        sm = EventStateMachine()

        async def callback(eventId, oldStatus, newStatus, context):
            pass

        sm.onTransition(callback)

        assert len(sm._transitionCallbacks) == 1

    @pytest.mark.asyncio
    async def test_notifyTransition_callsCallback(self):
        """测试回调被调用。"""
        sm = EventStateMachine()
        callback = AsyncMock()
        sm.onTransition(callback)

        await sm._notifyTransition("evt-001", "emerging", "contested", {"reason": "test"})

        callback.assert_called_once_with("evt-001", "emerging", "contested", {"reason": "test"})

    @pytest.mark.asyncio
    async def test_notifyTransition_callbackError_noRaise(self):
        """测试回调异常不抛出。"""
        sm = EventStateMachine()

        async def failingCallback(eventId, oldStatus, newStatus, context):
            raise ValueError("callback error")

        sm.onTransition(failingCallback)

        # 不应抛出异常
        await sm._notifyTransition("evt-001", "emerging", "contested", {})

    @pytest.mark.asyncio
    async def test_transition_eventNotFound(self):
        """测试事件不存在时的转换。"""
        sm = EventStateMachine()

        with patch("src.core.eventStateMachine.eventCrud") as mockCrud:
            mockCrud.getById = AsyncMock(return_value=None)
            db = AsyncMock()
            result = await sm.transition(db, eventId="nonexistent")

            assert result["error"] == "event_not_found"

    @pytest.mark.asyncio
    async def test_transition_invalidTransition(self):
        """测试非法状态转换。"""
        sm = EventStateMachine()
        event = _makeEvent(status="resolved")

        with patch("src.core.eventStateMachine.eventCrud") as mockCrud:
            mockCrud.getById = AsyncMock(return_value=event)
            db = AsyncMock()
            result = await sm.transition(db, eventId="evt-001", targetStatus="contested")

            assert result["transitioned"] is False
            assert "invalid_transition" in result["reason"]

    @pytest.mark.asyncio
    async def test_transition_sameStatus(self):
        """测试相同状态无转换。"""
        sm = EventStateMachine()
        event = _makeEvent(status="emerging")

        with patch("src.core.eventStateMachine.eventCrud") as mockCrud:
            mockCrud.getById = AsyncMock(return_value=event)
            db = AsyncMock()
            result = await sm.transition(db, eventId="evt-001", targetStatus="emerging")

            assert result["transitioned"] is False
            assert result["reason"] == "no_transition_needed"

    @pytest.mark.asyncio
    async def test_transition_toExpired(self):
        """测试转换到 expired 状态。"""
        sm = EventStateMachine()
        event = _makeEvent(status="emerging")

        with patch("src.core.eventStateMachine.eventCrud") as mockCrud:
            mockCrud.getById = AsyncMock(return_value=event)
            mockCrud.updateStatus = AsyncMock(return_value=True)
            db = AsyncMock()
            db.flush = AsyncMock()

            result = await sm.transition(db, eventId="evt-001", targetStatus="expired")

            assert result["transitioned"] is True
            assert result["newStatus"] == "expired"
            mockCrud.updateStatus.assert_called_once_with(db, "evt-001", "expired")

    @pytest.mark.asyncio
    async def test_determineTargetStatus_expired(self):
        """测试自动判定过期状态。"""
        sm = EventStateMachine(expiryDays=1)
        event = _makeEvent(
            status="emerging",
            lastSignalAt=datetime.now(timezone.utc) - timedelta(days=5),
        )

        db = AsyncMock()
        result = await sm._determineTargetStatus(db, event)

        assert result == "expired"


# =============================================================================
# webhookSender.py 测试
# =============================================================================
class TestWebhookSender:
    """Webhook 推送接口测试。"""

    def test_init_defaultParams(self):
        """测试默认参数初始化。"""
        sender = WebhookSender()
        assert sender.timeout == DEFAULT_TIMEOUT_SECONDS
        assert sender.maxRetries == DEFAULT_MAX_RETRIES

    def test_addSubscriber(self):
        """测试添加订阅者。"""
        sender = WebhookSender()
        initialCount = len(sender._subscribers)

        subscriber = WebhookSubscriber(
            name="test",
            url="https://example.com/webhook",
            events=["event_created"],
        )
        sender.addSubscriber(subscriber)

        assert len(sender._subscribers) == initialCount + 1

    def test_removeSubscriber(self):
        """测试移除订阅者。"""
        sender = WebhookSender()
        subscriber = WebhookSubscriber(
            name="test-remove",
            url="https://example.com/webhook",
            events=["event_created"],
        )
        sender.addSubscriber(subscriber)

        result = sender.removeSubscriber("test-remove")

        assert result is True
        assert all(s.name != "test-remove" for s in sender._subscribers)

    def test_removeSubscriber_notFound(self):
        """测试移除不存在的订阅者。"""
        sender = WebhookSender()
        result = sender.removeSubscriber("nonexistent")
        assert result is False

    def test_listSubscribers(self):
        """测试列出订阅者。"""
        sender = WebhookSender()
        subscriber = WebhookSubscriber(
            name="test-list",
            url="https://example.com/webhook",
            events=["event_created"],
            secret="secret",
        )
        sender.addSubscriber(subscriber)

        result = sender.listSubscribers()

        assert any(s["name"] == "test-list" for s in result)
        testSub = next(s for s in result if s["name"] == "test-list")
        assert testSub["hasSecret"] is True

    def test_signPayload(self):
        """测试 HMAC 签名。"""
        sender = WebhookSender()
        body = b'{"test": true}'
        secret = "test-secret"

        signature = sender._signPayload(body, secret)

        # HMAC-SHA256 返回 64 字符的 hex 字符串
        assert len(signature) == 64
        assert all(c in "0123456789abcdef" for c in signature)

    def test_signPayload_deterministic(self):
        """测试签名确定性。"""
        sender = WebhookSender()
        body = b'{"test": true}'
        secret = "test-secret"

        sig1 = sender._signPayload(body, secret)
        sig2 = sender._signPayload(body, secret)

        assert sig1 == sig2

    @pytest.mark.asyncio
    async def test_broadcast_noSubscribers(self):
        """测试无订阅者时的广播。"""
        sender = WebhookSender()
        # 清空订阅者
        sender._subscribers = []

        result = await sender._broadcast("event_created", {"test": True})

        assert result["totalSubscribers"] == 0
        assert result["success"] == 0

    @pytest.mark.asyncio
    async def test_broadcast_withSubscribers(self):
        """测试有订阅者时的广播。"""
        sender = WebhookSender()
        sender._subscribers = []

        subscriber = WebhookSubscriber(
            name="test-broadcast",
            url="https://example.com/webhook",
            events=["event_created"],
        )
        sender.addSubscriber(subscriber)

        # Mock _sendWithRetry
        with patch.object(
            sender,
            "_sendWithRetry",
            new=AsyncMock(return_value={"success": True, "statusCode": 200, "attempts": 1}),
        ):
            result = await sender._broadcast("event_created", {"test": True})

            assert result["totalSubscribers"] == 1
            assert result["success"] == 1

    @pytest.mark.asyncio
    async def test_notifyEventTransition_resolved(self):
        """测试 resolved 状态变更通知。"""
        sender = WebhookSender()
        sender._subscribers = []

        with patch.object(
            sender,
            "_broadcast",
            new=AsyncMock(return_value={"success": 1, "failed": 0}),
        ) as mockBroadcast:
            result = await sender.notifyEventTransition(
                "evt-001",
                "contested",
                "resolved",
                {"reason": "hypothesis_resolved"},
            )

            assert result["success"] == 1
            # 验证事件类型为 hypothesis_resolved
            callArgs = mockBroadcast.call_args
            assert callArgs[0][0] == "hypothesis_resolved"

    @pytest.mark.asyncio
    async def test_notifyEventTransition_expired(self):
        """测试 expired 状态变更通知。"""
        sender = WebhookSender()

        with patch.object(
            sender,
            "_broadcast",
            new=AsyncMock(return_value={"success": 1, "failed": 0}),
        ) as mockBroadcast:
            await sender.notifyEventTransition(
                "evt-001",
                "emerging",
                "expired",
                {"reason": "no_new_evidence"},
            )

            callArgs = mockBroadcast.call_args
            assert callArgs[0][0] == "event_expired"

    @pytest.mark.asyncio
    async def test_notifyEventTransition_contested(self):
        """测试 contested 状态变更通知。"""
        sender = WebhookSender()

        with patch.object(
            sender,
            "_broadcast",
            new=AsyncMock(return_value={"success": 1, "failed": 0}),
        ) as mockBroadcast:
            await sender.notifyEventTransition(
                "evt-001",
                "emerging",
                "contested",
                {"reason": "direction_conflict_detected"},
            )

            callArgs = mockBroadcast.call_args
            assert callArgs[0][0] == "event_transitioned"

    @pytest.mark.asyncio
    async def test_sendOnce_success(self):
        """测试单次推送成功。"""
        sender = WebhookSender()
        subscriber = WebhookSubscriber(
            name="test",
            url="https://example.com/webhook",
            events=["event_created"],
        )

        # Mock httpx.AsyncClient
        mockResponse = MagicMock()
        mockResponse.status_code = 200
        mockResponse.text = "OK"

        with patch("httpx.AsyncClient") as mockClient:
            mockClientInstance = AsyncMock()
            mockClientInstance.post = AsyncMock(return_value=mockResponse)
            mockClient.return_value.__aenter__ = AsyncMock(return_value=mockClientInstance)
            mockClient.return_value.__aexit__ = AsyncMock(return_value=None)

            result = await sender._sendOnce(subscriber, "event_created", {"test": True})

            assert result["success"] is True
            assert result["statusCode"] == 200

    @pytest.mark.asyncio
    async def test_sendOnce_4xxError(self):
        """测试 4xx 错误。"""
        sender = WebhookSender()
        subscriber = WebhookSubscriber(
            name="test",
            url="https://example.com/webhook",
            events=["event_created"],
        )

        mockResponse = MagicMock()
        mockResponse.status_code = 404
        mockResponse.text = "Not Found"

        with patch("httpx.AsyncClient") as mockClient:
            mockClientInstance = AsyncMock()
            mockClientInstance.post = AsyncMock(return_value=mockResponse)
            mockClient.return_value.__aenter__ = AsyncMock(return_value=mockClientInstance)
            mockClient.return_value.__aexit__ = AsyncMock(return_value=None)

            result = await sender._sendOnce(subscriber, "event_created", {"test": True})

            assert result["success"] is False
            assert result["statusCode"] == 404

    @pytest.mark.asyncio
    async def test_sendWithRetry_success_firstAttempt(self):
        """测试首次成功无需重试。"""
        sender = WebhookSender(maxRetries=3)
        subscriber = WebhookSubscriber(
            name="test",
            url="https://example.com/webhook",
            events=["event_created"],
        )

        with patch.object(
            sender,
            "_sendOnce",
            new=AsyncMock(return_value={"success": True, "statusCode": 200}),
        ):
            result = await sender._sendWithRetry(
                subscriber, "event_created", {"test": True}
            )

            assert result["success"] is True
            assert result["attempts"] == 1

    @pytest.mark.asyncio
    async def test_sendWithRetry_5xxThenSuccess(self):
        """测试 5xx 错误后重试成功。"""
        sender = WebhookSender(maxRetries=3, retryBaseDelay=0.01)
        subscriber = WebhookSubscriber(
            name="test",
            url="https://example.com/webhook",
            events=["event_created"],
        )

        callCount = [0]

        async def mockSendOnce(sub, eventType, payload):
            callCount[0] += 1
            if callCount[0] == 1:
                return {"success": False, "statusCode": 500}
            return {"success": True, "statusCode": 200}

        with patch.object(sender, "_sendOnce", new=mockSendOnce):
            result = await sender._sendWithRetry(
                subscriber, "event_created", {"test": True}
            )

            assert result["success"] is True
            assert result["attempts"] == 2

    @pytest.mark.asyncio
    async def test_sendWithRetry_4xxNoRetry(self):
        """测试 4xx 错误不重试。"""
        sender = WebhookSender(maxRetries=3, retryBaseDelay=0.01)
        subscriber = WebhookSubscriber(
            name="test",
            url="https://example.com/webhook",
            events=["event_created"],
        )

        with patch.object(
            sender,
            "_sendOnce",
            new=AsyncMock(return_value={"success": False, "statusCode": 400}),
        ):
            result = await sender._sendWithRetry(
                subscriber, "event_created", {"test": True}
            )

            assert result["success"] is False
            assert result["attempts"] == 1  # 4xx 不重试

    @pytest.mark.asyncio
    async def test_testSubscriber_notFound(self):
        """测试不存在的订阅者。"""
        sender = WebhookSender()
        result = await sender.testSubscriber("nonexistent")

        assert result["error"] == "subscriber_not_found"


# =============================================================================
# llmRouter.py 测试
# =============================================================================
class TestLlmRouter:
    """LLM 分层路由测试。"""

    def test_init_defaultParams(self):
        """测试默认参数初始化。"""
        router = LlmRouter()
        assert router.enableFallback is True
        assert TaskType.SIGNAL_EXTRACTION in router.taskModelMapping

    def test_init_customMapping(self):
        """测试自定义任务映射。"""
        customMapping = {TaskType.SIGNAL_EXTRACTION: ModelTier.LARGE}
        router = LlmRouter(taskModelMapping=customMapping)

        assert router.taskModelMapping[TaskType.SIGNAL_EXTRACTION] == ModelTier.LARGE

    def test_selectModelTier_extraction_tier3(self):
        """测试 Tier 3 信号提取路由到 small 模型。"""
        router = LlmRouter()
        tier = router._selectModelTier(TaskType.SIGNAL_EXTRACTION, sourceTier=3)
        assert tier == ModelTier.SMALL

    def test_selectModelTier_extraction_tier1(self):
        """测试 Tier 1 信号提取路由到 medium 模型。"""
        router = LlmRouter()
        tier = router._selectModelTier(TaskType.SIGNAL_EXTRACTION, sourceTier=1)
        assert tier == ModelTier.MEDIUM

    def test_selectModelTier_arbitration(self):
        """测试冲突仲裁路由到 large 模型。"""
        router = LlmRouter()
        tier = router._selectModelTier(TaskType.CONFLICT_ARBITRATION, sourceTier=None)
        assert tier == ModelTier.LARGE

    def test_selectModelTier_summary(self):
        """测试事件摘要路由到 medium 模型。"""
        router = LlmRouter()
        tier = router._selectModelTier(TaskType.EVENT_SUMMARY, sourceTier=None)
        assert tier == ModelTier.MEDIUM

    def test_buildFallbackChain_fromLarge(self):
        """测试从 large 开始的降级链。"""
        router = LlmRouter()
        chain = router._buildFallbackChain(ModelTier.LARGE)

        assert chain == [ModelTier.LARGE, ModelTier.MEDIUM, ModelTier.SMALL]

    def test_buildFallbackChain_fromMedium(self):
        """测试从 medium 开始的降级链。"""
        router = LlmRouter()
        chain = router._buildFallbackChain(ModelTier.MEDIUM)

        assert chain == [ModelTier.MEDIUM, ModelTier.SMALL]

    def test_buildFallbackChain_fromSmall(self):
        """测试从 small 开始的降级链（无降级）。"""
        router = LlmRouter()
        chain = router._buildFallbackChain(ModelTier.SMALL)

        assert chain == [ModelTier.SMALL]

    def test_calcCost_knownModel(self):
        """测试已知模型的成本计算。"""
        router = LlmRouter()
        cost = router._calcCost("gpt-4o-mini", 1000, 500)

        # gpt-4o-mini: input=0.00015, output=0.0006
        # cost = (1000/1000) * 0.00015 + (500/1000) * 0.0006 = 0.00015 + 0.0003 = 0.00045
        assert cost == pytest.approx(0.00045, rel=1e-3)

    def test_calcCost_unknownModel(self):
        """测试未知模型的成本计算（返回 0）。"""
        router = LlmRouter()
        cost = router._calcCost("unknown-model", 1000, 500)
        assert cost == 0.0

    def test_calcCost_mockModel(self):
        """测试 mock 模型的成本计算（应去除 mock 后缀）。"""
        router = LlmRouter()
        cost = router._calcCost("gpt-4o-mini (mock)", 1000, 500)
        assert cost > 0  # 应该按 gpt-4o-mini 计算

    def test_recordCost(self):
        """测试成本记录。"""
        router = LlmRouter()
        response = LLMResponse(
            content="test",
            model="gpt-4o-mini",
            usage={"prompt_tokens": 100, "completion_tokens": 50},
            durationMs=100,
        )

        router._recordCost(TaskType.SIGNAL_EXTRACTION, response)

        stats = router.getCostStats()
        assert "signal_extraction" in stats
        assert stats["signal_extraction"]["totalCalls"] == 1
        assert stats["signal_extraction"]["totalInputTokens"] == 100
        assert stats["signal_extraction"]["totalOutputTokens"] == 50

    def test_getRoutingPolicy(self):
        """测试获取路由策略。"""
        router = LlmRouter()
        policy = router.getRoutingPolicy()

        assert "taskModelMapping" in policy
        assert "tierModelMapping" in policy
        assert "enableFallback" in policy
        assert "availableModels" in policy
        assert "small" in policy["availableModels"]
        assert "medium" in policy["availableModels"]
        assert "large" in policy["availableModels"]

    def test_resetStats(self):
        """测试重置成本统计。"""
        router = LlmRouter()
        response = LLMResponse(
            content="test",
            model="gpt-4o-mini",
            usage={"prompt_tokens": 100, "completion_tokens": 50},
        )
        router._recordCost(TaskType.SIGNAL_EXTRACTION, response)

        router.resetStats()

        stats = router.getCostStats()
        assert len(stats) == 0

    @pytest.mark.asyncio
    async def test_route_success_noFallback(self):
        """测试路由成功无需降级。"""
        router = LlmRouter(enableFallback=False)

        mockResponse = LLMResponse(
            content="test response",
            model="gpt-4o",
            usage={"prompt_tokens": 100, "completion_tokens": 50},
            durationMs=200,
        )

        with patch("src.core.llmRouter.llmClient") as mockClient:
            mockClient.chat = AsyncMock(return_value=mockResponse)
            mockClient.isMockMode.return_value = False

            response = await router.route(
                taskType=TaskType.EVENT_SUMMARY,
                messages=[{"role": "user", "content": "test"}],
            )

            assert response.content == "test response"
            mockClient.chat.assert_called_once()

    @pytest.mark.asyncio
    async def test_route_withFallback_success(self):
        """测试路由带降级成功。"""
        router = LlmRouter(enableFallback=True)

        mockResponse = LLMResponse(
            content="test response",
            model="gpt-4o",
            usage={"prompt_tokens": 100, "completion_tokens": 50},
        )

        with patch("src.core.llmRouter.llmClient") as mockClient:
            mockClient.chat = AsyncMock(return_value=mockResponse)
            mockClient.isMockMode.return_value = False

            response = await router.route(
                taskType=TaskType.CONFLICT_ARBITRATION,
                messages=[{"role": "user", "content": "test"}],
            )

            assert response.content == "test response"

    @pytest.mark.asyncio
    async def test_route_fallback_triggered(self):
        """测试大模型失败降级到小模型。"""
        router = LlmRouter(enableFallback=True)

        mockResponse = LLMResponse(
            content="fallback response",
            model="gpt-4o-mini",
            usage={"prompt_tokens": 50, "completion_tokens": 20},
        )

        callCount = [0]

        async def mockChat(**kwargs):
            callCount[0] += 1
            if callCount[0] == 1:
                # 第一次调用 large 模型失败
                raise Exception("large model timeout")
            # 第二次调用 medium 模型成功
            return mockResponse

        with patch("src.core.llmRouter.llmClient") as mockClient:
            mockClient.chat = mockChat
            mockClient.isMockMode.return_value = False

            response = await router.route(
                taskType=TaskType.CONFLICT_ARBITRATION,
                messages=[{"role": "user", "content": "test"}],
            )

            assert response.content == "fallback response"
            assert callCount[0] == 2  # 调用了 2 次

    @pytest.mark.asyncio
    async def test_route_allFallbacksFailed(self):
        """测试所有降级都失败。"""
        router = LlmRouter(enableFallback=True)

        async def mockChat(**kwargs):
            raise Exception("all models failed")

        with patch("src.core.llmRouter.llmClient") as mockClient:
            mockClient.chat = mockChat
            mockClient.isMockMode.return_value = False

            with pytest.raises(Exception, match="all models failed"):
                await router.route(
                    taskType=TaskType.CONFLICT_ARBITRATION,
                    messages=[{"role": "user", "content": "test"}],
                )

    @pytest.mark.asyncio
    async def test_routeExtraction_tier3(self):
        """测试 Tier 3 信号提取路由到 small 模型。"""
        router = LlmRouter(enableFallback=False)

        mockResponse = LLMResponse(
            content='{"signals": []}',
            model="gpt-4o-mini",
            usage={"prompt_tokens": 100, "completion_tokens": 50},
        )

        with patch("src.core.llmRouter.llmClient") as mockClient:
            mockClient.chat = AsyncMock(return_value=mockResponse)
            mockClient.isMockMode.return_value = False

            response = await router.routeExtraction(
                messages=[{"role": "user", "content": "test"}],
                sourceTier=3,
            )

            # 验证调用时 tier=SMALL
            callArgs = mockClient.chat.call_args
            assert callArgs.kwargs["tier"] == ModelTier.SMALL

    @pytest.mark.asyncio
    async def test_routeArbitration(self):
        """测试冲突仲裁路由。"""
        router = LlmRouter(enableFallback=False)

        mockResponse = LLMResponse(
            content='{"resolution": "signal_a_wins"}',
            model="gpt-4o",
            usage={"prompt_tokens": 200, "completion_tokens": 100},
        )

        with patch("src.core.llmRouter.llmClient") as mockClient:
            mockClient.chat = AsyncMock(return_value=mockResponse)
            mockClient.isMockMode.return_value = False

            response = await router.routeArbitration(
                messages=[{"role": "user", "content": "test"}],
            )

            callArgs = mockClient.chat.call_args
            assert callArgs.kwargs["tier"] == ModelTier.LARGE
