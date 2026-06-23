"""
Layer 5 预测验证器 — T11.3 公司影响验证器测试。

覆盖：
  - TestFinancialReport: FinancialReport 数据类
  - TestMockFinancialDataAdapter: Mock 数据源
  - TestExtractTicker: ticker 提取
  - TestCompanyVerifier: 验证器主流程
  - TestCompanyVerifierIntegration: 与 PredictionVerifier 集成
  - TestAkShareAdapter: AkShare 适配器（可用性检查）
  - TestFactoryFunction: 工厂函数
"""

from datetime import datetime, timezone
from typing import Any, Dict, Optional

import pytest

from feedback.verifiers.base import VerificationResult
from feedback.verifiers.company_verifier import (
    COMPANY_TICKER_MAP,
    DIRECTION_ALIASES,
    AkShareAdapter,
    CompanyVerifier,
    FinancialDataAdapter,
    FinancialReport,
    MockFinancialDataAdapter,
    createCompanyVerifier,
)


# =============================================================================
# 辅助函数
# =============================================================================
def makePrediction(
    predictionId: str = "pred_001",
    prediction: str = "NVDA 营收影响 +15%",
    direction: str = "up",
    predictedTiming: str = "2026 Q3",
    predictionType: str = "company_impact",
) -> Dict[str, Any]:
    """创建测试预测项。"""
    return {
        "predictionId": predictionId,
        "type": predictionType,
        "prediction": prediction,
        "direction": direction,
        "predictedTiming": predictedTiming,
        "confidence": 0.85,
        "verificationMethod": "财报数据",
    }


def makeFinancialReport(
    ticker: str = "NVDA",
    period: str = "2026 Q3",
    revenueGrowth: Optional[float] = 12.5,
    grossMargin: Optional[float] = 65.0,
    source: str = "SEC EDGAR",
) -> FinancialReport:
    """创建测试财报数据。"""
    return FinancialReport(
        ticker=ticker,
        period=period,
        revenueGrowth=revenueGrowth,
        grossMargin=grossMargin,
        source=source,
        reportDate="2026-11-15",
    )


# =============================================================================
# 测试 1：FinancialReport 数据类
# =============================================================================
class TestFinancialReport:
    """测试 FinancialReport 数据类。"""

    def test_create(self):
        """测试创建财报数据。"""
        report = FinancialReport(
            ticker="NVDA",
            period="2026 Q3",
            revenueGrowth=12.5,
            grossMargin=65.0,
            source="SEC EDGAR",
        )
        assert report.ticker == "NVDA"
        assert report.revenueGrowth == 12.5
        assert report.grossMargin == 65.0

    def test_defaults(self):
        """测试默认值。"""
        report = FinancialReport(ticker="NVDA", period="2026 Q3")
        assert report.revenueGrowth is None
        assert report.grossMargin is None
        assert report.source == "unknown"

    def test_toDict(self):
        """测试转字典。"""
        report = makeFinancialReport()
        d = report.toDict()
        assert d["ticker"] == "NVDA"
        assert d["revenueGrowth"] == 12.5
        assert d["source"] == "SEC EDGAR"


# =============================================================================
# 测试 2：MockFinancialDataAdapter
# =============================================================================
class TestMockFinancialDataAdapter:
    """测试 Mock 财报数据源。"""

    def test_getFinancialData_found(self):
        """测试获取存在的财报数据。"""
        report = makeFinancialReport("NVDA")
        adapter = MockFinancialDataAdapter({"NVDA": report})

        result = adapter.getFinancialData("NVDA")
        assert result is not None
        assert result.ticker == "NVDA"
        assert result.revenueGrowth == 12.5

    def test_getFinancialData_notFound(self):
        """测试获取不存在的财报数据。"""
        adapter = MockFinancialDataAdapter({"NVDA": makeFinancialReport("NVDA")})

        result = adapter.getFinancialData("AMD")
        assert result is None

    def test_getFinancialData_emptyAdapter(self):
        """测试空数据源。"""
        adapter = MockFinancialDataAdapter()
        assert adapter.getFinancialData("NVDA") is None

    def test_isAvailable(self):
        """测试数据源可用性。"""
        adapter = MockFinancialDataAdapter()
        assert adapter.isAvailable() is True

    def test_getFinancialData_withPeriod(self):
        """测试指定期间获取。"""
        report = makeFinancialReport("NVDA", period="2026 Q3")
        adapter = MockFinancialDataAdapter({"NVDA": report})

        result = adapter.getFinancialData("NVDA", period="2026 Q3")
        assert result is not None
        assert result.period == "2026 Q3"


# =============================================================================
# 测试 3：Ticker 提取
# =============================================================================
class TestExtractTicker:
    """测试公司 ticker 提取。"""

    def setup_method(self):
        """每个测试前创建验证器。"""
        self.verifier = CompanyVerifier()

    def test_extractTicker_englishName(self):
        """测试英文名提取。"""
        assert self.verifier.extractTicker("NVIDIA 营收影响 +15%") == "NVDA"
        assert self.verifier.extractTicker("AMD 市场份额增长") == "AMD"
        assert self.verifier.extractTicker("Intel 产能调整") == "INTC"

    def test_extractTicker_ticker(self):
        """测试直接 ticker 提取。"""
        assert self.verifier.extractTicker("NVDA 营收影响 +15%") == "NVDA"
        assert self.verifier.extractTicker("TSMC 产能提升") == "TSM"

    def test_extractTicker_chineseName(self):
        """测试中文名提取。"""
        assert self.verifier.extractTicker("台积电 产能提升") == "TSM"
        assert self.verifier.extractTicker("三星 扩产 HBM") == "005930"
        assert self.verifier.extractTicker("海力士 HBM3e 出货") == "000660"
        assert self.verifier.extractTicker("美光 DRAM 涨价") == "MU"
        assert self.verifier.extractTicker("中芯国际 量产") == "0981"

    def test_extractTicker_uppercaseCode(self):
        """测试全大写代码提取。"""
        # 未在映射表中的大写词，但符合 ticker 格式
        assert self.verifier.extractTicker("AAPL 营收增长") == "AAPL"
        assert self.verifier.extractTicker("GOOG 下滑") == "GOOG"

    def test_extractTicker_excludedWords(self):
        """测试排除非 ticker 的大写词。"""
        # 这些应该返回 None（除非前面有公司名）
        assert self.verifier.extractTicker("HBM4 量产") is None
        assert self.verifier.extractTicker("GPU 短缺") is None
        assert self.verifier.extractTicker("Q3 财报") is None

    def test_extractTicker_empty(self):
        """测试空字符串。"""
        assert self.verifier.extractTicker("") is None
        assert self.verifier.extractTicker(None) is None

    def test_extractTicker_noMatch(self):
        """测试无匹配。"""
        assert self.verifier.extractTicker("半导体行业增长") is None
        assert self.verifier.extractTicker("市场整体向好") is None


# =============================================================================
# 测试 4：CompanyVerifier 验证器
# =============================================================================
class TestCompanyVerifier:
    """测试公司影响验证器。"""

    def test_predictionType(self):
        """测试预测类型。"""
        verifier = CompanyVerifier()
        assert verifier.predictionType == "company_impact"

    def test_canVerify_validPrediction(self):
        """测试可验证的有效预测。"""
        adapter = MockFinancialDataAdapter({"NVDA": makeFinancialReport("NVDA")})
        verifier = CompanyVerifier(dataAdapter=adapter)

        prediction = makePrediction()
        assert verifier.canVerify(prediction) is True

    def test_canVerify_wrongType(self):
        """测试错误类型不可验证。"""
        verifier = CompanyVerifier()
        prediction = makePrediction(predictionType="supply_constraint")
        assert verifier.canVerify(prediction) is False

    def test_canVerify_noTicker(self):
        """测试无法提取 ticker 不可验证。"""
        verifier = CompanyVerifier()
        prediction = makePrediction(prediction="半导体行业增长")
        assert verifier.canVerify(prediction) is False

    def test_verify_success(self):
        """测试成功验证。"""
        report = makeFinancialReport("NVDA", revenueGrowth=12.5)
        adapter = MockFinancialDataAdapter({"NVDA": report})
        verifier = CompanyVerifier(dataAdapter=adapter)

        prediction = makePrediction(direction="up", prediction="NVDA 营收增长 10%-15%")
        result = verifier.verify(prediction)

        assert result.verified is True
        assert result.actualOutcome is not None
        assert result.actualOutcome["direction"] == "up"
        assert result.actualOutcome["magnitude"] == 12.5
        assert result.actualOutcome["ticker"] == "NVDA"
        assert result.dataSource == "SEC EDGAR"

    def test_verify_directionDown(self):
        """测试方向为下降。"""
        report = makeFinancialReport("AMD", revenueGrowth=-8.0)
        adapter = MockFinancialDataAdapter({"AMD": report})
        verifier = CompanyVerifier(dataAdapter=adapter)

        prediction = makePrediction(
            prediction="AMD 营收下降 5%-10%",
            direction="down",
        )
        result = verifier.verify(prediction)

        assert result.verified is True
        assert result.actualOutcome["direction"] == "down"
        assert result.actualOutcome["magnitude"] == -8.0

    def test_verify_directionFlat(self):
        """测试方向为持平。"""
        report = makeFinancialReport("INTC", revenueGrowth=1.0)
        adapter = MockFinancialDataAdapter({"INTC": report})
        verifier = CompanyVerifier(dataAdapter=adapter)

        prediction = makePrediction(
            prediction="Intel 营收持平",
            direction="flat",
        )
        result = verifier.verify(prediction)

        assert result.verified is True
        assert result.actualOutcome["direction"] == "flat"

    def test_verify_noTicker(self):
        """测试无法提取 ticker。"""
        verifier = CompanyVerifier()
        prediction = makePrediction(prediction="半导体行业增长")
        result = verifier.verify(prediction)

        assert result.verified is False
        assert result.status == "pending"
        assert "无法从预测文本提取公司 ticker" in (result.reason or "")

    def test_verify_noFinancialData(self):
        """测试财报数据不存在。"""
        adapter = MockFinancialDataAdapter({})  # 空数据源
        verifier = CompanyVerifier(dataAdapter=adapter)

        prediction = makePrediction()
        result = verifier.verify(prediction)

        assert result.verified is False
        assert result.status == "pending"
        assert "未找到" in (result.reason or "")

    def test_verify_dataUnavailable(self):
        """测试数据源不可用。"""

        class UnavailableAdapter(FinancialDataAdapter):
            def getFinancialData(self, ticker, period=None):
                return None

            def isAvailable(self):
                return False

        verifier = CompanyVerifier(dataAdapter=UnavailableAdapter())
        prediction = makePrediction()
        result = verifier.verify(prediction)

        assert result.verified is False
        assert "数据源不可用" in (result.reason or "")

    def test_verify_chineseCompanyName(self):
        """测试中文公司名。"""
        report = makeFinancialReport("TSM", revenueGrowth=15.0)
        adapter = MockFinancialDataAdapter({"TSM": report})
        verifier = CompanyVerifier(dataAdapter=adapter)

        prediction = makePrediction(
            prediction="台积电 营收增长 12%-18%",
            direction="up",
        )
        result = verifier.verify(prediction)

        assert result.verified is True
        assert result.actualOutcome["ticker"] == "TSM"
        assert result.actualOutcome["direction"] == "up"

    def test_inferDirection_up(self):
        """测试方向推断 - 上升。"""
        verifier = CompanyVerifier()
        report = makeFinancialReport(revenueGrowth=12.5)
        assert verifier._inferDirection(report) == "up"

    def test_inferDirection_down(self):
        """测试方向推断 - 下降。"""
        verifier = CompanyVerifier()
        report = makeFinancialReport(revenueGrowth=-8.0)
        assert verifier._inferDirection(report) == "down"

    def test_inferDirection_flat(self):
        """测试方向推断 - 持平。"""
        verifier = CompanyVerifier()
        report = makeFinancialReport(revenueGrowth=1.0)
        assert verifier._inferDirection(report) == "flat"

    def test_inferDirection_noGrowth(self):
        """测试方向推断 - 无营收增长率。"""
        verifier = CompanyVerifier()
        report = makeFinancialReport(revenueGrowth=None, grossMargin=65.0)
        direction = verifier._inferDirection(report)
        assert direction in ("up", "down", "flat")  # 根据 grossMargin 判断

    def test_normalizeDirection(self):
        """测试方向归一化。"""
        verifier = CompanyVerifier()
        assert verifier.normalizeDirection("positive") == "up"
        assert verifier.normalizeDirection("negative") == "down"
        assert verifier.normalizeDirection("增长") == "up"
        assert verifier.normalizeDirection("下降") == "down"
        assert verifier.normalizeDirection("持平") == "flat"
        assert verifier.normalizeDirection(None) == "flat"
        assert verifier.normalizeDirection("unknown") == "unknown"


# =============================================================================
# 测试 5：与 PredictionVerifier 集成
# =============================================================================
class TestCompanyVerifierIntegration:
    """测试 CompanyVerifier 与 PredictionVerifier 集成。"""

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
                ("rpt_cv_001", "daily", "Test", "# Test", "{}", 80.0, 0.7, "1.0", "2026-06-22T10:00:00Z"),
            )
            from datetime import timedelta
            now = datetime.now(timezone.utc)
            conn.execute(
                """
                INSERT INTO predictions
                (predictionId, reportId, type, prediction, direction, predictedTiming, confidence,
                 verificationMethod, status, expiresAt, createdAt)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "pred_cv_001", "rpt_cv_001", "company_impact",
                    "NVDA 营收增长 10%-15%", "up", "2026 Q3", 0.85,
                    "财报数据", "pending",
                    (now + timedelta(days=60)).isoformat(),
                    (now - timedelta(days=30)).isoformat(),
                ),
            )
            conn.commit()
        finally:
            conn.close()

        # 配置验证器
        report = makeFinancialReport("NVDA", revenueGrowth=12.0, period="2026 Q3")
        adapter = MockFinancialDataAdapter({"NVDA": report})
        companyVerifier = CompanyVerifier(dataAdapter=adapter)

        registry = VerifierRegistry()
        registry.register(companyVerifier)

        # 执行验证
        verifier = PredictionVerifier(dbPath=dbPath, registry=registry)
        summary = verifier.runVerification()

        assert summary.total == 1
        assert summary.verified == 1  # 方向对 + 幅度在区间 → accuracy=1.0 > 0.6

        # 验证数据库已更新
        from feedback.db import getFeedbackDb

        conn = getFeedbackDb(dbPath)
        try:
            row = conn.execute(
                "SELECT status, accuracyScore FROM predictions WHERE predictionId = ?",
                ("pred_cv_001",),
            ).fetchone()
            assert row["status"] == "verified"
            assert row["accuracyScore"] is not None
        finally:
            conn.close()


# =============================================================================
# 测试 6：AkShare 适配器
# =============================================================================
class TestAkShareAdapter:
    """测试 AkShare 适配器。"""

    def test_isAvailable(self):
        """测试可用性检查（取决于 akshare 是否安装）。"""
        adapter = AkShareAdapter()
        # 不断言具体值，因为取决于环境
        assert isinstance(adapter.isAvailable(), bool)

    def test_getFinancialData_unavailable(self):
        """测试 akshare 不可用时返回 None。"""
        adapter = AkShareAdapter()
        if not adapter.isAvailable():
            result = adapter.getFinancialData("NVDA")
            assert result is None


# =============================================================================
# 测试 7：工厂函数
# =============================================================================
class TestFactoryFunction:
    """测试工厂函数。"""

    def test_createCompanyVerifier_mock(self):
        """测试创建 Mock 验证器。"""
        verifier = createCompanyVerifier(useAkShare=False)
        assert isinstance(verifier, CompanyVerifier)
        assert isinstance(verifier.dataAdapter, MockFinancialDataAdapter)

    def test_createCompanyVerifier_akShare(self):
        """测试创建 AkShare 验证器（或回退到 Mock）。"""
        verifier = createCompanyVerifier(useAkShare=True)
        assert isinstance(verifier, CompanyVerifier)
        # 如果 akshare 不可用，应回退到 Mock
        assert verifier.dataAdapter.isAvailable()

    def test_createCompanyVerifier_customAdapter(self):
        """测试自定义适配器。"""
        report = makeFinancialReport("NVDA")
        adapter = MockFinancialDataAdapter({"NVDA": report})
        verifier = createCompanyVerifier(dataAdapter=adapter)
        assert verifier.dataAdapter is adapter


# =============================================================================
# 测试 8：常量验证
# =============================================================================
class TestConstants:
    """测试常量配置。"""

    def test_companyTickerMap_hasMajorCompanies(self):
        """测试公司映射表包含主要公司。"""
        assert "NVIDIA" in COMPANY_TICKER_MAP
        assert "NVDA" in COMPANY_TICKER_MAP
        assert "AMD" in COMPANY_TICKER_MAP
        assert "台积电" in COMPANY_TICKER_MAP
        assert "TSMC" in COMPANY_TICKER_MAP
        assert "Intel" in COMPANY_TICKER_MAP
        assert "三星" in COMPANY_TICKER_MAP
        assert "海力士" in COMPANY_TICKER_MAP
        assert "美光" in COMPANY_TICKER_MAP

    def test_directionAliases_hasAllDirections(self):
        """测试方向别名表包含所有方向。"""
        assert "up" in DIRECTION_ALIASES
        assert "positive" in DIRECTION_ALIASES
        assert "增长" in DIRECTION_ALIASES
        assert "down" in DIRECTION_ALIASES
        assert "negative" in DIRECTION_ALIASES
        assert "下降" in DIRECTION_ALIASES
        assert "flat" in DIRECTION_ALIASES
        assert "shortage" in DIRECTION_ALIASES
        assert "oversupply" in DIRECTION_ALIASES

    def test_financialDataAdapter_isAbstract(self):
        """测试 FinancialDataAdapter 是抽象基类。"""
        with pytest.raises(TypeError):
            FinancialDataAdapter()  # 不能实例化抽象类
