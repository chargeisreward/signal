#!/usr/bin/env python3
"""重置修复信源的 lastFetchedAt，让它们能重新拉取内容。

对于被 fix_failed_sources.py 修复过的信源（config 中有 originalFeedUrl 字段），
将 lastFetchedAt 设置为 7 天前，让增量过滤能通过。
"""
import os
import psycopg2
from datetime import datetime, timedelta, timezone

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

# 查找所有被修复过的信源（config 中有 originalFeedUrl 字段）
cur.execute("""
    SELECT "sourceId", "sourceName"
    FROM sources
    WHERE config ? 'originalFeedUrl'
    ORDER BY "sourceName"
""")

fixedSources = cur.fetchall()
print(f"找到 {len(fixedSources)} 个被修复的信源")

# 将 lastFetchedAt 设置为 7 天前
sevenDaysAgo = datetime.now(timezone.utc) - timedelta(days=7)
resetCount = 0

for sourceId, sourceName in fixedSources:
    cur.execute(
        'UPDATE sources SET "lastFetchedAt" = %s WHERE "sourceId" = %s',
        (sevenDaysAgo, sourceId)
    )
    resetCount += 1
    print(f"  重置: {sourceName} ({sourceId})")

conn.commit()
print(f"\n重置完成：{resetCount} 个信源的 lastFetchedAt 已设置为 7 天前")

cur.close()
conn.close()
