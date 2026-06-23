"""
Layer 5 预测验证器 — T11.4 供给约束验证器测试。

覆盖：
  - TestSupplyData: SupplyData 数据类
  - TestMockSupplyDataAdapter: Mock 数据源
  - TestExtractNode: 节点提取
  - TestSupplyVerifier: 验证器主流程
  - TestSupplyVerifierIntegration: 与 PredictionVerifier 集成
  - TestTrendForceAdapter: TrendForce 适配器（可用性检查）
  - TestFactoryFunction: 工厂函数
  - TestConstants: 常量配置
"""

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

import pytest

from feedback.verifiers.base import VerificationResult
from feedback.verifiers.supply_verifier import (
    CONSTRAINT_STATUS_ALIASES,
    CONSTRAINT_TO_DIRECTION,
    SUPPLY_NODE_MAP,
    MockSupplyDataAdapter,
    SupplyDataAdapter,
    SupplyData,
    SupplyVerifier,
    TrendForceAdapter,
    createSupplyVerifier,
)


# =============================================================================
# 辅助函数
# =============================================================================
def makePrediction(
    predictionId: str = "pred_001",
    prediction: str = "HBM 约束方向 shortage",
    direction: str = "shortage",
    predictedTiming: str = "2026 Q3",
    predictionType: str = "supply_constraint",
    metadata: Any = "__default__",
) -> Dict[str, Any]:
    """创建测试预测项。metadata=None 表示无 metadata，'__default__' 表示使用默认值。"""
    if metadata == "__default__":
        metadata = {"node": "HBM", "constraint": "shortage"}
    return {
        "predictionId": predictionId,
        "type": predictionType,
        "prediction": prediction,
        "direction": direction,
        "predictedTiming": predictedTiming,
        "confidence": 0.85,
        "verificationMethod": "TrendForce 数据",
        "metadata": metadata,
    }


def makeSupplyData(
    node: str = "HBM",
    period: str = "2026 Q3",
    constraintStatus: Optional[str] = "shortage",
    utilization: Optional[float] = 0.95,
    source: str = "TrendForce",
) -> SupplyData:
    """创建测试供给数据。"""
    return SupplyData(
        node=node,
        period=period,
        constraintStatus=constraintStatus,
        utilization=utilization,
        capacity=10.0,
        shipment=9.5,
        source=source,
        reportDate="2026-10-15",
    )


# =============================================================================
# 测试 1：SupplyData 数据类
# =============================================================================
class TestSupplyData:
    """测试 SupplyData 数据类。"""

    def test_create(self):
        """测试创建供给数据。"""
        data = SupplyData(
            node="HBM",
            period="2026 Q3",
            constraintStatus="shortage",
            utilization=0.95,
            source="TrendForce",
        )
        assert data.node == "HBM"
        assert data.constraintStatus == "shortage"
        assert data.utilization == 0.95

    def test_defaults(self):
        """测试默认值。"""
        data = SupplyData(node="HBM", period="2026 Q3")
        assert data.constraintStatus is None
        assert data.utilization is None
        assert data.source == "unknown"

    def test_toDict(self):
        """测试转字典。"""
        data = makeSupplyData()
        d = data.toDict()
        assert d["node"] == "HBM"
        assert d["constraintStatus"] == "shortage"
        assert d["source"] == "TrendForce"


# =============================================================================
# 测试 2：MockSupplyDataAdapter
# =============================================================================
class TestMockSupplyDataAdapter:
    """测试 Mock 供给数据源。"""

    def test_getSupplyData_found(self):
        """测试获取存在的供给数据。"""
        data = makeSupplyData("HBM")
        adapter = MockSupplyDataAdapter({"HBM": data})

        result = adapter.getSupplyData("HBM")
        assert result is not None
        assert result.node == "HBM"
        assert result.utilization == 0.95

    def test_getSupplyData_notFound(self):
        """测试获取不存在的供给数据。"""
        adapter = MockSupplyDataAdapter({"HBM": makeSupplyData("HBM")})

        result = adapter.getSupplyData("CoWoS")
        assert result is None

    def test_getSupplyData_emptyAdapter(self):
        """测试空数据源。"""
        adapter = MockSupplyDataAdapter()
        assert adapter.getSupplyData("HBM") is None

    def test_isAvailable(self):
        """测试数据源可用性。"""
        adapter = MockSupplyDataAdapter()
        assert adapter.isAvailable() is True

    def test_getSupplyData_withPeriod(self):
        """测试指定期间获取。"""
        data = makeSupplyData("HBM", period="2026 Q3")
        adapter = MockSupplyDataAdapter({"HBM": data})

        result = adapter.getSupplyData("HBM", period="2026 Q3")
        assert result is not None
        assert result.period == "2026 Q3"


# =============================================================================
# 测试 3：节点提取
# =============================================================================
class TestExtractNode:
    """测试供给节点提取。"""

    def setup_method(self):
        """每个测试前创建验证器。"""
        self.verifier = SupplyVerifier()

    def test_extractNode_fromMetadata(self):
        """测试从 metadata 提取节点。"""
        prediction = makePrediction(metadata={"node": "HBM", "constraint": "shortage"})
        assert self.verifier.extractNode(prediction) == "HBM"

    def test_extractNode_fromText_hbm(self):
        """测试从文本提取 HBM。"""
        prediction = makePrediction(prediction="HBM 约束方向 shortage", metadata=None)
        assert self.verifier.extractNode(prediction) == "HBM"

    def test_extractNode_fromText_hbm3e(self):
        """测试从文本提取 HBM3e。"""
        prediction = makePrediction(prediction="HBM3e 产能紧缺", metadata=None)
        assert self.verifier.extractNode(prediction) == "HBM3e"

    def test_extractNode_fromText_cowos(self):
        """测试从文本提取 CoWoS。"""
        prediction = makePrediction(prediction="CoWoS 产能不足", metadata=None)
        assert self.verifier.extractNode(prediction) == "CoWoS"

    def test_extractNode_fromText_3nm(self):
        """测试从文本提取 3nm。"""
        prediction = makePrediction(prediction="3nm 制程节点紧张", metadata=None)
        assert self.verifier.extractNode(prediction) == "3nm"

    def test_extractNode_fromText_n3(self):
        """测试从文本提取 N3（映射为 3nm）。"""
        prediction = makePrediction(prediction="N3 工艺短缺", metadata=None)
        assert self.verifier.extractNode(prediction) == "3nm"

    def test_extractNode_fromText_chinese(self):
        """测试从文本提取中文节点名。"""
        prediction = makePrediction(prediction="高带宽内存 短缺", metadata=None)
        assert self.verifier.extractNode(prediction) == "HBM"

    def test_extractNode_fromText_dram(self):
        """测试从文本提取 DRAM。"""
        prediction = makePrediction(prediction="DRAM 价格上涨", metadata=None)
        assert self.verifier.extractNode(prediction) == "DRAM"

    def test_extractNode_empty(self):
        """测试空字符串。"""
        prediction = makePrediction(prediction="", metadata=None)
        assert self.verifier.extractNode(prediction) is None

    def test_extractNode_noMatch(self):
        """测试无匹配。"""
        prediction = makePrediction(prediction="半导体行业增长", metadata=None)
        assert self.verifier.extractNode(prediction) is None

    def test_normalizeNode(self):
        """测试节点名归一化。"""
        assert self.verifier.normalizeNode("HBM") == "HBM"
        assert self.verifier.normalizeNode("高带宽内存") == "HBM"
        assert self.verifier.normalizeNode("N3") == "3nm"
        assert self.verifier.normalizeNode("unknown") == "unknown"


# =============================================================================
# 测试 4：SupplyVerifier 验证器
# =============================================================================
class TestSupplyVerifier:
    """测试供给约束验证器。"""

    def test_predictionType(self):
        """测试预测类型。"""
        verifier = SupplyVerifier()
        assert verifier.predictionType == "supply_constraint"

    def test_canVerify_validPrediction(self):
        """测试可验证的有效预测。"""
        adapter = MockSupplyDataAdapter({"HBM": makeSupplyData("HBM")})
        verifier = SupplyVerifier(dataAdapter=adapter)

        prediction = makePrediction()
        assert verifier.canVerify(prediction) is True

    def test_canVerify_wrongType(self):
        """测试错误类型不可验证。"""
        verifier = SupplyVerifier()
        prediction = makePrediction(predictionType="company_impact")
        assert verifier.canVerify(prediction) is False

    def test_canVerify_noNode(self):
        """测试无法提取节点不可验证。"""
        verifier = SupplyVerifier()
        prediction = makePrediction(prediction="半导体行业增长", metadata=None)
        assert verifier.canVerify(prediction) is False

    def test_verify_success_shortage(self):
        """测试成功验证 - 短缺。"""
        data = makeSupplyData("HBM", constraintStatus="shortage", utilization=0.95)
        adapter = MockSupplyDataAdapter({"HBM": data})
        verifier = SupplyVerifier(dataAdapter=adapter)

        prediction = makePrediction(direction="shortage", prediction="HBM 约束方向 shortage")
        result = verifier.verify(prediction)

        assert result.verified is True
        assert result.actualOutcome is not None
        assert result.actualOutcome["direction"] == "shortage"
        assert result.actualOutcome["node"] == "HBM"
        assert result.dataSource == "TrendForce"

    def test_verify_success_oversupply(self):
        """测试成功验证 - 过剩。"""
        data = makeSupplyData("DRAM", constraintStatus="oversupply", utilization=0.65)
        adapter = MockSupplyDataAdapter({"DRAM": data})
        verifier = SupplyVerifier(dataAdapter=adapter)

        prediction = makePrediction(
            prediction="DRAM 约束方向 oversupply",
            direction="oversupply",
            metadata={"node": "DRAM"},
        )
        result = verifier.verify(prediction)

        assert result.verified is True
        assert result.actualOutcome["direction"] == "oversupply"

    def test_verify_success_balanced(self):
        """测试成功验证 - 平衡。"""
        data = makeSupplyData("CoWoS", constraintStatus="balanced", utilization=0.80)
        adapter = MockSupplyDataAdapter({"CoWoS": data})
        verifier = SupplyVerifier(dataAdapter=adapter)

        prediction = makePrediction(
            prediction="CoWoS 约束方向 flat",
            direction="flat",
            metadata={"node": "CoWoS"},
        )
        result = verifier.verify(prediction)

        assert result.verified is True
        assert result.actualOutcome["direction"] == "flat"

    def test_verify_noNode(self):
        """测试无法提取节点。"""
        verifier = SupplyVerifier()
        prediction = makePrediction(prediction="半导体行业增长", metadata=None)
        result = verifier.verify(prediction)

        assert result.verified is False
        assert result.status == "pending"
        assert "无法从预测文本提取供给节点" in (result.reason or "")

    def test_verify_noSupplyData(self):
        """测试供给数据不存在。"""
        adapter = MockSupplyDataAdapter({})  # 空数据源
        verifier = SupplyVerifier(dataAdapter=adapter)

        prediction = makePrediction()
        result = verifier.verify(prediction)

        assert result.verified is False
        assert result.status == "pending"
        assert "未找到" in (result.reason or "")

    def test_verify_dataUnavailable(self):
        """测试数据源不可用。"""

        class UnavailableAdapter(SupplyDataAdapter):
            def getSupplyData(self, node, period=None):
                return None

            def isAvailable(self):
                return False

        verifier = SupplyVerifier(dataAdapter=UnavailableAdapter())
        prediction = makePrediction()
        result = verifier.verify(prediction)

        assert result.verified is False
        assert "数据源不可用" in (result.reason or "")

    def test_verify_inferDirection_fromUtilization_shortage(self):
        """测试从利用率推断方向 - 短缺。"""
        verifier = SupplyVerifier()
        data = SupplyData(node="HBM", period="2026 Q3", utilization=0.95)
        assert verifier._inferDirection(data) == "shortage"

    def test_verify_inferDirection_fromUtilization_oversupply(self):
        """测试从利用率推断方向 - 过剩。"""
        verifier = SupplyVerifier()
        data = SupplyData(node="DRAM", period="2026 Q3", utilization=0.60)
        assert verifier._inferDirection(data) == "oversupply"

    def test_verify_inferDirection_fromUtilization_balanced(self):
        """测试从利用率推断方向 - 平衡。"""
        verifier = SupplyVerifier()
        data = SupplyData(node="CoWoS", period="2026 Q3", utilization=0.80)
        assert verifier._inferDirection(data) == "flat"

    def test_verify_inferDirection_fromConstraintStatus(self):
        """测试从约束状态推断方向。"""
        verifier = SupplyVerifier()
        data = SupplyData(node="HBM", period="2026 Q3", constraintStatus="紧缺")
        assert verifier._inferDirection(data) == "shortage"

    def test_verify_inferDirection_noData(self):
        """测试无数据时默认 flat。"""
        verifier = SupplyVerifier()
        data = SupplyData(node="HBM", period="2026 Q3")
        assert verifier._inferDirection(data) == "flat"

    def test_calculateMagnitude_highUtilization(self):
        """测试幅度计算 - 高利用率。"""
        verifier = SupplyVerifier()
        data = SupplyData(node="HBM", period="2026 Q3", utilization=0.95)
        magnitude = verifier._calculateMagnitude(data)
        # (0.95 - 0.85) * 100 = 10.0
        assert magnitude == 10.0

    def test_calculateMagnitude_lowUtilization(self):
        """测试幅度计算 - 低利用率。"""
        verifier = SupplyVerifier()
        data = SupplyData(node="DRAM", period="2026 Q3", utilization=0.65)
        magnitude = verifier._calculateMagnitude(data)
        # (0.65 - 0.85) * 100 = -20.0
        assert magnitude == -20.0

    def test_calculateMagnitude_noUtilization(self):
        """测试幅度计算 - 无利用率。"""
        verifier = SupplyVerifier()
        data = SupplyData(node="HBM", period="2026 Q3")
        magnitude = verifier._calculateMagnitude(data)
        assert magnitude == 0.0

    def test_normalizeConstraintStatus(self):
        """测试约束状态归一化。"""
        verifier = SupplyVerifier()
        assert verifier.normalizeConstraintStatus("shortage") == "shortage"
        assert verifier.normalizeConstraintStatus("紧缺") == "shortage"
        assert verifier.normalizeConstraintStatus("短缺") == "shortage"
        assert verifier.normalizeConstraintStatus("oversupply") == "oversupply"
        assert verifier.normalizeConstraintStatus("过剩") == "oversupply"
        assert verifier.normalizeConstraintStatus("balanced") == "balanced"
        assert verifier.normalizeConstraintStatus("平衡") == "balanced"
        assert verifier.normalizeConstraintStatus(None) == "balanced"


# =============================================================================
# 测试 5：与 PredictionVerifier 集成
# =============================================================================
class TestSupplyVerifierIntegration:
    """测试 SupplyVerifier 与 PredictionVerifier 集成。"""

    def test_endToEndVerification(self, tmp_path):
        """测试端到端验证流程。"""
        from feedback.db import initFeedbackDb
        from feedback.verifiers import VerifierRegistry
        from feedback.verify_predictions import PredictionVerifier

        dbPath = str(tmp_path / "test.db")
        initFeedbackDb(dbPath)

        # 插入测试预测
        from report_engine.db import getDb, initDb

        initDb(dbPath)
        conn = getDb(dbPath)
        try:
            conn.execute(
                """
                INSERT OR IGNORE INTO reports
                (reportId, reportType, title, markdown, deltas, overallScore, overallConfidence, templateVersion, generatedAt)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ("rpt_sv_001", "daily", "Test", "# Test", "{}", 80.0, 0.7, "1.0", "2026-06-22T10:00:00Z"),
            )
            now = datetime.now(timezone.utc)
            conn.execute(
                """
                INSERT INTO predictions
                (predictionId, reportId, type, prediction, direction, predictedTiming, confidence,
                 verificationMethod, status, expiresAt, createdAt)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "pred_sv_001", "rpt_sv_001", "supply_constraint",
                    "HBM 约束方向 shortage", "shortage", "2026 Q3", 0.85,
                    "TrendForce 数据", "pending",
                    (now + timedelta(days=60)).isoformat(),
                    (now - timedelta(days=30)).isoformat(),
                ),
            )
            conn.commit()
        finally:
            conn.close()

        # 配置验证器
        data = makeSupplyData("HBM", constraintStatus="shortage", utilization=0.95, period="2026 Q3")
        adapter = MockSupplyDataAdapter({"HBM": data})
        supplyVerifier = SupplyVerifier(dataAdapter=adapter)

        registry = VerifierRegistry()
        registry.register(supplyVerifier)

        # 执行验证
        verifier = PredictionVerifier(dbPath=dbPath, registry=registry)
        summary = verifier.runVerification()

        assert summary.total == 1
        assert summary.verified == 1  # 方向匹配 → accuracy > 0.6

        # 验证数据库已更新
        from feedback.db import getFeedbackDb

        conn = getFeedbackDb(dbPath)
        try:
            row = conn.execute(
                "SELECT status, accuracyScore FROM predictions WHERE predictionId = ?",
                ("pred_sv_001",),
            ).fetchone()
            assert row["status"] == "verified"
            assert row["accuracyScore"] is not None
        finally:
            conn.close()


# =============================================================================
# 测试 6：TrendForce 适配器
# =============================================================================
class TestTrendForceAdapter:
    """测试 TrendForce 适配器。"""

    def test_isAvailable_noApiKey(self, monkeypatch):
        """测试无 API key 时不可用。"""
        monkeypatch.delenv("TRENDFORCE_API_KEY", raising=False)
        adapter = TrendForceAdapter()
        assert adapter.isAvailable() is False

    def test_isAvailable_withApiKey(self, monkeypatch):
        """测试有 API key 时可用。"""
        monkeypatch.setenv("TRENDFORCE_API_KEY", "test_key")
        adapter = TrendForceAdapter()
        assert adapter.isAvailable() is True

    def test_getSupplyData_unavailable(self, monkeypatch):
        """测试不可用时返回 None。"""
        monkeypatch.delenv("TRENDFORCE_API_KEY", raising=False)
        adapter = TrendForceAdapter()
        result = adapter.getSupplyData("HBM")
        assert result is None


# =============================================================================
# 测试 7：工厂函数
# =============================================================================
class TestFactoryFunction:
    """测试工厂函数。"""

    def test_createSupplyVerifier_mock(self):
        """测试创建 Mock 验证器。"""
        verifier = createSupplyVerifier(useTrendForce=False)
        assert isinstance(verifier, SupplyVerifier)
        assert isinstance(verifier.dataAdapter, MockSupplyDataAdapter)

    def test_createSupplyVerifier_trendForce_noKey(self, monkeypatch):
        """测试创建 TrendForce 验证器（无 key 回退 Mock）。"""
        monkeypatch.delenv("TRENDFORCE_API_KEY", raising=False)
        verifier = createSupplyVerifier(useTrendForce=True)
        assert isinstance(verifier, SupplyVerifier)
        # 无 key 应回退到 Mock
        assert isinstance(verifier.dataAdapter, MockSupplyDataAdapter)

    def test_createSupplyVerifier_customAdapter(self):
        """测试自定义适配器。"""
        data = makeSupplyData("HBM")
        adapter = MockSupplyDataAdapter({"HBM": data})
        verifier = createSupplyVerifier(dataAdapter=adapter)
        assert verifier.dataAdapter is adapter


# =============================================================================
# 测试 8：常量验证
# =============================================================================
class TestConstants:
    """测试常量配置。"""

    def test_supplyNodeMap_hasMajorNodes(self):
        """测试节点映射表包含主要节点。"""
        assert "HBM" in SUPPLY_NODE_MAP
        assert "HBM3e" in SUPPLY_NODE_MAP
        assert "HBM4" in SUPPLY_NODE_MAP
        assert "CoWoS" in SUPPLY_NODE_MAP
        assert "3nm" in SUPPLY_NODE_MAP
        assert "DRAM" in SUPPLY_NODE_MAP
        assert "NAND" in SUPPLY_NODE_MAP
        assert "高带宽内存" in SUPPLY_NODE_MAP

    def test_constraintStatusAliases_hasAllStatuses(self):
        """测试约束状态别名表包含所有状态。"""
        assert "shortage" in CONSTRAINT_STATUS_ALIASES
        assert "紧缺" in CONSTRAINT_STATUS_ALIASES
        assert "短缺" in CONSTRAINT_STATUS_ALIASES
        assert "oversupply" in CONSTRAINT_STATUS_ALIASES
        assert "过剩" in CONSTRAINT_STATUS_ALIASES
        assert "balanced" in CONSTRAINT_STATUS_ALIASES
        assert "平衡" in CONSTRAINT_STATUS_ALIASES

    def test_constraintToDirection_mapping(self):
        """测试约束状态到方向的映射。"""
        assert CONSTRAINT_TO_DIRECTION["shortage"] == "shortage"
        assert CONSTRAINT_TO_DIRECTION["oversupply"] == "oversupply"
        assert CONSTRAINT_TO_DIRECTION["balanced"] == "flat"

    def test_supplyDataAdapter_isAbstract(self):
        """测试 SupplyDataAdapter 是抽象基类。"""
        with pytest.raises(TypeError):
            SupplyDataAdapter()  # 不能实例化抽象类
