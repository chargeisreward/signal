"""检查云端数据库状态。"""
import sqlite3
import os

dbPath = "/home/ubuntu/loopeng/report_engine/data/reports.db"

if not os.path.exists(dbPath):
    print(f"数据库文件不存在: {dbPath}")
    exit(1)

conn = sqlite3.connect(dbPath)
tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
print(f"数据库表: {tables}")

for table in ["reports", "predictions", "feedback_records", "reasoning_error_patterns"]:
    if table in tables:
        count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        print(f"  {table}: {count} 条记录")
    else:
        print(f"  {table}: 表不存在")

conn.close()
