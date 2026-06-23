"""
KG Service — 静态边初始化模块。

创建静态产业结构边，覆盖：
  - LOCATED_IN: 公司/工厂 → 区域
  - SUPPLIES: 公司 → 产品
  - PRODUCES_AT: 公司 → 工厂
  - USES_TECH: 产品 → 技术
  - PART_OF: 产品 → 市场
  - COMPETES_WITH: 公司 ↔ 公司
  - SUPPLIED_BY: 产品 → 产品（含动态权重初始值）
  - SUBSTITUTE_OF: 产品 → 产品（国产替代）
  - DRIVES: 指标 → 指标（传导链，含动态权重初始值）

设计要点：
  - 静态边使用 MERGE，幂等可重复执行
  - 动态权重边初始 dynamicWeight = baseWeight
  - 区域/市场/指标节点在此一并初始化
"""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import structlog

from src.db.neo4j_client import neo4jClient

logger = structlog.get_logger(__name__)


# =============================================================================
# 区域节点
# =============================================================================
REGIONS: List[Dict] = [
    {"nodeId": "reg_us", "name": "美国", "code": "US", "role": "both", "notes": "AI 芯片设计+云服务龙头"},
    {"nodeId": "reg_cn", "name": "中国", "code": "CN", "role": "both", "notes": "国产替代加速，推理芯片崛起"},
    {"nodeId": "reg_tw", "name": "台湾", "code": "TW", "role": "supplier", "notes": "全球代工+封测中心"},
    {"nodeId": "reg_kr", "name": "韩国", "code": "KR", "role": "supplier", "notes": "存储芯片龙头"},
    {"nodeId": "reg_jp", "name": "日本", "code": "JP", "role": "supplier", "notes": "材料+设备龙头"},
    {"nodeId": "reg_eu", "name": "欧洲", "code": "EU", "role": "supplier", "notes": "ASML 光刻机垄断"},
]


# =============================================================================
# 市场节点
# =============================================================================
MARKETS: List[Dict] = [
    {"nodeId": "mkt_gpu", "name": "GPU 市场", "category": "AI Chips", "sizeCurrent": 100000000000, "growthYoY": 0.45, "status": "shortage", "severity": 0.85},
    {"nodeId": "mkt_hbm", "name": "HBM 市场", "category": "Memory", "sizeCurrent": 54600000000, "growthYoY": 0.58, "status": "shortage", "severity": 0.90},
    {"nodeId": "mkt_packaging", "name": "先进封装市场", "category": "Packaging", "sizeCurrent": 35000000000, "growthYoY": 0.32, "status": "shortage", "severity": 0.80},
    {"nodeId": "mkt_server", "name": "AI 服务器市场", "category": "Server", "sizeCurrent": 120000000000, "growthYoY": 0.40, "status": "shortage", "severity": 0.75},
    {"nodeId": "mkt_optical", "name": "光模块市场", "category": "Optical", "sizeCurrent": 18000000000, "growthYoY": 0.35, "status": "balance", "severity": 0.50},
    {"nodeId": "mkt_cloud_capex", "name": "云资本开支", "category": "Capex", "sizeCurrent": 250000000000, "growthYoY": 0.28, "status": "balance", "severity": 0.30},
    {"nodeId": "mkt_foundry", "name": "晶圆代工市场", "category": "Foundry", "sizeCurrent": 150000000000, "growthYoY": 0.20, "status": "balance", "severity": 0.40},
    {"nodeId": "mkt_token", "name": "Token 需求市场", "category": "AI Services", "sizeCurrent": 50000000000, "growthYoY": 2.50, "status": "shortage", "severity": 0.85},
]


# =============================================================================
# 指标节点
# =============================================================================
METRICS: List[Dict] = [
    {"nodeId": "met_hbm_capacity", "name": "HBM 产能", "category": "capacity", "unit": "wafers/month", "currentValue": 250000, "previousValue": 180000, "direction": "expansion"},
    {"nodeId": "met_hbm_demand", "name": "HBM 需求", "category": "demand", "unit": "wafers/month", "currentValue": 350000, "previousValue": 220000, "direction": "expansion"},
    {"nodeId": "met_gpu_supply", "name": "GPU 出货量", "category": "supply", "unit": "units", "currentValue": 6000000, "previousValue": 4000000, "direction": "expansion"},
    {"nodeId": "met_gpu_demand", "name": "GPU 需求", "category": "demand", "unit": "units", "currentValue": 8000000, "previousValue": 5000000, "direction": "expansion"},
    {"nodeId": "met_cloud_capex", "name": "云资本开支", "category": "capex", "unit": "USD", "currentValue": 250000000000, "previousValue": 195000000000, "direction": "expansion"},
    {"nodeId": "met_token_supply", "name": "Token 供给", "category": "supply", "unit": "tokens/day", "currentValue": 5000000000000, "previousValue": 2000000000000, "direction": "expansion"},
    {"nodeId": "met_token_demand", "name": "Token 需求", "category": "demand", "unit": "tokens/day", "currentValue": 8000000000000, "previousValue": 3000000000000, "direction": "expansion"},
    {"nodeId": "met_gpu_price", "name": "GPU 价格", "category": "pricing", "unit": "USD", "currentValue": 30000, "previousValue": 25000, "direction": "increase"},
    {"nodeId": "met_hbm_price", "name": "HBM 价格", "category": "pricing", "unit": "USD/GB", "currentValue": 28, "previousValue": 22, "direction": "increase"},
    {"nodeId": "met_inference_price", "name": "模型推理价格", "category": "pricing", "unit": "USD/1M tokens", "currentValue": 5.0, "previousValue": 8.0, "direction": "decrease"},
    {"nodeId": "met_cowos_capacity", "name": "CoWoS 产能", "category": "capacity", "unit": "wafers/month", "currentValue": 35000, "previousValue": 25000, "direction": "expansion"},
    {"nodeId": "met_cowos_demand", "name": "CoWoS 需求", "category": "demand", "unit": "wafers/month", "currentValue": 45000, "previousValue": 30000, "direction": "expansion"},
]


# =============================================================================
# 静态边定义
# =============================================================================
# LOCATED_IN: 公司 → 区域
LOCATED_IN_EDGES: List[Dict] = [
    {"fromNode": "co_nvidia", "toNode": "reg_us"},
    {"fromNode": "co_amd", "toNode": "reg_us"},
    {"fromNode": "co_broadcom", "toNode": "reg_us"},
    {"fromNode": "co_marvell", "toNode": "reg_us"},
    {"fromNode": "co_intel", "toNode": "reg_us"},
    {"fromNode": "co_micron", "toNode": "reg_us"},
    {"fromNode": "co_microsoft", "toNode": "reg_us"},
    {"fromNode": "co_amazon", "toNode": "reg_us"},
    {"fromNode": "co_google", "toNode": "reg_us"},
    {"fromNode": "co_meta", "toNode": "reg_us"},
    {"fromNode": "co_oracle", "toNode": "reg_us"},
    {"fromNode": "co_ibm", "toNode": "reg_us"},
    {"fromNode": "co_tsmc", "toNode": "reg_tw"},
    {"fromNode": "co_ase", "toNode": "reg_tw"},
    {"fromNode": "co_mtk", "toNode": "reg_tw"},
    {"fromNode": "co_spil", "toNode": "reg_tw"},
    {"fromNode": "co_skhynix", "toNode": "reg_kr"},
    {"fromNode": "co_samsung", "toNode": "reg_kr"},
    {"fromNode": "co_tel", "toNode": "reg_jp"},
    {"fromNode": "co_shinetsu", "toNode": "reg_jp"},
    {"fromNode": "co_jsr", "toNode": "reg_jp"},
    {"fromNode": "co_disco", "toNode": "reg_jp"},
    {"fromNode": "co_asml", "toNode": "reg_eu"},
    {"fromNode": "co_infineon", "toNode": "reg_eu"},
    {"fromNode": "co_st", "toNode": "reg_eu"},
    {"fromNode": "co_smic", "toNode": "reg_cn"},
    {"fromNode": "co_haiguang", "toNode": "reg_cn"},
    {"fromNode": "co_cambricon", "toNode": "reg_cn"},
    {"fromNode": "co_huawei", "toNode": "reg_cn"},
    {"fromNode": "co_foxconn", "toNode": "reg_cn"},
    {"fromNode": "co_inspur", "toNode": "reg_cn"},
    {"fromNode": "co_zhongji", "toNode": "reg_cn"},
    {"fromNode": "co_xinyi", "toNode": "reg_cn"},
    {"fromNode": "co_changdian", "toNode": "reg_cn"},
    {"fromNode": "co_tongfu", "toNode": "reg_cn"},
    {"fromNode": "co_cxmt", "toNode": "reg_cn"},
    {"fromNode": "co_ymtc", "toNode": "reg_cn"},
    {"fromNode": "co_hikvision", "toNode": "reg_cn"},
    {"fromNode": "co_unisoc", "toNode": "reg_cn"},
    {"fromNode": "co_naura", "toNode": "reg_cn"},
    {"fromNode": "co_amec", "toNode": "reg_cn"},
    {"fromNode": "co_zwsy", "toNode": "reg_cn"},
    {"fromNode": "co_yake", "toNode": "reg_cn"},
    {"fromNode": "co_anji", "toNode": "reg_cn"},
    {"fromNode": "co_byd", "toNode": "reg_cn"},
    {"fromNode": "co_smee", "toNode": "reg_cn"},
    {"fromNode": "co_huatian", "toNode": "reg_cn"},
    {"fromNode": "co_kinglai", "toNode": "reg_cn"},
    {"fromNode": "co_jingce", "toNode": "reg_cn"},
]


# SUPPLIES: 公司 → 产品（核心供应关系）
SUPPLIES_EDGES: List[Dict] = [
    # NVIDIA
    {"fromNode": "co_nvidia", "toNode": "prod_h100", "baseWeight": 1.0},
    {"fromNode": "co_nvidia", "toNode": "prod_h200", "baseWeight": 1.0},
    {"fromNode": "co_nvidia", "toNode": "prod_b100", "baseWeight": 1.0},
    {"fromNode": "co_nvidia", "toNode": "prod_b200", "baseWeight": 1.0},
    {"fromNode": "co_nvidia", "toNode": "prod_gb200", "baseWeight": 1.0},
    {"fromNode": "co_nvidia", "toNode": "prod_gb300", "baseWeight": 0.5},
    {"fromNode": "co_nvidia", "toNode": "prod_rubin", "baseWeight": 0.2},
    {"fromNode": "co_nvidia", "toNode": "prod_a100", "baseWeight": 1.0},
    {"fromNode": "co_nvidia", "toNode": "prod_l40s", "baseWeight": 1.0},
    {"fromNode": "co_nvidia", "toNode": "prod_l4", "baseWeight": 1.0},
    {"fromNode": "co_nvidia", "toNode": "prod_grace", "baseWeight": 1.0},
    {"fromNode": "co_nvidia", "toNode": "prod_bluefield", "baseWeight": 1.0},
    {"fromNode": "co_nvidia", "toNode": "prod_spectrum_x", "baseWeight": 1.0},
    {"fromNode": "co_nvidia", "toNode": "prod_dgx_h100", "baseWeight": 1.0},
    {"fromNode": "co_nvidia", "toNode": "prod_dgx_h200", "baseWeight": 1.0},
    {"fromNode": "co_nvidia", "toNode": "prod_hgx_h100", "baseWeight": 1.0},
    {"fromNode": "co_nvidia", "toNode": "prod_hgx_h200", "baseWeight": 1.0},
    {"fromNode": "co_nvidia", "toNode": "prod_hgx_b200", "baseWeight": 0.5},

    # AMD
    {"fromNode": "co_amd", "toNode": "prod_mi300x", "baseWeight": 1.0},
    {"fromNode": "co_amd", "toNode": "prod_mi300a", "baseWeight": 1.0},
    {"fromNode": "co_amd", "toNode": "prod_mi325x", "baseWeight": 1.0},
    {"fromNode": "co_amd", "toNode": "prod_mi350", "baseWeight": 0.5},
    {"fromNode": "co_amd", "toNode": "prod_mi400", "baseWeight": 0.2},
    {"fromNode": "co_amd", "toNode": "prod_epyc", "baseWeight": 1.0},

    # 国产 AI 芯片
    {"fromNode": "co_huawei", "toNode": "prod_ascend_910b", "baseWeight": 1.0},
    {"fromNode": "co_huawei", "toNode": "prod_ascend_910c", "baseWeight": 1.0},
    {"fromNode": "co_huawei", "toNode": "prod_ascend_920", "baseWeight": 0.3},
    {"fromNode": "co_cambricon", "toNode": "prod_ml370", "baseWeight": 1.0},
    {"fromNode": "co_cambricon", "toNode": "prod_ml590", "baseWeight": 1.0},
    {"fromNode": "co_cambricon", "toNode": "prod_ml590m", "baseWeight": 1.0},
    {"fromNode": "co_haiguang", "toNode": "prod_dcu_z100", "baseWeight": 1.0},
    {"fromNode": "co_haiguang", "toNode": "prod_dcu_z100l", "baseWeight": 1.0},
    {"fromNode": "co_haiguang", "toNode": "prod_hygon_cpu", "baseWeight": 1.0},

    # Google/Meta
    {"fromNode": "co_google", "toNode": "prod_tpu_v5e", "baseWeight": 1.0},
    {"fromNode": "co_google", "toNode": "prod_tpu_v5p", "baseWeight": 1.0},
    {"fromNode": "co_google", "toNode": "prod_tpu_v6", "baseWeight": 1.0},
    {"fromNode": "co_google", "toNode": "prod_axion", "baseWeight": 1.0},
    {"fromNode": "co_meta", "toNode": "prod_mtia_v1", "baseWeight": 1.0},

    # HBM
    {"fromNode": "co_skhynix", "toNode": "prod_hbm2e", "baseWeight": 1.0},
    {"fromNode": "co_skhynix", "toNode": "prod_hbm3", "baseWeight": 1.0},
    {"fromNode": "co_skhynix", "toNode": "prod_hbm3e", "baseWeight": 1.0},
    {"fromNode": "co_skhynix", "toNode": "prod_hbm4", "baseWeight": 0.5},
    {"fromNode": "co_micron", "toNode": "prod_hbm3e_micron", "baseWeight": 1.0},
    {"fromNode": "co_samsung", "toNode": "prod_hbm3e_samsung", "baseWeight": 1.0},
    {"fromNode": "co_samsung", "toNode": "prod_hbm4_samsung", "baseWeight": 0.5},
    {"fromNode": "co_cxmt", "toNode": "prod_hbm_cxmt", "baseWeight": 0.3},

    # 封装
    {"fromNode": "co_tsmc", "toNode": "prod_cowos_s", "baseWeight": 1.0},
    {"fromNode": "co_tsmc", "toNode": "prod_cowos_r", "baseWeight": 1.0},
    {"fromNode": "co_tsmc", "toNode": "prod_cowos_l", "baseWeight": 1.0},
    {"fromNode": "co_tsmc", "toNode": "prod_cowos", "baseWeight": 1.0},
    {"fromNode": "co_tsmc", "toNode": "prod_info", "baseWeight": 1.0},
    {"fromNode": "co_tsmc", "toNode": "prod_soic", "baseWeight": 1.0},
    {"fromNode": "co_changdian", "toNode": "prod_xdfoi", "baseWeight": 1.0},
    {"fromNode": "co_tongfu", "toNode": "prod_2_5d_tongfu", "baseWeight": 1.0},
    {"fromNode": "co_ase", "toNode": "prod_ase_vipack", "baseWeight": 1.0},
    {"fromNode": "co_intel", "toNode": "prod_foveros", "baseWeight": 1.0},

    # 服务器
    {"fromNode": "co_foxconn", "toNode": "prod_foxconn_ai_server", "baseWeight": 1.0},
    {"fromNode": "co_inspur", "toNode": "prod_inspur_ai_server", "baseWeight": 1.0},

    # 光模块
    {"fromNode": "co_zhongji", "toNode": "prod_400g_fr", "baseWeight": 1.0},
    {"fromNode": "co_zhongji", "toNode": "prod_400g_sr", "baseWeight": 1.0},
    {"fromNode": "co_zhongji", "toNode": "prod_800g_dr", "baseWeight": 1.0},
    {"fromNode": "co_zhongji", "toNode": "prod_800g_fr", "baseWeight": 1.0},
    {"fromNode": "co_zhongji", "toNode": "prod_800g_sr", "baseWeight": 1.0},
    {"fromNode": "co_zhongji", "toNode": "prod_1_6t_dr", "baseWeight": 0.5},
    {"fromNode": "co_zhongji", "toNode": "prod_1_6t_fr", "baseWeight": 0.5},
    {"fromNode": "co_xinyi", "toNode": "prod_800g_xinyi", "baseWeight": 1.0},
    {"fromNode": "co_xinyi", "toNode": "prod_1_6t_xinyi", "baseWeight": 0.5},

    # 晶圆
    {"fromNode": "co_tsmc", "toNode": "prod_wafer_3nm", "baseWeight": 1.0},
    {"fromNode": "co_tsmc", "toNode": "prod_wafer_2nm", "baseWeight": 0.5},
    {"fromNode": "co_tsmc", "toNode": "prod_wafer_a14", "baseWeight": 0.1},
    {"fromNode": "co_tsmc", "toNode": "prod_wafer_5nm", "baseWeight": 1.0},
    {"fromNode": "co_tsmc", "toNode": "prod_wafer_7nm", "baseWeight": 1.0},
    {"fromNode": "co_smic", "toNode": "prod_smic_14nm", "baseWeight": 1.0},
    {"fromNode": "co_smic", "toNode": "prod_smic_28nm", "baseWeight": 1.0},
    {"fromNode": "co_ymtc", "toNode": "prod_ymtc_3d_nand", "baseWeight": 1.0},
]


# USES_TECH: 产品 → 技术
USES_TECH_EDGES: List[Dict] = [
    # GPU 使用 HBM
    {"fromNode": "prod_h100", "toNode": "tech_hbm3", "baseWeight": 1.0},
    {"fromNode": "prod_h200", "toNode": "tech_hbm3e", "baseWeight": 1.0},
    {"fromNode": "prod_b100", "toNode": "tech_hbm3e", "baseWeight": 1.0},
    {"fromNode": "prod_b200", "toNode": "tech_hbm3e", "baseWeight": 1.0},
    {"fromNode": "prod_gb200", "toNode": "tech_hbm3e", "baseWeight": 1.0},
    {"fromNode": "prod_gb300", "toNode": "tech_hbm3e", "baseWeight": 0.5},
    {"fromNode": "prod_rubin", "toNode": "tech_hbm4", "baseWeight": 0.2},
    {"fromNode": "prod_a100", "toNode": "tech_hbm2e", "baseWeight": 1.0},
    {"fromNode": "prod_mi300x", "toNode": "tech_hbm3", "baseWeight": 1.0},
    {"fromNode": "prod_mi300a", "toNode": "tech_hbm3", "baseWeight": 1.0},
    {"fromNode": "prod_mi325x", "toNode": "tech_hbm3e", "baseWeight": 1.0},
    {"fromNode": "prod_ascend_910b", "toNode": "tech_hbm2e", "baseWeight": 1.0},
    {"fromNode": "prod_ascend_910c", "toNode": "tech_hbm2e", "baseWeight": 1.0},
    {"fromNode": "prod_ml370", "toNode": "tech_hbm2", "baseWeight": 1.0},
    {"fromNode": "prod_ml590", "toNode": "tech_hbm2", "baseWeight": 1.0},
    {"fromNode": "prod_ml590m", "toNode": "tech_hbm2e", "baseWeight": 1.0},
    {"fromNode": "prod_dcu_z100", "toNode": "tech_hbm2", "baseWeight": 1.0},
    {"fromNode": "prod_dcu_z100l", "toNode": "tech_hbm2e", "baseWeight": 1.0},
    {"fromNode": "prod_tpu_v5p", "toNode": "tech_hbm3", "baseWeight": 1.0},
    {"fromNode": "prod_tpu_v6", "toNode": "tech_hbm3e", "baseWeight": 1.0},

    # GPU 使用制程
    {"fromNode": "prod_h100", "toNode": "tech_5nm", "baseWeight": 1.0},
    {"fromNode": "prod_h200", "toNode": "tech_5nm", "baseWeight": 1.0},
    {"fromNode": "prod_b100", "toNode": "tech_5nm", "baseWeight": 1.0},
    {"fromNode": "prod_b200", "toNode": "tech_5nm", "baseWeight": 1.0},
    {"fromNode": "prod_gb300", "toNode": "tech_3nm", "baseWeight": 0.5},
    {"fromNode": "prod_rubin", "toNode": "tech_3nm", "baseWeight": 0.2},
    {"fromNode": "prod_a100", "toNode": "tech_7nm", "baseWeight": 1.0},
    {"fromNode": "prod_mi300x", "toNode": "tech_5nm", "baseWeight": 1.0},
    {"fromNode": "prod_ascend_910b", "toNode": "tech_7nm", "baseWeight": 1.0},
    {"fromNode": "prod_ascend_910c", "toNode": "tech_7nm", "baseWeight": 1.0},

    # GPU 使用封装
    {"fromNode": "prod_h100", "toNode": "tech_cowos_s", "baseWeight": 1.0},
    {"fromNode": "prod_h200", "toNode": "tech_cowos_s", "baseWeight": 1.0},
    {"fromNode": "prod_b100", "toNode": "tech_cowos_l", "baseWeight": 1.0},
    {"fromNode": "prod_b200", "toNode": "tech_cowos_l", "baseWeight": 1.0},
    {"fromNode": "prod_gb200", "toNode": "tech_cowos_l", "baseWeight": 1.0},
    {"fromNode": "prod_gb200", "toNode": "tech_soic", "baseWeight": 1.0},
    {"fromNode": "prod_mi300x", "toNode": "tech_cowos_s", "baseWeight": 1.0},

    # 光模块使用互连技术
    {"fromNode": "prod_400g_fr", "toNode": "tech_eth_400g", "baseWeight": 1.0},
    {"fromNode": "prod_800g_dr", "toNode": "tech_eth_800g", "baseWeight": 1.0},
    {"fromNode": "prod_800g_fr", "toNode": "tech_eth_800g", "baseWeight": 1.0},
    {"fromNode": "prod_800g_sr", "toNode": "tech_eth_800g", "baseWeight": 1.0},
    {"fromNode": "prod_1_6t_dr", "toNode": "tech_eth_1_6t", "baseWeight": 0.5},
    {"fromNode": "prod_1_6t_fr", "toNode": "tech_eth_1_6t", "baseWeight": 0.5},
    {"fromNode": "prod_cpo", "toNode": "tech_cpo", "baseWeight": 0.3},
]


# SUPPLIED_BY: 产品 → 产品（动态权重，含初始约束值）
SUPPLIED_BY_EDGES: List[Dict] = [
    # HBM → GPU（关键约束链）
    {"fromNode": "prod_hbm3", "toNode": "prod_h100", "baseWeight": 0.95, "constraint": 0.95, "direction": "constraint"},
    {"fromNode": "prod_hbm3e", "toNode": "prod_h200", "baseWeight": 0.95, "constraint": 0.95, "direction": "constraint"},
    {"fromNode": "prod_hbm3e", "toNode": "prod_b100", "baseWeight": 0.95, "constraint": 0.95, "direction": "constraint"},
    {"fromNode": "prod_hbm3e", "toNode": "prod_b200", "baseWeight": 0.95, "constraint": 0.95, "direction": "constraint"},
    {"fromNode": "prod_hbm3e", "toNode": "prod_gb200", "baseWeight": 0.95, "constraint": 0.95, "direction": "constraint"},
    {"fromNode": "prod_hbm3e", "toNode": "prod_gb300", "baseWeight": 0.95, "constraint": 0.95, "direction": "constraint"},
    {"fromNode": "prod_hbm4", "toNode": "prod_rubin", "baseWeight": 0.95, "constraint": 0.95, "direction": "constraint"},
    {"fromNode": "prod_hbm2e", "toNode": "prod_a100", "baseWeight": 0.90, "constraint": 0.90, "direction": "constraint"},
    {"fromNode": "prod_hbm3", "toNode": "prod_mi300x", "baseWeight": 0.95, "constraint": 0.95, "direction": "constraint"},
    {"fromNode": "prod_hbm3e", "toNode": "prod_mi325x", "baseWeight": 0.95, "constraint": 0.95, "direction": "constraint"},
    {"fromNode": "prod_hbm2e", "toNode": "prod_ascend_910b", "baseWeight": 0.85, "constraint": 0.85, "direction": "constraint"},
    {"fromNode": "prod_hbm2e", "toNode": "prod_ascend_910c", "baseWeight": 0.85, "constraint": 0.85, "direction": "constraint"},

    # CoWoS → GPU（关键约束链）
    {"fromNode": "prod_cowos_s", "toNode": "prod_h100", "baseWeight": 0.90, "constraint": 0.90, "direction": "constraint"},
    {"fromNode": "prod_cowos_s", "toNode": "prod_h200", "baseWeight": 0.90, "constraint": 0.90, "direction": "constraint"},
    {"fromNode": "prod_cowos_l", "toNode": "prod_b100", "baseWeight": 0.90, "constraint": 0.90, "direction": "constraint"},
    {"fromNode": "prod_cowos_l", "toNode": "prod_b200", "baseWeight": 0.90, "constraint": 0.90, "direction": "constraint"},
    {"fromNode": "prod_cowos_l", "toNode": "prod_gb200", "baseWeight": 0.95, "constraint": 0.95, "direction": "constraint"},
    {"fromNode": "prod_cowos_s", "toNode": "prod_mi300x", "baseWeight": 0.85, "constraint": 0.85, "direction": "constraint"},

    # 晶圆 → GPU
    {"fromNode": "prod_wafer_5nm", "toNode": "prod_h100", "baseWeight": 0.80, "constraint": 0.80, "direction": "constraint"},
    {"fromNode": "prod_wafer_5nm", "toNode": "prod_h200", "baseWeight": 0.80, "constraint": 0.80, "direction": "constraint"},
    {"fromNode": "prod_wafer_5nm", "toNode": "prod_b100", "baseWeight": 0.80, "constraint": 0.80, "direction": "constraint"},
    {"fromNode": "prod_wafer_5nm", "toNode": "prod_b200", "baseWeight": 0.80, "constraint": 0.80, "direction": "constraint"},
    {"fromNode": "prod_wafer_3nm", "toNode": "prod_gb300", "baseWeight": 0.75, "constraint": 0.75, "direction": "constraint"},
    {"fromNode": "prod_wafer_7nm", "toNode": "prod_a100", "baseWeight": 0.75, "constraint": 0.75, "direction": "constraint"},
    {"fromNode": "prod_wafer_7nm", "toNode": "prod_ascend_910b", "baseWeight": 0.70, "constraint": 0.70, "direction": "constraint"},
    {"fromNode": "prod_wafer_7nm", "toNode": "prod_ascend_910c", "baseWeight": 0.70, "constraint": 0.70, "direction": "constraint"},

    # GPU → AI 服务器
    {"fromNode": "prod_h100", "toNode": "prod_dgx_h100", "baseWeight": 0.85, "constraint": 0.85, "direction": "constraint"},
    {"fromNode": "prod_h100", "toNode": "prod_hgx_h100", "baseWeight": 0.85, "constraint": 0.85, "direction": "constraint"},
    {"fromNode": "prod_h200", "toNode": "prod_dgx_h200", "baseWeight": 0.85, "constraint": 0.85, "direction": "constraint"},
    {"fromNode": "prod_h200", "toNode": "prod_hgx_h200", "baseWeight": 0.85, "constraint": 0.85, "direction": "constraint"},
    {"fromNode": "prod_b200", "toNode": "prod_hgx_b200", "baseWeight": 0.85, "constraint": 0.85, "direction": "constraint"},

    # 光模块 → 服务器
    {"fromNode": "prod_800g_dr", "toNode": "prod_dgx_h100", "baseWeight": 0.60, "constraint": 0.60, "direction": "constraint"},
    {"fromNode": "prod_800g_fr", "toNode": "prod_hgx_h100", "baseWeight": 0.60, "constraint": 0.60, "direction": "constraint"},
]


# DRIVES: 指标 → 指标（传导链，动态权重）
DRIVES_EDGES: List[Dict] = [
    # 产能 → 供给
    {"fromNode": "met_hbm_capacity", "toNode": "met_hbm_demand", "baseWeight": 0.95, "direction": "constraint"},
    {"fromNode": "met_cowos_capacity", "toNode": "met_cowos_demand", "baseWeight": 0.90, "direction": "constraint"},

    # HBM → GPU 供给
    {"fromNode": "met_hbm_capacity", "toNode": "met_gpu_supply", "baseWeight": 0.95, "direction": "constraint"},

    # GPU 供给 → GPU 需求
    {"fromNode": "met_gpu_supply", "toNode": "met_gpu_demand", "baseWeight": 0.90, "direction": "constraint"},

    # GPU → 云资本开支
    {"fromNode": "met_gpu_supply", "toNode": "met_cloud_capex", "baseWeight": 0.85, "direction": "positive"},

    # 云资本开支 → Token 供给
    {"fromNode": "met_cloud_capex", "toNode": "met_token_supply", "baseWeight": 0.80, "direction": "positive"},

    # Token 供给 → Token 需求
    {"fromNode": "met_token_supply", "toNode": "met_token_demand", "baseWeight": 0.75, "direction": "constraint"},

    # Token 需求 → 推理价格
    {"fromNode": "met_token_demand", "toNode": "met_inference_price", "baseWeight": 0.80, "direction": "positive"},

    # GPU 供需 → GPU 价格
    {"fromNode": "met_gpu_supply", "toNode": "met_gpu_price", "baseWeight": 0.70, "direction": "negative"},
    {"fromNode": "met_gpu_demand", "toNode": "met_gpu_price", "baseWeight": 0.75, "direction": "positive"},

    # HBM 供需 → HBM 价格
    {"fromNode": "met_hbm_capacity", "toNode": "met_hbm_price", "baseWeight": 0.70, "direction": "negative"},
    {"fromNode": "met_hbm_demand", "toNode": "met_hbm_price", "baseWeight": 0.75, "direction": "positive"},
]


# COMPETES_WITH: 公司 ↔ 公司
COMPETES_WITH_EDGES: List[Dict] = [
    {"fromNode": "co_nvidia", "toNode": "co_amd", "baseWeight": 0.90},
    {"fromNode": "co_nvidia", "toNode": "co_huawei", "baseWeight": 0.60},
    {"fromNode": "co_nvidia", "toNode": "co_cambricon", "baseWeight": 0.40},
    {"fromNode": "co_nvidia", "toNode": "co_haiguang", "baseWeight": 0.40},
    {"fromNode": "co_nvidia", "toNode": "co_google", "baseWeight": 0.70},
    {"fromNode": "co_amd", "toNode": "co_intel", "baseWeight": 0.85},
    {"fromNode": "co_tsmc", "toNode": "co_samsung", "baseWeight": 0.80},
    {"fromNode": "co_tsmc", "toNode": "co_intel", "baseWeight": 0.60},
    {"fromNode": "co_tsmc", "toNode": "co_smic", "baseWeight": 0.40},
    {"fromNode": "co_skhynix", "toNode": "co_samsung", "baseWeight": 0.85},
    {"fromNode": "co_skhynix", "toNode": "co_micron", "baseWeight": 0.75},
    {"fromNode": "co_samsung", "toNode": "co_micron", "baseWeight": 0.70},
    {"fromNode": "co_zhongji", "toNode": "co_xinyi", "baseWeight": 0.80},
    {"fromNode": "co_changdian", "toNode": "co_tongfu", "baseWeight": 0.70},
    {"fromNode": "co_changdian", "toNode": "co_ase", "baseWeight": 0.65},
    {"fromNode": "co_microsoft", "toNode": "co_amazon", "baseWeight": 0.90},
    {"fromNode": "co_microsoft", "toNode": "co_google", "baseWeight": 0.85},
    {"fromNode": "co_amazon", "toNode": "co_google", "baseWeight": 0.85},
    {"fromNode": "co_microsoft", "toNode": "co_meta", "baseWeight": 0.70},
    {"fromNode": "co_naura", "toNode": "co_amec", "baseWeight": 0.60},
]


# SUBSTITUTE_OF: 产品 → 产品（国产替代）
SUBSTITUTE_OF_EDGES: List[Dict] = [
    {"fromNode": "prod_ascend_910c", "toNode": "prod_h100", "baseWeight": 0.40, "substitutionProgress": 0.35, "performanceGap": 0.40, "ecosystemMaturity": 0.30, "policySupport": 0.90, "estimatedTimeToParity": "2028", "constraints": ["制程差距", "EDA 工具", "生态"]},
    {"fromNode": "prod_ascend_910c", "toNode": "prod_h200", "baseWeight": 0.35, "substitutionProgress": 0.25, "performanceGap": 0.50, "ecosystemMaturity": 0.25, "policySupport": 0.90, "estimatedTimeToParity": "2029", "constraints": ["制程差距", "HBM 差距"]},
    {"fromNode": "prod_ml590m", "toNode": "prod_h100", "baseWeight": 0.30, "substitutionProgress": 0.20, "performanceGap": 0.55, "ecosystemMaturity": 0.20, "policySupport": 0.85, "estimatedTimeToParity": "2029", "constraints": ["制程", "软件生态"]},
    {"fromNode": "prod_dcu_z100l", "toNode": "prod_h100", "baseWeight": 0.30, "substitutionProgress": 0.25, "performanceGap": 0.50, "ecosystemMaturity": 0.30, "policySupport": 0.85, "estimatedTimeToParity": "2028", "constraints": ["制程", "CUDA 兼容"]},
    {"fromNode": "prod_hbm_cxmt", "toNode": "prod_hbm3", "baseWeight": 0.30, "substitutionProgress": 0.15, "performanceGap": 0.60, "ecosystemMaturity": 0.15, "policySupport": 0.90, "estimatedTimeToParity": "2028", "constraints": ["良率", "产能"]},
    {"fromNode": "prod_xdfoi", "toNode": "prod_cowos_s", "baseWeight": 0.40, "substitutionProgress": 0.30, "performanceGap": 0.40, "ecosystemMaturity": 0.35, "policySupport": 0.90, "estimatedTimeToParity": "2027", "constraints": ["良率", "客户验证"]},
    {"fromNode": "prod_2_5d_tongfu", "toNode": "prod_cowos_l", "baseWeight": 0.35, "substitutionProgress": 0.20, "performanceGap": 0.50, "ecosystemMaturity": 0.25, "policySupport": 0.85, "estimatedTimeToParity": "2028", "constraints": ["良率", "客户"]},
    {"fromNode": "prod_800g_xinyi", "toNode": "prod_800g_fr", "baseWeight": 0.60, "substitutionProgress": 0.55, "performanceGap": 0.20, "ecosystemMaturity": 0.60, "policySupport": 0.50, "estimatedTimeToParity": "2025", "constraints": []},
    {"fromNode": "prod_1_6t_xinyi", "toNode": "prod_1_6t_fr", "baseWeight": 0.50, "substitutionProgress": 0.40, "performanceGap": 0.30, "ecosystemMaturity": 0.45, "policySupport": 0.50, "estimatedTimeToParity": "2026", "constraints": ["良率"]},
    {"fromNode": "prod_smic_14nm", "toNode": "prod_wafer_5nm", "baseWeight": 0.20, "substitutionProgress": 0.10, "performanceGap": 0.80, "ecosystemMaturity": 0.10, "policySupport": 0.95, "estimatedTimeToParity": "2030+", "constraints": ["EUV", "设备", "良率"]},
]


# PART_OF: 产品 → 市场
PART_OF_EDGES: List[Dict] = [
    {"fromNode": "prod_h100", "toNode": "mkt_gpu", "baseWeight": 1.0},
    {"fromNode": "prod_h200", "toNode": "mkt_gpu", "baseWeight": 1.0},
    {"fromNode": "prod_b100", "toNode": "mkt_gpu", "baseWeight": 1.0},
    {"fromNode": "prod_b200", "toNode": "mkt_gpu", "baseWeight": 1.0},
    {"fromNode": "prod_gb200", "toNode": "mkt_gpu", "baseWeight": 1.0},
    {"fromNode": "prod_a100", "toNode": "mkt_gpu", "baseWeight": 1.0},
    {"fromNode": "prod_mi300x", "toNode": "mkt_gpu", "baseWeight": 1.0},
    {"fromNode": "prod_ascend_910b", "toNode": "mkt_gpu", "baseWeight": 1.0},
    {"fromNode": "prod_ascend_910c", "toNode": "mkt_gpu", "baseWeight": 1.0},
    {"fromNode": "prod_ml590", "toNode": "mkt_gpu", "baseWeight": 1.0},
    {"fromNode": "prod_dcu_z100", "toNode": "mkt_gpu", "baseWeight": 1.0},
    {"fromNode": "prod_tpu_v5p", "toNode": "mkt_gpu", "baseWeight": 1.0},
    {"fromNode": "prod_hbm3", "toNode": "mkt_hbm", "baseWeight": 1.0},
    {"fromNode": "prod_hbm3e", "toNode": "mkt_hbm", "baseWeight": 1.0},
    {"fromNode": "prod_hbm4", "toNode": "mkt_hbm", "baseWeight": 0.5},
    {"fromNode": "prod_cowos_s", "toNode": "mkt_packaging", "baseWeight": 1.0},
    {"fromNode": "prod_cowos_l", "toNode": "mkt_packaging", "baseWeight": 1.0},
    {"fromNode": "prod_xdfoi", "toNode": "mkt_packaging", "baseWeight": 1.0},
    {"fromNode": "prod_dgx_h100", "toNode": "mkt_server", "baseWeight": 1.0},
    {"fromNode": "prod_hgx_h100", "toNode": "mkt_server", "baseWeight": 1.0},
    {"fromNode": "prod_foxconn_ai_server", "toNode": "mkt_server", "baseWeight": 1.0},
    {"fromNode": "prod_inspur_ai_server", "toNode": "mkt_server", "baseWeight": 1.0},
    {"fromNode": "prod_800g_dr", "toNode": "mkt_optical", "baseWeight": 1.0},
    {"fromNode": "prod_800g_fr", "toNode": "mkt_optical", "baseWeight": 1.0},
    {"fromNode": "prod_800g_xinyi", "toNode": "mkt_optical", "baseWeight": 1.0},
    {"fromNode": "prod_wafer_3nm", "toNode": "mkt_foundry", "baseWeight": 1.0},
    {"fromNode": "prod_wafer_5nm", "toNode": "mkt_foundry", "baseWeight": 1.0},
    {"fromNode": "prod_wafer_7nm", "toNode": "mkt_foundry", "baseWeight": 1.0},
]


# =============================================================================
# 初始化函数
# =============================================================================
async def initRegions() -> int:
    """初始化区域节点。"""
    cypher = (
        "MERGE (n:Region {nodeId: $nodeId}) "
        "SET n += $props "
        "RETURN n.nodeId AS nodeId"
    )
    paramsList = []
    for r in REGIONS:
        paramsList.append({"nodeId": r["nodeId"], "props": r})
    return await neo4jClient.runMany(cypher, paramsList)


async def initMarkets() -> int:
    """初始化市场节点。"""
    cypher = (
        "MERGE (n:Market {nodeId: $nodeId}) "
        "SET n += $props, n.updatedAt = COALESCE(n.updatedAt, datetime()) "
        "RETURN n.nodeId AS nodeId"
    )
    now = datetime.now(timezone.utc).isoformat()
    paramsList = []
    for m in MARKETS:
        props = {**m, "updatedAt": now}
        paramsList.append({"nodeId": m["nodeId"], "props": props})
    return await neo4jClient.runMany(cypher, paramsList)


async def initMetrics() -> int:
    """初始化指标节点。"""
    cypher = (
        "MERGE (n:Metric {nodeId: $nodeId}) "
        "SET n += $props, n.lastUpdated = COALESCE(n.lastUpdated, datetime()) "
        "RETURN n.nodeId AS nodeId"
    )
    now = datetime.now(timezone.utc).isoformat()
    paramsList = []
    for m in METRICS:
        props = {**m, "lastUpdated": now}
        paramsList.append({"nodeId": m["nodeId"], "props": props})
    return await neo4jClient.runMany(cypher, paramsList)


async def initStaticEdges(
    *,
    batchSize: int = 50,
) -> Dict[str, int]:
    """
    初始化所有静态边。

    Returns:
        Dict[str, int]: 各类边的初始化数量
    """
    now = datetime.now(timezone.utc).isoformat()
    counts: Dict[str, int] = {}

    # LOCATED_IN
    counts["LOCATED_IN"] = await _initEdges(
        "LOCATED_IN", "Company", "Region", LOCATED_IN_EDGES, now, batchSize
    )

    # SUPPLIES
    counts["SUPPLIES"] = await _initEdges(
        "SUPPLIES", "Company", "Product", SUPPLIES_EDGES, now, batchSize
    )

    # USES_TECH
    counts["USES_TECH"] = await _initEdges(
        "USES_TECH", "Product", "Technology", USES_TECH_EDGES, now, batchSize
    )

    # SUPPLIED_BY（动态权重，初始 dynamicWeight = baseWeight）
    counts["SUPPLIED_BY"] = await _initDynamicEdges(
        "SUPPLIED_BY", "Product", "Product", SUPPLIED_BY_EDGES, now, batchSize
    )

    # DRIVES（动态权重）
    counts["DRIVES"] = await _initDynamicEdges(
        "DRIVES", "Metric", "Metric", DRIVES_EDGES, now, batchSize
    )

    # COMPETES_WITH
    counts["COMPETES_WITH"] = await _initEdges(
        "COMPETES_WITH", "Company", "Company", COMPETES_WITH_EDGES, now, batchSize
    )

    # SUBSTITUTE_OF（混合权重）
    counts["SUBSTITUTE_OF"] = await _initDynamicEdges(
        "SUBSTITUTE_OF", "Product", "Product", SUBSTITUTE_OF_EDGES, now, batchSize
    )

    # PART_OF
    counts["PART_OF"] = await _initEdges(
        "PART_OF", "Product", "Market", PART_OF_EDGES, now, batchSize
    )

    logger.info("staticEdgesInitDone", counts=counts)
    return counts


async def _initEdges(
    edgeType: str,
    fromLabel: str,
    toLabel: str,
    edges: List[Dict],
    nowIso: str,
    batchSize: int,
) -> int:
    """
    初始化静态边（不含动态权重）。

    Args:
        edgeType: 边类型
        fromLabel: 起点标签
        toLabel: 终点标签
        edges: 边数据列表
        nowIso: 当前时间 ISO 字符串
        batchSize: 批量大小

    Returns:
        int: 成功写入的边数量
    """
    cypher = (
        f"MATCH (a:{fromLabel} {{nodeId: $fromNode}}) "
        f"MATCH (b:{toLabel} {{nodeId: $toNode}}) "
        f"MERGE (a)-[r:{edgeType}]->(b) "
        f"SET r += $props, r.updatedAt = COALESCE(r.updatedAt, datetime()) "
        f"RETURN r"
    )

    successCount = 0
    for i in range(0, len(edges), batchSize):
        batch = edges[i : i + batchSize]
        paramsList = []
        for e in batch:
            props = {k: v for k, v in e.items() if k not in ("fromNode", "toNode") and v is not None}
            props["updatedAt"] = nowIso
            paramsList.append({
                "fromNode": e["fromNode"],
                "toNode": e["toNode"],
                "props": props,
            })

        try:
            affected = await neo4jClient.runMany(cypher, paramsList)
            successCount += affected
        except Exception as exc:
            logger.error("staticEdgesBatchFailed", edgeType=edgeType, batchIndex=i // batchSize, error=str(exc))

    logger.info("staticEdgesInit", edgeType=edgeType, count=successCount)
    return successCount


async def _initDynamicEdges(
    edgeType: str,
    fromLabel: str,
    toLabel: str,
    edges: List[Dict],
    nowIso: str,
    batchSize: int,
) -> int:
    """
    初始化动态权重边（含 dynamicWeight 初始值 = baseWeight）。

    Args:
        edgeType: 边类型
        fromLabel: 起点标签
        toLabel: 终点标签
        edges: 边数据列表
        nowIso: 当前时间 ISO 字符串
        batchSize: 批量大小

    Returns:
        int: 成功写入的边数量
    """
    cypher = (
        f"MATCH (a:{fromLabel} {{nodeId: $fromNode}}) "
        f"MATCH (b:{toLabel} {{nodeId: $toNode}}) "
        f"MERGE (a)-[r:{edgeType}]->(b) "
        f"SET r += $props, "
        f"    r.dynamicWeight = COALESCE(r.dynamicWeight, r.baseWeight), "
        f"    r.signalBoost = COALESCE(r.signalBoost, 0.0), "
        f"    r.conflictDiscount = COALESCE(r.conflictDiscount, 0.0), "
        f"    r.updatedAt = COALESCE(r.updatedAt, datetime()), "
        f"    r.createdAt = COALESCE(r.createdAt, datetime()) "
        f"RETURN r"
    )

    successCount = 0
    for i in range(0, len(edges), batchSize):
        batch = edges[i : i + batchSize]
        paramsList = []
        for e in batch:
            props = {k: v for k, v in e.items() if k not in ("fromNode", "toNode") and v is not None}
            props["updatedAt"] = nowIso
            props["createdAt"] = nowIso
            paramsList.append({
                "fromNode": e["fromNode"],
                "toNode": e["toNode"],
                "props": props,
            })

        try:
            affected = await neo4jClient.runMany(cypher, paramsList)
            successCount += affected
        except Exception as exc:
            logger.error("dynamicEdgesBatchFailed", edgeType=edgeType, batchIndex=i // batchSize, error=str(exc))

    logger.info("dynamicEdgesInit", edgeType=edgeType, count=successCount)
    return successCount


async def initAllStaticData() -> Dict[str, int]:
    """
    初始化所有静态数据（区域、市场、指标、静态边）。

    Returns:
        Dict[str, int]: 各类数据的初始化数量
    """
    counts: Dict[str, int] = {}

    counts["regions"] = await initRegions()
    counts["markets"] = await initMarkets()
    counts["metrics"] = await initMetrics()

    edgeCounts = await initStaticEdges()
    counts.update(edgeCounts)

    logger.info("allStaticDataInitDone", counts=counts)
    return counts


def getStaticEdgeCounts() -> Dict[str, int]:
    """返回各类静态边的数量。"""
    return {
        "LOCATED_IN": len(LOCATED_IN_EDGES),
        "SUPPLIES": len(SUPPLIES_EDGES),
        "USES_TECH": len(USES_TECH_EDGES),
        "SUPPLIED_BY": len(SUPPLIED_BY_EDGES),
        "DRIVES": len(DRIVES_EDGES),
        "COMPETES_WITH": len(COMPETES_WITH_EDGES),
        "SUBSTITUTE_OF": len(SUBSTITUTE_OF_EDGES),
        "PART_OF": len(PART_OF_EDGES),
    }
