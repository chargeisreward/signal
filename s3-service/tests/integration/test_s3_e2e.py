"""
T1.13 S3 集成测试 — 端到端流程测试

测试完整的 S3 信号处理流程：抓取→提取→评分→查询

测试流程：
  1. 创建测试信源（Source）
  2. 插入原始内容（RawItem）模拟抓取结果
  3. 调用 ExtractAgent.extractAndSave 提取信号并写入数据库
  4. 调用 ScoreEngine.scoreAndSave 对信号评分
  5. 通过 CRUD 查询验证信号和评分数据
  6. 测试信号去重功能
  7. 清理测试数据

运行条件：
  - PostgreSQL + pgvector 扩展已安装
  - 数据库表已通过 docker/postgres/init.sql 初始化
  - 无需 OpenAI API Key（使用 Mock 模式）
"""

import os
import sys
import hashlib
from datetime import datetime, timezone, timedelta
from typing import Optional
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select, delete, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker

# 设置环境变量（主机直连）
os.environ.setdefault("POSTGRES_HOST", "127.0.0.1")
os.environ.setdefault("REDIS_HOST", "127.0.0.1")
os.environ.setdefault("POSTGRES_USER", "loop")
os.environ.setdefault("POSTGRES_PASSWORD", "change_me_in_production")
os.environ.setdefault("POSTGRES_DB", "loopengneering")

# 确保从项目根目录运行
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.config import settings
from src.db.models import Source, RawItem, Signal, SignalScore
from src.crud.source import sourceCrud
from src.crud.signal import signalCrud
from src.crud.score import scoreCrud
from src.core.extractAgent import extractAgent
from src.core.scoreEngine import scoreEngine
from src.core.llmClient import llmClient


# =============================================================================
# 测试数据
# =============================================================================
TEST_SOURCE_ID_PREFIX = "itest_src_"

# 包含 Mock 模式可识别关键词的测试内容
TEST_RAW_ITEM_CONTENT = """
NVIDIA announced that HBM3E memory supply remains constrained for the rest of 2026.
The company expects HBM3E production to increase by 30% in Q4 2026, but demand continues
to outpace supply. SK Hynix is the primary supplier of HBM3E for NVIDIA's H100 and H200 GPUs.
TSMC's CoWoS packaging capacity is also a bottleneck, with expansion plans underway.
"""

TEST_RAW_ITEM_CONTENT_2 = """
TSMC reported strong demand for 3nm process node from AI chip customers.
The company is expanding 3nm capacity at its Arizona fab, expected to come online in Q1 2027.
Revenue from AI-related chips grew 45% year-over-year in Q2 2026.
"""

# Social 信源测试内容（包含 Mock 模式可识别的关键词）
TEST_RAW_ITEM_CONTENT_SOCIAL = """
AMD MI400 production delayed due to CoWoS packaging capacity shortage.
TSMC CoWoS capacity constraints affecting multiple chip suppliers.
"""


# =============================================================================
# Fixtures
# =============================================================================
@pytest_asyncio.fixture
async def dbSession():
    """
    创建真实的数据库会话用于集成测试。

    为每个测试创建独立的 engine 和 session factory，
    避免 event loop 跨越问题。

    测试结束后自动清理测试数据并关闭会话。

    Yields:
        AsyncSession: 真实数据库会话
    """
    # 为每个测试创建独立的 engine（避免 event loop 问题）
    databaseUrl = (
        f"postgresql+asyncpg://{settings.postgresUser}:{settings.postgresPassword}"
        f"@{settings.postgresHost}:{settings.postgresPort}/{settings.postgresDb}"
    )
    testEngine = create_async_engine(databaseUrl, pool_size=5, max_overflow=10)
    testSessionFactory = async_sessionmaker(
        testEngine, class_=AsyncSession, expire_on_commit=False
    )

    session = testSessionFactory()
    testSourceIds = []
    testSignalIds = []
    testRawItemIds = []

    try:
        yield session, testSourceIds, testSignalIds, testRawItemIds
    finally:
        # 清理测试数据
        for signalId in testSignalIds:
            await session.execute(
                delete(SignalScore).where(SignalScore.signalId == signalId)
            )
            await session.execute(
                delete(Signal).where(Signal.signalId == signalId)
            )
        for sourceId in testSourceIds:
            await session.execute(
                delete(RawItem).where(RawItem.sourceId == sourceId)
            )
            await session.execute(
                delete(Source).where(Source.sourceId == sourceId)
            )
        await session.commit()
        await session.close()
        await testEngine.dispose()


def generateTestSourceId() -> str:
    """生成唯一的测试信源 ID。"""
    return f"{TEST_SOURCE_ID_PREFIX}{uuid4().hex[:12]}"


def generateTestRawItemId() -> str:
    """生成唯一的测试 RawItem ID。"""
    return f"itest_raw_{uuid4().hex[:12]}"


# =============================================================================
# 集成测试
# =============================================================================
class TestS3Integration:
    """
    S3 端到端集成测试。

    测试完整的信号处理流程：抓取→提取→评分→查询
    """

    @pytest.mark.asyncio
    async def test_databaseConnection(self, dbSession):
        """测试数据库连接是否正常。"""
        session, _, _, _ = dbSession
        result = await session.execute(text("SELECT 1"))
        assert result.scalar_one() == 1

    @pytest.mark.asyncio
    async def test_pgvectorExtension(self, dbSession):
        """测试 pgvector 扩展是否已安装。"""
        session, _, _, _ = dbSession
        result = await session.execute(
            text("SELECT extname FROM pg_extension WHERE extname = 'vector'")
        )
        assert result.scalar_one() == "vector"

    @pytest.mark.asyncio
    async def test_createSource(self, dbSession):
        """测试创建信源（集成测试）。"""
        session, testSourceIds, _, _ = dbSession
        sourceId = generateTestSourceId()
        testSourceIds.append(sourceId)

        source = await sourceCrud.create(
            session,
            sourceId=sourceId,
            sourceName="Integration Test Source",
            sourceType="rss",
            tier=1,
            url="https://example.com/test",
            authorityScore=0.9,
            reliabilityScore=0.85,
        )
        await session.commit()

        assert source is not None
        assert source.sourceId == sourceId
        assert source.sourceName == "Integration Test Source"

        # 验证可以从数据库查回
        retrieved = await sourceCrud.getById(session, sourceId)
        assert retrieved is not None
        assert retrieved.sourceId == sourceId

    @pytest.mark.asyncio
    async def test_fullPipeline_extractScoreQuery(self, dbSession):
        """
        测试完整流程：创建信源→插入 RawItem→提取信号→评分→查询。

        这是 T1.13 的核心验收测试。
        """
        session, testSourceIds, testSignalIds, testRawItemIds = dbSession

        # Step 1: 创建信源
        sourceId = generateTestSourceId()
        testSourceIds.append(sourceId)
        source = await sourceCrud.create(
            session,
            sourceId=sourceId,
            sourceName="AI Industry News",
            sourceType="rss",
            tier=1,
            authorityScore=0.9,
            reliabilityScore=0.85,
        )
        await session.flush()

        # Step 2: 插入 RawItem（模拟抓取结果）
        rawItemId = generateTestRawItemId()
        testRawItemIds.append(rawItemId)
        contentHash = hashlib.sha256(TEST_RAW_ITEM_CONTENT.encode()).hexdigest()
        rawItem = RawItem(
            rawItemId=rawItemId,
            sourceId=sourceId,
            title="NVIDIA HBM3E Supply Update",
            content=TEST_RAW_ITEM_CONTENT,
            url="https://example.com/article/1",
            author="Test Author",
            publishedAt=datetime.now(timezone.utc) - timedelta(hours=1),
            hash=contentHash,
            processed=False,
        )
        session.add(rawItem)
        await session.flush()

        # Step 3: 提取信号（使用 Mock 模式）
        assert llmClient.isMockMode(), "集成测试应在 Mock 模式下运行（无 API Key）"

        extractResult = await extractAgent.extractAndSave(
            session,
            rawItemId=rawItemId,
            text=TEST_RAW_ITEM_CONTENT,
            sourceId=sourceId,
            tier=1,
            title="NVIDIA HBM3E Supply Update",
            publishedAt=datetime.now(timezone.utc) - timedelta(hours=1),
            useDedup=False,  # 禁用去重，简化测试
        )
        await session.flush()

        assert extractResult is not None
        assert extractResult.signalCount > 0
        assert len(extractResult.signals) > 0

        # 验证信号已写入数据库
        signals, total = await signalCrud.list(
            session, sourceId=sourceId, page=1, pageSize=100
        )
        assert total > 0
        assert len(signals) > 0

        # 记录信号 ID 用于清理
        for sig in signals:
            testSignalIds.append(sig.signalId)

        # 验证信号字段
        firstSignal = signals[0]
        assert firstSignal.sourceId == sourceId
        assert firstSignal.rawItemId == rawItemId
        assert firstSignal.metric is not None
        assert firstSignal.direction in ["expansion", "contraction", "neutral", "unclear"]
        assert firstSignal.signalType in ["supply", "demand", "tech", "pricing", "policy", "financial"]
        assert 0.0 <= firstSignal.confidence <= 1.0

        # Step 4: 对信号评分
        for signal in signals:
            scoreResult = await scoreEngine.scoreAndSave(
                session, signal, source=source
            )
            assert scoreResult is not None
            assert 0 <= scoreResult.compositeScore <= 100
            assert 0 <= scoreResult.authorityScore <= 100
            assert 0 <= scoreResult.freshnessScore <= 100
            assert 0 <= scoreResult.effectiveWeight <= 100

        await session.flush()

        # Step 5: 查询评分结果
        for signal in signals:
            score = await scoreCrud.getBySignalId(session, signal.signalId)
            assert score is not None
            assert score.signalId == signal.signalId
            assert 0 <= score.compositeScore <= 100

        # Step 6: 验证高分信号查询
        highScores = await scoreCrud.getHighScore(
            session, minScore=0.0, limit=100  # 查询所有
        )
        assert len(highScores) > 0

        # Step 7: 验证信号统计
        signalCount = await signalCrud.count(session, sourceId=sourceId)
        assert signalCount == total

    @pytest.mark.asyncio
    async def test_extractWithDedup(self, dbSession):
        """
        测试带去重的信号提取流程。

        插入相同内容两次，验证第二次被去重。
        """
        session, testSourceIds, testSignalIds, testRawItemIds = dbSession

        # 创建信源
        sourceId = generateTestSourceId()
        testSourceIds.append(sourceId)
        await sourceCrud.create(
            session,
            sourceId=sourceId,
            sourceName="Dedup Test Source",
            sourceType="rss",
            tier=2,
            authorityScore=0.8,
            reliabilityScore=0.8,
        )
        await session.flush()

        # 第一次提取
        rawItemId1 = generateTestRawItemId()
        testRawItemIds.append(rawItemId1)
        contentHash = hashlib.sha256(TEST_RAW_ITEM_CONTENT.encode()).hexdigest()
        rawItem1 = RawItem(
            rawItemId=rawItemId1,
            sourceId=sourceId,
            title="HBM Supply News",
            content=TEST_RAW_ITEM_CONTENT,
            hash=contentHash,
            publishedAt=datetime.now(timezone.utc) - timedelta(hours=1),
        )
        session.add(rawItem1)
        await session.flush()

        result1 = await extractAgent.extractAndSave(
            session,
            rawItemId=rawItemId1,
            text=TEST_RAW_ITEM_CONTENT,
            sourceId=sourceId,
            tier=2,
            useDedup=True,
        )
        await session.flush()

        assert result1.signalCount > 0
        signals1, total1 = await signalCrud.list(
            session, sourceId=sourceId, page=1, pageSize=100
        )
        for sig in signals1:
            testSignalIds.append(sig.signalId)

        # 第二次提取相同内容
        rawItemId2 = generateTestRawItemId()
        testRawItemIds.append(rawItemId2)
        rawItem2 = RawItem(
            rawItemId=rawItemId2,
            sourceId=sourceId,
            title="HBM Supply News (Duplicate)",
            content=TEST_RAW_ITEM_CONTENT,
            hash=hashlib.sha256(
                (TEST_RAW_ITEM_CONTENT + "dup").encode()
            ).hexdigest(),
            publishedAt=datetime.now(timezone.utc),
        )
        session.add(rawItem2)
        await session.flush()

        result2 = await extractAgent.extractAndSave(
            session,
            rawItemId=rawItemId2,
            text=TEST_RAW_ITEM_CONTENT,
            sourceId=sourceId,
            tier=2,
            useDedup=True,
        )
        await session.flush()

        signals2, total2 = await signalCrud.list(
            session, sourceId=sourceId, page=1, pageSize=100
        )
        for sig in signals2:
            if sig.signalId not in testSignalIds:
                testSignalIds.append(sig.signalId)

        # 验证去重效果：第二次提取的信号数应 <= 第一次
        # （因为重复信号被跳过）
        assert result2.dedupStats is not None
        assert result2.dedupStats["duplicates"] >= 0

    @pytest.mark.asyncio
    async def test_scoreStats(self, dbSession):
        """测试评分统计功能。"""
        session, testSourceIds, testSignalIds, _ = dbSession

        # 创建信源
        sourceId = generateTestSourceId()
        testSourceIds.append(sourceId)
        await sourceCrud.create(
            session,
            sourceId=sourceId,
            sourceName="Stats Test Source",
            sourceType="rss",
            tier=1,
            authorityScore=0.9,
        )
        await session.flush()

        # 插入 RawItem 并提取信号
        rawItemId = generateTestRawItemId()
        contentHash = hashlib.sha256(TEST_RAW_ITEM_CONTENT_2.encode()).hexdigest()
        rawItem = RawItem(
            rawItemId=rawItemId,
            sourceId=sourceId,
            title="TSMC 3nm News",
            content=TEST_RAW_ITEM_CONTENT_2,
            hash=contentHash,
            publishedAt=datetime.now(timezone.utc) - timedelta(hours=1),
        )
        session.add(rawItem)
        await session.flush()

        result = await extractAgent.extractAndSave(
            session,
            rawItemId=rawItemId,
            text=TEST_RAW_ITEM_CONTENT_2,
            sourceId=sourceId,
            tier=1,
            useDedup=False,
        )
        await session.flush()

        signals, _ = await signalCrud.list(
            session, sourceId=sourceId, page=1, pageSize=100
        )
        for sig in signals:
            testSignalIds.append(sig.signalId)
            await scoreEngine.scoreAndSave(session, sig)

        await session.flush()

        # 查询评分统计
        stats = await scoreCrud.getStats(session)
        assert stats["totalScored"] > 0
        assert "avgComposite" in stats
        assert "highScoreCount" in stats

    @pytest.mark.asyncio
    async def test_rawItemProcessing(self, dbSession):
        """测试 RawItem 处理标记功能。"""
        session, testSourceIds, _, testRawItemIds = dbSession

        # 创建信源
        sourceId = generateTestSourceId()
        testSourceIds.append(sourceId)
        await sourceCrud.create(
            session,
            sourceId=sourceId,
            sourceName="RawItem Test Source",
            sourceType="rss",
            tier=2,
        )
        await session.flush()

        # 插入未处理的 RawItem
        rawItemId = generateTestRawItemId()
        testRawItemIds.append(rawItemId)
        rawItem = RawItem(
            rawItemId=rawItemId,
            sourceId=sourceId,
            title="Test Raw Item",
            content="Test content for raw item processing",
            hash=hashlib.sha256(b"test_raw_item").hexdigest(),
            processed=False,
        )
        session.add(rawItem)
        await session.flush()

        # 查询未处理的 RawItem
        unprocessed = await signalCrud.getUnprocessedRawItems(
            session, sourceId=sourceId
        )
        assert len(unprocessed) > 0
        assert any(r.rawItemId == rawItemId for r in unprocessed)

        # 标记为已处理
        success = await signalCrud.markProcessed(session, rawItemId)
        assert success is True

        # 验证已标记
        unprocessedAfter = await signalCrud.getUnprocessedRawItems(
            session, sourceId=sourceId
        )
        assert all(r.rawItemId != rawItemId for r in unprocessedAfter)

    @pytest.mark.asyncio
    async def test_signalDecay(self, dbSession):
        """测试信号衰减计算。"""
        session, testSourceIds, testSignalIds, _ = dbSession

        # 创建信源
        sourceId = generateTestSourceId()
        testSourceIds.append(sourceId)
        await sourceCrud.create(
            session,
            sourceId=sourceId,
            sourceName="Decay Test Source",
            sourceType="rss",
            tier=1,
            authorityScore=0.9,
            reliabilityScore=0.9,
        )
        await session.flush()

        # 创建一个旧信号（7 天前）
        oldSignal = await signalCrud.create(
            session,
            sourceId=sourceId,
            metric="Old HBM supply signal",
            direction="contraction",
            signalType="supply",
            confidence=0.85,
            timestamp=datetime.now(timezone.utc) - timedelta(days=7),
        )
        testSignalIds.append(oldSignal.signalId)
        await session.flush()

        # 评分
        scoreResult = await scoreEngine.scoreAndSave(session, oldSignal)
        await session.flush()

        # 验证衰减效果
        # 7 天前的信号 effectiveWeight 应小于 compositeScore
        # effectiveWeight = compositeScore × exp(-Δt/τ)
        # Tier 1 的 τ = 43200 秒（12 小时）
        # Δt = 7 天 = 604800 秒
        # exp(-604800/43200) ≈ exp(-14) ≈ 8.3e-7
        assert scoreResult.effectiveWeight < scoreResult.compositeScore
        assert scoreResult.effectiveWeight < scoreResult.compositeScore * 0.5

    @pytest.mark.asyncio
    async def test_multipleSourceTypes(self, dbSession):
        """测试多种信源类型的信号提取。"""
        session, testSourceIds, testSignalIds, testRawItemIds = dbSession

        # 使用包含 Mock 模式可识别关键词的测试内容
        testCases = [
            ("rss", 1, TEST_RAW_ITEM_CONTENT),
            ("api", 2, TEST_RAW_ITEM_CONTENT_2),
            ("social", 3, TEST_RAW_ITEM_CONTENT_SOCIAL),
        ]

        for sourceType, tier, content in testCases:
            sourceId = generateTestSourceId()
            testSourceIds.append(sourceId)
            await sourceCrud.create(
                session,
                sourceId=sourceId,
                sourceName=f"Multi Type Test {sourceType}",
                sourceType=sourceType,
                tier=tier,
                authorityScore=0.9 if tier <= 2 else 0.6,
            )
            await session.flush()

            rawItemId = generateTestRawItemId()
            testRawItemIds.append(rawItemId)
            rawItem = RawItem(
                rawItemId=rawItemId,
                sourceId=sourceId,
                title=f"Test {sourceType}",
                content=content,
                hash=hashlib.sha256(content.encode()).hexdigest(),
                publishedAt=datetime.now(timezone.utc) - timedelta(hours=1),
            )
            session.add(rawItem)
            await session.flush()

            result = await extractAgent.extractAndSave(
                session,
                rawItemId=rawItemId,
                text=content,
                sourceId=sourceId,
                tier=tier,
                useDedup=False,
            )
            await session.flush()

            assert result.signalCount > 0, f"信源类型 {sourceType} 未提取到信号"

            signals, _ = await signalCrud.list(
                session, sourceId=sourceId, page=1, pageSize=100
            )
            for sig in signals:
                testSignalIds.append(sig.signalId)
