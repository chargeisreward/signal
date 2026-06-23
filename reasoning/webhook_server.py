"""
Layer 3 推理 Loop — Webhook 服务器模块。

职责：
  - 启动 HTTP 服务器接收 S3 webhook 推送
  - 将 S3 推送的事件转发给 EventTrigger 处理
  - 提供健康检查与统计端点

端点：
  - POST /webhook/event       接收 S3 事件推送
  - GET  /health              健康检查
  - GET  /stats               触发器统计
  - GET  /records             最近触发记录

S3 推送格式（参考 s3-service/src/core/webhookSender.py）：
    {
        "eventType": "event_created" | "event_transitioned" | "conflict_detected" | ...,
        "timestamp": "ISO-8601",
        "event": { "eventId": "...", "eventScore": 85.0, ... }
    }

使用示例：
    from reasoning.event_trigger import EventTrigger
    from reasoning.webhook_server import WebhookServer
    from reasoning.orchestrator import Orchestrator

    orchestrator = Orchestrator()
    trigger = EventTrigger(orchestrator=orchestrator)
    server = WebhookServer(trigger=trigger, port=8003)
    await server.start()  # 非阻塞启动
    # ... 运行中 ...
    await server.stop()
"""

import asyncio
from typing import Any, Dict, Optional

import structlog
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
import uvicorn

logger = structlog.get_logger(__name__)


# =============================================================================
# Webhook 服务器
# =============================================================================
class WebhookServer:
    """
    Webhook HTTP 服务器，接收 S3 推送并转发给 EventTrigger。

    使用 FastAPI + uvicorn 实现，支持非阻塞启动与优雅关闭。
    """

    def __init__(
        self,
        *,
        trigger,  # EventTrigger 实例（避免循环导入，不写类型注解）
        host: str = "0.0.0.0",
        port: int = 8003,
    ):
        """
        初始化 Webhook 服务器。

        Args:
            trigger: EventTrigger 实例，用于处理接收到的事件
            host: 监听地址
            port: 监听端口
        """
        self.trigger = trigger
        self.host = host
        self.port = port

        # FastAPI 应用
        self.app: Optional[FastAPI] = None

        # uvicorn 服务器实例
        self._server: Optional[uvicorn.Server] = None

        # 后台运行任务
        self._task: Optional[asyncio.Task] = None

        logger.info(
            "webhook_server_init",
            host=host,
            port=port,
        )

    # =========================================================================
    # 应用构建
    # =========================================================================
    def _buildApp(self) -> FastAPI:
        """
        构建 FastAPI 应用并注册端点。

        Returns:
            FastAPI: 配置好的应用实例
        """
        app = FastAPI(
            title="Loop Engineering Webhook Server",
            description="接收 S3 事件推送并触发推理 Loop",
            version="0.1.0",
        )

        # ---------------------------------------------------------------------
        # POST /webhook/event — 接收 S3 事件推送
        # ---------------------------------------------------------------------
        @app.post("/webhook/event")
        async def receiveWebhook(request: Request) -> JSONResponse:
            """
            接收 S3 webhook 推送。

            支持两种 payload 格式：
                1. S3 标准格式：{"eventType": "...", "event": {...}}
                2. 直接事件格式：{"eventId": "...", "eventScore": 85.0, ...}
            """
            try:
                payload = await request.json()
            except Exception as e:
                logger.warning("webhook_invalid_json", error=str(e))
                raise HTTPException(status_code=400, detail=f"无效 JSON: {e}")

            logger.info(
                "webhook_received",
                eventType=payload.get("eventType"),
                path="/webhook/event",
            )

            # 提取事件对象（兼容两种格式）
            event = payload.get("event") or payload
            if not isinstance(event, dict):
                raise HTTPException(
                    status_code=400,
                    detail="payload.event 必须是对象",
                )

            # 必需字段校验
            eventId = event.get("eventId")
            if not eventId:
                raise HTTPException(
                    status_code=400,
                    detail="event.eventId 必填",
                )

            # 转发给 EventTrigger 处理
            result = await self.trigger.handleWebhook(event)

            statusCode = 200 if result.get("success") else 500
            return JSONResponse(
                status_code=statusCode,
                content=result,
            )

        # ---------------------------------------------------------------------
        # GET /health — 健康检查
        # ---------------------------------------------------------------------
        @app.get("/health")
        async def healthCheck() -> Dict[str, Any]:
            """健康检查端点。"""
            return {
                "ok": True,
                "service": "loop-eng-webhook",
                "port": self.port,
            }

        # ---------------------------------------------------------------------
        # GET /stats — 触发器统计
        # ---------------------------------------------------------------------
        @app.get("/stats")
        async def getStats() -> Dict[str, Any]:
            """触发器统计端点。"""
            return self.trigger.getStats()

        # ---------------------------------------------------------------------
        # GET /records — 最近触发记录
        # ---------------------------------------------------------------------
        @app.get("/records")
        async def getRecords(count: int = 10) -> Dict[str, Any]:
            """
            获取最近触发记录。

            Args:
                count: 返回记录数（默认 10，最大 100）
            """
            actualCount = min(max(count, 1), 100)
            records = self.trigger.getRecentRecords(actualCount)
            return {"count": len(records), "records": records}

        return app

    # =========================================================================
    # 启动与停止
    # =========================================================================
    async def start(self) -> None:
        """
        非阻塞启动 Webhook 服务器（在后台 asyncio 任务中运行）。

        Raises:
            RuntimeError: 服务器已在运行
        """
        if self._task is not None and not self._task.done():
            raise RuntimeError("Webhook 服务器已在运行")

        # 构建 app
        self.app = self._buildApp()

        # 配置 uvicorn
        config = uvicorn.Config(
            app=self.app,
            host=self.host,
            port=self.port,
            log_level="info",
            # 关键：不在主线程阻塞，使用 asyncio 协议
            loop="asyncio",
            # 禁用访问日志（避免刷屏），保留错误日志
            access_log=False,
        )
        self._server = uvicorn.Server(config)

        # 在后台任务中运行
        self._task = asyncio.create_task(
            self._server.serve(),
            name="webhook_server",
        )

        logger.info(
            "webhook_server_started",
            host=self.host,
            port=self.port,
        )

        # 等待服务器启动（最多 2 秒）
        await asyncio.sleep(0.5)

    async def stop(self) -> None:
        """
        优雅停止 Webhook 服务器。

        会等待正在处理的请求完成。
        """
        if self._server is None:
            return

        logger.info("webhook_server_stopping")

        # 触发 uvicorn 优雅关闭
        self._server.should_exit = True

        # 等待后台任务完成
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=10)
            except asyncio.TimeoutError:
                logger.warning("webhook_server_stop_timeout")
                self._task.cancel()
            except asyncio.CancelledError:
                pass

        self._server = None
        self._task = None
        self.app = None

        logger.info("webhook_server_stopped")

    # =========================================================================
    # 状态查询
    # =========================================================================
    def isRunning(self) -> bool:
        """
        检查服务器是否正在运行。

        Returns:
            bool: 是否运行中
        """
        return (
            self._task is not None
            and not self._task.done()
            and self._server is not None
        )

    async def waitUntilReady(self, timeout: float = 5.0) -> bool:
        """
        等待服务器就绪（可响应 /health 请求）。

        Args:
            timeout: 最大等待秒数

        Returns:
            bool: 是否就绪
        """
        import httpx

        url = f"http://127.0.0.1:{self.port}/health"
        deadline = asyncio.get_event_loop().time() + timeout

        while asyncio.get_event_loop().time() < deadline:
            if not self.isRunning():
                await asyncio.sleep(0.1)
                continue
            try:
                async with httpx.AsyncClient(timeout=1) as client:
                    resp = await client.get(url)
                    if resp.status_code == 200:
                        return True
            except Exception:
                pass
            await asyncio.sleep(0.2)

        return False
