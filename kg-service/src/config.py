"""
KG Service — 配置管理模块。

使用 Pydantic Settings 从环境变量加载配置。
支持 .env 文件和系统环境变量两种方式。

环境变量命名约定：
  - Docker/.env 使用 SNAKE_CASE（如 NEO4J_HOST）
  - Python 字段使用 camelCase（如 neo4jHost）
  - 通过 AliasChoices 同时支持两种形式
"""

from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field, AliasChoices


def env(*names: str):
    """
    创建环境变量别名选择器。

    为字段指定多个环境变量名别名，同时支持 SNAKE_CASE 和 camelCase。

    Args:
        names: 环境变量名列表，按优先级排序

    Returns:
        AliasChoices: Pydantic 别名选择器
    """
    return AliasChoices(*names)


class Settings(BaseSettings):
    """
    KG Service 全局配置。

    所有配置项从环境变量读取，支持 .env 文件。
    配置项与 docker-compose.yml 和 .env.example 中的变量名对应。
    """

    # ---- 应用配置 ----
    appName: str = Field("kg-service", validation_alias=env("APP_NAME", "appName"))
    debug: bool = Field(False, validation_alias=env("DEBUG", "debug"))
    environment: str = Field("development", validation_alias=env("ENVIRONMENT", "environment"))

    # ---- Neo4j ----
    neo4jHost: str = Field("neo4j", validation_alias=env("NEO4J_HOST", "neo4jHost"))
    neo4jPort: int = Field(7687, validation_alias=env("NEO4J_PORT", "neo4jPort"))
    neo4jUser: str = Field("neo4j", validation_alias=env("NEO4J_USER", "neo4jUser"))
    neo4jPassword: str = Field("change_me", validation_alias=env("NEO4J_PASSWORD", "neo4jPassword"))
    neo4jDatabase: str = Field("neo4j", validation_alias=env("NEO4J_DATABASE", "neo4jDatabase"))

    # ---- Postgres（用于辅助表：图谱边历史、快照、信号到边映射日志）----
    postgresHost: str = Field("postgres", validation_alias=env("POSTGRES_HOST", "postgresHost"))
    postgresPort: int = Field(5432, validation_alias=env("POSTGRES_PORT", "postgresPort"))
    postgresDb: str = Field("loopengneering", validation_alias=env("POSTGRES_DB", "postgresDb"))
    postgresUser: str = Field("loop", validation_alias=env("POSTGRES_USER", "postgresUser"))
    postgresPassword: str = Field("change_me", validation_alias=env("POSTGRES_PASSWORD", "postgresPassword"))

    # ---- Redis ----
    redisHost: str = Field("redis", validation_alias=env("REDIS_HOST", "redisHost"))
    redisPort: int = Field(6379, validation_alias=env("REDIS_PORT", "redisPort"))

    # ---- 服务端口 ----
    servicePort: int = Field(8002, validation_alias=env("KG_SERVICE_PORT", "SERVICE_PORT", "servicePort"))

    # ---- 动态权重参数 ----
    weightSignalBoostCap: float = Field(0.20, validation_alias=env("WEIGHT_SIGNAL_BOOST_CAP", "weightSignalBoostCap"))
    weightConflictDiscountFactor: float = Field(0.30, validation_alias=env("WEIGHT_CONFLICT_DISCOUNT_FACTOR", "weightConflictDiscountFactor"))
    weightMinValue: float = Field(0.0, validation_alias=env("WEIGHT_MIN_VALUE", "weightMinValue"))
    weightMaxValue: float = Field(1.0, validation_alias=env("WEIGHT_MAX_VALUE", "weightMaxValue"))

    # ---- 信号到边映射参数 ----
    signalEdgeSimilarityThreshold: float = Field(0.70, validation_alias=env("SIGNAL_EDGE_SIMILARITY_THRESHOLD", "signalEdgeSimilarityThreshold"))
    signalEdgeMaxAgeDays: int = Field(30, validation_alias=env("SIGNAL_EDGE_MAX_AGE_DAYS", "signalEdgeMaxAgeDays"))

    # ---- 兜底重算参数 ----
    recalcBatchSize: int = Field(500, validation_alias=env("RECALC_BATCH_SIZE", "recalcBatchSize"))
    recalcStaleEdgeHours: int = Field(1, validation_alias=env("RECALC_STALE_EDGE_HOURS", "recalcStaleEdgeHours"))

    # ---- Webhook 监听 ----
    webhookSecret: str = Field("", validation_alias=env("KG_WEBHOOK_SECRET", "webhookSecret"))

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
