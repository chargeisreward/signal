"""
Dashboard 云端数据库初始化脚本。

安全初始化：
1. 创建反馈表（幂等）
2. 检查现有数据量
3. 仅在数据不足时插入测试数据（不删除现有数据）
"""

import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone

# 添加项目根目录到 sys.path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from feedback.db import initFeedbackDb, DEFAULT_FEEDBACK_DB_PATH


def ensureFeedbackTables(dbPath: str) -> None:
    """确保反馈表已创建（幂等）。"""
    initFeedbackDb(dbPath)
    print(f"反馈表已初始化: {dbPath}")


def checkDataCount(dbPath: str) -> dict:
    """检查各表的数据量。"""
    conn = sqlite3.connect(dbPath)
    counts = {}
    for table in ["reports", "predictions", "feedback_records", "reasoning_error_patterns"]:
        try:
            count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            counts[table] = count
        except sqlite3.OperationalError:
            counts[table] = -1  # 表不存在
    conn.close()
    return counts


def insertTestData(dbPath: str) -> None:
    """插入测试数据（不删除现有数据）。"""
    conn = sqlite3.connect(dbPath)
    conn.execute("PRAGMA foreign_keys = OFF")

    now = datetime.now(timezone.utc)

    # 检查现有最大 ID
    try:
        maxReport = conn.execute("SELECT MAX(rowid) FROM reports").fetchone()[0] or 0
    except sqlite3.OperationalError:
        maxReport = 0
    try:
        maxPred = conn.execute("SELECT MAX(rowid) FROM predictions").fetchone()[0] or 0
    except sqlite3.OperationalError:
        maxPred = 0

    # 插入报告（从 maxReport+1 开始）
    reportTypes = ["daily_brief", "weekly_report", "event_analysis",
                   "industry_brief", "company_analysis"]
    for i in range(maxReport + 1, maxReport + 16):
        reportType = reportTypes[i % len(reportTypes)]
        conn.execute(
            """
            INSERT OR IGNORE INTO reports
                (reportId, reportType, title, markdown, overallScore,
                 overallConfidence, generatedAt, deltas)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"rpt_demo_{i:03d}",
                reportType,
                f"AI 算力产业动态分析 #{i}",
                f"# AI 算力产业动态分析 #{i}\n\n## 概述\n\n本报告由 Loop Engineering 产业认知闭环系统生成。\n\n## 关键发现\n\n- GPU 供应紧张持续\n- HBM 需求增长\n- 国产替代加速\n\n## 结论\n\nAI 算力供需失衡短期内难以缓解。",
                0.75 + (i % 5) * 0.04,
                0.70 + (i % 5) * 0.05,
                (now - timedelta(days=i)).isoformat(),
                '[{"metric":"gpu_supply","delta":-0.05},{"metric":"hbm_demand","delta":0.08}]',
            ),
        )

    # 插入预测
    predTypes = ["supply_demand", "company", "tech_roadmap", "impact"]
    predStatuses = ["verified", "falsified", "pending", "expired"]
    directions = ["up", "down", "flat", "shortage", "oversupply"]
    for i in range(1, 31):
        status = predStatuses[i % len(predStatuses)]
        predType = predTypes[i % len(predTypes)]
        accuracyScore = None
        if status == "verified":
            accuracyScore = 0.75 + (i % 5) * 0.04
        elif status == "falsified":
            accuracyScore = 0.30 + (i % 4) * 0.05

        conn.execute(
            """
            INSERT OR IGNORE INTO predictions
                (predictionId, reportId, type, prediction, direction,
                 predictedTiming, confidence, verificationMethod, status,
                 actualOutcome, accuracyScore, verifiedAt, expiresAt, createdAt,
                 sourceId, pathId)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"pred_demo_{i:03d}",
                f"rpt_demo_{(i % 15) + 1:03d}",
                predType,
                f"预测 #{i}：预计下季度 AI 算力供需差扩大至 {(i % 10) * 5}%",
                directions[i % len(directions)],
                f"2026 Q{(i % 4) + 1}",
                0.65 + (i % 5) * 0.06,
                "财报数据" if status in ("verified", "falsified") else None,
                status,
                f"实际结果 #{i}" if status in ("verified", "falsified") else None,
                accuracyScore,
                (now - timedelta(days=i - 5)).isoformat() if status in ("verified", "falsified") else None,
                (now + timedelta(days=30 + i)).isoformat(),
                (now - timedelta(days=i)).isoformat(),
                f"src_{(i % 5) + 1:03d}",
                f"path_{(i % 8) + 1:03d}" if i % 3 == 0 else None,
            ),
        )

    # 插入反馈记录
    fbTypes = ["source", "reasoning", "graph", "prompt"]
    fbSystems = ["s3", "layer3", "kg"]
    fbStatuses = ["applied", "rolled_back", "pending", "archived"]
    fbActions = ["weight_adjust", "prompt_iterate", "edge_calibrate"]
    for i in range(1, 21):
        conn.execute(
            """
            INSERT OR IGNORE INTO feedback_records
                (feedbackId, predictionId, feedbackType, targetSystem, targetId,
                 action, beforeValue, afterValue, reason, accuracyScore,
                 appliedAt, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"fb_demo_{i:03d}",
                f"pred_demo_{i:03d}",
                fbTypes[i % len(fbTypes)],
                fbSystems[i % len(fbSystems)],
                f"target_{i:03d}",
                fbActions[i % len(fbActions)],
                0.65 + (i % 5) * 0.04,
                0.70 + (i % 5) * 0.04,
                f"准确率{'偏高' if i % 2 == 0 else '偏低'}，调整权重以校准",
                0.75 + (i % 5) * 0.04,
                (now - timedelta(days=i)).isoformat(),
                fbStatuses[i % len(fbStatuses)],
            ),
        )

    # 插入错误模式
    errorTypes = ["direction", "magnitude_over", "magnitude_under",
                  "timing_early", "timing_late"]
    for i in range(1, 11):
        conn.execute(
            """
            INSERT INTO reasoning_error_patterns
                (periodStart, periodEnd, errorType, count, commonFactor,
                 examples, recommendations, createdAt)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                (now - timedelta(days=i * 7)).isoformat(),
                (now - timedelta(days=(i - 1) * 7)).isoformat(),
                errorTypes[i % len(errorTypes)],
                3 + i * 2,
                f"共同因子 #{i}：数据源延迟或信号衰减",
                '["示例预测 A","示例预测 B"]',
                '["增加数据源","调整衰减系数"]',
                now.isoformat(),
            ),
        )

    conn.commit()
    conn.close()
    print("测试数据已插入")


def main() -> None:
    """主函数：初始化数据库并插入测试数据。"""
    dbPath = DEFAULT_FEEDBACK_DB_PATH
    print(f"数据库路径: {dbPath}")

    # 1. 确保反馈表已创建
    ensureFeedbackTables(dbPath)

    # 2. 检查现有数据量
    counts = checkDataCount(dbPath)
    print(f"当前数据量: {counts}")

    # 3. 如果数据不足，插入测试数据
    if counts.get("predictions", 0) < 10 or counts.get("feedback_records", 0) < 5:
        print("数据不足，插入测试数据...")
        insertTestData(dbPath)
        counts = checkDataCount(dbPath)
        print(f"插入后数据量: {counts}")
    else:
        print("数据充足，跳过测试数据插入")

    print("初始化完成！可以启动 dashboard 服务了。")


if __name__ == "__main__":
    main()
