"""
S3 Service — Celery 应用配置

定义 Celery 应用实例、Broker/Backend 连接、Beat 定时调度计划。

调度策略（按信源 Tier 分级）：
  - Tier 1（核心信源）：每 30 分钟抓取一次
  - Tier 2（次要信源）：每 2 小时抓取一次
  - Tier 3（辅助信源）：每 6 小时抓取一次
  - 信号衰减 Worker：每小时执行一次（Phase 2 启用）

启动方式：
  - Worker: celery -A src.celery_app worker --loglevel=info
  - Beat:   celery -A src.celery_app beat --loglevel=info
"""

from celery import Celery
from celery.schedules import crontab

from src.config import settings


def buildBrokerUrl() -> str:
    """
    构建 Redis Broker URL。

    Returns:
        str: redis://[password@]host:port/db
    """
    if settings.redisPassword:
        return f"redis://:{settings.redisPassword}@{settings.redisHost}:{settings.redisPort}/{settings.redisDb}"
    return f"redis://{settings.redisHost}:{settings.redisPort}/{settings.redisDb}"


def buildBackendUrl() -> str:
    """
    构建 Redis Result Backend URL。

    Returns:
        str: redis://[password@]host:port/db
    """
    # 结果后端使用 +1 的 db，避免与 broker 冲突
    backendDb = settings.redisDb + 1
    if settings.redisPassword:
        return f"redis://:{settings.redisPassword}@{settings.redisHost}:{settings.redisPort}/{backendDb}"
    return f"redis://{settings.redisHost}:{settings.redisPort}/{backendDb}"


# =============================================================================
# 创建 Celery 应用
# =============================================================================
celeryApp = Celery(
    "s3_service",
    broker=buildBrokerUrl(),
    backend=buildBackendUrl(),
    include=["src.tasks.ingestTasks"],
)

# =============================================================================
# Celery 配置
# =============================================================================
celeryApp.conf.update(
    # 序列化
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    # 时区（使用 UTC，避免与业务时间戳冲突）
    timezone="UTC",
    enable_utc=True,
    # 任务执行
    task_acks_late=True,                          # 任务执行完成后才确认，避免丢失
    task_reject_on_worker_lost=True,              # Worker 异常退出时拒绝任务，重新入队
    worker_prefetch_multiplier=1,                 # 每次只预取 1 个任务，避免长任务阻塞
    # 结果
    result_expires=3600 * 24,                     # 结果保留 24 小时
    task_track_started=True,                      # 任务开始时记录 STARTED 状态
    # 重试
    task_default_retry_delay=60,                  # 默认重试间隔 60 秒
    task_default_max_retries=3,                   # 默认最大重试 3 次
    # Beat 调度
    beat_schedule_filename="celerybeat-schedule.db",
)


# =============================================================================
# Beat 定时调度计划
# =============================================================================
celeryApp.conf.beat_schedule = {
    # ---- Tier 1 信源：每 30 分钟抓取 ----
    "ingest-tier1": {
        "task": "src.tasks.ingestTasks.ingestTier",
        "schedule": crontab(minute="*/30"),
        "args": (1,),
        "options": {"queue": "ingest"},
    },
    # ---- Tier 2 信源：每 2 小时抓取 ----
    "ingest-tier2": {
        "task": "src.tasks.ingestTasks.ingestTier",
        "schedule": crontab(minute=0, hour="*/2"),
        "args": (2,),
        "options": {"queue": "ingest"},
    },
    # ---- Tier 3 信源：每 6 小时抓取 ----
    "ingest-tier3": {
        "task": "src.tasks.ingestTasks.ingestTier",
        "schedule": crontab(minute=0, hour="*/6"),
        "args": (3,),
        "options": {"queue": "ingest"},
    },
    # ---- 信号处理流水线：每 5 分钟处理未处理的 raw_items ----
    "process-pending": {
        "task": "src.tasks.ingestTasks.processPending",
        "schedule": crontab(minute="*/5"),
        "options": {"queue": "process"},
    },
}


# =============================================================================
# 队列路由
# =============================================================================
celeryApp.conf.task_routes = {
    "src.tasks.ingestTasks.ingestTier": {"queue": "ingest"},
    "src.tasks.ingestTasks.ingestSource": {"queue": "ingest"},
    "src.tasks.ingestTasks.processSource": {"queue": "process"},
    "src.tasks.ingestTasks.processPending": {"queue": "process"},
    "src.tasks.ingestTasks.processRawItem": {"queue": "process"},
}
