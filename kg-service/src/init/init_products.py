"""
KG Service — 产品节点初始化模块。

定义 100 个核心 AI 算力产业产品节点，覆盖：
  - GPU/AI 加速器：NVIDIA H100/H200/B100/B200/GB200, AMD MI300/MI350, 华为昇腾, 寒武纪思元, 海光 DCU
  - HBM 内存：HBM2E/HBM3/HBM3E/HBM4
  - 先进封装：CoWoS-S/CoWoS-R/CoWoS-L, InFO, SoIC, XDFOI, 2.5D/3D
  - AI 服务器：DGX H100, HGX H200, 国产 AI 服务器
  - 光模块：400G/800G/1.6T DR/FR/SR
  - 电源/散热：电源模块, 液冷系统
  - 晶圆/制程：3nm/2nm/A14 wafer
"""

from datetime import datetime, timezone
from typing import Dict, List, Optional

import structlog

from src.db.neo4j_client import neo4jClient

logger = structlog.get_logger(__name__)


# =============================================================================
# 100 个核心产品节点
# =============================================================================
PRODUCTS: List[Dict] = [
    # ---- NVIDIA GPU（10 个）----
    {"nodeId": "prod_h100", "name": "NVIDIA H100", "category": "GPU", "vendor": "co_nvidia", "generation": "Hopper", "processNode": "4nm", "hbmCapacity": "80GB HBM3", "launchDate": "2022-10", "status": "shipping", "tags": ["datacenter", "AI training"]},
    {"nodeId": "prod_h200", "name": "NVIDIA H200", "category": "GPU", "vendor": "co_nvidia", "generation": "Hopper", "processNode": "4nm", "hbmCapacity": "141GB HBM3E", "launchDate": "2024-02", "status": "shipping", "tags": ["datacenter", "AI training"]},
    {"nodeId": "prod_b100", "name": "NVIDIA B100", "category": "GPU", "vendor": "co_nvidia", "generation": "Blackwell", "processNode": "4nm", "hbmCapacity": "192GB HBM3E", "launchDate": "2024-03", "status": "shipping", "tags": ["datacenter", "AI training"]},
    {"nodeId": "prod_b200", "name": "NVIDIA B200", "category": "GPU", "vendor": "co_nvidia", "generation": "Blackwell", "processNode": "4nm", "hbmCapacity": "192GB HBM3E", "launchDate": "2024-03", "status": "shipping", "tags": ["datacenter", "AI training"]},
    {"nodeId": "prod_gb200", "name": "NVIDIA GB200 Grace Blackwell", "category": "GPU", "vendor": "co_nvidia", "generation": "Blackwell", "processNode": "4nm", "hbmCapacity": "192GB HBM3E", "launchDate": "2024-03", "status": "shipping", "tags": ["datacenter", "AI training", "superchip"]},
    {"nodeId": "prod_gb300", "name": "NVIDIA GB300", "category": "GPU", "vendor": "co_nvidia", "generation": "Blackwell Ultra", "processNode": "3nm", "hbmCapacity": "288GB HBM3E", "launchDate": "2025-Q1", "status": "announced", "tags": ["datacenter", "AI training"]},
    {"nodeId": "prod_rubin", "name": "NVIDIA Rubin", "category": "GPU", "vendor": "co_nvidia", "generation": "Rubin", "processNode": "3nm", "hbmCapacity": "288GB HBM4", "launchDate": "2026", "status": "rumored", "tags": ["datacenter", "AI training"]},
    {"nodeId": "prod_a100", "name": "NVIDIA A100", "category": "GPU", "vendor": "co_nvidia", "generation": "Ampere", "processNode": "7nm", "hbmCapacity": "80GB HBM2e", "launchDate": "2020-05", "status": "shipping", "tags": ["datacenter", "AI training"]},
    {"nodeId": "prod_l40s", "name": "NVIDIA L40S", "category": "GPU", "vendor": "co_nvidia", "generation": "Ada Lovelace", "processNode": "4nm", "hbmCapacity": "48GB GDDR6", "launchDate": "2023-08", "status": "shipping", "tags": ["datacenter", "inference"]},
    {"nodeId": "prod_l4", "name": "NVIDIA L4", "category": "GPU", "vendor": "co_nvidia", "generation": "Ada Lovelace", "processNode": "4nm", "hbmCapacity": "24GB GDDR6", "launchDate": "2023-01", "status": "shipping", "tags": ["datacenter", "inference"]},

    # ---- AMD GPU（5 个）----
    {"nodeId": "prod_mi300x", "name": "AMD MI300X", "category": "GPU", "vendor": "co_amd", "generation": "CDNA 3", "processNode": "5nm+6nm", "hbmCapacity": "192GB HBM3", "launchDate": "2023-12", "status": "shipping", "tags": ["datacenter", "AI training"]},
    {"nodeId": "prod_mi300a", "name": "AMD MI300A", "category": "GPU", "vendor": "co_amd", "generation": "CDNA 3", "processNode": "5nm+6nm", "hbmCapacity": "128GB HBM3", "launchDate": "2023-12", "status": "shipping", "tags": ["datacenter", "HPC"]},
    {"nodeId": "prod_mi325x", "name": "AMD MI325X", "category": "GPU", "vendor": "co_amd", "generation": "CDNA 3.5", "processNode": "5nm+6nm", "hbmCapacity": "288GB HBM3E", "launchDate": "2024-10", "status": "shipping", "tags": ["datacenter", "AI training"]},
    {"nodeId": "prod_mi350", "name": "AMD MI350", "category": "GPU", "vendor": "co_amd", "generation": "CDNA 4", "processNode": "3nm", "hbmCapacity": "288GB HBM3E", "launchDate": "2025-H2", "status": "announced", "tags": ["datacenter", "AI training"]},
    {"nodeId": "prod_mi400", "name": "AMD MI400", "category": "GPU", "vendor": "co_amd", "generation": "CDNA 5", "processNode": "2nm", "hbmCapacity": "TBD HBM4", "launchDate": "2026", "status": "rumored", "tags": ["datacenter", "AI training"]},

    # ---- 国产 AI 芯片（8 个）----
    {"nodeId": "prod_ascend_910b", "name": "华为昇腾 910B", "category": "GPU", "vendor": "co_huawei", "generation": "昇腾", "processNode": "7nm", "hbmCapacity": "64GB HBM2e", "launchDate": "2023", "status": "shipping", "tags": ["datacenter", "AI training", "domestic"]},
    {"nodeId": "prod_ascend_910c", "name": "华为昇腾 910C", "category": "GPU", "vendor": "co_huawei", "generation": "昇腾", "processNode": "7nm", "hbmCapacity": "80GB HBM2e", "launchDate": "2024", "status": "shipping", "tags": ["datacenter", "AI training", "domestic"]},
    {"nodeId": "prod_ascend_920", "name": "华为昇腾 920", "category": "GPU", "vendor": "co_huawei", "generation": "昇腾", "processNode": "5nm", "hbmCapacity": "TBD", "launchDate": "2025", "status": "rumored", "tags": ["datacenter", "AI training", "domestic"]},
    {"nodeId": "prod_ml370", "name": "寒武纪思元 370", "category": "GPU", "vendor": "co_cambricon", "generation": "思元", "processNode": "7nm", "hbmCapacity": "32GB HBM2", "launchDate": "2022", "status": "shipping", "tags": ["datacenter", "AI training", "domestic"]},
    {"nodeId": "prod_ml590", "name": "寒武纪思元 590", "category": "GPU", "vendor": "co_cambricon", "generation": "思元", "processNode": "7nm", "hbmCapacity": "48GB HBM2", "launchDate": "2023", "status": "shipping", "tags": ["datacenter", "AI training", "domestic"]},
    {"nodeId": "prod_ml590m", "name": "寒武纪思元 590M", "category": "GPU", "vendor": "co_cambricon", "generation": "思元", "processNode": "7nm", "hbmCapacity": "64GB HBM2e", "launchDate": "2024", "status": "shipping", "tags": ["datacenter", "AI training", "domestic"]},
    {"nodeId": "prod_dcu_z100", "name": "海光 DCU Z100", "category": "GPU", "vendor": "co_haiguang", "generation": "DCU", "processNode": "7nm", "hbmCapacity": "32GB HBM2", "launchDate": "2022", "status": "shipping", "tags": ["datacenter", "AI training", "domestic"]},
    {"nodeId": "prod_dcu_z100l", "name": "海光 DCU Z100L", "category": "GPU", "vendor": "co_haiguang", "generation": "DCU", "processNode": "7nm", "hbmCapacity": "64GB HBM2e", "launchDate": "2023", "status": "shipping", "tags": ["datacenter", "AI training", "domestic"]},

    # ---- Google TPU / 自研芯片（4 个）----
    {"nodeId": "prod_tpu_v5e", "name": "Google TPU v5e", "category": "GPU", "vendor": "co_google", "generation": "TPU v5", "processNode": "5nm", "hbmCapacity": "TBD", "launchDate": "2023-08", "status": "shipping", "tags": ["datacenter", "AI training", "inference"]},
    {"nodeId": "prod_tpu_v5p", "name": "Google TPU v5p", "category": "GPU", "vendor": "co_google", "generation": "TPU v5", "processNode": "5nm", "hbmCapacity": "95GB HBM3", "launchDate": "2023-12", "status": "shipping", "tags": ["datacenter", "AI training"]},
    {"nodeId": "prod_tpu_v6", "name": "Google TPU Trillium v6", "category": "GPU", "vendor": "co_google", "generation": "TPU v6", "processNode": "4nm", "hbmCapacity": "TBD", "launchDate": "2024-05", "status": "shipping", "tags": ["datacenter", "AI training"]},
    {"nodeId": "prod_mtia_v1", "name": "Meta MTIA v1", "category": "GPU", "vendor": "co_meta", "generation": "MTIA", "processNode": "7nm", "hbmCapacity": "128GB LPDDR5", "launchDate": "2024", "status": "shipping", "tags": ["datacenter", "inference"]},

    # ---- Broadcom / Marvell 定制 ASIC（4 个）----
    {"nodeId": "prod_bcm_tpu", "name": "Broadcom Google TPU ASIC", "category": "Chip", "vendor": "co_broadcom", "generation": "Custom", "processNode": "5nm", "hbmCapacity": "TBD", "launchDate": "2023", "status": "shipping", "tags": ["custom ASIC", "datacenter"]},
    {"nodeId": "prod_bcm_mtia", "name": "Broadcom Meta MTIA ASIC", "category": "Chip", "vendor": "co_broadcom", "generation": "Custom", "processNode": "5nm", "hbmCapacity": "TBD", "launchDate": "2024", "status": "shipping", "tags": ["custom ASIC", "datacenter"]},
    {"nodeId": "prod_mrvl_trainium", "name": "Marvell AWS Trainium2", "category": "Chip", "vendor": "co_marvell", "generation": "Custom", "processNode": "5nm", "hbmCapacity": "TBD", "launchDate": "2024", "status": "shipping", "tags": ["custom ASIC", "datacenter"]},
    {"nodeId": "prod_mrvl_inferentia", "name": "Marvell AWS Inferentia2", "category": "Chip", "vendor": "co_marvell", "generation": "Custom", "processNode": "7nm", "hbmCapacity": "TBD", "launchDate": "2023", "status": "shipping", "tags": ["custom ASIC", "inference"]},

    # ---- HBM 内存（10 个）----
    {"nodeId": "prod_hbm2e", "name": "HBM2E", "category": "HBM", "vendor": "co_skhynix", "generation": "2E", "processNode": "1y/1z nm", "hbmCapacity": "16GB/stack", "launchDate": "2020", "status": "shipping", "tags": ["memory", "datacenter"]},
    {"nodeId": "prod_hbm3", "name": "HBM3", "category": "HBM", "vendor": "co_skhynix", "generation": "3", "processNode": "1a nm", "hbmCapacity": "24GB/stack", "launchDate": "2022", "status": "shipping", "tags": ["memory", "datacenter"]},
    {"nodeId": "prod_hbm3e", "name": "HBM3E", "category": "HBM", "vendor": "co_skhynix", "generation": "3E", "processNode": "1b nm", "hbmCapacity": "36GB/stack", "launchDate": "2024", "status": "shipping", "tags": ["memory", "datacenter"]},
    {"nodeId": "prod_hbm3e_micron", "name": "Micron HBM3E", "category": "HBM", "vendor": "co_micron", "generation": "3E", "processNode": "1β nm", "hbmCapacity": "36GB/stack", "launchDate": "2024", "status": "shipping", "tags": ["memory", "datacenter"]},
    {"nodeId": "prod_hbm3e_samsung", "name": "Samsung HBM3E", "category": "HBM", "vendor": "co_samsung", "generation": "3E", "processNode": "1b nm", "hbmCapacity": "36GB/stack", "launchDate": "2024", "status": "shipping", "tags": ["memory", "datacenter"]},
    {"nodeId": "prod_hbm4", "name": "HBM4", "category": "HBM", "vendor": "co_skhynix", "generation": "4", "processNode": "1c nm", "hbmCapacity": "48GB/stack", "launchDate": "2025-Q4", "status": "announced", "tags": ["memory", "datacenter"]},
    {"nodeId": "prod_hbm4_samsung", "name": "Samsung HBM4", "category": "HBM", "vendor": "co_samsung", "generation": "4", "processNode": "1c nm", "hbmCapacity": "48GB/stack", "launchDate": "2025-Q4", "status": "announced", "tags": ["memory", "datacenter"]},
    {"nodeId": "prod_hbm4_micron", "name": "Micron HBM4", "category": "HBM", "vendor": "co_micron", "generation": "4", "processNode": "1c nm", "hbmCapacity": "48GB/stack", "launchDate": "2026", "status": "rumored", "tags": ["memory", "datacenter"]},
    {"nodeId": "prod_hbm4e", "name": "HBM4E", "category": "HBM", "vendor": "co_skhynix", "generation": "4E", "processNode": "1d nm", "hbmCapacity": "64GB/stack", "launchDate": "2026", "status": "rumored", "tags": ["memory", "datacenter"]},
    {"nodeId": "prod_hbm_cxmt", "name": "长鑫 HBM2", "category": "HBM", "vendor": "co_cxmt", "generation": "2", "processNode": "1x nm", "hbmCapacity": "16GB/stack", "launchDate": "2025", "status": "rumored", "tags": ["memory", "domestic"]},

    # ---- 先进封装（10 个）----
    {"nodeId": "prod_cowos_s", "name": "TSMC CoWoS-S", "category": "Packaging", "vendor": "co_tsmc", "generation": "CoWoS-S", "processNode": "interposer 65nm", "launchDate": "2020", "status": "shipping", "tags": ["2.5D", "interposer"]},
    {"nodeId": "prod_cowos_r", "name": "TSMC CoWoS-R", "category": "Packaging", "vendor": "co_tsmc", "generation": "CoWoS-R", "processNode": "RDL", "launchDate": "2022", "status": "shipping", "tags": ["2.5D", "RDL"]},
    {"nodeId": "prod_cowos_l", "name": "TSMC CoWoS-L", "category": "Packaging", "vendor": "co_tsmc", "generation": "CoWoS-L", "processNode": "LSI", "launchDate": "2024", "status": "shipping", "tags": ["2.5D", "3D", "large interposer"]},
    {"nodeId": "prod_cowos", "name": "TSMC CoWoS (Generic)", "category": "Packaging", "vendor": "co_tsmc", "generation": "CoWoS", "launchDate": "2012", "status": "shipping", "tags": ["2.5D"]},
    {"nodeId": "prod_info", "name": "TSMC InFO-POP", "category": "Packaging", "vendor": "co_tsmc", "generation": "InFO", "launchDate": "2016", "status": "shipping", "tags": ["mobile"]},
    {"nodeId": "prod_soic", "name": "TSMC SoIC", "category": "Packaging", "vendor": "co_tsmc", "generation": "SoIC", "launchDate": "2023", "status": "shipping", "tags": ["3D", "chiplet"]},
    {"nodeId": "prod_xdfoi", "name": "长电科技 XDFOI", "category": "Packaging", "vendor": "co_changdian", "generation": "XDFOI", "launchDate": "2023", "status": "shipping", "tags": ["2.5D", "domestic"]},
    {"nodeId": "prod_2_5d_tongfu", "name": "通富微电 2.5D/3D", "category": "Packaging", "vendor": "co_tongfu", "generation": "2.5D", "launchDate": "2023", "status": "shipping", "tags": ["2.5D", "3D", "domestic"]},
    {"nodeId": "prod_ase_vipack", "name": "ASE VIPack", "category": "Packaging", "vendor": "co_ase", "generation": "VIPack", "launchDate": "2020", "status": "shipping", "tags": ["2.5D", "advanced"]},
    {"nodeId": "prod_foveros", "name": "Intel Foveros", "category": "Packaging", "vendor": "co_intel", "generation": "Foveros", "launchDate": "2023", "status": "shipping", "tags": ["3D", "chiplet"]},

    # ---- AI 服务器（8 个）----
    {"nodeId": "prod_dgx_h100", "name": "NVIDIA DGX H100", "category": "Server", "vendor": "co_nvidia", "generation": "DGX", "launchDate": "2023", "status": "shipping", "tags": ["AI server", "8x H100"]},
    {"nodeId": "prod_dgx_h200", "name": "NVIDIA DGX H200", "category": "Server", "vendor": "co_nvidia", "generation": "DGX", "launchDate": "2024", "status": "shipping", "tags": ["AI server", "8x H200"]},
    {"nodeId": "prod_hgx_h100", "name": "NVIDIA HGX H100", "category": "Server", "vendor": "co_nvidia", "generation": "HGX", "launchDate": "2023", "status": "shipping", "tags": ["AI server", "8x H100"]},
    {"nodeId": "prod_hgx_h200", "name": "NVIDIA HGX H200", "category": "Server", "vendor": "co_nvidia", "generation": "HGX", "launchDate": "2024", "status": "shipping", "tags": ["AI server", "8x H200"]},
    {"nodeId": "prod_hgx_b200", "name": "NVIDIA HGX B200", "category": "Server", "vendor": "co_nvidia", "generation": "HGX", "launchDate": "2025", "status": "announced", "tags": ["AI server", "8x B200"]},
    {"nodeId": "prod_foxconn_ai_server", "name": "工业富联 AI 服务器", "category": "Server", "vendor": "co_foxconn", "generation": "Generic", "launchDate": "2023", "status": "shipping", "tags": ["AI server", "domestic"]},
    {"nodeId": "prod_inspur_ai_server", "name": "浪潮 NF5468 AI 服务器", "category": "Server", "vendor": "co_inspur", "generation": "NF5468", "launchDate": "2023", "status": "shipping", "tags": ["AI server", "domestic"]},
    {"nodeId": "prod_smci_ai_server", "name": "Supermicro AI 服务器", "category": "Server", "vendor": "co_intel", "generation": "Generic", "launchDate": "2023", "status": "shipping", "tags": ["AI server"]},

    # ---- 光模块（10 个）----
    {"nodeId": "prod_400g_fr", "name": "400G FR4 Optical Module", "category": "Optical", "vendor": "co_zhongji", "launchDate": "2021", "status": "shipping", "tags": ["datacenter", "400G"]},
    {"nodeId": "prod_400g_sr", "name": "400G SR4 Optical Module", "category": "Optical", "vendor": "co_zhongji", "launchDate": "2021", "status": "shipping", "tags": ["datacenter", "400G"]},
    {"nodeId": "prod_800g_dr", "name": "800G DR8 Optical Module", "category": "Optical", "vendor": "co_zhongji", "launchDate": "2023", "status": "shipping", "tags": ["datacenter", "800G"]},
    {"nodeId": "prod_800g_fr", "name": "800G FR4 Optical Module", "category": "Optical", "vendor": "co_zhongji", "launchDate": "2023", "status": "shipping", "tags": ["datacenter", "800G"]},
    {"nodeId": "prod_800g_sr", "name": "800G SR8 Optical Module", "category": "Optical", "vendor": "co_zhongji", "launchDate": "2023", "status": "shipping", "tags": ["datacenter", "800G"]},
    {"nodeId": "prod_800g_xinyi", "name": "新易盛 800G Optical Module", "category": "Optical", "vendor": "co_xinyi", "launchDate": "2023", "status": "shipping", "tags": ["datacenter", "800G"]},
    {"nodeId": "prod_1_6t_dr", "name": "1.6T DR8 Optical Module", "category": "Optical", "vendor": "co_zhongji", "launchDate": "2025-Q1", "status": "announced", "tags": ["datacenter", "1.6T"]},
    {"nodeId": "prod_1_6t_fr", "name": "1.6T FR4 Optical Module", "category": "Optical", "vendor": "co_zhongji", "launchDate": "2025-Q2", "status": "announced", "tags": ["datacenter", "1.6T"]},
    {"nodeId": "prod_1_6t_xinyi", "name": "新易盛 1.6T Optical Module", "category": "Optical", "vendor": "co_xinyi", "launchDate": "2025", "status": "announced", "tags": ["datacenter", "1.6T"]},
    {"nodeId": "prod_cpo", "name": "Co-Packaged Optics (CPO)", "category": "Optical", "vendor": "co_broadcom", "launchDate": "2026", "status": "rumored", "tags": ["datacenter", "CPO"]},

    # ---- 电源/散热（6 个）----
    {"nodeId": "prod_psu_3kw", "name": "3kW Power Supply Unit", "category": "Power", "vendor": "co_intel", "launchDate": "2024", "status": "shipping", "tags": ["datacenter", "power"]},
    {"nodeId": "prod_psu_5kw", "name": "5kW Power Supply Unit", "category": "Power", "vendor": "co_intel", "launchDate": "2025", "status": "announced", "tags": ["datacenter", "power"]},
    {"nodeId": "prod_liquid_cooling", "name": "Liquid Cooling System", "category": "Cooling", "vendor": "co_intel", "launchDate": "2024", "status": "shipping", "tags": ["datacenter", "cooling"]},
    {"nodeId": "prod_immersion_cooling", "name": "Immersion Cooling System", "category": "Cooling", "vendor": "co_intel", "launchDate": "2025", "status": "announced", "tags": ["datacenter", "cooling"]},
    {"nodeId": "prod_delta_psu", "name": "Delta Power Supply", "category": "Power", "vendor": "co_intel", "launchDate": "2024", "status": "shipping", "tags": ["datacenter", "power"]},
    {"nodeId": "prod_vertiv_cooling", "name": "Vertiv Cooling System", "category": "Cooling", "vendor": "co_intel", "launchDate": "2024", "status": "shipping", "tags": ["datacenter", "cooling"]},

    # ---- 晶圆/制程（5 个）----
    {"nodeId": "prod_wafer_3nm", "name": "3nm Wafer", "category": "Wafer", "vendor": "co_tsmc", "processNode": "3nm", "launchDate": "2022", "status": "shipping", "tags": ["wafer", "advanced"]},
    {"nodeId": "prod_wafer_2nm", "name": "2nm Wafer", "category": "Wafer", "vendor": "co_tsmc", "processNode": "2nm", "launchDate": "2025", "status": "announced", "tags": ["wafer", "advanced"]},
    {"nodeId": "prod_wafer_a14", "name": "A14 Wafer", "category": "Wafer", "vendor": "co_tsmc", "processNode": "1.4nm", "launchDate": "2027", "status": "rumored", "tags": ["wafer", "advanced"]},
    {"nodeId": "prod_wafer_5nm", "name": "5nm Wafer", "category": "Wafer", "vendor": "co_tsmc", "processNode": "5nm", "launchDate": "2020", "status": "shipping", "tags": ["wafer", "advanced"]},
    {"nodeId": "prod_wafer_7nm", "name": "7nm Wafer", "category": "Wafer", "vendor": "co_tsmc", "processNode": "7nm", "launchDate": "2018", "status": "shipping", "tags": ["wafer"]},

    # ---- 其他芯片（10 个）----
    {"nodeId": "prod_grace", "name": "NVIDIA Grace CPU", "category": "Chip", "vendor": "co_nvidia", "generation": "Grace", "processNode": "4nm", "launchDate": "2023", "status": "shipping", "tags": ["CPU", "datacenter"]},
    {"nodeId": "prod_bluefield", "name": "NVIDIA BlueField DPU", "category": "Chip", "vendor": "co_nvidia", "generation": "BlueField-3", "processNode": "5nm", "launchDate": "2023", "status": "shipping", "tags": ["DPU", "datacenter"]},
    {"nodeId": "prod_spectrum_x", "name": "NVIDIA Spectrum-X Ethernet", "category": "Chip", "vendor": "co_nvidia", "generation": "Spectrum-4", "processNode": "5nm", "launchDate": "2023", "status": "shipping", "tags": ["networking", "Ethernet"]},
    {"nodeId": "prod_epyc", "name": "AMD EPYC Server CPU", "category": "Chip", "vendor": "co_amd", "generation": "Genoa", "processNode": "5nm", "launchDate": "2022", "status": "shipping", "tags": ["CPU", "server"]},
    {"nodeId": "prod_xeon", "name": "Intel Xeon Server CPU", "category": "Chip", "vendor": "co_intel", "generation": "Sapphire Rapids", "processNode": "10nm", "launchDate": "2023", "status": "shipping", "tags": ["CPU", "server"]},
    {"nodeId": "prod_asic_bcm", "name": "Broadcom Tomahawk Switch ASIC", "category": "Chip", "vendor": "co_broadcom", "generation": "Tomahawk 5", "processNode": "5nm", "launchDate": "2023", "status": "shipping", "tags": ["networking", "switch"]},
    {"nodeId": "prod_asic_mrvl", "name": "Marvell Teralynx Switch ASIC", "category": "Chip", "vendor": "co_marvell", "generation": "Teralynx 10", "processNode": "5nm", "launchDate": "2024", "status": "shipping", "tags": ["networking", "switch"]},
    {"nodeId": "prod_hyperscale_cpu", "name": "Hyperscale Custom CPU", "category": "Chip", "vendor": "co_amd", "generation": "Custom", "processNode": "5nm", "launchDate": "2024", "status": "shipping", "tags": ["CPU", "custom"]},
    {"nodeId": "prod_graviton", "name": "AWS Graviton4", "category": "Chip", "vendor": "co_amazon", "generation": "Graviton", "processNode": "5nm", "launchDate": "2024", "status": "shipping", "tags": ["CPU", "ARM"]},
    {"nodeId": "prod_axion", "name": "Google Axion CPU", "category": "Chip", "vendor": "co_google", "generation": "Axion", "processNode": "5nm", "launchDate": "2024", "status": "shipping", "tags": ["CPU", "ARM"]},

    # ---- 国产其他芯片（10 个）----
    {"nodeId": "prod_hygon_cpu", "name": "海光 CPU 7000 系列", "category": "Chip", "vendor": "co_haiguang", "generation": "Hygon", "processNode": "7nm", "launchDate": "2023", "status": "shipping", "tags": ["CPU", "server", "domestic"]},
    {"nodeId": "prod_kirin", "name": "华为麒麟 9000S", "category": "Chip", "vendor": "co_huawei", "generation": "Kirin", "processNode": "7nm", "launchDate": "2023", "status": "shipping", "tags": ["SoC", "mobile", "domestic"]},
    {"nodeId": "prod_mtk_dimensity", "name": "MediaTek Dimensity 9300", "category": "Chip", "vendor": "co_mtk", "generation": "Dimensity", "processNode": "4nm", "launchDate": "2023", "status": "shipping", "tags": ["SoC", "mobile"]},
    {"nodeId": "prod_hikvision_soc", "name": "海康威视 AI SoC", "category": "Chip", "vendor": "co_hikvision", "generation": "Custom", "processNode": "12nm", "launchDate": "2023", "status": "shipping", "tags": ["edge AI", "domestic"]},
    {"nodeId": "prod_unisoc_fpga", "name": "紫光国微 FPGA", "category": "Chip", "vendor": "co_unisoc", "generation": "Custom", "processNode": "28nm", "launchDate": "2023", "status": "shipping", "tags": ["FPGA", "domestic"]},
    {"nodeId": "prod_byd_igbt", "name": "比亚迪 IGBT", "category": "Chip", "vendor": "co_byd", "generation": "Custom", "processNode": "8 inch", "launchDate": "2023", "status": "shipping", "tags": ["power", "automotive", "domestic"]},
    {"nodeId": "prod_byd_sic", "name": "比亚迪 SiC MOSFET", "category": "Chip", "vendor": "co_byd", "generation": "Custom", "processNode": "6 inch", "launchDate": "2024", "status": "shipping", "tags": ["power", "SiC", "automotive"]},
    {"nodeId": "prod_smic_14nm", "name": "中芯国际 14nm 工艺", "category": "Wafer", "vendor": "co_smic", "processNode": "14nm", "launchDate": "2019", "status": "shipping", "tags": ["wafer", "domestic"]},
    {"nodeId": "prod_smic_28nm", "name": "中芯国际 28nm 工艺", "category": "Wafer", "vendor": "co_smic", "processNode": "28nm", "launchDate": "2017", "status": "shipping", "tags": ["wafer", "domestic"]},
    {"nodeId": "prod_ymtc_3d_nand", "name": "长江存储 3D NAND", "category": "Chip", "vendor": "co_ymtc", "generation": "Xtacking 3.0", "processNode": "232 layer", "launchDate": "2023", "status": "shipping", "tags": ["NAND", "domestic"]},
]


# =============================================================================
# 初始化函数
# =============================================================================
async def initProducts(
    products: Optional[List[Dict]] = None,
    *,
    batchSize: int = 50,
) -> int:
    """
    异步初始化产品节点到 Neo4j。

    Args:
        products: 产品数据列表（None 使用默认 PRODUCTS）
        batchSize: 批量写入大小

    Returns:
        int: 成功写入的产品数量
    """
    if products is None:
        products = PRODUCTS

    cypher = (
        "MERGE (n:Product {nodeId: $nodeId}) "
        "SET n += $props, n.updatedAt = COALESCE(n.updatedAt, datetime()) "
        "RETURN n.nodeId AS nodeId"
    )

    successCount = 0
    now = datetime.now(timezone.utc)

    for i in range(0, len(products), batchSize):
        batch = products[i : i + batchSize]
        paramsList = []
        for p in batch:
            props = {k: v for k, v in p.items() if v is not None}
            props["updatedAt"] = now.isoformat()
            paramsList.append({"nodeId": p["nodeId"], "props": props})

        try:
            affected = await neo4jClient.runMany(cypher, paramsList)
            successCount += affected
            logger.info("productsBatchInit", batchIndex=i // batchSize, count=affected)
        except Exception as exc:
            logger.error("productsBatchInitFailed", batchIndex=i // batchSize, error=str(exc))

    logger.info("productsInitDone", total=successCount, expected=len(products))
    return successCount


def getProductByNodeId(nodeId: str) -> Optional[Dict]:
    """按 nodeId 查询产品数据。"""
    for p in PRODUCTS:
        if p["nodeId"] == nodeId:
            return dict(p)
    return None


def getProductsByCategory(category: str) -> List[Dict]:
    """按类别查询产品列表。"""
    return [p for p in PRODUCTS if p.get("category") == category]


def getProductsByVendor(vendorNodeId: str) -> List[Dict]:
    """按供应商查询产品列表。"""
    return [p for p in PRODUCTS if p.get("vendor") == vendorNodeId]


def getProductCount() -> int:
    """返回产品总数。"""
    return len(PRODUCTS)
