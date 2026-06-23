"""
Layer 3 推理 Loop — LLM 调用封装模块。

支持两种调用模式：
  1. openclaw 模式：通过 `openclaw agent -m "..." --json` CLI 调用（云端默认）
  2. api 模式：通过直接 HTTP API 调用 LLM（OpenAI 兼容接口）

功能：
  - callLlm(prompt) → 返回 LLM 原始文本响应
  - callLlmForJson(prompt) → 返回解析后的 JSON 对象
  - healthCheck() → 检查 LLM 后端可用性（不实际推理）
  - 自动重试（3 次，指数退避）
  - 超时控制（默认 120 秒）

使用示例：
    from reasoning.llm_client import LlmClient, LlmMode, createLlmClient

    # 自动选择模式（云端优先 openclaw，本地优先 api）
    client = createLlmClient()
    response = await client.callLlmForJson("请输出 JSON: ...")

    # 手动指定模式
    client = LlmClient(mode=LlmMode.OPENCLAW)
"""

import asyncio
import json
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Optional

import httpx
import structlog

logger = structlog.get_logger(__name__)


# =============================================================================
# 枚举与配置
# =============================================================================
class LlmMode(str, Enum):
    """LLM 调用模式。"""

    OPENCLAW = "openclaw"  # 通过 OpenClaw CLI 调用
    API = "api"  # 通过直接 HTTP API 调用


@dataclass
class LlmConfig:
    """LLM 调用配置。"""

    mode: LlmMode = LlmMode.OPENCLAW

    # OpenClaw 模式配置
    openclawBin: str = os.environ.get("OPENCLAW_BIN", "openclaw")
    openclawSessionPrefix: str = "reasoning"

    # API 模式配置
    apiBaseUrl: str = os.environ.get("LLM_API_BASE_URL", "http://localhost:18789/v1")
    apiKey: str = os.environ.get("LLM_API_KEY", "")
    apiModel: str = os.environ.get("LLM_MODEL", "agnisai/agnes-2.0-flash")

    # 通用配置
    timeout: float = float(os.environ.get("LLM_TIMEOUT", "120"))
    maxRetries: int = int(os.environ.get("LLM_MAX_RETRIES", "3"))
    temperature: float = float(os.environ.get("LLM_TEMPERATURE", "0.3"))


# =============================================================================
# LLM 客户端
# =============================================================================
class LlmClient:
    """
    LLM 调用客户端，支持 OpenClaw CLI 和直接 API 两种模式。

    两种模式的选择：
        - openclaw 模式：云端运行，利用 OpenClaw Agent Loop（推荐）
        - api 模式：本地开发测试，直接调用 LLM API
    """

    def __init__(self, config: Optional[LlmConfig] = None):
        """
        初始化 LLM 客户端。

        Args:
            config: 配置对象，为 None 时使用默认配置
        """
        self.config = config or LlmConfig()
        logger.info(
            "llm_client_init",
            mode=self.config.mode,
            model=self.config.apiModel,
            timeout=self.config.timeout,
        )

    # =========================================================================
    # 公开方法
    # =========================================================================
    async def callLlm(self, prompt: str, *, sessionId: Optional[str] = None) -> str:
        """
        调用 LLM，返回原始文本响应。

        Args:
            prompt: 输入 prompt
            sessionId: 会话 ID（OpenClaw 模式用于隔离 session）

        Returns:
            str: LLM 响应文本

        Raises:
            RuntimeError: 调用失败（重试耗尽）
        """
        if self.config.mode == LlmMode.OPENCLAW:
            return await self._callOpenclaw(prompt, sessionId)
        else:
            return await self._callApi(prompt)

    async def callLlmForJson(self, prompt: str, *, sessionId: Optional[str] = None) -> Dict[str, Any]:
        """
        调用 LLM 并解析 JSON 响应。

        Args:
            prompt: 输入 prompt（应包含"输出严格 JSON"的指令）
            sessionId: 会话 ID

        Returns:
            Dict: 解析后的 JSON 对象

        Raises:
            RuntimeError: 调用失败
            json.JSONDecodeError: JSON 解析失败
        """
        response = await self.callLlm(prompt, sessionId=sessionId)
        return self._parseJsonResponse(response)

    # =========================================================================
    # 健康检查（不实际推理，仅验证后端可达性）
    # =========================================================================
    async def healthCheck(self) -> Dict[str, Any]:
        """
        检查 LLM 后端可用性（不实际推理，仅验证配置与连通性）。

        Returns:
            Dict: 健康检查结果，格式：
                {
                    "ok": bool,           # 是否可用
                    "mode": str,          # 当前模式
                    "detail": str,        # 详细信息
                    "latencyMs": float,   # 探测耗时（毫秒）
                }
        """
        startTime = time.time()
        if self.config.mode == LlmMode.OPENCLAW:
            ok, detail = await self._verifyOpenclawAvailable()
        else:
            ok, detail = await self._verifyApiAvailable()

        latencyMs = round((time.time() - startTime) * 1000, 2)
        return {
            "ok": ok,
            "mode": self.config.mode.value,
            "detail": detail,
            "latencyMs": latencyMs,
        }

    async def _verifyOpenclawAvailable(self) -> tuple:
        """
        验证 OpenClaw CLI 可用性（检查二进制是否存在 + 版本可输出）。

        Returns:
            tuple: (ok: bool, detail: str)
        """
        # 检查二进制是否在 PATH 中
        binPath = shutil.which(self.config.openclawBin)
        if not binPath:
            return (
                False,
                f"OpenClaw 二进制 '{self.config.openclawBin}' 不在 PATH 中",
            )

        # 尝试执行 --version 验证可运行
        try:
            proc = await asyncio.to_thread(
                subprocess.run,
                [self.config.openclawBin, "--version"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if proc.returncode == 0:
                version = proc.stdout.strip()[:100]
                return (True, f"OpenClaw 可用: {version}")
            else:
                return (
                    False,
                    f"OpenClaw --version 返回码 {proc.returncode}: {proc.stderr[:100]}",
                )
        except subprocess.TimeoutExpired:
            return (False, "OpenClaw --version 超时（10s）")
        except Exception as e:
            return (False, f"OpenClaw 探测异常: {e}")

    async def _verifyApiAvailable(self) -> tuple:
        """
        验证 HTTP API 可用性（GET /models 或 HEAD /health）。

        Returns:
            tuple: (ok: bool, detail: str)
        """
        # 优先尝试 /models 端点（OpenAI 兼容）
        candidates = [
            f"{self.config.apiBaseUrl}/models",
            f"{self.config.apiBaseUrl}/health",
            self.config.apiBaseUrl,
        ]

        async with httpx.AsyncClient(timeout=10) as client:
            for url in candidates:
                try:
                    resp = await client.get(
                        url,
                        headers={"Authorization": f"Bearer {self.config.apiKey}"},
                    )
                    # 2xx 视为可达
                    if 200 <= resp.status_code < 300:
                        return (True, f"API 可达: {url} (HTTP {resp.status_code})")
                    # 401/403 表示端点存在但鉴权失败，仍视为可达
                    if resp.status_code in (401, 403):
                        return (
                            True,
                            f"API 可达但鉴权受限: {url} (HTTP {resp.status_code})",
                        )
                except httpx.ConnectError:
                    continue
                except Exception:
                    continue

        return (False, f"API 不可达: {self.config.apiBaseUrl}")

    # =========================================================================
    # OpenClaw 模式实现
    # =========================================================================
    async def _callOpenclaw(self, prompt: str, sessionId: Optional[str]) -> str:
        """
        通过 OpenClaw CLI 调用 LLM。

        Args:
            prompt: 输入 prompt
            sessionId: 会话 ID

        Returns:
            str: LLM 响应文本
        """
        # 生成 session ID
        if not sessionId:
            sessionId = f"{self.config.openclawSessionPrefix}_{int(time.time())}"

        # 构建命令
        cmd = [
            self.config.openclawBin,
            "agent",
            "-m", prompt,
            "--json",
            "--session-id", sessionId,
        ]

        logger.info(
            "openclaw_call",
            sessionId=sessionId,
            promptLength=len(prompt),
        )

        # 重试逻辑
        lastError: Optional[str] = None
        for attempt in range(self.config.maxRetries + 1):
            try:
                # 在线程池中运行同步 subprocess
                proc = await asyncio.to_thread(
                    subprocess.run,
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=self.config.timeout,
                )

                if proc.returncode == 0:
                    # 解析 JSON 输出
                    try:
                        output = json.loads(proc.stdout)
                        # OpenClaw agent --json 输出格式：{"content": "...", ...}
                        content = output.get("content", "") or output.get("message", "") or proc.stdout
                        logger.info(
                            "openclaw_success",
                            sessionId=sessionId,
                            responseLength=len(content),
                            attempt=attempt + 1,
                        )
                        return content
                    except json.JSONDecodeError:
                        # 非 JSON 输出，直接返回 stdout
                        logger.info(
                            "openclaw_success_non_json",
                            sessionId=sessionId,
                            responseLength=len(proc.stdout),
                        )
                        return proc.stdout
                else:
                    lastError = f"OpenClaw 返回码 {proc.returncode}: {proc.stderr[:200]}"
                    logger.warning(
                        "openclaw_retry",
                        sessionId=sessionId,
                        attempt=attempt + 1,
                        error=lastError,
                    )
            except subprocess.TimeoutExpired:
                lastError = f"OpenClaw 调用超时（{self.config.timeout}s）"
                logger.warning(
                    "openclaw_timeout",
                    sessionId=sessionId,
                    attempt=attempt + 1,
                )
            except Exception as e:
                lastError = f"OpenClaw 调用异常: {e}"
                logger.warning(
                    "openclaw_exception",
                    sessionId=sessionId,
                    attempt=attempt + 1,
                    error=str(e),
                )

            # 指数退避
            if attempt < self.config.maxRetries:
                delay = min(2 ** attempt, 10)
                await asyncio.sleep(delay)

        raise RuntimeError(f"OpenClaw 调用失败（重试 {self.config.maxRetries} 次）: {lastError}")

    # =========================================================================
    # API 模式实现
    # =========================================================================
    async def _callApi(self, prompt: str) -> str:
        """
        通过 HTTP API 调用 LLM（OpenAI 兼容接口）。

        Args:
            prompt: 输入 prompt

        Returns:
            str: LLM 响应文本
        """
        url = f"{self.config.apiBaseUrl}/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.config.apiKey}",
        }
        body = {
            "model": self.config.apiModel,
            "messages": [
                {"role": "user", "content": prompt},
            ],
            "temperature": self.config.temperature,
            "stream": False,
        }

        logger.info(
            "api_call",
            url=url,
            model=self.config.apiModel,
            promptLength=len(prompt),
        )

        # 重试逻辑
        lastError: Optional[str] = None
        async with httpx.AsyncClient(timeout=self.config.timeout) as client:
            for attempt in range(self.config.maxRetries + 1):
                try:
                    resp = await client.post(url, json=body, headers=headers)

                    if resp.status_code == 200:
                        data = resp.json()
                        content = data.get("choices", [{}])[0].get("message", {}).get("content", "")
                        logger.info(
                            "api_success",
                            responseLength=len(content),
                            attempt=attempt + 1,
                        )
                        return content
                    else:
                        lastError = f"API 返回 HTTP {resp.status_code}: {resp.text[:200]}"
                        logger.warning(
                            "api_retry",
                            attempt=attempt + 1,
                            statusCode=resp.status_code,
                        )
                except Exception as e:
                    lastError = f"API 调用异常: {e}"
                    logger.warning(
                        "api_exception",
                        attempt=attempt + 1,
                        error=str(e),
                    )

                # 指数退避
                if attempt < self.config.maxRetries:
                    delay = min(2 ** attempt, 10)
                    await asyncio.sleep(delay)

        raise RuntimeError(f"API 调用失败（重试 {self.config.maxRetries} 次）: {lastError}")

    # =========================================================================
    # JSON 解析
    # =========================================================================
    def _parseJsonResponse(self, response: str) -> Dict[str, Any]:
        """
        从 LLM 响应中解析 JSON。

        支持以下格式：
            1. 纯 JSON：'{"key": "value"}'
            2. Markdown 代码块：'```json\n{...}\n```'
            3. 混合文本：'一些说明\n{"key": "value"}\n更多说明'

        Args:
            response: LLM 响应文本

        Returns:
            Dict: 解析后的 JSON 对象

        Raises:
            json.JSONDecodeError: JSON 解析失败
        """
        # 尝试直接解析
        try:
            return json.loads(response)
        except json.JSONDecodeError:
            pass

        # 尝试从 Markdown 代码块中提取
        if "```json" in response:
            start = response.find("```json") + 7
            end = response.find("```", start)
            if end > start:
                jsonStr = response[start:end].strip()
                try:
                    return json.loads(jsonStr)
                except json.JSONDecodeError:
                    pass

        if "```" in response:
            start = response.find("```") + 3
            # 跳过可能的语言标识符行
            firstNewline = response.find("\n", start)
            if firstNewline > start:
                start = firstNewline + 1
            end = response.find("```", start)
            if end > start:
                jsonStr = response[start:end].strip()
                try:
                    return json.loads(jsonStr)
                except json.JSONDecodeError:
                    pass

        # 尝试找到第一个 { 和最后一个 }
        firstBrace = response.find("{")
        lastBrace = response.rfind("}")
        if firstBrace >= 0 and lastBrace > firstBrace:
            jsonStr = response[firstBrace : lastBrace + 1]
            try:
                return json.loads(jsonStr)
            except json.JSONDecodeError:
                pass

        # 所有尝试都失败
        raise json.JSONDecodeError(
            f"无法从响应中解析 JSON: {response[:200]}...",
            response,
            0,
        )


# =============================================================================
# 全局客户端实例（懒加载）
# =============================================================================
_globalClient: Optional[LlmClient] = None


def getLlmClient() -> LlmClient:
    """
    获取全局 LLM 客户端实例（懒加载）。

    Returns:
        LlmClient: 客户端实例
    """
    global _globalClient
    if _globalClient is None:
        _globalClient = createLlmClient()
    return _globalClient


def createLlmClient(config: Optional[LlmConfig] = None) -> LlmClient:
    """
    根据 LLM_MODE 环境变量自动选择模式创建 LLM 客户端。

    选择逻辑：
        1. 显式传入 config 时直接使用
        2. 环境变量 LLM_MODE="api" 时使用 API 模式
        3. 环境变量 LLM_MODE="openclaw" 时使用 OpenClaw 模式
        4. 默认：检测 openclaw 二进制是否在 PATH 中，在则用 openclaw，否则用 api

    Args:
        config: 显式配置，为 None 时根据环境变量自动推断

    Returns:
        LlmClient: 客户端实例
    """
    if config is not None:
        return LlmClient(config)

    # 优先读取环境变量
    modeEnv = os.environ.get("LLM_MODE", "").lower().strip()
    if modeEnv == "api":
        logger.info("llm_mode_from_env", mode="api", reason="LLM_MODE=api")
        return LlmClient(LlmConfig(mode=LlmMode.API))
    elif modeEnv == "openclaw":
        logger.info("llm_mode_from_env", mode="openclaw", reason="LLM_MODE=openclaw")
        return LlmClient(LlmConfig(mode=LlmMode.OPENCLAW))

    # 自动检测：openclaw 在 PATH 中则用 openclaw，否则用 api
    openclawBin = os.environ.get("OPENCLAW_BIN", "openclaw")
    if shutil.which(openclawBin):
        logger.info(
            "llm_mode_auto_detected",
            mode="openclaw",
            reason=f"{openclawBin} 在 PATH 中",
        )
        return LlmClient(LlmConfig(mode=LlmMode.OPENCLAW))
    else:
        logger.info(
            "llm_mode_auto_detected",
            mode="api",
            reason=f"{openclawBin} 不在 PATH 中，回退到 api 模式",
        )
        return LlmClient(LlmConfig(mode=LlmMode.API))
