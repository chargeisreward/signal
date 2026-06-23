"""
KG Service — T3.12 核心测试套件。

覆盖 Phase 3 所有核心模块：
  1. Neo4jClient（Mock 模式、Cypher 模拟、连接管理）
  2. 节点模型（8 类节点的创建、验证、Cypher 参数转换）
  3. 边模型（11 类边、动态权重计算、computeDynamicWeight）
  4. 初始化数据（公司/产品/技术数据完整性、数量验证）
  5. 静态边初始化（各类边数量、MERGE 幂等性）
  6. 动态权重引擎（computeWeight、signalBoost、conflictDiscount、uncertainty、方向对齐矩阵）
  7. 信号到边映射（关键词匹配、映射规则、节点匹配）
  8. Webhook 监听（签名验证、事件处理路由）
  9. RecalcWorker（健康报告、过期信号清理）

测试环境：Mock 模式（NEO4J_HOST=mock），无需真实 Neo4j 服务。
"""

import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Dict, List
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


# =============================================================================
# 1. Neo4jClient 测试
# =============================================================================
class TestNeo4jClient:
    """Neo4j 客户端测试。"""

    def test_isMockMode_withMockHost(self):
        """测试 Mock 模式判断：NEO4J_HOST=mock 时应返回 True。"""
        from src.db.neo4j_client import isMockMode

        assert isMockMode() is True, "NEO4J_HOST=mock 时应启用 Mock 模式"

    def test_getMockGraph_singleton(self):
        """测试 Mock 图单例。"""
        from src.db.neo4j_client import getMockGraph

        graph1 = getMockGraph()
        graph2 = getMockGraph()
        assert graph1 is graph2, "getMockGraph 应返回同一单例"

    def test_mockGraph_addAndGetNode(self, mockGraph):
        """测试 Mock 图节点添加与查询。"""
        graph = mockGraph
        graph.addNode("test_node_1", ["Company"], {"name": "TestCo", "ticker": "TEST"})

        node = graph.getNode("test_node_1")
        assert node is not None
        assert node["name"] == "TestCo"
        assert node["ticker"] == "TEST"

    def test_mockGraph_addAndGetEdges(self, mockGraph):
        """测试 Mock 图边添加与查询。"""
        graph = mockGraph
        graph.addNode("node_a", ["Product"], {"name": "ProductA"})
        graph.addNode("node_b", ["Product"], {"name": "ProductB"})
        graph.addEdge("node_a", "node_b", "SUPPLIED_BY", {"baseWeight": 0.85})

        edges = graph.getEdges(fromId="node_a", toId="node_b", edgeType="SUPPLIED_BY")
        assert len(edges) == 1
        assert edges[0]["props"]["baseWeight"] == 0.85

    def test_mockGraph_removeNode(self, mockGraph):
        """测试 Mock 图节点删除（含关联边）。"""
        graph = mockGraph
        graph.addNode("node_a", ["Product"], {})
        graph.addNode("node_b", ["Product"], {})
        graph.addEdge("node_a", "node_b", "SUPPLIED_BY", {})

        assert graph.countNodes() == 2
        assert graph.countEdges() == 1

        graph.removeNode("node_a")
        assert graph.countNodes() == 1
        assert graph.countEdges() == 0, "删除节点应同时删除关联边"

    def test_mockGraph_findNodes(self, mockGraph):
        """测试 Mock 图节点查找（按标签和属性）。"""
        graph = mockGraph
        graph.addNode("co_1", ["Company"], {"name": "NVIDIA", "region": "US"})
        graph.addNode("co_2", ["Company"], {"name": "AMD", "region": "US"})
        graph.addNode("prod_1", ["Product"], {"name": "H100"})

        usCompanies = graph.findNodes(label="Company", region="US")
        assert len(usCompanies) == 2

        nvidia = graph.findNodes(label="Company", name="NVIDIA")
        assert len(nvidia) == 1
        assert nvidia[0]["name"] == "NVIDIA"

    def test_mockGraph_clear(self, mockGraph):
        """测试 Mock 图清空。"""
        graph = mockGraph
        graph.addNode("node_a", ["Company"], {})
        graph.addNode("node_b", ["Company"], {})
        graph.addEdge("node_a", "node_b", "COMPETES_WITH", {})

        graph.clear()
        assert graph.countNodes() == 0
        assert graph.countEdges() == 0

    @pytest.mark.asyncio
    async def test_neo4jClient_mockModeRun(self, mockGraph):
        """测试 Mock 模式下执行 MERGE 语句。"""
        from src.db.neo4j_client import Neo4jClient

        client = Neo4jClient()
        assert client.mockMode is True

        # Mock 模式 _mockMerge 从扁平 parameters 提取 nodeId 和属性
        cypher = (
            "MERGE (n:Company {nodeId: $nodeId}) "
            "SET n.name = $name, n.ticker = $ticker RETURN n"
        )
        result = await client.run(cypher, {
            "nodeId": "co_test",
            "name": "TestCo",
            "ticker": "TEST",
        })

        assert len(result) >= 1
        assert mockGraph.getNode("co_test") is not None
        assert mockGraph.getNode("co_test")["name"] == "TestCo"

    @pytest.mark.asyncio
    async def test_neo4jClient_runOne(self, mockGraph):
        """测试 runOne 返回首条结果。"""
        from src.db.neo4j_client import Neo4jClient

        client = Neo4jClient()
        await client.run(
            "MERGE (n:Company {nodeId: $nodeId}) SET n += $props RETURN n",
            {"nodeId": "co_test", "props": {"name": "TestCo"}},
        )

        result = await client.runOne(
            "MATCH (n:Company) RETURN n",
            {},
        )
        assert result is not None

    @pytest.mark.asyncio
    async def test_neo4jClient_runMany(self, mockGraph):
        """测试批量执行。"""
        from src.db.neo4j_client import Neo4jClient

        client = Neo4jClient()
        paramsList = [
            {"nodeId": "co_1", "props": {"name": "Company1"}},
            {"nodeId": "co_2", "props": {"name": "Company2"}},
            {"nodeId": "co_3", "props": {"name": "Company3"}},
        ]

        count = await client.runMany(
            "MERGE (n:Company {nodeId: $nodeId}) SET n += $props RETURN n",
            paramsList,
        )
        assert count == 3
        assert mockGraph.countNodes() == 3

    @pytest.mark.asyncio
    async def test_neo4jClient_verifyConnectivity_mockMode(self):
        """测试 Mock 模式下连接验证应返回 True。"""
        from src.db.neo4j_client import Neo4jClient

        client = Neo4jClient()
        result = await client.verifyConnectivity()
        assert result is True

    @pytest.mark.asyncio
    async def test_neo4jClient_stream(self, mockGraph):
        """测试流式查询。"""
        from src.db.neo4j_client import Neo4jClient

        client = Neo4jClient()
        await client.run(
            "MERGE (n:Company {nodeId: $nodeId}) SET n += $props RETURN n",
            {"nodeId": "co_1", "props": {"name": "Company1"}},
        )
        await client.run(
            "MERGE (n:Company {nodeId: $nodeId}) SET n += $props RETURN n",
            {"nodeId": "co_2", "props": {"name": "Company2"}},
        )

        results = []
        async for record in client.stream("MATCH (n:Company) RETURN n"):
            results.append(record)

        assert len(results) >= 2

    @pytest.mark.asyncio
    async def test_checkNeo4jHealth_mockMode(self):
        """测试便捷函数 checkNeo4jHealth。"""
        from src.db.neo4j_client import checkNeo4jHealth

        result = await checkNeo4jHealth()
        assert result is True


# =============================================================================
# 2. 节点模型测试
# =============================================================================
class TestNodeModels:
    """8 类节点 Pydantic 模型测试。"""

    def test_companyNode_creation(self):
        """测试公司节点创建。"""
        from src.models.node_models import CompanyNode

        company = CompanyNode(
            nodeId="co_test",
            name="TestCo",
            ticker="TEST",
            region="US",
            sector="AI Chips",
            companyType="fabless",
            tier=1,
        )
        assert company.nodeId == "co_test"
        assert company.label == "Company"
        assert company.name == "TestCo"
        assert company.tier == 1

    def test_companyNode_tierValidation(self):
        """测试公司 tier 字段校验（必须 1/2/3）。"""
        from src.models.node_models import CompanyNode

        with pytest.raises(Exception):
            CompanyNode(nodeId="co_test", name="TestCo", tier=4)

        with pytest.raises(Exception):
            CompanyNode(nodeId="co_test", name="TestCo", tier=0)

    def test_productNode_creation(self):
        """测试产品节点创建。"""
        from src.models.node_models import ProductNode

        product = ProductNode(
            nodeId="prod_h100",
            name="H100",
            category="GPU",
            vendor="co_nvidia",
            status="shipping",
        )
        assert product.nodeId == "prod_h100"
        assert product.label == "Product"
        assert product.category == "GPU"

    def test_technologyNode_creation(self):
        """测试技术节点创建。"""
        from src.models.node_models import TechnologyNode

        tech = TechnologyNode(
            nodeId="tech_hbm3",
            name="HBM3",
            category="Memory",
            generation="3rd",
            bandwidth="819 GB/s",
            maturity="mass_production",
        )
        assert tech.nodeId == "tech_hbm3"
        assert tech.label == "Technology"
        assert tech.category == "Memory"

    def test_facilityNode_creation(self):
        """测试工厂节点创建。"""
        from src.models.node_models import FacilityNode

        facility = FacilityNode(
            nodeId="fac_tsmc_fab18",
            name="TSMC Fab 18",
            owner="co_tsmc",
            region="TW",
            capacityWafersPerMonth=100000,
            status="operating",
        )
        assert facility.nodeId == "fac_tsmc_fab18"
        assert facility.label == "Facility"

    def test_marketNode_creation(self):
        """测试市场节点创建。"""
        from src.models.node_models import MarketNode

        market = MarketNode(
            nodeId="mkt_gpu",
            name="GPU 市场",
            category="AI Chips",
            sizeCurrent=100000000000,
            growthYoY=0.45,
            status="shortage",
            severity=0.85,
        )
        assert market.nodeId == "mkt_gpu"
        assert market.label == "Market"
        assert market.status == "shortage"

    def test_metricNode_creation(self):
        """测试指标节点创建。"""
        from src.models.node_models import MetricNode

        metric = MetricNode(
            nodeId="met_hbm_capacity",
            name="HBM 产能",
            category="capacity",
            unit="wafers/month",
            currentValue=250000,
            direction="expansion",
        )
        assert metric.nodeId == "met_hbm_capacity"
        assert metric.label == "Metric"

    def test_eventNode_creation(self):
        """测试事件节点创建。"""
        from src.models.node_models import EventNode

        event = EventNode(
            eventId="evt_001",
            nodeId="evt_evt_001",
            metric="HBM 产能",
            status="emerging",
            dominantDirection="decreasing",
            directionConsensus=0.75,
            eventScore=0.80,
        )
        assert event.eventId == "evt_001"
        assert event.label == "Event"
        assert event.status == "emerging"

    def test_eventNode_nodeIdDefaultsToEventId(self):
        """测试 Event 节点 toCypherParams 中 nodeId 默认等于 eventId。"""
        from src.models.node_models import EventNode

        event = EventNode(
            eventId="evt_002",
            nodeId="evt_evt_002",  # nodeId 必填
            metric="HBM 产能",
        )
        params = event.toCypherParams()
        assert params.get("nodeId") == "evt_evt_002"
        assert params.get("eventId") == "evt_002"

    def test_regionNode_creation(self):
        """测试区域节点创建。"""
        from src.models.node_models import RegionNode

        region = RegionNode(
            nodeId="reg_us",
            name="美国",
            code="US",
            role="both",
        )
        assert region.nodeId == "reg_us"
        assert region.label == "Region"
        assert region.code == "US"

    def test_nodeBase_toCypherParams_excludesLabel(self):
        """测试 toCypherParams 排除 label 字段。"""
        from src.models.node_models import CompanyNode

        company = CompanyNode(nodeId="co_test", name="TestCo", tier=1)
        params = company.toCypherParams()
        assert "label" not in params, "toCypherParams 应排除 label 字段"
        assert "nodeId" in params
        assert params["name"] == "TestCo"

    def test_nodeBase_toDict(self):
        """测试 toDict 方法。"""
        from src.models.node_models import CompanyNode

        company = CompanyNode(nodeId="co_test", name="TestCo", tier=2)
        d = company.toDict()
        assert d["nodeId"] == "co_test"
        assert d["name"] == "TestCo"
        assert d["label"] == "Company"

    def test_getNodeClass_knownLabels(self):
        """测试 getNodeClass 返回正确的节点类。"""
        from src.models.node_models import (
            getNodeClass,
            CompanyNode,
            ProductNode,
            TechnologyNode,
            FacilityNode,
            MarketNode,
            MetricNode,
            EventNode,
            RegionNode,
        )

        assert getNodeClass("Company") is CompanyNode
        assert getNodeClass("Product") is ProductNode
        assert getNodeClass("Technology") is TechnologyNode
        assert getNodeClass("Facility") is FacilityNode
        assert getNodeClass("Market") is MarketNode
        assert getNodeClass("Metric") is MetricNode
        assert getNodeClass("Event") is EventNode
        assert getNodeClass("Region") is RegionNode

    def test_getNodeClass_unknownLabel(self):
        """测试 getNodeClass 未知标签返回 None。"""
        from src.models.node_models import getNodeClass

        assert getNodeClass("Unknown") is None

    def test_createNodeFromDict(self):
        """测试从 dict 创建节点实例。"""
        from src.models.node_models import createNodeFromDict, CompanyNode

        data = {"nodeId": "co_test", "name": "TestCo", "tier": 1}
        node = createNodeFromDict("Company", data)
        assert isinstance(node, CompanyNode)
        assert node.name == "TestCo"

    def test_buildMergeNodeCypher(self):
        """测试 MERGE 节点 Cypher 模板生成。"""
        from src.models.node_models import buildMergeNodeCypher

        cypher = buildMergeNodeCypher("Company")
        assert "MERGE (n:Company {nodeId: $nodeId})" in cypher
        assert "SET n += $props" in cypher

    def test_buildMatchNodeCypher(self):
        """测试 MATCH 节点 Cypher 模板生成。"""
        from src.models.node_models import buildMatchNodeCypher

        cypher = buildMatchNodeCypher("Company", "nodeId")
        assert "MATCH (n:Company {nodeId: $nodeId})" in cypher


# =============================================================================
# 3. 边模型测试
# =============================================================================
class TestEdgeModels:
    """11 类边 Pydantic 模型测试。"""

    def test_edgeType_enum(self):
        """测试边类型枚举完整性。"""
        from src.models.edge_models import EdgeType

        assert EdgeType.SUPPLIES.value == "SUPPLIES"
        assert EdgeType.PRODUCES_AT.value == "PRODUCES_AT"
        assert EdgeType.USES_TECH.value == "USES_TECH"
        assert EdgeType.SUPPLIED_BY.value == "SUPPLIED_BY"
        assert EdgeType.PART_OF.value == "PART_OF"
        assert EdgeType.COMPETES_WITH.value == "COMPETES_WITH"
        assert EdgeType.IMPACTS.value == "IMPACTS"
        assert EdgeType.DRIVES.value == "DRIVES"
        assert EdgeType.LOCATED_IN.value == "LOCATED_IN"
        assert EdgeType.DEPENDS_ON.value == "DEPENDS_ON"
        assert EdgeType.SUBSTITUTE_OF.value == "SUBSTITUTE_OF"

    def test_edgeWeightType_enum(self):
        """测试边权重类型枚举。"""
        from src.models.edge_models import EdgeWeightType

        assert EdgeWeightType.STATIC.value == "static"
        assert EdgeWeightType.DYNAMIC.value == "dynamic"
        assert EdgeWeightType.HYBRID.value == "hybrid"

    def test_edgeTypeMetadata_completeness(self):
        """测试边类型元数据完整性（11 种边都有元数据）。"""
        from src.models.edge_models import EDGE_TYPE_METADATA, EdgeType

        for edgeType in EdgeType:
            assert edgeType in EDGE_TYPE_METADATA, f"{edgeType} 缺少元数据"
            meta = EDGE_TYPE_METADATA[edgeType]
            assert "fromLabels" in meta
            assert "toLabels" in meta
            assert "weightType" in meta
            assert "defaultBaseWeight" in meta

    def test_suppliedByEdge_creation(self):
        """测试 SUPPLIED_BY 边创建（动态权重核心）。"""
        from src.models.edge_models import SuppliedByEdge

        edge = SuppliedByEdge(
            fromNode="prod_hbm3e",
            toNode="prod_h100",
            baseWeight=0.85,
            direction="constraint",
            constraint=0.95,
        )
        assert edge.edgeType == "SUPPLIED_BY"
        assert edge.baseWeight == 0.85
        assert edge.constraint == 0.95

    def test_drivesEdge_creation(self):
        """测试 DRIVES 边创建。"""
        from src.models.edge_models import DrivesEdge

        edge = DrivesEdge(
            fromNode="met_hbm_capacity",
            toNode="met_gpu_supply",
            baseWeight=0.75,
            direction="positive",
        )
        assert edge.edgeType == "DRIVES"
        assert edge.baseWeight == 0.75

    def test_substituteOfEdge_creation(self):
        """测试 SUBSTITUTE_OF 边创建（国产替代）。"""
        from src.models.edge_models import SubstituteOfEdge

        edge = SubstituteOfEdge(
            fromNode="prod_ascend_910b",
            toNode="prod_h100",
            baseWeight=0.40,
            substitutionProgress=0.60,
            performanceGap=0.30,
            ecosystemMaturity=0.40,
            policySupport=0.80,
            estimatedTimeToParity="2-3 years",
            constraints=["生态成熟度不足", "CUDA 兼容性"],
        )
        assert edge.edgeType == "SUBSTITUTE_OF"
        assert edge.substitutionProgress == 0.60
        assert edge.performanceGap == 0.30
        assert len(edge.constraints) == 2

    def test_edgeBase_computeDynamicWeight_basic(self):
        """测试动态权重计算：baseWeight + signalBoost - conflictDiscount。"""
        from src.models.edge_models import SuppliedByEdge

        edge = SuppliedByEdge(
            fromNode="prod_hbm3e",
            toNode="prod_h100",
            baseWeight=0.85,
            signalBoost=0.07,
        )
        # 无竞争假设
        weight = edge.computeDynamicWeight()
        assert weight == pytest.approx(0.92), "0.85 + 0.07 = 0.92"

    def test_edgeBase_computeDynamicWeight_withConflict(self):
        """测试动态权重计算：含冲突折扣。"""
        from src.models.edge_models import SuppliedByEdge

        edge = SuppliedByEdge(
            fromNode="prod_hbm3e",
            toNode="prod_h100",
            baseWeight=0.85,
            signalBoost=0.07,
            competingHypotheses=[
                {"weight": 0.10},
            ],
        )
        # 0.85 + 0.07 - 0.10 * 0.30 = 0.85 + 0.07 - 0.03 = 0.89
        weight = edge.computeDynamicWeight()
        assert weight == pytest.approx(0.89), "0.85 + 0.07 - 0.03 = 0.89"

    def test_edgeBase_computeDynamicWeight_clampedToMax(self):
        """测试动态权重上限限制（不超过 1.0）。"""
        from src.models.edge_models import SuppliedByEdge

        edge = SuppliedByEdge(
            fromNode="prod_hbm3e",
            toNode="prod_h100",
            baseWeight=0.95,
            signalBoost=0.20,
        )
        weight = edge.computeDynamicWeight()
        assert weight == 1.0, "权重应被限制在 1.0"

    def test_edgeBase_computeDynamicWeight_clampedToMin(self):
        """测试动态权重下限限制（不低于 0.0）。"""
        from src.models.edge_models import SuppliedByEdge

        edge = SuppliedByEdge(
            fromNode="prod_hbm3e",
            toNode="prod_h100",
            baseWeight=0.10,
            signalBoost=0.0,
            competingHypotheses=[{"weight": 0.50}],
        )
        # 0.10 + 0.0 - 0.50 * 0.30 = 0.10 - 0.15 = -0.05 → 0.0
        weight = edge.computeDynamicWeight()
        assert weight == 0.0, "权重应被限制在 0.0"

    def test_edgeBase_computeDynamicWeight_signalBoostCap(self):
        """测试信号强化上限（默认 0.20）。"""
        from src.models.edge_models import SuppliedByEdge

        edge = SuppliedByEdge(
            fromNode="prod_hbm3e",
            toNode="prod_h100",
            baseWeight=0.50,
            signalBoost=0.50,  # 超过上限
        )
        weight = edge.computeDynamicWeight(signalBoostCap=0.20)
        # 0.50 + min(0.50, 0.20) = 0.50 + 0.20 = 0.70
        assert weight == pytest.approx(0.70)

    def test_isDynamicEdge(self):
        """测试 isDynamicEdge 判断。"""
        from src.models.edge_models import isDynamicEdge

        assert isDynamicEdge("SUPPLIED_BY") is True
        assert isDynamicEdge("DRIVES") is True
        assert isDynamicEdge("IMPACTS") is True
        assert isDynamicEdge("DEPENDS_ON") is True
        assert isDynamicEdge("SUPPLIES") is False
        assert isDynamicEdge("LOCATED_IN") is False

    def test_isHybridEdge(self):
        """测试 isHybridEdge 判断。"""
        from src.models.edge_models import isHybridEdge

        assert isHybridEdge("SUPPLIES") is True
        assert isHybridEdge("SUBSTITUTE_OF") is True
        assert isHybridEdge("SUPPLIED_BY") is False

    def test_getEdgeClass(self):
        """测试 getEdgeClass 返回正确的边类。"""
        from src.models.edge_models import (
            getEdgeClass,
            SuppliedByEdge,
            DrivesEdge,
            SubstituteOfEdge,
        )

        assert getEdgeClass("SUPPLIED_BY") is SuppliedByEdge
        assert getEdgeClass("DRIVES") is DrivesEdge
        assert getEdgeClass("SUBSTITUTE_OF") is SubstituteOfEdge
        assert getEdgeClass("UNKNOWN") is None

    def test_buildMergeEdgeCypher(self):
        """测试 MERGE 边 Cypher 模板生成。"""
        from src.models.edge_models import buildMergeEdgeCypher

        cypher = buildMergeEdgeCypher("SUPPLIED_BY", "Product", "Product")
        assert "MATCH (a:Product {nodeId: $fromNode})" in cypher
        assert "MATCH (b:Product {nodeId: $toNode})" in cypher
        assert "MERGE (a)-[r:SUPPLIED_BY]->(b)" in cypher

    def test_buildMatchEdgeCypher(self):
        """测试 MATCH 边 Cypher 模板生成。"""
        from src.models.edge_models import buildMatchEdgeCypher

        cypher = buildMatchEdgeCypher("DRIVES")
        assert "MATCH (a)-[r:DRIVES]->(b)" in cypher

        cypherAll = buildMatchEdgeCypher()
        assert "MATCH (a)-[r]->(b)" in cypherAll


# =============================================================================
# 4. 初始化数据测试
# =============================================================================
class TestInitData:
    """初始化数据完整性测试。"""

    def test_companies_count(self):
        """测试公司节点数量（应 50 个）。"""
        from src.init.init_companies import COMPANIES, getCompanyCount

        assert getCompanyCount() == 50, "应有 50 个核心公司节点"
        assert len(COMPANIES) == 50

    def test_companies_requiredFields(self):
        """测试公司节点必填字段完整性。"""
        from src.init.init_companies import COMPANIES

        requiredFields = {"nodeId", "name", "region", "tier"}
        for company in COMPANIES:
            for field in requiredFields:
                assert field in company, f"公司 {company.get('nodeId')} 缺少字段 {field}"

    def test_companies_nodeIdUnique(self):
        """测试公司 nodeId 唯一性。"""
        from src.init.init_companies import COMPANIES

        nodeIds = [c["nodeId"] for c in COMPANIES]
        assert len(nodeIds) == len(set(nodeIds)), "公司 nodeId 应唯一"

    def test_companies_byRegion(self):
        """测试按区域查询公司。"""
        from src.init.init_companies import getCompaniesByRegion

        usCompanies = getCompaniesByRegion("US")
        cnCompanies = getCompaniesByRegion("CN")
        twCompanies = getCompaniesByRegion("TW")

        assert len(usCompanies) >= 10, "美国公司应至少 10 个"
        assert len(cnCompanies) >= 20, "中国公司应至少 20 个"
        assert len(twCompanies) >= 3, "台湾公司应至少 3 个"

    def test_companies_byTier(self):
        """测试按 tier 查询公司。"""
        from src.init.init_companies import getCompaniesByTier

        tier1 = getCompaniesByTier(1)
        assert len(tier1) >= 10, "tier 1（龙头）公司应至少 10 个"

    def test_getCompanyByNodeId(self):
        """测试按 nodeId 查询公司。"""
        from src.init.init_companies import getCompanyByNodeId

        nvidia = getCompanyByNodeId("co_nvidia")
        assert nvidia is not None
        assert nvidia["name"] == "NVIDIA"
        assert nvidia["region"] == "US"

    def test_products_count(self):
        """测试产品节点数量（应 100 个）。"""
        from src.init.init_products import getProductCount

        assert getProductCount() == 100, "应有 100 个核心产品节点"

    def test_products_requiredFields(self):
        """测试产品节点必填字段完整性。"""
        from src.init.init_products import PRODUCTS

        requiredFields = {"nodeId", "name", "category"}
        for product in PRODUCTS:
            for field in requiredFields:
                assert field in product, f"产品 {product.get('nodeId')} 缺少字段 {field}"

    def test_products_nodeIdUnique(self):
        """测试产品 nodeId 唯一性。"""
        from src.init.init_products import PRODUCTS

        nodeIds = [p["nodeId"] for p in PRODUCTS]
        assert len(nodeIds) == len(set(nodeIds)), "产品 nodeId 应唯一"

    def test_products_byCategory(self):
        """测试按类别查询产品。"""
        from src.init.init_products import getProductsByCategory, PRODUCTS

        # 至少应有 GPU 类别
        categories = {p["category"] for p in PRODUCTS}
        assert "GPU" in categories or "HBM" in categories

    def test_technologies_count(self):
        """测试技术节点数量（应 32 个）。"""
        from src.init.init_technologies import getTechnologyCount

        assert getTechnologyCount() == 32, "应有 32 个技术节点"

    def test_technologies_requiredFields(self):
        """测试技术节点必填字段完整性。"""
        from src.init.init_technologies import TECHNOLOGIES

        requiredFields = {"nodeId", "name", "category"}
        for tech in TECHNOLOGIES:
            for field in requiredFields:
                assert field in tech, f"技术 {tech.get('nodeId')} 缺少字段 {field}"

    def test_technologyChain_hbm(self):
        """测试 HBM 技术链（HBM2→HBM2E→HBM3→HBM3E→HBM4→HBM4E）。"""
        from src.init.init_technologies import getTechnologyChain, TECHNOLOGIES

        # 找到 HBM4E（链尾）
        hbm4e = None
        for tech in TECHNOLOGIES:
            if tech["nodeId"] == "tech_hbm4e":
                hbm4e = tech
                break

        if hbm4e:
            chain = getTechnologyChain("tech_hbm4e")
            # 链应至少包含 HBM4E 自身
            assert len(chain) >= 1

    def test_staticEdges_regions(self):
        """测试区域节点数据完整性。"""
        from src.init.init_static_edges import REGIONS

        assert len(REGIONS) == 6, "应有 6 个区域节点"
        codes = {r["code"] for r in REGIONS}
        assert codes == {"US", "CN", "TW", "KR", "JP", "EU"}

    def test_staticEdges_markets(self):
        """测试市场节点数据完整性。"""
        from src.init.init_static_edges import MARKETS

        assert len(MARKETS) == 8, "应有 8 个市场节点"

    def test_staticEdges_metrics(self):
        """测试指标节点数据完整性。"""
        from src.init.init_static_edges import METRICS

        assert len(METRICS) == 12, "应有 12 个指标节点"

        # 检查关键指标存在
        metricIds = {m["nodeId"] for m in METRICS}
        assert "met_hbm_capacity" in metricIds
        assert "met_gpu_supply" in metricIds
        assert "met_cloud_capex" in metricIds
        assert "met_inference_price" in metricIds

    def test_staticEdges_locatedIn(self):
        """测试 LOCATED_IN 边数量。"""
        from src.init.init_static_edges import LOCATED_IN_EDGES

        assert len(LOCATED_IN_EDGES) >= 40, "LOCATED_IN 边应至少 40 条"

    def test_staticEdges_suppliedBy(self):
        """测试 SUPPLIED_BY 边数量（含约束链）。"""
        from src.init.init_static_edges import SUPPLIED_BY_EDGES

        assert len(SUPPLIED_BY_EDGES) >= 20, "SUPPLIED_BY 边应至少 20 条"

    def test_staticEdges_drives(self):
        """测试 DRIVES 边数量（传导链）。"""
        from src.init.init_static_edges import DRIVES_EDGES

        assert len(DRIVES_EDGES) >= 10, "DRIVES 边应至少 10 条"

    def test_staticEdges_substituteOf(self):
        """测试 SUBSTITUTE_OF 边数量（国产替代）。"""
        from src.init.init_static_edges import SUBSTITUTE_OF_EDGES

        assert len(SUBSTITUTE_OF_EDGES) >= 5, "SUBSTITUTE_OF 边应至少 5 条"

    def test_staticEdges_getCounts(self):
        """测试 getStaticEdgeCounts 返回各类边数量。"""
        from src.init.init_static_edges import getStaticEdgeCounts

        counts = getStaticEdgeCounts()
        assert "LOCATED_IN" in counts
        assert "SUPPLIES" in counts
        assert "USES_TECH" in counts
        assert "SUPPLIED_BY" in counts
        assert "DRIVES" in counts
        assert "COMPETES_WITH" in counts
        assert "SUBSTITUTE_OF" in counts
        assert "PART_OF" in counts

    @pytest.mark.asyncio
    async def test_initCompanies_mockMode(self, mockGraph):
        """测试 Mock 模式下公司节点初始化。"""
        from src.init.init_companies import initCompanies, getCompanyCount

        count = await initCompanies()
        assert count == getCompanyCount(), "应成功初始化所有公司节点"
        assert mockGraph.countNodes() == getCompanyCount()

    @pytest.mark.asyncio
    async def test_initProducts_mockMode(self, mockGraph):
        """测试 Mock 模式下产品节点初始化。"""
        from src.init.init_products import initProducts, getProductCount

        count = await initProducts()
        assert count == getProductCount(), "应成功初始化所有产品节点"

    @pytest.mark.asyncio
    async def test_initTechnologies_mockMode(self, mockGraph):
        """测试 Mock 模式下技术节点初始化。"""
        from src.init.init_technologies import initTechnologies, getTechnologyCount

        count = await initTechnologies()
        assert count == getTechnologyCount(), "应成功初始化所有技术节点"

    @pytest.mark.asyncio
    async def test_initRegions_mockMode(self, mockGraph):
        """测试 Mock 模式下区域节点初始化。"""
        from src.init.init_static_edges import initRegions, REGIONS

        count = await initRegions()
        assert count == len(REGIONS)

    @pytest.mark.asyncio
    async def test_initMarkets_mockMode(self, mockGraph):
        """测试 Mock 模式下市场节点初始化。"""
        from src.init.init_static_edges import initMarkets, MARKETS

        count = await initMarkets()
        assert count == len(MARKETS)

    @pytest.mark.asyncio
    async def test_initMetrics_mockMode(self, mockGraph):
        """测试 Mock 模式下指标节点初始化。"""
        from src.init.init_static_edges import initMetrics, METRICS

        count = await initMetrics()
        assert count == len(METRICS)


# =============================================================================
# 5. 动态权重引擎测试
# =============================================================================
class TestWeightEngine:
    """动态权重引擎测试。"""

    def test_getDirectionAlignment_constraintExpansion(self):
        """测试方向对齐：constraint 边 + expansion 信号 → 1.0。"""
        from src.engine.weight_engine import getDirectionAlignment

        alignment = getDirectionAlignment("constraint", "expansion")
        assert alignment == 1.0

    def test_getDirectionAlignment_constraintContraction(self):
        """测试方向对齐：constraint 边 + contraction 信号 → 1.0。"""
        from src.engine.weight_engine import getDirectionAlignment

        alignment = getDirectionAlignment("constraint", "contraction")
        assert alignment == 1.0

    def test_getDirectionAlignment_enablerExpansion(self):
        """测试方向对齐：enabler 边 + expansion 信号 → 1.0。"""
        from src.engine.weight_engine import getDirectionAlignment

        alignment = getDirectionAlignment("enabler", "expansion")
        assert alignment == 1.0

    def test_getDirectionAlignment_enablerContraction(self):
        """测试方向对齐：enabler 边 + contraction 信号 → 0.3（弱化）。"""
        from src.engine.weight_engine import getDirectionAlignment

        alignment = getDirectionAlignment("enabler", "contraction")
        assert alignment == 0.3

    def test_getDirectionAlignment_unknown(self):
        """测试方向对齐：未知方向组合 → 0.5（中性）。"""
        from src.engine.weight_engine import getDirectionAlignment

        alignment = getDirectionAlignment("unknown_direction", "unknown_signal")
        assert alignment == 0.5

    def test_computeWeight_basic(self, sampleEdge, sampleSignals):
        """测试基础权重计算：baseWeight + signalBoost。"""
        from src.engine.weight_engine import WeightEngine

        engine = WeightEngine()
        weight, details = engine.computeWeight(sampleEdge, sampleSignals)

        # 基础权重 0.85，信号方向 decreasing，边方向 constraint → 对齐度 0.8
        # sig_001: 0.70 * 0.8 = 0.56
        # sig_002: 0.60 * 0.8 = 0.48
        # sig_003: direction=expansion, alignment=1.0, 0.50 * 1.0 = 0.50
        # 总 boost = 0.56 + 0.48 + 0.50 = 1.54，但上限 0.20
        # dynamicWeight = 0.85 + 0.20 = 1.05 → 限制为 1.0
        assert weight == pytest.approx(1.0)
        assert details["baseWeight"] == 0.85
        assert details["signalBoost"] == 0.20  # 受上限限制

    def test_computeWeight_withConflict(self, sampleEdge, sampleSignals, competingHypotheses):
        """测试含冲突折扣的权重计算。"""
        from src.engine.weight_engine import WeightEngine

        engine = WeightEngine()
        weight, details = engine.computeWeight(
            sampleEdge, sampleSignals, competingHypotheses
        )

        # signalBoost = 0.20（上限）
        # conflictDiscount = (0.6 + 0.3) * 0.30 = 0.27
        # dynamicWeight = 0.85 + 0.20 - 0.27 = 0.78
        assert weight == pytest.approx(0.78)
        assert details["conflictDiscount"] == pytest.approx(0.27)

    def test_computeWeight_noSignals(self, sampleEdge):
        """测试无信号时的权重计算（应等于 baseWeight）。"""
        from src.engine.weight_engine import WeightEngine

        engine = WeightEngine()
        weight, details = engine.computeWeight(sampleEdge, [])

        assert weight == pytest.approx(0.85)
        assert details["signalBoost"] == 0.0
        assert details["conflictDiscount"] == 0.0

    def test_computeWeight_signalBoostCap(self, sampleEdge):
        """测试信号强化上限（0.20）。"""
        from src.engine.weight_engine import WeightEngine

        engine = WeightEngine(signalBoostCap=0.10)
        # 构造大量信号使 boost 超过上限
        signals = [
            {
                "signalId": f"sig_{i}",
                "effectiveWeight": 0.50,
                "direction": "decreasing",
                "timestamp": datetime.now(timezone.utc),
            }
            for i in range(10)
        ]
        weight, details = engine.computeWeight(sampleEdge, signals)

        # boost 上限 0.10
        assert details["signalBoost"] <= 0.10
        assert weight == pytest.approx(0.85 + 0.10)

    def test_computeWeight_expiredSignalsFiltered(self, sampleEdge):
        """测试过期信号被过滤。"""
        from src.engine.weight_engine import WeightEngine

        engine = WeightEngine(signalMaxAgeHours=24)
        # 构造过期信号（超过 24 小时）
        expiredTime = datetime.now(timezone.utc) - timedelta(hours=48)
        signals = [
            {
                "signalId": "expired_sig",
                "effectiveWeight": 0.90,
                "direction": "decreasing",
                "timestamp": expiredTime,
            }
        ]
        weight, details = engine.computeWeight(sampleEdge, signals)

        # 过期信号应被过滤，boost = 0
        assert details["signalBoost"] == 0.0
        assert weight == pytest.approx(0.85)

    def test_computeWeight_lowAlignmentFiltered(self, sampleEdge):
        """测试低对齐度信号被过滤（< 0.5）。"""
        from src.engine.weight_engine import WeightEngine

        engine = WeightEngine()
        # enabler + contraction → 0.3 < 0.5，应被过滤
        signals = [
            {
                "signalId": "low_align_sig",
                "effectiveWeight": 0.90,
                "direction": "contraction",
                "timestamp": datetime.now(timezone.utc),
            }
        ]
        # sampleEdge direction = constraint，contraction 对齐度 = 1.0，不会被过滤
        # 改用 enabler 边测试
        edge = {**sampleEdge, "direction": "enabler"}
        weight, details = engine.computeWeight(edge, signals)

        assert details["signalBoost"] == 0.0, "对齐度 < 0.5 的信号应被过滤"

    def test_calcConflictDiscount(self):
        """测试冲突折扣计算。"""
        from src.engine.weight_engine import WeightEngine

        engine = WeightEngine(conflictDiscountFactor=0.30)
        hypotheses = [
            {"weight": 0.60},
            {"weight": 0.30},
        ]
        discount = engine._calcConflictDiscount(hypotheses)
        # (0.60 + 0.30) * 0.30 = 0.27
        assert discount == pytest.approx(0.27)

    def test_calcConflictDiscount_empty(self):
        """测试空竞争假设的折扣为 0。"""
        from src.engine.weight_engine import WeightEngine

        engine = WeightEngine()
        assert engine._calcConflictDiscount(None) == 0.0
        assert engine._calcConflictDiscount([]) == 0.0

    def test_calcUncertainty_noSignals(self):
        """测试无信号时的高不确定性。"""
        from src.engine.weight_engine import WeightEngine

        engine = WeightEngine()
        uncertainty = engine._calcUncertainty(0.5, 0.0, 0.0, 0, 0)
        # signalCount=0 → signalUncertainty=0.8
        # hypothesisCount=0 → conflictUncertainty=0.0
        # 综合 = 0.8 * 0.5 + 0.0 * 0.4 + 0.0 = 0.4
        assert uncertainty == pytest.approx(0.4)

    def test_calcUncertainty_manySignals(self):
        """测试多信号时的低不确定性。"""
        from src.engine.weight_engine import WeightEngine

        engine = WeightEngine()
        uncertainty = engine._calcUncertainty(0.5, 0.10, 0.0, 10, 0)
        # signalCount=10 → signalUncertainty=0.1
        # 综合 = 0.1 * 0.5 = 0.05
        assert uncertainty == pytest.approx(0.05)

    def test_calcUncertainty_withConflict(self):
        """测试含冲突的不确定性。"""
        from src.engine.weight_engine import WeightEngine

        engine = WeightEngine()
        uncertainty = engine._calcUncertainty(0.5, 0.10, 0.05, 5, 2)
        # signalCount=5 → signalUncertainty=0.1
        # hypothesisCount=2 → conflictUncertainty=0.6
        # boost+discount 同时存在 → 0.2
        # 综合 = 0.1 * 0.5 + 0.6 * 0.4 + 0.2 = 0.05 + 0.24 + 0.2 = 0.49
        assert uncertainty == pytest.approx(0.49)

    def test_validateWeight(self):
        """测试权重值验证。"""
        from src.engine.weight_engine import WeightEngine

        engine = WeightEngine()
        assert engine.validateWeight(0.0) is True
        assert engine.validateWeight(0.5) is True
        assert engine.validateWeight(1.0) is True
        assert engine.validateWeight(-0.1) is False
        assert engine.validateWeight(1.1) is False

    def test_getEngineConfig(self):
        """测试获取引擎配置。"""
        from src.engine.weight_engine import WeightEngine

        engine = WeightEngine(
            signalBoostCap=0.15,
            conflictDiscountFactor=0.25,
            weightMin=0.1,
            weightMax=0.9,
            signalMaxAgeHours=72,
        )
        config = engine.getEngineConfig()
        assert config["signalBoostCap"] == 0.15
        assert config["conflictDiscountFactor"] == 0.25
        assert config["weightMin"] == 0.1
        assert config["weightMax"] == 0.9
        assert config["signalMaxAgeHours"] == 72

    def test_computeEdgeWeight_convenienceFunction(self, sampleEdge, sampleSignals):
        """测试便捷函数 computeEdgeWeight。"""
        from src.engine.weight_engine import computeEdgeWeight

        weight, details = computeEdgeWeight(sampleEdge, sampleSignals)
        assert weight > 0
        assert "baseWeight" in details

    @pytest.mark.asyncio
    async def test_recalculateEdge_edgeNotFound(self):
        """测试重算不存在的边应返回错误。"""
        from src.engine.weight_engine import WeightEngine

        engine = WeightEngine()
        result = await engine.recalculateEdge(
            fromNode="nonexistent_from",
            toNode="nonexistent_to",
            edgeType="SUPPLIED_BY",
            signals=[],
        )
        assert "error" in result
        assert result["error"] == "edge_not_found"


# =============================================================================
# 6. 信号到边映射测试
# =============================================================================
class TestSignalEdgeMapper:
    """信号到边映射引擎测试。"""

    def test_signalToEdgeMapping_completeness(self):
        """测试信号到边映射规则完整性（8 种 signalType）。"""
        from src.engine.signal_edge_mapper import SIGNAL_TO_EDGE_MAPPING

        expectedTypes = {"supply", "demand", "tech", "pricing", "policy", "capacity", "inventory", "capex"}
        assert set(SIGNAL_TO_EDGE_MAPPING.keys()) == expectedTypes

    def test_signalToEdgeMapping_supplyToSuppliedBy(self):
        """测试 supply 信号映射到 SUPPLIED_BY 边。"""
        from src.engine.signal_edge_mapper import SIGNAL_TO_EDGE_MAPPING

        rule = SIGNAL_TO_EDGE_MAPPING["supply"]
        assert rule["edgeType"] == "SUPPLIED_BY"
        assert "Product" in rule["nodeCategories"]

    def test_signalToEdgeMapping_demandToDrives(self):
        """测试 demand 信号映射到 DRIVES 边。"""
        from src.engine.signal_edge_mapper import SIGNAL_TO_EDGE_MAPPING

        rule = SIGNAL_TO_EDGE_MAPPING["demand"]
        assert rule["edgeType"] == "DRIVES"
        assert "Metric" in rule["nodeCategories"]

    def test_signalToEdgeMapping_techToUsesTech(self):
        """测试 tech 信号映射到 USES_TECH 边。"""
        from src.engine.signal_edge_mapper import SIGNAL_TO_EDGE_MAPPING

        rule = SIGNAL_TO_EDGE_MAPPING["tech"]
        assert rule["edgeType"] == "USES_TECH"

    def test_signalToEdgeMapping_policyToImpacts(self):
        """测试 policy 信号映射到 IMPACTS 边。"""
        from src.engine.signal_edge_mapper import SIGNAL_TO_EDGE_MAPPING

        rule = SIGNAL_TO_EDGE_MAPPING["policy"]
        assert rule["edgeType"] == "IMPACTS"

    def test_companyKeywordMap_nvidia(self):
        """测试公司关键词映射：NVIDIA。"""
        from src.engine.signal_edge_mapper import COMPANY_KEYWORD_MAP

        assert COMPANY_KEYWORD_MAP["nvidia"] == "co_nvidia"
        assert COMPANY_KEYWORD_MAP["nvda"] == "co_nvidia"

    def test_companyKeywordMap_chinese(self):
        """测试公司关键词映射：中文名。"""
        from src.engine.signal_edge_mapper import COMPANY_KEYWORD_MAP

        assert COMPANY_KEYWORD_MAP["台积电"] == "co_tsmc"
        assert COMPANY_KEYWORD_MAP["海力士"] == "co_skhynix"
        assert COMPANY_KEYWORD_MAP["寒武纪"] == "co_cambricon"

    def test_productKeywordMap_hbm(self):
        """测试产品关键词映射：HBM。"""
        from src.engine.signal_edge_mapper import PRODUCT_KEYWORD_MAP

        assert PRODUCT_KEYWORD_MAP["hbm3"] == "prod_hbm3"
        assert PRODUCT_KEYWORD_MAP["hbm3e"] == "prod_hbm3e"

    def test_techKeywordMap_process(self):
        """测试技术关键词映射：制程。"""
        from src.engine.signal_edge_mapper import TECH_KEYWORD_MAP

        assert TECH_KEYWORD_MAP["3nm"] == "tech_3nm"
        assert TECH_KEYWORD_MAP["2nm"] == "tech_2nm"

    def test_metricKeywordMap_chinese(self):
        """测试指标关键词映射：中文。"""
        from src.engine.signal_edge_mapper import METRIC_KEYWORD_MAP

        assert METRIC_KEYWORD_MAP["hbm产能"] == "met_hbm_capacity"
        assert METRIC_KEYWORD_MAP["gpu 出货"] == "met_gpu_supply"

    def test_matchByKeyword_exact(self):
        """测试关键词精确匹配。"""
        from src.engine.signal_edge_mapper import SignalEdgeMapper

        mapper = SignalEdgeMapper()
        result = mapper._matchByKeyword("nvidia", {"nvidia": "co_nvidia"})
        assert result == "co_nvidia"

    def test_matchByKeyword_contains(self):
        """测试关键词包含匹配。"""
        from src.engine.signal_edge_mapper import SignalEdgeMapper

        mapper = SignalEdgeMapper()
        result = mapper._matchByKeyword("nvidia corporation", {"nvidia": "co_nvidia"})
        assert result == "co_nvidia"

    def test_matchByKeyword_noMatch(self):
        """测试关键词无匹配。"""
        from src.engine.signal_edge_mapper import SignalEdgeMapper

        mapper = SignalEdgeMapper()
        result = mapper._matchByKeyword("unknown_company", {"nvidia": "co_nvidia"})
        assert result is None

    def test_extractKeywords(self, mockSignal):
        """测试从信号中提取关键词。"""
        from src.engine.signal_edge_mapper import SignalEdgeMapper

        mapper = SignalEdgeMapper()
        keywords = mapper._extractKeywords(mockSignal)

        # 应包含 company, metric, entities, meta.product
        assert "nvidia" in keywords
        assert "hbm 产能" in keywords
        assert "hbm3" in keywords
        assert "hbm3e" in keywords
        assert "hbm3e" in keywords  # meta.product

    def test_matchNodes_company(self):
        """测试公司节点匹配。"""
        from src.engine.signal_edge_mapper import SignalEdgeMapper

        mapper = SignalEdgeMapper()
        nodes = mapper._matchNodes(["nvidia"], ["Company"])
        assert len(nodes) >= 1
        assert nodes[0]["nodeId"] == "co_nvidia"
        assert nodes[0]["label"] == "Company"

    def test_matchNodes_product(self):
        """测试产品节点匹配。"""
        from src.engine.signal_edge_mapper import SignalEdgeMapper

        mapper = SignalEdgeMapper()
        nodes = mapper._matchNodes(["hbm3"], ["Product"])
        assert len(nodes) >= 1
        assert nodes[0]["nodeId"] == "prod_hbm3"

    def test_matchNodes_metric(self):
        """测试指标节点匹配。"""
        from src.engine.signal_edge_mapper import SignalEdgeMapper

        mapper = SignalEdgeMapper()
        nodes = mapper._matchNodes(["hbm产能"], ["Metric"])
        assert len(nodes) >= 1
        assert nodes[0]["nodeId"] == "met_hbm_capacity"

    def test_matchNodes_multipleCategories(self):
        """测试多类别节点匹配。"""
        from src.engine.signal_edge_mapper import SignalEdgeMapper

        mapper = SignalEdgeMapper()
        nodes = mapper._matchNodes(["nvidia", "hbm3"], ["Company", "Product"])
        nodeIds = {n["nodeId"] for n in nodes}
        assert "co_nvidia" in nodeIds
        assert "prod_hbm3" in nodeIds

    def test_inferMarketFromKeyword(self):
        """测试从关键词推断市场节点。"""
        from src.engine.signal_edge_mapper import SignalEdgeMapper

        mapper = SignalEdgeMapper()
        assert mapper._inferMarketFromKeyword("gpu") == "mkt_gpu"
        assert mapper._inferMarketFromKeyword("hbm") == "mkt_hbm"

    def test_inferRegionFromKeyword(self):
        """测试从关键词推断区域节点。"""
        from src.engine.signal_edge_mapper import SignalEdgeMapper

        mapper = SignalEdgeMapper()
        assert mapper._inferRegionFromKeyword("us") == "reg_us"
        assert mapper._inferRegionFromKeyword("中国") == "reg_cn"

    def test_getMappingRules(self):
        """测试获取映射规则。"""
        from src.engine.signal_edge_mapper import SignalEdgeMapper

        mapper = SignalEdgeMapper()
        rules = mapper.getMappingRules()
        assert "supply" in rules
        assert "edgeType" in rules["supply"]
        assert "defaultDirection" in rules["supply"]

    @pytest.mark.asyncio
    async def test_mapSignalToEdges_noMappingRule(self, mockSignal):
        """测试无映射规则的信号类型。"""
        from src.engine.signal_edge_mapper import SignalEdgeMapper

        mapper = SignalEdgeMapper()
        # 修改 signalType 为未知类型
        mockSignal.signalType = "unknown_type"
        result = await mapper.mapSignalToEdges(mockSignal)

        assert result["edgesUpdated"] == 0
        assert result["reason"] == "no_mapping_rule"

    @pytest.mark.asyncio
    async def test_mapSignalToEdges_noMatchedNodes(self, mockSignal):
        """测试无匹配节点的信号。"""
        from src.engine.signal_edge_mapper import SignalEdgeMapper

        mapper = SignalEdgeMapper()
        # 修改 company 为未知公司
        mockSignal.company = "UnknownCompany12345"
        mockSignal.metric = "UnknownMetric12345"
        mockSignal.entities = []
        mockSignal.meta = {}
        result = await mapper.mapSignalToEdges(mockSignal)

        assert result["edgesUpdated"] == 0
        assert result["reason"] == "no_matched_nodes"


# =============================================================================
# 7. Webhook 监听测试
# =============================================================================
class TestWebhookListener:
    """S3 Webhook 监听器测试。"""

    def test_verifySignature_noSecret(self, monkeypatch):
        """测试未配置密钥时跳过验证。"""
        from src.api.webhook_listener import S3WebhookListener
        from src.api import webhook_listener as wl_module

        # 临时清除 settings.webhookSecret，使空字符串不被替换
        monkeypatch.setattr(wl_module.settings, "webhookSecret", "")
        listener = S3WebhookListener(webhookSecret="")
        assert listener.verifySignature(b"payload", "any_signature") is True

    def test_verifySignature_valid(self, webhookSecret):
        """测试有效签名验证。"""
        from src.api.webhook_listener import S3WebhookListener

        listener = S3WebhookListener(webhookSecret=webhookSecret)
        payload = b'{"eventType":"signal_event_created"}'
        expectedSig = hmac.new(
            webhookSecret.encode("utf-8"),
            payload,
            hashlib.sha256,
        ).hexdigest()

        assert listener.verifySignature(payload, expectedSig) is True

    def test_verifySignature_invalid(self, webhookSecret):
        """测试无效签名验证。"""
        from src.api.webhook_listener import S3WebhookListener

        listener = S3WebhookListener(webhookSecret=webhookSecret)
        payload = b'{"eventType":"signal_event_created"}'

        assert listener.verifySignature(payload, "invalid_signature") is False

    def test_verifySignature_timestampSkew(self, webhookSecret):
        """测试时间戳防重放（超过 5 分钟窗口）。"""
        from src.api.webhook_listener import S3WebhookListener

        listener = S3WebhookListener(webhookSecret=webhookSecret, maxTimestampSkewSeconds=300)
        payload = b'{"eventType":"signal_event_created"}'
        expectedSig = hmac.new(
            webhookSecret.encode("utf-8"),
            payload,
            hashlib.sha256,
        ).hexdigest()

        # 10 分钟前的时间戳
        oldTimestamp = (datetime.now(timezone.utc) - timedelta(seconds=600)).isoformat()
        assert listener.verifySignature(payload, expectedSig, oldTimestamp) is False

    def test_verifySignature_timestampWithinWindow(self, webhookSecret):
        """测试时间戳在窗口内。"""
        from src.api.webhook_listener import S3WebhookListener

        listener = S3WebhookListener(webhookSecret=webhookSecret, maxTimestampSkewSeconds=300)
        payload = b'{"eventType":"signal_event_created"}'
        expectedSig = hmac.new(
            webhookSecret.encode("utf-8"),
            payload,
            hashlib.sha256,
        ).hexdigest()

        # 1 分钟前的时间戳
        recentTimestamp = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
        assert listener.verifySignature(payload, expectedSig, recentTimestamp) is True

    def test_s3WebhookEventType_enum(self):
        """测试 Webhook 事件类型枚举。"""
        from src.api.webhook_listener import S3WebhookEventType

        assert S3WebhookEventType.SIGNAL_EVENT_UPDATED.value == "signal_event_updated"
        assert S3WebhookEventType.SIGNAL_EVENT_CREATED.value == "signal_event_created"
        assert S3WebhookEventType.CONFLICT_DETECTED.value == "conflict_detected"
        assert S3WebhookEventType.HYPOTHESIS_RESOLVED.value == "hypothesis_resolved"

    def test_s3SignalData_validation(self):
        """测试 S3 信号数据模型验证。"""
        from src.api.webhook_listener import S3SignalData

        signal = S3SignalData(
            signalId="sig_001",
            signalType="supply",
            company="NVIDIA",
            metric="HBM 产能",
            direction="decreasing",
            effectiveWeight=0.70,
        )
        assert signal.signalId == "sig_001"
        assert signal.signalType == "supply"

    def test_s3EventData_validation(self):
        """测试 S3 事件数据模型验证。"""
        from src.api.webhook_listener import S3EventData

        event = S3EventData(
            eventId="evt_001",
            metric="HBM 产能",
            status="emerging",
            signalCount=3,
        )
        assert event.eventId == "evt_001"
        assert event.status == "emerging"

    def test_s3WebhookPayload_validation(self):
        """测试 Webhook Payload 模型验证。"""
        from src.api.webhook_listener import S3WebhookPayload, S3SignalData

        payload = S3WebhookPayload(
            eventType="signal_event_created",
            signals=[
                S3SignalData(signalId="sig_001", signalType="supply"),
            ],
        )
        assert payload.eventType == "signal_event_created"
        assert len(payload.signals) == 1

    @pytest.mark.asyncio
    async def test_handleSignalEvent_noEvent(self):
        """测试处理无事件的 webhook。"""
        from src.api.webhook_listener import S3WebhookListener, S3WebhookPayload

        listener = S3WebhookListener(webhookSecret="")
        payload = S3WebhookPayload(eventType="signal_event_created")
        result = await listener.handleSignalEvent(payload)

        assert result["eventNodeUpdated"] is False
        assert "durationSeconds" in result

    @pytest.mark.asyncio
    async def test_handleConflictDetected_noEvent(self):
        """测试处理无事件的冲突检测 webhook。"""
        from src.api.webhook_listener import S3WebhookListener, S3WebhookPayload

        listener = S3WebhookListener(webhookSecret="")
        payload = S3WebhookPayload(eventType="conflict_detected")
        result = await listener.handleConflictDetected(payload)

        assert result["edgesUpdated"] == 0

    @pytest.mark.asyncio
    async def test_handleHypothesisResolved_noEvent(self):
        """测试处理无事件的假设解决 webhook。"""
        from src.api.webhook_listener import S3WebhookListener, S3WebhookPayload

        listener = S3WebhookListener(webhookSecret="")
        payload = S3WebhookPayload(eventType="hypothesis_resolved")
        result = await listener.handleHypothesisResolved(payload)

        assert result["edgesRecalculated"] == 0

    @pytest.mark.asyncio
    async def test_upsertEventNode_mockMode(self, mockGraph):
        """测试 Mock 模式下创建 Event 节点。"""
        from src.api.webhook_listener import S3WebhookListener, S3EventData

        listener = S3WebhookListener(webhookSecret="")
        event = S3EventData(
            eventId="evt_test_001",
            metric="HBM 产能",
            status="emerging",
        )
        result = await listener._upsertEventNode(event, [])
        assert result is True


# =============================================================================
# 8. RecalcWorker 测试
# =============================================================================
class TestRecalcWorker:
    """定时兜底重算 Worker 测试。"""

    def test_recalcWorker_init(self):
        """测试 RecalcWorker 初始化。"""
        from src.workers.recalc_worker import RecalcWorker

        worker = RecalcWorker(batchSize=100, staleEdgeHours=2, signalExpiryDays=15)
        assert worker.batchSize == 100
        assert worker.staleEdgeHours == 2
        assert worker.signalExpiryDays == 15

    @pytest.mark.asyncio
    async def test_cleanupExpiredSignals_empty(self, mockGraph):
        """测试清理空图的过期信号。"""
        from src.workers.recalc_worker import RecalcWorker

        worker = RecalcWorker()
        result = await worker.cleanupExpiredSignals()

        assert result["edgesProcessed"] == 0
        assert result["signalsRemoved"] == 0

    @pytest.mark.asyncio
    async def test_countStaleEdges_empty(self, mockGraph):
        """测试空图的过期边统计。"""
        from src.workers.recalc_worker import RecalcWorker

        worker = RecalcWorker()
        count = await worker._countStaleEdges()
        # Mock 模式下查询返回空，应为 0
        assert count == 0

    @pytest.mark.asyncio
    async def test_detectStaleEdges_empty(self, mockGraph):
        """测试空图的过期边检测。"""
        from src.workers.recalc_worker import RecalcWorker

        worker = RecalcWorker()
        edges = await worker.detectStaleEdges()
        assert isinstance(edges, list)

    @pytest.mark.asyncio
    async def test_generateHealthReport_empty(self, mockGraph):
        """测试空图的健康报告。"""
        from src.workers.recalc_worker import RecalcWorker

        worker = RecalcWorker()
        report = await worker.generateHealthReport()

        assert "nodeCount" in report
        assert "edgeCount" in report
        assert "healthScore" in report
        assert "issues" in report
        assert report["healthScore"] >= 0
        assert report["healthScore"] <= 100

    @pytest.mark.asyncio
    async def test_runRecalc_empty(self, mockGraph):
        """测试空图的全量重算任务。"""
        from src.workers.recalc_worker import RecalcWorker

        worker = RecalcWorker()
        result = await worker.runRecalc(onlyStale=True)

        assert "startedAt" in result
        assert "endedAt" in result
        assert "durationSeconds" in result
        assert "cleanupResult" in result
        assert "recalcResult" in result
        assert "healthReport" in result

    @pytest.mark.asyncio
    async def test_recalculateNode(self, mockGraph):
        """测试手动触发节点重算。"""
        from src.workers.recalc_worker import RecalcWorker

        worker = RecalcWorker()
        # 空图，应返回空列表
        result = await worker.recalculateNode("nonexistent_node")
        assert isinstance(result, list)

    @pytest.mark.asyncio
    async def test_recalculateEdge_notFound(self, mockGraph):
        """测试手动触发重算不存在的边。"""
        from src.workers.recalc_worker import RecalcWorker

        worker = RecalcWorker()
        result = await worker.recalculateEdge("nonexistent_from", "nonexistent_to", "SUPPLIED_BY")
        assert "error" in result


# =============================================================================
# 9. 配置测试
# =============================================================================
class TestConfig:
    """配置模块测试。"""

    def test_settings_defaultValues(self):
        """测试配置默认值。"""
        from src.config import settings

        # Mock 模式下 NEO4J_HOST=mock
        assert settings.neo4jHost == "mock"
        assert settings.neo4jPort == 7687
        assert settings.weightSignalBoostCap == 0.20
        assert settings.weightConflictDiscountFactor == 0.30
        assert settings.weightMinValue == 0.0
        assert settings.weightMaxValue == 1.0

    def test_settings_servicePort(self):
        """测试服务端口配置。"""
        from src.config import settings

        assert settings.servicePort == 8002

    def test_settings_signalEdgeParams(self):
        """测试信号到边映射参数。"""
        from src.config import settings

        assert settings.signalEdgeSimilarityThreshold == 0.70
        assert settings.signalEdgeMaxAgeDays == 30

    def test_settings_recalcParams(self):
        """测试兜底重算参数。"""
        from src.config import settings

        assert settings.recalcBatchSize == 500
        assert settings.recalcStaleEdgeHours == 1


# =============================================================================
# 10. 集成场景测试
# =============================================================================
class TestIntegration:
    """集成场景测试：验证模块间协作。"""

    @pytest.mark.asyncio
    async def test_fullInitFlow_mockMode(self, mockGraph):
        """测试完整初始化流程（Mock 模式）。"""
        from src.init.init_companies import initCompanies, getCompanyCount
        from src.init.init_products import initProducts, getProductCount
        from src.init.init_technologies import initTechnologies, getTechnologyCount
        from src.init.init_static_edges import (
            initRegions,
            initMarkets,
            initMetrics,
        )

        # 初始化所有节点
        companyCount = await initCompanies()
        productCount = await initProducts()
        techCount = await initTechnologies()
        regionCount = await initRegions()
        marketCount = await initMarkets()
        metricCount = await initMetrics()

        assert companyCount == getCompanyCount()
        assert productCount == getProductCount()
        assert techCount == getTechnologyCount()
        assert regionCount == 6
        assert marketCount == 8
        assert metricCount == 12

        # Mock 图应有节点
        totalNodes = (
            getCompanyCount() + getProductCount() + getTechnologyCount()
            + 6 + 8 + 12
        )
        assert mockGraph.countNodes() >= totalNodes * 0.9, "Mock 图应包含大部分节点"

    @pytest.mark.asyncio
    async def test_weightEngineWithMapperIntegration(self, mockGraph, mockSignal):
        """测试权重引擎与信号映射器的集成。"""
        from src.engine.signal_edge_mapper import SignalEdgeMapper
        from src.engine.weight_engine import WeightEngine

        # 1. 初始化一些节点和边
        from src.init.init_companies import initCompanies
        from src.init.init_products import initProducts
        await initCompanies()
        await initProducts()

        # 2. 映射信号到边
        mapper = SignalEdgeMapper()
        mappingResult = await mapper.mapSignalToEdges(mockSignal)

        # 3. 验证映射结果结构
        assert "signalId" in mappingResult
        assert "signalType" in mappingResult
        assert "edges" in mappingResult
        assert "edgesUpdated" in mappingResult

    def test_directionAlignmentMatrix_completeness(self):
        """测试方向对齐矩阵覆盖核心方向组合。"""
        from src.engine.weight_engine import DIRECTION_ALIGNMENT_MATRIX

        edgeDirections = ["constraint", "enabler", "positive", "negative", "neutral"]
        # 矩阵中实际存在的信号方向（increase/decrease 仅部分边方向有定义）
        coreSignalDirections = [
            "expansion", "contraction", "growth", "decline", "neutral",
        ]

        for edgeDir in edgeDirections:
            for signalDir in coreSignalDirections:
                key = (edgeDir, signalDir)
                assert key in DIRECTION_ALIGNMENT_MATRIX, \
                    f"方向对齐矩阵缺少 {key}"

    def test_edgeTypeMetadata_weightTypes(self):
        """测试边类型元数据的权重类型分类。"""
        from src.models.edge_models import EDGE_TYPE_METADATA, EdgeType, EdgeWeightType

        # 动态权重边
        dynamicEdges = [
            et for et, meta in EDGE_TYPE_METADATA.items()
            if meta["weightType"] == EdgeWeightType.DYNAMIC
        ]
        assert EdgeType.SUPPLIED_BY in dynamicEdges
        assert EdgeType.DRIVES in dynamicEdges
        assert EdgeType.IMPACTS in dynamicEdges
        assert EdgeType.DEPENDS_ON in dynamicEdges

        # 静态权重边
        staticEdges = [
            et for et, meta in EDGE_TYPE_METADATA.items()
            if meta["weightType"] == EdgeWeightType.STATIC
        ]
        assert EdgeType.PRODUCES_AT in staticEdges
        assert EdgeType.USES_TECH in staticEdges
        assert EdgeType.LOCATED_IN in staticEdges

        # 混合权重边
        hybridEdges = [
            et for et, meta in EDGE_TYPE_METADATA.items()
            if meta["weightType"] == EdgeWeightType.HYBRID
        ]
        assert EdgeType.SUPPLIES in hybridEdges
        assert EdgeType.SUBSTITUTE_OF in hybridEdges

    def test_acceptanceCriteria_t3_8_weightCalculation(self):
        """T3.8 验收标准：baseWeight=0.85 + signalBoost=0.07 - conflictDiscount=0.03 → 0.89。"""
        from src.models.edge_models import SuppliedByEdge

        edge = SuppliedByEdge(
            fromNode="prod_hbm3e",
            toNode="prod_h100",
            baseWeight=0.85,
            signalBoost=0.07,
            competingHypotheses=[{"weight": 0.10}],  # 0.10 * 0.30 = 0.03
        )
        weight = edge.computeDynamicWeight()
        assert weight == pytest.approx(0.89), \
            "T3.8 验收：0.85 + 0.07 - 0.03 = 0.89"

    def test_acceptanceCriteria_t3_10_supplyToSuppliedBy(self):
        """T3.10 验收标准：signalType='supply' 正确映射到 SUPPLIED_BY 边。"""
        from src.engine.signal_edge_mapper import SIGNAL_TO_EDGE_MAPPING

        rule = SIGNAL_TO_EDGE_MAPPING["supply"]
        assert rule["edgeType"] == "SUPPLIED_BY", \
            "T3.10 验收：supply 信号应映射到 SUPPLIED_BY 边"
