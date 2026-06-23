#!/usr/bin/env python3
"""检查信源拉取结果，统计每个信源的拉取数量。"""
import os
import psycopg2

try:
    from dotenv import load_dotenv
    envPath = os.path.expanduser("~/.openclaw/.env")
    if os.path.exists(envPath):
        load_dotenv(envPath)
except ImportError:
    pass

conn = psycopg2.connect(
    host=os.environ.get("POSTGRES_HOST", "localhost"),
    port=int(os.environ.get("POSTGRES_PORT", "5432")),
    user=os.environ.get("POSTGRES_USER", "loop"),
    password=os.environ.get("POSTGRES_PASSWORD", "change_me_in_production"),
    dbname=os.environ.get("POSTGRES_DB", "loopengneering"),
)
cur = conn.cursor()

# 按信源统计最近 1 小时的拉取数量
cur.execute("""
    SELECT s."sourceId", s."sourceName", s.tier,
           COUNT(ri."rawItemId") as totalItems,
           COUNT(ri."rawItemId") FILTER (WHERE ri."fetchedAt" > NOW() - INTERVAL '1 hour') as recentItems
    FROM sources s
    LEFT JOIN raw_items ri ON s."sourceId" = ri."sourceId"
    WHERE s.active = true
    GROUP BY s."sourceId", s."sourceName", s.tier
    ORDER BY s.tier, totalItems DESC
""")

print("=== Source fetch results ===")
print(f"{'Tier':<6} {'SourceID':<30} {'SourceName':<35} {'Total':<8} {'Recent1h':<10}")
print("-" * 95)

zeroFetchSources = []
for sourceId, name, tier, total, recent in cur.fetchall():
    nameDisplay = (name or '')[:33]
    print(f"{tier:<6} {sourceId:<30} {nameDisplay:<35} {total:<8} {recent:<10}")
    if total == 0:
        zeroFetchSources.append((sourceId, name, tier))

print(f"\n=== Sources with 0 items: {len(zeroFetchSources)} ===")
for sourceId, name, tier in zeroFetchSources:
    print(f"  [T{tier}] {sourceId} - {name}")

cur.close()
conn.close()
