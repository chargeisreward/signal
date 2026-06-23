#!/usr/bin/env python3
"""测试修复后的推送函数 — 从数据库读取已生成的报告并推送。

用法:
    python3 -m scripts.test_push --type weekly
    python3 -m scripts.test_push --type biweekly
    python3 -m scripts.test_push --type monthly
"""
import argparse
import asyncio
import os
import sqlite3
import sys
from datetime import datetime, timezone

projectRoot = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, projectRoot)

try:
    from dotenv import load_dotenv
    envPath = os.path.expanduser("~/.openclaw/.env")
    if os.path.exists(envPath):
        load_dotenv(envPath)
except ImportError:
    pass

SQLITE_DB_PATH = os.environ.get(
    "FEEDBACK_DB_PATH",
    os.path.join(projectRoot, "report_engine/data/reports.db"),
)

REPORT_CONFIG = {
    "weekly": {"reportType": "weekly_report", "displayName": "周报"},
    "biweekly": {"reportType": "biweekly_report", "displayName": "双周报"},
    "monthly": {"reportType": "monthly_report", "displayName": "月报"},
}


def fetchLatestReport(reportType: str) -> dict:
    """从数据库读取最新的一份指定类型报告。"""
    conn = sqlite3.connect(SQLITE_DB_PATH)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute(
        "SELECT reportId, reportType, title, markdown, generatedAt FROM reports WHERE reportType = ? ORDER BY generatedAt DESC LIMIT 1",
        (reportType,),
    )
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


async def testPush(reportType: str) -> None:
    """测试推送指定类型的最新报告。"""
    config = REPORT_CONFIG[reportType]
    dbReportType = config["reportType"]
    displayName = config["displayName"]

    print(f"=== 测试{displayName}推送 ===")

    report = fetchLatestReport(dbReportType)
    if not report:
        print(f"错误：数据库中未找到 {dbReportType} 类型的报告")
        return

    print(f"报告ID: {report['reportId']}")
    print(f"标题: {report['title']}")
    print(f"生成时间: {report['generatedAt']}")
    print(f"内容长度: {len(report['markdown'])} 字符")
    print()

    # 导入修复后的推送函数
    from scripts.generate_periodic_report import pushViaServerFan, pushViaFeishu, generatePushSummary

    # 测试 ServerFan 推送
    print("1. 测试 ServerFan 推送...")
    summary = generatePushSummary(reportType, report["markdown"], 1)
    print(f"   摘要长度: {len(summary)} 字符")
    successSf = await pushViaServerFan(summary, title=f"AI算力产业{displayName}")
    print(f"   ServerFan 推送结果: {'成功' if successSf else '失败'}")
    print()

    # 测试飞书推送
    print("2. 测试飞书推送...")
    successFs = await pushViaFeishu(
        report["markdown"],
        title=f"AI算力产业{displayName} {datetime.now(timezone.utc).strftime('%Y-%m-%d')}",
        reportType=dbReportType,
    )
    print(f"   飞书推送结果: {'成功' if successFs else '失败'}")

    print()
    print(f"=== {displayName}推送测试完成 ===")


def main():
    parser = argparse.ArgumentParser(description="测试周期报告推送")
    parser.add_argument(
        "--type",
        required=True,
        choices=["weekly", "biweekly", "monthly"],
        help="报告类型",
    )
    args = parser.parse_args()
    asyncio.run(testPush(args.type))


if __name__ == "__main__":
    main()
