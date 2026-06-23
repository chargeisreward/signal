"""
Layer 5 反馈闭环 — feedback 包入口。

提供反馈数据库初始化、预测验证、反馈分发等核心能力。
"""

from feedback.db import (
    DEFAULT_FEEDBACK_DB_PATH,
    SCHEMA_SQL,
    dropAllFeedbackTables,
    getFeedbackDb,
    initFeedbackDb,
)

__all__ = [
    "DEFAULT_FEEDBACK_DB_PATH",
    "SCHEMA_SQL",
    "initFeedbackDb",
    "getFeedbackDb",
    "dropAllFeedbackTables",
]
