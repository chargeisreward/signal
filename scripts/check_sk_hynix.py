#!/usr/bin/env python3
"""检查 SK Hynix 信源内容。"""
import os
import psycopg2

conn = psycopg2.connect(
    host="localhost", port=5432, user="loop",
    password=os.environ.get("POSTGRES_PASSWORD", "change_me_in_production"),
    dbname="loopengneering",
)
cur = conn.cursor()

cur.execute("""
    SELECT "rawItemId", "sourceId", title, LEFT(content, 300), "fetchedAt"
    FROM raw_items
    WHERE "sourceId" = 'src_sk_hynix'
    ORDER BY "fetchedAt" DESC
""")

for row in cur.fetchall():
    print(f"\n--- {row[0]} ---")
    print(f"  title: {row[2]}")
    print(f"  content: {row[3][:200]}")
    print(f"  fetchedAt: {row[4]}")

# 统计各信源内容数
cur.execute("""
    SELECT s."sourceName", count(ri.*) as cnt
    FROM raw_items ri
    JOIN sources s ON ri."sourceId" = s."sourceId"
    GROUP BY s."sourceName"
    ORDER BY cnt DESC
""")
print("\n=== 各信源内容数 ===")
for row in cur.fetchall():
    print(f"  {row[0]}: {row[1]}条")

cur.close()
conn.close()
