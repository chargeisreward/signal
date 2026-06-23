#!/usr/bin/env python3
"""更新产业新闻信源 URL，添加 Google News RSS 源。

Google News RSS 按关键词搜索，非常可靠，能获取最新产业新闻。
"""
import os
import psycopg2
import psycopg2.extras
from datetime import datetime, timezone

conn = psycopg2.connect(
    host="localhost", port=5432, user="loop",
    password=os.environ.get("POSTGRES_PASSWORD", "change_me_in_production"),
    dbname="loopengneering",
)
cur = conn.cursor()
now = datetime.now(timezone.utc)

# 1. 更新 Tom's Hardware URL
cur.execute(
    'UPDATE sources SET config = %s WHERE "sourceId" = %s',
    (psycopg2.extras.Json({"url": "https://www.tomshardware.com/feeds.xml", "category": "hardware"}), "src_toms_hardware"),
)
print(f"更新 Tom's Hardware URL")

# 2. 添加 Google News RSS 源（按关键词搜索）
googleNewsSources = [
    {"sourceId": "src_gnews_nvidia", "sourceName": "Google News — NVIDIA", "keywords": "NVIDIA GPU"},
    {"sourceId": "src_gnews_tsmc", "sourceName": "Google News — TSMC", "keywords": "TSMC semiconductor"},
    {"sourceId": "src_gnews_hbm", "sourceName": "Google News — HBM", "keywords": "HBM memory AI"},
    {"sourceId": "src_gnews_aichip", "sourceName": "Google News — AI Chip", "keywords": "AI chip semiconductor"},
    {"sourceId": "src_gnews_sk_hynix", "sourceName": "Google News — SK Hynix", "keywords": "SK Hynix memory"},
    {"sourceId": "src_gnews_amd", "sourceName": "Google News — AMD", "keywords": "AMD datacenter GPU"},
]

for src in googleNewsSources:
    cur.execute('SELECT "sourceId" FROM sources WHERE "sourceId" = %s', (src["sourceId"],))
    if cur.fetchone():
        print(f"  跳过（已存在）: {src['sourceName']}")
        continue

    url = f"https://news.google.com/rss/search?q={src['keywords'].replace(' ', '+')}&hl=en&gl=US&ceid=US:en"
    cur.execute(
        """
        INSERT INTO sources
            ("sourceId", "sourceName", "sourceType", tier,
             "authorityScore", "reliabilityScore", config,
             "createdAt", "updatedAt", active)
        VALUES (%s, %s, 'rss', 1, 0.80, 0.78, %s, %s, %s, true)
        """,
        (
            src["sourceId"], src["sourceName"],
            psycopg2.extras.Json({"url": url, "category": "google_news", "keywords": src["keywords"]}),
            now, now,
        ),
    )
    print(f"  添加: {src['sourceName']}")

conn.commit()

# 统计
cur.execute("SELECT count(*) FROM sources WHERE active = true")
total = cur.fetchone()[0]
print(f"\n总信源数: {total}")

cur.close()
conn.close()
