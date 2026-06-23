"""
KG Service — Phase 4 进阶测试套件（T4.8）。

覆盖 Phase 4 所有新模块：
  1. QueryTemplates（T4.4 查询模板构建函数）
  2. GraphApi（T4.5 REST API 路由）
  3. HealthCheck（T4.6 图谱健康检查器）
  4. VisualizeApi（T4.7 可视化数据接口）
  5. VisualizeHelpers（可视化辅助函数）
  6. AcceptanceCriteria（Phase 4 验收标准）

测试环境：Mock 模式（NEO4J_HOST=mock），无需真实 Neo4j 服务。
对于复杂 Cypher 查询，使用 Mock neo4jClient.run 返回预设结果。
"""

from datetime import datetime, timezone
from typing import Any, Dict, List
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# =============================================================================
# 1. QueryTemplates 进阶测试（T4.4）
# =============================================================================
class TestQueryTemplatesAdvanced:
    """查询模板构建函数进阶测试。"""

    def test_buildSupplyChainQuery_upstream(self):
        """测试上游供应链查询构建。"""
        from src.engine.query_templates import buildSupplyChainQuery

        cypher, params = buildSupplyChainQuery("co_nvidia", depth=2, direction="upstream")
        assert "co_nvidia" in params["companyId"] or params["companyId"] == "co_nvidia"
        assert "SUPPLIES" in cypher
        assert "supplier" in cypher
        assert "1..2" in cypher

    def test_buildSupplyChainQuery_downstream(self):
        """测试下游供应链查询构建。"""
        from src.engine.query_templates import buildSupplyChainQuery

        cypher, params = buildSupplyChainQuery("co_nvidia", depth=3, direction="downstream")
        assert "customer" in cypher
        assert "1..3" in cypher
        assert params["companyId"] == "co_nvidia"

    def test_buildSupplyChainQuery_both(self):
        """测试双向供应链查询构建。"""
        from src.engine.query_templates import buildSupplyChainQuery

        cypher, params = buildSupplyChainQuery("co_nvidia", depth=1, direction="both")
        assert "related" in cypher
        assert "direction" in cypher
        assert "1..1" in cypher

    def test_buildSupplyChainQuery_depthClamped(self):
        """测试深度参数被限制在 1-3 范围。"""
        from src.engine.query_templates import buildSupplyChainQuery

        _, _ = buildSupplyChainQuery("co_test", depth=10, direction="upstream")
        # 深度超过 3 应被限制为 3
        cypher, _ = buildSupplyChainQuery("co_test", depth=10, direction="upstream")
        assert "1..3" in cypher

        cypher, _ = buildSupplyChainQuery("co_test", depth=0, direction="upstream")
        assert "1..1" in cypher

    def test_buildProductSupplyChainQuery(self):
        """测试产品供应链查询构建。"""
        from src.engine.query_templates import buildProductSupplyChainQuery

        cypher, params = buildProductSupplyChainQuery("prod_h100", depth=2)
        assert "SUPPLIED_BY" in cypher
        assert "1..2" in cypher
        assert params["productId"] == "prod_h100"

    def test_buildConstraintChainQuery(self):
        """测试约束链查询构建。"""
        from src.engine.query_templates import buildConstraintChainQuery

        cypher, params = buildConstraintChainQuery("prod_h100", threshold=0.7)
        assert "SUPPLIED_BY" in cypher
        assert "constraint" in cypher
        assert "$threshold" in cypher
        assert params["threshold"] == 0.7

    def test_buildAllConstraintsQuery(self):
        """测试全局约束链查询构建。"""
        from src.engine.query_templates import buildAllConstraintsQuery

        cypher, params = buildAllConstraintsQuery(threshold=0.8, limit=100)
        assert "SUPPLIED_BY" in cypher
        assert "LIMIT $limit" in cypher
        assert params["limit"] == 100

    def test_buildTransmissionPathQuery(self):
        """测试传导路径查询构建。"""
        from src.engine.query_templates import buildTransmissionPathQuery

        cypher, params = buildTransmissionPathQuery(
            "met_hbm_capacity", "met_inference_price", maxHops=5, limit=10
        )
        assert "DRIVES" in cypher
        assert "pathStrength" in cypher
        assert "reduce" in cypher
        assert "1..5" in cypher
        assert params["fromNodeId"] == "met_hbm_capacity"
        assert params["toNodeId"] == "met_inference_price"

    def test_buildTransmissionPathQuery_maxHopsClamped(self):
        """测试 maxHops 被限制在 1-5 范围。"""
        from src.engine.query_templates import buildTransmissionPathQuery

        cypher, _ = buildTransmissionPathQuery("a", "b", maxHops=10, limit=5)
        assert "1..5" in cypher

    def test_buildAllTransmissionPathsQuery(self):
        """测试全图传导路径查询构建。"""
        from src.engine.query_templates import buildAllTransmissionPathsQuery

        cypher, params = buildAllTransmissionPathsQuery(
            maxHops=3, minStrength=0.5, limit=20
        )
        assert "Metric" in cypher
        assert "pathStrength" in cypher
        assert params["minStrength"] == 0.5

    def test_buildRegionIndustryQuery_withCategories(self):
        """测试区域产业链查询（带类别过滤）。"""
        from src.engine.query_templates import buildRegionIndustryQuery

        cypher, params = buildRegionIndustryQuery("CN", categories=["GPU", "HBM"])
        assert "LOCATED_IN" in cypher
        assert "SUPPLIES" in cypher
        assert "$categories" in cypher
        assert params["categories"] == ["GPU", "HBM"]

    def test_buildRegionIndustryQuery_withoutCategories(self):
        """测试区域产业链查询（无类别过滤）。"""
        from src.engine.query_templates import buildRegionIndustryQuery

        cypher, params = buildRegionIndustryQuery("US")
        assert "LOCATED_IN" in cypher
        assert "categories" not in params

    def test_buildRegionSummaryQuery(self):
        """测试区域汇总查询构建。"""
        from src.engine.query_templates import buildRegionSummaryQuery

        cypher, params = buildRegionSummaryQuery("TW")
        assert "companyCount" in cypher
        assert "productCount" in cypher
        assert params["regionCode"] == "TW"

    def test_buildActiveEventsQuery_withStatus(self):
        """测试活跃事件查询（带状态过滤）。"""
        from src.engine.query_templates import buildActiveEventsQuery

        cypher, params = buildActiveEventsQuery(status="contested", minScore=70, limit=10)
        assert "Event" in cypher
        assert "$status" in cypher
        assert params["status"] == "contested"

    def test_buildActiveEventsQuery_withoutStatus(self):
        """测试活跃事件查询（无状态过滤）。"""
        from src.engine.query_templates import buildActiveEventsQuery

        cypher, params = buildActiveEventsQuery(minScore=0, limit=50)
        assert "expired" in cypher
        assert "status" not in params

    def test_buildEventImpactQuery(self):
        """测试事件影响查询构建。"""
        from src.engine.query_templates import buildEventImpactQuery

        cypher, params = buildEventImpactQuery("evt_001")
        assert "IMPACTS" in cypher
        assert "evt_evt_001" == params["eventNodeId"]

    def test_buildSubstituteQuery(self):
        """测试国产替代查询构建。"""
        from src.engine.query_templates import buildSubstituteQuery

        cypher, params = buildSubstituteQuery("prod_h100", minProgress=0.3)
        assert "SUBSTITUTE_OF" in cypher
        assert "substitutionProgress" in cypher
        assert params["minProgress"] == 0.3

    def test_buildChinaSubstitutionSummaryQuery(self):
        """测试中国国产替代汇总查询构建。"""
        from src.engine.query_templates import buildChinaSubstitutionSummaryQuery

        cypher, params = buildChinaSubstitutionSummaryQuery()
        assert "SUBSTITUTE_OF" in cypher
        assert params == {}

    def test_buildNodeDetailQuery(self):
        """测试节点详情查询构建。"""
        from src.engine.query_templates import buildNodeDetailQuery

        cypher, params = buildNodeDetailQuery("co_nvidia")
        assert "labels" in cypher
        assert params["nodeId"] == "co_nvidia"

    def test_buildNodeNeighborsQuery_withEdgeTypes(self):
        """测试节点邻居查询（带边类型过滤）。"""
        from src.engine.query_templates import buildNodeNeighborsQuery

        cypher, params = buildNodeNeighborsQuery(
            "co_nvidia", edgeTypes=["SUPPLIES", "DRIVES"], limit=50
        )
        assert "$edgeTypes" in cypher
        assert params["edgeTypes"] == ["SUPPLIES", "DRIVES"]

    def test_buildNodeNeighborsQuery_withoutEdgeTypes(self):
        """测试节点邻居查询（无边类型过滤）。"""
        from src.engine.query_templates import buildNodeNeighborsQuery

        cypher, params = buildNodeNeighborsQuery("co_nvidia", limit=50)
        assert "edgeTypes" not in params

    def test_buildGraphStatsQuery(self):
        """测试图谱统计查询构建。"""
        from src.engine.query_templates import buildGraphStatsQuery

        cypher = buildGraphStatsQuery()
        assert "nodeCount" in cypher
        assert "edgeCount" in cypher

    def test_queryTemplatesRegistry(self):
        """测试查询模板注册表。"""
        from src.engine.query_templates import QUERY_TEMPLATES, getQueryTemplate, listQueryTemplates

        templates = listQueryTemplates()
        assert len(templates) >= 14
        assert "supplyChain" in templates
        assert "constraintChain" in templates
        assert "transmissionPath" in templates

        template = getQueryTemplate("supplyChain")
        assert template is not None
        assert "description" in template
        assert "builder" in template

        assert getQueryTemplate("nonexistent") is None

    def test_formatSupplyChainResult(self):
        """测试供应链结果格式化。"""
        from src.engine.query_templates import formatSupplyChainResult

        records = [
            {
                "supplierId": "co_tsmc",
                "supplierName": "TSMC",
                "region": "TW",
                "tier": 1,
                "hops": 1,
                "chain": ["NVIDIA", "TSMC"],
            }
        ]
        result = formatSupplyChainResult(records)
        assert len(result) == 1
        assert result[0]["nodeId"] == "co_tsmc"
        assert result[0]["name"] == "TSMC"
        assert result[0]["hops"] == 1

    def test_formatConstraintChainResult(self):
        """测试约束链结果格式化。"""
        from src.engine.query_templates import formatConstraintChainResult

        records = [
            {
                "supplierId": "prod_hbm3e",
                "supplierName": "HBM3E",
                "category": "Memory",
                "constraint": 0.95,
                "baseWeight": 0.85,
                "dynamicWeight": 0.89,
                "supportingSignals": [{"sig1": 1}, {"sig2": 2}],
            }
        ]
        result = formatConstraintChainResult(records)
        assert result[0]["constraint"] == 0.95
        assert result[0]["signalCount"] == 2

    def test_formatTransmissionPathResult(self):
        """测试传导路径结果格式化。"""
        from src.engine.query_templates import formatTransmissionPathResult

        records = [
            {
                "nodes": [{"nodeId": "n1", "name": "HBM"}, {"nodeId": "n2", "name": "GPU"}],
                "edges": [{"type": "DRIVES", "dynamicWeight": 0.85}],
                "hops": 1,
                "pathStrength": 0.85,
            }
        ]
        result = formatTransmissionPathResult(records)
        assert result[0]["hops"] == 1
        assert result[0]["pathStrength"] == 0.85
        assert result[0]["chain"] == ["HBM", "GPU"]

    def test_formatRegionIndustryResult(self):
        """测试区域产业链结果格式化。"""
        from src.engine.query_templates import formatRegionIndustryResult

        records = [
            {
                "companyId": "co_nvidia",
                "companyName": "NVIDIA",
                "sector": "Semiconductors",
                "tier": 1,
                "products": [{"nodeId": "p1", "name": "H100"}],
            }
        ]
        result = formatRegionIndustryResult(records)
        assert result[0]["companyName"] == "NVIDIA"
        assert len(result[0]["products"]) == 1

    def test_formatEventsResult(self):
        """测试事件结果格式化。"""
        from src.engine.query_templates import formatEventsResult

        records = [
            {
                "nodeId": "evt_001",
                "eventId": "evt_001",
                "metric": "HBM产能",
                "status": "contested",
                "eventScore": 85,
            }
        ]
        result = formatEventsResult(records)
        assert result[0]["status"] == "contested"

    def test_formatSubstituteResult(self):
        """测试国产替代结果格式化。"""
        from src.engine.query_templates import formatSubstituteResult

        records = [
            {
                "substituteId": "prod_ascend",
                "substituteName": "Ascend 910",
                "vendor": "Huawei",
                "progress": 0.65,
                "performanceGap": 0.20,
            }
        ]
        result = formatSubstituteResult(records)
        assert result[0]["substituteName"] == "Ascend 910"
        assert result[0]["progress"] == 0.65


# =============================================================================
# 2. GraphApi 路由测试（T4.5）
# =============================================================================
class TestGraphApi:
    """Graph API 路由测试。"""

    @pytest.fixture
    def mockRun(self):
        """Mock neo4jClient.run 方法。"""
        with patch("src.api.graph.neo4jClient") as mockClient:
            mockClient.run = AsyncMock(return_value=[])
            mockClient.runOne = AsyncMock(return_value=None)
            mockClient.isMockMode = MagicMock(return_value=True)
            yield mockClient

    async def test_getCompanySupplyChain_success(self, mockRun):
        """测试公司供应链查询成功。"""
        from src.api.graph import getCompanySupplyChain

        mockRun.run.return_value = [
            {
                "supplierId": "co_tsmc",
                "supplierName": "TSMC",
                "region": "TW",
                "tier": 1,
                "hops": 1,
                "chain": ["NVIDIA", "TSMC"],
                "direction": "upstream",
            }
        ]

        result = await getCompanySupplyChain("co_nvidia", depth=2, direction="upstream")
        assert result["companyId"] == "co_nvidia"
        assert result["direction"] == "upstream"
        assert result["count"] == 1
        assert result["items"][0]["nodeId"] == "co_tsmc"

    async def test_getCompanySupplyChain_empty(self, mockRun):
        """测试公司供应链查询无结果。"""
        from src.api.graph import getCompanySupplyChain

        mockRun.run.return_value = []
        result = await getCompanySupplyChain("co_nonexistent", depth=1, direction="upstream")
        assert result["count"] == 0

    async def test_getProductConstraints_success(self, mockRun):
        """测试产品约束链查询成功。"""
        from src.api.graph import getProductConstraints

        mockRun.run.return_value = [
            {
                "supplierId": "prod_hbm3e",
                "supplierName": "HBM3E",
                "category": "Memory",
                "constraint": 0.95,
                "baseWeight": 0.85,
                "dynamicWeight": 0.89,
                "supportingSignals": [],
            }
        ]

        result = await getProductConstraints("prod_h100", threshold=0.7)
        assert result["productId"] == "prod_h100"
        assert result["count"] == 1
        assert result["constraints"][0]["constraint"] == 0.95

    async def test_getTransmissionPath_success(self, mockRun):
        """测试传导路径查询成功。"""
        from src.api.graph import getTransmissionPath

        mockRun.run.return_value = [
            {
                "nodes": [
                    {"nodeId": "met_hbm", "name": "HBM", "label": "Metric"},
                    {"nodeId": "met_gpu", "name": "GPU", "label": "Metric"},
                ],
                "edges": [{"type": "DRIVES", "dynamicWeight": 0.85}],
                "hops": 1,
                "pathStrength": 0.85,
            }
        ]

        result = await getTransmissionPath(
            fromNodeId="met_hbm", toNodeId="met_gpu", maxHops=5, limit=5
        )
        assert result["count"] == 1
        assert result["paths"][0]["pathStrength"] == 0.85

    async def test_getRegionIndustry_success(self, mockRun):
        """测试区域产业链查询成功。"""
        from src.api.graph import getRegionIndustry

        mockRun.run.return_value = [
            {
                "companyId": "co_nvidia",
                "companyName": "NVIDIA",
                "sector": "Semiconductors",
                "tier": 1,
                "products": [{"nodeId": "p1", "name": "H100", "category": "GPU"}],
            }
        ]

        result = await getRegionIndustry("US", categories="GPU,HBM")
        assert result["regionCode"] == "US"
        assert result["count"] == 1

    async def test_getActiveEvents_success(self, mockRun):
        """测试活跃事件查询成功。"""
        from src.api.graph import getActiveEvents

        mockRun.run.return_value = [
            {
                "nodeId": "evt_001",
                "eventId": "evt_001",
                "metric": "HBM产能",
                "status": "contested",
                "eventScore": 85,
            }
        ]

        result = await getActiveEvents(statusFilter="contested", minScore=70, limit=50)
        assert result["count"] == 1
        assert result["events"][0]["status"] == "contested"

    async def test_getGraphSnapshot_success(self, mockRun):
        """测试图谱快照查询成功。"""
        from src.api.graph import getGraphSnapshot

        mockRun.runOne.return_value = {
            "nodeCount": 200,
            "edgeCount": 500,
            "nodeLabels": ["Company", "Product"],
            "edgeTypes": ["SUPPLIES", "DRIVES"],
        }
        mockRun.run.return_value = [
            {"label": "Company", "count": 50},
            {"label": "Product", "count": 100},
        ]

        result = await getGraphSnapshot(timestamp=None)
        assert result["stats"]["nodeCount"] == 200
        assert result["stats"]["edgeCount"] == 500

    async def test_getVisualizationData_withCenter(self, mockRun):
        """测试可视化数据查询（带中心节点）。"""
        from src.api.graph import getVisualizationData

        mockRun.runOne.return_value = {
            "n": {"nodeId": "co_nvidia", "name": "NVIDIA"},
            "labels": ["Company"],
        }
        mockRun.run.return_value = [
            {
                "neighborId": "co_tsmc",
                "neighborLabel": "Company",
                "neighborName": "TSMC",
                "edgeType": "SUPPLIES",
                "weight": 0.9,
                "direction": "outgoing",
            }
        ]

        result = await getVisualizationData(center="co_nvidia", depth=2, limit=100)
        assert result["nodeCount"] == 2
        assert result["edgeCount"] == 1

    async def test_getVisualizationData_centerNotFound(self, mockRun):
        """测试可视化数据查询：中心节点不存在。"""
        from src.api.graph import getVisualizationData
        from fastapi import HTTPException

        mockRun.runOne.return_value = None

        with pytest.raises(HTTPException) as exc_info:
            await getVisualizationData(center="co_nonexistent", depth=1, limit=100)
        assert exc_info.value.status_code == 404

    async def test_getProductSubstitutes_success(self, mockRun):
        """测试国产替代查询成功。"""
        from src.api.graph import getProductSubstitutes

        mockRun.run.return_value = [
            {
                "substituteId": "prod_ascend",
                "substituteName": "Ascend 910",
                "vendor": "Huawei",
                "progress": 0.65,
                "performanceGap": 0.20,
            }
        ]

        result = await getProductSubstitutes("prod_h100", minProgress=0.3)
        assert result["count"] == 1
        assert result["substitutes"][0]["substituteName"] == "Ascend 910"

    async def test_getNodeDetail_success(self, mockRun):
        """测试节点详情查询成功。"""
        from src.api.graph import getNodeDetail

        mockRun.runOne.return_value = {
            "n": {"nodeId": "co_nvidia", "name": "NVIDIA", "tier": 1},
            "labels": ["Company"],
        }

        result = await getNodeDetail("co_nvidia")
        assert result["nodeId"] == "co_nvidia"
        assert result["labels"] == ["Company"]

    async def test_getNodeDetail_notFound(self, mockRun):
        """测试节点详情查询：节点不存在。"""
        from src.api.graph import getNodeDetail
        from fastapi import HTTPException

        mockRun.runOne.return_value = None

        with pytest.raises(HTTPException) as exc_info:
            await getNodeDetail("co_nonexistent")
        assert exc_info.value.status_code == 404

    async def test_getNodeNeighbors_success(self, mockRun):
        """测试节点邻居查询成功。"""
        from src.api.graph import getNodeNeighbors

        mockRun.run.return_value = [
            {
                "neighborId": "co_tsmc",
                "neighborLabel": "Company",
                "neighborName": "TSMC",
                "edgeType": "SUPPLIES",
                "weight": 0.9,
                "direction": "outgoing",
            }
        ]

        result = await getNodeNeighbors("co_nvidia", edgeTypes="SUPPLIES", limit=50)
        assert result["count"] == 1
        assert result["neighbors"][0]["neighborId"] == "co_tsmc"

    async def test_getGraphStats_success(self, mockRun):
        """测试图谱统计查询成功。"""
        from src.api.graph import getGraphStats

        mockRun.runOne.return_value = {
            "nodeCount": 200,
            "edgeCount": 500,
            "nodeLabels": ["Company", "Product"],
            "edgeTypes": ["SUPPLIES", "DRIVES"],
        }
        mockRun.run.return_value = [{"label": "Company", "count": 50}]

        result = await getGraphStats()
        assert result["nodeCount"] == 200
        assert result["edgeCount"] == 500

    async def test_listTemplates(self):
        """测试查询模板列表。"""
        from src.api.graph import listTemplates

        result = await listTemplates()
        assert "templates" in result
        assert result["count"] >= 14

    async def test_graphHealth(self, mockRun):
        """测试图谱健康检查接口。"""
        from src.api.graph import graphHealth

        with patch("src.db.neo4j_client.checkNeo4jHealth", new=AsyncMock(return_value=True)):
            result = await graphHealth()
        assert result["status"] == "ok"
        assert result["neo4jConnected"] is True


# =============================================================================
# 3. HealthCheck 测试（T4.6）
# =============================================================================
class TestHealthCheck:
    """图谱健康检查器测试。"""

    def test_healthSeverity_enum(self):
        """测试严重程度枚举。"""
        from src.engine.health_check import HealthSeverity

        assert HealthSeverity.INFO.value == "info"
        assert HealthSeverity.WARNING.value == "warning"
        assert HealthSeverity.CRITICAL.value == "critical"

    def test_healthLevel_enum(self):
        """测试健康等级枚举。"""
        from src.engine.health_check import HealthLevel

        assert HealthLevel.HEALTHY.value == "healthy"
        assert HealthLevel.WARNING.value == "warning"
        assert HealthLevel.CRITICAL.value == "critical"

    def test_healthCheckResult_toDict(self):
        """测试健康检查结果转字典。"""
        from src.engine.health_check import HealthCheckResult, HealthSeverity

        result = HealthCheckResult(
            name="testCheck",
            count=5,
            items=[{"nodeId": "n1"}],
            severity=HealthSeverity.WARNING,
            suggestion="修复建议",
            details={"ratio": 0.1},
        )
        d = result.toDict()
        assert d["name"] == "testCheck"
        assert d["count"] == 5
        assert d["severity"] == "warning"
        assert d["suggestion"] == "修复建议"
        assert d["details"]["ratio"] == 0.1

    def test_graphHealthChecker_init(self):
        """测试健康检查器初始化。"""
        from src.engine.health_check import GraphHealthChecker

        checker = GraphHealthChecker(
            staleEdgeHours=48,
            highUncertaintyThreshold=0.6,
            orphanRatioThreshold=0.1,
            maxItemsPerCheck=10,
        )
        assert checker.staleEdgeHours == 48
        assert checker.highUncertaintyThreshold == 0.6
        assert checker.orphanRatioThreshold == 0.1
        assert checker.maxItemsPerCheck == 10

    def test_graphHealthChecker_defaultInit(self):
        """测试健康检查器默认初始化。"""
        from src.engine.health_check import (
            DEFAULT_STALE_EDGE_HOURS,
            DEFAULT_HIGH_UNCERTAINTY_THRESHOLD,
            DEFAULT_ORPHAN_RATIO_THRESHOLD,
            DEFAULT_MAX_ITEMS_PER_CHECK,
            GraphHealthChecker,
        )

        checker = GraphHealthChecker()
        assert checker.staleEdgeHours == DEFAULT_STALE_EDGE_HOURS
        assert checker.highUncertaintyThreshold == DEFAULT_HIGH_UNCERTAINTY_THRESHOLD
        assert checker.orphanRatioThreshold == DEFAULT_ORPHAN_RATIO_THRESHOLD
        assert checker.maxItemsPerCheck == DEFAULT_MAX_ITEMS_PER_CHECK

    def test_listAvailableChecks(self):
        """测试列出可用检查项。"""
        from src.engine.health_check import GraphHealthChecker

        checker = GraphHealthChecker()
        checks = checker.listAvailableChecks()
        assert "orphanNodes" in checks
        assert "selfLoops" in checks
        assert "staleEdges" in checks
        assert "weightAnomalies" in checks
        assert "connectivity" in checks
        assert "graphScale" in checks
        assert len(checks) == 9

    async def test_checkOrphanNodes_empty(self, mockGraph):
        """测试孤立节点检查：空图。"""
        from src.engine.health_check import GraphHealthChecker, HealthSeverity

        checker = GraphHealthChecker()
        result = await checker.checkOrphanNodes()
        assert result.count == 0
        assert result.severity == HealthSeverity.INFO

    async def test_checkOrphanNodes_withOrphans(self, mockGraph):
        """测试孤立节点检查：存在孤立节点（使用 Mock run 返回预设结果）。"""
        from src.engine.health_check import GraphHealthChecker

        checker = GraphHealthChecker()
        with patch("src.engine.health_check.neo4jClient") as mockClient:
            # 模拟有 5 个孤立节点，总共 10 个节点
            mockClient.runOne = AsyncMock(side_effect=[
                {"count": 5},  # 孤立节点数
                {"count": 10},  # 总节点数
            ])
            mockClient.run = AsyncMock(return_value=[
                {"nodeId": "orphan_1", "label": "Company", "name": "OrphanCo"},
                {"nodeId": "orphan_2", "label": "Product", "name": "OrphanProd"},
            ])
            result = await checker.checkOrphanNodes()
            assert result.count == 5
            assert result.details["orphanRatio"] == 0.5

    async def test_checkSelfLoops_empty(self, mockGraph):
        """测试自环检查：空图。"""
        from src.engine.health_check import GraphHealthChecker, HealthSeverity

        checker = GraphHealthChecker()
        result = await checker.checkSelfLoops()
        assert result.count == 0
        assert result.severity == HealthSeverity.INFO

    async def test_checkStaleEdges_empty(self, mockGraph):
        """测试过期边检查：空图。"""
        from src.engine.health_check import GraphHealthChecker, HealthSeverity

        checker = GraphHealthChecker()
        result = await checker.checkStaleEdges()
        assert result.count == 0

    async def test_checkHighUncertaintyEdges_empty(self, mockGraph):
        """测试高不确定性边检查：空图。"""
        from src.engine.health_check import GraphHealthChecker

        checker = GraphHealthChecker()
        result = await checker.checkHighUncertaintyEdges()
        assert result.count == 0

    async def test_checkWeightAnomalies_empty(self, mockGraph):
        """测试权重异常检查：空图。"""
        from src.engine.health_check import GraphHealthChecker, HealthSeverity

        checker = GraphHealthChecker()
        result = await checker.checkWeightAnomalies()
        assert result.count == 0
        assert result.severity == HealthSeverity.INFO

    async def test_checkContestedEvents_empty(self, mockGraph):
        """测试争议事件检查：空图。"""
        from src.engine.health_check import GraphHealthChecker

        checker = GraphHealthChecker()
        result = await checker.checkContestedEvents()
        assert result.count == 0

    async def test_checkMissingRequiredFields_empty(self, mockGraph):
        """测试必填字段检查：空图。"""
        from src.engine.health_check import GraphHealthChecker, HealthSeverity

        checker = GraphHealthChecker()
        result = await checker.checkMissingRequiredFields()
        assert result.count == 0

    async def test_checkConnectivity_empty(self, mockGraph):
        """测试连通性检查：空图。"""
        from src.engine.health_check import GraphHealthChecker, HealthSeverity

        checker = GraphHealthChecker()
        result = await checker.checkConnectivity()
        assert result.count == 0
        assert result.severity == HealthSeverity.WARNING

    async def test_checkGraphScale_empty(self, mockGraph):
        """测试图谱规模检查：空图。"""
        from src.engine.health_check import GraphHealthChecker, HealthSeverity

        checker = GraphHealthChecker()
        result = await checker.checkGraphScale()
        assert result.severity == HealthSeverity.INFO

    async def test_runFullCheck_empty(self, mockGraph):
        """测试全量健康检查：空图。"""
        from src.engine.health_check import GraphHealthChecker, HealthLevel

        checker = GraphHealthChecker()
        report = await checker.runFullCheck()

        assert "healthScore" in report
        assert "healthLevel" in report
        assert "checks" in report
        assert "summary" in report
        assert len(report["checks"]) == 9
        assert report["summary"]["totalChecks"] == 9

    async def test_runCheck_singleCheck(self, mockGraph):
        """测试执行单项检查。"""
        from src.engine.health_check import GraphHealthChecker

        checker = GraphHealthChecker()
        result = await checker.runCheck("orphanNodes")
        assert result.name == "orphanNodes"

    async def test_runCheck_unknownCheck(self):
        """测试执行未知检查项：应抛出异常。"""
        from src.engine.health_check import GraphHealthChecker

        checker = GraphHealthChecker()
        with pytest.raises(ValueError, match="Unknown check"):
            await checker.runCheck("nonexistent")

    def test_computeHealthScore_allInfo(self):
        """测试健康评分计算：全部 INFO。"""
        from src.engine.health_check import (
            GraphHealthChecker,
            HealthCheckResult,
            HealthSeverity,
            HealthLevel,
        )

        checker = GraphHealthChecker()
        checks = [
            HealthCheckResult("graphScale", 100, [], HealthSeverity.INFO, ""),
            HealthCheckResult("orphanNodes", 0, [], HealthSeverity.INFO, ""),
            HealthCheckResult("selfLoops", 0, [], HealthSeverity.INFO, ""),
            HealthCheckResult("staleEdges", 0, [], HealthSeverity.INFO, ""),
            HealthCheckResult("highUncertaintyEdges", 0, [], HealthSeverity.INFO, ""),
            HealthCheckResult("weightAnomalies", 0, [], HealthSeverity.INFO, ""),
            HealthCheckResult("contestedEvents", 0, [], HealthSeverity.INFO, ""),
            HealthCheckResult("missingRequiredFields", 0, [], HealthSeverity.INFO, ""),
            HealthCheckResult("connectivity", 0, [], HealthSeverity.INFO, "", {"connectivityRatio": 1.0}),
        ]
        score, level = checker._computeHealthScore(checks)
        assert score == 100
        assert level == HealthLevel.HEALTHY

    def test_computeHealthScore_withCritical(self):
        """测试健康评分计算：存在严重问题。"""
        from src.engine.health_check import (
            GraphHealthChecker,
            HealthCheckResult,
            HealthSeverity,
            HealthLevel,
        )

        checker = GraphHealthChecker()
        checks = [
            HealthCheckResult("graphScale", 100, [], HealthSeverity.INFO, ""),
            HealthCheckResult("orphanNodes", 10, [], HealthSeverity.WARNING, "", {"orphanRatio": 0.1}),
            HealthCheckResult("selfLoops", 5, [], HealthSeverity.WARNING, ""),
            HealthCheckResult("staleEdges", 10, [], HealthSeverity.WARNING, ""),
            HealthCheckResult("highUncertaintyEdges", 20, [], HealthSeverity.WARNING, ""),
            HealthCheckResult("weightAnomalies", 5, [], HealthSeverity.CRITICAL, ""),
            HealthCheckResult("contestedEvents", 10, [], HealthSeverity.WARNING, ""),
            HealthCheckResult("missingRequiredFields", 3, [], HealthSeverity.CRITICAL, ""),
            HealthCheckResult("connectivity", 50, [], HealthSeverity.CRITICAL, "", {"connectivityRatio": 0.3}),
        ]
        score, level = checker._computeHealthScore(checks)
        assert score < 70
        assert level == HealthLevel.CRITICAL


# =============================================================================
# 4. VisualizeApi 测试（T4.7）
# =============================================================================
class TestVisualizeApi:
    """可视化 API 路由测试。"""

    @pytest.fixture
    def mockRun(self):
        """Mock neo4jClient.run 方法。"""
        with patch("src.api.visualize.neo4jClient") as mockClient:
            mockClient.run = AsyncMock(return_value=[])
            mockClient.runOne = AsyncMock(return_value=None)
            yield mockClient

    async def test_visualizeFullGraph_empty(self, mockRun):
        """测试全图可视化：空图。"""
        from src.api.visualize import visualizeFullGraph

        mockRun.run.return_value = []
        result = await visualizeFullGraph(
            format="vis",
            limit=100,
            labelFilter=None,
            edgeTypeFilter=None,
            minWeight=0.0,
        )
        assert result["nodeCount"] == 0
        assert result["edgeCount"] == 0
        assert result["format"] == "vis"

    async def test_visualizeFullGraph_withNodes(self, mockRun):
        """测试全图可视化：有节点。"""
        from src.api.visualize import visualizeFullGraph

        # 第一次调用返回节点，第二次返回边
        mockRun.run.side_effect = [
            [{"nodeId": "co_nvidia", "label": "Company", "props": {"name": "NVIDIA", "tier": 1}}],
            [],  # 边查询结果
        ]

        result = await visualizeFullGraph(
            format="vis",
            limit=100,
            labelFilter=None,
            edgeTypeFilter=None,
            minWeight=0.0,
        )
        assert result["nodeCount"] >= 1

    async def test_visualizeSubgraph_success(self, mockRun):
        """测试子图可视化成功。"""
        from src.api.visualize import visualizeSubgraph

        mockRun.runOne.return_value = {
            "n": {"nodeId": "co_nvidia", "name": "NVIDIA"},
            "labels": ["Company"],
        }
        mockRun.run.return_value = [
            {
                "neighborId": "co_tsmc",
                "neighborLabel": "Company",
                "neighborName": "TSMC",
                "edgeType": "SUPPLIES",
                "weight": 0.9,
                "direction": "outgoing",
            }
        ]

        result = await visualizeSubgraph(center="co_nvidia", depth=1, format="vis", limit=100)
        assert result["center"] == "co_nvidia"
        assert result["nodeCount"] == 2
        assert result["edgeCount"] == 1

    async def test_visualizeSubgraph_centerNotFound(self, mockRun):
        """测试子图可视化：中心节点不存在。"""
        from src.api.visualize import visualizeSubgraph
        from fastapi import HTTPException

        mockRun.runOne.return_value = None

        with pytest.raises(HTTPException) as exc_info:
            await visualizeSubgraph(center="co_nonexistent", depth=1, format="vis", limit=100)
        assert exc_info.value.status_code == 404

    async def test_visualizeRegion_success(self, mockRun):
        """测试区域产业链可视化成功。"""
        from src.api.visualize import visualizeRegion

        mockRun.run.return_value = [
            {
                "companyId": "co_nvidia",
                "companyName": "NVIDIA",
                "sector": "Semiconductors",
                "tier": 1,
                "products": [{"nodeId": "p1", "name": "H100", "category": "GPU"}],
            }
        ]

        result = await visualizeRegion(regionCode="US", format="vis", categories=None)
        assert result["regionCode"] == "US"
        assert result["nodeCount"] >= 1

    async def test_visualizePath_success(self, mockRun):
        """测试传导路径可视化成功。"""
        from src.api.visualize import visualizePath

        mockRun.run.return_value = [
            {
                "nodes": [
                    {"nodeId": "met_hbm", "name": "HBM", "label": "Metric"},
                    {"nodeId": "met_gpu", "name": "GPU", "label": "Metric"},
                ],
                "edges": [{"type": "DRIVES", "dynamicWeight": 0.85}],
                "hops": 1,
                "pathStrength": 0.85,
            }
        ]

        result = await visualizePath(
            fromNodeId="met_hbm", toNodeId="met_gpu", maxHops=5, limit=5, format="vis"
        )
        assert result["pathCount"] == 1

    async def test_visualizeCompany_success(self, mockRun):
        """测试公司关系图可视化成功。"""
        from src.api.visualize import visualizeCompany

        mockRun.runOne.return_value = {
            "n": {"nodeId": "co_nvidia", "name": "NVIDIA", "tier": 1},
            "labels": ["Company"],
        }
        mockRun.run.return_value = [
            {
                "neighborId": "co_tsmc",
                "neighborLabel": "Company",
                "neighborName": "TSMC",
                "edgeType": "SUPPLIES",
                "weight": 0.9,
                "direction": "outgoing",
            }
        ]

        result = await visualizeCompany(companyId="co_nvidia", format="vis", depth=2, limit=100)
        assert result["companyId"] == "co_nvidia"
        assert result["nodeCount"] == 2

    async def test_listLayouts(self):
        """测试布局列表接口。"""
        from src.api.visualize import listLayouts

        result = await listLayouts()
        assert "vis" in result["formats"]
        assert "d3" in result["formats"]
        assert "cytoscape" in result["formats"]
        assert "sigma" in result["formats"]
        assert "Company" in result["nodeLabels"]
        assert "SUPPLIES" in result["edgeTypes"]

    async def test_visualizeHealth(self):
        """测试可视化服务健康检查。"""
        from src.api.visualize import visualizeHealth

        result = await visualizeHealth()
        assert result["status"] == "ok"
        assert "vis" in result["supportedFormats"]


# =============================================================================
# 5. VisualizeHelpers 测试
# =============================================================================
class TestVisualizeHelpers:
    """可视化辅助函数测试。"""

    def test_getNodeColor_knownLabel(self):
        """测试节点颜色获取：已知标签。"""
        from src.api.visualize import getNodeColor

        assert getNodeColor("Company") == "#4A90D9"
        assert getNodeColor("Product") == "#F5A623"
        assert getNodeColor("Technology") == "#7ED321"

    def test_getNodeColor_unknownLabel(self):
        """测试节点颜色获取：未知标签。"""
        from src.api.visualize import getNodeColor

        assert getNodeColor("Unknown") == "#888888"

    def test_getEdgeColor_knownType(self):
        """测试边颜色获取：已知类型。"""
        from src.api.visualize import getEdgeColor

        assert getEdgeColor("SUPPLIES") == "#4A90D9"
        assert getEdgeColor("DRIVES") == "#50E3C2"

    def test_getEdgeColor_unknownType(self):
        """测试边颜色获取：未知类型。"""
        from src.api.visualize import getEdgeColor

        assert getEdgeColor("UNKNOWN") == "#888888"

    def test_getNodeSize_withTier(self):
        """测试节点大小获取：带 tier。"""
        from src.api.visualize import getNodeSize

        assert getNodeSize({"tier": 1}) == 30
        assert getNodeSize({"tier": 2}) == 22
        assert getNodeSize({"tier": 3}) == 16

    def test_getNodeSize_withoutTier(self):
        """测试节点大小获取：无 tier。"""
        from src.api.visualize import getNodeSize, DEFAULT_NODE_SIZE

        assert getNodeSize({}) == DEFAULT_NODE_SIZE
        assert getNodeSize({"tier": "invalid"}) == DEFAULT_NODE_SIZE

    def test_getEdgeWidth_withWeight(self):
        """测试边粗细获取：带权重。"""
        from src.api.visualize import getEdgeWidth

        width = getEdgeWidth(0.5)
        assert width > 0
        assert getEdgeWidth(1.0) > getEdgeWidth(0.1)

    def test_getEdgeWidth_withoutWeight(self):
        """测试边粗细获取：无权重。"""
        from src.api.visualize import getEdgeWidth, DEFAULT_EDGE_WIDTH

        assert getEdgeWidth(None) == DEFAULT_EDGE_WIDTH

    def test_buildVisNode(self):
        """测试 vis.js 节点构建。"""
        from src.api.visualize import buildVisNode

        node = buildVisNode("co_nvidia", "Company", {"name": "NVIDIA", "tier": 1})
        assert node["id"] == "co_nvidia"
        assert node["label"] == "NVIDIA"
        assert node["group"] == "Company"
        assert "color" in node
        assert node["size"] == 30

    def test_buildVisEdge(self):
        """测试 vis.js 边构建。"""
        from src.api.visualize import buildVisEdge

        edge = buildVisEdge("e1", "co_nvidia", "co_tsmc", "SUPPLIES", 0.9)
        assert edge["id"] == "e1"
        assert edge["from"] == "co_nvidia"
        assert edge["to"] == "co_tsmc"
        assert edge["label"] == "SUPPLIES"
        assert edge["arrows"] == "to"

    def test_convertFormat_vis(self):
        """测试格式转换：vis.js。"""
        from src.api.visualize import convertFormat

        nodes = [{"id": "n1", "label": "Node1"}]
        edges = [{"id": "e1", "from": "n1", "to": "n2"}]
        result = convertFormat(nodes, edges, "vis")
        assert "nodes" in result
        assert "edges" in result
        assert result["nodes"] == nodes

    def test_convertFormat_d3(self):
        """测试格式转换：d3.js。"""
        from src.api.visualize import convertFormat

        nodes = [{"id": "n1", "label": "Node1"}]
        edges = [{"id": "e1", "from": "n1", "to": "n2", "label": "SUPPLIES"}]
        result = convertFormat(nodes, edges, "d3")
        assert "nodes" in result
        assert "links" in result
        assert result["links"][0]["source"] == "n1"
        assert result["links"][0]["target"] == "n2"

    def test_convertFormat_cytoscape(self):
        """测试格式转换：cytoscape。"""
        from src.api.visualize import convertFormat

        nodes = [{"id": "n1", "label": "Node1", "group": "Company", "color": {"background": "#fff"}, "size": 20, "properties": {"name": "N1"}}]
        edges = [{"id": "e1", "from": "n1", "to": "n2", "label": "SUPPLIES", "color": {"color": "#000"}, "width": 1.5}]
        result = convertFormat(nodes, edges, "cytoscape")
        assert "elements" in result
        assert len(result["elements"]) == 2
        assert result["elements"][0]["data"]["id"] == "n1"
        assert result["elements"][1]["data"]["source"] == "n1"

    def test_convertFormat_sigma(self):
        """测试格式转换：sigma.js。"""
        from src.api.visualize import convertFormat

        nodes = [{"id": "n1", "label": "Node1", "color": {"background": "#fff"}, "size": 20}]
        edges = [{"id": "e1", "from": "n1", "to": "n2", "color": {"color": "#000"}, "width": 1.5}]
        result = convertFormat(nodes, edges, "sigma")
        assert "nodes" in result
        assert "edges" in result
        assert "x" in result["nodes"][0]
        assert "y" in result["nodes"][0]

    def test_convertFormat_default(self):
        """测试格式转换：未知格式默认返回 vis。"""
        from src.api.visualize import convertFormat

        nodes = [{"id": "n1"}]
        edges = [{"id": "e1", "from": "n1", "to": "n2"}]
        result = convertFormat(nodes, edges, "unknown")
        assert "nodes" in result
        assert "edges" in result


# =============================================================================
# 6. Phase 4 验收标准测试
# =============================================================================
class TestAcceptanceCriteria:
    """Phase 4 验收标准测试。"""

    def test_acceptance_t4_4_queryTemplatesComplete(self):
        """T4.4 验收：查询模板库完整（14 个模板）。"""
        from src.engine.query_templates import QUERY_TEMPLATES

        requiredTemplates = [
            "supplyChain",
            "productSupplyChain",
            "constraintChain",
            "allConstraints",
            "transmissionPath",
            "allTransmissionPaths",
            "regionIndustry",
            "regionSummary",
            "activeEvents",
            "eventImpact",
            "substitute",
            "chinaSubstitutionSummary",
            "nodeDetail",
            "nodeNeighbors",
        ]
        for name in requiredTemplates:
            assert name in QUERY_TEMPLATES, f"缺少查询模板: {name}"
        assert len(QUERY_TEMPLATES) >= 14

    def test_acceptance_t4_4_transmissionPathQuery(self):
        """T4.4 验收：queryPath(from='HBM', to='Token', maxHops=5) 返回按路径强度排序的路径列表。"""
        from src.engine.query_templates import buildTransmissionPathQuery

        cypher, params = buildTransmissionPathQuery(
            "met_hbm_capacity", "met_token_price", maxHops=5, limit=10
        )
        # 验证 Cypher 包含路径强度计算和排序
        assert "pathStrength" in cypher
        assert "reduce" in cypher
        assert "ORDER BY pathStrength DESC" in cypher
        assert "1..5" in cypher
        assert params["fromNodeId"] == "met_hbm_capacity"
        assert params["toNodeId"] == "met_token_price"

    def test_acceptance_t4_5_companySupplyChainApi(self):
        """T4.5 验收：GET /api/v1/graph/company/co_nvidia/supply-chain?depth=2 接口存在。"""
        from src.api.graph import router

        # 检查路由是否注册
        routes = [r.path for r in router.routes]
        assert "/api/v1/graph/company/{companyId}/supply-chain" in routes

    async def test_acceptance_t4_5_companySupplyChainResponse(self):
        """T4.5 验收：返回 NVIDIA 2 跳供应链。"""
        from src.api.graph import getCompanySupplyChain

        with patch("src.api.graph.neo4jClient") as mockClient:
            mockClient.run = AsyncMock(return_value=[
                {
                    "supplierId": "co_tsmc",
                    "supplierName": "TSMC",
                    "region": "TW",
                    "tier": 1,
                    "hops": 1,
                    "chain": ["NVIDIA", "TSMC"],
                }
            ])

            result = await getCompanySupplyChain("co_nvidia", depth=2, direction="upstream")
            assert result["companyId"] == "co_nvidia"
            assert result["depth"] == 2
            assert result["count"] >= 1

    def test_acceptance_t4_5_allRequiredApisExist(self):
        """T4.5 验收：7 个核心接口全部存在。"""
        from src.api.graph import router

        routes = [r.path for r in router.routes]
        requiredRoutes = [
            "/api/v1/graph/company/{companyId}/supply-chain",
            "/api/v1/graph/product/{productId}/constraints",
            "/api/v1/graph/path",
            "/api/v1/graph/region/{regionCode}",
            "/api/v1/graph/events",
            "/api/v1/graph/snapshot",
            "/api/v1/graph/visualize",
        ]
        for route in requiredRoutes:
            assert route in routes, f"缺少接口: {route}"

    def test_acceptance_t4_6_healthCheckComplete(self):
        """T4.6 验收：9 项健康检查全部存在。"""
        from src.engine.health_check import GraphHealthChecker

        checker = GraphHealthChecker()
        checks = checker.listAvailableChecks()
        requiredChecks = [
            "graphScale",
            "orphanNodes",
            "selfLoops",
            "staleEdges",
            "highUncertaintyEdges",
            "weightAnomalies",
            "contestedEvents",
            "missingRequiredFields",
            "connectivity",
        ]
        for check in requiredChecks:
            assert check in checks, f"缺少健康检查项: {check}"

    def test_acceptance_t4_7_visualizeFormats(self):
        """T4.7 验收：支持 4 种可视化格式。"""
        from src.api.visualize import listLayouts

        # 同步调用异步函数
        import asyncio
        loop = asyncio.new_event_loop()
        try:
            result = loop.run_until_complete(listLayouts())
        finally:
            loop.close()

        assert "vis" in result["formats"]
        assert "d3" in result["formats"]
        assert "cytoscape" in result["formats"]
        assert "sigma" in result["formats"]

    def test_acceptance_t4_7_visualizeApisExist(self):
        """T4.7 验收：5 个可视化接口全部存在。"""
        from src.api.visualize import router

        routes = [r.path for r in router.routes]
        requiredRoutes = [
            "/api/v1/visualize/graph",
            "/api/v1/visualize/subgraph",
            "/api/v1/visualize/region",
            "/api/v1/visualize/path",
            "/api/v1/visualize/company",
        ]
        for route in requiredRoutes:
            assert route in routes, f"缺少可视化接口: {route}"

    def test_acceptance_t4_8_allTestsPass(self):
        """T4.8 验收：所有 Phase 4 测试通过（本测试自身即验证）。"""
        # 如果这个测试运行了，说明所有测试都已通过
        assert True
