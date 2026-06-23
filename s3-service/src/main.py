"""
S3 Service — FastAPI 应用入口

启动命令：
    uvicorn src.main:app --host 0.0.0.0 --port 8001 --reload

应用启动时自动从 source_config.yaml 同步信源配置到数据库。
"""

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.config import settings
from src.db.database import asyncSessionFactory, checkDbHealth
from src.core.sourceLoader import sourceLoader
from src.api.sources import router as sourcesRouter
from src.api.signals import router as signalsRouter
from src.api.events import router as eventsRouter
from src.api.conflicts import router as conflictsRouter
from src.api.ingest import router as ingestRouter


# =============================================================================
# 应用生命周期管理
# =============================================================================
@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    应用生命周期管理。

    启动时：
      - 检查数据库连接
      - 从 source_config.yaml 同步信源配置到数据库

    关闭时：
      - 清理资源
    """
    # ---- 启动 ----
    print(f"[{datetime.now(timezone.utc)}] S3 Service 启动中...")

    # 检查数据库连接
    dbHealthy = await checkDbHealth()
    if not dbHealthy:
        print(f"[{datetime.now(timezone.utc)}] 警告: 数据库连接失败，信源配置同步将跳过")
    else:
        print(f"[{datetime.now(timezone.utc)}] 数据库连接正常")
        # 同步信源配置
        try:
            async with asyncSessionFactory() as db:
                total, inserted, updated, errors = await sourceLoader.syncToDb(db)
                await db.commit()
                print(
                    f"[{datetime.now(timezone.utc)}] 信源配置同步完成: "
                    f"总数={total}, 新增={inserted}, 更新={updated}, 错误={len(errors)}"
                )
                if errors:
                    for err in errors:
                        print(f"  - {err}")
        except Exception as e:
            print(f"[{datetime.now(timezone.utc)}] 信源配置同步失败: {e}")

    print(f"[{datetime.now(timezone.utc)}] S3 Service 启动完成")

    yield

    # ---- 关闭 ----
    print(f"[{datetime.now(timezone.utc)}] S3 Service 关闭中...")


# =============================================================================
# 创建 FastAPI 应用
# =============================================================================
app = FastAPI(
    title="S3 Service — Signal Scoring System",
    description=(
        "Loop Engineering 产业版 Layer 1：信号采集评分系统。\n\n"
        "提供信源管理、信号提取、评分、冲突检测、事件聚类等功能。"
    ),
    version="0.1.0",
    lifespan=lifespan,
)

# CORS 中间件
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# =============================================================================
# 注册路由
# =============================================================================
app.include_router(sourcesRouter)
app.include_router(signalsRouter)
app.include_router(eventsRouter)
app.include_router(conflictsRouter)
app.include_router(ingestRouter)


# =============================================================================
# 根路由
# =============================================================================
@app.get("/", tags=["root"])
async def root():
    """
    根路由 — 返回服务基本信息。
    """
    return {
        "service": "s3-service",
        "version": "0.1.0",
        "description": "Signal Scoring System — Loop Engineering Layer 1",
        "docs": "/docs",
        "health": "/api/v1/sources/health",
    }


@app.get("/health", tags=["root"])
async def healthCheck():
    """
    全局健康检查接口。
    """
    dbHealthy = await checkDbHealth()
    return {
        "status": "ok" if dbHealthy else "degraded",
        "database": "connected" if dbHealthy else "disconnected",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
