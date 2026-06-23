#!/usr/bin/env python3
"""查询 raw_items 表的最新记录。"""
import os
import psycopg2

conn = psycopg2.connect(
    host="localhost",
    port=5432,
    user="loop",
    password=os.environ.get("POSTGRES_PASSWORD", "change_me_in_production"),
    dbname="loopengneering",
)

cur = conn.cursor()

# 查询总数
cur.execute("SELECT count(*) FROM raw_items")
total = cur.fetchone()[0]
print(f"raw_items 总数: {total}")

# 查询最新 5 条
cur.execute("""
    SELECT "rawItemId", "sourceId", title, LEFT(content, 200), "fetchedAt"
    FROM raw_items
    ORDER BY "fetchedAt" DESC
    LIMIT 5
""")

for row in cur.fetchall():
    print(f"\n--- {row[0]} ---")
    print(f"  sourceId: {row[1]}")
    print(f"  title: {row[2]}")
    print(f"  content: {row[3][:150]}...")
    print(f"  fetchedAt: {row[4]}")

# 查询未处理的
cur.execute("SELECT count(*) FROM raw_items WHERE processed = false")
unprocessed = cur.fetchone()[0]
print(f"\n未处理记录: {unprocessed}")

cur.close()
conn.close()
