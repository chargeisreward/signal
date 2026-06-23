#!/usr/bin/env python3
"""增量信源分析脚本 — 使用 agnisai API 对抓取内容进行信号抽取和产业分析。

完整闭环：
    1. 从 PostgreSQL raw_items 表读取未处理的内容
    2. 使用 agnisai API 进行信号抽取（提取产业信号）
    3. 使用 agnisai API 进行产业分析（生成分析报告）
    4. 将报告写入 SQLite reports 表（Dashboard 可见）
    5. 推送分析报告摘要到微信（ServerFan）

用法:
    python3 -m scripts.analyze_and_report [--push] [--limit N]

环境变量:
    AGNISAI_API_KEY — agnisai API 密钥
    POSTGRES_PASSWORD — PostgreSQL 密码
    SERVERFAN_TOKEN — ServerFan 推送 token
    FEEDBACK_DB_PATH — SQLite 数据库路径
"""
import argparse
import asyncio
import json
import os
import re
import sqlite3
import sys
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import httpx
import psycopg2
import structlog

# 项目根目录
projectRoot = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, projectRoot)

# 加载 .env 文件中的环境变量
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

# agnisai API 配置
AGNISAI_API_BASE = "https://apihub.agnes-ai.com/v1"
AGNISAI_MODEL = "agnes-2.0-flash"
AGNISAI_TIMEOUT = 60

# PostgreSQL 配置
PG_HOST = os.environ.get("POSTGRES_HOST", "localhost")
PG_PORT = int(os.environ.get("POSTGRES_PORT", "5432"))
PG_USER = os.environ.get("POSTGRES_USER", "loop")
PG_PASSWORD = os.environ.get("POSTGRES_PASSWORD", "change_me_in_production")
PG_DB = os.environ.get("POSTGRES_DB", "loopengneering")

# SQLite 配置
SQLITE_DB_PATH = os.environ.get(
    "FEEDBACK_DB_PATH",
    os.path.join(projectRoot, "report_engine/data/reports.db"),
)


# =============================================================================
# 数据库操作
# =============================================================================
def fetchUnprocessedItems(limit: int = 50) -> List[Dict[str, Any]]:
    """从 PostgreSQL 读取未处理的 raw_items。

    Args:
        limit: 最多读取条数

    Returns:
        List[Dict]: raw_items 列表
    """
    conn = psycopg2.connect(
        host=PG_HOST,
        port=PG_PORT,
        user=PG_USER,
        password=PG_PASSWORD,
        dbname=PG_DB,
    )
    cur = conn.cursor()

    cur.execute(
        """
        SELECT ri."rawItemId", ri."sourceId", s."sourceName", ri.title, ri.content, ri.url, ri."fetchedAt"
        FROM raw_items ri
        JOIN sources s ON ri."sourceId" = s."sourceId"
        WHERE ri.processed = false
        ORDER BY ri."fetchedAt" DESC
        LIMIT %s
        """,
        (limit,),
    )

    columns = [desc[0] for desc in cur.description]
    items = [dict(zip(columns, row)) for row in cur.fetchall()]

    cur.close()
    conn.close()

    logger.info("fetched_unprocessed_items", count=len(items))
    return items


def markItemsProcessed(itemIds: List[str]) -> None:
    """将 raw_items 标记为已处理。

    Args:
        itemIds: rawItemId 列表
    """
    if not itemIds:
        return

    conn = psycopg2.connect(
        host=PG_HOST,
        port=PG_PORT,
        user=PG_USER,
        password=PG_PASSWORD,
        dbname=PG_DB,
    )
    cur = conn.cursor()

    cur.execute(
        """
        UPDATE raw_items SET processed = true
        WHERE "rawItemId" = ANY(%s)
        """,
        (itemIds,),
    )
    conn.commit()
    cur.close()
    conn.close()

    logger.info("items_marked_processed", count=len(itemIds))


def saveReportToDb(reportMd: str, reportType: str, title: str, overallScore: float = 0.0) -> str:
    """将报告写入 SQLite reports 表。

    Args:
        reportMd: Markdown 格式报告
        reportType: 报告类型
        title: 报告标题
        overallScore: 综合评分

    Returns:
        str: 报告 ID
    """
    reportId = f"rpt_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:6]}"

    conn = sqlite3.connect(SQLITE_DB_PATH)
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
            "[]",
            overallScore,
            0.0,
            "1.0",
            datetime.now(timezone.utc).isoformat(),
            "analyze_script",
            "published",
        ),
    )
    conn.commit()
    conn.close()

    logger.info("report_saved_to_db", reportId=reportId, title=title)
    return reportId


# =============================================================================
# agnisai API 调用
# =============================================================================
async def callAgnisai(
    systemPrompt: str,
    userPrompt: str,
    apiKey: str,
    maxTokens: int = 4000,
) -> str:
    """调用 agnisai API（OpenAI 兼容格式）。

    Args:
        systemPrompt: 系统提示词
        userPrompt: 用户提示词
        apiKey: agnisai API Key
        maxTokens: 最大输出 token 数

    Returns:
        str: LLM 返回的文本
    """
    headers = {
        "Authorization": f"Bearer {apiKey}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": AGNISAI_MODEL,
        "messages": [
            {"role": "system", "content": systemPrompt},
            {"role": "user", "content": userPrompt},
        ],
        "max_tokens": maxTokens,
        "temperature": 0.3,
    }

    async with httpx.AsyncClient(timeout=AGNISAI_TIMEOUT) as client:
        response = await client.post(
            f"{AGNISAI_API_BASE}/chat/completions",
            json=payload,
            headers=headers,
        )
        response.raise_for_status()
        data = response.json()
        return data["choices"][0]["message"]["content"]


# =============================================================================
# 信号抽取
# =============================================================================
SIGNAL_EXTRACTION_PROMPT = """你是一位 AI 算力产业分析师。从给定的信源内容中抽取与 AI 算力产业相关的信号。

产业信号包括但不限于：
- 供需动态（GPU/HBM/晶圆代工产能、出货量、库存变化）
- 价格趋势（芯片价格、代工报价、毛利率）
- 技术路线（新工艺节点、新架构、新产品发布、技术演进方向）
- 资本开支（建厂、扩产、设备投资、融资）
- 公司动态（财报、高管变动、战略合作、并购）
- 市场趋势（市场份额、竞争格局、下游需求变化）
- 政策法规（出口管制、补贴、产业政策）

每个信号包含：
- itemIndex: 来源条目编号（对应输入中的 [1]/[2] 等编号，1-based）
- company: 相关公司（如 NVIDIA/TSMC/SK Hynix/AMD/Intel/Google/Meta/Microsoft 等，无则填 "N/A"）
- metric: 指标类别（供需/价格/技术路线/资本开支/公司动态/市场趋势/政策法规）
- direction: 方向（increase/decrease/stable/unknown）
- confidence: 置信度（0.0-1.0，基于内容与产业的相关度）
- summary: 一句话摘要（中文，30字以内）

即使是技术讨论，如果能反映产业趋势（如新架构对算力需求的影响、新工艺对产能的影响），也要抽取。

返回 JSON 数组，格式：
[
  {"itemIndex": 1, "company": "NVIDIA", "metric": "技术路线", "direction": "increase", "confidence": 0.7, "summary": "NVIDIA 发布新一代 GPU 架构"}
]

如果没有产业信号，返回空数组 []。只返回 JSON，不要其他文字。"""


def cleanHtml(html: str) -> str:
    """清理 HTML 标签，提取纯文本。

    Args:
        html: HTML 内容

    Returns:
        str: 纯文本
    """
    # 移除 HTML 标签
    text = re.sub(r"<[^>]+>", " ", html)
    # 移除多余空白
    text = re.sub(r"\s+", " ", text).strip()
    return text


async def extractSignals(
    items: List[Dict[str, Any]],
    apiKey: str,
) -> List[Dict[str, Any]]:
    """从 raw_items 中抽取产业信号。

    Args:
        items: raw_items 列表
        apiKey: agnisai API Key

    Returns:
        List[Dict]: 信号列表
    """
    allSignals: List[Dict[str, Any]] = []

    # 批量处理（每批 5 条，避免 token 过多）
    batchSize = 5
    for i in range(0, len(items), batchSize):
        batch = items[i : i + batchSize]

        # 构造用户提示
        parts = []
        for j, item in enumerate(batch):
            title = item.get("title", "") or ""
            content = cleanHtml(item.get("content", "") or "")[:500]
            sourceName = item.get("sourceName", "")
            parts.append(f"[{j+1}] 来源: {sourceName}\n标题: {title}\n内容: {content}")

        userPrompt = f"请从以下 {len(batch)} 条信源内容中抽取产业信号：\n\n" + "\n\n".join(parts)

        try:
            result = await callAgnisai(
                systemPrompt=SIGNAL_EXTRACTION_PROMPT,
                userPrompt=userPrompt,
                apiKey=apiKey,
                maxTokens=2000,
            )

            # 解析 JSON
            # 移除可能的 markdown 代码块标记
            result = result.strip()
            if result.startswith("```"):
                result = re.sub(r"^```(?:json)?\s*", "", result)
                result = re.sub(r"\s*```$", "", result)

            signals = json.loads(result)
            if isinstance(signals, list):
                # 通过 itemIndex 将信号关联到对应的 raw_item
                for sig in signals:
                    itemIndex = sig.pop("itemIndex", 1) - 1  # 转为 0-based
                    if 0 <= itemIndex < len(batch):
                        item = batch[itemIndex]
                        sig["sourceName"] = item.get("sourceName", "")
                        sig["sourceId"] = item.get("sourceId", "")
                        sig["rawItemId"] = item.get("rawItemId", "")
                        sig["fetchedAt"] = item.get("fetchedAt")
                    else:
                        sig["sourceName"] = batch[0].get("sourceName", "")
                        sig["sourceId"] = batch[0].get("sourceId", "")
                        sig["rawItemId"] = batch[0].get("rawItemId", "")
                        sig["fetchedAt"] = batch[0].get("fetchedAt")
                allSignals.extend(signals)

            logger.info("batch_extracted", batch=i // batchSize + 1, signals=len(signals) if isinstance(signals, list) else 0)

        except Exception as e:
            logger.error("batch_extract_failed", batch=i // batchSize + 1, error=str(e))

        # 避免 API 速率限制
        await asyncio.sleep(1)

    logger.info("total_signals_extracted", count=len(allSignals))
    return allSignals


# 方向映射：analyze_and_report 的方向 → signals 表的方向
DIRECTION_MAP = {
    "increase": "expansion",
    "decrease": "contraction",
    "stable": "stable",
    "unknown": "uncertain",
}

# 指标到信号类型的映射
METRIC_TO_SIGNAL_TYPE = {
    "供需": "supply",
    "价格": "pricing",
    "技术路线": "tech",
    "资本开支": "demand",
    "公司动态": "supply",
    "市场趋势": "demand",
    "政策法规": "policy",
}


def saveSignalsToPostgres(signals: List[Dict[str, Any]]) -> int:
    """将抽取的信号写入 PostgreSQL signals 表。

    Args:
        signals: 信号列表（含 sourceId/rawItemId/company/metric/direction/confidence/fetchedAt）

    Returns:
        int: 成功写入的信号数
    """
    if not signals:
        return 0

    conn = psycopg2.connect(
        host=PG_HOST,
        port=PG_PORT,
        user=PG_USER,
        password=PG_PASSWORD,
        dbname=PG_DB,
    )
    cur = conn.cursor()

    savedCount = 0
    for sig in signals:
        sourceId = sig.get("sourceId", "")
        rawItemId = sig.get("rawItemId", "")
        if not sourceId:
            continue  # 无 sourceId 的信号无法写入

        # 去重检查：同一 rawItemId + metric 的信号不重复写入
        cur.execute(
            'SELECT COUNT(*) FROM signals WHERE "rawItemId" = %s AND metric = %s',
            (rawItemId, sig.get("metric", "")),
        )
        if cur.fetchone()[0] > 0:
            continue

        # 生成 signalId
        signalId = f"sig_{uuid.uuid4().hex[:16]}"

        # 映射方向
        direction = DIRECTION_MAP.get(sig.get("direction", "unknown"), "uncertain")

        # 推断 signalType
        metric = sig.get("metric", "")
        signalType = METRIC_TO_SIGNAL_TYPE.get(metric, "supply")

        # 时间戳：优先用 fetchedAt，否则用当前时间
        fetchedAt = sig.get("fetchedAt")
        if fetchedAt:
            timestamp = fetchedAt
        else:
            timestamp = datetime.now(timezone.utc)

        # metadata
        metadata = json.dumps({"summary": sig.get("summary", "")}, ensure_ascii=False)

        try:
            cur.execute(
                """
                INSERT INTO signals ("signalId", "rawItemId", "sourceId", company, metric,
                    direction, "signalType", confidence, "timestamp", metadata)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    signalId,
                    rawItemId if rawItemId else None,
                    sourceId,
                    sig.get("company") or None,
                    metric,
                    direction,
                    signalType,
                    float(sig.get("confidence", 0.5)),
                    timestamp,
                    metadata,
                ),
            )
            savedCount += 1
        except Exception as e:
            logger.error("signal_save_failed", error=str(e), metric=metric)

    conn.commit()
    cur.close()
    conn.close()

    logger.info("signals_saved_to_postgres", total=len(signals), saved=savedCount)
    return savedCount


# =============================================================================
# 产业分析报告生成
# =============================================================================
ANALYSIS_PROMPT = """你是一位资深 AI 算力产业分析师。基于抽取的产业信号，生成一份增量分析报告。

报告要求：
1. 聚焦增量变化（新出现的趋势、供需变化、技术路线演进）
2. 分析影响链条（从信号到产业影响的推理）
3. 关注关键公司动态（NVIDIA/TSMC/SK Hynix/AMD/Intel/Micron 等）
4. 给出短期展望（1-2 周）

报告格式（Markdown）：
## 增量信号概览
（本次分析覆盖的信号数量、来源分布）

## 关键变化
### 1. [变化主题]
- 信号：...
- 分析：...
- 影响：...

### 2. [变化主题]
...

## 供需动态
（GPU/HBM/晶圆代工等供需变化）

## 技术路线
（新技术/新工艺/新产品动态）

## 短期展望
（1-2 周内需关注的重点）

只基于给定的信号进行分析，不要编造信息。如果信号不足，如实说明。"""


async def generateAnalysisReport(
    signals: List[Dict[str, Any]],
    apiKey: str,
) -> str:
    """使用 agnisai API 生成产业分析报告。

    Args:
        signals: 抽取的信号列表
        apiKey: agnisai API Key

    Returns:
        str: Markdown 格式分析报告
    """
    if not signals:
        return "## 增量信号概览\n\n本次分析未抽取到有效的产业信号。\n\n可能原因：\n- 信源内容与 AI 算力产业关联度较低\n- 信源内容为纯学术讨论或非技术话题\n\n将在下次拉取后重新分析。"

    # 按公司/指标分组统计
    byCompany: Dict[str, int] = {}
    byMetric: Dict[str, int] = {}
    for sig in signals:
        company = sig.get("company", "N/A")
        metric = sig.get("metric", "未知")
        byCompany[company] = byCompany.get(company, 0) + 1
        byMetric[metric] = byMetric.get(metric, 0) + 1

    # 构造用户提示
    signalsJson = json.dumps(signals, ensure_ascii=False, indent=2)
    statsStr = f"信号总数: {len(signals)}\n公司分布: {byCompany}\n指标分布: {byMetric}"

    userPrompt = f"请基于以下产业信号生成增量分析报告：\n\n统计信息：\n{statsStr}\n\n信号详情：\n{signalsJson}"

    result = await callAgnisai(
        systemPrompt=ANALYSIS_PROMPT,
        userPrompt=userPrompt,
        apiKey=apiKey,
        maxTokens=4000,
    )

    return result


# =============================================================================
# ServerFan 推送
# =============================================================================
def generatePushSummary(signals: List[Dict[str, Any]], reportMd: str) -> str:
    """生成 ServerFan 推送摘要（纯文本）。

    Args:
        signals: 信号列表
        reportMd: 完整报告

    Returns:
        str: 纯文本摘要
    """
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")

    lines = []
    lines.append(f"AI算力产业增量分析 {now}")
    lines.append("")
    lines.append(f"本次抽取 {len(signals)} 条产业信号")
    lines.append("")

    # 按公司分组
    byCompany: Dict[str, List[Dict]] = {}
    for sig in signals:
        company = sig.get("company", "N/A")
        byCompany.setdefault(company, []).append(sig)

    if byCompany:
        lines.append("【关键信号】")
        for company, sigs in sorted(byCompany.items(), key=lambda x: -len(x[1]))[:5]:
            for sig in sigs[:2]:  # 每个公司最多 2 条
                summary = sig.get("summary", "")
                direction = sig.get("direction", "")
                dirEmoji = {"increase": "↑", "decrease": "↓", "stable": "→", "unknown": "?"}.get(direction, "?")
                lines.append(f"  {company} {dirEmoji} {summary}")
        lines.append("")

    # 提取报告中的关键变化标题
    import re
    headings = re.findall(r"###\s+\d+\.\s+(.+)", reportMd)
    if headings:
        lines.append("【关键变化】")
        for h in headings[:3]:
            lines.append(f"  • {h}")
        lines.append("")

    lines.append("完整报告: https://chargeye133.duckdns.org/signal/")

    return "\n".join(lines)


async def pushViaServerFan(summary: str, title: str = "AI算力产业增量分析") -> bool:
    """通过 ServerFan 推送到微信。

    Args:
        summary: 纯文本摘要
        title: 消息标题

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
        message=summary,
        source=title,
        color="#3693ff",
    )

    if result.success:
        logger.info("serverfan_push_ok", title=title, contentLen=len(summary))
    else:
        logger.error("serverfan_push_failed", error=result.errorMessage)

    return result.success


async def pushViaFeishu(reportMd: str, title: str = "AI算力产业增量分析") -> bool:
    """通过飞书推送富文本报告（与 openclaw 飞书配置集成）。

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
        return False

    report = {
        "reportId": f"push_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}",
        "reportType": "incremental_analysis",
        "title": title,
        "markdown": reportMd,
    }

    adapter = FeishuAdapter()
    result = await adapter.deliver(report, {}, {})

    if result.success:
        logger.info("feishu_push_ok", title=title, messageId=result.messageId)
    else:
        logger.error("feishu_push_failed", error=result.errorMessage)

    return result.success


# =============================================================================
# 主流程
# =============================================================================
async def runAnalysis(push: bool = False, limit: int = 50) -> None:
    """执行增量分析主流程。

    Args:
        push: 是否推送报告到微信
        limit: 最多处理的 raw_items 条数
    """
    apiKey = os.environ.get("AGNISAI_API_KEY", "")
    if not apiKey:
        # 从 OpenClaw .env 文件读取
        envPath = os.path.expanduser("~/.openclaw/.env")
        if os.path.exists(envPath):
            with open(envPath) as f:
                for line in f:
                    if line.startswith("AGNISAI_API_KEY="):
                        apiKey = line.split("=", 1)[1].strip()
                        break

    if not apiKey:
        print("错误：未找到 AGNISAI_API_KEY")
        return

    print(f"=== 增量信源分析 ===")
    print(f"时间: {datetime.now(timezone.utc).isoformat()}")
    print(f"agnisai API: {AGNISAI_API_BASE} / {AGNISAI_MODEL}")
    print()

    # 1. 读取未处理的 raw_items
    print("1. 读取未处理的信源内容...")
    items = fetchUnprocessedItems(limit=limit)
    print(f"   读取 {len(items)} 条未处理内容")

    if not items:
        print("   无未处理内容，跳过分析")
        return

    # 2. 信号抽取
    print("\n2. 信号抽取（调用 agnisai API）...")
    signals = await extractSignals(items, apiKey)
    print(f"   抽取到 {len(signals)} 条产业信号")

    # 2.5 将信号写入 PostgreSQL signals 表
    if signals:
        print("\n2.5 将信号写入 PostgreSQL signals 表...")
        try:
            savedCount = saveSignalsToPostgres(signals)
            print(f"   写入 {savedCount} 条信号到 signals 表")
        except Exception as e:
            print(f"   写入 signals 表失败: {e}")

    # 3. 产业分析
    print("\n3. 生成产业分析报告（调用 agnisai API）...")
    reportMd = await generateAnalysisReport(signals, apiKey)
    print(f"   报告生成完成，长度: {len(reportMd)} 字符")

    # 4. 保存报告到文件
    reportDir = os.path.join(projectRoot, "reports")
    os.makedirs(reportDir, exist_ok=True)
    reportFile = os.path.join(reportDir, f"analysis_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M')}.md")
    with open(reportFile, "w", encoding="utf-8") as f:
        f.write(reportMd)
    print(f"\n4. 报告已保存: {reportFile}")

    # 5. 写入 SQLite reports 表
    print("\n5. 写入数据库...")
    try:
        reportId = saveReportToDb(
            reportMd=reportMd,
            reportType="incremental_analysis",
            title=f"增量产业分析 {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')}",
            overallScore=len(signals) / 10.0,  # 信号数作为评分参考
        )
        print(f"   报告已写入数据库: {reportId}")
    except Exception as e:
        print(f"   写入数据库失败: {e}")

    # 6. 标记 raw_items 为已处理
    print("\n6. 标记信源内容为已处理...")
    itemIds = [item["rawItemId"] for item in items]
    markItemsProcessed(itemIds)
    print(f"   已标记 {len(itemIds)} 条内容")

    # 7. 推送到微信和飞书
    if push:
        print("\n7. 推送分析摘要到微信（ServerFan）...")
        summary = generatePushSummary(signals, reportMd)
        successSf = await pushViaServerFan(summary)
        if successSf:
            print("   ServerFan 推送成功！")
        else:
            print("   ServerFan 推送失败！")

        print("\n8. 推送分析报告到飞书...")
        successFs = await pushViaFeishu(
            reportMd,
            title=f"AI算力产业增量分析 {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')}",
        )
        if successFs:
            print("   飞书推送成功！")
        else:
            print("   飞书推送失败！")

    print("\n=== 分析完成 ===")
    print(f"信号数: {len(signals)}")
    print(f"报告文件: {reportFile}")
    print(f"Dashboard: https://chargeye133.duckdns.org/signal/")


def main() -> None:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="增量信源分析")
    parser.add_argument("--push", action="store_true", help="推送报告到微信")
    parser.add_argument("--limit", type=int, default=50, help="最多处理的 raw_items 条数")
    args = parser.parse_args()

    asyncio.run(runAnalysis(push=args.push, limit=args.limit))


if __name__ == "__main__":
    main()
