"""
S3 Service — 信源配置加载器

从 source_config.yaml 读取信源配置，同步到数据库 sources 表。
支持启动时自动同步和手动触发同步。

同步策略：
  - 使用 upsert 语义（ON CONFLICT DO UPDATE）
  - 配置文件中存在但数据库中不存在的信源 → 新增
  - 配置文件中存在且数据库中也存在的信源 → 更新（保留 lastFetchedAt）
  - 数据库中存在但配置文件中不存在的信源 → 不删除（保留，可手动管理）
"""

import os
from pathlib import Path
from typing import Optional, List, Dict, Any, Tuple
import yaml
from sqlalchemy.ext.asyncio import AsyncSession

from src.crud.source import sourceCrud


class SourceLoader:
    """
    信源配置加载器。

    从 YAML 配置文件读取信源定义，同步到数据库。
    """

    DEFAULT_CONFIG_PATH = "config/source_config.yaml"

    def __init__(self, configPath: Optional[str] = None):
        """
        初始化信源配置加载器。

        Args:
            configPath: 配置文件路径，默认为 config/source_config.yaml
        """
        self.configPath = configPath or os.environ.get(
            "SOURCE_CONFIG_PATH",
            self.DEFAULT_CONFIG_PATH,
        )

    def loadConfig(self) -> List[Dict[str, Any]]:
        """
        从 YAML 文件加载信源配置。

        Returns:
            List[Dict[str, Any]]: 信源配置列表

        Raises:
            FileNotFoundError: 配置文件不存在
            yaml.YAMLError: YAML 解析错误
        """
        configPath = Path(self.configPath)
        if not configPath.exists():
            raise FileNotFoundError(f"信源配置文件不存在: {self.configPath}")

        with open(configPath, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)

        if not data or "sources" not in data:
            return []

        sources = data["sources"]
        if not isinstance(sources, list):
            raise ValueError("配置文件格式错误: sources 应为列表")

        return sources

    async def syncToDb(
        self,
        db: AsyncSession,
        configs: Optional[List[Dict[str, Any]]] = None,
    ) -> Tuple[int, int, int, List[str]]:
        """
        将信源配置同步到数据库。

        使用 upsert 语义：存在则更新，不存在则插入。

        Args:
            db: 异步数据库会话
            configs: 信源配置列表，为 None 则从文件加载

        Returns:
            Tuple[int, int, int, List[str]]: (总数, 新增数, 更新数, 错误列表)
        """
        if configs is None:
            configs = self.loadConfig()

        total = len(configs)
        inserted = 0
        updated = 0
        errors: List[str] = []

        for idx, cfg in enumerate(configs):
            try:
                sourceId = cfg.get("sourceId")
                if not sourceId:
                    errors.append(f"第 {idx + 1} 条配置缺少 sourceId")
                    continue

                _, isInsert = await sourceCrud.upsert(
                    db,
                    sourceId=sourceId,
                    sourceName=cfg["sourceName"],
                    sourceType=cfg["sourceType"],
                    tier=cfg["tier"],
                    url=cfg.get("url"),
                    authorityScore=cfg.get("authorityScore", 0.7),
                    reliabilityScore=cfg.get("reliabilityScore", 0.7),
                    fetchInterval=cfg.get("fetchInterval", 3600),
                    active=cfg.get("active", True),
                    config=cfg.get("config"),
                )

                if isInsert:
                    inserted += 1
                else:
                    updated += 1

            except KeyError as e:
                errors.append(f"第 {idx + 1} 条配置缺少必填字段: {e}")
            except Exception as e:
                errors.append(f"第 {idx + 1} 条配置同步失败: {e}")

        return total, inserted, updated, errors

    async def syncFromFile(self, db: AsyncSession) -> Tuple[int, int, int, List[str]]:
        """
        从配置文件加载并同步到数据库。

        便捷方法，等同于 syncToDb(db, None)。

        Args:
            db: 异步数据库会话

        Returns:
            Tuple[int, int, int, List[str]]: (总数, 新增数, 更新数, 错误列表)
        """
        return await self.syncToDb(db, None)


# 全局加载器单例
sourceLoader = SourceLoader()
