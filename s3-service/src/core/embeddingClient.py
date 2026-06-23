"""
S3 Service — Embedding 客户端

职责：将文本转换为 1536 维向量，用于信号语义去重和相似检索。

设计要点：
  1. 真实模式：调用 OpenAI Embeddings API（text-embedding-3-small，1536 维）
  2. Mock 模式：无 API Key 时使用基于关键词 hash 的伪向量（确定性 + 可比较）
  3. 异步接口：与 LLM 客户端保持一致的异步调用风格
  4. 批量支持：支持单条和批量 embedding 生成

向量维度 1536 与 signals.embedding 字段（vector(1536)）一致。
"""

import hashlib
from typing import List, Optional

import httpx
import structlog

from src.config import settings

logger = structlog.get_logger(__name__)


# Embedding 维度（与 signals.embedding 字段一致）
EMBEDDING_DIM = 1536

# OpenAI Embeddings 模型
EMBEDDING_MODEL = "text-embedding-3-small"


class EmbeddingResponse:
    """
    Embedding 响应封装。

    封装单次 embedding 调用的结果，便于扩展（如缓存、token 计费等）。
    """

    def __init__(
        self,
        *,
        embedding: List[float],
        model: str,
        mock: bool = False,
        tokens: int = 0,
    ):
        """
        初始化 Embedding 响应。

        Args:
            embedding: 向量列表（长度 1536）
            model: 使用的模型名
            mock: 是否为 mock 模式
            tokens: 消耗的 token 数（mock 模式为 0）
        """
        self.embedding = embedding
        self.model = model
        self.mock = mock
        self.tokens = tokens


class EmbeddingClient:
    """
    Embedding 客户端。

    支持真实 OpenAI API 和 Mock 模式两种工作方式。
    Mock 模式下使用基于关键词 hash 的确定性伪向量，
    保证相同/相似文本生成相近向量（用于测试去重逻辑）。
    """

    def __init__(self):
        """初始化 Embedding 客户端，根据 API Key 自动选择模式。"""
        self.apiKey = settings.openaiApiKey
        self.baseUrl = settings.openaiBaseUrl
        self.mockMode = not bool(self.apiKey)
        self.model = EMBEDDING_MODEL

        if self.mockMode:
            logger.warning(
                "embedding_client_mock_mode",
                reason="OPENAI_API_KEY not set, using mock embeddings",
            )

    def isMockMode(self) -> bool:
        """
        判断是否为 Mock 模式。

        Returns:
            bool: True 表示 Mock 模式
        """
        return self.mockMode

    def getModel(self) -> str:
        """
        获取当前使用的模型名。

        Returns:
            str: 模型名
        """
        return self.model

    async def embed(self, text: str) -> EmbeddingResponse:
        """
        生成单条文本的 embedding。

        Args:
            text: 待向量化的文本

        Returns:
            EmbeddingResponse: embedding 响应
        """
        if self.mockMode:
            return self._mockEmbed(text)

        return await self._apiEmbed(text)

    async def embedBatch(self, texts: List[str]) -> List[EmbeddingResponse]:
        """
        批量生成 embedding。

        Args:
            texts: 文本列表

        Returns:
            List[EmbeddingResponse]: embedding 响应列表
        """
        if not texts:
            return []

        if self.mockMode:
            return [self._mockEmbed(t) for t in texts]

        # OpenAI 批量接口（一次请求处理多条）
        return await self._apiEmbedBatch(texts)

    async def _apiEmbed(self, text: str) -> EmbeddingResponse:
        """
        调用 OpenAI API 生成单条 embedding。

        Args:
            text: 待向量化的文本

        Returns:
            EmbeddingResponse: embedding 响应
        """
        headers = {
            "Authorization": f"Bearer {self.apiKey}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "input": text,
        }

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(
                    f"{self.baseUrl}/embeddings",
                    headers=headers,
                    json=payload,
                )
                response.raise_for_status()
                data = response.json()

            embedding = data["data"][0]["embedding"]
            tokens = data.get("usage", {}).get("total_tokens", 0)

            return EmbeddingResponse(
                embedding=embedding,
                model=self.model,
                mock=False,
                tokens=tokens,
            )
        except Exception as e:
            logger.error(
                "embedding_api_error",
                error=str(e),
                textLen=len(text),
            )
            # 失败时降级为 mock
            return self._mockEmbed(text)

    async def _apiEmbedBatch(self, texts: List[str]) -> List[EmbeddingResponse]:
        """
        调用 OpenAI API 批量生成 embedding。

        Args:
            texts: 文本列表

        Returns:
            List[EmbeddingResponse]: embedding 响应列表
        """
        headers = {
            "Authorization": f"Bearer {self.apiKey}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "input": texts,
        }

        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                response = await client.post(
                    f"{self.baseUrl}/embeddings",
                    headers=headers,
                    json=payload,
                )
                response.raise_for_status()
                data = response.json()

            results: List[EmbeddingResponse] = []
            tokens = data.get("usage", {}).get("total_tokens", 0)
            for item in data["data"]:
                results.append(EmbeddingResponse(
                    embedding=item["embedding"],
                    model=self.model,
                    mock=False,
                    tokens=tokens // len(texts) if texts else 0,
                ))
            return results
        except Exception as e:
            logger.error(
                "embedding_batch_api_error",
                error=str(e),
                textCount=len(texts),
            )
            # 失败时降级为 mock
            return [self._mockEmbed(t) for t in texts]

    def _mockEmbed(self, text: str) -> EmbeddingResponse:
        """
        Mock 模式：基于关键词 hash 生成确定性伪向量。

        设计要点：
          1. 确定性：相同文本生成相同向量
          2. 相似性：相同关键词的文本生成相近向量（用于测试去重）
          3. 维度：1536 维，与真实 embedding 一致
          4. 安全性：值域控制在 [-1, 1]，避免 NaN 或极大值

        实现方法：
          - 将文本分词（按空格/标点）
          - 每个词 hash 到向量的若干位置并累加 ±1.0
          - 最终归一化到单位长度

        Args:
            text: 待向量化的文本

        Returns:
            EmbeddingResponse: mock embedding 响应
        """
        vector = [0.0] * EMBEDDING_DIM

        # 简单分词：按空格和常见标点切分，转小写
        import re
        tokens = re.findall(r"[a-zA-Z0-9\u4e00-\u9fff]+", text.lower())

        if not tokens:
            # 空文本：返回零向量（调用方需处理）
            return EmbeddingResponse(
                embedding=vector,
                model=f"{self.model} (mock)",
                mock=True,
                tokens=0,
            )

        # 每个词 hash 到多个位置，累加 ±1.0 贡献
        for token in tokens:
            # 使用 SHA256 生成确定性 hash
            hashBytes = hashlib.sha256(token.encode("utf-8")).digest()

            # 一个词影响 4 个位置（增加相似文本的碰撞概率）
            for i in range(4):
                offset = i * 8
                if offset + 5 <= len(hashBytes):
                    # 位置：hash 的 4 字节映射到 [0, EMBEDDING_DIM)
                    pos = int.from_bytes(hashBytes[offset:offset + 4], "big") % EMBEDDING_DIM
                    # 值：使用下一字节的奇偶性决定 ±1.0（避免 NaN）
                    sign = 1.0 if hashBytes[offset + 4] % 2 == 0 else -1.0
                    vector[pos] += sign

        # L2 归一化（使余弦相似度计算正确）
        norm = sum(v * v for v in vector) ** 0.5
        if norm > 0:
            vector = [v / norm for v in vector]

        return EmbeddingResponse(
            embedding=vector,
            model=f"{self.model} (mock)",
            mock=True,
            tokens=0,
        )


# 全局 Embedding 客户端单例
embeddingClient = EmbeddingClient()
