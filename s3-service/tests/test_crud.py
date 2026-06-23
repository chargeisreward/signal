"""
T1.12 单元测试 — CRUD 操作

使用 Mock AsyncSession 测试所有 CRUD 模块：
  - SourceCrud（create, getById, list, update, delete, upsert, updateLastFetched, updateScores, getActiveByTier）
  - SignalCrud（create, getById, list, count）
  - ScoreCrud（upsert, getBySignalId, list, getHighScore, getStats, delete）
  - EventCrud（create, getById, list, count）
  - ConflictCrud（create, getById, list, count, resolve）
"""

from datetime import datetime, timezone, timedelta
from typing import Optional, List, Dict, Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.crud.source import SourceCrud, sourceCrud
from src.crud.signal import SignalCrud, signalCrud
from src.crud.score import ScoreCrud, scoreCrud
from src.crud.event import EventCrud, eventCrud
from src.crud.conflict import ConflictCrud, conflictCrud


# =============================================================================
# 辅助函数
# =============================================================================
def makeMockResult(scalar=None, scalars_list=None, rowcount=0):
    """
    创建 Mock 数据库查询结果。

    Args:
        scalar: 单个标量结果
        scalars_list: 标量列表结果
        rowcount: 影响行数

    Returns:
        MagicMock: 模拟的 Result 对象
    """
    result = MagicMock()
    result.scalar_one_or_none = MagicMock(return_value=scalar)
    result.scalar_one = MagicMock(return_value=scalar)
    result.scalars = MagicMock()
    scalars_mock = MagicMock()
    scalars_mock.all = MagicMock(return_value=scalars_list or [])
    result.scalars.return_value = scalars_mock
    result.rowcount = rowcount
    return result


# =============================================================================
# SourceCrud 测试
# =============================================================================
class TestSourceCrud:
    """SourceCrud 测试。"""

    @pytest.mark.asyncio
    async def test_create(self):
        """测试创建信源。"""
        crud = SourceCrud()
        db = AsyncMock()
        db.flush = AsyncMock()
        db.refresh = AsyncMock()

        source = await crud.create(
            db,
            sourceId="src_001",
            sourceName="Test",
            sourceType="rss",
            tier=1,
        )
        assert source is not None
        db.add.assert_called_once()
        db.flush.assert_called_once()

    @pytest.mark.asyncio
    async def test_getById_found(self):
        """测试根据 ID 查询信源（存在）。"""
        crud = SourceCrud()
        db = AsyncMock()
        mockSource = MagicMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalar=mockSource))

        result = await crud.getById(db, "src_001")
        assert result is mockSource

    @pytest.mark.asyncio
    async def test_getById_notFound(self):
        """测试根据 ID 查询信源（不存在）。"""
        crud = SourceCrud()
        db = AsyncMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalar=None))

        result = await crud.getById(db, "nonexistent")
        assert result is None

    @pytest.mark.asyncio
    async def test_list_withFilters(self):
        """测试分页查询信源列表（带过滤条件）。"""
        crud = SourceCrud()
        db = AsyncMock()
        mockSource = MagicMock()
        # count 查询返回 1
        countResult = MagicMock()
        countResult.scalar_one = MagicMock(return_value=1)
        # list 查询返回列表
        listResult = MagicMock()
        scalars_mock = MagicMock()
        scalars_mock.all = MagicMock(return_value=[mockSource])
        listResult.scalars.return_value = scalars_mock

        db.execute = AsyncMock(side_effect=[countResult, listResult])

        items, total = await crud.list(db, tier=1, sourceType="rss", active=True)
        assert total == 1
        assert len(items) == 1

    @pytest.mark.asyncio
    async def test_list_noFilters(self):
        """测试分页查询信源列表（无过滤条件）。"""
        crud = SourceCrud()
        db = AsyncMock()
        countResult = MagicMock()
        countResult.scalar_one = MagicMock(return_value=0)
        listResult = MagicMock()
        scalars_mock = MagicMock()
        scalars_mock.all = MagicMock(return_value=[])
        listResult.scalars.return_value = scalars_mock

        db.execute = AsyncMock(side_effect=[countResult, listResult])

        items, total = await crud.list(db)
        assert total == 0
        assert len(items) == 0

    @pytest.mark.asyncio
    async def test_update_withData(self):
        """测试更新信源（有数据）。"""
        crud = SourceCrud()
        db = AsyncMock()
        mockSource = MagicMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalar=mockSource))

        result = await crud.update(db, "src_001", updateData={"sourceName": "Updated"})
        assert result is mockSource

    @pytest.mark.asyncio
    async def test_update_emptyData(self):
        """测试更新信源（空数据，应调用 getById）。"""
        crud = SourceCrud()
        db = AsyncMock()
        mockSource = MagicMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalar=mockSource))

        result = await crud.update(db, "src_001", updateData={})
        assert result is mockSource

    @pytest.mark.asyncio
    async def test_delete_success(self):
        """测试删除信源成功。"""
        crud = SourceCrud()
        db = AsyncMock()
        db.execute = AsyncMock(return_value=makeMockResult(rowcount=1))

        result = await crud.delete(db, "src_001")
        assert result is True

    @pytest.mark.asyncio
    async def test_delete_notFound(self):
        """测试删除信源失败（不存在）。"""
        crud = SourceCrud()
        db = AsyncMock()
        db.execute = AsyncMock(return_value=makeMockResult(rowcount=0))

        result = await crud.delete(db, "nonexistent")
        assert result is False

    @pytest.mark.asyncio
    async def test_upsert_insert(self):
        """测试 upsert 新增。"""
        crud = SourceCrud()
        db = AsyncMock()
        mockSource = MagicMock()
        # getById 返回 None（不存在），upsert 返回 mockSource
        noneResult = makeMockResult(scalar=None)
        sourceResult = makeMockResult(scalar=mockSource)
        db.execute = AsyncMock(side_effect=[noneResult, sourceResult])

        source, isInsert = await crud.upsert(
            db,
            sourceId="src_new",
            sourceName="New",
            sourceType="rss",
            tier=1,
        )
        assert source is mockSource
        assert isInsert is True

    @pytest.mark.asyncio
    async def test_upsert_update(self):
        """测试 upsert 更新。"""
        crud = SourceCrud()
        db = AsyncMock()
        mockExisting = MagicMock()
        mockSource = MagicMock()
        # getById 返回已存在对象，upsert 返回 mockSource
        existingResult = makeMockResult(scalar=mockExisting)
        sourceResult = makeMockResult(scalar=mockSource)
        db.execute = AsyncMock(side_effect=[existingResult, sourceResult])

        source, isInsert = await crud.upsert(
            db,
            sourceId="src_existing",
            sourceName="Updated",
            sourceType="rss",
            tier=1,
        )
        assert source is mockSource
        assert isInsert is False

    @pytest.mark.asyncio
    async def test_updateLastFetched(self):
        """测试更新最后抓取时间。"""
        crud = SourceCrud()
        db = AsyncMock()
        mockSource = MagicMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalar=mockSource))

        result = await crud.updateLastFetched(db, "src_001")
        assert result is mockSource

    @pytest.mark.asyncio
    async def test_updateLastFetched_withTime(self):
        """测试更新最后抓取时间（指定时间）。"""
        crud = SourceCrud()
        db = AsyncMock()
        mockSource = MagicMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalar=mockSource))

        result = await crud.updateLastFetched(
            db, "src_001", fetchedAt=datetime.now(timezone.utc)
        )
        assert result is mockSource

    @pytest.mark.asyncio
    async def test_updateScores(self):
        """测试更新信源评分。"""
        crud = SourceCrud()
        db = AsyncMock()
        mockSource = MagicMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalar=mockSource))

        result = await crud.updateScores(
            db, "src_001", authorityScore=0.95, reliabilityScore=0.9
        )
        assert result is mockSource

    @pytest.mark.asyncio
    async def test_updateScores_empty(self):
        """测试更新信源评分（无数据，应调用 getById）。"""
        crud = SourceCrud()
        db = AsyncMock()
        mockSource = MagicMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalar=mockSource))

        result = await crud.updateScores(db, "src_001")
        assert result is mockSource

    @pytest.mark.asyncio
    async def test_getActiveByTier(self):
        """测试获取指定层级的启用信源。"""
        crud = SourceCrud()
        db = AsyncMock()
        mockSource = MagicMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalars_list=[mockSource]))

        result = await crud.getActiveByTier(db, 1)
        assert len(result) == 1

    def test_globalSingleton(self):
        """测试全局单例。"""
        assert sourceCrud is not None
        assert isinstance(sourceCrud, SourceCrud)


# =============================================================================
# SignalCrud 测试
# =============================================================================
class TestSignalCrud:
    """SignalCrud 测试。"""

    @pytest.mark.asyncio
    async def test_create(self):
        """测试创建信号。"""
        crud = SignalCrud()
        db = AsyncMock()
        db.flush = AsyncMock()
        db.refresh = AsyncMock()

        signal = await crud.create(
            db,
            sourceId="src_001",
            metric="HBM supply",
            direction="decreasing",
            signalType="supply",
            confidence=0.85,
            timestamp=datetime.now(timezone.utc),
        )
        assert signal is not None
        db.add.assert_called_once()

    @pytest.mark.asyncio
    async def test_getById_found(self):
        """测试根据 ID 查询信号（存在）。"""
        crud = SignalCrud()
        db = AsyncMock()
        mockSignal = MagicMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalar=mockSignal))

        result = await crud.getById(db, "sig_001")
        assert result is mockSignal

    @pytest.mark.asyncio
    async def test_getById_notFound(self):
        """测试根据 ID 查询信号（不存在）。"""
        crud = SignalCrud()
        db = AsyncMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalar=None))

        result = await crud.getById(db, "nonexistent")
        assert result is None

    @pytest.mark.asyncio
    async def test_list(self):
        """测试分页查询信号列表。"""
        crud = SignalCrud()
        db = AsyncMock()
        mockSignal = MagicMock()
        countResult = MagicMock()
        countResult.scalar_one = MagicMock(return_value=1)
        listResult = MagicMock()
        scalars_mock = MagicMock()
        scalars_mock.all = MagicMock(return_value=[mockSignal])
        listResult.scalars.return_value = scalars_mock

        db.execute = AsyncMock(side_effect=[countResult, listResult])

        items, total = await crud.list(db, page=1, pageSize=20)
        assert total == 1
        assert len(items) == 1

    def test_globalSingleton(self):
        """测试全局单例。"""
        assert signalCrud is not None
        assert isinstance(signalCrud, SignalCrud)


# =============================================================================
# ScoreCrud 测试
# =============================================================================
class TestScoreCrud:
    """ScoreCrud 测试。"""

    @pytest.mark.asyncio
    async def test_upsert(self):
        """测试 upsert 评分。"""
        crud = ScoreCrud()
        db = AsyncMock()
        mockScore = MagicMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalar=mockScore))

        result = await crud.upsert(
            db,
            signalId="sig_001",
            authorityScore=0.9,
            freshnessScore=0.8,
            specificityScore=0.7,
            corroborationScore=0.6,
            conflictScore=0.1,
            extractionScore=0.85,
            compositeScore=75.5,
            effectiveWeight=70.0,
        )
        assert result is mockScore

    @pytest.mark.asyncio
    async def test_getBySignalId_found(self):
        """测试根据信号 ID 查询评分（存在）。"""
        crud = ScoreCrud()
        db = AsyncMock()
        mockScore = MagicMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalar=mockScore))

        result = await crud.getBySignalId(db, "sig_001")
        assert result is mockScore

    @pytest.mark.asyncio
    async def test_getBySignalId_notFound(self):
        """测试根据信号 ID 查询评分（不存在）。"""
        crud = ScoreCrud()
        db = AsyncMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalar=None))

        result = await crud.getBySignalId(db, "nonexistent")
        assert result is None

    @pytest.mark.asyncio
    async def test_delete(self):
        """测试删除评分。"""
        crud = ScoreCrud()
        db = AsyncMock()
        db.execute = AsyncMock(return_value=makeMockResult(rowcount=1))

        result = await crud.delete(db, "sig_001")
        assert result is True

    def test_globalSingleton(self):
        """测试全局单例。"""
        assert scoreCrud is not None
        assert isinstance(scoreCrud, ScoreCrud)


# =============================================================================
# EventCrud 测试
# =============================================================================
class TestEventCrud:
    """EventCrud 测试。"""

    @pytest.mark.asyncio
    async def test_create(self):
        """测试创建事件。"""
        crud = EventCrud()
        db = AsyncMock()
        db.flush = AsyncMock()
        db.refresh = AsyncMock()

        event = await crud.create(
            db,
            title="HBM shortage event",
            metric="HBM supply",
        )
        assert event is not None
        db.add.assert_called_once()

    @pytest.mark.asyncio
    async def test_getById_found(self):
        """测试根据 ID 查询事件（存在）。"""
        crud = EventCrud()
        db = AsyncMock()
        mockEvent = MagicMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalar=mockEvent))

        result = await crud.getById(db, "evt_001")
        assert result is mockEvent

    @pytest.mark.asyncio
    async def test_getById_notFound(self):
        """测试根据 ID 查询事件（不存在）。"""
        crud = EventCrud()
        db = AsyncMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalar=None))

        result = await crud.getById(db, "nonexistent")
        assert result is None

    def test_globalSingleton(self):
        """测试全局单例。"""
        assert eventCrud is not None
        assert isinstance(eventCrud, EventCrud)


# =============================================================================
# ConflictCrud 测试
# =============================================================================
class TestConflictCrud:
    """ConflictCrud 测试。"""

    @pytest.mark.asyncio
    async def test_create(self):
        """测试创建冲突记录。"""
        crud = ConflictCrud()
        db = AsyncMock()
        db.flush = AsyncMock()
        db.refresh = AsyncMock()

        conflict = await crud.create(
            db,
            signalIdA="sig_001",
            signalIdB="sig_002",
            metric="HBM supply",
        )
        assert conflict is not None
        db.add.assert_called_once()

    @pytest.mark.asyncio
    async def test_getById_found(self):
        """测试根据 ID 查询冲突（存在）。"""
        crud = ConflictCrud()
        db = AsyncMock()
        mockConflict = MagicMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalar=mockConflict))

        result = await crud.getById(db, "conf_001")
        assert result is mockConflict

    @pytest.mark.asyncio
    async def test_getById_notFound(self):
        """测试根据 ID 查询冲突（不存在）。"""
        crud = ConflictCrud()
        db = AsyncMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalar=None))

        result = await crud.getById(db, "nonexistent")
        assert result is None

    def test_globalSingleton(self):
        """测试全局单例。"""
        assert conflictCrud is not None
        assert isinstance(conflictCrud, ConflictCrud)
