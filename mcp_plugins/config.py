"""
MCP 插件 — 配置模块。

集中管理工具服务器的配置项：
  - S3 服务地址（默认 http://localhost:8001）
  - KG 服务地址（默认 http://localhost:8000）
  - MCP 服务器端口（默认 8002）
  - HTTP 超时（默认 30 秒）
  - 重试次数（默认 3）
"""

import os
from dataclasses import dataclass


@dataclass
class McpConfig:
    """MCP 插件配置。"""

    # S3 服务地址
    s3BaseUrl: str = os.environ.get("S3_BASE_URL", "http://localhost:8001")

    # KG 服务地址
    kgBaseUrl: str = os.environ.get("KG_BASE_URL", "http://localhost:8000")

    # MCP 工具服务器端口
    mcpServerPort: int = int(os.environ.get("MCP_SERVER_PORT", "8002"))

    # HTTP 请求超时（秒）
    httpTimeout: float = float(os.environ.get("MCP_HTTP_TIMEOUT", "30"))

    # 最大重试次数
    maxRetries: int = int(os.environ.get("MCP_MAX_RETRIES", "3"))

    # 报告存储目录
    reportStorageDir: str = os.environ.get(
        "MCP_REPORT_DIR",
        os.path.expanduser("~/.loopeng/reports"),
    )

    # 反馈存储目录
    feedbackStorageDir: str = os.path.expanduser("~/.loopeng/feedback")


# 全局配置实例
config = McpConfig()
