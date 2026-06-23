"""
T1.12 单元测试 — SourceLoader 信源配置加载器

测试内容：
  - SourceLoader 初始化
  - loadConfig 方法（文件不存在、空文件、有效配置）
  - syncToDb 方法（新增、更新、错误处理）
  - syncFromFile 方法
"""

import os
import tempfile
from pathlib import Path
from typing import List, Dict, Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import yaml

from src.core.sourceLoader import SourceLoader, sourceLoader
from src.crud.source import sourceCrud


# =============================================================================
# 测试数据
# =============================================================================
VALID_CONFIG = {
    "sources": [
        {
            "sourceId": "src_rss_001",
            "sourceName": "SemiAnalysis",
            "sourceType": "rss",
            "tier": 1,
            "url": "https://example.com/feed.xml",
            "authorityScore": 0.95,
            "reliabilityScore": 0.9,
        },
        {
            "sourceId": "src_api_001",
            "sourceName": "ArXiv AI",
            "sourceType": "api",
            "tier": 2,
            "url": "https://export.arxiv.org/api/query",
        },
    ]
}


# =============================================================================
# SourceLoader 初始化测试
# =============================================================================
class TestSourceLoaderInit:
    """SourceLoader 初始化测试。"""

    def test_defaultConfigPath(self):
        """测试默认配置路径。"""
        loader = SourceLoader()
        assert loader.configPath == "config/source_config.yaml"

    def test_customConfigPath(self):
        """测试自定义配置路径。"""
        loader = SourceLoader(configPath="/custom/path.yaml")
        assert loader.configPath == "/custom/path.yaml"

    def test_envConfigPath(self):
        """测试环境变量配置路径。"""
        with patch.dict(os.environ, {"SOURCE_CONFIG_PATH": "/env/path.yaml"}):
            loader = SourceLoader()
            assert loader.configPath == "/env/path.yaml"

    def test_globalSingleton(self):
        """测试全局单例。"""
        assert sourceLoader is not None
        assert isinstance(sourceLoader, SourceLoader)


# =============================================================================
# loadConfig 测试
# =============================================================================
class TestLoadConfig:
    """loadConfig 方法测试。"""

    def test_fileNotFound(self):
        """测试文件不存在抛出 FileNotFoundError。"""
        loader = SourceLoader(configPath="/nonexistent/path.yaml")
        with pytest.raises(FileNotFoundError):
            loader.loadConfig()

    def test_emptyFile(self, tmp_path):
        """测试空文件返回空列表。"""
        configPath = tmp_path / "empty.yaml"
        configPath.write_text("", encoding="utf-8")

        loader = SourceLoader(configPath=str(configPath))
        result = loader.loadConfig()
        assert result == []

    def test_validConfig(self, tmp_path):
        """测试有效配置文件。"""
        configPath = tmp_path / "config.yaml"
        with open(configPath, "w", encoding="utf-8") as f:
            yaml.dump(VALID_CONFIG, f)

        loader = SourceLoader(configPath=str(configPath))
        result = loader.loadConfig()
        assert len(result) == 2
        assert result[0]["sourceId"] == "src_rss_001"
        assert result[1]["sourceId"] == "src_api_001"

    def test_noSourcesKey(self, tmp_path):
        """测试没有 sources 键的配置文件。"""
        configPath = tmp_path / "config.yaml"
        with open(configPath, "w", encoding="utf-8") as f:
            yaml.dump({"other": "data"}, f)

        loader = SourceLoader(configPath=str(configPath))
        result = loader.loadConfig()
        assert result == []

    def test_invalidSourcesType(self, tmp_path):
        """测试 sources 不是列表的配置文件。"""
        configPath = tmp_path / "config.yaml"
        with open(configPath, "w", encoding="utf-8") as f:
            yaml.dump({"sources": "not a list"}, f)

        loader = SourceLoader(configPath=str(configPath))
        with pytest.raises(ValueError):
            loader.loadConfig()


# =============================================================================
# syncToDb 测试
# =============================================================================
class TestSyncToDb:
    """syncToDb 方法测试。"""

    @pytest.mark.asyncio
    @patch.object(sourceCrud, "upsert", new_callable=AsyncMock)
    async def test_syncAllInserted(self, mockUpsert):
        """测试全部新增。"""
        mockUpsert.side_effect = [(MagicMock(), True), (MagicMock(), True)]

        loader = SourceLoader()
        db = AsyncMock()

        total, inserted, updated, errors = await loader.syncToDb(
            db, configs=VALID_CONFIG["sources"]
        )
        assert total == 2
        assert inserted == 2
        assert updated == 0
        assert len(errors) == 0

    @pytest.mark.asyncio
    @patch.object(sourceCrud, "upsert", new_callable=AsyncMock)
    async def test_syncAllUpdated(self, mockUpsert):
        """测试全部更新。"""
        mockUpsert.side_effect = [(MagicMock(), False), (MagicMock(), False)]

        loader = SourceLoader()
        db = AsyncMock()

        total, inserted, updated, errors = await loader.syncToDb(
            db, configs=VALID_CONFIG["sources"]
        )
        assert total == 2
        assert inserted == 0
        assert updated == 2
        assert len(errors) == 0

    @pytest.mark.asyncio
    @patch.object(sourceCrud, "upsert", new_callable=AsyncMock)
    async def test_syncMixed(self, mockUpsert):
        """测试混合（新增+更新）。"""
        mockUpsert.side_effect = [(MagicMock(), True), (MagicMock(), False)]

        loader = SourceLoader()
        db = AsyncMock()

        total, inserted, updated, errors = await loader.syncToDb(
            db, configs=VALID_CONFIG["sources"]
        )
        assert total == 2
        assert inserted == 1
        assert updated == 1
        assert len(errors) == 0

    @pytest.mark.asyncio
    @patch.object(sourceCrud, "upsert", new_callable=AsyncMock)
    async def test_syncMissingSourceId(self, mockUpsert):
        """测试缺少 sourceId 的配置。"""
        badConfig = [
            {"sourceName": "No ID", "sourceType": "rss", "tier": 1},
        ]

        loader = SourceLoader()
        db = AsyncMock()

        total, inserted, updated, errors = await loader.syncToDb(db, configs=badConfig)
        assert total == 1
        assert inserted == 0
        assert updated == 0
        assert len(errors) == 1
        assert "sourceId" in errors[0]

    @pytest.mark.asyncio
    @patch.object(sourceCrud, "upsert", new_callable=AsyncMock)
    async def test_syncKeyError(self, mockUpsert):
        """测试缺少必填字段的配置。"""
        badConfig = [
            {"sourceId": "src_001"},  # 缺少 sourceName, sourceType, tier
        ]

        loader = SourceLoader()
        db = AsyncMock()

        total, inserted, updated, errors = await loader.syncToDb(db, configs=badConfig)
        assert total == 1
        assert len(errors) == 1

    @pytest.mark.asyncio
    @patch.object(sourceCrud, "upsert", new_callable=AsyncMock)
    async def test_syncException(self, mockUpsert):
        """测试同步异常。"""
        mockUpsert.side_effect = Exception("DB error")

        loader = SourceLoader()
        db = AsyncMock()

        total, inserted, updated, errors = await loader.syncToDb(
            db, configs=VALID_CONFIG["sources"]
        )
        assert total == 2
        assert len(errors) == 2

    @pytest.mark.asyncio
    @patch.object(sourceCrud, "upsert", new_callable=AsyncMock)
    async def test_syncEmptyConfigs(self, mockUpsert):
        """测试空配置列表。"""
        loader = SourceLoader()
        db = AsyncMock()

        total, inserted, updated, errors = await loader.syncToDb(db, configs=[])
        assert total == 0
        assert inserted == 0
        assert updated == 0
        assert len(errors) == 0

    @pytest.mark.asyncio
    @patch.object(SourceLoader, "loadConfig")
    @patch.object(sourceCrud, "upsert", new_callable=AsyncMock)
    async def test_syncFromFile(self, mockUpsert, mockLoadConfig):
        """测试从文件同步（configs=None 时调用 loadConfig）。"""
        mockLoadConfig.return_value = VALID_CONFIG["sources"]
        mockUpsert.side_effect = [(MagicMock(), True), (MagicMock(), True)]

        loader = SourceLoader()
        db = AsyncMock()

        total, inserted, updated, errors = await loader.syncToDb(db, configs=None)
        assert total == 2
        assert inserted == 2
        mockLoadConfig.assert_called_once()
