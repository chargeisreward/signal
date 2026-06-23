"""
T1.12 单元测试 — Embedding 客户端 (embeddingClient.py)

测试内容：
  - Mock 模式启用条件
  - Mock embedding 维度正确 (1536)
  - Mock embedding L2 归一化
  - 相同文本生成相同向量（确定性）
  - 不同文本生成不同向量
  - 相似文本余弦相似度较高
"""

import math
from unittest.mock import patch

import pytest

from src.core.embeddingClient import EmbeddingClient, EMBEDDING_DIM, EMBEDDING_MODEL


class TestEmbeddingClientInit:
    """Embedding 客户端初始化测试。"""

    def test_mockModeWhenNoApiKey(self):
        """测试无 API Key 时启用 Mock 模式。"""
        with patch("src.core.embeddingClient.settings") as mockSettings:
            mockSettings.openaiApiKey = ""
            client = EmbeddingClient()
            assert client.mockMode is True

    def test_apiModeWhenHasKey(self):
        """测试有 API Key 时禁用 Mock 模式。"""
        with patch("src.core.embeddingClient.settings") as mockSettings:
            mockSettings.openaiApiKey = "sk-test-key"
            client = EmbeddingClient()
            assert client.mockMode is False

    def test_modelName(self):
        """测试模型名称。"""
        client = EmbeddingClient()
        assert client.model == EMBEDDING_MODEL
        assert EMBEDDING_MODEL == "text-embedding-3-small"

    def test_embeddingDim(self):
        """测试 embedding 维度常量。"""
        assert EMBEDDING_DIM == 1536


class TestMockEmbed:
    """Mock embedding 生成测试。"""

    def test_dimension(self):
        """测试 Mock 向量维度正确。"""
        client = EmbeddingClient()
        response = client._mockEmbed("NVIDIA HBM3E production")
        assert len(response.embedding) == EMBEDDING_DIM

    def test_normalized(self):
        """测试 Mock 向量 L2 归一化。"""
        client = EmbeddingClient()
        response = client._mockEmbed("test text for normalization")
        vec = response.embedding
        norm = math.sqrt(sum(x * x for x in vec))
        assert norm == pytest.approx(1.0, rel=1e-5)

    def test_deterministic(self):
        """测试相同文本生成相同向量。"""
        client = EmbeddingClient()
        text = "NVIDIA announces HBM3E"
        r1 = client._mockEmbed(text)
        r2 = client._mockEmbed(text)
        assert r1.embedding == r2.embedding

    def test_differentTextDifferentVector(self):
        """测试不同文本生成不同向量。"""
        client = EmbeddingClient()
        r1 = client._mockEmbed("NVIDIA HBM3E production expansion")
        r2 = client._mockEmbed("AMD MI300X demand surge in data center")
        assert r1.embedding != r2.embedding

    def test_noNaN(self):
        """测试 Mock 向量不含 NaN 值。"""
        client = EmbeddingClient()
        response = client._mockEmbed("test text for nan check")
        for val in response.embedding:
            assert not math.isnan(val), "向量包含 NaN 值"
            assert not math.isinf(val), "向量包含 Inf 值"

    def test_responseModel(self):
        """测试响应模型字段包含基础模型名。"""
        client = EmbeddingClient()
        response = client._mockEmbed("test")
        assert hasattr(response, "model")
        # Mock 模式下 model 字段为 "{baseModel} (mock)"
        assert EMBEDDING_MODEL in response.model


class TestEmbedAsync:
    """embed 异步方法测试。"""

    @pytest.mark.asyncio
    async def test_embedReturnsResponse(self):
        """测试 embed 方法返回 EmbeddingResponse。"""
        with patch("src.core.embeddingClient.settings") as mockSettings:
            mockSettings.openaiApiKey = ""
            client = EmbeddingClient()
            response = await client.embed("test text")
            assert response is not None
            assert len(response.embedding) == EMBEDDING_DIM


class TestCosineSimilarity:
    """余弦相似度计算测试。"""

    def _cosineSim(self, v1, v2):
        """计算两个向量的余弦相似度。"""
        dot = sum(a * b for a, b in zip(v1, v2))
        n1 = math.sqrt(sum(a * a for a in v1))
        n2 = math.sqrt(sum(b * b for b in v2))
        if n1 == 0 or n2 == 0:
            return 0.0
        return dot / (n1 * n2)

    def test_identicalTextSimilarity1(self):
        """测试相同文本相似度为 1.0。"""
        client = EmbeddingClient()
        text = "NVIDIA HBM3E"
        r1 = client._mockEmbed(text)
        r2 = client._mockEmbed(text)
        sim = self._cosineSim(r1.embedding, r2.embedding)
        assert sim == pytest.approx(1.0, rel=1e-5)

    def test_similarTextHigherThanDifferent(self):
        """测试相似文本相似度高于完全不同文本。"""
        client = EmbeddingClient()
        base = client._mockEmbed("NVIDIA HBM3E production expansion")
        similar = client._mockEmbed("NVIDIA HBM3E production expansion Q3")
        different = client._mockEmbed("Samsung foundry revenue decline")

        simSimilar = self._cosineSim(base.embedding, similar.embedding)
        simDifferent = self._cosineSim(base.embedding, different.embedding)

        # 相似文本的相似度应高于完全不同的文本
        assert simSimilar >= simDifferent
