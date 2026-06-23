"""
Layer 3 推理 Loop — 子 Agent 模块包。

包含 5 个子 Agent：
  - SupplyDemandAgent        — 供需平衡推理（子 Agent A）
  - TechRoadmapAgent         — 技术路线推理（子 Agent B）
  - ImpactPropagationAgent   — 影响传导推理（子 Agent C，依赖 A+B）
  - CompanyMappingAgent      — 公司映射推理（子 Agent D）
  - ReportWriterAgent        — 报告撰写（子 Agent E）

所有子 Agent 继承 BaseReasoningAgent，统一接口。
"""

__version__ = "0.1.0"
