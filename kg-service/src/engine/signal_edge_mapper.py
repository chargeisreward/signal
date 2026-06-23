"""
KG Service — 信号到边映射引擎模块。

将 S3 信号映射到 KG 边，规则：
  - supply 信号 → SUPPLIED_BY 边（根据 signal.company 和 signal.metric 匹配 Product 节点）
  - demand 信号 → DRIVES 边（根据 signal.metric 匹配 Metric 节点）
  - tech 信号 → USES_TECH 边（根据 signal.entities 中的技术名匹配 Technology 节点）
  - pricing 信号 → DRIVES 边（根据 signal.metric 匹配 Market 节点的价格属性）
  - policy 信号 → IMPACTS 边（根据 signal.entities 中的公司/地区匹配节点）

映射流程：
  1. 根据 signalType 选择映射规则
  2. 根据 signal.company/metric/entities 查询匹配的节点
  3. 查询节点间的边
  4. 将信号添加到边的 supportingSignals
  5. 返回受影响的边列表

设计要点：
  - 模糊匹配（关键词相似度）
  - 多对多映射（一个信号可影响多条边）
  - 映射日志记录（写入 signal_edge_mappings 表）
"""

import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import structlog

from src.config import settings
from src.db.neo4j_client import neo4jClient

logger = structlog.get_logger(__name__)


# =============================================================================
# 信号到边类型映射规则
# =============================================================================
SIGNAL_TO_EDGE_MAPPING: Dict[str, Dict[str, Any]] = {
    "supply": {
        "edgeType": "SUPPLIED_BY",
        "nodeCategories": ["Product"],
        "description": "供应信号映射到产品间供应关系",
        "defaultDirection": "constraint",
    },
    "demand": {
        "edgeType": "DRIVES",
        "nodeCategories": ["Metric"],
        "description": "需求信号映射到指标驱动关系",
        "defaultDirection": "positive",
    },
    "tech": {
        "edgeType": "USES_TECH",
        "nodeCategories": ["Product", "Technology"],
        "description": "技术信号映射到产品-技术使用关系",
        "defaultDirection": "enabler",
    },
    "pricing": {
        "edgeType": "DRIVES",
        "nodeCategories": ["Metric", "Market"],
        "description": "价格信号映射到指标驱动关系",
        "defaultDirection": "positive",
    },
    "policy": {
        "edgeType": "IMPACTS",
        "nodeCategories": ["Company", "Product", "Region"],
        "description": "政策信号映射到事件影响关系",
        "defaultDirection": "neutral",
    },
    "capacity": {
        "edgeType": "DRIVES",
        "nodeCategories": ["Metric"],
        "description": "产能信号映射到指标驱动关系",
        "defaultDirection": "constraint",
    },
    "inventory": {
        "edgeType": "DRIVES",
        "nodeCategories": ["Metric"],
        "description": "库存信号映射到指标驱动关系",
        "defaultDirection": "negative",
    },
    "capex": {
        "edgeType": "DRIVES",
        "nodeCategories": ["Metric"],
        "description": "资本开支信号映射到指标驱动关系",
        "defaultDirection": "positive",
    },
}


# =============================================================================
# 关键词到节点 ID 的映射表（用于快速匹配）
# =============================================================================
# 公司名关键词 → 公司 nodeId
COMPANY_KEYWORD_MAP: Dict[str, str] = {
    "nvidia": "co_nvidia", "nvda": "co_nvidia",
    "amd": "co_amd",
    "broadcom": "co_broadcom", "avgo": "co_broadcom",
    "marvell": "co_marvell", "mrvl": "co_marvell",
    "intel": "co_intel", "intc": "co_intel",
    "micron": "co_micron", "mu": "co_micron",
    "microsoft": "co_microsoft", "msft": "co_microsoft", "azure": "co_microsoft",
    "amazon": "co_amazon", "amzn": "co_amazon", "aws": "co_amazon",
    "google": "co_google", "googl": "co_google", "gcp": "co_google",
    "meta": "co_meta", "facebook": "co_meta",
    "oracle": "co_oracle", "orcl": "co_oracle",
    "tsmc": "co_tsmc", "台积电": "co_tsmc",
    "ase": "co_ase", "日月光": "co_ase",
    "mediatek": "co_mtk", "联发科": "co_mtk",
    "sk hynix": "co_skhynix", "skhynix": "co_skhynix", "海力士": "co_skhynix",
    "samsung": "co_samsung", "三星": "co_samsung",
    "tokyo electron": "co_tel", "东京电子": "co_tel",
    "shin-etsu": "co_shinetsu", "信越": "co_shinetsu",
    "jsr": "co_jsr",
    "disco": "co_disco",
    "asml": "co_asml",
    "infineon": "co_infineon",
    "stmicro": "co_st", "stmicroelectronics": "co_st",
    "smic": "co_smic", "中芯国际": "co_smic", "中芯": "co_smic",
    "haiguang": "co_haiguang", "海光": "co_haiguang",
    "cambricon": "co_cambricon", "寒武纪": "co_cambricon",
    "huawei": "co_huawei", "华为": "co_huawei",
    "foxconn": "co_foxconn", "工业富联": "co_foxconn",
    "inspur": "co_inspur", "浪潮": "co_inspur",
    "中际旭创": "co_zhongji", "旭创": "co_zhongji",
    "新易盛": "co_xinyi",
    "长电科技": "co_changdian", "长电": "co_changdian",
    "通富微电": "co_tongfu", "通富": "co_tongfu",
    "长鑫存储": "co_cxmt", "长鑫": "co_cxmt", "cxmt": "co_cxmt",
    "长江存储": "co_ymtc", "ymtc": "co_ymtc",
    "海康威视": "co_hikvision", "海康": "co_hikvision",
    "紫光国微": "co_unisoc",
    "北方华创": "co_naura", "华创": "co_naura",
    "中微公司": "co_amec", "中微": "co_amec",
    "沪硅": "co_zwsy",
    "雅克科技": "co_yake", "雅克": "co_yake",
    "安集科技": "co_anji", "安集": "co_anji",
    "比亚迪": "co_byd",
    "上海微电子": "co_smee", "smee": "co_smee",
    "华天科技": "co_huatian", "华天": "co_huatian",
    "江丰电子": "co_kinglai",
    "精测电子": "co_jingce", "精测": "co_jingce",
}

# 产品名关键词 → 产品 nodeId
PRODUCT_KEYWORD_MAP: Dict[str, str] = {
    "h100": "prod_h100", "h200": "prod_h200",
    "b100": "prod_b100", "b200": "prod_b200",
    "gb200": "prod_gb200", "gb300": "prod_gb300",
    "rubin": "prod_rubin", "a100": "prod_a100",
    "l40s": "prod_l40s", "l4": "prod_l4",
    "mi300x": "prod_mi300x", "mi300": "prod_mi300a",
    "mi325x": "prod_mi325x", "mi350": "prod_mi350", "mi400": "prod_mi400",
    "ascend 910b": "prod_ascend_910b", "910b": "prod_ascend_910b",
    "ascend 910c": "prod_ascend_910c", "910c": "prod_ascend_910c",
    "ascend 920": "prod_ascend_920", "920": "prod_ascend_920",
    "ml370": "prod_ml370", "ml590": "prod_ml590", "ml590m": "prod_ml590m",
    "dcu z100": "prod_dcu_z100", "dcu z100l": "prod_dcu_z100l",
    "tpu v5e": "prod_tpu_v5e", "tpu v5p": "prod_tpu_v5p", "tpu v6": "prod_tpu_v6",
    "mtia": "prod_mtia_v1",
    "hbm2e": "prod_hbm2e", "hbm2": "prod_hbm2e",
    "hbm3": "prod_hbm3", "hbm3e": "prod_hbm3e",
    "hbm4": "prod_hbm4", "hbm4e": "prod_hbm4e",
    "cowos": "prod_cowos", "cowos-s": "prod_cowos_s",
    "cowos-r": "prod_cowos_r", "cowos-l": "prod_cowos_l",
    "soic": "prod_soic", "xdfoi": "prod_xdfoi",
    "foveros": "prod_foveros",
    "800g": "prod_800g_fr", "1.6t": "prod_1_6t_fr",
    "400g": "prod_400g_fr",
    "cpo": "prod_cpo",
    "dgx": "prod_dgx_h100", "hgx": "prod_hgx_h100",
}

# 技术名关键词 → 技术 nodeId
TECH_KEYWORD_MAP: Dict[str, str] = {
    "hbm2": "tech_hbm2", "hbm2e": "tech_hbm2e",
    "hbm3": "tech_hbm3", "hbm3e": "tech_hbm3e",
    "hbm4": "tech_hbm4", "hbm4e": "tech_hbm4e",
    "7nm": "tech_7nm", "5nm": "tech_5nm", "3nm": "tech_3nm",
    "2nm": "tech_2nm", "a14": "tech_a14", "a10": "tech_a10",
    "cowos-s": "tech_cowos_s", "cowos-r": "tech_cowos_r", "cowos-l": "tech_cowos_l",
    "soic": "tech_soic", "3d ic": "tech_3d_ic",
    "foveros": "tech_foveros",
    "euv": "tech_euv", "high-na euv": "tech_high_na_euv",
    "gaa": "tech_gaa", "bspdn": "tech_bspdn",
    "transformer": "tech_transformer", "moe": "tech_moe",
    "sparse attention": "tech_sparse_attn", "mamba": "tech_mamba", "rwkv": "tech_rwkv",
    "100g ethernet": "tech_eth_100g", "400g ethernet": "tech_eth_400g",
    "800g ethernet": "tech_eth_800g", "1.6t ethernet": "tech_eth_1_6t",
    "co-packaged optics": "tech_cpo",
}

# 指标名关键词 → 指标 nodeId
METRIC_KEYWORD_MAP: Dict[str, str] = {
    "hbm 产能": "met_hbm_capacity", "hbm产能": "met_hbm_capacity", "hbm capacity": "met_hbm_capacity",
    "hbm 需求": "met_hbm_demand", "hbm需求": "met_hbm_demand", "hbm demand": "met_hbm_demand",
    "gpu 出货": "met_gpu_supply", "gpu出货": "met_gpu_supply", "gpu supply": "met_gpu_supply",
    "gpu 需求": "met_gpu_demand", "gpu需求": "met_gpu_demand", "gpu demand": "met_gpu_demand",
    "云资本": "met_cloud_capex", "cloud capex": "met_cloud_capex", "capex": "met_cloud_capex",
    "token 供给": "met_token_supply", "token供给": "met_token_supply", "token supply": "met_token_supply",
    "token 需求": "met_token_demand", "token需求": "met_token_demand", "token demand": "met_token_demand",
    "gpu 价格": "met_gpu_price", "gpu价格": "met_gpu_price", "gpu price": "met_gpu_price",
    "hbm 价格": "met_hbm_price", "hbm价格": "met_hbm_price", "hbm price": "met_hbm_price",
    "推理价格": "met_inference_price", "inference price": "met_inference_price",
    "cowos 产能": "met_cowos_capacity", "cowos产能": "met_cowos_capacity",
    "cowos 需求": "met_cowos_demand", "cowos需求": "met_cowos_demand",
}


# =============================================================================
# 信号到边映射器
# =============================================================================
class SignalEdgeMapper:
    """
    信号到边映射器。

    将 S3 信号映射到 KG 边，并更新边的 supportingSignals。

    使用方式：
        mapper = SignalEdgeMapper()
        result = await mapper.mapSignalToEdges(signal, event)
    """

    def __init__(
        self,
        *,
        similarityThreshold: float = 0.70,
        maxAgeDays: int = 30,
    ):
        """
        初始化映射器。

        Args:
            similarityThreshold: 关键词匹配相似度阈值
            maxAgeDays: 信号最大有效期（天）
        """
        self.similarityThreshold = similarityThreshold
        self.maxAgeDays = maxAgeDays

    # =========================================================================
    # 主映射入口
    # =========================================================================
    async def mapSignalToEdges(
        self,
        signal: Any,
        event: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """
        将信号映射到 KG 边。

        步骤：
          1. 根据 signalType 选择映射规则
          2. 提取信号中的关键词
          3. 匹配节点 ID
          4. 查询节点间的边
          5. 将信号添加到边的 supportingSignals

        Args:
            signal: S3 信号对象（含 signalId, signalType, company, metric, direction, entities 等）
            event: 关联事件（可选）

        Returns:
            Dict: 映射结果（含受影响的边列表）
        """
        signalType = getattr(signal, "signalType", "") or ""
        mappingRule = SIGNAL_TO_EDGE_MAPPING.get(signalType)

        if not mappingRule:
            logger.info("noMappingRule", signalType=signalType, signalId=getattr(signal, "signalId", ""))
            return {
                "signalId": getattr(signal, "signalId", ""),
                "signalType": signalType,
                "edges": [],
                "edgesUpdated": 0,
                "reason": "no_mapping_rule",
            }

        edgeType = mappingRule["edgeType"]
        defaultDirection = mappingRule["defaultDirection"]

        # 1. 提取关键词
        keywords = self._extractKeywords(signal)

        # 2. 匹配节点
        matchedNodes = self._matchNodes(keywords, mappingRule["nodeCategories"])

        if not matchedNodes:
            logger.info("noMatchedNodes", signalId=getattr(signal, "signalId", ""), keywords=keywords)
            return {
                "signalId": getattr(signal, "signalId", ""),
                "signalType": signalType,
                "edges": [],
                "edgesUpdated": 0,
                "reason": "no_matched_nodes",
                "keywords": keywords,
            }

        # 3. 查询节点间的边
        edges = await self._findEdgesBetweenNodes(matchedNodes, edgeType)

        # 4. 将信号添加到边的 supportingSignals
        updatedEdges: List[Dict[str, Any]] = []
        for edge in edges:
            try:
                await self._addSignalToEdge(edge, signal, defaultDirection)
                updatedEdges.append({
                    "fromNode": edge["fromNode"],
                    "toNode": edge["toNode"],
                    "edgeType": edge["type"],
                })
            except Exception as exc:
                logger.error("addSignalToEdgeFailed", edge=edge, error=str(exc))

        # 5. 如果有事件，创建 IMPACTS 边
        if event and updatedEdges:
            await self._createImpactsEdges(event, matchedNodes)

        result = {
            "signalId": getattr(signal, "signalId", ""),
            "signalType": signalType,
            "edgeType": edgeType,
            "matchedNodes": matchedNodes,
            "edges": updatedEdges,
            "edgesUpdated": len(updatedEdges),
            "keywords": keywords,
        }

        logger.info(
            "signalMapped",
            signalId=result["signalId"],
            signalType=signalType,
            edgesUpdated=result["edgesUpdated"],
        )

        return result

    # =========================================================================
    # 关键词提取与节点匹配
    # =========================================================================
    def _extractKeywords(self, signal: Any) -> List[str]:
        """
        从信号中提取关键词。

        提取来源：
          - signal.company
          - signal.metric
          - signal.entities
          - signal.meta 中的产品/技术名

        Args:
            signal: 信号对象

        Returns:
            List[str]: 关键词列表（小写）
        """
        keywords: List[str] = []

        company = getattr(signal, "company", None)
        if company:
            keywords.append(company.lower())

        metric = getattr(signal, "metric", None)
        if metric:
            keywords.append(metric.lower())

        entities = getattr(signal, "entities", []) or []
        for entity in entities:
            if entity:
                keywords.append(entity.lower())

        meta = getattr(signal, "meta", {}) or {}
        for key in ["product", "technology", "facility", "market"]:
            value = meta.get(key)
            if value:
                if isinstance(value, str):
                    keywords.append(value.lower())
                elif isinstance(value, list):
                    keywords.extend(v.lower() for v in value if v)

        return keywords

    def _matchNodes(
        self,
        keywords: List[str],
        nodeCategories: List[str],
    ) -> List[Dict[str, str]]:
        """
        根据关键词匹配节点。

        Args:
            keywords: 关键词列表
            nodeCategories: 目标节点类别

        Returns:
            List[Dict]: 匹配的节点列表 [{nodeId, label, matchedBy}]
        """
        matched: List[Dict[str, str]] = []
        seenNodeIds = set()

        for keyword in keywords:
            if not keyword:
                continue

            # 公司匹配
            if "Company" in nodeCategories:
                nodeId = self._matchByKeyword(keyword, COMPANY_KEYWORD_MAP)
                if nodeId and nodeId not in seenNodeIds:
                    matched.append({"nodeId": nodeId, "label": "Company", "matchedBy": keyword})
                    seenNodeIds.add(nodeId)

            # 产品匹配
            if "Product" in nodeCategories:
                nodeId = self._matchByKeyword(keyword, PRODUCT_KEYWORD_MAP)
                if nodeId and nodeId not in seenNodeIds:
                    matched.append({"nodeId": nodeId, "label": "Product", "matchedBy": keyword})
                    seenNodeIds.add(nodeId)

            # 技术匹配
            if "Technology" in nodeCategories:
                nodeId = self._matchByKeyword(keyword, TECH_KEYWORD_MAP)
                if nodeId and nodeId not in seenNodeIds:
                    matched.append({"nodeId": nodeId, "label": "Technology", "matchedBy": keyword})
                    seenNodeIds.add(nodeId)

            # 指标匹配
            if "Metric" in nodeCategories:
                nodeId = self._matchByKeyword(keyword, METRIC_KEYWORD_MAP)
                if nodeId and nodeId not in seenNodeIds:
                    matched.append({"nodeId": nodeId, "label": "Metric", "matchedBy": keyword})
                    seenNodeIds.add(nodeId)

            # 市场匹配（基于产品类别推断）
            if "Market" in nodeCategories:
                marketId = self._inferMarketFromKeyword(keyword)
                if marketId and marketId not in seenNodeIds:
                    matched.append({"nodeId": marketId, "label": "Market", "matchedBy": keyword})
                    seenNodeIds.add(marketId)

            # 区域匹配
            if "Region" in nodeCategories:
                regionId = self._inferRegionFromKeyword(keyword)
                if regionId and regionId not in seenNodeIds:
                    matched.append({"nodeId": regionId, "label": "Region", "matchedBy": keyword})
                    seenNodeIds.add(regionId)

        return matched

    def _matchByKeyword(self, keyword: str, mapping: Dict[str, str]) -> Optional[str]:
        """
        通过关键词在映射表中匹配。

        匹配策略：
          1. 精确匹配
          2. 关键词包含映射表的 key
          3. 映射表的 key 包含关键词

        Args:
            keyword: 待匹配关键词
            mapping: 映射表

        Returns:
            Optional[str]: 匹配的 nodeId，未匹配返回 None
        """
        # 1. 精确匹配
        if keyword in mapping:
            return mapping[keyword]

        # 2. 关键词包含映射表的 key
        for key, nodeId in mapping.items():
            if key in keyword:
                return nodeId

        # 3. 映射表的 key 包含关键词（仅当关键词长度 >= 3）
        if len(keyword) >= 3:
            for key, nodeId in mapping.items():
                if keyword in key:
                    return nodeId

        return None

    def _inferMarketFromKeyword(self, keyword: str) -> Optional[str]:
        """从关键词推断市场节点。"""
        marketMap = {
            "gpu": "mkt_gpu",
            "hbm": "mkt_hbm",
            "memory": "mkt_hbm",
            "packaging": "mkt_packaging",
            "cowos": "mkt_packaging",
            "server": "mkt_server",
            "optical": "mkt_optical",
            "光模块": "mkt_optical",
            "foundry": "mkt_foundry",
            "代工": "mkt_foundry",
            "token": "mkt_token",
            "cloud capex": "mkt_cloud_capex",
            "云资本": "mkt_cloud_capex",
        }
        return self._matchByKeyword(keyword, marketMap)

    def _inferRegionFromKeyword(self, keyword: str) -> Optional[str]:
        """从关键词推断区域节点。"""
        regionMap = {
            "us": "reg_us", "usa": "reg_us", "america": "reg_us", "美国": "reg_us",
            "cn": "reg_cn", "china": "reg_cn", "中国": "reg_cn",
            "tw": "reg_tw", "taiwan": "reg_tw", "台湾": "reg_tw",
            "kr": "reg_kr", "korea": "reg_kr", "韩国": "reg_kr",
            "jp": "reg_jp", "japan": "reg_jp", "日本": "reg_jp",
            "eu": "reg_eu", "europe": "reg_eu", "欧洲": "reg_eu",
        }
        return self._matchByKeyword(keyword, regionMap)

    # =========================================================================
    # 边查询与更新
    # =========================================================================
    async def _findEdgesBetweenNodes(
        self,
        nodes: List[Dict[str, str]],
        edgeType: str,
    ) -> List[Dict[str, Any]]:
        """
        查询节点间的边。

        Args:
            nodes: 节点列表
            edgeType: 边类型

        Returns:
            List[Dict]: 边列表
        """
        if len(nodes) < 2:
            return []

        edges: List[Dict[str, Any]] = []
        nodeIds = [n["nodeId"] for n in nodes]

        # 查询任意两个节点间的指定类型边
        cypher = (
            f"MATCH (a)-[r:{edgeType}]->(b) "
            "WHERE a.nodeId IN $nodeIds AND b.nodeId IN $nodeIds "
            "AND a.nodeId <> b.nodeId "
            "RETURN a.nodeId AS fromNode, b.nodeId AS toNode, "
            "type(r) AS type, properties(r) AS props"
        )

        try:
            result = await neo4jClient.run(cypher, {"nodeIds": nodeIds})
            edges = result
        except Exception as exc:
            logger.error("findEdgesFailed", edgeType=edgeType, nodeIds=nodeIds, error=str(exc))

        return edges

    async def _addSignalToEdge(
        self,
        edge: Dict[str, Any],
        signal: Any,
        defaultDirection: str,
    ) -> None:
        """
        将信号添加到边的 supportingSignals。

        Args:
            edge: 边数据
            signal: 信号对象
            defaultDirection: 默认方向
        """
        fromNode = edge["fromNode"]
        toNode = edge["toNode"]
        edgeType = edge["type"]

        # 构建信号摘要
        signalSummary = {
            "signalId": getattr(signal, "signalId", ""),
            "effectiveWeight": getattr(signal, "effectiveWeight", 0.0) or 0.0,
            "compositeScore": getattr(signal, "compositeScore", 0.0) or 0.0,
            "direction": getattr(signal, "direction", defaultDirection) or defaultDirection,
            "timestamp": getattr(signal, "timestamp", None),
        }

        # 查询当前 supportingSignals
        currentProps = edge.get("props", {})
        currentSignals = currentProps.get("supportingSignals", [])

        # 去重添加
        existingIds = {s.get("signalId") for s in currentSignals if isinstance(s, dict)}
        if signalSummary["signalId"] not in existingIds:
            currentSignals.append(signalSummary)

        # 限制 supportingSignals 最大长度（避免边属性过大）
        if len(currentSignals) > 50:
            currentSignals = currentSignals[-50:]

        # 更新边
        now = datetime.now(timezone.utc).isoformat()
        cypher = (
            f"MATCH (a)-[r:{edgeType}]->(b) "
            "WHERE a.nodeId = $fromNode AND b.nodeId = $toNode "
            "SET r.supportingSignals = $signals, r.lastSignalAt = $now, r.updatedAt = $now "
            "RETURN r"
        )

        await neo4jClient.run(cypher, {
            "fromNode": fromNode,
            "toNode": toNode,
            "signals": currentSignals,
            "now": now,
        })

    async def _createImpactsEdges(
        self,
        event: Any,
        nodes: List[Dict[str, str]],
    ) -> None:
        """
        为事件创建 IMPACTS 边。

        Args:
            event: 事件对象
            nodes: 受影响节点列表
        """
        eventId = getattr(event, "eventId", "")
        if not eventId:
            return

        eventNodeId = f"evt_{eventId}"
        now = datetime.now(timezone.utc).isoformat()

        for node in nodes:
            nodeId = node["nodeId"]
            if nodeId == eventNodeId:
                continue

            cypher = (
                "MATCH (e:Event {nodeId: $eventNodeId}) "
                f"MATCH (n {{nodeId: $nodeId}}) "
                "MERGE (e)-[r:IMPACTS]->(n) "
                "SET r.baseWeight = COALESCE(r.baseWeight, 0.60), "
                "    r.dynamicWeight = COALESCE(r.dynamicWeight, r.baseWeight), "
                "    r.updatedAt = COALESCE(r.updatedAt, datetime()), "
                "    r.createdAt = COALESCE(r.createdAt, datetime()) "
                "RETURN r"
            )

            try:
                await neo4jClient.run(cypher, {
                    "eventNodeId": eventNodeId,
                    "nodeId": nodeId,
                })
            except Exception as exc:
                logger.error("createImpactsEdgeFailed", eventNodeId=eventNodeId, nodeId=nodeId, error=str(exc))

    # =========================================================================
    # 查询接口
    # =========================================================================
    async def findEdgesByEvent(self, eventId: str) -> List[Dict[str, Any]]:
        """
        查询与事件相关的所有边。

        Args:
            eventId: 事件 ID

        Returns:
            List[Dict]: 边列表
        """
        eventNodeId = f"evt_{eventId}"
        cypher = (
            "MATCH (e:Event {nodeId: $eventNodeId})-[r]->(n) "
            "RETURN e.nodeId AS fromNode, n.nodeId AS toNode, "
            "type(r) AS type, properties(r) AS props"
        )
        return await neo4jClient.run(cypher, {"eventNodeId": eventNodeId})

    async def findEdgesBySignal(self, signalId: str) -> List[Dict[str, Any]]:
        """
        查询包含指定信号的边。

        Args:
            signalId: 信号 ID

        Returns:
            List[Dict]: 边列表
        """
        cypher = (
            "MATCH (a)-[r]->(b) "
            "WHERE ANY(s IN r.supportingSignals WHERE s.signalId = $signalId) "
            "RETURN a.nodeId AS fromNode, b.nodeId AS toNode, "
            "type(r) AS type, properties(r) AS props"
        )
        return await neo4jClient.run(cypher, {"signalId": signalId})

    def getMappingRules(self) -> Dict[str, Any]:
        """获取映射规则。"""
        return {
            signalType: {
                "edgeType": rule["edgeType"],
                "nodeCategories": rule["nodeCategories"],
                "description": rule["description"],
                "defaultDirection": rule["defaultDirection"],
            }
            for signalType, rule in SIGNAL_TO_EDGE_MAPPING.items()
        }


# =============================================================================
# 全局映射器单例
# =============================================================================
signalEdgeMapper = SignalEdgeMapper(
    similarityThreshold=settings.signalEdgeSimilarityThreshold,
    maxAgeDays=settings.signalEdgeMaxAgeDays,
)
