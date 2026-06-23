"""
Layer 5 预测验证器 — T11.5 技术切换验证器测试。

覆盖：
  - TestTechShiftData: TechShiftData 数据类
  - TestMockTechDataAdapter: Mock 数据源
  - TestExtractTechShift: 技术切换信息提取
  - TestTechVerifier: 验证器主流程
  - TestTechVerifierIntegration: 与 PredictionVerifier 集成
  - TestSemiAnalysisAdapter: SemiAnalysis 适配器（可用性检查）
  - TestFactoryFunction: 工厂函数
  - TestConstants: 常量配置
"""

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple

import pytest

from feedback.verifiers.base import VerificationResult
from feedback.verifiers.tech_verifier import (
    STATUS_TO_DIRECTION,
    TECH_CATEGORY_MAP,
    TECH_STATUS_ALIASES,
    MockTechDataAdapter,
    SemiAnalysisAdapter,
    TechDataAdapter,
    TechShiftData,
    TechVerifier,
    createTechVerifier,
)


# =============================================================================
# 辅助函数
# =============================================================================
def makePrediction(
    predictionId: str = "pred_001",
    prediction: str = "HBM: HBM3 → HBM3e",
    direction: str = "transition",
    predictedTiming: str = "2026 Q3",
    predictionType: str = "tech_shift",
    metadata: Any = "__default__",
) -> Dict[str, Any]:
    """创建测试预测项。metadata=None 表示无 metadata，'__default__' 表示使用默认值。"""
    if metadata == "__default__":
        metadata = {"category": "HBM", "from": "HBM3", "to": "HBM3e"}
    return {
        "predictionId": predictionId,
        "type": predictionType,
        "prediction": prediction,
        "direction": direction,
        "predictedTiming": predictedTiming,
        "confidence": 0.85,
        "verificationMethod": "产品发布/量产数据",
        "metadata": metadata,
    }


def makeTechData(
    category: str = "HBM",
    fromTech: str = "HBM3",
    toTech: str = "HBM3e",
    period: str = "2026 Q3",
    status: Optional[str] = "completed",
    massProductionDate: Optional[str] = "2026-06-01",
    yieldRate: Optional[float] = 0.85,
    penetrationRate: Optional[float] = 0.30,
    source: str = "SemiAnalysis",
) -> TechShiftData:
    """创建测试技术切换数据。"""
    return TechShiftData(
        category=category,
        fromTech=fromTech,
        toTech=toTech,
        period=period,
        status=status,
        massProductionDate=massProductionDate,
        yieldRate=yieldRate,
        penetrationRate=penetrationRate,
        source=source,
        reportDate="2026-07-15",
    )


# =============================================================================
# 测试 1：TechShiftData 数据类
# =============================================================================
class TestTechShiftData:
    """测试 TechShiftData 数据类。"""

    def test_create(self):
        """测试创建技术切换数据。"""
        data = TechShiftData(
            category="HBM",
            fromTech="HBM3",
            toTech="HBM3e",
            period="2026 Q3",
            status="completed",
            yieldRate=0.85,
        )
        assert data.category == "HBM"
        assert data.fromTech == "HBM3"
        assert data.toTech == "HBM3e"
        assert data.status == "completed"

    def test_defaults(self):
        """测试默认值。"""
        data = TechShiftData(category="HBM", fromTech="HBM3", toTech="HBM3e", period="2026 Q3")
        assert data.status is None
        assert data.yieldRate is None
        assert data.source == "unknown"

    def test_toDict(self):
        """测试转字典。"""
        data = makeTechData()
        d = data.toDict()
        assert d["category"] == "HBM"
        assert d["fromTech"] == "HBM3"
        assert d["toTech"] == "HBM3e"

    def test_key(self):
        """测试唯一键。"""
        data = makeTechData()
        assert data.key() == ("HBM", "HBM3", "HBM3e")


# =============================================================================
# 测试 2：MockTechDataAdapter
# =============================================================================
class TestMockTechDataAdapter:
    """测试 Mock 技术数据源。"""

    def test_getTechShiftData_found(self):
        """测试获取存在的技术切换数据。"""
        data = makeTechData()
        adapter = MockTechDataAdapter({("HBM", "HBM3", "HBM3e"): data})

        result = adapter.getTechShiftData("HBM", "HBM3", "HBM3e")
        assert result is not None
        assert result.category == "HBM"
        assert result.yieldRate == 0.85

    def test_getTechShiftData_notFound(self):
        """测试获取不存在的数据。"""
        adapter = MockTechDataAdapter({("HBM", "HBM3", "HBM3e"): makeTechData()})

        result = adapter.getTechShiftData("HBM", "HBM3", "HBM4")
        assert result is None

    def test_getTechShiftData_emptyAdapter(self):
        """测试空数据源。"""
        adapter = MockTechDataAdapter()
        assert adapter.getTechShiftData("HBM", "HBM3", "HBM3e") is None

    def test_isAvailable(self):
        """测试数据源可用性。"""
        adapter = MockTechDataAdapter()
        assert adapter.isAvailable() is True

    def test_getTechShiftData_withPeriod(self):
        """测试指定期间获取。"""
        data = makeTechData(period="2026 Q3")
        adapter = MockTechDataAdapter({("HBM", "HBM3", "HBM3e"): data})

        result = adapter.getTechShiftData("HBM", "HBM3", "HBM3e", period="2026 Q3")
        assert result is not None
        assert result.period == "2026 Q3"


# =============================================================================
# 测试 3：技术切换信息提取
# =============================================================================
class TestExtractTechShift:
    """测试技术切换信息提取。"""

    def setup_method(self):
        """每个测试前创建验证器。"""
        self.verifier = TechVerifier()

    def test_extractTechShift_fromMetadata(self):
        """测试从 metadata 提取。"""
        prediction = makePrediction(metadata={"category": "HBM", "from": "HBM3", "to": "HBM3e"})
        result = self.verifier.extractTechShift(prediction)
        assert result == ("HBM", "HBM3", "HBM3e")

    def test_extractTechShift_fromText_arrow(self):
        """测试从文本提取（→ 箭头）。"""
        prediction = makePrediction(prediction="HBM: HBM3 → HBM3e", metadata=None)
        result = self.verifier.extractTechShift(prediction)
        assert result == ("HBM", "HBM3", "HBM3e")

    def test_extractTechShift_fromText_dashArrow(self):
        """测试从文本提取（-> 箭头）。"""
        prediction = makePrediction(prediction="HBM: HBM3 -> HBM3e", metadata=None)
        result = self.verifier.extractTechShift(prediction)
        assert result == ("HBM", "HBM3", "HBM3e")

    def test_extractTechShift_fromText_equalsArrow(self):
        """测试从文本提取（=> 箭头）。"""
        prediction = makePrediction(prediction="HBM: HBM3 => HBM3e", metadata=None)
        result = self.verifier.extractTechShift(prediction)
        assert result == ("HBM", "HBM3", "HBM3e")

    def test_extractTechShift_fromText_chineseColon(self):
        """测试从文本提取（中文冒号）。"""
        prediction = makePrediction(prediction="HBM：HBM3 → HBM3e", metadata=None)
        result = self.verifier.extractTechShift(prediction)
        assert result == ("HBM", "HBM3", "HBM3e")

    def test_extractTechShift_fromText_advancedPackaging(self):
        """测试从文本提取先进封装。"""
        prediction = makePrediction(
            prediction="先进封装: CoWoS-S → CoWoS-L",
            metadata=None,
        )
        result = self.verifier.extractTechShift(prediction)
        assert result is not None
        assert result[0] == "Advanced Packaging"  # 归一化后
        assert result[1] == "CoWoS-S"
        assert result[2] == "CoWoS-L"

    def test_extractTechShift_empty(self):
        """测试空字符串。"""
        prediction = makePrediction(prediction="", metadata=None)
        assert self.verifier.extractTechShift(prediction) is None

    def test_extractTechShift_noMatch(self):
        """测试无匹配格式。"""
        prediction = makePrediction(prediction="半导体行业增长", metadata=None)
        assert self.verifier.extractTechShift(prediction) is None

    def test_normalizeCategory(self):
        """测试类别归一化。"""
        assert self.verifier.normalizeCategory("HBM") == "HBM"
        assert self.verifier.normalizeCategory("高带宽内存") == "HBM"
        assert self.verifier.normalizeCategory("先进封装") == "Advanced Packaging"
        assert self.verifier.normalizeCategory("制程") == "Process Node"
        assert self.verifier.normalizeCategory("unknown") == "unknown"

    def test_normalizeStatus(self):
        """测试状态归一化。"""
        assert self.verifier.normalizeStatus("completed") == "completed"
        assert self.verifier.normalizeStatus("量产") == "completed"
        assert self.verifier.normalizeStatus("已量产") == "completed"
        assert self.verifier.normalizeStatus("in_progress") == "in_progress"
        assert self.verifier.normalizeStatus("进行中") == "in_progress"
        assert self.verifier.normalizeStatus("delayed") == "delayed"
        assert self.verifier.normalizeStatus("延迟") == "delayed"
        assert self.verifier.normalizeStatus("cancelled") == "cancelled"
        assert self.verifier.normalizeStatus("取消") == "cancelled"
        assert self.verifier.normalizeStatus(None) == "in_progress"


# =============================================================================
# 测试 4：TechVerifier 验证器
# =============================================================================
class TestTechVerifier:
    """测试技术切换验证器。"""

    def test_predictionType(self):
        """测试预测类型。"""
        verifier = TechVerifier()
        assert verifier.predictionType == "tech_shift"

    def test_canVerify_validPrediction(self):
        """测试可验证的有效预测。"""
        adapter = MockTechDataAdapter({("HBM", "HBM3", "HBM3e"): makeTechData()})
        verifier = TechVerifier(dataAdapter=adapter)

        prediction = makePrediction()
        assert verifier.canVerify(prediction) is True

    def test_canVerify_wrongType(self):
        """测试错误类型不可验证。"""
        verifier = TechVerifier()
        prediction = makePrediction(predictionType="company_impact")
        assert verifier.canVerify(prediction) is False

    def test_canVerify_noTechInfo(self):
        """测试无法提取技术信息不可验证。"""
        verifier = TechVerifier()
        prediction = makePrediction(prediction="半导体行业增长", metadata=None)
        assert verifier.canVerify(prediction) is False

    def test_verify_success_completed(self):
        """测试成功验证 - 已完成。"""
        data = makeTechData(status="completed", penetrationRate=0.30)
        adapter = MockTechDataAdapter({("HBM", "HBM3", "HBM3e"): data})
        verifier = TechVerifier(dataAdapter=adapter)

        prediction = makePrediction(direction="transition")
        result = verifier.verify(prediction)

        assert result.verified is True
        assert result.actualOutcome is not None
        assert result.actualOutcome["direction"] == "transition"
        assert result.actualOutcome["status"] == "completed"
        assert result.actualOutcome["magnitude"] == 30.0  # 渗透率 30%
        assert result.dataSource == "SemiAnalysis"

    def test_verify_success_inProgress(self):
        """测试成功验证 - 进行中。"""
        data = makeTechData(status="in_progress", penetrationRate=0.10)
        adapter = MockTechDataAdapter({("HBM", "HBM3", "HBM3e"): data})
        verifier = TechVerifier(dataAdapter=adapter)

        prediction = makePrediction(direction="transition")
        result = verifier.verify(prediction)

        assert result.verified is True
        assert result.actualOutcome["direction"] == "transition"
        assert result.actualOutcome["status"] == "in_progress"

    def test_verify_success_delayed(self):
        """测试成功验证 - 延迟。"""
        data = makeTechData(status="delayed", penetrationRate=0.05)
        adapter = MockTechDataAdapter({("HBM", "HBM3", "HBM3e"): data})
        verifier = TechVerifier(dataAdapter=adapter)

        prediction = makePrediction(direction="transition")
        result = verifier.verify(prediction)

        assert result.verified is True
        assert result.actualOutcome["direction"] == "flat"  # 延迟 → flat
        assert result.actualOutcome["status"] == "delayed"

    def test_verify_success_cancelled(self):
        """测试成功验证 - 取消。"""
        data = makeTechData(status="cancelled", penetrationRate=0.0)
        adapter = MockTechDataAdapter({("HBM", "HBM3", "HBM3e"): data})
        verifier = TechVerifier(dataAdapter=adapter)

        prediction = makePrediction(direction="transition")
        result = verifier.verify(prediction)

        assert result.verified is True
        assert result.actualOutcome["direction"] == "flat"  # 取消 → flat

    def test_verify_noTechInfo(self):
        """测试无法提取技术信息。"""
        verifier = TechVerifier()
        prediction = makePrediction(prediction="半导体行业增长", metadata=None)
        result = verifier.verify(prediction)

        assert result.verified is False
        assert result.status == "pending"
        assert "无法从预测项提取技术切换信息" in (result.reason or "")

    def test_verify_noTechData(self):
        """测试技术数据不存在。"""
        adapter = MockTechDataAdapter({})  # 空数据源
        verifier = TechVerifier(dataAdapter=adapter)

        prediction = makePrediction()
        result = verifier.verify(prediction)

        assert result.verified is False
        assert result.status == "pending"
        assert "未找到" in (result.reason or "")

    def test_verify_dataUnavailable(self):
        """测试数据源不可用。"""

        class UnavailableAdapter(TechDataAdapter):
            def getTechShiftData(self, category, fromTech, toTech, period=None):
                return None

            def isAvailable(self):
                return False

        verifier = TechVerifier(dataAdapter=UnavailableAdapter())
        prediction = makePrediction()
        result = verifier.verify(prediction)

        assert result.verified is False
        assert "数据源不可用" in (result.reason or "")

    def test_verify_fromText(self):
        """测试从文本提取技术信息并验证。"""
        data = makeTechData(status="completed")
        adapter = MockTechDataAdapter({("HBM", "HBM3", "HBM3e"): data})
        verifier = TechVerifier(dataAdapter=adapter)

        prediction = makePrediction(
            prediction="HBM: HBM3 → HBM3e",
            metadata=None,
        )
        result = verifier.verify(prediction)

        assert result.verified is True
        assert result.actualOutcome["category"] == "HBM"

    def test_inferDirection_completed(self):
        """测试方向推断 - 已完成。"""
        verifier = TechVerifier()
        data = makeTechData(status="completed")
        assert verifier._inferDirection(data) == "transition"

    def test_inferDirection_inProgress(self):
        """测试方向推断 - 进行中。"""
        verifier = TechVerifier()
        data = makeTechData(status="in_progress")
        assert verifier._inferDirection(data) == "transition"

    def test_inferDirection_delayed(self):
        """测试方向推断 - 延迟。"""
        verifier = TechVerifier()
        data = makeTechData(status="delayed")
        assert verifier._inferDirection(data) == "flat"

    def test_inferDirection_cancelled(self):
        """测试方向推断 - 取消。"""
        verifier = TechVerifier()
        data = makeTechData(status="cancelled")
        assert verifier._inferDirection(data) == "flat"

    def test_inferDirection_noStatus(self):
        """测试方向推断 - 无状态。"""
        verifier = TechVerifier()
        data = makeTechData(status=None)
        assert verifier._inferDirection(data) == "flat"

    def test_inferDirection_fromDirectionField(self):
        """测试从 direction 字段推断。"""
        verifier = TechVerifier()
        data = TechShiftData(
            category="HBM", fromTech="HBM3", toTech="HBM3e",
            period="2026 Q3", direction="transition",
        )
        assert verifier._inferDirection(data) == "transition"

    def test_calculateMagnitude_penetrationRate(self):
        """测试幅度计算 - 渗透率。"""
        verifier = TechVerifier()
        data = makeTechData(penetrationRate=0.30, yieldRate=0.85)
        assert verifier._calculateMagnitude(data) == 30.0

    def test_calculateMagnitude_yieldRate(self):
        """测试幅度计算 - 良率（无渗透率时）。"""
        verifier = TechVerifier()
        data = makeTechData(penetrationRate=None, yieldRate=0.85)
        assert verifier._calculateMagnitude(data) == 85.0

    def test_calculateMagnitude_noData(self):
        """测试幅度计算 - 无数据。"""
        verifier = TechVerifier()
        data = makeTechData(penetrationRate=None, yieldRate=None)
        assert verifier._calculateMagnitude(data) == 0.0


# =============================================================================
# 测试 5：与 PredictionVerifier 集成
# =============================================================================
class TestTechVerifierIntegration:
    """测试 TechVerifier 与 PredictionVerifier 集成。"""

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
                ("rpt_tv_001", "daily", "Test", "# Test", "{}", 80.0, 0.7, "1.0", "2026-06-22T10:00:00Z"),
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
                    "pred_tv_001", "rpt_tv_001", "tech_shift",
                    "HBM: HBM3 → HBM3e", "transition", "2026 Q3", 0.85,
                    "产品发布/量产数据", "pending",
                    (now + timedelta(days=60)).isoformat(),
                    (now - timedelta(days=30)).isoformat(),
                ),
            )
            conn.commit()
        finally:
            conn.close()

        # 配置验证器
        data = makeTechData(
            status="completed",
            massProductionDate="2026-06-01",
            penetrationRate=0.30,
            period="2026 Q3",
        )
        adapter = MockTechDataAdapter({("HBM", "HBM3", "HBM3e"): data})
        techVerifier = TechVerifier(dataAdapter=adapter)

        registry = VerifierRegistry()
        registry.register(techVerifier)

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
                ("pred_tv_001",),
            ).fetchone()
            assert row["status"] == "verified"
            assert row["accuracyScore"] is not None
        finally:
            conn.close()


# =============================================================================
# 测试 6：SemiAnalysis 适配器
# =============================================================================
class TestSemiAnalysisAdapter:
    """测试 SemiAnalysis 适配器。"""

    def test_isAvailable_noApiKey(self, monkeypatch):
        """测试无 API key 时不可用。"""
        monkeypatch.delenv("SEMIANALYSIS_API_KEY", raising=False)
        adapter = SemiAnalysisAdapter()
        assert adapter.isAvailable() is False

    def test_isAvailable_withApiKey(self, monkeypatch):
        """测试有 API key 时可用。"""
        monkeypatch.setenv("SEMIANALYSIS_API_KEY", "test_key")
        adapter = SemiAnalysisAdapter()
        assert adapter.isAvailable() is True

    def test_getTechShiftData_unavailable(self, monkeypatch):
        """测试不可用时返回 None。"""
        monkeypatch.delenv("SEMIANALYSIS_API_KEY", raising=False)
        adapter = SemiAnalysisAdapter()
        result = adapter.getTechShiftData("HBM", "HBM3", "HBM3e")
        assert result is None


# =============================================================================
# 测试 7：工厂函数
# =============================================================================
class TestFactoryFunction:
    """测试工厂函数。"""

    def test_createTechVerifier_mock(self):
        """测试创建 Mock 验证器。"""
        verifier = createTechVerifier(useSemiAnalysis=False)
        assert isinstance(verifier, TechVerifier)
        assert isinstance(verifier.dataAdapter, MockTechDataAdapter)

    def test_createTechVerifier_semiAnalysis_noKey(self, monkeypatch):
        """测试创建 SemiAnalysis 验证器（无 key 回退 Mock）。"""
        monkeypatch.delenv("SEMIANALYSIS_API_KEY", raising=False)
        verifier = createTechVerifier(useSemiAnalysis=True)
        assert isinstance(verifier, TechVerifier)
        # 无 key 应回退到 Mock
        assert isinstance(verifier.dataAdapter, MockTechDataAdapter)

    def test_createTechVerifier_customAdapter(self):
        """测试自定义适配器。"""
        data = makeTechData()
        adapter = MockTechDataAdapter({("HBM", "HBM3", "HBM3e"): data})
        verifier = createTechVerifier(dataAdapter=adapter)
        assert verifier.dataAdapter is adapter


# =============================================================================
# 测试 8：常量验证
# =============================================================================
class TestConstants:
    """测试常量配置。"""

    def test_techStatusAliases_hasAllStatuses(self):
        """测试状态别名表包含所有状态。"""
        assert "completed" in TECH_STATUS_ALIASES
        assert "量产" in TECH_STATUS_ALIASES
        assert "in_progress" in TECH_STATUS_ALIASES
        assert "进行中" in TECH_STATUS_ALIASES
        assert "delayed" in TECH_STATUS_ALIASES
        assert "延迟" in TECH_STATUS_ALIASES
        assert "cancelled" in TECH_STATUS_ALIASES
        assert "取消" in TECH_STATUS_ALIASES

    def test_statusToDirection_mapping(self):
        """测试状态到方向的映射。"""
        assert STATUS_TO_DIRECTION["completed"] == "transition"
        assert STATUS_TO_DIRECTION["in_progress"] == "transition"
        assert STATUS_TO_DIRECTION["delayed"] == "flat"
        assert STATUS_TO_DIRECTION["cancelled"] == "flat"

    def test_techCategoryMap_hasMajorCategories(self):
        """测试类别映射表包含主要类别。"""
        assert "HBM" in TECH_CATEGORY_MAP
        assert "高带宽内存" in TECH_CATEGORY_MAP
        assert "CoWoS" in TECH_CATEGORY_MAP
        assert "先进封装" in TECH_CATEGORY_MAP
        assert "3nm" in TECH_CATEGORY_MAP
        assert "制程" in TECH_CATEGORY_MAP

    def test_techDataAdapter_isAbstract(self):
        """测试 TechDataAdapter 是抽象基类。"""
        with pytest.raises(TypeError):
            TechDataAdapter()  # 不能实例化抽象类
