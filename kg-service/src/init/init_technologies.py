"""
KG Service — 技术节点初始化模块。

定义 HBM/封装/制程/光互连等技术节点链，覆盖：
  - HBM 技术链：HBM2 → HBM2E → HBM3 → HBM3E → HBM4 → HBM4E
  - 制程技术链：7nm → 5nm → 3nm → 2nm → A14 (1.4nm) → A10 (1nm)
  - 封装技术链：CoWoS-S → CoWoS-R → CoWoS-L → SoIC → 3D IC
  - 光互连技术：Ethernet 100G → 400G → 800G → 1.6T → CPO
  - 架构技术：Transformer, MoE, Sparse Attention, Mamba, RWKV
"""

from datetime import datetime, timezone
from typing import Dict, List, Optional

import structlog

from src.db.neo4j_client import neo4jClient

logger = structlog.get_logger(__name__)


# =============================================================================
# 技术节点数据
# =============================================================================
TECHNOLOGIES: List[Dict] = [
    # ---- HBM 技术链（6 个）----
    {"nodeId": "tech_hbm2", "name": "HBM2", "category": "Memory", "generation": "2", "bandwidth": "256 GB/s", "maturity": "mass_production", "suppliers": ["co_skhynix", "co_samsung", "co_micron"], "successor": "tech_hbm2e", "predecessor": None},
    {"nodeId": "tech_hbm2e", "name": "HBM2E", "category": "Memory", "generation": "2E", "bandwidth": "460 GB/s", "maturity": "mass_production", "suppliers": ["co_skhynix", "co_samsung", "co_micron"], "successor": "tech_hbm3", "predecessor": "tech_hbm2"},
    {"nodeId": "tech_hbm3", "name": "HBM3", "category": "Memory", "generation": "3", "bandwidth": "819 GB/s", "maturity": "mass_production", "suppliers": ["co_skhynix", "co_micron"], "successor": "tech_hbm3e", "predecessor": "tech_hbm2e"},
    {"nodeId": "tech_hbm3e", "name": "HBM3E", "category": "Memory", "generation": "3E", "bandwidth": "1.2 TB/s", "maturity": "mass_production", "suppliers": ["co_skhynix", "co_micron", "co_samsung"], "successor": "tech_hbm4", "predecessor": "tech_hbm3"},
    {"nodeId": "tech_hbm4", "name": "HBM4", "category": "Memory", "generation": "4", "bandwidth": "1.6 TB/s", "maturity": "pilot", "suppliers": ["co_skhynix", "co_micron", "co_samsung"], "successor": "tech_hbm4e", "predecessor": "tech_hbm3e"},
    {"nodeId": "tech_hbm4e", "name": "HBM4E", "category": "Memory", "generation": "4E", "bandwidth": "2.0 TB/s", "maturity": "research", "suppliers": ["co_skhynix"], "successor": None, "predecessor": "tech_hbm4"},

    # ---- 制程技术链（6 个）----
    {"nodeId": "tech_7nm", "name": "7nm Process", "category": "Process", "generation": "N7", "bandwidth": None, "maturity": "mass_production", "suppliers": ["co_tsmc", "co_samsung"], "successor": "tech_5nm", "predecessor": "tech_10nm"},
    {"nodeId": "tech_5nm", "name": "5nm Process", "category": "Process", "generation": "N5", "bandwidth": None, "maturity": "mass_production", "suppliers": ["co_tsmc", "co_samsung"], "successor": "tech_3nm", "predecessor": "tech_7nm"},
    {"nodeId": "tech_3nm", "name": "3nm Process", "category": "Process", "generation": "N3", "bandwidth": None, "maturity": "mass_production", "suppliers": ["co_tsmc", "co_samsung"], "successor": "tech_2nm", "predecessor": "tech_5nm"},
    {"nodeId": "tech_2nm", "name": "2nm Process", "category": "Process", "generation": "N2", "bandwidth": None, "maturity": "pilot", "suppliers": ["co_tsmc", "co_samsung", "co_intel"], "successor": "tech_a14", "predecessor": "tech_3nm"},
    {"nodeId": "tech_a14", "name": "A14 (1.4nm) Process", "category": "Process", "generation": "A14", "bandwidth": None, "maturity": "research", "suppliers": ["co_tsmc"], "successor": "tech_a10", "predecessor": "tech_2nm"},
    {"nodeId": "tech_a10", "name": "A10 (1nm) Process", "category": "Process", "generation": "A10", "bandwidth": None, "maturity": "research", "suppliers": ["co_tsmc"], "successor": None, "predecessor": "tech_a14"},

    # ---- 封装技术链（6 个）----
    {"nodeId": "tech_cowos_s", "name": "CoWoS-S", "category": "Packaging", "generation": "CoWoS-S", "bandwidth": "1000mm² interposer", "maturity": "mass_production", "suppliers": ["co_tsmc"], "successor": "tech_cowos_l", "predecessor": None},
    {"nodeId": "tech_cowos_r", "name": "CoWoS-R", "category": "Packaging", "generation": "CoWoS-R", "bandwidth": "RDL-based", "maturity": "mass_production", "suppliers": ["co_tsmc"], "successor": "tech_cowos_l", "predecessor": "tech_cowos_s"},
    {"nodeId": "tech_cowos_l", "name": "CoWoS-L", "category": "Packaging", "generation": "CoWoS-L", "bandwidth": "LSI interposer, >1700mm²", "maturity": "mass_production", "suppliers": ["co_tsmc"], "successor": "tech_soic", "predecessor": "tech_cowos_s"},
    {"nodeId": "tech_soic", "name": "SoIC (System on Integrated Chips)", "category": "Packaging", "generation": "SoIC", "bandwidth": "3D stacked", "maturity": "mass_production", "suppliers": ["co_tsmc"], "successor": "tech_3d_ic", "predecessor": "tech_cowos_l"},
    {"nodeId": "tech_3d_ic", "name": "3D IC", "category": "Packaging", "generation": "3D", "bandwidth": "TSV-based 3D", "maturity": "pilot", "suppliers": ["co_tsmc", "co_intel", "co_samsung"], "successor": None, "predecessor": "tech_soic"},
    {"nodeId": "tech_foveros", "name": "Intel Foveros", "category": "Packaging", "generation": "Foveros", "bandwidth": "3D face-to-face", "maturity": "mass_production", "suppliers": ["co_intel"], "successor": "tech_foveros_direct", "predecessor": None},

    # ---- 光互连技术（5 个）----
    {"nodeId": "tech_eth_100g", "name": "100G Ethernet", "category": "Interconnect", "generation": "100G", "bandwidth": "100 Gbps", "maturity": "mass_production", "suppliers": ["co_broadcom", "co_mrvl"], "successor": "tech_eth_400g", "predecessor": None},
    {"nodeId": "tech_eth_400g", "name": "400G Ethernet", "category": "Interconnect", "generation": "400G", "bandwidth": "400 Gbps", "maturity": "mass_production", "suppliers": ["co_broadcom", "co_mrvl"], "successor": "tech_eth_800g", "predecessor": "tech_eth_100g"},
    {"nodeId": "tech_eth_800g", "name": "800G Ethernet", "category": "Interconnect", "generation": "800G", "bandwidth": "800 Gbps", "maturity": "mass_production", "suppliers": ["co_broadcom", "co_mrvl"], "successor": "tech_eth_1_6t", "predecessor": "tech_eth_400g"},
    {"nodeId": "tech_eth_1_6t", "name": "1.6T Ethernet", "category": "Interconnect", "generation": "1.6T", "bandwidth": "1.6 Tbps", "maturity": "pilot", "suppliers": ["co_broadcom", "co_mrvl"], "successor": "tech_cpo", "predecessor": "tech_eth_800g"},
    {"nodeId": "tech_cpo", "name": "Co-Packaged Optics (CPO)", "category": "Optical", "generation": "CPO", "bandwidth": "51.2 Tbps", "maturity": "research", "suppliers": ["co_broadcom", "co_nvidia"], "successor": None, "predecessor": "tech_eth_1_6t"},

    # ---- 架构技术（5 个）----
    {"nodeId": "tech_transformer", "name": "Transformer", "category": "Architecture", "generation": "v1", "bandwidth": None, "maturity": "mass_production", "suppliers": ["co_google", "co_openai", "co_anthropic"], "successor": "tech_moe", "predecessor": None},
    {"nodeId": "tech_moe", "name": "Mixture of Experts (MoE)", "category": "Architecture", "generation": "MoE", "bandwidth": None, "maturity": "mass_production", "suppliers": ["co_google", "co_openai", "co_meta"], "successor": "tech_sparse_attn", "predecessor": "tech_transformer"},
    {"nodeId": "tech_sparse_attn", "name": "Sparse Attention", "category": "Architecture", "generation": "Sparse", "bandwidth": None, "maturity": "pilot", "suppliers": ["co_openai", "co_anthropic"], "successor": "tech_mamba", "predecessor": "tech_moe"},
    {"nodeId": "tech_mamba", "name": "Mamba (SSM)", "category": "Architecture", "generation": "SSM", "bandwidth": None, "maturity": "research", "suppliers": ["co_openai"], "successor": "tech_rwkv", "predecessor": "tech_sparse_attn"},
    {"nodeId": "tech_rwkv", "name": "RWKV", "category": "Architecture", "generation": "RWKV", "bandwidth": None, "maturity": "research", "suppliers": [], "successor": None, "predecessor": "tech_mamba"},

    # ---- 其他技术（4 个）----
    {"nodeId": "tech_euv", "name": "EUV Lithography", "category": "Process", "generation": "EUV", "bandwidth": "13.5nm wavelength", "maturity": "mass_production", "suppliers": ["co_asml"], "successor": "tech_high_na_euv", "predecessor": None},
    {"nodeId": "tech_high_na_euv", "name": "High-NA EUV", "category": "Process", "generation": "High-NA EUV", "bandwidth": "0.55 NA", "maturity": "pilot", "suppliers": ["co_asml"], "successor": None, "predecessor": "tech_euv"},
    {"nodeId": "tech_gaa", "name": "Gate-All-Around (GAA)", "category": "Process", "generation": "GAA", "bandwidth": None, "maturity": "pilot", "suppliers": ["co_samsung", "co_tsmc"], "successor": "tech_cfos", "predecessor": None},
    {"nodeId": "tech_bspdn", "name": "Backside Power Delivery (BSPDN)", "category": "Process", "generation": "BSPDN", "bandwidth": None, "maturity": "research", "suppliers": ["co_intel", "co_tsmc"], "successor": None, "predecessor": None},
]


# =============================================================================
# 初始化函数
# =============================================================================
async def initTechnologies(
    technologies: Optional[List[Dict]] = None,
    *,
    batchSize: int = 50,
) -> int:
    """
    异步初始化技术节点到 Neo4j。

    Args:
        technologies: 技术数据列表（None 使用默认 TECHNOLOGIES）
        batchSize: 批量写入大小

    Returns:
        int: 成功写入的技术节点数量
    """
    if technologies is None:
        technologies = TECHNOLOGIES

    cypher = (
        "MERGE (n:Technology {nodeId: $nodeId}) "
        "SET n += $props, n.updatedAt = COALESCE(n.updatedAt, datetime()) "
        "RETURN n.nodeId AS nodeId"
    )

    successCount = 0
    now = datetime.now(timezone.utc)

    for i in range(0, len(technologies), batchSize):
        batch = technologies[i : i + batchSize]
        paramsList = []
        for t in batch:
            props = {k: v for k, v in t.items() if v is not None}
            props["updatedAt"] = now.isoformat()
            paramsList.append({"nodeId": t["nodeId"], "props": props})

        try:
            affected = await neo4jClient.runMany(cypher, paramsList)
            successCount += affected
            logger.info("technologiesBatchInit", batchIndex=i // batchSize, count=affected)
        except Exception as exc:
            logger.error("technologiesBatchInitFailed", batchIndex=i // batchSize, error=str(exc))

    logger.info("technologiesInitDone", total=successCount, expected=len(technologies))
    return successCount


def getTechnologyByNodeId(nodeId: str) -> Optional[Dict]:
    """按 nodeId 查询技术数据。"""
    for t in TECHNOLOGIES:
        if t["nodeId"] == nodeId:
            return dict(t)
    return None


def getTechnologiesByCategory(category: str) -> List[Dict]:
    """按类别查询技术列表。"""
    return [t for t in TECHNOLOGIES if t.get("category") == category]


def getTechnologyChain(nodeId: str) -> List[Dict]:
    """
    获取技术演进链（向前追溯+向后延伸）。

    Args:
        nodeId: 起始技术 nodeId

    Returns:
        List[Dict]: 技术链（按时间顺序）
    """
    chain: List[Dict] = []
    visited = set()

    # 向前追溯
    current = getTechnologyByNodeId(nodeId)
    while current and current["nodeId"] not in visited:
        chain.insert(0, current)
        visited.add(current["nodeId"])
        if current.get("predecessor"):
            current = getTechnologyByNodeId(current["predecessor"])
        else:
            break

    # 向后延伸
    current = getTechnologyByNodeId(nodeId)
    while current and current.get("successor"):
        successorId = current["successor"]
        if successorId in visited:
            break
        successor = getTechnologyByNodeId(successorId)
        if successor:
            chain.append(successor)
            visited.add(successorId)
            current = successor
        else:
            break

    return chain


def getTechnologyCount() -> int:
    """返回技术总数。"""
    return len(TECHNOLOGIES)
