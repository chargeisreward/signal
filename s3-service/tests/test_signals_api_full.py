"""
T1.12 单元测试 — Signals API 完整路由覆盖

补充测试覆盖以下未覆盖的 signals API 路由：
  - POST /api/v1/signals/extract/batch（已有，补充错误场景）
  - GET /api/v1/signals/dedup/stats
  - POST /api/v1/signals/score/batch
  - GET /api/v1/signals/scores/high
  - GET /api/v1/signals/scores/stats
  - GET /api/v1/signals/{signalId}/score
  - POST /api/v1/signals/{signalId}/score
  - GET /api/v1/signals（带 minScore 过滤）
  - POST /api/v1/signals/extract（带 rawItemId）
  - POST /api/v1/signals/extract（信源不存在）
"""

from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
from typing import Optional, List, Dict, Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.signals import router as signalsRouter
from src.db.database import getDb
from src.schemas.signal import ExtractResult, BatchExtractResult
from src.schemas.score import BatchScoreResult
from src.schemas.dedup import DedupStats


# =============================================================================
# 辅助函数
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


def makeScore(**kwargs):
    """创建模拟 SignalScore ORM 对象。"""
    defaults = {
        "signalId": "sig_test_001",
        "authorityScore": 85.0,
        "freshnessScore": 80.0,
        "specificityScore": 75.0,
        "corroborationScore": 70.0,
        "conflictScore": 90.0,
        "extractionScore": 85.0,
        "compositeScore": 82.5,
        "effectiveWeight": 78.0,
        "scoredAt": datetime.now(timezone.utc),
        "decayedAt": None,
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


# =============================================================================
# 测试用 FastAPI 应用
# =============================================================================
def createTestApp() -> FastAPI:
    """
    创建测试用 FastAPI 应用。

    Returns:
        FastAPI: 测试用应用实例
    """
    app = FastAPI()
    app.include_router(signalsRouter)
    return app


@pytest.fixture
def mockDbSession():
    """创建 Mock 异步数据库会话。"""
    db = AsyncMock()
    db.execute = AsyncMock()
    db.flush = AsyncMock()
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    db.close = AsyncMock()
    return db


@pytest.fixture
def client(mockDbSession):
    """创建测试客户端，覆盖 getDb 依赖。"""
    app = createTestApp()
    app.dependency_overrides[getDb] = lambda: mockDbSession
    return TestClient(app)


# =============================================================================
# Signals API 完整路由测试
# =============================================================================
class TestSignalsApiFull:
    """Signals API 完整路由测试。"""

    @patch("src.api.signals.sourceCrud")
    def test_extractSignals_sourceNotFound(self, mockSourceCrud, client, mockDbSession):
        """测试从文本提取信号（信源不存在）。"""
        mockSourceCrud.getById = AsyncMock(return_value=None)

        response = client.post(
            "/api/v1/signals/extract",
            json={
                "text": "NVIDIA HBM3E supply shortage reported",
                "sourceId": "nonexistent",
                "tier": 2,
            },
        )
        assert response.status_code == 404

    @patch("src.api.signals.sourceCrud")
    @patch("src.api.signals.extractAgent")
    def test_extractSignals_withRawItemId(
        self, mockAgent, mockSourceCrud, client, mockDbSession
    ):
        """测试从文本提取信号（带 rawItemId，调用 extractAndSave）。"""
        mockSourceCrud.getById = AsyncMock(return_value=makeSource())
        mockResult = ExtractResult(
            rawItemId="raw_001",
            sourceId="src_001",
            signals=[],
            signalCount=0,
            extractionModel="gpt-4o",
            dedupStats=None,
        )
        mockAgent.extractAndSave = AsyncMock(return_value=mockResult)

        response = client.post(
            "/api/v1/signals/extract",
            json={
                "text": "NVIDIA HBM3E supply shortage reported",
                "sourceId": "src_001",
                "tier": 2,
                "rawItemId": "raw_001",
            },
        )
        assert response.status_code == 200

    @patch("src.api.signals.dedupEngine")
    def test_dedupStats(self, mockDedup, client, mockDbSession):
        """测试获取去重统计。"""
        mockStats = DedupStats(
            totalSignals=100,
            signalsWithEmbedding=95,
            duplicateRate=0.05,
            threshold=0.92,
            mockMode=True,
            embeddingModel="text-embedding-3-small",
        )
        mockDedup.getStats = AsyncMock(return_value=mockStats)

        response = client.get("/api/v1/signals/dedup/stats")
        assert response.status_code == 200
        data = response.json()
        assert data["totalSignals"] == 100

    @patch("src.api.signals.scoreEngine")
    def test_batchScoreSignals(self, mockEngine, client, mockDbSession):
        """测试批量评分。"""
        mockResult = {
            "processed": 10,
            "scored": 8,
            "errors": 2,
            "avgCompositeScore": 75.5,
        }
        mockEngine.batchScore = AsyncMock(return_value=mockResult)

        response = client.post(
            "/api/v1/signals/score/batch",
            json={"sourceId": "src_001", "limit": 10},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["processed"] == 10

    @patch("src.api.signals.scoreCrud")
    def test_getHighScoreSignals(self, mockCrud, client, mockDbSession):
        """测试获取高分信号。"""
        mockCrud.getHighScore = AsyncMock(return_value=[makeScore()])

        response = client.get("/api/v1/signals/scores/high")
        assert response.status_code == 200
        data = response.json()
        assert len(data) == 1

    @patch("src.api.signals.scoreCrud")
    def test_getHighScoreSignals_withParams(self, mockCrud, client, mockDbSession):
        """测试获取高分信号（带参数）。"""
        mockCrud.getHighScore = AsyncMock(return_value=[makeScore()])

        response = client.get("/api/v1/signals/scores/high?minScore=80&limit=5")
        assert response.status_code == 200

    @patch("src.api.signals.scoreCrud")
    def test_scoreStats(self, mockCrud, client, mockDbSession):
        """测试评分统计。"""
        mockStats = {
            "totalScored": 100,
            "avgComposite": 75.5,
            "avgAuthority": 85.0,
            "avgFreshness": 80.0,
            "avgSpecificity": 75.0,
            "avgCorroboration": 70.0,
            "avgConflict": 90.0,
            "avgExtraction": 85.0,
            "highScoreCount": 30,
        }
        mockCrud.getStats = AsyncMock(return_value=mockStats)

        response = client.get("/api/v1/signals/scores/stats")
        assert response.status_code == 200
        data = response.json()
        assert data["totalScored"] == 100

    @patch("src.api.signals.scoreCrud")
    def test_getSignalScore_success(self, mockCrud, client, mockDbSession):
        """测试查询单个信号评分成功。"""
        mockCrud.getBySignalId = AsyncMock(return_value=makeScore())

        response = client.get("/api/v1/signals/sig_001/score")
        assert response.status_code == 200

    @patch("src.api.signals.scoreCrud")
    def test_getSignalScore_notFound(self, mockCrud, client, mockDbSession):
        """测试查询不存在的信号评分。"""
        mockCrud.getBySignalId = AsyncMock(return_value=None)

        response = client.get("/api/v1/signals/nonexistent/score")
        assert response.status_code == 404

    @patch("src.api.signals.signalCrud")
    @patch("src.api.signals.scoreEngine")
    @patch("src.api.signals.scoreCrud")
    def test_scoreSingleSignal_success(
        self, mockScoreCrud, mockEngine, mockSignalCrud, client, mockDbSession
    ):
        """测试对单个信号评分成功。"""
        mockSignalCrud.getById = AsyncMock(return_value=makeSignal())
        mockEngine.scoreAndSave = AsyncMock(return_value=makeScore())
        mockScoreCrud.getBySignalId = AsyncMock(return_value=makeScore())

        response = client.post("/api/v1/signals/sig_001/score")
        assert response.status_code == 200

    @patch("src.api.signals.signalCrud")
    def test_scoreSingleSignal_notFound(self, mockCrud, client, mockDbSession):
        """测试对不存在的信号评分。"""
        mockCrud.getById = AsyncMock(return_value=None)

        response = client.post("/api/v1/signals/nonexistent/score")
        assert response.status_code == 404

    @patch("src.api.signals.signalCrud")
    def test_listSignals_withMinScore(self, mockCrud, client, mockDbSession):
        """测试查询信号列表（带 minScore 过滤，走 join 分支）。"""
        # minScore 走 join 分支，需要 mock db.execute
        mockSignal = makeSignal()
        # count 查询
        countResult = MagicMock()
        countResult.scalar_one = MagicMock(return_value=1)
        # list 查询
        listResult = MagicMock()
        scalarsMock = MagicMock()
        scalarsMock.all = MagicMock(return_value=[mockSignal])
        listResult.scalars.return_value = scalarsMock

        mockDbSession.execute = AsyncMock(side_effect=[countResult, listResult])

        response = client.get("/api/v1/signals?minScore=70")
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 1

    @patch("src.api.signals.signalCrud")
    def test_listSignals_withMinScoreAndFilters(self, mockCrud, client, mockDbSession):
        """测试查询信号列表（带 minScore 和其他过滤条件）。"""
        mockSignal = makeSignal()
        countResult = MagicMock()
        countResult.scalar_one = MagicMock(return_value=1)
        listResult = MagicMock()
        scalarsMock = MagicMock()
        scalarsMock.all = MagicMock(return_value=[mockSignal])
        listResult.scalars.return_value = scalarsMock

        mockDbSession.execute = AsyncMock(side_effect=[countResult, listResult])

        response = client.get(
            "/api/v1/signals?minScore=70&company=NVIDIA&signalType=supply&direction=decreasing"
        )
        assert response.status_code == 200

    @patch("src.api.signals.signalCrud")
    def test_getSignalStats_withTypes(self, mockCrud, client, mockDbSession):
        """测试信号统计（按类型统计）。"""
        # count 被调用 7 次（1 次总数 + 6 次按类型）
        mockCrud.count = AsyncMock(side_effect=[100, 30, 20, 15, 10, 5, 20])

        response = client.get("/api/v1/signals/stats")
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 100
        assert "byType" in data
