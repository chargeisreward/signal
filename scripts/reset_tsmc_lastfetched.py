#!/usr/bin/env python3
"""重置 src_tsmc_monthly 的 lastFetchedAt 为 7 天前。

修复 src_tsmc_monthly 配置后，需要重置 lastFetchedAt 以确保下次拉取能获取到内容。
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

# 重置 src_tsmc_monthly 的 lastFetchedAt 为 7 天前
sevenDaysAgo = datetime.now(timezone.utc) - timedelta(days=7)
cur.execute(
    'UPDATE sources SET "lastFetchedAt" = %s WHERE "sourceId" = %s',
    (sevenDaysAgo, "src_tsmc_monthly"),
)
updated = cur.rowcount
conn.commit()

# 验证更新结果
cur.execute(
    'SELECT "sourceId", "sourceName", config->>\'feedUrl\' as feedUrl, "lastFetchedAt" FROM sources WHERE "sourceId" = %s',
    ("src_tsmc_monthly",),
)
row = cur.fetchone()
if row:
    print(f"信源: {row[1]}")
    print(f"feedUrl: {row[2]}")
    print(f"lastFetchedAt: {row[3]}")
    print(f"更新行数: {updated}")

cur.close()
conn.close()
