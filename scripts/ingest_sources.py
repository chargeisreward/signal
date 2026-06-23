"""
信源拉取脚本 — 独立运行，不依赖完整 S3 Service。

从 PostgreSQL 读取信源配置，调用 S3 适配器抓取内容，
存储到 PostgreSQL raw_items 表，并生成日报通过 ServerFan 推送。

使用方式：
    # 首次全量拉取所有信源
    python3 -m scripts.ingest_sources --all

    # 按 Tier 拉取
    python3 -m scripts.ingest_sources --tier 1

    # 拉取并生成报告推送
    python3 -m scripts.ingest_sources --all --push

定时任务：
    # crontab 配置（保持原有频率）
    # Tier 1: 每 30 分钟
    */30 * * * * cd /home/ubuntu/loopeng && python3 -m scripts.ingest_sources --tier 1
    # Tier 2: 每 2 小时
    0 */2 * * * cd /home/ubuntu/loopeng && python3 -m scripts.ingest_sources --tier 2
    # Tier 3: 每 6 小时
    0 */6 * * * cd /home/ubuntu/loopeng && python3 -m scripts.ingest_sources --tier 3
    # 每日报告推送: 每天早上 8:00
    0 8 * * * cd /home/ubuntu/loopeng && python3 -m scripts.ingest_sources --daily-report
"""

import argparse
import asyncio
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

# 添加项目根目录到 sys.path
projectRoot = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, projectRoot)
sys.path.insert(0, os.path.join(projectRoot, "s3-service"))

# 加载 .env 文件中的环境变量
try:
    from dotenv import load_dotenv
    envPath = os.path.expanduser("~/.openclaw/.env")
    if os.path.exists(envPath):
        load_dotenv(envPath)
except ImportError:
    pass

import psycopg2
import psycopg2.extras
import structlog

logger = structlog.get_logger(__name__)


# =============================================================================
# PostgreSQL 连接
# =============================================================================
def getConn():
    """获取 PostgreSQL 连接。"""
    return psycopg2.connect(
        host=os.environ.get("POSTGRES_HOST", "localhost"),
        port=int(os.environ.get("POSTGRES_PORT", "5432")),
        dbname=os.environ.get("POSTGRES_DB", "loopengneering"),
        user=os.environ.get("POSTGRES_USER", "loop"),
        password=os.environ.get("POSTGRES_PASSWORD", "change_me_in_production"),
    )


# =============================================================================
# 信源拉取
# =============================================================================
async def fetchSource(source: Dict[str, Any]) -> Dict[str, Any]:
    """拉取单个信源。

    Args:
        source: 信源配置（包含 sourceId/sourceName/sourceType/config）

    Returns:
        Dict: 拉取结果（包含 sourceId/sourceName/itemCount/errors）
    """
    sourceId = source["sourceId"]
    sourceName = source["sourceName"]
    sourceType = source["sourceType"]
    config = source.get("config", {}) or {}
    lastFetchedAt = source.get("lastFetchedAt")

    # 将 lastFetchedAt 转为 datetime
    if lastFetchedAt and isinstance(lastFetchedAt, str):
        lastFetchedAt = datetime.fromisoformat(lastFetchedAt)

    result = {
        "sourceId": sourceId,
        "sourceName": sourceName,
        "sourceType": sourceType,
        "itemCount": 0,
        "newCount": 0,
        "errors": [],
        "durationMs": 0,
    }

    startTime = datetime.now(timezone.utc)

    try:
        # 动态导入适配器
        from src.adapters.base import getAdapter

        # 优先使用 config.adapter 字段（rss/arxiv/sec/social/web），回退到 sourceType
        # 这样可支持 sourceType=newsletter 但 adapter=rss 的信源
        adapterType = config.get("adapter") or sourceType
        adapter = getAdapter(adapterType)
        adapterResult = await adapter.fetch(
            sourceId=sourceId,
            sourceConfig=config,
            lastFetchedAt=lastFetchedAt,
        )

        result["itemCount"] = adapterResult.totalCount
        result["newCount"] = adapterResult.newCount
        result["errors"] = adapterResult.errors

        # 存储到 PostgreSQL raw_items 表
        if adapterResult.items:
            await storeRawItems(sourceId, adapterResult.items)

        # 更新信源的 lastFetchedAt
        updateLastFetched(sourceId)

        logger.info(
            "source_fetched",
            sourceId=sourceId,
            sourceName=sourceName,
            total=adapterResult.totalCount,
            new=adapterResult.newCount,
            errors=len(adapterResult.errors),
        )

    except Exception as e:
        result["errors"].append(str(e))
        logger.error(
            "source_fetch_failed",
            sourceId=sourceId,
            sourceName=sourceName,
            error=str(e),
        )

    result["durationMs"] = int((datetime.now(timezone.utc) - startTime).total_seconds() * 1000)
    return result


async def storeRawItems(sourceId: str, items: List[Any]) -> None:
    """存储原始内容到 PostgreSQL raw_items 表。

    Args:
        sourceId: 信源 ID
        items: RawItemData 列表
    """
    conn = getConn()
    cursor = conn.cursor()

    for item in items:
        try:
            cursor.execute(
                """
                INSERT INTO raw_items
                    ("sourceId", title, content, url, author, "publishedAt",
                     "fetchedAt", hash, processed, metadata)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (hash) DO NOTHING
                """,
                (
                    sourceId,
                    item.title,
                    item.content[:10000],  # 限制内容长度
                    item.url,
                    item.author,
                    item.publishedAt,
                    item.fetchedAt,
                    item.hash,
                    False,  # processed = false
                    json.dumps(item.meta) if item.meta else None,
                ),
            )
        except Exception as e:
            logger.error("store_raw_item_failed", sourceId=sourceId, error=str(e))

    conn.commit()
    conn.close()


def updateLastFetched(sourceId: str) -> None:
    """更新信源的最后抓取时间。

    Args:
        sourceId: 信源 ID
    """
    conn = getConn()
    cursor = conn.cursor()
    cursor.execute(
        'UPDATE sources SET "lastFetchedAt" = %s WHERE "sourceId" = %s',
        (datetime.now(timezone.utc), sourceId),
    )
    conn.commit()
    conn.close()


def getSources(tier: Optional[int] = None, allSources: bool = False) -> List[Dict[str, Any]]:
    """从 PostgreSQL 获取信源列表。

    Args:
        tier: 按 Tier 筛选
        allSources: 获取所有信源

    Returns:
        List[Dict]: 信源列表
    """
    conn = getConn()
    cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

    sql = 'SELECT "sourceId", "sourceName", "sourceType", tier, config, "lastFetchedAt" FROM sources'
    params: List[Any] = []

    if allSources:
        pass  # 获取所有
    elif tier is not None:
        sql += " WHERE tier = %s"
        params.append(tier)
    else:
        sql += " WHERE tier = 1"  # 默认 Tier 1

    sql += " ORDER BY tier, \"sourceName\""
    cursor.execute(sql, params)
    sources = [dict(row) for row in cursor.fetchall()]
    conn.close()

    return sources


# =============================================================================
# 报告存储（写入 SQLite reports 表，供 Dashboard 读取）
# =============================================================================
def saveReportToDb(reportMd: str, reportType: str, title: str, overallScore: float = 0.0) -> str:
    """将报告写入 SQLite reports 表。

    Args:
        reportMd: Markdown 格式报告
        reportType: 报告类型（daily_brief/ingest_report 等）
        title: 报告标题
        overallScore: 综合评分

    Returns:
        str: 报告 ID
    """
    import sqlite3 as sqlite3mod
    import uuid

    reportId = f"rpt_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:6]}"
    dbPath = os.environ.get("FEEDBACK_DB_PATH", os.path.join(projectRoot, "report_engine/data/reports.db"))

    conn = sqlite3mod.connect(dbPath)
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO reports
            ("reportId", "reportType", title, markdown, deltas,
             "overallScore", "overallConfidence", "templateVersion",
             "generatedAt", "generatedBy", status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            reportId,
            reportType,
            title,
            reportMd,
            "[]",  # deltas 空数组
            overallScore,
            0.0,  # overallConfidence
            "1.0",
            datetime.now(timezone.utc).isoformat(),
            "ingest_script",
            "published",
        ),
    )
    conn.commit()
    conn.close()

    logger.info("report_saved_to_db", reportId=reportId, title=title)
    return reportId


# =============================================================================
# 报告生成与推送
# =============================================================================
def generateDailyReport(fetchResults: List[Dict[str, Any]]) -> str:
    """生成每日信源拉取报告（Markdown 格式）。

    Args:
        fetchResults: 所有信源的拉取结果

    Returns:
        str: Markdown 报告
    """
    totalSources = len(fetchResults)
    totalItems = sum(r["itemCount"] for r in fetchResults)
    totalNew = sum(r["newCount"] for r in fetchResults)
    totalErrors = sum(len(r["errors"]) for r in fetchResults)
    successSources = sum(1 for r in fetchResults if not r["errors"])

    # 按 Tier 分组
    byTier: Dict[int, List[Dict]] = {}
    for r in fetchResults:
        tier = r.get("tier", 0)
        byTier.setdefault(tier, []).append(r)

    md = f"""# AI 算力产业信源日报

**日期**: {datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")}

## 总览

| 指标 | 数值 |
|------|------|
| 拉取信源数 | {totalSources} |
| 成功信源数 | {successSources} |
| 失败信源数 | {totalSources - successSources} |
| 抓取内容总数 | {totalItems} |
| 新增内容数 | {totalNew} |
| 错误数 | {totalErrors} |

## 各信源详情

"""

    for tier in sorted(byTier.keys()):
        md += f"### Tier {tier} 信源\n\n"
        md += "| 信源 | 类型 | 抓取数 | 新增数 | 耗时(ms) | 状态 |\n"
        md += "|------|------|--------|--------|----------|------|\n"

        for r in byTier[tier]:
            status = "✅ 成功" if not r["errors"] else f"❌ {len(r['errors'])} 错误"
            md += f"| {r['sourceName']} | {r['sourceType']} | {r['itemCount']} | {r['newCount']} | {r['durationMs']} | {status} |\n"

        md += "\n"

    # 错误详情
    if totalErrors > 0:
        md += "## 错误详情\n\n"
        for r in fetchResults:
            if r["errors"]:
                md += f"### {r['sourceName']}\n\n"
                for err in r["errors"][:3]:  # 每个信源最多显示 3 条错误
                    md += f"- {err}\n"
                md += "\n"

    md += """---

> 本报告由 Loop Engineering 产业认知闭环系统自动生成。
> 访问 Dashboard 查看更多详情: https://chargeye133.duckdns.org/signal/
"""

    return md


def generatePushSummary(fetchResults: List[Dict[str, Any]]) -> str:
    """生成 ServerFan 推送摘要（纯文本，简洁）。

    ServerFan 的 /message/info 接口在微信通知中显示有限，
    因此生成简洁的纯文本摘要，避免 Markdown 标记。

    Args:
        fetchResults: 所有信源的拉取结果

    Returns:
        str: 纯文本摘要
    """
    totalSources = len(fetchResults)
    totalItems = sum(r["itemCount"] for r in fetchResults)
    totalNew = sum(r["newCount"] for r in fetchResults)
    successSources = sum(1 for r in fetchResults if not r["errors"])
    failedSources = [r for r in fetchResults if r["errors"]]

    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")

    lines = []
    lines.append(f"AI算力产业信源日报 {now}")
    lines.append("")
    lines.append(f"拉取 {totalSources} 个信源，成功 {successSources} 个")
    lines.append(f"抓取 {totalItems} 条内容，新增 {totalNew} 条")
    lines.append("")

    # 成功信源列表
    successList = [r for r in fetchResults if not r["errors"]]
    if successList:
        lines.append("【成功信源】")
        for r in successList[:8]:
            lines.append(f"  {r['sourceName']}: {r['itemCount']}条/{r['newCount']}新")
        lines.append("")

    # 失败信源列表
    if failedSources:
        lines.append(f"【失败信源 {len(failedSources)} 个】")
        for r in failedSources[:5]:
            errShort = r["errors"][0][:50] if r["errors"] else ""
            lines.append(f"  {r['sourceName']}: {errShort}")
        lines.append("")

    lines.append("完整报告: https://chargeye133.duckdns.org/signal/")

    return "\n".join(lines)


async def pushReportViaServerFan(
    pushSummary: str,
    title: str = "AI算力产业信源日报",
    fetchResults: List[Dict[str, Any]] = None,
) -> bool:
    """通过 ServerFan 推送报告摘要到微信。

    ServerFan 的 /message/info 接口在微信通知中显示有限，
    因此推送纯文本摘要而非完整 Markdown。

    Args:
        pushSummary: 纯文本摘要（由 generatePushSummary 生成）
        title: 消息标题
        fetchResults: 拉取结果（用于计算评分）

    Returns:
        bool: 推送是否成功
    """
    token = os.environ.get("SERVERFAN_TOKEN", "")
    if not token:
        logger.error("serverfan_token_not_set")
        return False

    from report_engine.channels.serverfan_adapter import sendServerFanMessage

    result = await sendServerFanMessage(
        token=token,
        message=pushSummary,
        source=title,
        color="#3693ff",
    )

    if result.success:
        logger.info("serverfan_push_ok", title=title, contentLen=len(pushSummary))
    else:
        logger.error("serverfan_push_failed", error=result.errorMessage)

    return result.success


# =============================================================================
# 主函数
# =============================================================================
async def runIngest(tier: Optional[int] = None, allSources: bool = False, push: bool = False) -> None:
    """执行信源拉取。

    Args:
        tier: 按 Tier 拉取
        allSources: 拉取所有信源
        push: 是否推送报告
    """
    sources = getSources(tier=tier, allSources=allSources)

    if not sources:
        print("未找到信源配置")
        return

    print(f"开始拉取 {len(sources)} 个信源...")
    print(f"{'='*60}")

    # 为每个信源添加 tier 信息
    for s in sources:
        s["tier"] = s.get("tier", 0)

    # 并发拉取（最多 5 个并发）
    semaphore = asyncio.Semaphore(5)

    async def fetchWithSemaphore(source):
        async with semaphore:
            return await fetchSource(source)

    tasks = [fetchWithSemaphore(s) for s in sources]
    results = await asyncio.gather(*tasks)

    # 补充 tier 信息到结果
    for i, result in enumerate(results):
        result["tier"] = sources[i].get("tier", 0)

    print(f"\n{'='*60}")
    print("拉取完成！")
    print(f"总信源数: {len(results)}")
    print(f"总抓取数: {sum(r['itemCount'] for r in results)}")
    print(f"总新增数: {sum(r['newCount'] for r in results)}")
    print(f"失败信源: {sum(1 for r in results if r['errors'])}")

    # 生成报告
    reportMd = generateDailyReport(results)
    pushSummary = generatePushSummary(results)

    # 保存报告到文件
    reportDir = os.path.join(projectRoot, "reports")
    os.makedirs(reportDir, exist_ok=True)
    reportFile = os.path.join(reportDir, f"ingest_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M')}.md")
    with open(reportFile, "w", encoding="utf-8") as f:
        f.write(reportMd)
    print(f"\n报告已保存: {reportFile}")

    # 写入 SQLite reports 表（Dashboard 可见）
    try:
        successCount = sum(1 for r in results if not r["errors"])
        totalCount = len(results)
        reportId = saveReportToDb(
            reportMd=reportMd,
            reportType="ingest_report",
            title=f"信源拉取报告 {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')}",
            overallScore=float(successCount) / float(totalCount) if totalCount > 0 else 0.0,
        )
        print(f"报告已写入数据库: {reportId}")
    except Exception as e:
        print(f"写入数据库失败: {e}")

    # 推送报告摘要到微信
    if push:
        print("\n推送报告摘要到微信...")
        success = await pushReportViaServerFan(pushSummary, fetchResults=results)
        if success:
            print("✅ 推送成功！")
        else:
            print("❌ 推送失败！")


async def runDailyReport() -> None:
    """生成每日信源聚合报告（health check，不推送 IM）。

    注意：此报告是信源拉取统计，不是信息日报。
    作为 health check 写入数据库，在 Dashboard 信源拉取健康检查页面展示。
    不推送飞书/微信（信源聚合报告不属于信息侧报告）。
    """
    print("生成每日信源聚合报告（health check）...")

    # 获取所有信源的状态
    conn = getConn()
    cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

    cursor.execute("""
        SELECT
            s."sourceId", s."sourceName", s."sourceType", s.tier,
            s."lastFetchedAt",
            (SELECT COUNT(*) FROM raw_items ri WHERE ri."sourceId" = s."sourceId") as itemCount,
            (SELECT COUNT(*) FROM raw_items ri WHERE ri."sourceId" = s."sourceId"
             AND ri."fetchedAt" > NOW() - INTERVAL '24 hours') as newItemCount
        FROM sources s
        ORDER BY s.tier, s."sourceName"
    """)

    sources = [dict(row) for row in cursor.fetchall()]
    conn.close()

    # 构建报告数据
    fetchResults = []
    for s in sources:
        fetchResults.append({
            "sourceId": s["sourceId"],
            "sourceName": s["sourceName"],
            "sourceType": s["sourceType"],
            "tier": s["tier"],
            "itemCount": s["itemcount"],
            "newCount": s["newitemcount"],
            "errors": [],
            "durationMs": 0,
        })

    reportMd = generateDailyReport(fetchResults)
    pushSummary = generatePushSummary(fetchResults)

    # 保存报告
    reportDir = os.path.join(projectRoot, "reports")
    os.makedirs(reportDir, exist_ok=True)
    reportFile = os.path.join(reportDir, f"daily_{datetime.now(timezone.utc).strftime('%Y%m%d')}.md")
    with open(reportFile, "w", encoding="utf-8") as f:
        f.write(reportMd)
    print(f"报告已保存: {reportFile}")

    # 写入 SQLite reports 表
    try:
        reportId = saveReportToDb(
            reportMd=reportMd,
            reportType="daily_brief",
            title=f"AI算力产业信源日报 {datetime.now(timezone.utc).strftime('%Y-%m-%d')}",
            overallScore=0.0,
        )
        print(f"报告已写入数据库: {reportId}")
    except Exception as e:
        print(f"写入数据库失败: {e}")

    # 信源聚合日报不推送 IM（属于 health check，非信息侧报告）
    print("\n信源聚合日报属于 health check，不推送飞书/微信")


async def pushReportViaFeishu(reportMd: str, title: str = "AI算力产业日报") -> bool:
    """通过飞书推送完整日报（与 openclaw 飞书配置集成）。

    Args:
        reportMd: Markdown 格式报告
        title: 消息标题

    Returns:
        bool: 推送是否成功
    """
    try:
        from report_engine.channels.feishu_adapter import FeishuAdapter
    except ImportError as e:
        logger.error("feishu_adapter_import_failed", error=str(e))
        print(f"❌ 飞书适配器导入失败: {e}")
        return False

    report = {
        "reportId": f"daily_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}",
        "reportType": "daily_brief",
        "title": title,
        "markdown": reportMd,
    }

    adapter = FeishuAdapter()
    result = await adapter.deliver(report, {}, {})

    if result.success:
        logger.info("feishu_daily_push_ok", title=title, messageId=result.messageId)
    else:
        logger.error("feishu_daily_push_failed", error=result.errorMessage)

    return result.success


def main():
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="信源拉取脚本")
    parser.add_argument("--tier", type=int, choices=[1, 2, 3], help="按 Tier 拉取")
    parser.add_argument("--all", action="store_true", help="拉取所有信源")
    parser.add_argument("--push", action="store_true", help="推送报告到微信")
    parser.add_argument("--daily-report", action="store_true", help="仅生成每日报告并推送")

    args = parser.parse_args()

    if args.daily_report:
        asyncio.run(runDailyReport())
    else:
        asyncio.run(runIngest(tier=args.tier, allSources=args.all, push=args.push))


if __name__ == "__main__":
    main()
