"""
T1.12 单元测试 — LLM 客户端 (llmClient.py)

测试内容：
  - ModelTier 枚举
  - LLMResponse 数据类
  - LLMResponse.parseJson 方法
  - LlmClient 初始化
  - Mock 模式
  - getModel 方法
  - _mockChat 方法
"""

import json
from unittest.mock import patch

import pytest

from src.core.llmClient import ModelTier, LLMResponse, LlmClient, llmClient


class TestModelTier:
    """ModelTier 枚举测试。"""

    def test_values(self):
        """测试枚举值。"""
        assert ModelTier.SMALL == "small"
        assert ModelTier.MEDIUM == "medium"
        assert ModelTier.LARGE == "large"

    def test_allTiers(self):
        """测试所有层级存在。"""
        tiers = list(ModelTier)
        assert len(tiers) == 3
        assert ModelTier.SMALL in tiers
        assert ModelTier.MEDIUM in tiers
        assert ModelTier.LARGE in tiers


class TestLLMResponse:
    """LLMResponse 数据类测试。"""

    def test_basicCreation(self):
        """测试基本创建。"""
        resp = LLMResponse(
            content="hello",
            model="gpt-4o",
        )
        assert resp.content == "hello"
        assert resp.model == "gpt-4o"
        assert resp.usage == {}
        assert resp.durationMs == 0
        assert resp.mock is False

    def test_withUsage(self):
        """测试带 usage 的创建。"""
        resp = LLMResponse(
            content="hello",
            model="gpt-4o",
            usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            durationMs=500,
            mock=True,
        )
        assert resp.usage["total_tokens"] == 15
        assert resp.durationMs == 500
        assert resp.mock is True

    def test_parseJson_valid(self):
        """测试解析有效 JSON。"""
        resp = LLMResponse(content='{"key": "value"}', model="test")
        result = resp.parseJson()
        assert result == {"key": "value"}

    def test_parseJson_invalid(self):
        """测试解析无效 JSON 返回 None。"""
        resp = LLMResponse(content="not json", model="test")
        result = resp.parseJson()
        assert result is None

    def test_parseJson_jsonBlock(self):
        """测试解析 ```json ... ``` 代码块。"""
        content = 'Some text\n```json\n{"signals": []}\n```\nMore text'
        resp = LLMResponse(content=content, model="test")
        result = resp.parseJson()
        assert result == {"signals": []}

    def test_parseJson_genericBlock(self):
        """测试解析 ``` ... ``` 代码块。"""
        content = 'Text\n```\n{"key": 1}\n```'
        resp = LLMResponse(content=content, model="test")
        result = resp.parseJson()
        assert result == {"key": 1}

    def test_parseJson_empty(self):
        """测试空内容返回 None。"""
        resp = LLMResponse(content="", model="test")
        result = resp.parseJson()
        assert result is None


class TestLlmClientInit:
    """LlmClient 初始化测试。"""

    def test_globalSingleton(self):
        """测试全局单例。"""
        assert llmClient is not None
        assert isinstance(llmClient, LlmClient)

    def test_mockModeWhenNoApiKey(self):
        """测试无 API Key 时启用 Mock 模式。"""
        with patch("src.core.llmClient.settings") as mockSettings:
            mockSettings.openaiApiKey = ""
            mockSettings.openaiBaseUrl = "https://api.openai.com/v1"
            mockSettings.openaiModelSmall = "gpt-4o-mini"
            mockSettings.openaiModelMedium = "gpt-4o"
            mockSettings.openaiModelLarge = "gpt-4o"
            client = LlmClient()
            assert client.mockMode is True

    def test_apiModeWhenHasKey(self):
        """测试有 API Key 时禁用 Mock 模式。"""
        with patch("src.core.llmClient.settings") as mockSettings:
            mockSettings.openaiApiKey = "sk-test"
            mockSettings.openaiBaseUrl = "https://api.openai.com/v1"
            mockSettings.openaiModelSmall = "gpt-4o-mini"
            mockSettings.openaiModelMedium = "gpt-4o"
            mockSettings.openaiModelLarge = "gpt-4o"
            client = LlmClient()
            assert client.mockMode is False

    def test_isMockMode(self):
        """测试 isMockMode 方法。"""
        assert hasattr(llmClient, "isMockMode")
        assert callable(llmClient.isMockMode)
        result = llmClient.isMockMode()
        assert isinstance(result, bool)


class TestGetModel:
    """getModel 方法测试。"""

    def test_smallTier(self):
        """测试 SMALL 层级模型。"""
        with patch("src.core.llmClient.settings") as mockSettings:
            mockSettings.openaiApiKey = ""
            mockSettings.openaiBaseUrl = "https://api.openai.com/v1"
            mockSettings.openaiModelSmall = "gpt-4o-mini"
            mockSettings.openaiModelMedium = "gpt-4o"
            mockSettings.openaiModelLarge = "gpt-4o"
            client = LlmClient()
            model = client.getModel(ModelTier.SMALL)
            assert model == "gpt-4o-mini"

    def test_mediumTier(self):
        """测试 MEDIUM 层级模型。"""
        with patch("src.core.llmClient.settings") as mockSettings:
            mockSettings.openaiApiKey = ""
            mockSettings.openaiBaseUrl = "https://api.openai.com/v1"
            mockSettings.openaiModelSmall = "gpt-4o-mini"
            mockSettings.openaiModelMedium = "gpt-4o"
            mockSettings.openaiModelLarge = "gpt-4o"
            client = LlmClient()
            model = client.getModel(ModelTier.MEDIUM)
            assert model == "gpt-4o"

    def test_largeTier(self):
        """测试 LARGE 层级模型。"""
        with patch("src.core.llmClient.settings") as mockSettings:
            mockSettings.openaiApiKey = ""
            mockSettings.openaiBaseUrl = "https://api.openai.com/v1"
            mockSettings.openaiModelSmall = "gpt-4o-mini"
            mockSettings.openaiModelMedium = "gpt-4o"
            mockSettings.openaiModelLarge = "gpt-4o"
            client = LlmClient()
            model = client.getModel(ModelTier.LARGE)
            assert model == "gpt-4o"


class TestMockChat:
    """_mockChat 方法测试。"""

    def test_returnsLLMResponse(self):
        """测试返回 LLMResponse 对象。"""
        with patch("src.core.llmClient.settings") as mockSettings:
            mockSettings.openaiApiKey = ""
            mockSettings.openaiBaseUrl = "https://api.openai.com/v1"
            mockSettings.openaiModelSmall = "gpt-4o-mini"
            mockSettings.openaiModelMedium = "gpt-4o"
            mockSettings.openaiModelLarge = "gpt-4o"
            client = LlmClient()

            messages = [{"role": "user", "content": "test"}]
            response = client._mockChat(messages, ModelTier.MEDIUM)

            assert isinstance(response, LLMResponse)
            assert response.mock is True
            assert "mock" in response.model
            assert response.durationMs == 0

    def test_mockContentIsValidJson(self):
        """测试 Mock 响应内容是有效 JSON。"""
        with patch("src.core.llmClient.settings") as mockSettings:
            mockSettings.openaiApiKey = ""
            mockSettings.openaiBaseUrl = "https://api.openai.com/v1"
            mockSettings.openaiModelSmall = "gpt-4o-mini"
            mockSettings.openaiModelMedium = "gpt-4o"
            mockSettings.openaiModelLarge = "gpt-4o"
            client = LlmClient()

            messages = [{"role": "user", "content": "test"}]
            response = client._mockChat(messages, ModelTier.SMALL)

            parsed = response.parseJson()
            assert parsed is not None
            assert "signals" in parsed


class TestChatAsync:
    """chat 异步方法测试。"""

    @pytest.mark.asyncio
    async def test_chatInMockMode(self):
        """测试 Mock 模式下的 chat 方法。"""
        with patch("src.core.llmClient.settings") as mockSettings:
            mockSettings.openaiApiKey = ""
            mockSettings.openaiBaseUrl = "https://api.openai.com/v1"
            mockSettings.openaiModelSmall = "gpt-4o-mini"
            mockSettings.openaiModelMedium = "gpt-4o"
            mockSettings.openaiModelLarge = "gpt-4o"
            client = LlmClient()

            messages = [{"role": "user", "content": "test"}]
            # chat() 只接受关键字参数
            response = await client.chat(messages=messages, tier=ModelTier.MEDIUM)

            assert isinstance(response, LLMResponse)
            assert response.mock is True
