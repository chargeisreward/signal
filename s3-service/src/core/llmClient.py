"""
S3 Service — LLM 客户端封装

提供统一的 LLM 调用接口，支持：
  - 多模型路由（small/medium/large）
  - OpenAI 兼容 API
  - Mock 模式（无 API Key 时使用，基于关键词的简单提取，用于测试）
  - 结构化 JSON 输出
  - 错误重试（tenacity）

分层路由策略（成本控制）：
  - Tier 3 弱信号 → small 模型（gpt-4o-mini）
  - Tier 1/2 一手/专业信源 → medium 模型（gpt-4o）
  - 冲突仲裁 → large 模型（最强可用模型）
"""

import json
import time
from typing import Optional, Dict, Any, List
from enum import Enum

import httpx
from tenacity import (
    retry,
    stop_after_attempt,
    wait_exponential,
    retry_if_exception_type,
)
import structlog

from src.config import settings

logger = structlog.get_logger(__name__)


class ModelTier(str, Enum):
    """LLM 模型层级枚举。"""

    SMALL = "small"   # Tier 3 弱信号粗筛
    MEDIUM = "medium"  # 常规推理（Tier 1/2）
    LARGE = "large"   # 冲突仲裁


class LLMResponse:
    """
    LLM 响应封装。

    包含文本内容、使用量、耗时等信息。
    """

    def __init__(
        self,
        *,
        content: str,
        model: str,
        usage: Optional[Dict[str, int]] = None,
        durationMs: int = 0,
        mock: bool = False,
    ):
        """
        初始化 LLM 响应。

        Args:
            content: 响应文本内容
            model: 使用的模型名称
            usage: token 使用量 (prompt/completion/total)
            durationMs: 耗时（毫秒）
            mock: 是否为 mock 模式
        """
        self.content = content
        self.model = model
        self.usage = usage or {}
        self.durationMs = durationMs
        self.mock = mock

    def parseJson(self) -> Optional[Any]:
        """
        尝试将响应内容解析为 JSON。

        Returns:
            Optional[Any]: 解析后的 JSON 对象，失败则返回 None
        """
        try:
            # 尝试直接解析
            return json.loads(self.content)
        except json.JSONDecodeError:
            # 尝试提取 JSON 块（```json ... ```）
            text = self.content.strip()
            if "```json" in text:
                start = text.find("```json") + 7
                end = text.rfind("```")
                if end > start:
                    try:
                        return json.loads(text[start:end].strip())
                    except json.JSONDecodeError:
                        pass
            if "```" in text:
                start = text.find("```") + 3
                end = text.rfind("```")
                if end > start:
                    try:
                        return json.loads(text[start:end].strip())
                    except json.JSONDecodeError:
                        pass
            return None


class LlmClient:
    """
    LLM 客户端封装类。

    支持 OpenAI 兼容 API 和 mock 模式。
    根据模型层级自动路由到对应模型。
    """

    def __init__(self):
        """初始化 LLM 客户端，读取配置并检测 mock 模式。"""
        self.apiKey = settings.openaiApiKey
        self.baseUrl = settings.openaiBaseUrl
        self.models = {
            ModelTier.SMALL: settings.openaiModelSmall,
            ModelTier.MEDIUM: settings.openaiModelMedium,
            ModelTier.LARGE: settings.openaiModelLarge,
        }
        self.mockMode = not bool(self.apiKey)
        if self.mockMode:
            logger.warning(
                "llm_mock_mode_enabled",
                reason="OPENAI_API_KEY not set, using mock mode",
            )

    def getModel(self, tier: ModelTier) -> str:
        """
        获取指定层级的模型名称。

        Args:
            tier: 模型层级

        Returns:
            str: 模型名称
        """
        return self.models.get(tier, self.models[ModelTier.MEDIUM])

    def isMockMode(self) -> bool:
        """
        检查是否为 mock 模式。

        Returns:
            bool: True 表示 mock 模式
        """
        return self.mockMode

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
        retry=retry_if_exception_type((httpx.HTTPError, json.JSONDecodeError)),
    )
    async def chat(
        self,
        *,
        messages: List[Dict[str, str]],
        tier: ModelTier = ModelTier.MEDIUM,
        temperature: float = 0.1,
        maxTokens: int = 2000,
        responseFormat: Optional[Dict[str, str]] = None,
    ) -> LLMResponse:
        """
        调用 LLM 进行对话。

        Args:
            messages: 消息列表 [{role, content}, ...]
            tier: 模型层级
            temperature: 温度参数（0-1）
            maxTokens: 最大输出 token 数
            responseFormat: 响应格式（如 {"type": "json_object"}）

        Returns:
            LLMResponse: LLM 响应

        Raises:
            httpx.HTTPError: API 调用失败
            json.JSONDecodeError: 响应解析失败
        """
        if self.mockMode:
            return self._mockChat(messages, tier)

        model = self.getModel(tier)
        startTime = time.time()

        headers = {
            "Authorization": f"Bearer {self.apiKey}",
            "Content-Type": "application/json",
        }

        payload: Dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": maxTokens,
        }
        if responseFormat is not None:
            payload["response_format"] = responseFormat

        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(
                f"{self.baseUrl}/chat/completions",
                headers=headers,
                json=payload,
            )
            response.raise_for_status()
            data = response.json()

        durationMs = int((time.time() - startTime) * 1000)
        content = data["choices"][0]["message"]["content"]
        usage = data.get("usage", {})

        logger.info(
            "llm_call_success",
            model=model,
            tier=tier.value,
            durationMs=durationMs,
            promptTokens=usage.get("prompt_tokens", 0),
            completionTokens=usage.get("completion_tokens", 0),
        )

        return LLMResponse(
            content=content,
            model=model,
            usage=usage,
            durationMs=durationMs,
            mock=False,
        )

    def _mockChat(
        self,
        messages: List[Dict[str, str]],
        tier: ModelTier,
    ) -> LLMResponse:
        """
        Mock 模式：返回模拟响应。

        当未配置 OPENAI_API_KEY 时使用，用于开发和测试。
        不实际调用 LLM API，返回空内容或简单文本。

        Args:
            messages: 消息列表
            tier: 模型层级

        Returns:
            LLMResponse: 模拟响应
        """
        model = self.getModel(tier)
        return LLMResponse(
            content='{"signals": []}',
            model=f"{model} (mock)",
            usage={"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            durationMs=0,
            mock=True,
        )


# 全局 LLM 客户端单例
llmClient = LlmClient()
