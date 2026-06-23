"""
S3 Service — 配置管理模块

使用 Pydantic Settings 从环境变量加载配置。
支持 .env 文件和系统环境变量两种方式。

环境变量命名约定：
  - Docker/.env 使用 SNAKE_CASE（如 POSTGRES_HOST）
  - Python 字段使用 camelCase（如 postgresHost）
  - 通过 AliasChoices 同时支持两种形式
"""

from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field, AliasChoices
from typing import Optional


def env(*names: str):
    """
    创建环境变量别名选择器。

    为字段指定多个环境变量名别名，同时支持 SNAKE_CASE 和 camelCase。

    Args:
        names: 环境变量名列表，按优先级排序

    Returns:
        AliasChoices: Pydantic 别名选择器

    Example:
        postgresHost: str = Field("postgres", validation_alias=env("POSTGRES_HOST", "postgresHost"))
    """
    return AliasChoices(*names)


class Settings(BaseSettings):
    """
    S3 Service 全局配置。

    所有配置项从环境变量读取，支持 .env 文件。
    配置项与 docker-compose.yml 和 .env.example 中的变量名对应。
    环境变量使用 SNAKE_CASE，Python 字段使用 camelCase。
    """

    # ---- 应用配置 ----
    appName: str = Field("s3-service", validation_alias=env("APP_NAME", "appName"))
    debug: bool = Field(False, validation_alias=env("DEBUG", "debug"))
    environment: str = Field("development", validation_alias=env("ENVIRONMENT", "environment"))

    # ---- Postgres ----
    postgresHost: str = Field("postgres", validation_alias=env("POSTGRES_HOST", "postgresHost"))
    postgresPort: int = Field(5432, validation_alias=env("POSTGRES_PORT", "postgresPort"))
    postgresDb: str = Field("loopengneering", validation_alias=env("POSTGRES_DB", "postgresDb"))
    postgresUser: str = Field("loop", validation_alias=env("POSTGRES_USER", "postgresUser"))
    postgresPassword: str = Field("change_me", validation_alias=env("POSTGRES_PASSWORD", "postgresPassword"))

    # ---- Redis ----
    redisHost: str = Field("redis", validation_alias=env("REDIS_HOST", "redisHost"))
    redisPort: int = Field(6379, validation_alias=env("REDIS_PORT", "redisPort"))
    redisPassword: str = Field("", validation_alias=env("REDIS_PASSWORD", "redisPassword"))
    redisDb: int = Field(0, validation_alias=env("REDIS_DB", "redisDb"))

    # ---- MinIO ----
    minioEndpoint: str = Field("minio:9000", validation_alias=env("MINIO_ENDPOINT", "minioEndpoint"))
    minioAccessKey: str = Field("loopengneering", validation_alias=env("MINIO_ACCESS_KEY", "minioAccessKey"))
    minioSecretKey: str = Field("change_me", validation_alias=env("MINIO_SECRET_KEY", "minioSecretKey"))
    minioBucket: str = Field("loopengneering", validation_alias=env("MINIO_BUCKET", "minioBucket"))
    minioUseSsl: bool = Field(False, validation_alias=env("MINIO_USE_SSL", "minioUseSsl"))

    # ---- LLM API ----
    openaiApiKey: str = Field("", validation_alias=env("OPENAI_API_KEY", "openaiApiKey"))
    openaiBaseUrl: str = Field("https://api.openai.com/v1", validation_alias=env("OPENAI_BASE_URL", "openaiBaseUrl"))
    openaiModelSmall: str = Field("gpt-4o-mini", validation_alias=env("OPENAI_MODEL_SMALL", "openaiModelSmall"))
    openaiModelMedium: str = Field("gpt-4o", validation_alias=env("OPENAI_MODEL_MEDIUM", "openaiModelMedium"))
    openaiModelLarge: str = Field("gpt-4o", validation_alias=env("OPENAI_MODEL_LARGE", "openaiModelLarge"))

    anthropicApiKey: str = Field("", validation_alias=env("ANTHROPIC_API_KEY", "anthropicApiKey"))
    anthropicModel: str = Field("claude-sonnet-4-20250514", validation_alias=env("ANTHROPIC_MODEL", "anthropicModel"))

    # ---- 服务端口 ----
    servicePort: int = Field(8001, validation_alias=env("S3_SERVICE_PORT", "SERVICE_PORT", "servicePort"))

    # ---- 信号衰减参数（秒）----
    signalDecayTauTier1: int = Field(43200, validation_alias=env("SIGNAL_DECAY_TAU_TIER1", "signalDecayTauTier1"))
    signalDecayTauTier2: int = Field(86400, validation_alias=env("SIGNAL_DECAY_TAU_TIER2", "signalDecayTauTier2"))
    signalDecayTauTier3: int = Field(21600, validation_alias=env("SIGNAL_DECAY_TAU_TIER3", "signalDecayTauTier3"))

    # ---- 评分权重 ----
    scoreWeightAuthority: float = Field(0.25, validation_alias=env("SCORE_WEIGHT_AUTHORITY", "scoreWeightAuthority"))
    scoreWeightFreshness: float = Field(0.20, validation_alias=env("SCORE_WEIGHT_FRESHNESS", "scoreWeightFreshness"))
    scoreWeightSpecificity: float = Field(0.15, validation_alias=env("SCORE_WEIGHT_SPECIFICITY", "scoreWeightSpecificity"))
    scoreWeightCorroboration: float = Field(0.20, validation_alias=env("SCORE_WEIGHT_CORROBORATION", "scoreWeightCorroboration"))
    scoreWeightConflict: float = Field(0.10, validation_alias=env("SCORE_WEIGHT_CONFLICT", "scoreWeightConflict"))
    scoreWeightExtraction: float = Field(0.10, validation_alias=env("SCORE_WEIGHT_EXTRACTION", "scoreWeightExtraction"))

    # ---- 日志 ----
    logLevel: str = Field("INFO", validation_alias=env("LOG_LEVEL", "logLevel"))
    logFormat: str = Field("json", validation_alias=env("LOG_FORMAT", "logFormat"))

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


# 全局配置单例
settings = Settings()
