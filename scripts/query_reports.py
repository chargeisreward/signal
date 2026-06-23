"""查询 SQLite reports 表中的报告列表。"""
import sqlite3
import os
import sys

dbPath = "/home/ubuntu/loopeng/report_engine/data/reports.db"

conn = sqlite3.connect(dbPath)
cursor = conn.cursor()

cursor.execute(
    """SELECT reportId, reportType, title, length(markdown), status, generatedAt
       FROM reports ORDER BY generatedAt DESC LIMIT 10"""
)

rows = cursor.fetchall()
print(f"最近 {len(rows)} 条报告:")
print("=" * 100)
for row in rows:
    reportId, reportType, title, mdLen, status, genAt = row
    print(f"ID: {reportId}")
    print(f"  类型: {reportType} | 标题: {title} | 长度: {mdLen} | 状态: {status}")
    print(f"  生成时间: {genAt}")
    print("-" * 100)

conn.close()
