"""
T1.12 单元测试 — Schema 验证 (schemas/)

测试内容：
  - ExtractedSignal 字段验证（direction/signalType/magnitude 枚举）
  - ExtractRequest 必填字段校验
  - ExtractResult 结构
  - DedupResult / BatchDedupResult / DedupStats
  - EventResponse / ConflictResponse
"""

from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from src.schemas.signal import (
    ExtractRequest,
    ExtractedSignal,
    ExtractResult,
    BatchExtractResult,
)
from src.schemas.dedup import DedupResult, BatchDedupResult, DedupStats
from src.schemas.event import EventResponse, EventStats
from src.schemas.conflict import ConflictResponse, ConflictStats, ResolveRequest


class TestExtractedSignal:
    """ExtractedSignal Schema 测试。"""

    def _validData(self):
        """返回有效的信号数据。"""
        return {
            "company": "NVIDIA",
            "metric": "HBM3E 量产",
            "direction": "expansion",
            "confidence": 0.85,
            "signalType": "supply",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    def test_validSignal(self):
        """测试有效信号可正常创建。"""
        signal = ExtractedSignal(**self._validData())
        assert signal.company == "NVIDIA"
        assert signal.direction == "expansion"
        assert signal.confidence == 0.85

    def test_invalidDirection(self):
        """测试无效 direction 字段被拒绝。"""
        data = self._validData()
        data["direction"] = "invalid_direction"
        with pytest.raises(ValidationError):
            ExtractedSignal(**data)

    def test_invalidSignalType(self):
        """测试无效 signalType 字段被拒绝。"""
        data = self._validData()
        data["signalType"] = "invalid_type"
        with pytest.raises(ValidationError):
            ExtractedSignal(**data)

    def test_invalidMagnitude(self):
        """测试无效 magnitude 字段被拒绝。"""
        data = self._validData()
        data["magnitude"] = "extreme"
        with pytest.raises(ValidationError):
            ExtractedSignal(**data)

    def test_validMagnitude(self):
        """测试有效 magnitude 值被接受。"""
        for mag in ("low", "medium", "high", None):
            data = self._validData()
            data["magnitude"] = mag
            signal = ExtractedSignal(**data)
            assert signal.magnitude == mag

    def test_confidenceRange(self):
        """测试 confidence 超出范围被拒绝。"""
        data = self._validData()
        data["confidence"] = 1.5
        with pytest.raises(ValidationError):
            ExtractedSignal(**data)

        data["confidence"] = -0.1
        with pytest.raises(ValidationError):
            ExtractedSignal(**data)

    def test_optionalFields(self):
        """测试可选字段默认值。"""
        signal = ExtractedSignal(**self._validData())
        assert signal.value is None
        assert signal.region is None
        assert signal.entities == []
        assert signal.tags == []

    def test_missingRequiredField(self):
        """测试缺少必填字段被拒绝。"""
        data = self._validData()
        del data["company"]
        with pytest.raises(ValidationError):
            ExtractedSignal(**data)


class TestExtractRequest:
    """ExtractRequest Schema 测试。"""

    def test_validRequest(self):
        """测试有效请求可正常创建。"""
        req = ExtractRequest(
            sourceId="src_001",
            text="NVIDIA announces HBM3E production",
        )
        assert req.sourceId == "src_001"
        assert req.tier == 2  # 默认值

    def test_missingSourceId(self):
        """测试缺少 sourceId 被拒绝。"""
        with pytest.raises(ValidationError):
            ExtractRequest(text="some text")

    def test_emptyText(self):
        """测试空文本被拒绝。"""
        with pytest.raises(ValidationError):
            ExtractRequest(sourceId="src_001", text="")

    def test_tierRange(self):
        """测试 tier 超出范围被拒绝。"""
        with pytest.raises(ValidationError):
            ExtractRequest(sourceId="src_001", text="text", tier=0)
        with pytest.raises(ValidationError):
            ExtractRequest(sourceId="src_001", text="text", tier=4)


class TestExtractResult:
    """ExtractResult Schema 测试。"""

    def test_defaultValues(self):
        """测试默认值。"""
        result = ExtractResult(
            sourceId="src_001",
            extractionModel="gpt-4o",
        )
        assert result.signalCount == 0
        assert result.signals == []
        assert result.dedupStats is None

    def test_withDedupStats(self):
        """测试带去重统计的结果。"""
        result = ExtractResult(
            sourceId="src_001",
            extractionModel="gpt-4o",
            dedupStats={"inserted": 3, "duplicates": 1},
        )
        assert result.dedupStats["inserted"] == 3


class TestBatchExtractResult:
    """BatchExtractResult Schema 测试。"""

    def test_defaultValues(self):
        """测试默认值。"""
        result = BatchExtractResult()
        assert result.processed == 0
        assert result.totalSignals == 0
        assert result.errors == 0
        assert result.details == []


class TestDedupSchemas:
    """去重相关 Schema 测试。"""

    def test_dedupResult_inserted(self):
        """测试 DedupResult (无重复/已插入)。"""
        result = DedupResult(
            isDuplicate=False,
            similarity=0.0,
            newSignalId="sig_001",
        )
        assert result.isDuplicate is False
        assert result.newSignalId == "sig_001"

    def test_dedupResult_duplicate(self):
        """测试 DedupResult (重复)。"""
        result = DedupResult(
            isDuplicate=True,
            similarity=0.95,
            duplicateOf="sig_000",
        )
        assert result.isDuplicate is True
        assert result.duplicateOf == "sig_000"

    def test_batchDedupResult(self):
        """测试 BatchDedupResult。"""
        result = BatchDedupResult(
            total=5,
            inserted=3,
            duplicates=2,
            errors=0,
        )
        assert result.total == 5
        assert result.inserted == 3

    def test_dedupStats(self):
        """测试 DedupStats。"""
        stats = DedupStats(
            totalSignals=100,
            signalsWithEmbedding=80,
            duplicateRate=0.2,
        )
        assert stats.totalSignals == 100
        assert stats.duplicateRate == 0.2


class TestEventConflictSchemas:
    """事件和冲突 Schema 测试。"""

    def test_eventStats(self):
        """测试 EventStats。"""
        stats = EventStats(
            total=10,
            byStatus={"emerging": 5, "contested": 3, "resolved": 2},
            avgScore=75.5,
        )
        assert stats.total == 10
        assert stats.avgScore == 75.5

    def test_conflictStats(self):
        """测试 ConflictStats。"""
        stats = ConflictStats(
            total=5,
            unresolved=3,
            resolved=2,
            byType={"direction": 3, "magnitude": 2},
        )
        assert stats.total == 5
        assert stats.unresolved == 3

    def test_resolveRequest(self):
        """测试 ResolveRequest。"""
        req = ResolveRequest(
            resolution="resolved",
            note="经核实，方向一致",
        )
        assert req.resolution == "resolved"
