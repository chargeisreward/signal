#!/usr/bin/env python3
"""查询报告类型分布和预测/反馈统计，用于了解实际数据情况。"""
import sqlite3
import os

dbPath = os.environ.get(
    "FEEDBACK_DB_PATH",
    os.environ.get(
        "REPORT_DB_PATH",
        os.path.join(os.path.dirname(__file__), "..", "report_engine", "data", "reports.db"),
    ),
)
print(f"数据库路径: {dbPath}")

conn = sqlite3.connect(dbPath)
conn.row_factory = sqlite3.Row

# 报告类型分布
print("\n=== 报告类型分布 ===")
cursor = conn.execute(
    'SELECT "reportType", COUNT(*) as cnt FROM reports GROUP BY "reportType" ORDER BY cnt DESC'
)
for row in cursor.fetchall():
    print(f"  {row['reportType']}: {row['cnt']}")

# 报告总数
cursor = conn.execute("SELECT COUNT(*) FROM reports")
totalReports = cursor.fetchone()[0]
print(f"\n报告总数: {totalReports}")

# 最近 10 条报告
print("\n=== 最近 10 条报告 ===")
cursor = conn.execute(
    'SELECT "reportId", "reportType", title, "generatedAt" FROM reports ORDER BY "generatedAt" DESC LIMIT 10'
)
for row in cursor.fetchall():
    print(f"  [{row['reportType']}] {row['title'][:50]}... ({row['generatedAt']})")

# 预测统计
print("\n=== 预测统计 ===")
cursor = conn.execute(
    "SELECT status, COUNT(*) as cnt FROM predictions GROUP BY status ORDER BY cnt DESC"
)
for row in cursor.fetchall():
    print(f"  {row['status']}: {row['cnt']}")

cursor = conn.execute("SELECT COUNT(*) FROM predictions")
totalPreds = cursor.fetchone()[0]
print(f"预测总数: {totalPreds}")

# 反馈统计
print("\n=== 反馈统计 ===")
cursor = conn.execute(
    "SELECT feedbackType, COUNT(*) as cnt FROM feedback_records GROUP BY feedbackType ORDER BY cnt DESC"
)
for row in cursor.fetchall():
    print(f"  {row['feedbackType']}: {row['cnt']}")

cursor = conn.execute("SELECT COUNT(*) FROM feedback_records")
totalFb = cursor.fetchone()[0]
print(f"反馈总数: {totalFb}")

# 错误模式统计
print("\n=== 错误模式统计 ===")
try:
    cursor = conn.execute("SELECT COUNT(*) FROM reasoning_error_patterns")
    totalErr = cursor.fetchone()[0]
    print(f"错误模式总数: {totalErr}")
except sqlite3.Error as e:
    print(f"查询错误模式失败: {e}")

# 信源准确率统计
print("\n=== 信源准确率统计 ===")
cursor = conn.execute(
    """
    SELECT sourceId, COUNT(*) as total,
           SUM(CASE WHEN status = 'verified' THEN 1 ELSE 0 END) as verified,
           SUM(CASE WHEN status = 'falsified' THEN 1 ELSE 0 END) as falsified
    FROM predictions
    WHERE sourceId IS NOT NULL AND sourceId != ''
      AND status IN ('verified', 'falsified')
    GROUP BY sourceId
    ORDER BY total DESC
    LIMIT 10
    """
)
for row in cursor.fetchall():
    print(f"  {row['sourceId']}: total={row['total']}, verified={row['verified']}, falsified={row['falsified']}")

conn.close()
