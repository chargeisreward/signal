"""
KG Service — 公司节点初始化模块。

定义 50 个核心 AI 算力产业公司节点，覆盖：
  - 美国：NVIDIA, AMD, Broadcom, Marvell, Intel, Micron, Microsoft, Amazon, Google, Meta, Oracle, IBM
  - 台湾：TSMC, ASE, 联发科, 日月光
  - 韩国：SK Hynix, Samsung
  - 日本：东京电子, 信越化学, JSR, 迪斯科
  - 欧洲：ASML, Infineon, ST, SAP
  - 中国：中芯国际, 海光信息, 寒武纪, 华为, 工业富联, 中际旭创, 新易盛, 长电科技, 通富微电, 长鑫存储, 长江存储, 海康威视, 紫光国微, 北方华创, 中微公司, 沪硅产业, 雅克科技, 安集科技, 沪硅产业

提供：
  - COMPANIES: 公司节点数据列表
  - initCompanies(): 异步初始化公司节点到 Neo4j
  - getCompanyByNodeId(): 按 nodeId 查询
"""

from datetime import datetime, timezone
from typing import Dict, List, Optional

import structlog

from src.db.neo4j_client import neo4jClient
from src.models.node_models import CompanyNode, buildMergeNodeCypher

logger = structlog.get_logger(__name__)


# =============================================================================
# 50 个核心公司节点
# =============================================================================
COMPANIES: List[Dict] = [
    # ---- 美国（12 个）----
    {"nodeId": "co_nvidia", "name": "NVIDIA", "ticker": "NVDA", "region": "US", "sector": "AI Chips", "companyType": "fabless", "marketCap": 3800000000000, "tier": 1, "tags": ["GPU", "AI", "datacenter"], "description": "AI 加速器龙头"},
    {"nodeId": "co_amd", "name": "AMD", "ticker": "AMD", "region": "US", "sector": "AI Chips", "companyType": "fabless", "marketCap": 280000000000, "tier": 1, "tags": ["GPU", "CPU", "AI"], "description": "CPU+GPU 双线 AI 芯片"},
    {"nodeId": "co_broadcom", "name": "Broadcom", "ticker": "AVGO", "region": "US", "sector": "Semiconductors", "companyType": "fabless", "marketCap": 800000000000, "tier": 1, "tags": ["networking", "custom silicon", "AI"], "description": "网络芯片与定制 ASIC"},
    {"nodeId": "co_marvell", "name": "Marvell", "ticker": "MRVL", "region": "US", "sector": "Semiconductors", "companyType": "fabless", "marketCap": 60000000000, "tier": 2, "tags": ["networking", "custom silicon"], "description": "数据中心定制芯片"},
    {"nodeId": "co_intel", "name": "Intel", "ticker": "INTC", "region": "US", "sector": "Semiconductors", "companyType": "idm", "marketCap": 100000000000, "tier": 2, "tags": ["CPU", "foundry", "AI"], "description": "IDM 模式，转型代工"},
    {"nodeId": "co_micron", "name": "Micron", "ticker": "MU", "region": "US", "sector": "Memory", "companyType": "memory", "marketCap": 110000000000, "tier": 1, "tags": ["DRAM", "HBM", "NAND"], "description": "美国存储芯片龙头，HBM 三大供应商之一"},
    {"nodeId": "co_microsoft", "name": "Microsoft", "ticker": "MSFT", "region": "US", "sector": "Cloud", "companyType": "cloud", "marketCap": 3300000000000, "tier": 1, "tags": ["Azure", "OpenAI", "cloud"], "description": "Azure 云+OpenAI 合作"},
    {"nodeId": "co_amazon", "name": "Amazon AWS", "ticker": "AMZN", "region": "US", "sector": "Cloud", "companyType": "cloud", "marketCap": 2300000000000, "tier": 1, "tags": ["AWS", "Anthropic", "cloud"], "description": "AWS 云+Anthropic 投资"},
    {"nodeId": "co_google", "name": "Google", "ticker": "GOOGL", "region": "US", "sector": "Cloud", "companyType": "cloud", "marketCap": 2500000000000, "tier": 1, "tags": ["GCP", "TPU", "Gemini"], "description": "TPU 自研+Gemini 模型"},
    {"nodeId": "co_meta", "name": "Meta", "ticker": "META", "region": "US", "sector": "Cloud", "companyType": "cloud", "marketCap": 1500000000000, "tier": 1, "tags": ["MTIA", "Llama", "datacenter"], "description": "Meta 自研 AI 芯片+Llama 模型"},
    {"nodeId": "co_oracle", "name": "Oracle", "ticker": "ORCL", "region": "US", "sector": "Cloud", "companyType": "cloud", "marketCap": 400000000000, "tier": 2, "tags": ["OCI", "database"], "description": "OCI 云+数据库"},
    {"nodeId": "co_ibm", "name": "IBM", "ticker": "IBM", "region": "US", "sector": "IT Services", "companyType": "other", "marketCap": 200000000000, "tier": 3, "tags": ["watsonx", "hybrid cloud"], "description": "企业 AI+混合云"},

    # ---- 台湾（4 个）----
    {"nodeId": "co_tsmc", "name": "TSMC", "ticker": "TSM", "region": "TW", "sector": "Foundry", "companyType": "foundry", "marketCap": 900000000000, "tier": 1, "tags": ["foundry", "3nm", "2nm", "CoWoS"], "description": "全球最大晶圆代工厂"},
    {"nodeId": "co_ase", "name": "ASE Group", "ticker": "ASX", "region": "TW", "sector": "Packaging", "companyType": "packaging", "marketCap": 20000000000, "tier": 2, "tags": ["packaging", "OSAT"], "description": "全球最大 OSAT"},
    {"nodeId": "co_mtk", "name": "MediaTek", "ticker": "2454.TW", "region": "TW", "sector": "AI Chips", "companyType": "fabless", "marketCap": 70000000000, "tier": 2, "tags": ["edge AI", "SoC"], "description": "边缘 AI 芯片"},
    {"nodeId": "co_spil", "name": "Siliconware Precision", "ticker": "2325.TW", "region": "TW", "sector": "Packaging", "companyType": "packaging", "marketCap": 15000000000, "tier": 3, "tags": ["packaging", "OSAT"], "description": "台湾 OSAT"},

    # ---- 韩国（2 个）----
    {"nodeId": "co_skhynix", "name": "SK Hynix", "ticker": "000660.KS", "region": "KR", "sector": "Memory", "companyType": "memory", "marketCap": 130000000000, "tier": 1, "tags": ["HBM", "DRAM", "NAND"], "description": "HBM 全球龙头"},
    {"nodeId": "co_samsung", "name": "Samsung Electronics", "ticker": "005930.KS", "region": "KR", "sector": "Memory", "companyType": "idm", "marketCap": 400000000000, "tier": 1, "tags": ["HBM", "DRAM", "foundry"], "description": "存储+代工 IDM"},

    # ---- 日本（4 个）----
    {"nodeId": "co_tel", "name": "Tokyo Electron", "ticker": "8035.T", "region": "JP", "sector": "Equipment", "companyType": "equipment", "marketCap": 100000000000, "tier": 1, "tags": ["equipment", "etch", "CVD"], "description": "半导体设备龙头"},
    {"nodeId": "co_shinetsu", "name": "Shin-Etsu Chemical", "ticker": "4063.T", "region": "JP", "sector": "Materials", "companyType": "material", "marketCap": 70000000000, "tier": 1, "tags": ["silicon wafer", "photoresist"], "description": "硅晶圆+光刻胶龙头"},
    {"nodeId": "co_jsr", "name": "JSR Corporation", "ticker": "4189.T", "region": "JP", "sector": "Materials", "companyType": "material", "marketCap": 6000000000, "tier": 2, "tags": ["photoresist", "EUV"], "description": "光刻胶供应商"},
    {"nodeId": "co_disco", "name": "Disco Corporation", "ticker": "6146.T", "region": "JP", "sector": "Equipment", "companyType": "equipment", "marketCap": 30000000000, "tier": 2, "tags": ["dicing", "grinding"], "description": "切割研磨设备"},

    # ---- 欧洲（3 个）----
    {"nodeId": "co_asml", "name": "ASML", "ticker": "ASML", "region": "EU", "sector": "Equipment", "companyType": "equipment", "marketCap": 280000000000, "tier": 1, "tags": ["EUV", "DUV", "lithography"], "description": "EUV 光刻机垄断"},
    {"nodeId": "co_infineon", "name": "Infineon", "ticker": "IFX.DE", "region": "EU", "sector": "Automotive", "companyType": "idm", "marketCap": 50000000000, "tier": 2, "tags": ["automotive", "power"], "description": "汽车半导体"},
    {"nodeId": "co_st", "name": "STMicroelectronics", "ticker": "STM", "region": "EU", "sector": "Semiconductors", "companyType": "idm", "marketCap": 25000000000, "tier": 2, "tags": ["MCU", "automotive"], "description": "MCU+汽车芯片"},

    # ---- 中国（25 个）----
    {"nodeId": "co_smic", "name": "中芯国际", "ticker": "688981.SH", "region": "CN", "sector": "Foundry", "companyType": "foundry", "marketCap": 60000000000, "tier": 1, "tags": ["foundry", "14nm", "28nm"], "description": "中国大陆最大代工厂"},
    {"nodeId": "co_haiguang", "name": "海光信息", "ticker": "688041.SH", "region": "CN", "sector": "AI Chips", "companyType": "fabless", "marketCap": 30000000000, "tier": 1, "tags": ["CPU", "DCU", "server"], "description": "国产 CPU/DCU 龙头"},
    {"nodeId": "co_cambricon", "name": "寒武纪", "ticker": "688256.SH", "region": "CN", "sector": "AI Chips", "companyType": "fabless", "marketCap": 25000000000, "tier": 1, "tags": ["AI chip", "training", "inference"], "description": "国产 AI 训练/推理芯片"},
    {"nodeId": "co_huawei", "name": "华为", "ticker": "private", "region": "CN", "sector": "AI Chips", "companyType": "idm", "marketCap": None, "tier": 1, "tags": ["Ascend", "Kirin", "cloud"], "description": "昇腾 AI 芯片+华为云"},
    {"nodeId": "co_foxconn", "name": "工业富联", "ticker": "601138.SH", "region": "CN", "sector": "Manufacturing", "companyType": "manufacturing", "marketCap": 40000000000, "tier": 1, "tags": ["AI server", "manufacturing"], "description": "AI 服务器代工龙头"},
    {"nodeId": "co_inspur", "name": "浪潮信息", "ticker": "000977.SZ", "region": "CN", "sector": "Manufacturing", "companyType": "manufacturing", "marketCap": 30000000000, "tier": 2, "tags": ["AI server"], "description": "国产 AI 服务器"},
    {"nodeId": "co_zhongji", "name": "中际旭创", "ticker": "300308.SZ", "region": "CN", "sector": "Optical", "companyType": "optical", "marketCap": 15000000000, "tier": 1, "tags": ["800G", "1.6T", "optical module"], "description": "全球光模块龙头"},
    {"nodeId": "co_xinyi", "name": "新易盛", "ticker": "300502.SZ", "region": "CN", "sector": "Optical", "companyType": "optical", "marketCap": 8000000000, "tier": 2, "tags": ["800G", "optical module"], "description": "光模块供应商"},
    {"nodeId": "co_changdian", "name": "长电科技", "ticker": "600584.SH", "region": "CN", "sector": "Packaging", "companyType": "packaging", "marketCap": 8000000000, "tier": 1, "tags": ["packaging", "XDFOI", "OSAT"], "description": "中国大陆最大 OSAT"},
    {"nodeId": "co_tongfu", "name": "通富微电", "ticker": "002156.SZ", "region": "CN", "sector": "Packaging", "companyType": "packaging", "marketCap": 4000000000, "tier": 2, "tags": ["packaging", "2.5D", "3D"], "description": "AMD 封测合作伙伴"},
    {"nodeId": "co_cxmt", "name": "长鑫存储", "ticker": "private", "region": "CN", "sector": "Memory", "companyType": "memory", "marketCap": None, "tier": 2, "tags": ["DRAM", "HBM"], "description": "国产 DRAM 龙头"},
    {"nodeId": "co_ymtc", "name": "长江存储", "ticker": "private", "region": "CN", "sector": "Memory", "companyType": "memory", "marketCap": None, "tier": 2, "tags": ["3D NAND", "stacked"], "description": "国产 3D NAND 龙头"},
    {"nodeId": "co_hikvision", "name": "海康威视", "ticker": "002415.SZ", "region": "CN", "sector": "AI Chips", "companyType": "fabless", "marketCap": 30000000000, "tier": 3, "tags": ["edge AI", "SoC"], "description": "边缘 AI+安防"},
    {"nodeId": "co_unisoc", "name": "紫光国微", "ticker": "002049.SZ", "region": "CN", "sector": "AI Chips", "companyType": "fabless", "marketCap": 25000000000, "tier": 3, "tags": ["FPGA", "smart card"], "description": "FPGA+智能卡芯片"},
    {"nodeId": "co_naura", "name": "北方华创", "ticker": "002371.SZ", "region": "CN", "sector": "Equipment", "companyType": "equipment", "marketCap": 20000000000, "tier": 1, "tags": ["etch", "CVD", "PVD"], "description": "国产半导体设备龙头"},
    {"nodeId": "co_amec", "name": "中微公司", "ticker": "688012.SH", "region": "CN", "sector": "Equipment", "companyType": "equipment", "marketCap": 15000000000, "tier": 1, "tags": ["etch", "CCP"], "description": "国产刻蚀设备龙头"},
    {"nodeId": "co_zwsy", "name": "沪硅产业", "ticker": "688126.SH", "region": "CN", "sector": "Materials", "companyType": "material", "marketCap": 8000000000, "tier": 3, "tags": ["silicon wafer", "300mm"], "description": "国产 300mm 硅片"},
    {"nodeId": "co_yake", "name": "雅克科技", "ticker": "002409.SZ", "region": "CN", "sector": "Materials", "companyType": "material", "marketCap": 20000000000, "tier": 3, "tags": ["photoresist", "precursor"], "description": "光刻胶+前驱体"},
    {"nodeId": "co_anji", "name": "安集科技", "ticker": "688019.SH", "region": "CN", "sector": "Materials", "companyType": "material", "marketCap": 15000000000, "tier": 3, "tags": ["CMP", "slurry"], "description": "国产 CMP 抛光液"},
    {"nodeId": "co_byd", "name": "比亚迪半导体", "ticker": "private", "region": "CN", "sector": "Automotive", "companyType": "idm", "marketCap": None, "tier": 3, "tags": ["IGBT", "SiC"], "description": "车规功率半导体"},
    {"nodeId": "co_smee", "name": "上海微电子", "ticker": "private", "region": "CN", "sector": "Equipment", "companyType": "equipment", "marketCap": None, "tier": 2, "tags": ["lithography", "SSA"], "description": "国产光刻机"},
    {"nodeId": "co_huatian", "name": "华天科技", "ticker": "002185.SZ", "region": "CN", "sector": "Packaging", "companyType": "packaging", "marketCap": 3000000000, "tier": 3, "tags": ["packaging", "OSAT"], "description": "国产 OSAT"},
    {"nodeId": "co_kinglai", "name": "江丰电子", "ticker": "300666.SZ", "region": "CN", "sector": "Materials", "companyType": "material", "marketCap": 10000000000, "tier": 3, "tags": ["sputtering target", "titanium"], "description": "国产溅射靶材"},
    {"nodeId": "co_jingce", "name": "精测电子", "ticker": "300567.SZ", "region": "CN", "sector": "Equipment", "companyType": "equipment", "marketCap": 8000000000, "tier": 3, "tags": ["metrology", "testing"], "description": "国产量测设备"},
    {"nodeId": "co_smic_co", "name": "中芯集电", "ticker": "private", "region": "CN", "sector": "Foundry", "companyType": "foundry", "marketCap": None, "tier": 3, "tags": ["foundry", "mature node"], "description": "成熟制程代工"},
]


# =============================================================================
# 初始化函数
# =============================================================================
async def initCompanies(
    companies: Optional[List[Dict]] = None,
    *,
    batchSize: int = 50,
) -> int:
    """
    异步初始化公司节点到 Neo4j。

    使用 MERGE 语句确保幂等：已存在的节点会被更新属性，不会重复创建。

    Args:
        companies: 公司数据列表（None 使用默认 COMPANIES）
        batchSize: 批量写入大小

    Returns:
        int: 成功写入的公司数量
    """
    if companies is None:
        companies = COMPANIES

    cypher = (
        "MERGE (n:Company {nodeId: $nodeId}) "
        "SET n += $props, n.updatedAt = COALESCE(n.updatedAt, datetime()) "
        "RETURN n.nodeId AS nodeId"
    )

    successCount = 0
    now = datetime.now(timezone.utc)

    # 分批处理
    for i in range(0, len(companies), batchSize):
        batch = companies[i : i + batchSize]
        paramsList = []
        for c in batch:
            # 过滤 None 值
            props = {k: v for k, v in c.items() if v is not None}
            props["updatedAt"] = now.isoformat()
            paramsList.append({"nodeId": c["nodeId"], "props": props})

        try:
            affected = await neo4jClient.runMany(cypher, paramsList)
            successCount += affected
            logger.info("companiesBatchInit", batchIndex=i // batchSize, count=affected)
        except Exception as exc:
            logger.error("companiesBatchInitFailed", batchIndex=i // batchSize, error=str(exc))

    logger.info("companiesInitDone", total=successCount, expected=len(companies))
    return successCount


def getCompanyByNodeId(nodeId: str) -> Optional[Dict]:
    """
    按 nodeId 查询公司数据。

    Args:
        nodeId: 公司节点 ID

    Returns:
        Dict 或 None
    """
    for c in COMPANIES:
        if c["nodeId"] == nodeId:
            return dict(c)
    return None


def getCompaniesByRegion(region: str) -> List[Dict]:
    """
    按区域查询公司列表。

    Args:
        region: 区域代码 (US/CN/TW/KR/JP/EU)

    Returns:
        List[Dict]: 该区域的公司列表
    """
    return [c for c in COMPANIES if c.get("region") == region]


def getCompaniesByTier(tier: int) -> List[Dict]:
    """
    按 tier 查询公司列表。

    Args:
        tier: 产业地位 tier (1=龙头, 2=重要, 3=跟随)

    Returns:
        List[Dict]: 该 tier 的公司列表
    """
    return [c for c in COMPANIES if c.get("tier") == tier]


def getCompanyCount() -> int:
    """返回公司总数。"""
    return len(COMPANIES)
