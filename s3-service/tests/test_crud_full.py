"""
T1.12 单元测试 — CRUD 操作完整覆盖

补充测试覆盖以下未覆盖的方法：
  - SignalCrud: findSimilar, getBySource, getByCompany, getByMetric,
                getUnprocessedRawItems, markProcessed, count, delete, createWithEmbedding
  - ScoreCrud: list, getHighScore, getStats
  - EventCrud: list, getByMetric, getByStatus, updateStatus, addSignal, count
  - ConflictCrud: list, getByMetric, getUnresolved, resolve, count
"""

from datetime import datetime, timezone, timedelta
from typing import Optional, List, Dict, Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.crud.signal import SignalCrud, signalCrud
from src.crud.score import ScoreCrud, scoreCrud
from src.crud.event import EventCrud, eventCrud
from src.crud.conflict import ConflictCrud, conflictCrud


# =============================================================================
# 辅助函数
# =============================================================================
def makeMockResult(scalar=None, scalarsList=None, rowcount=0, oneRow=None):
    """
    创建 Mock 数据库查询结果。

    Args:
        scalar: 单个标量结果
        scalarsList: 标量列表结果
        rowcount: 影响行数
        oneRow: 单行结果（用于 .one() 调用）

    Returns:
        MagicMock: 模拟的 Result 对象
    """
    result = MagicMock()
    result.scalar_one_or_none = MagicMock(return_value=scalar)
    result.scalar_one = MagicMock(return_value=scalar)
    result.scalars = MagicMock()
    scalarsMock = MagicMock()
    scalarsMock.all = MagicMock(return_value=scalarsList or [])
    result.scalars.return_value = scalarsMock
    result.rowcount = rowcount
    if oneRow is not None:
        result.one = MagicMock(return_value=oneRow)
    return result


def makeMockRow(**fields):
    """
    创建 Mock 行对象（用于 .one() 返回的 Row）。

    Args:
        **fields: 行字段

    Returns:
        SimpleNamespace: 模拟的行对象
    """
    from types import SimpleNamespace
    return SimpleNamespace(**fields)


# =============================================================================
# SignalCrud 完整测试
# =============================================================================
class TestSignalCrudFull:
    """SignalCrud 完整测试。"""

    @pytest.mark.asyncio
    async def test_createWithEmbedding(self):
        """测试创建带 embedding 的信号。"""
        crud = SignalCrud()
        db = AsyncMock()
        db.flush = AsyncMock()
        db.refresh = AsyncMock()

        signal = await crud.createWithEmbedding(
            db,
            sourceId="src_001",
            metric="HBM supply",
            direction="decreasing",
            signalType="supply",
            confidence=0.85,
            timestamp=datetime.now(timezone.utc),
            embedding=[0.1] * 1536,
        )
        assert signal is not None
        db.add.assert_called_once()

    @pytest.mark.asyncio
    async def test_findSimilar_withResults(self):
        """测试查找相似信号（有结果）。"""
        crud = SignalCrud()
        db = AsyncMock()
        mockSignal = MagicMock()
        # 模拟返回行列表 [(signal, distance), ...]
        # distance=0.05 → similarity=0.95 (>=0.92)
        mockRow = (mockSignal, 0.05)
        result = MagicMock()
        result.__iter__ = MagicMock(return_value=iter([mockRow]))
        db.execute = AsyncMock(return_value=result)

        similar = await crud.findSimilar(db, [0.1] * 1536, threshold=0.92)
        assert len(similar) == 1
        assert similar[0][0] is mockSignal
        assert similar[0][1] >= 0.92

    @pytest.mark.asyncio
    async def test_findSimilar_belowThreshold(self):
        """测试查找相似信号（相似度低于阈值）。"""
        crud = SignalCrud()
        db = AsyncMock()
        mockSignal = MagicMock()
        # distance=0.2 → similarity=0.8 (<0.92)
        mockRow = (mockSignal, 0.2)
        result = MagicMock()
        result.__iter__ = MagicMock(return_value=iter([mockRow]))
        db.execute = AsyncMock(return_value=result)

        similar = await crud.findSimilar(db, [0.1] * 1536, threshold=0.92)
        assert len(similar) == 0

    @pytest.mark.asyncio
    async def test_findSimilar_withFilters(self):
        """测试查找相似信号（带过滤条件）。"""
        crud = SignalCrud()
        db = AsyncMock()
        result = MagicMock()
        result.__iter__ = MagicMock(return_value=iter([]))
        db.execute = AsyncMock(return_value=result)

        similar = await crud.findSimilar(
            db,
            [0.1] * 1536,
            threshold=0.92,
            metric="HBM",
            company="NVIDIA",
        )
        assert len(similar) == 0

    @pytest.mark.asyncio
    async def test_getBySource(self):
        """测试按信源查询信号。"""
        crud = SignalCrud()
        db = AsyncMock()
        mockSignal = MagicMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalarsList=[mockSignal]))

        result = await crud.getBySource(db, "src_001")
        assert len(result) == 1

    @pytest.mark.asyncio
    async def test_getByCompany(self):
        """测试按公司查询信号。"""
        crud = SignalCrud()
        db = AsyncMock()
        mockSignal = MagicMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalarsList=[mockSignal]))

        result = await crud.getByCompany(db, "NVIDIA")
        assert len(result) == 1

    @pytest.mark.asyncio
    async def test_getByMetric(self):
        """测试按指标查询信号。"""
        crud = SignalCrud()
        db = AsyncMock()
        mockSignal = MagicMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalarsList=[mockSignal]))

        result = await crud.getByMetric(db, "HBM")
        assert len(result) == 1

    @pytest.mark.asyncio
    async def test_getUnprocessedRawItems_noFilter(self):
        """测试获取未处理 RawItem（无信源过滤）。"""
        crud = SignalCrud()
        db = AsyncMock()
        mockItem = MagicMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalarsList=[mockItem]))

        result = await crud.getUnprocessedRawItems(db)
        assert len(result) == 1

    @pytest.mark.asyncio
    async def test_getUnprocessedRawItems_withFilter(self):
        """测试获取未处理 RawItem（带信源过滤）。"""
        crud = SignalCrud()
        db = AsyncMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalarsList=[]))

        result = await crud.getUnprocessedRawItems(db, sourceId="src_001", limit=5)
        assert len(result) == 0

    @pytest.mark.asyncio
    async def test_markProcessed_success(self):
        """测试标记 RawItem 已处理成功。"""
        crud = SignalCrud()
        db = AsyncMock()
        db.execute = AsyncMock(return_value=makeMockResult(rowcount=1))

        result = await crud.markProcessed(db, "raw_001")
        assert result is True

    @pytest.mark.asyncio
    async def test_markProcessed_notFound(self):
        """测试标记不存在的 RawItem。"""
        crud = SignalCrud()
        db = AsyncMock()
        db.execute = AsyncMock(return_value=makeMockResult(rowcount=0))

        result = await crud.markProcessed(db, "nonexistent")
        assert result is False

    @pytest.mark.asyncio
    async def test_count_noFilters(self):
        """测试统计信号数量（无过滤）。"""
        crud = SignalCrud()
        db = AsyncMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalar=100))

        result = await crud.count(db)
        assert result == 100

    @pytest.mark.asyncio
    async def test_count_withFilters(self):
        """测试统计信号数量（带过滤）。"""
        crud = SignalCrud()
        db = AsyncMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalar=50))

        result = await crud.count(db, sourceId="src_001", signalType="supply")
        assert result == 50

    @pytest.mark.asyncio
    async def test_delete_success(self):
        """测试删除信号成功。"""
        crud = SignalCrud()
        db = AsyncMock()
        db.execute = AsyncMock(return_value=makeMockResult(rowcount=1))

        result = await crud.delete(db, "sig_001")
        assert result is True

    @pytest.mark.asyncio
    async def test_delete_notFound(self):
        """测试删除不存在的信号。"""
        crud = SignalCrud()
        db = AsyncMock()
        db.execute = AsyncMock(return_value=makeMockResult(rowcount=0))

        result = await crud.delete(db, "nonexistent")
        assert result is False

    @pytest.mark.asyncio
    async def test_list_withAllFilters(self):
        """测试分页查询信号列表（所有过滤条件）。"""
        crud = SignalCrud()
        db = AsyncMock()
        mockSignal = MagicMock()
        countResult = MagicMock()
        countResult.scalar_one = MagicMock(return_value=1)
        listResult = MagicMock()
        scalarsMock = MagicMock()
        scalarsMock.all = MagicMock(return_value=[mockSignal])
        listResult.scalars.return_value = scalarsMock

        db.execute = AsyncMock(side_effect=[countResult, listResult])

        items, total = await crud.list(
            db,
            sourceId="src_001",
            company="NVIDIA",
            signalType="supply",
            direction="decreasing",
            region="Global",
            startTime=datetime.now(timezone.utc) - timedelta(days=1),
            endTime=datetime.now(timezone.utc),
            minConfidence=0.7,
            page=1,
            pageSize=10,
        )
        assert total == 1
        assert len(items) == 1


# =============================================================================
# ScoreCrud 完整测试
# =============================================================================
class TestScoreCrudFull:
    """ScoreCrud 完整测试。"""

    @pytest.mark.asyncio
    async def test_list_noFilters(self):
        """测试分页查询评分列表（无过滤）。"""
        crud = ScoreCrud()
        db = AsyncMock()
        mockScore = MagicMock()
        countResult = MagicMock()
        countResult.scalar_one = MagicMock(return_value=1)
        listResult = MagicMock()
        scalarsMock = MagicMock()
        scalarsMock.all = MagicMock(return_value=[mockScore])
        listResult.scalars.return_value = scalarsMock

        db.execute = AsyncMock(side_effect=[countResult, listResult])

        items, total = await crud.list(db)
        assert total == 1
        assert len(items) == 1

    @pytest.mark.asyncio
    async def test_list_withFilters(self):
        """测试分页查询评分列表（带过滤）。"""
        crud = ScoreCrud()
        db = AsyncMock()
        mockScore = MagicMock()
        countResult = MagicMock()
        countResult.scalar_one = MagicMock(return_value=1)
        listResult = MagicMock()
        scalarsMock = MagicMock()
        scalarsMock.all = MagicMock(return_value=[mockScore])
        listResult.scalars.return_value = scalarsMock

        db.execute = AsyncMock(side_effect=[countResult, listResult])

        items, total = await crud.list(db, minScore=70.0, maxScore=90.0, page=1, pageSize=10)
        assert total == 1
        assert len(items) == 1

    @pytest.mark.asyncio
    async def test_getHighScore(self):
        """测试获取高分信号。"""
        crud = ScoreCrud()
        db = AsyncMock()
        mockScore = MagicMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalarsList=[mockScore]))

        result = await crud.getHighScore(db, minScore=70.0, limit=10)
        assert len(result) == 1

    @pytest.mark.asyncio
    async def test_getStats_empty(self):
        """测试评分统计（无数据）。"""
        crud = ScoreCrud()
        db = AsyncMock()
        # totalScored = 0
        db.execute = AsyncMock(return_value=makeMockResult(scalar=0))

        stats = await crud.getStats(db)
        assert stats["totalScored"] == 0
        assert stats["avgComposite"] == 0.0
        assert stats["highScoreCount"] == 0

    @pytest.mark.asyncio
    async def test_getStats_withData(self):
        """测试评分统计（有数据）。"""
        crud = ScoreCrud()
        db = AsyncMock()
        # 第一次 execute: totalScored = 10
        totalResult = MagicMock()
        totalResult.scalar_one = MagicMock(return_value=10)
        # 第二次 execute: avg row
        avgRow = makeMockRow(
            avgComposite=75.5,
            avgAuthority=0.85,
            avgFreshness=0.8,
            avgSpecificity=0.7,
            avgCorroboration=0.6,
            avgConflict=0.1,
            avgExtraction=0.85,
        )
        avgResult = MagicMock()
        avgResult.one = MagicMock(return_value=avgRow)
        # 第三次 execute: highScoreCount = 5
        highResult = MagicMock()
        highResult.scalar_one = MagicMock(return_value=5)

        db.execute = AsyncMock(side_effect=[totalResult, avgResult, highResult])

        stats = await crud.getStats(db)
        assert stats["totalScored"] == 10
        assert stats["avgComposite"] == 75.5
        assert stats["highScoreCount"] == 5

    @pytest.mark.asyncio
    async def test_upsert_withDecayedAt(self):
        """测试 upsert 评分（带 decayedAt）。"""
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
            decayedAt=datetime.now(timezone.utc),
        )
        assert result is mockScore


# =============================================================================
# EventCrud 完整测试
# =============================================================================
class TestEventCrudFull:
    """EventCrud 完整测试。"""

    @pytest.mark.asyncio
    async def test_list_noFilters(self):
        """测试分页查询事件列表（无过滤）。"""
        crud = EventCrud()
        db = AsyncMock()
        mockEvent = MagicMock()
        countResult = MagicMock()
        countResult.scalar_one = MagicMock(return_value=1)
        listResult = MagicMock()
        scalarsMock = MagicMock()
        scalarsMock.all = MagicMock(return_value=[mockEvent])
        listResult.scalars.return_value = scalarsMock

        db.execute = AsyncMock(side_effect=[countResult, listResult])

        items, total = await crud.list(db)
        assert total == 1
        assert len(items) == 1

    @pytest.mark.asyncio
    async def test_list_withAllFilters(self):
        """测试分页查询事件列表（所有过滤条件）。"""
        crud = EventCrud()
        db = AsyncMock()
        mockEvent = MagicMock()
        countResult = MagicMock()
        countResult.scalar_one = MagicMock(return_value=1)
        listResult = MagicMock()
        scalarsMock = MagicMock()
        scalarsMock.all = MagicMock(return_value=[mockEvent])
        listResult.scalars.return_value = scalarsMock

        db.execute = AsyncMock(side_effect=[countResult, listResult])

        items, total = await crud.list(
            db,
            metric="HBM",
            status="emerging",
            direction="contraction",
            minScore=70.0,
            startTime=datetime.now(timezone.utc) - timedelta(days=1),
            endTime=datetime.now(timezone.utc),
            page=1,
            pageSize=10,
        )
        assert total == 1
        assert len(items) == 1

    @pytest.mark.asyncio
    async def test_getByMetric(self):
        """测试按指标查询事件。"""
        crud = EventCrud()
        db = AsyncMock()
        mockEvent = MagicMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalarsList=[mockEvent]))

        result = await crud.getByMetric(db, "HBM")
        assert len(result) == 1

    @pytest.mark.asyncio
    async def test_getByStatus(self):
        """测试按状态查询事件。"""
        crud = EventCrud()
        db = AsyncMock()
        mockEvent = MagicMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalarsList=[mockEvent]))

        result = await crud.getByStatus(db, "emerging")
        assert len(result) == 1

    @pytest.mark.asyncio
    async def test_updateStatus_success(self):
        """测试更新事件状态成功。"""
        crud = EventCrud()
        db = AsyncMock()
        db.execute = AsyncMock(return_value=makeMockResult(rowcount=1))

        result = await crud.updateStatus(db, "evt_001", "resolved")
        assert result is True

    @pytest.mark.asyncio
    async def test_updateStatus_notFound(self):
        """测试更新不存在的事件状态。"""
        crud = EventCrud()
        db = AsyncMock()
        db.execute = AsyncMock(return_value=makeMockResult(rowcount=0))

        result = await crud.updateStatus(db, "nonexistent", "resolved")
        assert result is False

    @pytest.mark.asyncio
    async def test_addSignal(self):
        """测试添加信号到事件。"""
        crud = EventCrud()
        db = AsyncMock()
        db.flush = AsyncMock()

        result = await crud.addSignal(db, "sig_001", "evt_001", contributionWeight=0.8)
        assert result is not None
        db.add.assert_called_once()

    @pytest.mark.asyncio
    async def test_addSignal_noWeight(self):
        """测试添加信号到事件（无权重）。"""
        crud = EventCrud()
        db = AsyncMock()
        db.flush = AsyncMock()

        result = await crud.addSignal(db, "sig_001", "evt_001")
        assert result is not None

    @pytest.mark.asyncio
    async def test_count_noFilter(self):
        """测试统计事件数量（无过滤）。"""
        crud = EventCrud()
        db = AsyncMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalar=10))

        result = await crud.count(db)
        assert result == 10

    @pytest.mark.asyncio
    async def test_count_withStatus(self):
        """测试统计事件数量（按状态过滤）。"""
        crud = EventCrud()
        db = AsyncMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalar=5))

        result = await crud.count(db, status="emerging")
        assert result == 5

    @pytest.mark.asyncio
    async def test_create_withAllParams(self):
        """测试创建事件（所有参数）。"""
        crud = EventCrud()
        db = AsyncMock()
        db.flush = AsyncMock()
        db.refresh = AsyncMock()

        event = await crud.create(
            db,
            title="HBM shortage event",
            metric="HBM supply",
            summary="HBM supply shortage detected",
            dominantDirection="contraction",
            directionConsensus=0.85,
            signalCount=3,
            signalIds=["sig_001", "sig_002", "sig_003"],
            eventScore=85.5,
            status="emerging",
            competingHypotheses={"h1": 0.7, "h2": 0.3},
            firstSignalAt=datetime.now(timezone.utc) - timedelta(hours=2),
            lastSignalAt=datetime.now(timezone.utc) - timedelta(hours=1),
        )
        assert event is not None
        db.add.assert_called_once()


# =============================================================================
# ConflictCrud 完整测试
# =============================================================================
class TestConflictCrudFull:
    """ConflictCrud 完整测试。"""

    @pytest.mark.asyncio
    async def test_list_noFilters(self):
        """测试分页查询冲突列表（无过滤）。"""
        crud = ConflictCrud()
        db = AsyncMock()
        mockConflict = MagicMock()
        countResult = MagicMock()
        countResult.scalar_one = MagicMock(return_value=1)
        listResult = MagicMock()
        scalarsMock = MagicMock()
        scalarsMock.all = MagicMock(return_value=[mockConflict])
        listResult.scalars.return_value = scalarsMock

        db.execute = AsyncMock(side_effect=[countResult, listResult])

        items, total = await crud.list(db)
        assert total == 1
        assert len(items) == 1

    @pytest.mark.asyncio
    async def test_list_withAllFilters(self):
        """测试分页查询冲突列表（所有过滤条件）。"""
        crud = ConflictCrud()
        db = AsyncMock()
        mockConflict = MagicMock()
        countResult = MagicMock()
        countResult.scalar_one = MagicMock(return_value=1)
        listResult = MagicMock()
        scalarsMock = MagicMock()
        scalarsMock.all = MagicMock(return_value=[mockConflict])
        listResult.scalars.return_value = scalarsMock

        db.execute = AsyncMock(side_effect=[countResult, listResult])

        items, total = await crud.list(
            db,
            metric="HBM",
            conflictType="direction",
            resolved=False,
            minSeverity=0.5,
            page=1,
            pageSize=10,
        )
        assert total == 1
        assert len(items) == 1

    @pytest.mark.asyncio
    async def test_getByMetric(self):
        """测试按指标查询冲突。"""
        crud = ConflictCrud()
        db = AsyncMock()
        mockConflict = MagicMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalarsList=[mockConflict]))

        result = await crud.getByMetric(db, "HBM")
        assert len(result) == 1

    @pytest.mark.asyncio
    async def test_getUnresolved(self):
        """测试获取未解决的冲突。"""
        crud = ConflictCrud()
        db = AsyncMock()
        mockConflict = MagicMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalarsList=[mockConflict]))

        result = await crud.getUnresolved(db)
        assert len(result) == 1

    @pytest.mark.asyncio
    async def test_resolve_success(self):
        """测试解决冲突成功。"""
        crud = ConflictCrud()
        db = AsyncMock()
        db.execute = AsyncMock(return_value=makeMockResult(rowcount=1))

        result = await crud.resolve(db, "conf_001", "signal_a_wins")
        assert result is True

    @pytest.mark.asyncio
    async def test_resolve_notFound(self):
        """测试解决不存在的冲突。"""
        crud = ConflictCrud()
        db = AsyncMock()
        db.execute = AsyncMock(return_value=makeMockResult(rowcount=0))

        result = await crud.resolve(db, "nonexistent", "signal_a_wins")
        assert result is False

    @pytest.mark.asyncio
    async def test_count_noFilter(self):
        """测试统计冲突数量（无过滤）。"""
        crud = ConflictCrud()
        db = AsyncMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalar=10))

        result = await crud.count(db)
        assert result == 10

    @pytest.mark.asyncio
    async def test_count_withResolved(self):
        """测试统计冲突数量（按解决状态过滤）。"""
        crud = ConflictCrud()
        db = AsyncMock()
        db.execute = AsyncMock(return_value=makeMockResult(scalar=5))

        result = await crud.count(db, resolved=False)
        assert result == 5

    @pytest.mark.asyncio
    async def test_create_withAllParams(self):
        """测试创建冲突记录（所有参数）。"""
        crud = ConflictCrud()
        db = AsyncMock()
        db.flush = AsyncMock()
        db.refresh = AsyncMock()

        conflict = await crud.create(
            db,
            signalIdA="sig_001",
            signalIdB="sig_002",
            metric="HBM supply",
            conflictType="direction",
            severity=0.85,
        )
        assert conflict is not None
        db.add.assert_called_once()
