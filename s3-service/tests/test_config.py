"""
T1.12 单元测试 — 配置模块 (config.py)

测试内容：
  - Settings 实例化
  - 默认值正确
  - 环境变量别名支持
  - 评分权重配置
  - 衰减时间常数配置
"""

import os

import pytest

from src.config import Settings, settings


class TestSettings:
    """Settings 配置测试。"""

    def test_settingsInstance(self):
        """测试 Settings 单例可正常实例化。"""
        assert settings is not None
        assert isinstance(settings, Settings)

    def test_defaultValues(self):
        """测试默认值正确。"""
        assert settings.appName == "s3-service"
        assert settings.environment == "development"
        assert settings.debug is False

    def test_postgresConfig(self):
        """测试 Postgres 配置字段存在。"""
        assert hasattr(settings, "postgresHost")
        assert hasattr(settings, "postgresPort")
        assert hasattr(settings, "postgresDb")
        assert hasattr(settings, "postgresUser")
        assert hasattr(settings, "postgresPassword")
        assert settings.postgresPort == 5432
        assert settings.postgresDb == "loopengneering"

    def test_redisConfig(self):
        """测试 Redis 配置字段存在。"""
        assert hasattr(settings, "redisHost")
        assert hasattr(settings, "redisPort")
        assert settings.redisPort == 6379

    def test_scoreWeights(self):
        """测试评分权重配置。"""
        assert settings.scoreWeightAuthority == 0.25
        assert settings.scoreWeightFreshness == 0.20
        assert settings.scoreWeightSpecificity == 0.15
        assert settings.scoreWeightCorroboration == 0.20
        assert settings.scoreWeightConflict == 0.10
        assert settings.scoreWeightExtraction == 0.10

        # 权重总和应为 1.0
        total = (
            settings.scoreWeightAuthority
            + settings.scoreWeightFreshness
            + settings.scoreWeightSpecificity
            + settings.scoreWeightCorroboration
            + settings.scoreWeightConflict
            + settings.scoreWeightExtraction
        )
        assert abs(total - 1.0) < 0.001

    def test_decayTau(self):
        """测试信号衰减时间常数配置。"""
        assert settings.signalDecayTauTier1 == 43200   # 12h
        assert settings.signalDecayTauTier2 == 86400   # 24h
        assert settings.signalDecayTauTier3 == 21600   # 6h

    def test_llmConfig(self):
        """测试 LLM 配置字段存在。"""
        assert hasattr(settings, "openaiApiKey")
        assert hasattr(settings, "openaiBaseUrl")
        assert hasattr(settings, "openaiModelSmall")
        assert hasattr(settings, "openaiModelMedium")
        assert hasattr(settings, "openaiModelLarge")
        assert settings.openaiModelSmall == "gpt-4o-mini"

    def test_servicePort(self):
        """测试服务端口配置。"""
        assert settings.servicePort == 8001

    def test_envAliasSupport(self):
        """测试环境变量别名支持（POSTGRES_HOST → postgresHost）。"""
        # 通过环境变量创建新 Settings 实例
        os.environ["POSTGRES_HOST"] = "test-host.example.com"
        os.environ["REDIS_PORT"] = "6380"
        try:
            testSettings = Settings()
            assert testSettings.postgresHost == "test-host.example.com"
            assert testSettings.redisPort == 6380
        finally:
            del os.environ["POSTGRES_HOST"]
            del os.environ["REDIS_PORT"]
