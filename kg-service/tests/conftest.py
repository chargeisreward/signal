"""
KG Service — pytest 配置与 fixtures。

提供测试共用的 fixtures：
  - mockSettings: 测试用配置（强制 Mock 模式）
  - mockGraph: Mock 内存图
  - mockSignal: 测试用 S3 信号对象
  - mockEvent: 测试用 S3 事件对象
  - fixedNow: 固定时间
  - cleanMockGraph: 每个测试前清空 Mock 图
"""

import os
import sys
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
from typing import Any, Dict, List, Optional
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# =============================================================================
# 环境变量设置（必须在导入 src 模块前设置）
# =============================================================================
# 强制 Mock 模式（不连接真实 Neo4j）
os.environ.setdefault("NEO4J_HOST", "mock")
os.environ.setdefault("NEO4J_PORT", "7687")
os.environ.setdefault("NEO4J_USER", "neo4j")
os.environ.setdefault("NEO4J_PASSWORD", "change_me")
os.environ.setdefault("POSTGRES_HOST", "127.0.0.1")
os.environ.setdefault("REDIS_HOST", "127.0.0.1")
os.environ.setdefault("KG_WEBHOOK_SECRET", "test-webhook-secret")
os.environ.setdefault("WEIGHT_SIGNAL_BOOST_CAP", "0.20")
os.environ.setdefault("WEIGHT_CONFLICT_DISCOUNT_FACTOR", "0.30")

# 确保从 kg-service 目录运行
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# =============================================================================
# Fixtures
# =============================================================================
@pytest.fixture(autouse=True)
def cleanMockGraph():
    """
    每个测试前清空 Mock 图，确保测试隔离。

    autouse=True 表示自动应用到所有测试。
    """
    from src.db.neo4j_client import getMockGraph

    graph = getMockGraph()
    graph.clear()
    yield graph
    graph.clear()


@pytest.fixture
def mockGraph():
    """获取 Mock 内存图实例。"""
    from src.db.neo4j_client import getMockGraph

    return getMockGraph()


@pytest.fixture
def fixedNow():
    """固定当前时间，用于时间相关测试。"""
    return datetime(2026, 6, 21, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture
def mockSignal():
    """
    创建测试用 S3 信号对象。

    Returns:
        SimpleNamespace: 模拟 S3 信号对象
    """
    return SimpleNamespace(
        signalId="test-signal-001",
        sourceId="src_test_001",
        signalType="supply",
        company="NVIDIA",
        metric="HBM 产能",
        direction="decreasing",
        confidence=0.85,
        compositeScore=0.80,
        effectiveWeight=0.70,
        uncertainty=0.20,
        region="Global",
        timestamp=datetime.now(timezone.utc) - timedelta(hours=2),
        extractedAt=datetime.now(timezone.utc) - timedelta(hours=1),
        entities=["HBM3", "HBM3E"],
        meta={
            "value": "shortage",
            "magnitude": "severe",
            "product": "HBM3E",
        },
        tags=["HBM", "memory"],
    )


@pytest.fixture
def mockSignalDict():
    """创建测试用信号字典（用于 WeightEngine）。"""
    return {
        "signalId": "test-signal-001",
        "effectiveWeight": 0.70,
        "compositeScore": 0.80,
        "direction": "decreasing",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@pytest.fixture
def mockEvent():
    """
    创建测试用 S3 事件对象。

    Returns:
        SimpleNamespace: 模拟 S3 事件对象
    """
    return SimpleNamespace(
        eventId="evt_test_001",
        metric="HBM 产能",
        company="NVIDIA",
        status="emerging",
        dominantDirection="decreasing",
        directionConsensus=0.75,
        eventScore=0.80,
        cluster=["test-signal-001", "test-signal-002"],
        competingHypotheses=[
            {"hypothesisId": "hyp_001", "direction": "decreasing", "weight": 0.6},
            {"hypothesisId": "hyp_002", "direction": "expansion", "weight": 0.3},
        ],
        firstSignalAt=datetime.now(timezone.utc) - timedelta(hours=3),
        lastSignalAt=datetime.now(timezone.utc) - timedelta(hours=1),
        signalCount=2,
    )


@pytest.fixture
def competingHypotheses():
    """创建测试用竞争假设列表。"""
    return [
        {"hypothesisId": "hyp_001", "direction": "decreasing", "weight": 0.6},
        {"hypothesisId": "hyp_002", "direction": "expansion", "weight": 0.3},
    ]


@pytest.fixture
def sampleEdge():
    """创建测试用边属性字典。"""
    return {
        "edgeId": "edge_test_001",
        "edgeType": "SUPPLIED_BY",
        "fromNode": "prod_hbm3e",
        "toNode": "prod_h100",
        "baseWeight": 0.85,
        "dynamicWeight": 0.85,
        "signalBoost": 0.0,
        "conflictDiscount": 0.0,
        "direction": "constraint",
        "constraint": 0.95,
        "supportingSignals": [],
    }


@pytest.fixture
def sampleSignals():
    """创建测试用信号列表（用于权重计算）。"""
    now = datetime.now(timezone.utc)
    return [
        {
            "signalId": "sig_001",
            "effectiveWeight": 0.70,
            "compositeScore": 0.80,
            "direction": "decreasing",
            "timestamp": now - timedelta(hours=2),
        },
        {
            "signalId": "sig_002",
            "effectiveWeight": 0.60,
            "compositeScore": 0.75,
            "direction": "decreasing",
            "timestamp": now - timedelta(hours=1),
        },
        {
            "signalId": "sig_003",
            "effectiveWeight": 0.50,
            "compositeScore": 0.65,
            "direction": "expansion",
            "timestamp": now - timedelta(hours=3),
        },
    ]


@pytest.fixture
def mockNeo4jClient():
    """
    创建 Mock Neo4j 客户端（用于测试非 Mock 模式下的逻辑）。

    Returns:
        AsyncMock: 模拟 Neo4jClient
    """
    client = AsyncMock()
    client.run = AsyncMock(return_value=[])
    client.runOne = AsyncMock(return_value=None)
    client.runMany = AsyncMock(return_value=0)
    client.verifyConnectivity = AsyncMock(return_value=True)
    client.mockMode = False
    return client


@pytest.fixture
def webhookSecret():
    """获取测试用 Webhook 密钥。"""
    return "test-webhook-secret"
