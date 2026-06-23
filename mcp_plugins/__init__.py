"""
MCP 插件包 — Loop Engineering 产业版工具集。

为 OpenClaw Agent 提供 10 个工具：
  - S3 工具（3 个）：querySignals / queryEvents / queryConflicts
  - KG 工具（4 个）：querySupplyChain / queryConstraints / queryPath / queryRegionIndustry
  - 报告工具（3 个）：generateReport / pushReport / recordFeedback

架构：
  OpenClaw Agent → TypeScript 插件 → HTTP → mcp_server.py → s3_tools/kg_tools/report_tools
                                                                  ↓
                                                          S3 REST API (8001)
                                                          KG REST API (8000)
"""

__version__ = "0.1.0"
