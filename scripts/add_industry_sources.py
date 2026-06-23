#!/usr/bin/env python3
"""添加产业新闻 RSS 信源到 PostgreSQL。

这些信源提供 AI 算力产业新闻（供需/价格/产能/技术路线），
而非技术讨论。
"""
import os
import psycopg2
import psycopg2.extras
import uuid
from datetime import datetime, timezone

conn = psycopg2.connect(
    host="localhost", port=5432, user="loop",
    password=os.environ.get("POSTGRES_PASSWORD", "change_me_in_production"),
    dbname="loopengneering",
)
cur = conn.cursor()

# 产业新闻 RSS 信源
newSources = [
    # Tier 1 — 权威产业媒体
    {
        "sourceId": "src_toms_hardware",
        "sourceName": "Tom's Hardware",
        "sourceType": "rss",
        "tier": 1,
        "authorityScore": 0.85,
        "reliabilityScore": 0.82,
        "config": {"url": "https://www.tomshardware.com/rss", "category": "hardware"},
    },
    {
        "sourceId": "src_anandtech",
        "sourceName": "AnandTech",
        "sourceType": "rss",
        "tier": 1,
        "authorityScore": 0.84,
        "reliabilityScore": 0.80,
        "config": {"url": "https://www.anandtech.com/rss/", "category": "hardware"},
    },
    {
        "sourceId": "src_servethehome",
        "sourceName": "ServeTheHome",
        "sourceType": "rss",
        "tier": 1,
        "authorityScore": 0.83,
        "reliabilityScore": 0.80,
        "config": {"url": "https://www.servethehome.com/feed/", "category": "server"},
    },
    {
        "sourceId": "src_eetimes",
        "sourceName": "EE Times",
        "sourceType": "rss",
        "tier": 1,
        "authorityScore": 0.86,
        "reliabilityScore": 0.83,
        "config": {"url": "https://www.eetimes.com/feed/", "category": "semiconductor"},
    },
    {
        "sourceId": "src_semiengineering",
        "sourceName": "Semiconductor Engineering",
        "sourceType": "rss",
        "tier": 1,
        "authorityScore": 0.85,
        "reliabilityScore": 0.82,
        "config": {"url": "https://semiengineering.com/feed/", "category": "semiconductor"},
    },
    # Tier 2 — 行业分析
    {
        "sourceId": "src_techpowerup",
        "sourceName": "TechPowerUp",
        "sourceType": "rss",
        "tier": 2,
        "authorityScore": 0.78,
        "reliabilityScore": 0.75,
        "config": {"url": "https://www.techpowerup.com/rss", "category": "hardware"},
    },
    {
        "sourceId": "src_notebookcheck",
        "sourceName": "NotebookCheck",
        "sourceType": "rss",
        "tier": 2,
        "authorityScore": 0.75,
        "reliabilityScore": 0.72,
        "config": {"url": "https://www.notebookcheck.net/News.152.0.html?&file=rss2", "category": "hardware"},
    },
]

now = datetime.now(timezone.utc)
inserted = 0
for src in newSources:
    # 检查是否已存在
    cur.execute('SELECT "sourceId" FROM sources WHERE "sourceId" = %s', (src["sourceId"],))
    if cur.fetchone():
        print(f"  跳过（已存在）: {src['sourceName']}")
        continue

    cur.execute(
        """
        INSERT INTO sources
            ("sourceId", "sourceName", "sourceType", tier,
             "authorityScore", "reliabilityScore", config,
             "createdAt", "updatedAt", active)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, true)
        """,
        (
            src["sourceId"], src["sourceName"], src["sourceType"], src["tier"],
            src["authorityScore"], src["reliabilityScore"],
            psycopg2.extras.Json(src["config"]),  # 使用 Json 包装 dict
            now, now,
        ),
    )
    inserted += 1
    print(f"  添加: {src['sourceName']} ({src['sourceType']})")

conn.commit()

# 统计
cur.execute("SELECT count(*) FROM sources WHERE active = true")
total = cur.fetchone()[0]
print(f"\n总信源数: {total}（新增 {inserted} 个）")

cur.close()
conn.close()
