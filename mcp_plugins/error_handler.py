"""
MCP 插件 — 错误处理与重试模块。

提供 API 调用失败时的自动重试机制：
  - retryWithBackoff: 指数退避重试装饰器
  - safeHttpCall: 安全 HTTP 调用封装
  - ToolError: 工具调用异常基类

设计要点：
  - 默认重试 3 次，指数退避（1s, 2s, 4s）
  - 可配置重试次数和退避基数
  - 对 5xx 错误和连接错误重试，4xx 错误不重试
  - 结构化日志记录每次重试
"""

import asyncio
import functools
import random
import time
from typing import Any, Awaitable, Callable, Optional, Tuple, TypeVar

import structlog

logger = structlog.get_logger(__name__)

T = TypeVar("T")


# =============================================================================
# 异常定义
# =============================================================================
class ToolError(Exception):
    """MCP 工具调用异常基类。"""

    def __init__(self, message: str, *, toolName: str = "", cause: Optional[Exception] = None):
        """
        初始化工具异常。

        Args:
            message: 错误消息
            toolName: 工具名称
            cause: 原始异常
        """
        super().__init__(message)
        self.toolName = toolName
        self.cause = cause


class RetryableError(ToolError):
    """可重试的工具异常（5xx 错误、连接超时等）。"""


class NonRetryableError(ToolError):
    """不可重试的工具异常（4xx 错误、参数错误等）。"""


# =============================================================================
# 重试装饰器
# =============================================================================
def retryWithBackoff(
    maxRetries: int = 3,
    baseDelay: float = 1.0,
    maxDelay: float = 10.0,
    retryOn: Tuple[type, ...] = (RetryableError,),
) -> Callable[[Callable[..., Awaitable[T]]], Callable[..., Awaitable[T]]]:
    """
    指数退避重试装饰器（异步函数）。

    Args:
        maxRetries: 最大重试次数（默认 3）
        baseDelay: 基础退避秒数（默认 1.0）
        maxDelay: 最大退避秒数（默认 10.0）
        retryOn: 触发重试的异常类型元组

    Returns:
        装饰后的异步函数

    重试策略：
        - 第 1 次重试：等待 baseDelay * 1 + jitter
        - 第 2 次重试：等待 baseDelay * 2 + jitter
        - 第 3 次重试：等待 baseDelay * 4 + jitter
        - jitter: 0~1 秒随机值，避免重试风暴
    """
    def decorator(func: Callable[..., Awaitable[T]]) -> Callable[..., Awaitable[T]]:
        @functools.wraps(func)
        async def wrapper(*args: Any, **kwargs: Any) -> T:
            lastException: Optional[Exception] = None
            for attempt in range(maxRetries + 1):
                try:
                    return await func(*args, **kwargs)
                except retryOn as e:
                    lastException = e
                    if attempt >= maxRetries:
                        logger.error(
                            "retry_exhausted",
                            func=func.__name__,
                            attempt=attempt + 1,
                            maxRetries=maxRetries + 1,
                            error=str(e),
                        )
                        raise ToolError(
                            f"工具 {func.__name__} 重试 {maxRetries} 次后仍失败: {e}",
                            toolName=func.__name__,
                            cause=e,
                        ) from e
                    # 计算退避时间（指数退避 + jitter）
                    delay = min(baseDelay * (2 ** attempt) + random.uniform(0, 1), maxDelay)
                    logger.warning(
                        "retry_attempt",
                        func=func.__name__,
                        attempt=attempt + 1,
                        nextRetryIn=f"{delay:.2f}s",
                        error=str(e),
                    )
                    await asyncio.sleep(delay)
                except NonRetryableError as e:
                    # 4xx 错误不重试
                    logger.error(
                        "non_retryable_error",
                        func=func.__name__,
                        error=str(e),
                    )
                    raise
            # 理论上不会到达
            raise ToolError(
                f"工具 {func.__name__} 重试耗尽",
                toolName=func.__name__,
                cause=lastException,
            )
        return wrapper
    return decorator


# =============================================================================
# HTTP 状态码分类
# =============================================================================
def classifyHttpError(statusCode: int, responseBody: str = "") -> ToolError:
    """
    根据 HTTP 状态码分类错误。

    Args:
        statusCode: HTTP 状态码
        responseBody: 响应体（用于错误消息）

    Returns:
        ToolError: 可重试或不可重试的异常
    """
    if 500 <= statusCode < 600:
        return RetryableError(
            f"服务器错误 (HTTP {statusCode}): {responseBody[:200]}",
        )
    elif 400 <= statusCode < 500:
        return NonRetryableError(
            f"客户端错误 (HTTP {statusCode}): {responseBody[:200]}",
        )
    else:
        return RetryableError(
            f"未知 HTTP 状态码 {statusCode}: {responseBody[:200]}",
        )


# =============================================================================
# 安全 HTTP 调用封装
# =============================================================================
async def safeHttpCall(
    httpFunc: Callable[..., Awaitable[Tuple[int, str]]],
    *args: Any,
    toolName: str = "",
    maxRetries: int = 3,
    **kwargs: Any,
) -> Tuple[int, str]:
    """
    安全 HTTP 调用封装（带重试）。

    Args:
        httpFunc: HTTP 调用函数，返回 (statusCode, responseBody)
        *args: 位置参数
        toolName: 调用方工具名（用于日志）
        maxRetries: 最大重试次数
        **kwargs: 关键字参数

    Returns:
        Tuple[int, str]: (状态码, 响应体)

    Raises:
        ToolError: 重试耗尽后仍失败
    """
    lastException: Optional[Exception] = None
    for attempt in range(maxRetries + 1):
        try:
            statusCode, body = await httpFunc(*args, **kwargs)
            if statusCode >= 500:
                raise classifyHttpError(statusCode, body)
            if statusCode >= 400:
                raise classifyHttpError(statusCode, body)
            return statusCode, body
        except RetryableError as e:
            lastException = e
            if attempt >= maxRetries:
                logger.error(
                    "http_retry_exhausted",
                    toolName=toolName,
                    attempt=attempt + 1,
                    error=str(e),
                )
                raise ToolError(
                    f"HTTP 调用重试 {maxRetries} 次后仍失败: {e}",
                    toolName=toolName,
                    cause=e,
                ) from e
            delay = min(1.0 * (2 ** attempt) + random.uniform(0, 1), 10.0)
            logger.warning(
                "http_retry_attempt",
                toolName=toolName,
                attempt=attempt + 1,
                nextRetryIn=f"{delay:.2f}s",
                error=str(e),
            )
            await asyncio.sleep(delay)
        except NonRetryableError as e:
            logger.error(
                "http_non_retryable_error",
                toolName=toolName,
                error=str(e),
            )
            raise
        except Exception as e:
            # 连接错误、超时等可重试
            lastException = e
            if attempt >= maxRetries:
                raise ToolError(
                    f"HTTP 调用异常: {e}",
                    toolName=toolName,
                    cause=e,
                ) from e
            delay = min(1.0 * (2 ** attempt) + random.uniform(0, 1), 10.0)
            logger.warning(
                "http_exception_retry",
                toolName=toolName,
                attempt=attempt + 1,
                nextRetryIn=f"{delay:.2f}s",
                error=str(e),
            )
            await asyncio.sleep(delay)
    raise ToolError(
        f"HTTP 调用重试耗尽",
        toolName=toolName,
        cause=lastException,
    )


# =============================================================================
# 工具结果格式化
# =============================================================================
def formatToolResult(
    success: bool,
    data: Any = None,
    error: str = "",
    toolName: str = "",
) -> dict:
    """
    格式化工具返回结果（OpenClaw 兼容格式）。

    Args:
        success: 是否成功
        data: 返回数据
        error: 错误消息
        toolName: 工具名称

    Returns:
        dict: OpenClaw 工具结果格式
            {
                "content": [{"type": "text", "text": "..."}],
                "metadata": {"success": bool, "tool": str, "timestamp": float}
            }
    """
    import json

    if success:
        if isinstance(data, (dict, list)):
            text = json.dumps(data, ensure_ascii=False, indent=2, default=str)
        else:
            text = str(data)
        resultText = f"[{toolName}] 调用成功\n{text}"
    else:
        resultText = f"[{toolName}] 调用失败: {error}"

    return {
        "content": [{"type": "text", "text": resultText}],
        "metadata": {
            "success": success,
            "tool": toolName,
            "timestamp": time.time(),
            "error": error if not success else "",
        },
    }
