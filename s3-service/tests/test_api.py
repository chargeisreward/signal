"""
T1.12 单元测试 — API 路由

使用 FastAPI TestClient + 依赖注入覆盖测试所有 API 路由：
  - sources API（健康检查、CRUD、批量导入、抓取）
  - signals API（健康检查、提取、查询、评分）
  - events API（健康检查、查询、统计）
  - conflicts API（健康检查、查询、解决）
  - ingest API（健康检查、任务触发、状态查询）
  - 根路由（/、/health）
"""

from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
from typing import Optional, List, Dict, Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.sources import router as sourcesRouter
from src.api.signals import router as signalsRouter
from src.api.events import router as eventsRouter
from src.api.conflicts import router as conflictsRouter
from src.api.ingest import router as ingestRouter
from src.db.database import getDb


# =============================================================================
# 辅助函数：创建模拟 ORM 对象
# =============================================================================
def makeSource(**kwargs):
    """创建模拟 Source ORM 对象。"""
    defaults = {
        "sourceId": "src_test_001",
        "sourceName": "Test Source",
        "sourceType": "rss",
        "tier": 1,
        "url": "https://example.com",
        "authorityScore": 0.9,
        "reliabilityScore": 0.85,
        "fetchInterval": 3600,
        "active": True,
        "config": {"feedUrl": "https://example.com/feed.xml"},
        "lastFetchedAt": datetime.now(timezone.utc) - timedelta(hours=1),
        "createdAt": datetime.now(timezone.utc) - timedelta(days=1),
        "updatedAt": datetime.now(timezone.utc) - timedelta(hours=1),
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def makeSignal(**kwargs):
    """创建模拟 Signal ORM 对象。"""
    defaults = {
        "signalId": "sig_test_001",
        "sourceId": "src_test_001",
        "rawItemId": "raw_test_001",
        "company": "NVIDIA",
        "metric": "HBM supply",
        "direction": "decreasing",
        "signalType": "supply",
        "confidence": 0.85,
        "region": "Global",
        "timestamp": datetime.now(timezone.utc) - timedelta(hours=2),
        "extractedAt": datetime.now(timezone.utc) - timedelta(hours=1),
        "meta": {"value": "shortage", "magnitude": "severe"},
        "tags": ["HBM", "memory"],
        "embedding": None,
        "createdAt": datetime.now(timezone.utc) - timedelta(hours=1),
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def makeEvent(**kwargs):
    """创建模拟 SignalEvent ORM 对象。"""
    defaults = {
        "eventId": "evt_001",
        "title": "HBM shortage event",
        "summary": "HBM supply shortage detected",
        "metric": "HBM supply",
        "dominantDirection": "contraction",
        "directionConsensus": 0.8,
        "signalCount": 3,
        "signalIds": ["sig_001", "sig_002", "sig_003"],
        "eventScore": 85.5,
        "status": "emerging",
        "competingHypotheses": None,
        "firstSignalAt": datetime.now(timezone.utc) - timedelta(hours=2),
        "lastSignalAt": datetime.now(timezone.utc) - timedelta(hours=1),
        "createdAt": datetime.now(timezone.utc) - timedelta(hours=2),
        "updatedAt": datetime.now(timezone.utc) - timedelta(hours=1),
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def makeConflict(**kwargs):
    """创建模拟 SignalConflict ORM 对象。"""
    defaults = {
        "conflictId": "conf_001",
        "signalIdA": "sig_001",
        "signalIdB": "sig_002",
        "metric": "HBM supply",
        "conflictType": "direction",
        "severity": 0.8,
        "resolved": False,
        "resolution": None,
        "createdAt": datetime.now(timezone.utc) - timedelta(hours=2),
        "resolvedAt": None,
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


# =============================================================================
# 测试用 FastAPI 应用（不使用 lifespan，避免连接数据库）
# =============================================================================
def createTestApp() -> FastAPI:
    """
    创建测试用 FastAPI 应用。

    注册所有路由但不执行 lifespan，避免连接数据库。

    Returns:
        FastAPI: 测试用应用实例
    """
    app = FastAPI()
    app.include_router(sourcesRouter)
    app.include_router(signalsRouter)
    app.include_router(eventsRouter)
    app.include_router(conflictsRouter)
    app.include_router(ingestRouter)

    @app.get("/")
    async def root():
        return {"service": "s3-service", "version": "0.1.0"}

    @app.get("/health")
    async def healthCheck():
        return {"status": "ok"}

    return app


@pytest.fixture
def mockDbSession():
    """
    创建 Mock 异步数据库会话。

    Returns:
        AsyncMock: 模拟 AsyncSession
    """
    db = AsyncMock()
    db.execute = AsyncMock()
    db.flush = AsyncMock()
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    db.close = AsyncMock()
    return db


@pytest.fixture
def client(mockDbSession):
    """
    创建测试客户端，覆盖 getDb 依赖。

    Args:
        mockDbSession: Mock 数据库会话

    Returns:
        TestClient: FastAPI 测试客户端
    """
    app = createTestApp()
    app.dependency_overrides[getDb] = lambda: mockDbSession
    return TestClient(app)


# =============================================================================
# 根路由测试
# =============================================================================
class TestRoot:
    """根路由测试。"""

    def test_root(self, client):
        """测试根路由。"""
        response = client.get("/")
        assert response.status_code == 200
        data = response.json()
        assert data["service"] == "s3-service"

    def test_health(self, client):
        """测试全局健康检查。"""
        response = client.get("/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "ok"


# =============================================================================
# Sources API 测试
# =============================================================================
class TestSourcesApi:
    """信源 API 路由测试。"""

    def test_healthCheck(self, client):
        """测试信源健康检查。"""
        response = client.get("/api/v1/sources/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "ok"
        assert data["module"] == "sources"

    @patch("src.api.sources.sourceCrud")
    def test_createSource_success(self, mockCrud, client, mockDbSession):
        """测试创建信源成功。"""
        mockCrud.getById = AsyncMock(return_value=None)
        mockCrud.create = AsyncMock(return_value=makeSource())

        response = client.post(
            "/api/v1/sources",
            json={
                "sourceId": "src_new_001",
                "sourceName": "New Source",
                "sourceType": "rss",
                "tier": 1,
                "url": "https://example.com",
            },
        )
        assert response.status_code == 201

    @patch("src.api.sources.sourceCrud")
    def test_createSource_conflict(self, mockCrud, client, mockDbSession):
        """测试创建信源冲突（sourceId 已存在）。"""
        mockCrud.getById = AsyncMock(return_value=makeSource())

        response = client.post(
            "/api/v1/sources",
            json={
                "sourceId": "src_test_001",
                "sourceName": "Existing Source",
                "sourceType": "rss",
                "tier": 1,
            },
        )
        assert response.status_code == 409

    @patch("src.api.sources.sourceCrud")
    def test_listSources(self, mockCrud, client, mockDbSession):
        """测试查询信源列表。"""
        mockCrud.list = AsyncMock(return_value=([makeSource()], 1))

        response = client.get("/api/v1/sources")
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 1
        assert len(data["items"]) == 1

    @patch("src.api.sources.sourceCrud")
    def test_getSource_success(self, mockCrud, client, mockDbSession):
        """测试查询单个信源成功。"""
        mockCrud.getById = AsyncMock(return_value=makeSource())

        response = client.get("/api/v1/sources/src_test_001")
        assert response.status_code == 200

    @patch("src.api.sources.sourceCrud")
    def test_getSource_notFound(self, mockCrud, client, mockDbSession):
        """测试查询不存在的信源。"""
        mockCrud.getById = AsyncMock(return_value=None)

        response = client.get("/api/v1/sources/nonexistent")
        assert response.status_code == 404

    @patch("src.api.sources.sourceCrud")
    def test_updateSource_success(self, mockCrud, client, mockDbSession):
        """测试更新信源成功。"""
        mockCrud.getById = AsyncMock(return_value=makeSource())
        mockCrud.update = AsyncMock(return_value=makeSource(sourceName="Updated"))

        response = client.patch(
            "/api/v1/sources/src_test_001",
            json={"sourceName": "Updated Name"},
        )
        assert response.status_code == 200

    @patch("src.api.sources.sourceCrud")
    def test_updateSource_notFound(self, mockCrud, client, mockDbSession):
        """测试更新不存在的信源。"""
        mockCrud.getById = AsyncMock(return_value=None)

        response = client.patch(
            "/api/v1/sources/nonexistent",
            json={"sourceName": "Updated"},
        )
        assert response.status_code == 404

    @patch("src.api.sources.sourceCrud")
    def test_deleteSource_success(self, mockCrud, client, mockDbSession):
        """测试删除信源成功。"""
        mockCrud.delete = AsyncMock(return_value=True)

        response = client.delete("/api/v1/sources/src_test_001")
        assert response.status_code == 204

    @patch("src.api.sources.sourceCrud")
    def test_deleteSource_notFound(self, mockCrud, client, mockDbSession):
        """测试删除不存在的信源。"""
        mockCrud.delete = AsyncMock(return_value=False)

        response = client.delete("/api/v1/sources/nonexistent")
        assert response.status_code == 404

    @patch("src.api.sources.sourceLoader")
    def test_importSources_success(self, mockLoader, client, mockDbSession):
        """测试批量导入信源成功。"""
        mockLoader.syncToDb = AsyncMock(return_value=(5, 3, 2, []))

        response = client.post("/api/v1/sources/import")
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 5
        assert data["inserted"] == 3
        assert data["updated"] == 2

    @patch("src.api.sources.sourceLoader")
    def test_importSources_fileNotFound(self, mockLoader, client, mockDbSession):
        """测试批量导入信源文件不存在。"""
        mockLoader.syncToDb = AsyncMock(side_effect=FileNotFoundError("config not found"))

        response = client.post("/api/v1/sources/import")
        assert response.status_code == 500

    @patch("src.api.sources.sourceCrud")
    def test_markSourceFetched_success(self, mockCrud, client, mockDbSession):
        """测试标记信源已抓取成功。"""
        mockCrud.getById = AsyncMock(return_value=makeSource())
        mockCrud.updateLastFetched = AsyncMock(return_value=makeSource())

        response = client.post("/api/v1/sources/src_test_001/fetch")
        assert response.status_code == 200

    @patch("src.api.sources.sourceCrud")
    def test_markSourceFetched_notFound(self, mockCrud, client, mockDbSession):
        """测试标记不存在的信源。"""
        mockCrud.getById = AsyncMock(return_value=None)

        response = client.post("/api/v1/sources/nonexistent/fetch")
        assert response.status_code == 404

    @patch("src.api.sources.sourceCrud")
    @patch("src.api.sources.ingestWorker")
    def test_ingestSource_success(self, mockWorker, mockCrud, client, mockDbSession):
        """测试触发单信源抓取成功。"""
        mockCrud.getById = AsyncMock(return_value=makeSource())
        mockResult = SimpleNamespace(
            totalCount=10,
            newCount=8,
            skippedCount=2,
            errorCount=0,
            errors=[],
            durationMs=500,
        )
        mockWorker.ingestSource = AsyncMock(return_value=mockResult)

        response = client.post("/api/v1/sources/src_test_001/ingest")
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 10

    @patch("src.api.sources.sourceCrud")
    def test_ingestSource_notFound(self, mockCrud, client, mockDbSession):
        """测试触发不存在的信源抓取。"""
        mockCrud.getById = AsyncMock(return_value=None)

        response = client.post("/api/v1/sources/nonexistent/ingest")
        assert response.status_code == 404

    @patch("src.api.sources.ingestWorker")
    def test_ingestByTier_success(self, mockWorker, client, mockDbSession):
        """测试按层级批量抓取成功。"""
        mockWorker.ingestByTier = AsyncMock(return_value=[{"sourceId": "src_001", "total": 5}])

        response = client.post("/api/v1/sources/ingest/tier/1")
        assert response.status_code == 200

    def test_ingestByTier_invalidTier(self, client):
        """测试无效层级。"""
        response = client.post("/api/v1/sources/ingest/tier/5")
        assert response.status_code == 400

    @patch("src.api.sources.ingestWorker")
    def test_ingestAll_success(self, mockWorker, client, mockDbSession):
        """测试抓取所有信源成功。"""
        mockWorker.ingestAll = AsyncMock(return_value=[{"sourceId": "src_001", "total": 5}])

        response = client.post("/api/v1/sources/ingest/all")
        assert response.status_code == 200


# =============================================================================
# Signals API 测试
# =============================================================================
class TestSignalsApi:
    """信号 API 路由测试。"""

    def test_health(self, client):
        """测试信号健康检查。"""
        response = client.get("/api/v1/signals/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "ok"

    @patch("src.api.signals.sourceCrud")
    @patch("src.api.signals.extractAgent")
    def test_extractSignals(self, mockAgent, mockSourceCrud, client, mockDbSession):
        """测试从文本提取信号。"""
        # mock 信源存在
        mockSourceCrud.getById = AsyncMock(return_value=makeSource())
        # mock 提取结果（使用真实 ExtractResult 对象）
        from src.schemas.signal import ExtractResult
        mockResult = ExtractResult(
            rawItemId=None,
            sourceId="src_001",
            signals=[],
            signalCount=0,
            extractionModel="gpt-4o",
            dedupStats=None,
        )
        mockAgent.extract = AsyncMock(return_value=mockResult)

        response = client.post(
            "/api/v1/signals/extract",
            json={
                "text": "NVIDIA HBM3E supply shortage reported",
                "sourceId": "src_001",
                "tier": 2,
            },
        )
        assert response.status_code == 200

    @patch("src.api.signals.extractAgent")
    def test_batchExtract(self, mockAgent, client, mockDbSession):
        """测试批量提取信号。"""
        from src.schemas.signal import BatchExtractResult
        mockResult = BatchExtractResult(
            processed=5,
            totalSignals=10,
            errors=0,
            details=[],
        )
        mockAgent.batchExtract = AsyncMock(return_value=mockResult)

        response = client.post(
            "/api/v1/signals/extract/batch",
            json={"sourceId": "src_001", "limit": 10},
        )
        assert response.status_code == 200

    @patch("src.api.signals.signalCrud")
    def test_listSignals(self, mockCrud, client, mockDbSession):
        """测试查询信号列表。"""
        mockCrud.list = AsyncMock(return_value=([makeSignal()], 1))

        response = client.get("/api/v1/signals")
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 1

    @patch("src.api.signals.signalCrud")
    def test_getSignal_success(self, mockCrud, client, mockDbSession):
        """测试查询单个信号成功。"""
        mockCrud.getById = AsyncMock(return_value=makeSignal())

        response = client.get("/api/v1/signals/sig_test_001")
        assert response.status_code == 200

    @patch("src.api.signals.signalCrud")
    def test_getSignal_notFound(self, mockCrud, client, mockDbSession):
        """测试查询不存在的信号。"""
        mockCrud.getById = AsyncMock(return_value=None)

        response = client.get("/api/v1/signals/nonexistent")
        assert response.status_code == 404

    @patch("src.api.signals.signalCrud")
    def test_getSignalStats(self, mockCrud, client, mockDbSession):
        """测试信号统计。"""
        mockCrud.count = AsyncMock(return_value=100)

        response = client.get("/api/v1/signals/stats")
        assert response.status_code == 200


# =============================================================================
# Events API 测试
# =============================================================================
class TestEventsApi:
    """事件 API 路由测试。"""

    def test_health(self, client):
        """测试事件健康检查。"""
        response = client.get("/api/v1/events/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "ok"

    @patch("src.api.events.eventCrud")
    def test_listEvents(self, mockCrud, client, mockDbSession):
        """测试查询事件列表。"""
        mockCrud.list = AsyncMock(return_value=([makeEvent()], 1))

        response = client.get("/api/v1/events")
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 1

    @patch("src.api.events.eventCrud")
    def test_getEvent_success(self, mockCrud, client, mockDbSession):
        """测试查询单个事件成功。"""
        mockCrud.getById = AsyncMock(return_value=makeEvent())

        response = client.get("/api/v1/events/evt_001")
        assert response.status_code == 200

    @patch("src.api.events.eventCrud")
    def test_getEvent_notFound(self, mockCrud, client, mockDbSession):
        """测试查询不存在的事件。"""
        mockCrud.getById = AsyncMock(return_value=None)

        response = client.get("/api/v1/events/nonexistent")
        assert response.status_code == 404

    @patch("src.api.events.eventCrud")
    def test_getEventStats(self, mockCrud, client, mockDbSession):
        """测试事件统计。"""
        # count 方法被调用 5 次（1 次总数 + 4 次按状态）
        mockCrud.count = AsyncMock(side_effect=[10, 3, 2, 4, 1])
        # db.execute 返回 avgScore
        avgResult = MagicMock()
        avgResult.scalar_one = MagicMock(return_value=75.5)
        mockDbSession.execute = AsyncMock(return_value=avgResult)

        response = client.get("/api/v1/events/stats")
        assert response.status_code == 200


# =============================================================================
# Conflicts API 测试
# =============================================================================
class TestConflictsApi:
    """冲突 API 路由测试。"""

    def test_health(self, client):
        """测试冲突健康检查。"""
        response = client.get("/api/v1/conflicts/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "ok"

    @patch("src.api.conflicts.conflictCrud")
    def test_listConflicts(self, mockCrud, client, mockDbSession):
        """测试查询冲突列表。"""
        mockCrud.list = AsyncMock(return_value=([makeConflict()], 1))

        response = client.get("/api/v1/conflicts")
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 1

    @patch("src.api.conflicts.conflictCrud")
    def test_getConflict_success(self, mockCrud, client, mockDbSession):
        """测试查询单个冲突成功。"""
        mockCrud.getById = AsyncMock(return_value=makeConflict())

        response = client.get("/api/v1/conflicts/conf_001")
        assert response.status_code == 200

    @patch("src.api.conflicts.conflictCrud")
    def test_getConflict_notFound(self, mockCrud, client, mockDbSession):
        """测试查询不存在的冲突。"""
        mockCrud.getById = AsyncMock(return_value=None)

        response = client.get("/api/v1/conflicts/nonexistent")
        assert response.status_code == 404

    @patch("src.api.conflicts.conflictCrud")
    def test_getConflictStats(self, mockCrud, client, mockDbSession):
        """测试冲突统计。"""
        # count 方法被调用 3 次（总数 + 未解决 + 已解决）
        mockCrud.count = AsyncMock(side_effect=[5, 3, 2])
        # db.execute 被调用 3 次（按类型统计）
        typeResult = MagicMock()
        typeResult.scalar_one = MagicMock(return_value=1)
        mockDbSession.execute = AsyncMock(return_value=typeResult)

        response = client.get("/api/v1/conflicts/stats")
        assert response.status_code == 200

    @patch("src.api.conflicts.conflictCrud")
    def test_resolveConflict_success(self, mockCrud, client, mockDbSession):
        """测试解决冲突成功。"""
        mockConflict = makeConflict()
        mockCrud.getById = AsyncMock(return_value=mockConflict)
        mockCrud.resolve = AsyncMock(return_value=None)

        response = client.post(
            "/api/v1/conflicts/conf_001/resolve",
            json={"resolution": "signal_a_wins"},
        )
        assert response.status_code == 200

    @patch("src.api.conflicts.conflictCrud")
    def test_resolveConflict_invalidResolution(self, mockCrud, client, mockDbSession):
        """测试解决冲突无效的 resolution。"""
        response = client.post(
            "/api/v1/conflicts/conf_001/resolve",
            json={"resolution": "invalid_value"},
        )
        assert response.status_code == 400

    @patch("src.api.conflicts.conflictCrud")
    def test_resolveConflict_notFound(self, mockCrud, client, mockDbSession):
        """测试解决不存在的冲突。"""
        mockCrud.getById = AsyncMock(return_value=None)

        response = client.post(
            "/api/v1/conflicts/nonexistent/resolve",
            json={"resolution": "signal_a_wins"},
        )
        assert response.status_code == 404


# =============================================================================
# Ingest API 测试
# =============================================================================
class TestIngestApi:
    """Ingest API 路由测试。"""

    def test_health(self, client):
        """测试 Ingest 健康检查。"""
        with patch("src.api.ingest.celeryApp") as mockApp:
            mockConn = MagicMock()
            mockConn.ensure_connection = MagicMock()
            mockConn.close = MagicMock()
            mockApp.connection = MagicMock(return_value=mockConn)
            mockApp.conf.beat_schedule = {"task1": {}, "task2": {}}

            response = client.get("/api/v1/ingest/health")
            assert response.status_code == 200

    @patch("src.api.ingest.ingestTier")
    def test_triggerIngestTier(self, mockTask, client):
        """测试触发 Tier 抓取。"""
        mockResult = MagicMock()
        mockResult.id = "task-001"
        mockTask.delay = MagicMock(return_value=mockResult)

        response = client.post("/api/v1/ingest/tier/1")
        assert response.status_code == 200

    @patch("src.api.ingest.ingestTier")
    def test_triggerIngestTier_invalid(self, mockTask, client):
        """测试触发无效 Tier。"""
        response = client.post("/api/v1/ingest/tier/5")
        assert response.status_code == 400

    @patch("src.api.ingest.ingestSource")
    def test_triggerIngestSource(self, mockTask, client):
        """测试触发单信源抓取。"""
        mockResult = MagicMock()
        mockResult.id = "task-002"
        mockTask.delay = MagicMock(return_value=mockResult)

        response = client.post("/api/v1/ingest/source/src_001")
        assert response.status_code == 200

    @patch("src.api.ingest.processSource")
    def test_triggerProcessSource(self, mockTask, client):
        """测试触发完整处理。"""
        mockResult = MagicMock()
        mockResult.id = "task-003"
        mockTask.delay = MagicMock(return_value=mockResult)

        response = client.post("/api/v1/ingest/process/src_001")
        assert response.status_code == 200

    @patch("src.api.ingest.processPending")
    def test_triggerProcessPending(self, mockTask, client):
        """测试触发处理未处理 raw_items。"""
        mockResult = MagicMock()
        mockResult.id = "task-004"
        mockTask.delay = MagicMock(return_value=mockResult)

        response = client.post("/api/v1/ingest/process-pending")
        assert response.status_code == 200

    @patch("src.api.ingest.processRawItem")
    def test_triggerProcessRawItem(self, mockTask, client):
        """测试触发处理单个 raw_item。"""
        mockResult = MagicMock()
        mockResult.id = "task-005"
        mockTask.delay = MagicMock(return_value=mockResult)

        response = client.post("/api/v1/ingest/raw-item/raw_001")
        assert response.status_code == 200

    def test_getTaskStatus(self, client):
        """测试查询任务状态。"""
        # AsyncResult 在函数内部导入，需要 patch celery.result.AsyncResult
        with patch("celery.result.AsyncResult") as mockAsyncResult:
            mockResult = MagicMock()
            mockResult.status = "PENDING"
            mockResult.successful = MagicMock(return_value=None)
            mockResult.result = None
            mockResult.date_done = None
            mockAsyncResult.return_value = mockResult

            response = client.get("/api/v1/ingest/tasks/task-001")
            assert response.status_code == 200
