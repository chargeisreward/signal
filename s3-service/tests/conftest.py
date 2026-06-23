"""
S3 Service — pytest 配置与 fixtures

提供测试共用的 fixtures：
  - mockSettings: 测试用配置
  - mockSignal: 测试用 Signal 对象
  - mockSource: 测试用 Source 对象
  - mockDb: Mock 异步数据库会话
"""

import os
import sys
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict, Any, List
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# 主机直连 Postgres/Redis 需要设置（Docker 容器名无法解析）
os.environ.setdefault("POSTGRES_HOST", "127.0.0.1")
os.environ.setdefault("REDIS_HOST", "127.0.0.1")
os.environ.setdefault("POSTGRES_USER", "loop")
os.environ.setdefault("POSTGRES_PASSWORD", "change_me_in_production")
os.environ.setdefault("POSTGRES_DB", "loopengneering")

# 确保从项目根目录运行
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# =============================================================================
# Fixtures
# =============================================================================
@pytest.fixture
def mockSignal():
    """
    创建测试用 Signal Mock 对象。

    Returns:
        MagicMock: 模拟 Signal ORM 对象
    """
    signal = MagicMock()
    signal.signalId = "test-signal-001"
    signal.sourceId = "src_test_001"
    signal.company = "NVIDIA"
    signal.metric = "HBM supply"
    signal.direction = "decreasing"
    signal.confidence = 0.85
    signal.signalType = "supply"
    signal.region = "Global"
    signal.timestamp = datetime.now(timezone.utc) - timedelta(hours=2)
    signal.extractedAt = datetime.now(timezone.utc) - timedelta(hours=1)
    signal.meta = {
        "value": "shortage",
        "magnitude": "severe",
        "entities": ["HBM3", "HBM3E"],
    }
    signal.tags = ["HBM", "memory"]
    signal.embedding = None
    return signal


@pytest.fixture
def mockSource():
    """
    创建测试用 Source Mock 对象。

    Returns:
        MagicMock: 模拟 Source ORM 对象
    """
    source = MagicMock()
    source.sourceId = "src_test_001"
    source.sourceName = "Test Source"
    source.sourceType = "rss"
    source.tier = 1
    source.authorityScore = 0.9
    source.reliabilityScore = 0.85
    source.active = True
    source.config = {"adapter": "rss", "feedUrl": "https://example.com/feed.xml"}
    source.lastFetchedAt = datetime.now(timezone.utc) - timedelta(hours=1)
    return source


@pytest.fixture
def mockDb():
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
def fixedNow():
    """
    固定当前时间，用于时间相关测试。

    Returns:
        datetime: 固定的 UTC 时间
    """
    return datetime(2026, 6, 21, 12, 0, 0, tzinfo=timezone.utc)
