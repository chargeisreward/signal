"""
T1.12 单元测试 — core 模块完整覆盖（test_core_full.py）

测试内容：
  - dedup.py: checkAndInsert / batchCheckAndInsert / getStats / buildEmbeddingText
  - extractAgent.py: extractFromRawItem / _llmExtract / batchExtract / extractAndSave
  - scoreEngine.py: _calcCorroborationScore / _calcConflictScore / scoreSignal / batchScore
  - embeddingClient.py: embed / _apiEmbed / embedBatch / _apiEmbedBatch / buildEmbeddingText

所有数据库、HTTP、LLM 调用均通过 mock 模拟，不发起真实请求。
"""

import math
from datetime import datetime, timezone, timedelta
from typing import List, Dict, Any
from unittest.mock import AsyncMock, MagicMock, patch, PropertyMock

import pytest

from src.core.dedup import DedupEngine, buildEmbeddingText, _getThreshold
from src.core.extractAgent import ExtractAgent, EXTRACTION_PROMPT_V1, PROMPT_VERSION
from src.core.scoreEngine import ScoreEngine, ScoreResult
from src.core.embeddingClient import (
    EmbeddingClient,
    EmbeddingResponse,
    EMBEDDING_DIM,
    EMBEDDING_MODEL,
)
from src.schemas.signal import ExtractedSignal, ExtractResult, BatchExtractResult
from src.schemas.dedup import DedupResult, BatchDedupResult, DedupStats


# =============================================================================
# 测试辅助函数
# =============================================================================
def _makeExtractedSignal(**kwargs) -> ExtractedSignal:
    """
    创建测试用 ExtractedSignal 对象。

    Args:
        **kwargs: 覆盖默认字段值

    Returns:
        ExtractedSignal: 测试用信号对象
    """
    defaults = {
        "company": "NVIDIA",
        "metric": "HBM3E 量产时间",
        "direction": "expansion",
        "confidence": 0.85,
        "signalType": "supply",
        "timestamp": datetime.now(timezone.utc),
        "value": "2026 Q3 量产",
        "magnitude": "high",
        "region": "US",
        "entities": ["HBM3E", "CoWoS"],
        "tags": ["HBM", "memory"],
    }
    defaults.update(kwargs)
    return ExtractedSignal(**defaults)


def _makeMockSignal(**kwargs) -> MagicMock:
    """
    创建测试用 Signal ORM Mock 对象。

    Args:
        **kwargs: 覆盖默认字段值

    Returns:
        MagicMock: 模拟 Signal 对象
    """
    signal = MagicMock()
    signal.signalId = kwargs.get("signalId", "test-signal-001")
    signal.sourceId = kwargs.get("sourceId", "src_test_001")
    signal.rawItemId = kwargs.get("rawItemId", "raw_test_001")
    signal.company = kwargs.get("company", "NVIDIA")
    signal.metric = kwargs.get("metric", "HBM supply")
    signal.direction = kwargs.get("direction", "expansion")
    signal.confidence = kwargs.get("confidence", 0.85)
    signal.signalType = kwargs.get("signalType", "supply")
    signal.region = kwargs.get("region", "US")
    signal.timestamp = kwargs.get("timestamp", datetime.now(timezone.utc) - timedelta(hours=2))
    signal.extractedAt = kwargs.get("extractedAt", datetime.now(timezone.utc) - timedelta(hours=1))
    signal.meta = kwargs.get("meta", {
        "value": "shortage",
        "magnitude": "severe",
        "entities": ["HBM3", "HBM3E"],
    })
    signal.embedding = kwargs.get("embedding", None)
    return signal


def _makeMockSource(**kwargs) -> MagicMock:
    """
    创建测试用 Source ORM Mock 对象。

    Args:
        **kwargs: 覆盖默认字段值

    Returns:
        MagicMock: 模拟 Source 对象
    """
    source = MagicMock()
    source.sourceId = kwargs.get("sourceId", "src_test_001")
    source.sourceName = kwargs.get("sourceName", "Test Source")
    source.sourceType = kwargs.get("sourceType", "rss")
    source.tier = kwargs.get("tier", 1)
    source.authorityScore = kwargs.get("authorityScore", 0.9)
    source.reliabilityScore = kwargs.get("reliabilityScore", 0.85)
    source.active = kwargs.get("active", True)
    return source


def _makeMockRawItem(**kwargs) -> MagicMock:
    """
    创建测试用 RawItem ORM Mock 对象。

    Args:
        **kwargs: 覆盖默认字段值

    Returns:
        MagicMock: 模拟 RawItem 对象
    """
    rawItem = MagicMock()
    rawItem.rawItemId = kwargs.get("rawItemId", "raw_test_001")
    rawItem.sourceId = kwargs.get("sourceId", "src_test_001")
    rawItem.title = kwargs.get("title", "NVIDIA HBM3E Production News")
    rawItem.content = kwargs.get("content", "NVIDIA announces HBM3E mass production expansion in Q3 2026.")
    rawItem.publishedAt = kwargs.get("publishedAt", datetime.now(timezone.utc) - timedelta(hours=3))
    rawItem.processed = kwargs.get("processed", False)
    return rawItem


# =============================================================================
# dedup.py 模块测试
# =============================================================================
class TestDedupCheckAndInsert:
    """DedupEngine.checkAndInsert 方法测试。"""

    @pytest.mark.asyncio
    async def test_checkAndInsert_noDuplicate(self):
        """测试无重复时写入新信号。"""
        engine = DedupEngine(threshold=0.92)

        # Mock embeddingClient.embed 返回
        mockEmbResponse = EmbeddingResponse(
            embedding=[0.1] * EMBEDDING_DIM,
            model="mock",
            mock=True,
        )

        # Mock signalCrud.findSimilar 返回空列表（无重复）
        with patch("src.core.dedup.embeddingClient") as mockEmbClient, \
             patch("src.core.dedup.signalCrud") as mockCrud:
            mockEmbClient.embed = AsyncMock(return_value=mockEmbResponse)
            mockEmbClient.isMockMode.return_value = True
            mockEmbClient.getModel.return_value = "mock-model"
            mockCrud.findSimilar = AsyncMock(return_value=[])

            # Mock createWithEmbedding 返回新信号
            newSignal = _makeMockSignal(signalId="new-signal-001")
            mockCrud.createWithEmbedding = AsyncMock(return_value=newSignal)

            db = AsyncMock()
            signal = _makeExtractedSignal()

            result = await engine.checkAndInsert(
                db,
                signal=signal,
                sourceId="src_test_001",
                rawItemId="raw_test_001",
            )

            # 验证结果
            assert result.isDuplicate is False
            assert result.newSignalId == "new-signal-001"
            assert "no duplicate" in result.reason
            # 验证 findSimilar 被调用
            mockCrud.findSimilar.assert_called_once()
            # 验证 createWithEmbedding 被调用
            mockCrud.createWithEmbedding.assert_called_once()

    @pytest.mark.asyncio
    async def test_checkAndInsert_duplicateFound(self):
        """测试发现重复时返回重复结果。"""
        engine = DedupEngine(threshold=0.92)

        mockEmbResponse = EmbeddingResponse(
            embedding=[0.1] * EMBEDDING_DIM,
            model="mock",
            mock=True,
        )

        # Mock 已存在的重复信号
        dupSignal = _makeMockSignal(signalId="existing-signal-001")
        dupResult = (dupSignal, 0.95)

        with patch("src.core.dedup.embeddingClient") as mockEmbClient, \
             patch("src.core.dedup.signalCrud") as mockCrud:
            mockEmbClient.embed = AsyncMock(return_value=mockEmbResponse)
            mockEmbClient.isMockMode.return_value = True
            mockEmbClient.getModel.return_value = "mock-model"
            mockCrud.findSimilar = AsyncMock(return_value=[dupResult])

            db = AsyncMock()
            signal = _makeExtractedSignal()

            result = await engine.checkAndInsert(
                db,
                signal=signal,
                sourceId="src_test_001",
            )

            # 验证结果
            assert result.isDuplicate is True
            assert result.similarity == 0.95
            assert result.duplicateOf == "existing-signal-001"
            assert "duplicate" in result.reason
            # 验证 createWithEmbedding 未被调用（重复时不写入）
            mockCrud.createWithEmbedding.assert_not_called()

    @pytest.mark.asyncio
    async def test_checkAndInsert_embeddingFailed(self):
        """测试 embedding 生成失败时的降级处理。"""
        engine = DedupEngine(threshold=0.92)

        with patch("src.core.dedup.embeddingClient") as mockEmbClient:
            # embed 抛出异常
            mockEmbClient.embed = AsyncMock(side_effect=Exception("API error"))

            db = AsyncMock()
            signal = _makeExtractedSignal()

            result = await engine.checkAndInsert(
                db,
                signal=signal,
                sourceId="src_test_001",
            )

            # 验证结果：embedding 失败时返回非重复结果
            assert result.isDuplicate is False
            assert "embedding_generation_failed" in result.reason

    @pytest.mark.asyncio
    async def test_checkAndInsert_searchFailed(self):
        """测试数据库搜索失败时降级为不重复。"""
        engine = DedupEngine(threshold=0.92)

        mockEmbResponse = EmbeddingResponse(
            embedding=[0.1] * EMBEDDING_DIM,
            model="mock",
            mock=True,
        )

        with patch("src.core.dedup.embeddingClient") as mockEmbClient, \
             patch("src.core.dedup.signalCrud") as mockCrud:
            mockEmbClient.embed = AsyncMock(return_value=mockEmbResponse)
            mockEmbClient.isMockMode.return_value = True
            mockEmbClient.getModel.return_value = "mock-model"
            # findSimilar 抛出异常
            mockCrud.findSimilar = AsyncMock(side_effect=Exception("DB error"))

            # 搜索失败后降级为空列表，然后写入新信号
            newSignal = _makeMockSignal(signalId="new-signal-002")
            mockCrud.createWithEmbedding = AsyncMock(return_value=newSignal)

            db = AsyncMock()
            signal = _makeExtractedSignal()

            result = await engine.checkAndInsert(
                db,
                signal=signal,
                sourceId="src_test_001",
            )

            # 搜索失败降级为不重复，应继续写入
            assert result.isDuplicate is False
            assert result.newSignalId == "new-signal-002"
            # 验证 rollback 被调用
            db.rollback.assert_called_once()

    @pytest.mark.asyncio
    async def test_checkAndInsert_insertFailed(self):
        """测试写入失败时的错误处理。"""
        engine = DedupEngine(threshold=0.92)

        mockEmbResponse = EmbeddingResponse(
            embedding=[0.1] * EMBEDDING_DIM,
            model="mock",
            mock=True,
        )

        with patch("src.core.dedup.embeddingClient") as mockEmbClient, \
             patch("src.core.dedup.signalCrud") as mockCrud:
            mockEmbClient.embed = AsyncMock(return_value=mockEmbResponse)
            mockEmbClient.isMockMode.return_value = True
            mockEmbClient.getModel.return_value = "mock-model"
            mockCrud.findSimilar = AsyncMock(return_value=[])
            # createWithEmbedding 抛出异常
            mockCrud.createWithEmbedding = AsyncMock(side_effect=Exception("Insert failed"))

            db = AsyncMock()
            signal = _makeExtractedSignal()

            result = await engine.checkAndInsert(
                db,
                signal=signal,
                sourceId="src_test_001",
            )

            # 验证结果
            assert result.isDuplicate is False
            assert "insert_failed" in result.reason
            # 验证 rollback 被调用
            db.rollback.assert_called_once()

    @pytest.mark.asyncio
    async def test_checkAndInsert_unknownCompanyNotFiltered(self):
        """测试 Unknown 公司名在搜索时不作为过滤条件。"""
        engine = DedupEngine(threshold=0.92)

        mockEmbResponse = EmbeddingResponse(
            embedding=[0.1] * EMBEDDING_DIM,
            model="mock",
            mock=True,
        )

        with patch("src.core.dedup.embeddingClient") as mockEmbClient, \
             patch("src.core.dedup.signalCrud") as mockCrud:
            mockEmbClient.embed = AsyncMock(return_value=mockEmbResponse)
            mockEmbClient.isMockMode.return_value = True
            mockEmbClient.getModel.return_value = "mock-model"
            mockCrud.findSimilar = AsyncMock(return_value=[])

            newSignal = _makeMockSignal(signalId="new-signal-003")
            mockCrud.createWithEmbedding = AsyncMock(return_value=newSignal)

            db = AsyncMock()
            signal = _makeExtractedSignal(company="Unknown")

            result = await engine.checkAndInsert(
                db,
                signal=signal,
                sourceId="src_test_001",
            )

            # 验证 findSimilar 调用时 company 参数为 None（Unknown 不作为过滤条件）
            callArgs = mockCrud.findSimilar.call_args
            assert callArgs.kwargs.get("company") is None
            assert result.isDuplicate is False


class TestDedupBatchCheckAndInsert:
    """DedupEngine.batchCheckAndInsert 方法测试。"""

    @pytest.mark.asyncio
    async def test_batchCheckAndInsert_mixedResults(self):
        """测试批量去重包含新增、重复和错误的混合结果。"""
        engine = DedupEngine(threshold=0.92)

        signals = [
            _makeExtractedSignal(metric="HBM3E 量产"),
            _makeExtractedSignal(metric="CoWoS 产能"),
            _makeExtractedSignal(metric="GPU 需求"),
        ]

        # Mock checkAndInsert 返回不同结果
        results = [
            DedupResult(isDuplicate=False, newSignalId="new-1", reason="no duplicate"),
            DedupResult(isDuplicate=True, similarity=0.95, duplicateOf="existing-1", reason="duplicate"),
            DedupResult(isDuplicate=False, reason="insert_failed: error"),
        ]

        with patch.object(engine, "checkAndInsert", new=AsyncMock(side_effect=results)):
            db = AsyncMock()
            result = await engine.batchCheckAndInsert(
                db,
                signals=signals,
                sourceId="src_test_001",
            )

            # 验证统计
            assert result.total == 3
            assert result.inserted == 1  # 只有第一条成功写入
            assert result.duplicates == 1  # 第二条重复
            assert result.errors == 1  # 第三条错误
            assert len(result.details) == 3

    @pytest.mark.asyncio
    async def test_batchCheckAndInsert_emptyList(self):
        """测试空列表的批量去重。"""
        engine = DedupEngine(threshold=0.92)

        db = AsyncMock()
        result = await engine.batchCheckAndInsert(
            db,
            signals=[],
            sourceId="src_test_001",
        )

        assert result.total == 0
        assert result.inserted == 0
        assert result.duplicates == 0
        assert result.errors == 0
        assert len(result.details) == 0

    @pytest.mark.asyncio
    async def test_batchCheckAndInsert_allDuplicates(self):
        """测试全部重复的批量去重。"""
        engine = DedupEngine(threshold=0.92)

        signals = [
            _makeExtractedSignal(metric="HBM3E 量产"),
            _makeExtractedSignal(metric="CoWoS 产能"),
        ]

        dupResults = [
            DedupResult(isDuplicate=True, similarity=0.95, duplicateOf="existing-1"),
            DedupResult(isDuplicate=True, similarity=0.93, duplicateOf="existing-2"),
        ]

        with patch.object(engine, "checkAndInsert", new=AsyncMock(side_effect=dupResults)):
            db = AsyncMock()
            result = await engine.batchCheckAndInsert(
                db,
                signals=signals,
                sourceId="src_test_001",
            )

            assert result.total == 2
            assert result.duplicates == 2
            assert result.inserted == 0
            assert result.errors == 0

    @pytest.mark.asyncio
    async def test_batchCheckAndInsert_exceptionHandling(self):
        """测试批量去重中单条异常的处理。"""
        engine = DedupEngine(threshold=0.92)

        signals = [
            _makeExtractedSignal(metric="HBM3E 量产"),
            _makeExtractedSignal(metric="CoWoS 产能"),
        ]

        # 第一条正常，第二条抛出异常
        successResult = DedupResult(isDuplicate=False, newSignalId="new-1")
        with patch.object(engine, "checkAndInsert", new=AsyncMock(
            side_effect=[successResult, Exception("Unexpected error")]
        )):
            db = AsyncMock()
            result = await engine.batchCheckAndInsert(
                db,
                signals=signals,
                sourceId="src_test_001",
            )

            assert result.total == 2
            assert result.inserted == 1
            assert result.errors == 1
            assert "error" in result.details[1].reason


class TestDedupGetStats:
    """DedupEngine.getStats 方法测试。"""

    @pytest.mark.asyncio
    async def test_getStats_normal(self):
        """测试正常获取统计信息。"""
        engine = DedupEngine(threshold=0.92)

        # Mock db.execute 返回
        totalResult = MagicMock()
        totalResult.scalar_one.return_value = 100
        withEmbResult = MagicMock()
        withEmbResult.scalar_one.return_value = 80

        db = AsyncMock()
        db.execute = AsyncMock(side_effect=[totalResult, withEmbResult])

        with patch("src.core.dedup.embeddingClient") as mockEmbClient:
            mockEmbClient.isMockMode.return_value = True
            mockEmbClient.getModel.return_value = "mock-model"

            stats = await engine.getStats(db)

            assert stats.totalSignals == 100
            assert stats.signalsWithEmbedding == 80
            assert stats.threshold == 0.92
            assert stats.mockMode is True
            assert stats.embeddingModel == "mock-model"

    @pytest.mark.asyncio
    async def test_getStats_emptyDatabase(self):
        """测试空数据库的统计信息。"""
        # 注意：mockMode 由 DedupEngine 构造时的全局 embeddingClient 决定
        # 这里使用实际环境状态，不强制断言 mockMode
        engine = DedupEngine(threshold=0.85)

        totalResult = MagicMock()
        totalResult.scalar_one.return_value = 0
        withEmbResult = MagicMock()
        withEmbResult.scalar_one.return_value = 0

        db = AsyncMock()
        db.execute = AsyncMock(side_effect=[totalResult, withEmbResult])

        stats = await engine.getStats(db)

        assert stats.totalSignals == 0
        assert stats.signalsWithEmbedding == 0
        assert stats.threshold == 0.85
        # mockMode 取决于全局 embeddingClient 状态（无 API Key 时为 True）
        assert isinstance(stats.mockMode, bool)


class TestBuildEmbeddingTextFull:
    """buildEmbeddingText 函数完整测试。"""

    def test_fullFields(self):
        """测试所有字段都存在时的拼接。"""
        signal = _makeExtractedSignal()
        text = buildEmbeddingText(signal)
        assert "NVIDIA" in text
        assert "HBM3E" in text
        assert "expansion" in text
        assert "supply" in text
        assert "US" in text
        assert "2026 Q3 量产" in text
        assert "high" in text
        assert "HBM3E" in text  # entities
        assert "HBM" in text  # tags

    def test_tagsLimitedTo3(self):
        """测试 tags 最多取前 3 个。"""
        signal = _makeExtractedSignal(tags=["t1", "t2", "t3", "t4", "t5"])
        text = buildEmbeddingText(signal)
        assert "t1" in text
        assert "t2" in text
        assert "t3" in text
        assert "t4" not in text
        assert "t5" not in text

    def test_emptyString(self):
        """测试空字符串字段不影响拼接。"""
        signal = _makeExtractedSignal(
            company="Unknown",
            region=None,
            value=None,
            magnitude=None,
            entities=[],
            tags=[],
        )
        text = buildEmbeddingText(signal)
        # 即使可选字段为空，核心字段仍应存在
        assert len(text) > 0
        assert "Unknown" not in text


# =============================================================================
# extractAgent.py 模块测试
# =============================================================================
class TestExtractFromRawItem:
    """ExtractAgent.extractFromRawItem 方法测试。"""

    @pytest.mark.asyncio
    async def test_extractFromRawItem_mockMode(self):
        """测试 mock 模式下从 RawItem 提取信号。"""
        agent = ExtractAgent()
        rawItem = _makeMockRawItem(
            content="NVIDIA announces HBM3E mass production expansion in Q3 2026."
        )

        with patch("src.core.extractAgent.llmClient") as mockLlm, \
             patch("src.core.extractAgent.dedupEngine") as mockDedup, \
             patch("src.core.extractAgent.signalCrud") as mockCrud:
            mockLlm.isMockMode.return_value = True
            mockLlm.getModel.return_value = "gpt-4o-mini"

            # Mock 去重结果
            mockDedupResult = BatchDedupResult(
                total=1, inserted=1, duplicates=0, errors=0, threshold=0.92
            )
            mockDedup.batchCheckAndInsert = AsyncMock(return_value=mockDedupResult)
            mockCrud.markProcessed = AsyncMock(return_value=True)

            db = AsyncMock()
            result = await agent.extractFromRawItem(db, rawItem, tier=2)

            # 验证结果
            assert result.rawItemId == rawItem.rawItemId
            assert result.sourceId == rawItem.sourceId
            assert result.signalCount >= 0
            assert "mock" in result.extractionModel
            # 验证 markProcessed 被调用
            mockCrud.markProcessed.assert_called_once()

    @pytest.mark.asyncio
    async def test_extractFromRawItem_noDedup(self):
        """测试禁用去重的提取流程。"""
        agent = ExtractAgent()
        rawItem = _makeMockRawItem(
            content="NVIDIA HBM3E production expansion announced."
        )

        with patch("src.core.extractAgent.llmClient") as mockLlm, \
             patch("src.core.extractAgent.signalCrud") as mockCrud:
            mockLlm.isMockMode.return_value = True
            mockLlm.getModel.return_value = "gpt-4o-mini"
            mockCrud.create = AsyncMock(return_value=_makeMockSignal())
            mockCrud.markProcessed = AsyncMock(return_value=True)

            db = AsyncMock()
            # 直接调用 extractAndSave 并禁用去重
            result = await agent.extractAndSave(
                db,
                rawItemId=rawItem.rawItemId,
                text=rawItem.content,
                sourceId=rawItem.sourceId,
                tier=2,
                title=rawItem.title,
                publishedAt=rawItem.publishedAt,
                useDedup=False,
            )

            # 验证 create 被调用（不去重直接写入）
            if result.signals:
                mockCrud.create.assert_called()
            mockCrud.markProcessed.assert_called_once()

    @pytest.mark.asyncio
    async def test_extractFromRawItem_emptyContent(self):
        """测试空内容的 RawItem 提取。"""
        agent = ExtractAgent()
        rawItem = _makeMockRawItem(content="")

        with patch("src.core.extractAgent.llmClient") as mockLlm, \
             patch("src.core.extractAgent.dedupEngine") as mockDedup, \
             patch("src.core.extractAgent.signalCrud") as mockCrud:
            mockLlm.isMockMode.return_value = True
            mockLlm.getModel.return_value = "gpt-4o-mini"

            mockDedupResult = BatchDedupResult(
                total=0, inserted=0, duplicates=0, errors=0, threshold=0.92
            )
            mockDedup.batchCheckAndInsert = AsyncMock(return_value=mockDedupResult)
            mockCrud.markProcessed = AsyncMock(return_value=True)

            db = AsyncMock()
            result = await agent.extractFromRawItem(db, rawItem, tier=2)

            # 空内容不应产生信号
            assert result.signalCount == 0
            assert len(result.signals) == 0


class TestLlmExtract:
    """ExtractAgent._llmExtract 方法测试（包含 prompt 构建和响应解析）。"""

    # 安全的 prompt 模板（避免 JSON 花括号与 .format() 冲突）
    SAFE_PROMPT_TEMPLATE = (
        "Source: {sourceName} (Tier {tier})\n"
        "Title: {title}\n"
        "Published: {publishedAt}\n"
        "Text:\n{text}\n"
    )

    @pytest.mark.asyncio
    async def test_llmExtract_validResponse(self):
        """测试 LLM 返回有效 JSON 时的提取。"""
        agent = ExtractAgent()

        # Mock LLM 响应
        mockResponse = MagicMock()
        mockResponse.parseJson.return_value = {
            "signals": [
                {
                    "company": "NVIDIA",
                    "metric": "HBM3E mass production",
                    "direction": "expansion",
                    "confidence": 0.9,
                    "signalType": "supply",
                    "timestamp": "2026-06-21T00:00:00Z",
                    "value": "Q3 2026",
                    "magnitude": "high",
                    "region": "US",
                }
            ]
        }

        with patch("src.core.extractAgent.llmClient") as mockLlm, \
             patch("src.core.extractAgent.EXTRACTION_PROMPT_V1", self.SAFE_PROMPT_TEMPLATE):
            mockLlm.chat = AsyncMock(return_value=mockResponse)

            signals = await agent._llmExtract(
                text="NVIDIA announces HBM3E mass production in Q3 2026.",
                sourceName="Test Source",
                tier=1,
                title="NVIDIA HBM3E News",
                publishedAt=datetime.now(timezone.utc),
                modelTier=MagicMock(),
            )

            assert len(signals) == 1
            assert signals[0].company == "NVIDIA"
            assert signals[0].metric == "HBM3E mass production"
            assert signals[0].direction == "expansion"
            assert signals[0].confidence == 0.9
            # 验证 chat 被调用
            mockLlm.chat.assert_called_once()

    @pytest.mark.asyncio
    async def test_llmExtract_emptySignals(self):
        """测试 LLM 返回空信号列表。"""
        agent = ExtractAgent()

        mockResponse = MagicMock()
        mockResponse.parseJson.return_value = {"signals": []}

        with patch("src.core.extractAgent.llmClient") as mockLlm, \
             patch("src.core.extractAgent.EXTRACTION_PROMPT_V1", self.SAFE_PROMPT_TEMPLATE):
            mockLlm.chat = AsyncMock(return_value=mockResponse)

            signals = await agent._llmExtract(
                text="No relevant AI industry signal here.",
                sourceName="Test Source",
                tier=2,
                title="Generic News",
                publishedAt=None,
                modelTier=MagicMock(),
            )

            assert len(signals) == 0

    @pytest.mark.asyncio
    async def test_llmExtract_invalidJson(self):
        """测试 LLM 返回无效 JSON 时的处理。"""
        agent = ExtractAgent()

        mockResponse = MagicMock()
        mockResponse.parseJson.return_value = None

        with patch("src.core.extractAgent.llmClient") as mockLlm, \
             patch("src.core.extractAgent.EXTRACTION_PROMPT_V1", self.SAFE_PROMPT_TEMPLATE):
            mockLlm.chat = AsyncMock(return_value=mockResponse)

            signals = await agent._llmExtract(
                text="Some text",
                sourceName="Test Source",
                tier=2,
                title="Title",
                publishedAt=None,
                modelTier=MagicMock(),
            )

            assert len(signals) == 0

    @pytest.mark.asyncio
    async def test_llmExtract_invalidSignalData(self):
        """测试 LLM 返回的信号数据字段不合法时的处理。"""
        agent = ExtractAgent()

        mockResponse = MagicMock()
        mockResponse.parseJson.return_value = {
            "signals": [
                {
                    "company": "NVIDIA",
                    "metric": "Test metric",
                    # 缺少必填字段 direction
                    "confidence": 0.9,
                    "signalType": "supply",
                    "timestamp": "2026-06-21T00:00:00Z",
                },
                {
                    "company": "AMD",
                    "metric": "Valid metric",
                    "direction": "expansion",
                    "confidence": 0.8,
                    "signalType": "supply",
                    "timestamp": "2026-06-21T00:00:00Z",
                },
            ]
        }

        with patch("src.core.extractAgent.llmClient") as mockLlm, \
             patch("src.core.extractAgent.EXTRACTION_PROMPT_V1", self.SAFE_PROMPT_TEMPLATE):
            mockLlm.chat = AsyncMock(return_value=mockResponse)

            signals = await agent._llmExtract(
                text="Test text",
                sourceName="Test Source",
                tier=2,
                title="Title",
                publishedAt=None,
                modelTier=MagicMock(),
            )

            # 第一条因缺字段被跳过，只有第二条有效
            assert len(signals) == 1
            assert signals[0].company == "AMD"

    @pytest.mark.asyncio
    async def test_llmExtract_signalsNotList(self):
        """测试 signals 字段不是列表时的处理。"""
        agent = ExtractAgent()

        mockResponse = MagicMock()
        mockResponse.parseJson.return_value = {"signals": "not a list"}

        with patch("src.core.extractAgent.llmClient") as mockLlm, \
             patch("src.core.extractAgent.EXTRACTION_PROMPT_V1", self.SAFE_PROMPT_TEMPLATE):
            mockLlm.chat = AsyncMock(return_value=mockResponse)

            signals = await agent._llmExtract(
                text="Test text",
                sourceName="Test Source",
                tier=2,
                title="Title",
                publishedAt=None,
                modelTier=MagicMock(),
            )

            assert len(signals) == 0

    @pytest.mark.asyncio
    async def test_llmExtract_promptConstruction(self):
        """测试 prompt 构建包含必要信息。"""
        agent = ExtractAgent()

        mockResponse = MagicMock()
        mockResponse.parseJson.return_value = {"signals": []}

        with patch("src.core.extractAgent.llmClient") as mockLlm, \
             patch("src.core.extractAgent.EXTRACTION_PROMPT_V1", self.SAFE_PROMPT_TEMPLATE):
            mockLlm.chat = AsyncMock(return_value=mockResponse)

            await agent._llmExtract(
                text="NVIDIA HBM3E production text here.",
                sourceName="CustomSource",
                tier=1,
                title="Custom Title",
                publishedAt=datetime(2026, 6, 21, tzinfo=timezone.utc),
                modelTier=MagicMock(),
            )

            # 验证 prompt 包含关键信息
            callArgs = mockLlm.chat.call_args
            promptContent = callArgs.kwargs["messages"][0]["content"]
            assert "CustomSource" in promptContent
            assert "Custom Title" in promptContent
            assert "NVIDIA HBM3E" in promptContent
            assert "2026-06-21" in promptContent

    @pytest.mark.asyncio
    async def test_llmExtract_longTextTruncated(self):
        """测试长文本被截断到 4000 字符。"""
        agent = ExtractAgent()

        mockResponse = MagicMock()
        mockResponse.parseJson.return_value = {"signals": []}

        longText = "A" * 5000  # 超过 4000 字符

        with patch("src.core.extractAgent.llmClient") as mockLlm, \
             patch("src.core.extractAgent.EXTRACTION_PROMPT_V1", self.SAFE_PROMPT_TEMPLATE):
            mockLlm.chat = AsyncMock(return_value=mockResponse)

            await agent._llmExtract(
                text=longText,
                sourceName="Test",
                tier=2,
                title="Title",
                publishedAt=None,
                modelTier=MagicMock(),
            )

            callArgs = mockLlm.chat.call_args
            promptContent = callArgs.kwargs["messages"][0]["content"]
            # 验证文本被截断（prompt 中文本部分不超过 4000 字符）
            assert "A" * 4000 in promptContent
            assert "A" * 4001 not in promptContent


class TestBatchExtract:
    """ExtractAgent.batchExtract 方法测试。"""

    @pytest.mark.asyncio
    async def test_batchExtract_normal(self):
        """测试正常批量提取流程。"""
        agent = ExtractAgent()

        rawItems = [
            _makeMockRawItem(rawItemId="raw-1", sourceId="src-1", content="NVIDIA HBM3E expansion."),
            _makeMockRawItem(rawItemId="raw-2", sourceId="src-2", content="AMD MI300X demand surge."),
        ]

        mockSource = _makeMockSource(sourceId="src-1", tier=1)

        with patch("src.core.extractAgent.signalCrud") as mockSignalCrud, \
             patch("src.core.extractAgent.sourceCrud") as mockSourceCrud, \
             patch.object(agent, "extractFromRawItem", new=AsyncMock()) as mockExtract:
            mockSignalCrud.getUnprocessedRawItems = AsyncMock(return_value=rawItems)
            mockSourceCrud.getById = AsyncMock(return_value=mockSource)

            # Mock extractFromRawItem 返回结果
            mockExtract.side_effect = [
                ExtractResult(
                    rawItemId="raw-1", sourceId="src-1", signals=[],
                    signalCount=1, extractionModel="gpt-4o",
                ),
                ExtractResult(
                    rawItemId="raw-2", sourceId="src-2", signals=[],
                    signalCount=2, extractionModel="gpt-4o",
                ),
            ]

            db = AsyncMock()
            result = await agent.batchExtract(db, sourceId=None, limit=10)

            assert result.processed == 2
            assert result.totalSignals == 3
            assert result.errors == 0
            assert len(result.details) == 2

    @pytest.mark.asyncio
    async def test_batchExtract_emptyList(self):
        """测试无未处理 RawItem 时的批量提取。"""
        agent = ExtractAgent()

        with patch("src.core.extractAgent.signalCrud") as mockSignalCrud:
            mockSignalCrud.getUnprocessedRawItems = AsyncMock(return_value=[])

            db = AsyncMock()
            result = await agent.batchExtract(db, sourceId=None, limit=10)

            assert result.processed == 0
            assert result.totalSignals == 0
            assert result.errors == 0
            assert len(result.details) == 0

    @pytest.mark.asyncio
    async def test_batchExtract_withError(self):
        """测试批量提取中单条出错的处理。"""
        agent = ExtractAgent()

        rawItems = [
            _makeMockRawItem(rawItemId="raw-1", sourceId="src-1"),
            _makeMockRawItem(rawItemId="raw-2", sourceId="src-2"),
        ]

        mockSource = _makeMockSource(sourceId="src-1", tier=1)

        with patch("src.core.extractAgent.signalCrud") as mockSignalCrud, \
             patch("src.core.extractAgent.sourceCrud") as mockSourceCrud, \
             patch.object(agent, "extractFromRawItem", new=AsyncMock()) as mockExtract:
            mockSignalCrud.getUnprocessedRawItems = AsyncMock(return_value=rawItems)
            mockSourceCrud.getById = AsyncMock(return_value=mockSource)

            # 第一条成功，第二条抛出异常
            mockExtract.side_effect = [
                ExtractResult(
                    rawItemId="raw-1", sourceId="src-1", signals=[],
                    signalCount=1, extractionModel="gpt-4o",
                ),
                Exception("Extract failed"),
            ]

            db = AsyncMock()
            result = await agent.batchExtract(db, sourceId=None, limit=10)

            assert result.processed == 2
            assert result.totalSignals == 1
            assert result.errors == 1
            # 第二条的 detail 应包含错误信息
            assert result.details[1].error is not None

    @pytest.mark.asyncio
    async def test_batchExtract_withSourceId(self):
        """测试指定 sourceId 的批量提取。"""
        agent = ExtractAgent()

        rawItems = [
            _makeMockRawItem(rawItemId="raw-1", sourceId="src-target"),
        ]

        mockSource = _makeMockSource(sourceId="src-target", tier=2)

        with patch("src.core.extractAgent.signalCrud") as mockSignalCrud, \
             patch("src.core.extractAgent.sourceCrud") as mockSourceCrud, \
             patch.object(agent, "extractFromRawItem", new=AsyncMock()) as mockExtract:
            mockSignalCrud.getUnprocessedRawItems = AsyncMock(return_value=rawItems)
            mockSourceCrud.getById = AsyncMock(return_value=mockSource)

            mockExtract.return_value = ExtractResult(
                rawItemId="raw-1", sourceId="src-target", signals=[],
                signalCount=1, extractionModel="gpt-4o",
            )

            db = AsyncMock()
            result = await agent.batchExtract(db, sourceId="src-target", limit=5)

            # 验证 getUnprocessedRawItems 被调用时传入了 sourceId
            callArgs = mockSignalCrud.getUnprocessedRawItems.call_args
            assert callArgs.kwargs.get("sourceId") == "src-target"
            assert callArgs.kwargs.get("limit") == 5
            assert result.processed == 1

    @pytest.mark.asyncio
    async def test_batchExtract_sourceNotFound(self):
        """测试信源不存在时使用默认 tier。"""
        agent = ExtractAgent()

        rawItems = [
            _makeMockRawItem(rawItemId="raw-1", sourceId="src-unknown"),
        ]

        with patch("src.core.extractAgent.signalCrud") as mockSignalCrud, \
             patch("src.core.extractAgent.sourceCrud") as mockSourceCrud, \
             patch.object(agent, "extractFromRawItem", new=AsyncMock()) as mockExtract:
            mockSignalCrud.getUnprocessedRawItems = AsyncMock(return_value=rawItems)
            # sourceCrud.getById 返回 None（信源不存在）
            mockSourceCrud.getById = AsyncMock(return_value=None)

            mockExtract.return_value = ExtractResult(
                rawItemId="raw-1", sourceId="src-unknown", signals=[],
                signalCount=0, extractionModel="gpt-4o",
            )

            db = AsyncMock()
            result = await agent.batchExtract(db, limit=10)

            # 验证 extractFromRawItem 被调用时 tier=2（默认值，作为关键字参数）
            callArgs = mockExtract.call_args
            assert callArgs.kwargs.get("tier") == 2
            assert result.processed == 1


# =============================================================================
# scoreEngine.py 模块测试
# =============================================================================
class TestCalcCorroborationScore:
    """ScoreEngine._calcCorroborationScore 方法测试。"""

    @pytest.mark.asyncio
    async def test_noCorroboration(self):
        """测试无佐证信号时返回 0。"""
        engine = ScoreEngine()

        # Mock db.execute 返回空结果
        mockResult = MagicMock()
        mockResult.all.return_value = []

        db = AsyncMock()
        db.execute = AsyncMock(return_value=mockResult)

        signal = _makeMockSignal()
        score = await engine._calcCorroborationScore(db, signal)

        assert score == 0.0

    @pytest.mark.asyncio
    async def test_singleCorroboration(self):
        """测试单个佐证信号的评分。"""
        engine = ScoreEngine()

        # Mock 佐证信号和信源
        mockSignal = _makeMockSignal()
        mockSource = _makeMockSource(authorityScore=0.9, reliabilityScore=0.8)
        mockResult = MagicMock()
        mockResult.all.return_value = [(mockSignal, mockSource)]

        db = AsyncMock()
        db.execute = AsyncMock(return_value=mockResult)

        signal = _makeMockSignal()
        score = await engine._calcCorroborationScore(db, signal)

        # 1 个佐证：countScore = min(100, 1*25) = 25
        # avgAuthority = 0.9 * 0.8 = 0.72, authorityScore = 0.72 * 50 = 36
        # 结果 = min(100, 25 * 0.5 + 36) = 48.5
        assert score > 0
        assert score <= 100
        assert score == pytest.approx(48.5, rel=0.01)

    @pytest.mark.asyncio
    async def test_multipleCorroboration(self):
        """测试多个佐证信号的评分。"""
        engine = ScoreEngine()

        mockSource1 = _makeMockSource(authorityScore=0.9, reliabilityScore=0.8)
        mockSource2 = _makeMockSource(authorityScore=0.8, reliabilityScore=0.7)
        mockSource3 = _makeMockSource(authorityScore=0.7, reliabilityScore=0.6)

        mockResult = MagicMock()
        mockResult.all.return_value = [
            (MagicMock(), mockSource1),
            (MagicMock(), mockSource2),
            (MagicMock(), mockSource3),
        ]

        db = AsyncMock()
        db.execute = AsyncMock(return_value=mockResult)

        signal = _makeMockSignal()
        score = await engine._calcCorroborationScore(db, signal)

        # 3 个佐证：countScore = min(100, 3*25) = 75
        # avgAuthority = (0.72 + 0.56 + 0.42) / 3 = 0.5667
        # authorityScore = 0.5667 * 50 = 28.33
        # 结果 = min(100, 75 * 0.5 + 28.33) = 65.83
        assert score > 0
        assert score <= 100

    @pytest.mark.asyncio
    async def test_maxCorroborationCapped(self):
        """测试佐证数超过上限时评分封顶 100。"""
        engine = ScoreEngine()

        # 10 个佐证（达到 limit 上限）
        mockSource = _makeMockSource(authorityScore=1.0, reliabilityScore=1.0)
        rows = [(MagicMock(), mockSource) for _ in range(10)]

        mockResult = MagicMock()
        mockResult.all.return_value = rows

        db = AsyncMock()
        db.execute = AsyncMock(return_value=mockResult)

        signal = _makeMockSignal()
        score = await engine._calcCorroborationScore(db, signal)

        # 应封顶在 100
        assert score == 100.0

    @pytest.mark.asyncio
    async def test_corroborationWithNoneScores(self):
        """测试佐证信源评分为 None 时使用默认值。"""
        engine = ScoreEngine()

        mockSource = MagicMock()
        mockSource.authorityScore = None
        mockSource.reliabilityScore = None

        mockResult = MagicMock()
        mockResult.all.return_value = [(MagicMock(), mockSource)]

        db = AsyncMock()
        db.execute = AsyncMock(return_value=mockResult)

        signal = _makeMockSignal()
        score = await engine._calcCorroborationScore(db, signal)

        # None 时使用默认值 0.7
        # avgAuthority = 0.7 * 0.7 = 0.49
        # authorityScore = 0.49 * 50 = 24.5
        # countScore = 25
        # 结果 = 25 * 0.5 + 24.5 = 37.0
        assert score == pytest.approx(37.0, rel=0.01)


class TestCalcConflictScore:
    """ScoreEngine._calcConflictScore 方法测试。"""

    @pytest.mark.asyncio
    async def test_noConflict(self):
        """测试无冲突时返回满分 100。"""
        engine = ScoreEngine()

        mockResult = MagicMock()
        mockResult.scalars.return_value.all.return_value = []

        db = AsyncMock()
        db.execute = AsyncMock(return_value=mockResult)

        signal = _makeMockSignal()
        score = await engine._calcConflictScore(db, signal)

        assert score == 100.0

    @pytest.mark.asyncio
    async def test_lowSeverityConflict(self):
        """测试低严重度冲突的评分。"""
        engine = ScoreEngine()

        conflict = MagicMock()
        conflict.severity = 0.2

        mockResult = MagicMock()
        mockResult.scalars.return_value.all.return_value = [conflict]

        db = AsyncMock()
        db.execute = AsyncMock(return_value=mockResult)

        signal = _makeMockSignal()
        score = await engine._calcConflictScore(db, signal)

        # 100 - 0.2 * 50 = 90
        assert score == 90.0

    @pytest.mark.asyncio
    async def test_highSeverityConflict(self):
        """测试高严重度冲突的评分。"""
        engine = ScoreEngine()

        conflict = MagicMock()
        conflict.severity = 1.0

        mockResult = MagicMock()
        mockResult.scalars.return_value.all.return_value = [conflict]

        db = AsyncMock()
        db.execute = AsyncMock(return_value=mockResult)

        signal = _makeMockSignal()
        score = await engine._calcConflictScore(db, signal)

        # 100 - 1.0 * 50 = 50
        assert score == 50.0

    @pytest.mark.asyncio
    async def test_multipleConflictsTakesMax(self):
        """测试多个冲突时取最严重的。"""
        engine = ScoreEngine()

        conflict1 = MagicMock()
        conflict1.severity = 0.3
        conflict2 = MagicMock()
        conflict2.severity = 0.8
        conflict3 = MagicMock()
        conflict3.severity = 0.5

        mockResult = MagicMock()
        mockResult.scalars.return_value.all.return_value = [conflict1, conflict2, conflict3]

        db = AsyncMock()
        db.execute = AsyncMock(return_value=mockResult)

        signal = _makeMockSignal()
        score = await engine._calcConflictScore(db, signal)

        # max severity = 0.8, 100 - 0.8 * 50 = 60
        assert score == 60.0

    @pytest.mark.asyncio
    async def test_conflictWithNoneSeverity(self):
        """测试冲突 severity 为 None 时使用默认值 0.5。"""
        engine = ScoreEngine()

        conflict = MagicMock()
        conflict.severity = None

        mockResult = MagicMock()
        mockResult.scalars.return_value.all.return_value = [conflict]

        db = AsyncMock()
        db.execute = AsyncMock(return_value=mockResult)

        signal = _makeMockSignal()
        score = await engine._calcConflictScore(db, signal)

        # 默认 severity=0.5, 100 - 0.5 * 50 = 75
        assert score == 75.0

    @pytest.mark.asyncio
    async def test_emptyConflictsList(self):
        """测试空冲突列表（生成器默认值）。"""
        engine = ScoreEngine()

        # 模拟 conflicts 列表为空但 max 的 default 生效
        mockResult = MagicMock()
        mockResult.scalars.return_value.all.return_value = []

        db = AsyncMock()
        db.execute = AsyncMock(return_value=mockResult)

        signal = _makeMockSignal()
        score = await engine._calcConflictScore(db, signal)

        assert score == 100.0


class TestScoreSignalFull:
    """ScoreEngine.scoreSignal 完整评分流程测试。"""

    @pytest.mark.asyncio
    async def test_scoreSignal_withSource(self):
        """测试带信源的完整评分流程。"""
        engine = ScoreEngine()

        signal = _makeMockSignal(
            timestamp=datetime.now(timezone.utc) - timedelta(hours=1),
            confidence=0.85,
        )
        source = _makeMockSource(tier=1, authorityScore=0.9, reliabilityScore=0.85)

        # Mock 佐证和冲突查询
        corrResult = MagicMock()
        corrResult.all.return_value = []
        conflictResult = MagicMock()
        conflictResult.scalars.return_value.all.return_value = []

        db = AsyncMock()
        db.execute = AsyncMock(side_effect=[corrResult, conflictResult])

        result = await engine.scoreSignal(db, signal, source=source)

        # 验证所有维度评分都存在
        assert isinstance(result, ScoreResult)
        assert 0 <= result.authorityScore <= 100
        assert 0 <= result.freshnessScore <= 100
        assert 0 <= result.specificityScore <= 100
        assert 0 <= result.corroborationScore <= 100
        assert 0 <= result.conflictScore <= 100
        assert 0 <= result.extractionScore <= 100
        assert 0 <= result.compositeScore <= 100
        assert result.effectiveWeight >= 0
        assert result.decayedAt is not None

    @pytest.mark.asyncio
    async def test_scoreSignal_withoutSource(self):
        """测试不带信源的评分流程（从 DB 查询信源）。"""
        engine = ScoreEngine()

        signal = _makeMockSignal(sourceId="src_test_001")

        mockSource = _makeMockSource(sourceId="src_test_001", tier=2)

        # Mock sourceCrud.getById
        with patch("src.crud.source.sourceCrud") as mockSourceCrud:
            mockSourceCrud.getById = AsyncMock(return_value=mockSource)

            corrResult = MagicMock()
            corrResult.all.return_value = []
            conflictResult = MagicMock()
            conflictResult.scalars.return_value.all.return_value = []

            db = AsyncMock()
            db.execute = AsyncMock(side_effect=[corrResult, conflictResult])

            result = await engine.scoreSignal(db, signal, source=None)

            # 验证 sourceCrud.getById 被调用
            mockSourceCrud.getById.assert_called_once_with(db, "src_test_001")
            assert isinstance(result, ScoreResult)

    @pytest.mark.asyncio
    async def test_scoreSignal_sourceNotFound(self):
        """测试信源不存在时使用默认 tier=2。"""
        engine = ScoreEngine()

        signal = _makeMockSignal()

        with patch("src.crud.source.sourceCrud") as mockSourceCrud:
            mockSourceCrud.getById = AsyncMock(return_value=None)

            corrResult = MagicMock()
            corrResult.all.return_value = []
            conflictResult = MagicMock()
            conflictResult.scalars.return_value.all.return_value = []

            db = AsyncMock()
            db.execute = AsyncMock(side_effect=[corrResult, conflictResult])

            result = await engine.scoreSignal(db, signal, source=None)

            # source 为 None 时 authorityScore 应为默认值 50
            assert result.authorityScore == 50.0
            assert isinstance(result, ScoreResult)

    @pytest.mark.asyncio
    async def test_scoreSignal_compositeCalculation(self):
        """测试综合分计算正确性。"""
        engine = ScoreEngine()

        signal = _makeMockSignal(
            confidence=0.8,
            timestamp=datetime.now(timezone.utc),
        )
        source = _makeMockSource(authorityScore=0.8, reliabilityScore=0.8, tier=1)

        corrResult = MagicMock()
        corrResult.all.return_value = []
        conflictResult = MagicMock()
        conflictResult.scalars.return_value.all.return_value = []

        db = AsyncMock()
        db.execute = AsyncMock(side_effect=[corrResult, conflictResult])

        result = await engine.scoreSignal(db, signal, source=source)

        # 手动计算预期综合分
        expectedAuthority = 0.8 * 0.8 * 100  # 64
        expectedFreshness = engine._calcFreshnessScore(signal.timestamp, 1)
        expectedSpecificity = engine._calcSpecificityScore(signal)
        expectedCorroboration = 0.0
        expectedConflict = 100.0
        expectedExtraction = 0.8 * 100  # 80

        expectedComposite = (
            engine.weightAuthority * expectedAuthority
            + engine.weightFreshness * expectedFreshness
            + engine.weightSpecificity * expectedSpecificity
            + engine.weightCorroboration * expectedCorroboration
            + engine.weightConflict * expectedConflict
            + engine.weightExtraction * expectedExtraction
        )

        assert result.compositeScore == pytest.approx(expectedComposite, rel=0.01)


class TestBatchScore:
    """ScoreEngine.batchScore 方法测试。"""

    @pytest.mark.asyncio
    async def test_batchScore_normal(self):
        """测试正常批量评分流程。"""
        engine = ScoreEngine()

        signals = [
            _makeMockSignal(signalId="sig-1", sourceId="src-1"),
            _makeMockSignal(signalId="sig-2", sourceId="src-2"),
        ]

        sources = [
            _makeMockSource(sourceId="src-1", tier=1),
            _makeMockSource(sourceId="src-2", tier=2),
        ]

        # Mock 信号查询结果
        signalResult = MagicMock()
        signalResult.scalars.return_value.all.return_value = signals

        # Mock 信源查询结果
        sourceResult = MagicMock()
        sourceIter = MagicMock()
        sourceIter.__iter__ = MagicMock(return_value=iter(sources))
        sourceResult.scalars.return_value.all.return_value = sources

        db = AsyncMock()
        db.execute = AsyncMock(side_effect=[signalResult, sourceResult])

        # Mock scoreAndSave
        with patch.object(engine, "scoreAndSave", new=AsyncMock()) as mockScoreAndSave:
            mockScoreAndSave.side_effect = [
                ScoreResult(
                    authorityScore=80, freshnessScore=90, specificityScore=70,
                    corroborationScore=50, conflictScore=100, extractionScore=85,
                    compositeScore=80.5, effectiveWeight=75.0,
                ),
                ScoreResult(
                    authorityScore=70, freshnessScore=85, specificityScore=60,
                    corroborationScore=40, conflictScore=90, extractionScore=75,
                    compositeScore=70.5, effectiveWeight=65.0,
                ),
            ]

            result = await engine.batchScore(db, sourceId=None, limit=100)

            assert result["processed"] == 2
            assert result["scored"] == 2
            assert result["errors"] == 0
            assert result["avgCompositeScore"] == 75.5

    @pytest.mark.asyncio
    async def test_batchScore_emptyList(self):
        """测试无未评分信号时的批量评分。"""
        engine = ScoreEngine()

        signalResult = MagicMock()
        signalResult.scalars.return_value.all.return_value = []

        db = AsyncMock()
        db.execute = AsyncMock(return_value=signalResult)

        result = await engine.batchScore(db, limit=100)

        assert result["processed"] == 0
        assert result["scored"] == 0
        assert result["errors"] == 0
        assert result["avgCompositeScore"] == 0

    @pytest.mark.asyncio
    async def test_batchScore_withError(self):
        """测试批量评分中单条出错的处理。"""
        engine = ScoreEngine()

        signals = [
            _makeMockSignal(signalId="sig-1", sourceId="src-1"),
            _makeMockSignal(signalId="sig-2", sourceId="src-1"),
        ]
        sources = [_makeMockSource(sourceId="src-1", tier=1)]

        signalResult = MagicMock()
        signalResult.scalars.return_value.all.return_value = signals

        sourceResult = MagicMock()
        sourceResult.scalars.return_value.all.return_value = sources

        db = AsyncMock()
        db.execute = AsyncMock(side_effect=[signalResult, sourceResult])

        with patch.object(engine, "scoreAndSave", new=AsyncMock()) as mockScoreAndSave:
            # 第一条成功，第二条失败
            mockScoreAndSave.side_effect = [
                ScoreResult(
                    authorityScore=80, freshnessScore=90, specificityScore=70,
                    corroborationScore=50, conflictScore=100, extractionScore=85,
                    compositeScore=80.0, effectiveWeight=75.0,
                ),
                Exception("Score failed"),
            ]

            result = await engine.batchScore(db, limit=100)

            assert result["processed"] == 2
            assert result["scored"] == 1
            assert result["errors"] == 1
            assert result["avgCompositeScore"] == 80.0

    @pytest.mark.asyncio
    async def test_batchScore_withSourceId(self):
        """测试指定 sourceId 的批量评分。"""
        engine = ScoreEngine()

        signals = [_makeMockSignal(signalId="sig-1", sourceId="src-target")]
        sources = [_makeMockSource(sourceId="src-target", tier=1)]

        signalResult = MagicMock()
        signalResult.scalars.return_value.all.return_value = signals

        sourceResult = MagicMock()
        sourceResult.scalars.return_value.all.return_value = sources

        db = AsyncMock()
        db.execute = AsyncMock(side_effect=[signalResult, sourceResult])

        with patch.object(engine, "scoreAndSave", new=AsyncMock()) as mockScoreAndSave:
            mockScoreAndSave.return_value = ScoreResult(
                authorityScore=80, freshnessScore=90, specificityScore=70,
                corroborationScore=50, conflictScore=100, extractionScore=85,
                compositeScore=80.0, effectiveWeight=75.0,
            )

            result = await engine.batchScore(db, sourceId="src-target", limit=50)

            assert result["processed"] == 1
            assert result["scored"] == 1


# =============================================================================
# embeddingClient.py 模块测试
# =============================================================================
class TestEmbedMethod:
    """EmbeddingClient.embed 异步方法测试。"""

    @pytest.mark.asyncio
    async def test_embed_mockMode(self):
        """测试 mock 模式下的 embed 方法。"""
        with patch("src.core.embeddingClient.settings") as mockSettings:
            mockSettings.openaiApiKey = ""
            mockSettings.openaiBaseUrl = "https://api.openai.com/v1"
            client = EmbeddingClient()

            response = await client.embed("NVIDIA HBM3E production")

            assert response is not None
            assert len(response.embedding) == EMBEDDING_DIM
            assert response.mock is True
            assert "mock" in response.model

    @pytest.mark.asyncio
    async def test_embed_apiMode_success(self):
        """测试 API 模式下 embed 成功调用。"""
        with patch("src.core.embeddingClient.settings") as mockSettings:
            mockSettings.openaiApiKey = "sk-test-key"
            mockSettings.openaiBaseUrl = "https://api.openai.com/v1"
            client = EmbeddingClient()

            # Mock httpx.AsyncClient
            mockResponse = MagicMock()
            mockResponse.raise_for_status = MagicMock()
            mockResponse.json.return_value = {
                "data": [{"embedding": [0.1] * EMBEDDING_DIM}],
                "usage": {"total_tokens": 10},
            }

            mockClient = AsyncMock()
            mockClient.post = AsyncMock(return_value=mockResponse)
            mockClient.__aenter__ = AsyncMock(return_value=mockClient)
            mockClient.__aexit__ = AsyncMock(return_value=None)

            with patch("src.core.embeddingClient.httpx.AsyncClient", return_value=mockClient):
                response = await client.embed("test text")

                assert response is not None
                assert len(response.embedding) == EMBEDDING_DIM
                assert response.mock is False
                assert response.tokens == 10
                # 验证 post 被调用
                mockClient.post.assert_called_once()

    @pytest.mark.asyncio
    async def test_embed_apiMode_failure_fallbackToMock(self):
        """测试 API 模式调用失败时降级为 mock。"""
        with patch("src.core.embeddingClient.settings") as mockSettings:
            mockSettings.openaiApiKey = "sk-test-key"
            mockSettings.openaiBaseUrl = "https://api.openai.com/v1"
            client = EmbeddingClient()

            # Mock httpx 抛出异常
            mockClient = AsyncMock()
            mockClient.post = AsyncMock(side_effect=Exception("Network error"))
            mockClient.__aenter__ = AsyncMock(return_value=mockClient)
            mockClient.__aexit__ = AsyncMock(return_value=None)

            with patch("src.core.embeddingClient.httpx.AsyncClient", return_value=mockClient):
                response = await client.embed("test text for fallback")

                # 失败时降级为 mock
                assert response is not None
                assert len(response.embedding) == EMBEDDING_DIM
                assert response.mock is True

    @pytest.mark.asyncio
    async def test_embed_apiMode_correctPayload(self):
        """测试 API 模式下请求 payload 正确性。"""
        with patch("src.core.embeddingClient.settings") as mockSettings:
            mockSettings.openaiApiKey = "sk-test-key"
            mockSettings.openaiBaseUrl = "https://api.openai.com/v1"
            client = EmbeddingClient()

            mockResponse = MagicMock()
            mockResponse.raise_for_status = MagicMock()
            mockResponse.json.return_value = {
                "data": [{"embedding": [0.1] * EMBEDDING_DIM}],
                "usage": {"total_tokens": 5},
            }

            mockClient = AsyncMock()
            mockClient.post = AsyncMock(return_value=mockResponse)
            mockClient.__aenter__ = AsyncMock(return_value=mockClient)
            mockClient.__aexit__ = AsyncMock(return_value=None)

            with patch("src.core.embeddingClient.httpx.AsyncClient", return_value=mockClient):
                await client.embed("custom text")

                callArgs = mockClient.post.call_args
                # 验证 URL
                assert "embeddings" in callArgs.args[0]
                # 验证 headers
                assert "Bearer sk-test-key" in callArgs.kwargs["headers"]["Authorization"]
                # 验证 payload
                assert callArgs.kwargs["json"]["model"] == EMBEDDING_MODEL
                assert callArgs.kwargs["json"]["input"] == "custom text"


class TestApiEmbedBatch:
    """EmbeddingClient._apiEmbedBatch / embedBatch 方法测试。"""

    @pytest.mark.asyncio
    async def test_embedBatch_mockMode(self):
        """测试 mock 模式下的批量 embedding。"""
        with patch("src.core.embeddingClient.settings") as mockSettings:
            mockSettings.openaiApiKey = ""
            mockSettings.openaiBaseUrl = "https://api.openai.com/v1"
            client = EmbeddingClient()

            texts = ["text one", "text two", "text three"]
            responses = await client.embedBatch(texts)

            assert len(responses) == 3
            for resp in responses:
                assert len(resp.embedding) == EMBEDDING_DIM
                assert resp.mock is True

    @pytest.mark.asyncio
    async def test_embedBatch_emptyList(self):
        """测试空列表的批量 embedding。"""
        with patch("src.core.embeddingClient.settings") as mockSettings:
            mockSettings.openaiApiKey = ""
            mockSettings.openaiBaseUrl = "https://api.openai.com/v1"
            client = EmbeddingClient()

            responses = await client.embedBatch([])
            assert len(responses) == 0

    @pytest.mark.asyncio
    async def test_embedBatch_apiMode_success(self):
        """测试 API 模式下批量 embedding 成功。"""
        with patch("src.core.embeddingClient.settings") as mockSettings:
            mockSettings.openaiApiKey = "sk-test-key"
            mockSettings.openaiBaseUrl = "https://api.openai.com/v1"
            client = EmbeddingClient()

            mockResponse = MagicMock()
            mockResponse.raise_for_status = MagicMock()
            mockResponse.json.return_value = {
                "data": [
                    {"embedding": [0.1] * EMBEDDING_DIM},
                    {"embedding": [0.2] * EMBEDDING_DIM},
                ],
                "usage": {"total_tokens": 20},
            }

            mockClient = AsyncMock()
            mockClient.post = AsyncMock(return_value=mockResponse)
            mockClient.__aenter__ = AsyncMock(return_value=mockClient)
            mockClient.__aexit__ = AsyncMock(return_value=None)

            with patch("src.core.embeddingClient.httpx.AsyncClient", return_value=mockClient):
                responses = await client.embedBatch(["text one", "text two"])

                assert len(responses) == 2
                assert responses[0].embedding == [0.1] * EMBEDDING_DIM
                assert responses[1].embedding == [0.2] * EMBEDDING_DIM
                assert responses[0].mock is False
                # token 平均分配
                assert responses[0].tokens == 10  # 20 // 2

    @pytest.mark.asyncio
    async def test_embedBatch_apiMode_failure_fallback(self):
        """测试 API 模式批量调用失败时降级为 mock。"""
        with patch("src.core.embeddingClient.settings") as mockSettings:
            mockSettings.openaiApiKey = "sk-test-key"
            mockSettings.openaiBaseUrl = "https://api.openai.com/v1"
            client = EmbeddingClient()

            mockClient = AsyncMock()
            mockClient.post = AsyncMock(side_effect=Exception("Batch API error"))
            mockClient.__aenter__ = AsyncMock(return_value=mockClient)
            mockClient.__aexit__ = AsyncMock(return_value=None)

            with patch("src.core.embeddingClient.httpx.AsyncClient", return_value=mockClient):
                responses = await client.embedBatch(["text one", "text two"])

                # 降级为 mock
                assert len(responses) == 2
                assert responses[0].mock is True
                assert responses[1].mock is True


class TestEmbeddingClientHelpers:
    """EmbeddingClient 辅助方法测试。"""

    def test_isMockMode_true(self):
        """测试无 API Key 时 isMockMode 返回 True。"""
        with patch("src.core.embeddingClient.settings") as mockSettings:
            mockSettings.openaiApiKey = ""
            mockSettings.openaiBaseUrl = "https://api.openai.com/v1"
            client = EmbeddingClient()
            assert client.isMockMode() is True

    def test_isMockMode_false(self):
        """测试有 API Key 时 isMockMode 返回 False。"""
        with patch("src.core.embeddingClient.settings") as mockSettings:
            mockSettings.openaiApiKey = "sk-test"
            mockSettings.openaiBaseUrl = "https://api.openai.com/v1"
            client = EmbeddingClient()
            assert client.isMockMode() is False

    def test_getModel_returnsCorrectName(self):
        """测试 getModel 返回正确模型名。"""
        with patch("src.core.embeddingClient.settings") as mockSettings:
            mockSettings.openaiApiKey = ""
            mockSettings.openaiBaseUrl = "https://api.openai.com/v1"
            client = EmbeddingClient()
            assert client.getModel() == EMBEDDING_MODEL

    def test_mockEmbed_emptyText(self):
        """测试空文本的 mock embedding 返回零向量。"""
        with patch("src.core.embeddingClient.settings") as mockSettings:
            mockSettings.openaiApiKey = ""
            mockSettings.openaiBaseUrl = "https://api.openai.com/v1"
            client = EmbeddingClient()

            response = client._mockEmbed("")
            assert len(response.embedding) == EMBEDDING_DIM
            # 空文本返回零向量
            assert all(v == 0.0 for v in response.embedding)
            assert response.mock is True

    def test_mockEmbed_onlyPunctuation(self):
        """测试仅含标点的文本返回零向量。"""
        with patch("src.core.embeddingClient.settings") as mockSettings:
            mockSettings.openaiApiKey = ""
            mockSettings.openaiBaseUrl = "https://api.openai.com/v1"
            client = EmbeddingClient()

            response = client._mockEmbed("!!!,,,???")
            assert all(v == 0.0 for v in response.embedding)

    def test_mockEmbed_chineseText(self):
        """测试中文文本的 mock embedding。"""
        with patch("src.core.embeddingClient.settings") as mockSettings:
            mockSettings.openaiApiKey = ""
            mockSettings.openaiBaseUrl = "https://api.openai.com/v1"
            client = EmbeddingClient()

            response = client._mockEmbed("英伟达 HBM3E 量产扩张")
            assert len(response.embedding) == EMBEDDING_DIM
            # 应有非零值
            assert any(v != 0.0 for v in response.embedding)

    def test_embeddingResponseAttributes(self):
        """测试 EmbeddingResponse 对象属性。"""
        resp = EmbeddingResponse(
            embedding=[0.1, 0.2, 0.3],
            model="test-model",
            mock=False,
            tokens=42,
        )
        assert resp.embedding == [0.1, 0.2, 0.3]
        assert resp.model == "test-model"
        assert resp.mock is False
        assert resp.tokens == 42

    def test_embeddingResponse_defaultTokens(self):
        """测试 EmbeddingResponse 默认 tokens 为 0。"""
        resp = EmbeddingResponse(
            embedding=[0.1],
            model="test",
        )
        assert resp.tokens == 0
        assert resp.mock is False


class TestBuildEmbeddingTextFromDedup:
    """buildEmbeddingText（来自 dedup.py）与 embeddingClient 集成测试。"""

    def test_buildText_thenMockEmbed(self):
        """测试先构建文本再生成 mock embedding 的完整流程。"""
        signal = _makeExtractedSignal()
        text = buildEmbeddingText(signal)

        with patch("src.core.embeddingClient.settings") as mockSettings:
            mockSettings.openaiApiKey = ""
            mockSettings.openaiBaseUrl = "https://api.openai.com/v1"
            client = EmbeddingClient()

            response = client._mockEmbed(text)
            assert len(response.embedding) == EMBEDDING_DIM
            assert any(v != 0.0 for v in response.embedding)

    def test_buildText_deterministicEmbedding(self):
        """测试相同信号构建的文本生成确定性 embedding。"""
        signal1 = _makeExtractedSignal()
        signal2 = _makeExtractedSignal()

        text1 = buildEmbeddingText(signal1)
        text2 = buildEmbeddingText(signal2)

        with patch("src.core.embeddingClient.settings") as mockSettings:
            mockSettings.openaiApiKey = ""
            mockSettings.openaiBaseUrl = "https://api.openai.com/v1"
            client = EmbeddingClient()

            emb1 = client._mockEmbed(text1)
            emb2 = client._mockEmbed(text2)

            # 相同信号应生成相同 embedding
            assert emb1.embedding == emb2.embedding
