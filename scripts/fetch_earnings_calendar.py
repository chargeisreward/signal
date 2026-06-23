#!/usr/bin/env python3
"""财报日历监控脚本 — 监控 AI 算力产业链上市公司的财报发布日期。

监控公司（硬编码 + 可扩展）：
- GPU: NVIDIA (NVDA), AMD (AMD), Intel (INTC)
- 代工: TSMC (TSM), Samsung
- 存储: SK Hynix, Micron (MU), Samsung
- 云厂商: Google (GOOGL), Microsoft (MSFT), Meta (META), Amazon (AMZN)

数据源：
- SEC EDGAR API（免费，无需认证）— 检测 10-Q/10-K 申报
- 内置财报日历（基于历史模式预测下次财报日期）

输出：
- 写入 SQLite earnings_calendar 表
- --check-today 模式：检查今日是否有财报发布，触发预测验证

用法:
    python3 -m scripts.fetch_earnings_calendar
    python3 -m scripts.fetch_earnings_calendar --check-today
    python3 -m scripts.fetch_earnings_calendar --update-results

环境变量:
    FEEDBACK_DB_PATH — SQLite 数据库路径
"""
import argparse
import json
import os
import sqlite3
import sys
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import httpx
import structlog

# 项目根目录
projectRoot = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, projectRoot)

# 加载 .env 文件
try:
    from dotenv import load_dotenv
    envPath = os.path.expanduser("~/.openclaw/.env")
    if os.path.exists(envPath):
        load_dotenv(envPath)
except ImportError:
    pass

# structlog 配置
structlog.configure(
    processors=[
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.add_log_level,
        structlog.processors.JSONRenderer(),
    ],
)
logger = structlog.get_logger(__name__)

# SQLite 配置
SQLITE_DB_PATH = os.environ.get(
    "FEEDBACK_DB_PATH",
    os.path.join(projectRoot, "report_engine/data/reports.db"),
)

# SEC EDGAR API 配置
SEC_EDGAR_BASE = "https://data.sec.gov"
SEC_EDGAR_TIMEOUT = 30
SEC_USER_AGENT = "LoopEngineering/1.0 (loopeng@example.com)"


# =============================================================================
# 监控公司列表（SEC CIK + 历史财报模式）
# =============================================================================
MONITORED_COMPANIES = [
    # GPU 厂商
    {"company": "NVIDIA", "ticker": "NVDA", "cik": "0001045810", "sector": "GPU"},
    {"company": "AMD", "ticker": "AMD", "cik": "0000002488", "sector": "GPU"},
    {"company": "Intel", "ticker": "INTC", "cik": "0000050863", "sector": "GPU"},
    # 代工厂
    {"company": "TSMC", "ticker": "TSM", "cik": "0001046179", "sector": "代工"},
    # 存储厂商
    {"company": "Micron", "ticker": "MU", "cik": "0000723125", "sector": "存储"},
    # 云厂商
    {"company": "Google", "ticker": "GOOGL", "cik": "0001652044", "sector": "云"},
    {"company": "Microsoft", "ticker": "MSFT", "cik": "0000789019", "sector": "云"},
    {"company": "Meta", "ticker": "META", "cik": "0001326801", "sector": "云"},
    {"company": "Amazon", "ticker": "AMZN", "cik": "0001018724", "sector": "云"},
]


# =============================================================================
# 数据库操作
# =============================================================================
def initEarningsCalendarTable() -> None:
    """初始化 earnings_calendar 表（如果不存在）。"""
    conn = sqlite3.connect(SQLITE_DB_PATH)
    try:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS earnings_calendar (
                eventId        TEXT PRIMARY KEY,
                company        TEXT NOT NULL,
                ticker         TEXT,
                reportDate     TEXT NOT NULL,
                quarter        TEXT,
                fiscalYear     INTEGER,
                status         TEXT NOT NULL DEFAULT 'upcoming',
                actualRevenue  REAL,
                actualEps      REAL,
                actualGrowth   REAL,
                fetchedAt      TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_earnings_calendar_date ON earnings_calendar(reportDate DESC);
            CREATE INDEX IF NOT EXISTS idx_earnings_calendar_company ON earnings_calendar(company, reportDate DESC);
            CREATE INDEX IF NOT EXISTS idx_earnings_calendar_status ON earnings_calendar(status, reportDate DESC);
        """)
        conn.commit()
    finally:
        conn.close()


def saveEarningsEvent(event: Dict[str, Any]) -> bool:
    """保存财报事件到数据库（upsert）。

    Args:
        event: 财报事件字典

    Returns:
        bool: 是否成功保存
    """
    conn = sqlite3.connect(SQLITE_DB_PATH)
    try:
        cursor = conn.cursor()
        # 检查是否已存在（按 company + reportDate 去重）
        cursor.execute(
            "SELECT eventId FROM earnings_calendar WHERE company = ? AND reportDate = ?",
            (event["company"], event["reportDate"]),
        )
        existing = cursor.fetchone()
        if existing:
            # 更新已有记录
            eventId = existing[0]
            cursor.execute(
                """
                UPDATE earnings_calendar
                SET status = ?, actualRevenue = ?, actualEps = ?, actualGrowth = ?, fetchedAt = ?
                WHERE eventId = ?
                """,
                (
                    event.get("status", "upcoming"),
                    event.get("actualRevenue"),
                    event.get("actualEps"),
                    event.get("actualGrowth"),
                    event.get("fetchedAt", datetime.now(timezone.utc).isoformat()),
                    eventId,
                ),
            )
        else:
            # 插入新记录
            eventId = event.get("eventId") or f"earn_{uuid.uuid4().hex[:12]}"
            cursor.execute(
                """
                INSERT INTO earnings_calendar
                    (eventId, company, ticker, reportDate, quarter, fiscalYear,
                     status, actualRevenue, actualEps, actualGrowth, fetchedAt)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    eventId,
                    event["company"],
                    event.get("ticker"),
                    event["reportDate"],
                    event.get("quarter"),
                    event.get("fiscalYear"),
                    event.get("status", "upcoming"),
                    event.get("actualRevenue"),
                    event.get("actualEps"),
                    event.get("actualGrowth"),
                    event.get("fetchedAt", datetime.now(timezone.utc).isoformat()),
                ),
            )
        conn.commit()
        return True
    except sqlite3.Error as e:
        logger.error("earnings_save_failed", error=str(e), company=event.get("company"))
        return False
    finally:
        conn.close()


def getTodayEarnings() -> List[Dict[str, Any]]:
    """获取今日发布的财报列表。

    Returns:
        List[Dict]: 今日财报列表
    """
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    conn = sqlite3.connect(SQLITE_DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        cursor = conn.execute(
            """
            SELECT * FROM earnings_calendar
            WHERE reportDate LIKE ?
            ORDER BY reportDate
            """,
            (f"{today}%",),
        )
        return [dict(row) for row in cursor.fetchall()]
    finally:
        conn.close()


def getRecentEarningsForCompany(company: str, days: int = 90) -> Optional[Dict[str, Any]]:
    """获取某公司最近一次已发布的财报。

    Args:
        company: 公司名称
        days: 查询天数范围

    Returns:
        Optional[Dict]: 最近财报（status='reported'），无则返回 None
    """
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    conn = sqlite3.connect(SQLITE_DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        cursor = conn.execute(
            """
            SELECT * FROM earnings_calendar
            WHERE company = ? AND status = 'reported' AND reportDate >= ?
            ORDER BY reportDate DESC LIMIT 1
            """,
            (company, cutoff),
        )
        row = cursor.fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


# =============================================================================
# SEC EDGAR API 调用
# =============================================================================
async def fetchSecFilings(cik: str, formType: str = "10-Q") -> List[Dict[str, Any]]:
    """从 SEC EDGAR 获取公司申报记录。

    Args:
        cik: SEC CIK 号（含前导零）
        formType: 申报类型（10-Q/10-K）

    Returns:
        List[Dict]: 申报记录列表（含 filingDate/form）
    """
    url = f"{SEC_EDGAR_BASE}/submissions/CIK{cik}.json"
    headers = {"User-Agent": SEC_USER_AGENT}

    try:
        async with httpx.AsyncClient(timeout=SEC_EDGAR_TIMEOUT) as client:
            response = await client.get(url, headers=headers)
            response.raise_for_status()
            data = response.json()

            # 提取最近 10-Q/10-K 申报
            recent = data.get("filings", {}).get("recent", {})
            forms = recent.get("form", [])
            dates = recent.get("filingDate", [])
            accessionNos = recent.get("accessionNumber", [])

            filings = []
            for i, form in enumerate(forms):
                if form == formType and i < len(dates):
                    filings.append({
                        "form": form,
                        "filingDate": dates[i],
                        "accessionNo": accessionNos[i] if i < len(accessionNos) else "",
                    })
            return filings
    except Exception as e:
        logger.error("sec_edgar_fetch_failed", cik=cik, error=str(e))
        return []


async def syncEarningsFromSec() -> int:
    """从 SEC EDGAR 同步财报申报记录。

    Returns:
        int: 同步的财报事件数
    """
    now = datetime.now(timezone.utc)
    currentYear = now.year
    syncedCount = 0

    for company in MONITORED_COMPANIES:
        # 获取最近的 10-Q 和 10-K 申报
        filings10Q = await fetchSecFilings(company["cik"], "10-Q")
        filings10K = await fetchSecFilings(company["cik"], "10-K")

        allFilings = filings10Q[:4] + filings10K[:1]  # 最近 4 个 10-Q + 1 个 10-K

        for filing in allFilings:
            filingDate = filing.get("filingDate", "")
            if not filingDate:
                continue

            # 推断季度和财年
            form = filing.get("form", "")
            quarter = ""
            fiscalYear = currentYear

            if form == "10-K":
                quarter = "Q4 (年报)"
            elif form == "10-Q":
                # 根据申报月份推断季度
                month = int(filingDate.split("-")[1]) if "-" in filingDate else 0
                if month in (1, 2, 3):
                    quarter = "Q4"
                    fiscalYear = currentYear - 1
                elif month in (4, 5, 6):
                    quarter = "Q1"
                elif month in (7, 8, 9):
                    quarter = "Q2"
                elif month in (10, 11, 12):
                    quarter = "Q3"

            event = {
                "company": company["company"],
                "ticker": company["ticker"],
                "reportDate": filingDate,
                "quarter": quarter,
                "fiscalYear": fiscalYear,
                "status": "reported",  # SEC 申报意味着已发布
                "fetchedAt": now.isoformat(),
            }

            if saveEarningsEvent(event):
                syncedCount += 1

        # 避免 SEC API 速率限制（每秒不超过 10 次请求）
        import asyncio
        await asyncio.sleep(0.2)

    logger.info("earnings_synced_from_sec", count=syncedCount)
    return syncedCount


# =============================================================================
# 财报日历预测（基于历史模式）
# =============================================================================
def generateExpectedEarningsCalendar() -> int:
    """基于历史模式生成本年度预期财报日期。

    大多数公司按季度发布财报，日期相对固定：
    - Q1 财报：4月底-5月中
    - Q2 财报：7月底-8月中
    - Q3 财报：10月底-11月中
    - Q4 财报（年报）：1月底-2月中

    Returns:
        int: 生成的预期财报事件数
    """
    now = datetime.now(timezone.utc)
    currentYear = now.year

    # 各公司的财报日期模式（月份，日份近似）
    earningsPatterns = {
        "NVIDIA": {"Q4": (2, 21), "Q1": (5, 22), "Q2": (8, 23), "Q3": (11, 20)},
        "AMD": {"Q4": (1, 30), "Q1": (5, 2), "Q2": (8, 1), "Q3": (11, 1)},
        "Intel": {"Q4": (1, 25), "Q1": (4, 25), "Q2": (7, 25), "Q3": (10, 25)},
        "TSMC": {"Q4": (1, 18), "Q1": (4, 18), "Q2": (7, 18), "Q3": (10, 18)},
        "Micron": {"Q1": (3, 20), "Q2": (6, 20), "Q3": (9, 20), "Q4": (12, 20)},
        "Google": {"Q4": (2, 1), "Q1": (4, 25), "Q2": (7, 25), "Q3": (10, 25)},
        "Microsoft": {"Q4": (1, 30), "Q1": (4, 25), "Q2": (7, 25), "Q3": (10, 25)},
        "Meta": {"Q4": (2, 1), "Q1": (4, 25), "Q2": (7, 25), "Q3": (10, 25)},
        "Amazon": {"Q4": (2, 1), "Q1": (4, 28), "Q2": (7, 28), "Q3": (10, 28)},
    }

    generatedCount = 0
    for company in MONITORED_COMPANIES:
        companyName = company["company"]
        if companyName not in earningsPatterns:
            continue

        pattern = earningsPatterns[companyName]
        for quarter, (month, day) in pattern.items():
            # 生成本年度的预期财报日期
            try:
                reportDate = datetime(currentYear, month, day).strftime("%Y-%m-%d")
            except ValueError:
                continue

            # 如果日期已过，标记为已发布（实际数据需从 SEC 同步）
            status = "upcoming"
            if reportDate < now.strftime("%Y-%m-%d"):
                status = "reported"  # 预期已发布，实际数据待 SEC 同步

            event = {
                "company": companyName,
                "ticker": company["ticker"],
                "reportDate": reportDate,
                "quarter": quarter,
                "fiscalYear": currentYear,
                "status": status,
                "fetchedAt": now.isoformat(),
            }

            if saveEarningsEvent(event):
                generatedCount += 1

    logger.info("expected_earnings_generated", count=generatedCount)
    return generatedCount


# =============================================================================
# 主流程
# =============================================================================
async def runSync() -> Dict[str, Any]:
    """执行财报日历同步。

    Returns:
        Dict: 同步结果汇总
    """
    print(f"\n{'=' * 60}")
    print(f"财报日历同步")
    print(f"{'=' * 60}")

    # Step 1: 初始化表
    initEarningsCalendarTable()
    print("✓ earnings_calendar 表已初始化")

    # Step 2: 生成预期财报日历
    expectedCount = generateExpectedEarningsCalendar()
    print(f"✓ 生成 {expectedCount} 条预期财报记录")

    # Step 3: 从 SEC EDGAR 同步实际申报
    print("\n从 SEC EDGAR 同步实际申报...")
    secCount = await syncEarningsFromSec()
    print(f"✓ 同步 {secCount} 条 SEC 申报记录")

    print(f"\n{'=' * 60}")
    print(f"同步完成")
    print(f"{'=' * 60}\n")

    return {
        "expectedCount": expectedCount,
        "secCount": secCount,
        "totalGenerated": expectedCount + secCount,
    }


def checkTodayEarnings() -> Dict[str, Any]:
    """检查今日是否有财报发布。

    Returns:
        Dict: 检查结果（含今日财报列表）
    """
    print(f"\n{'=' * 60}")
    print(f"今日财报检查")
    print(f"{'=' * 60}")

    todayEarnings = getTodayEarnings()

    if not todayEarnings:
        print("今日无财报发布")
    else:
        print(f"今日有 {len(todayEarnings)} 家公司发布财报：")
        for e in todayEarnings:
            print(f"  - {e['company']} ({e.get('ticker', '')}) {e.get('quarter', '')} - {e['reportDate']}")

    print(f"\n{'=' * 60}\n")

    return {
        "todayCount": len(todayEarnings),
        "earnings": todayEarnings,
    }


# =============================================================================
# CLI 入口
# =============================================================================
def main():
    """命令行入口。"""
    # 确保 earnings_calendar 表已创建
    try:
        from feedback.db import initFeedbackDb
        initFeedbackDb()
    except Exception as e:
        logger.warning("init_feedback_db_failed", error=str(e))

    parser = argparse.ArgumentParser(description="财报日历监控 — 监控 AI 算力产业链上市公司财报")
    parser.add_argument(
        "--check-today",
        action="store_true",
        help="检查今日是否有财报发布",
    )
    parser.add_argument(
        "--update-results",
        action="store_true",
        help="从 SEC EDGAR 更新财报实际结果",
    )
    args = parser.parse_args()

    if args.check_today:
        checkTodayEarnings()
    else:
        import asyncio
        asyncio.run(runSync())


if __name__ == "__main__":
    main()
