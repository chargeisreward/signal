"""
清理测试数据脚本。

删除所有通过 init_test_data.py 插入的测试数据（以 _demo_ 为标识）。
保留原有真实数据。

测试数据标识：
- reports: reportId LIKE 'rpt_demo_%'
- predictions: predictionId LIKE 'pred_demo_%'
- feedback_records: feedbackId LIKE 'fb_demo_%'
- reasoning_error_patterns: 表中所有数据（初始化前表不存在，均为测试数据）
"""

import os
import sqlite3
import sys

# 添加项目根目录到 sys.path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from feedback.db import DEFAULT_FEEDBACK_DB_PATH


def cleanTestData(dbPath: str) -> None:
    """删除所有测试数据。"""
    conn = sqlite3.connect(dbPath)

    # 删除前统计
    before = {}
    for table, idCol in [
        ("reports", "reportId"),
        ("predictions", "predictionId"),
        ("feedback_records", "feedbackId"),
    ]:
        total = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        demo = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {idCol} LIKE 'rpt_demo_%' OR {idCol} LIKE 'pred_demo_%' OR {idCol} LIKE 'fb_demo_%'").fetchone()[0]
        before[table] = {"total": total, "demo": demo}

    # 错误模式表：检查是否全部为测试数据
    errTotal = conn.execute("SELECT COUNT(*) FROM reasoning_error_patterns").fetchone()[0]
    before["reasoning_error_patterns"] = {"total": errTotal, "demo": errTotal}

    print("清理前数据量：")
    for table, counts in before.items():
        print(f"  {table}: 总计 {counts['total']}，测试数据 {counts['demo']}")

    # 执行删除
    print("\n开始删除测试数据...")

    # 删除测试报告
    deleted = conn.execute("DELETE FROM reports WHERE reportId LIKE 'rpt_demo_%'").rowcount
    print(f"  删除 reports: {deleted} 条")

    # 删除测试预测（先删除关联的反馈记录，避免外键约束）
    deleted = conn.execute("DELETE FROM feedback_records WHERE predictionId LIKE 'pred_demo_%'").rowcount
    print(f"  删除 feedback_records (关联 pred_demo): {deleted} 条")

    deleted = conn.execute("DELETE FROM feedback_records WHERE feedbackId LIKE 'fb_demo_%'").rowcount
    print(f"  删除 feedback_records (fb_demo): {deleted} 条")

    # 删除测试预测
    deleted = conn.execute("DELETE FROM predictions WHERE predictionId LIKE 'pred_demo_%'").rowcount
    print(f"  删除 predictions: {deleted} 条")

    # 删除错误模式（全部为测试数据）
    deleted = conn.execute("DELETE FROM reasoning_error_patterns").rowcount
    print(f"  删除 reasoning_error_patterns: {deleted} 条")

    conn.commit()

    # 删除后统计
    print("\n清理后数据量：")
    for table in ["reports", "predictions", "feedback_records", "reasoning_error_patterns"]:
        count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        print(f"  {table}: {count} 条")

    conn.close()
    print("\n测试数据清理完成！")


def main() -> None:
    """主函数：清理测试数据。"""
    dbPath = DEFAULT_FEEDBACK_DB_PATH
    print(f"数据库路径: {dbPath}")

    if not os.path.exists(dbPath):
        print(f"错误：数据库文件不存在: {dbPath}")
        sys.exit(1)

    cleanTestData(dbPath)


if __name__ == "__main__":
    main()
