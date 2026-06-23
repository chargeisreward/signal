"""
Layer 5 预测验证器 — 公司影响验证器（T11.3）。

职责：
  - 验证 company_impact 类型的预测项
  - 查询财报数据（营收增长率 / 毛利率）获取实际结果
  - 将实际结果转换为 direction/magnitude/timing 供准确度计算

数据源：
  - SEC EDGAR API（https://data.sec.gov/）
  - AkShare（akshare.stock_financial_report）
  - 公司 IR 页面
  - Mock 数据源（测试用）

使用示例：
    from feedback.verifiers.company_verifier import CompanyVerifier, MockFinancialDataAdapter

    # 使用 Mock 数据源
    mockAdapter = MockFinancialDataAdapter({
        "NVDA": FinancialReport(ticker="NVDA", period="2026 Q3", revenueGrowth=12.5, ...),
    })
    verifier = CompanyVerifier(dataAdapter=mockAdapter)
    result = verifier.verify(prediction)
"""

import re
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import structlog

from feedback.verifiers.base import BaseVerifier, VerificationResult

logger = structlog.get_logger(__name__)


# =============================================================================
# 常量
# =============================================================================
# 已知公司 ticker 映射（公司名 → ticker）
COMPANY_TICKER_MAP = {
    "NVIDIA": "NVDA",
    "NVDA": "NVDA",
    "AMD": "AMD",
    "台积电": "TSM",
    "TSMC": "TSM",
    "Intel": "INTC",
    "英特尔": "INTC",
    "Samsung": "005930",
    "三星": "005930",
    "SK Hynix": "000660",
    "海力士": "000660",
    "Micron": "MU",
    "美光": "MU",
    "Broadcom": "AVGO",
    "博通": "AVGO",
    "Qualcomm": "QCOM",
    "高通": "QCOM",
    "ASML": "ASML",
    "Applied Materials": "AMAT",
    "应用材料": "AMAT",
    "Lam Research": "LRCX",
    "泛林": "LRCX",
    "Tokyo Electron": "8035",
    "东京电子": "8035",
    "Sony": "SONY",
    "索尼": "SONY",
    "Huawei": "HUAWEI",
    "华为": "HUAWEI",
    "SMIC": "0981",
    "中芯国际": "0981",
    "HBM4": None,  # 非公司名
}

# 方向映射（统一不同来源的方向表达）
DIRECTION_ALIASES = {
    "up": "up", "positive": "up", "增长": "up", "上升": "up", "利好": "up",
    "down": "down", "negative": "down", "下降": "down", "下滑": "down", "利空": "down",
    "flat": "flat", "neutral": "flat", "持平": "flat", "稳定": "flat",
    "shortage": "shortage", "紧缺": "shortage", "短缺": "shortage",
    "oversupply": "oversupply", "过剩": "oversupply", "供过于求": "oversupply",
    "transition": "transition", "切换": "transition",
}


# =============================================================================
# 数据类
# =============================================================================
@dataclass
class FinancialReport:
    """
    财报数据。

    Attributes:
        ticker: 公司股票代码
        period: 财报期间（如 "2026 Q3" / "2026-09"）
        revenue: 营收（单位：亿美元，可选）
        revenueGrowth: 营收增长率（百分比，如 12.5 表示 +12.5%）
        grossMargin: 毛利率（百分比，如 65.0 表示 65%）
        netIncome: 净利润（单位：亿美元，可选）
        eps: 每股收益（可选）
        reportDate: 财报发布日期（ISO-8601）
        source: 数据来源（如 "SEC EDGAR" / "AkShare"）
        fiscalYear: 财年（如 2026）
        quarter: 季度（1-4，可选）
    """

    ticker: str
    period: str
    revenueGrowth: Optional[float] = None
    grossMargin: Optional[float] = None
    revenue: Optional[float] = None
    netIncome: Optional[float] = None
    eps: Optional[float] = None
    reportDate: Optional[str] = None
    source: str = "unknown"
    fiscalYear: Optional[int] = None
    quarter: Optional[int] = None

    def toDict(self) -> Dict[str, Any]:
        """转换为字典。"""
        return asdict(self)


# =============================================================================
# 财报数据源适配器抽象基类
# =============================================================================
class FinancialDataAdapter(ABC):
    """
    财报数据源适配器抽象基类。

    子类需实现：
      - getFinancialData(ticker, period) -> Optional[FinancialReport]

    已知实现：
      - MockFinancialDataAdapter: Mock 数据源（测试用）
      - AkShareAdapter: AkShare 数据源（实际使用，需 akshare 库）
    """

    @abstractmethod
    def getFinancialData(self, ticker: str, period: Optional[str] = None) -> Optional[FinancialReport]:
        """
        获取指定公司的财报数据。

        Args:
            ticker: 公司股票代码（如 "NVDA"）
            period: 财报期间（如 "2026 Q3"，None 则返回最新一期）

        Returns:
            FinancialReport 或 None（数据不可用）
        """
        raise NotImplementedError

    def isAvailable(self) -> bool:
        """数据源是否可用（子类可重写以检查依赖库/网络）。"""
        return True


# =============================================================================
# Mock 财报数据源（测试用）
# =============================================================================
class MockFinancialDataAdapter(FinancialDataAdapter):
    """
    Mock 财报数据源 — 用于测试和开发。

    使用预设的财报数据返回结果。
    """

    def __init__(self, reports: Optional[Dict[str, FinancialReport]] = None):
        """
        Args:
            reports: ticker → FinancialReport 映射（None 则返回空）
        """
        self.reports = reports or {}

    def getFinancialData(self, ticker: str, period: Optional[str] = None) -> Optional[FinancialReport]:
        """返回预设的财报数据。"""
        report = self.reports.get(ticker)
        if report is None:
            logger.info("mock_adapter_no_data", ticker=ticker)
            return None
        # 如果指定了 period，检查是否匹配（不匹配也返回，因为 mock 数据有限）
        return report

    def isAvailable(self) -> bool:
        """Mock 数据源始终可用。"""
        return True


# =============================================================================
# AkShare 财报数据源（实际使用，需 akshare 库）
# =============================================================================
class AkShareAdapter(FinancialDataAdapter):
    """
    AkShare 财报数据源 — 通过 AkShare 获取 A 股/港股/美股财报数据。

    依赖：akshare 库（pip install akshare）
    """

    def __init__(self):
        """初始化 AkShare 适配器。"""
        self._akshare = None
        try:
            import akshare as ak
            self._akshare = ak
        except ImportError:
            logger.warning("akshare_not_installed")

    def isAvailable(self) -> bool:
        """检查 akshare 是否已安装。"""
        return self._akshare is not None

    def getFinancialData(self, ticker: str, period: Optional[str] = None) -> Optional[FinancialReport]:
        """
        通过 AkShare 获取财报数据。

        Args:
            ticker: 公司股票代码（如 "NVDA" / "600519"）
            period: 财报期间

        Returns:
            FinancialReport 或 None
        """
        if not self.isAvailable():
            logger.warning("akshare_unavailable")
            return None

        try:
            # 使用 AkShare 获取美股/A股财报数据
            # 注意：实际 API 可能因 akshare 版本不同而有差异
            df = self._akshare.stock_financial_report(symbol=ticker)
            if df is None or len(df) == 0:
                return None

            # 取最新一期
            latest = df.iloc[0]
            revenueGrowth = self._parseFloat(latest.get("营业收入同比增长率"))
            grossMargin = self._parseFloat(latest.get("销售毛利率"))

            reportPeriod = str(latest.get("报告期", ""))

            return FinancialReport(
                ticker=ticker,
                period=reportPeriod,
                revenueGrowth=revenueGrowth,
                grossMargin=grossMargin,
                source="AkShare",
                reportDate=str(latest.get("公告日期", "")),
            )
        except Exception as e:
            logger.exception("akshare_fetch_error", ticker=ticker, error=str(e))
            return None

    def _parseFloat(self, value: Any) -> Optional[float]:
        """安全解析浮点数。"""
        if value is None:
            return None
        try:
            if isinstance(value, str):
                # 去除百分号和空格
                value = value.replace("%", "").replace(" ", "").replace("--", "")
                if not value:
                    return None
            return float(value)
        except (ValueError, TypeError):
            return None


# =============================================================================
# 公司影响验证器
# =============================================================================
class CompanyVerifier(BaseVerifier):
    """
    公司影响验证器 — 验证 company_impact 类型的预测。

    流程：
      1. 从预测文本中提取公司 ticker
      2. 从预测文本中提取预测期间
      3. 通过数据源适配器查询财报数据
      4. 将财报数据转换为 actualOutcome（direction/magnitude/timing）
      5. 返回 VerificationResult

    配置：
      - dataAdapter: 财报数据源适配器（默认 MockFinancialDataAdapter）
      - minDataAge: 数据最小年龄（天，未使用，预留）
    """

    def __init__(
        self,
        dataAdapter: Optional[FinancialDataAdapter] = None,
        **kwargs,
    ):
        """
        初始化公司影响验证器。

        Args:
            dataAdapter: 财报数据源适配器（None 则使用 MockFinancialDataAdapter）
        """
        self.dataAdapter = dataAdapter or MockFinancialDataAdapter()

    @property
    def predictionType(self) -> str:
        """返回预测类型。"""
        return "company_impact"

    def canVerify(self, prediction: Dict[str, Any]) -> bool:
        """
        判断是否能验证此预测。

        条件：
          - type == "company_impact"
          - 数据源可用
          - 能从预测文本中提取 ticker

        Args:
            prediction: 预测项字典

        Returns:
            bool: 是否可验证
        """
        if prediction.get("type") != self.predictionType:
            return False
        if not self.dataAdapter.isAvailable():
            return False
        ticker = self.extractTicker(prediction.get("prediction", ""))
        return ticker is not None

    def verify(self, prediction: Dict[str, Any]) -> VerificationResult:
        """
        验证公司影响预测。

        Args:
            prediction: 预测项字典

        Returns:
            VerificationResult: 验证结果
        """
        predictionId = prediction.get("predictionId", "unknown")
        predictionText = prediction.get("prediction", "")
        predictedTiming = prediction.get("predictedTiming", "")
        nowIso = datetime.now(timezone.utc).isoformat()

        # Step 1: 提取 ticker
        ticker = self.extractTicker(predictionText)
        if not ticker:
            return VerificationResult(
                predictionId=predictionId,
                verified=False,
                status="pending",
                reason=f"无法从预测文本提取公司 ticker: {predictionText}",
                verifiedAt=nowIso,
            )

        # Step 2: 查询财报数据
        if not self.dataAdapter.isAvailable():
            return VerificationResult(
                predictionId=predictionId,
                verified=False,
                status="pending",
                reason="财报数据源不可用",
                verifiedAt=nowIso,
            )

        report = self.dataAdapter.getFinancialData(ticker, period=predictedTiming)
        if report is None:
            return VerificationResult(
                predictionId=predictionId,
                verified=False,
                status="pending",
                reason=f"未找到 {ticker} 的财报数据",
                verifiedAt=nowIso,
            )

        # Step 3: 转换为 actualOutcome
        actualOutcome = self._buildActualOutcome(report, prediction)

        # Step 4: 返回验证结果
        return VerificationResult(
            predictionId=predictionId,
            verified=True,
            actualOutcome=actualOutcome,
            dataSource=report.source,
            verifiedAt=nowIso,
        )

    # -------------------------------------------------------------------------
    # 辅助方法
    # -------------------------------------------------------------------------
    def extractTicker(self, text: str) -> Optional[str]:
        """
        从预测文本中提取公司 ticker。

        支持格式：
          - "NVDA 营收影响 +15%" → NVDA
          - "NVIDIA 营收增长 10%" → NVDA
          - "台积电 产能提升" → TSM

        Args:
            text: 预测文本

        Returns:
            str: ticker 或 None
        """
        if not text:
            return None

        # 先尝试匹配已知公司名/ticker
        for companyName, ticker in COMPANY_TICKER_MAP.items():
            if companyName in text:
                if ticker is not None:
                    return ticker

        # 尝试匹配全大写的股票代码（2-6 个字母）
        tickerMatch = re.search(r"\b([A-Z]{2,6})\b", text)
        if tickerMatch:
            candidate = tickerMatch.group(1)
            # 排除常见非 ticker 的大写词
            excludedWords = {"Q1", "Q2", "Q3", "Q4", "HBM", "GPU", "CPU", "AI", "ML",
                              "API", "URL", "ID", "IR", "SEC", "IT", "ICT", "DRAM",
                              "NAND", "TSMC", "HBM3", "HBM4", "DDR", "PCB", "LED",
                              "FPGA", "ASIC", "SOI", "MEMS", "RF", "IoT", "VR", "AR"}
            if candidate not in excludedWords:
                return candidate

        return None

    def _buildActualOutcome(
        self,
        report: FinancialReport,
        prediction: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        将财报数据转换为 actualOutcome。

        Args:
            report: 财报数据
            prediction: 预测项

        Returns:
            dict: actualOutcome（含 direction/magnitude/timing/source）
        """
        # 从营收增长率推断方向
        direction = self._inferDirection(report)

        # 幅度 = 营收增长率
        magnitude = report.revenueGrowth

        # 时点 = 财报期间
        timing = report.period

        return {
            "direction": direction,
            "magnitude": magnitude,
            "timing": timing,
            "source": report.source,
            "ticker": report.ticker,
            "revenueGrowth": report.revenueGrowth,
            "grossMargin": report.grossMargin,
            "reportDate": report.reportDate,
        }

    def _inferDirection(self, report: FinancialReport) -> str:
        """
        从财报数据推断实际方向。

        规则：
          - revenueGrowth > 2% → "up"
          - revenueGrowth < -2% → "down"
          - |revenueGrowth| <= 2% → "flat"
          - 无 revenueGrowth → 根据 grossMargin 判断

        Args:
            report: 财报数据

        Returns:
            str: 方向（up/down/flat）
        """
        if report.revenueGrowth is not None:
            if report.revenueGrowth > 2.0:
                return "up"
            elif report.revenueGrowth < -2.0:
                return "down"
            else:
                return "flat"

        # 无营收增长率时，根据毛利率判断（如果有的话）
        if report.grossMargin is not None:
            if report.grossMargin > 50.0:
                return "up"
            elif report.grossMargin < 30.0:
                return "down"

        return "flat"

    def normalizeDirection(self, direction: Optional[str]) -> str:
        """
        归一化方向表达（将不同来源的方向词统一）。

        Args:
            direction: 方向词（如 "positive" / "增长" / "up"）

        Returns:
            str: 归一化后的方向（up/down/flat/shortage/oversupply/transition）
        """
        if not direction:
            return "flat"
        return DIRECTION_ALIASES.get(direction, direction.lower())


# =============================================================================
# 模块级工厂函数
# =============================================================================
def createCompanyVerifier(
    useAkShare: bool = False,
    dataAdapter: Optional[FinancialDataAdapter] = None,
    **kwargs,
) -> CompanyVerifier:
    """
    创建公司影响验证器。

    Args:
        useAkShare: 是否使用 AkShare 数据源（False 使用 Mock）
        dataAdapter: 自定义数据源适配器（优先于 useAkShare）
        **kwargs: 传递给 CompanyVerifier 的参数

    Returns:
        CompanyVerifier: 验证器实例
    """
    if dataAdapter is not None:
        adapter = dataAdapter
    elif useAkShare:
        adapter = AkShareAdapter()
        if not adapter.isAvailable():
            logger.warning("akshare_unavailable_fallback_to_mock")
            adapter = MockFinancialDataAdapter()
    else:
        adapter = MockFinancialDataAdapter()

    return CompanyVerifier(dataAdapter=adapter, **kwargs)
