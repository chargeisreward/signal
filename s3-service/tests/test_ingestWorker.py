"""
T1.12 单元测试 — Ingest Worker (ingest_worker.py)

测试内容：
  - IngestWorker 初始化
  - 并发控制参数
  - 速率限制参数
  - 全局单例
"""

from unittest.mock import patch

import pytest

from src.workers.ingest_worker import IngestWorker, ingestWorker


class TestIngestWorkerInit:
    """IngestWorker 初始化测试。"""

    def test_defaultInit(self):
        """测试默认初始化。"""
        worker = IngestWorker()
        assert worker.maxConcurrent == 5
        assert worker.rateLimitPerSecond == 1.0
        assert worker._semaphore is not None

    def test_customInit(self):
        """测试自定义参数初始化。"""
        worker = IngestWorker(maxConcurrent=10, rateLimitPerSecond=2.0)
        assert worker.maxConcurrent == 10
        assert worker.rateLimitPerSecond == 2.0

    def test_globalSingleton(self):
        """测试全局单例。"""
        assert ingestWorker is not None
        assert isinstance(ingestWorker, IngestWorker)


class TestIngestWorkerMethods:
    """IngestWorker 方法存在性测试。"""

    def test_hasIngestSource(self):
        """测试 ingestSource 方法存在。"""
        worker = IngestWorker()
        assert hasattr(worker, "ingestSource")
        assert callable(worker.ingestSource)

    def test_hasIngestByTier(self):
        """测试 ingestByTier 方法存在。"""
        worker = IngestWorker()
        assert hasattr(worker, "ingestByTier")
        assert callable(worker.ingestByTier)

    def test_hasIngestAll(self):
        """测试 ingestAll 方法存在。"""
        worker = IngestWorker()
        assert hasattr(worker, "ingestAll")
        assert callable(worker.ingestAll)

    def test_hasSaveRawItems(self):
        """测试 _saveRawItems 方法存在。"""
        worker = IngestWorker()
        assert hasattr(worker, "_saveRawItems")
        assert callable(worker._saveRawItems)


class TestCeleryAppConfig:
    """Celery 应用配置测试。"""

    def test_celeryAppExists(self):
        """测试 Celery 应用存在。"""
        from src.celery_app import celeryApp
        assert celeryApp is not None

    def test_beatScheduleExists(self):
        """测试 Beat 调度计划存在。"""
        from src.celery_app import celeryApp
        schedule = celeryApp.conf.beat_schedule
        assert "ingest-tier1" in schedule
        assert "ingest-tier2" in schedule
        assert "ingest-tier3" in schedule
        assert "process-pending" in schedule

    def test_taskRoutesExist(self):
        """测试任务路由配置存在。"""
        from src.celery_app import celeryApp
        routes = celeryApp.conf.task_routes
        assert "src.tasks.ingestTasks.ingestTier" in routes
        assert "src.tasks.ingestTasks.processPending" in routes

    def test_brokerUrl(self):
        """测试 Broker URL 格式。"""
        from src.celery_app import buildBrokerUrl
        url = buildBrokerUrl()
        assert url.startswith("redis://")

    def test_backendUrl(self):
        """测试 Backend URL 格式。"""
        from src.celery_app import buildBackendUrl
        url = buildBackendUrl()
        assert url.startswith("redis://")


class TestCeleryTasks:
    """Celery 任务定义测试。"""

    def test_tasksExist(self):
        """测试所有任务函数存在。"""
        from src.tasks.ingestTasks import (
            ingestTier,
            ingestSource,
            processSource,
            processPending,
            processRawItem,
        )
        assert hasattr(ingestTier, "delay")
        assert hasattr(ingestSource, "delay")
        assert hasattr(processSource, "delay")
        assert hasattr(processPending, "delay")
        assert hasattr(processRawItem, "delay")

    def test_taskNames(self):
        """测试任务名称正确。"""
        from src.tasks.ingestTasks import (
            ingestTier,
            ingestSource,
            processSource,
            processPending,
            processRawItem,
        )
        assert ingestTier.name == "src.tasks.ingestTasks.ingestTier"
        assert ingestSource.name == "src.tasks.ingestTasks.ingestSource"
        assert processSource.name == "src.tasks.ingestTasks.processSource"
        assert processPending.name == "src.tasks.ingestTasks.processPending"
        assert processRawItem.name == "src.tasks.ingestTasks.processRawItem"
