"""
S3 Service — LLM 分层路由器（LLM Router）

职责：根据信号特征和任务类型，智能路由到不同层级的 LLM 模型，平衡成本与质量。

路由策略：
  1. 按信源 Tier 路由（成本控制）：
     - Tier 3（高频弱信号）→ small 模型（gpt-4o-mini）
     - Tier 2（二手专业）→ medium 模型（gpt-4o）
     - Tier 1（一手信源）→ medium 模型（gpt-4o）

  2. 按任务类型路由（质量需求）：
     - 信号提取 → 按 source.tier 路由
     - 冲突仲裁 → large 模型（最强可用模型）
     - 假设评估 → large 模型
     - 事件摘要 → medium 模型
     - 简单分类 → small 模型

  3. 动态降级：
     - 大模型超时/失败 → 降级到 medium
     - medium 失败 → 降级到 small
     - small 失败 → 返回错误

  4. 成本统计：
     - 记录每次调用的 token 使用量和成本
     - 按任务类型、模型层级汇总
"""

import time
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any
from enum import Enum
from collections import defaultdict

from src.config import settings
from src.core.llmClient import llmClient, LLMResponse, ModelTier

import structlog

logger = structlog.get_logger(__name__)


# =============================================================================
# 任务类型枚举
# =============================================================================
class TaskType(str, Enum):
    """LLM 任务类型枚举。"""

    SIGNAL_EXTRACTION = "signal_extraction"        # 信号提取
    CONFLICT_ARBITRATION = "conflict_arbitration"  # 冲突仲裁
    HYPOTHESIS_EVALUATION = "hypothesis_evaluation"  # 假设评估
    EVENT_SUMMARY = "event_summary"                # 事件摘要
    SIMPLE_CLASSIFICATION = "simple_classification"  # 简单分类
    EMBEDDING_GENERATION = "embedding_generation"  # 向量生成


# =============================================================================
# 默认参数
# =============================================================================
# 任务类型 → 默认模型层级
DEFAULT_TASK_MODEL_MAPPING = {
    TaskType.SIGNAL_EXTRACTION: ModelTier.MEDIUM,
    TaskType.CONFLICT_ARBITRATION: ModelTier.LARGE,
    TaskType.HYPOTHESIS_EVALUATION: ModelTier.LARGE,
    TaskType.EVENT_SUMMARY: ModelTier.MEDIUM,
    TaskType.SIMPLE_CLASSIFICATION: ModelTier.SMALL,
    TaskType.EMBEDDING_GENERATION: ModelTier.SMALL,
}

# 信源 Tier → 信号提取任务模型层级
TIER_MODEL_MAPPING = {
    1: ModelTier.MEDIUM,  # Tier 1 一手信源：medium
    2: ModelTier.MEDIUM,  # Tier 2 二手专业：medium
    3: ModelTier.SMALL,   # Tier 3 高频弱信号：small
}

# 模型成本（USD per 1K tokens，参考 OpenAI 定价）
MODEL_COST_PER_1K = {
    "gpt-4o-mini": {"input": 0.00015, "output": 0.0006},
    "gpt-4o": {"input": 0.0025, "output": 0.01},
    "gpt-4o-large": {"input": 0.005, "output": 0.015},
    "claude-sonnet-4-20250514": {"input": 0.003, "output": 0.015},
}


class LlmRouter:
    """
    LLM 分层路由器。

    根据任务类型和信源特征智能路由到不同层级的 LLM 模型。
    """

    def __init__(
        self,
        *,
        taskModelMapping: Optional[Dict[TaskType, ModelTier]] = None,
        enableFallback: bool = True,
    ):
        """
        初始化 LLM 路由器。

        Args:
            taskModelMapping: 任务类型到模型层级的映射，None 时使用默认值
            enableFallback: 是否启用降级（大模型失败时降级到小模型）
        """
        self.taskModelMapping = taskModelMapping or dict(DEFAULT_TASK_MODEL_MAPPING)
        self.enableFallback = enableFallback

        # 成本统计
        self._costStats: Dict[str, Dict[str, Any]] = defaultdict(lambda: {
            "totalCalls": 0,
            "totalInputTokens": 0,
            "totalOutputTokens": 0,
            "totalCost": 0.0,
            "errors": 0,
            "fallbacks": 0,
        })

        logger.info(
            "llm_router_init",
            taskModelMapping={k.value: v.value for k, v in self.taskModelMapping.items()},
            enableFallback=enableFallback,
            mockMode=llmClient.isMockMode(),
        )

    # =========================================================================
    # 主路由接口
    # =========================================================================
    async def route(
        self,
        *,
        taskType: TaskType,
        messages: List[Dict[str, str]],
        sourceTier: Optional[int] = None,
        temperature: float = 0.1,
        maxTokens: int = 2000,
        responseFormat: Optional[Dict[str, str]] = None,
    ) -> LLMResponse:
        """
        路由 LLM 调用。

        根据任务类型和信源 Tier 选择合适的模型层级。
        如果启用降级且调用失败，会自动降级到更小的模型。

        Args:
            taskType: 任务类型
            messages: 消息列表
            sourceTier: 信源层级（仅 signal_extraction 任务使用）
            temperature: 温度参数
            maxTokens: 最大输出 token 数
            responseFormat: 响应格式

        Returns:
            LLMResponse: LLM 响应
        """
        # 1. 选择初始模型层级
        modelTier = self._selectModelTier(taskType, sourceTier)

        # 2. 调用 LLM（带降级）
        response = await self._callWithFallback(
            taskType=taskType,
            messages=messages,
            initialTier=modelTier,
            temperature=temperature,
            maxTokens=maxTokens,
            responseFormat=responseFormat,
        )

        # 3. 记录成本
        self._recordCost(taskType, response)

        return response

    async def routeExtraction(
        self,
        *,
        messages: List[Dict[str, str]],
        sourceTier: int,
        temperature: float = 0.1,
        maxTokens: int = 2000,
    ) -> LLMResponse:
        """
        信号提取任务路由（便捷方法）。

        Args:
            messages: 消息列表
            sourceTier: 信源层级
            temperature: 温度参数
            maxTokens: 最大输出 token 数

        Returns:
            LLMResponse: LLM 响应
        """
        return await self.route(
            taskType=TaskType.SIGNAL_EXTRACTION,
            messages=messages,
            sourceTier=sourceTier,
            temperature=temperature,
            maxTokens=maxTokens,
            responseFormat={"type": "json_object"},
        )

    async def routeArbitration(
        self,
        *,
        messages: List[Dict[str, str]],
        temperature: float = 0.1,
        maxTokens: int = 3000,
    ) -> LLMResponse:
        """
        冲突仲裁任务路由（便捷方法）。

        使用 large 模型进行冲突仲裁。

        Args:
            messages: 消息列表
            temperature: 温度参数
            maxTokens: 最大输出 token 数

        Returns:
            LLMResponse: LLM 响应
        """
        return await self.route(
            taskType=TaskType.CONFLICT_ARBITRATION,
            messages=messages,
            temperature=temperature,
            maxTokens=maxTokens,
            responseFormat={"type": "json_object"},
        )

    async def routeSummary(
        self,
        *,
        messages: List[Dict[str, str]],
        temperature: float = 0.3,
        maxTokens: int = 1000,
    ) -> LLMResponse:
        """
        事件摘要任务路由（便捷方法）。

        Args:
            messages: 消息列表
            temperature: 温度参数
            maxTokens: 最大输出 token 数

        Returns:
            LLMResponse: LLM 响应
        """
        return await self.route(
            taskType=TaskType.EVENT_SUMMARY,
            messages=messages,
            temperature=temperature,
            maxTokens=maxTokens,
        )

    # =========================================================================
    # 模型选择
    # =========================================================================
    def _selectModelTier(
        self,
        taskType: TaskType,
        sourceTier: Optional[int],
    ) -> ModelTier:
        """
        选择模型层级。

        对于信号提取任务，使用 sourceTier 路由；
        对于其他任务，使用 taskModelMapping 路由。

        Args:
            taskType: 任务类型
            sourceTier: 信源层级

        Returns:
            ModelTier: 模型层级
        """
        if taskType == TaskType.SIGNAL_EXTRACTION and sourceTier is not None:
            return TIER_MODEL_MAPPING.get(sourceTier, ModelTier.MEDIUM)

        return self.taskModelMapping.get(taskType, ModelTier.MEDIUM)

    async def _callWithFallback(
        self,
        *,
        taskType: TaskType,
        messages: List[Dict[str, str]],
        initialTier: ModelTier,
        temperature: float,
        maxTokens: int,
        responseFormat: Optional[Dict[str, str]],
    ) -> LLMResponse:
        """
        带降级的 LLM 调用。

        降级链：large → medium → small

        Args:
            taskType: 任务类型
            messages: 消息列表
            initialTier: 初始模型层级
            temperature: 温度参数
            maxTokens: 最大输出 token 数
            responseFormat: 响应格式

        Returns:
            LLMResponse: LLM 响应
        """
        if not self.enableFallback:
            return await llmClient.chat(
                messages=messages,
                tier=initialTier,
                temperature=temperature,
                maxTokens=maxTokens,
                responseFormat=responseFormat,
            )

        # 构建降级链
        fallbackChain = self._buildFallbackChain(initialTier)

        lastError = None
        for i, tier in enumerate(fallbackChain):
            try:
                response = await llmClient.chat(
                    messages=messages,
                    tier=tier,
                    temperature=temperature,
                    maxTokens=maxTokens,
                    responseFormat=responseFormat,
                )

                if i > 0:
                    # 记录降级
                    self._costStats[taskType.value]["fallbacks"] += 1
                    logger.warning(
                        "llm_fallback_used",
                        taskType=taskType.value,
                        originalTier=initialTier.value,
                        fallbackTier=tier.value,
                    )

                return response

            except Exception as e:
                lastError = e
                logger.warning(
                    "llm_call_failed_trying_fallback",
                    taskType=taskType.value,
                    tier=tier.value,
                    error=str(e),
                    nextFallback=i < len(fallbackChain) - 1,
                )
                continue

        # 所有降级都失败
        self._costStats[taskType.value]["errors"] += 1
        raise lastError or RuntimeError("all_llm_calls_failed")

    def _buildFallbackChain(self, initialTier: ModelTier) -> List[ModelTier]:
        """
        构建降级链。

        降级顺序：large → medium → small

        Args:
            initialTier: 初始模型层级

        Returns:
            List[ModelTier]: 降级链
        """
        allTiers = [ModelTier.LARGE, ModelTier.MEDIUM, ModelTier.SMALL]
        startIndex = allTiers.index(initialTier)
        return allTiers[startIndex:]

    # =========================================================================
    # 成本统计
    # =========================================================================
    def _recordCost(self, taskType: TaskType, response: LLMResponse) -> None:
        """
        记录 LLM 调用成本。

        Args:
            taskType: 任务类型
            response: LLM 响应
        """
        stats = self._costStats[taskType.value]
        stats["totalCalls"] += 1

        usage = response.usage or {}
        inputTokens = usage.get("prompt_tokens", 0)
        outputTokens = usage.get("completion_tokens", 0)

        stats["totalInputTokens"] += inputTokens
        stats["totalOutputTokens"] += outputTokens

        # 计算成本
        cost = self._calcCost(response.model, inputTokens, outputTokens)
        stats["totalCost"] += cost

    def _calcCost(
        self,
        model: str,
        inputTokens: int,
        outputTokens: int,
    ) -> float:
        """
        计算 LLM 调用成本（USD）。

        Args:
            model: 模型名称
            inputTokens: 输入 token 数
            outputTokens: 输出 token 数

        Returns:
            float: 成本（USD）
        """
        # 处理 mock 模型名称（如 "gpt-4o-mini (mock)"）
        cleanModel = model.split(" (")[0]

        pricing = MODEL_COST_PER_1K.get(cleanModel)
        if pricing is None:
            return 0.0

        inputCost = (inputTokens / 1000) * pricing["input"]
        outputCost = (outputTokens / 1000) * pricing["output"]

        return round(inputCost + outputCost, 6)

    # =========================================================================
    # 统计查询
    # =========================================================================
    def getCostStats(self) -> Dict[str, Any]:
        """
        获取成本统计。

        Returns:
            Dict[str, Any]: 按任务类型分组的成本统计
        """
        result = {}
        for taskType, stats in self._costStats.items():
            result[taskType] = {
                "totalCalls": stats["totalCalls"],
                "totalInputTokens": stats["totalInputTokens"],
                "totalOutputTokens": stats["totalOutputTokens"],
                "totalCost": round(stats["totalCost"], 6),
                "errors": stats["errors"],
                "fallbacks": stats["fallbacks"],
                "avgCostPerCall": round(
                    stats["totalCost"] / stats["totalCalls"], 6
                ) if stats["totalCalls"] > 0 else 0.0,
            }
        return result

    def getRoutingPolicy(self) -> Dict[str, Any]:
        """
        获取当前路由策略。

        Returns:
            Dict[str, Any]: 路由策略详情
        """
        return {
            "taskModelMapping": {
                k.value: v.value for k, v in self.taskModelMapping.items()
            },
            "tierModelMapping": {
                str(k): v.value for k, v in TIER_MODEL_MAPPING.items()
            },
            "enableFallback": self.enableFallback,
            "mockMode": llmClient.isMockMode(),
            "availableModels": {
                "small": llmClient.getModel(ModelTier.SMALL),
                "medium": llmClient.getModel(ModelTier.MEDIUM),
                "large": llmClient.getModel(ModelTier.LARGE),
            },
        }

    def resetStats(self) -> None:
        """重置成本统计。"""
        self._costStats.clear()
        logger.info("llm_router_stats_reset")


# 全局 LLM 路由器单例
llmRouter = LlmRouter()
