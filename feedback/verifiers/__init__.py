"""
Layer 5 预测验证器包 — verifiers 子包入口。

提供验证器抽象基类、注册表与数据类，供 T11.3-T11.5 的具体验证器继承实现。
"""

from feedback.verifiers.base import (
    BaseVerifier,
    VerifierRegistry,
    VerificationResult,
    getGlobalRegistry,
)

__all__ = [
    "BaseVerifier",
    "VerifierRegistry",
    "VerificationResult",
    "getGlobalRegistry",
]
