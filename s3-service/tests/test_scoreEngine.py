"""
T1.12 单元测试 — 评分引擎 (scoreEngine.py)

测试内容：
  - _calcAuthorityScore: 权威性评分计算
  - _calcFreshnessScore: 时效性评分计算（含 tier 分层衰减）
  - _calcSpecificityScore: 具体性评分计算
  - _calcExtractionScore: 提取置信度评分
  - _calcEffectiveWeight: 有效权重计算
  - 综合分计算逻辑
  - 衰减行为验证
"""

from datetime import datetime, timezone, timedelta
from unittest.mock import MagicMock

import pytest

from src.core.scoreEngine import ScoreEngine, ScoreResult


class TestScoreEngineInit:
    """评分引擎初始化测试。"""

    def test_init(self):
        """测试引擎初始化。"""
        engine = ScoreEngine()
        assert engine.weightAuthority == 0.25
        assert engine.weightFreshness == 0.20
        assert engine.weightSpecificity == 0.15
        assert engine.weightCorroboration == 0.20
        assert engine.weightConflict == 0.10
        assert engine.weightExtraction == 0.10

    def test_decayTau(self):
        """测试衰减时间常数。"""
        engine = ScoreEngine()
        assert engine.decayTau[1] == 43200   # 12h
        assert engine.decayTau[2] == 86400   # 24h
        assert engine.decayTau[3] == 21600   # 6h


class TestAuthorityScore:
    """权威性评分测试。"""

    def test_noneSource(self):
        """测试 source 为 None 时返回默认值。"""
        engine = ScoreEngine()
        score = engine._calcAuthorityScore(None)
        assert score == 50.0

    def test_normalSource(self):
        """测试正常 source 的权威性计算。"""
        engine = ScoreEngine()
        source = MagicMock()
        source.authorityScore = 0.9
        source.reliabilityScore = 0.8
        score = engine._calcAuthorityScore(source)
        assert score == pytest.approx(72.0)  # 0.9 * 0.8 * 100

    def test_missingScores(self):
        """测试 source 缺少评分字段时使用默认值。"""
        engine = ScoreEngine()
        source = MagicMock()
        source.authorityScore = None
        source.reliabilityScore = None
        score = engine._calcAuthorityScore(source)
        assert score == pytest.approx(49.0)  # 0.7 * 0.7 * 100


class TestFreshnessScore:
    """时效性评分测试。"""

    def test_now(self):
        """测试当前时间的时效性评分接近 100。"""
        engine = ScoreEngine()
        now = datetime.now(timezone.utc)
        score = engine._calcFreshnessScore(now, tier=1)
        assert score > 99.0

    def test_oldTimestamp(self):
        """测试很久以前的时间时效性评分接近 0。"""
        engine = ScoreEngine()
        old = datetime.now(timezone.utc) - timedelta(days=30)
        score = engine._calcFreshnessScore(old, tier=1)
        assert score < 1.0

    def test_tierDecay(self):
        """测试不同 tier 的衰减速率不同。"""
        engine = ScoreEngine()
        past = datetime.now(timezone.utc) - timedelta(hours=6)

        score1 = engine._calcFreshnessScore(past, tier=1)  # tau=12h
        score2 = engine._calcFreshnessScore(past, tier=2)  # tau=24h
        score3 = engine._calcFreshnessScore(past, tier=3)  # tau=6h

        # tier 3 衰减最快（tau 最小），分数最低
        assert score3 < score1 < score2

    def test_noneTimestamp(self):
        """测试 timestamp 为 None 时返回 0。"""
        engine = ScoreEngine()
        score = engine._calcFreshnessScore(None, tier=1)
        assert score == 0.0

    def test_naiveTimestamp(self):
        """测试无时区的 timestamp 被正确处理。"""
        engine = ScoreEngine()
        naive = datetime.utcnow() - timedelta(hours=1)
        score = engine._calcFreshnessScore(naive, tier=1)
        assert 0 < score <= 100

    def test_scoreRange(self):
        """测试评分始终在 0-100 范围内。"""
        engine = ScoreEngine()
        for hours in [0, 1, 6, 12, 24, 48, 168]:
            ts = datetime.now(timezone.utc) - timedelta(hours=hours)
            score = engine._calcFreshnessScore(ts, tier=1)
            assert 0.0 <= score <= 100.0


class TestSpecificityScore:
    """具体性评分测试。"""

    def test_fullSpecificity(self):
        """测试所有字段都存在时满分。"""
        engine = ScoreEngine()
        signal = MagicMock()
        signal.company = "NVIDIA"
        signal.region = "US"
        signal.meta = {
            "value": "shortage",
            "magnitude": "severe",
            "entities": ["HBM3", "HBM3E"],
        }
        score = engine._calcSpecificityScore(signal)
        assert score == 100.0  # 30+25+15+15+15

    def test_unknownCompany(self):
        """测试 company 为 Unknown 时不加分。"""
        engine = ScoreEngine()
        signal = MagicMock()
        signal.company = "Unknown"
        signal.region = None
        signal.meta = {}
        score = engine._calcSpecificityScore(signal)
        assert score == 0.0

    def test_partialFields(self):
        """测试部分字段存在。"""
        engine = ScoreEngine()
        signal = MagicMock()
        signal.company = "AMD"
        signal.region = "US"
        signal.meta = {"value": "expansion"}
        score = engine._calcSpecificityScore(signal)
        assert score == 70.0  # 30 (company) + 25 (value) + 15 (region)


class TestExtractionScore:
    """提取置信度评分测试。"""

    def test_normalConfidence(self):
        """测试正常 confidence 值。"""
        engine = ScoreEngine()
        signal = MagicMock()
        signal.confidence = 0.85
        score = engine._calcExtractionScore(signal)
        assert score == 85.0

    def test_noneConfidence(self):
        """测试 confidence 为 None 时使用默认值。"""
        engine = ScoreEngine()
        signal = MagicMock()
        signal.confidence = None
        score = engine._calcExtractionScore(signal)
        assert score == 50.0  # 0.5 * 100


class TestEffectiveWeight:
    """有效权重计算测试。"""

    def test_now(self):
        """测试当前时间的有效权重等于综合分。"""
        engine = ScoreEngine()
        now = datetime.now(timezone.utc)
        weight = engine._calcEffectiveWeight(80.0, now, tier=1)
        assert weight == pytest.approx(80.0, rel=0.01)

    def test_decay(self):
        """测试随时间衰减。"""
        engine = ScoreEngine()
        past = datetime.now(timezone.utc) - timedelta(hours=12)
        weight = engine._calcEffectiveWeight(80.0, past, tier=1)
        # tau=43200s=12h, 12h 后衰减为 e^(-1) ≈ 0.368
        assert weight < 80.0 * 0.5
        assert weight > 80.0 * 0.2

    def test_noneTimestamp(self):
        """测试 timestamp 为 None 时返回 0。"""
        engine = ScoreEngine()
        weight = engine._calcEffectiveWeight(80.0, None, tier=1)
        assert weight == 0.0


class TestCompositeScore:
    """综合分计算测试。"""

    def test_weightSum(self):
        """测试权重总和为 1.0。"""
        engine = ScoreEngine()
        total = (
            engine.weightAuthority
            + engine.weightFreshness
            + engine.weightSpecificity
            + engine.weightCorroboration
            + engine.weightConflict
            + engine.weightExtraction
        )
        assert abs(total - 1.0) < 0.001

    def test_compositeRange(self):
        """测试综合分计算结果在合理范围。"""
        engine = ScoreEngine()
        # 模拟所有维度都是 80 分
        composite = (
            engine.weightAuthority * 80
            + engine.weightFreshness * 80
            + engine.weightSpecificity * 80
            + engine.weightCorroboration * 80
            + engine.weightConflict * 80
            + engine.weightExtraction * 80
        )
        assert composite == pytest.approx(80.0)
