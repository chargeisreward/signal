#!/usr/bin/env python3
"""添加官方政策类信源到 PostgreSQL。

这些信源用于验证国内算力与产业政策边界：
  - 工信部：算力基础设施目标
  - CNNIC：AI 普及率、互联网发展
  - 海关总署：AI 产业链进出口

对应 next task.md 第 2.2 节"官方与政策类信源"。
"""
import os
import sys
import psycopg2
import psycopg2.extras
from datetime import datetime, timezone

# 加载 .env 文件中的环境变量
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

# 官方政策类 RSS 信源
newSources = [
    # Tier 1 — 官方政策（一手信源）
    {
        "sourceId": "src_miit",
        "sourceName": "工信部新闻",
        "sourceType": "rss",
        "tier": 1,
        "authorityScore": 0.95,
        "reliabilityScore": 0.90,
        "config": {
            "adapter": "rss",
            "feedUrl": "https://www.miit.gov.cn/rss/jdxw.xml",
            "maxItems": 30,
            "region": "CN",
            "tags": ["政策", "算力基础设施", "产业规划", "补贴"],
        },
    },
    {
        "sourceId": "src_cnnic",
        "sourceName": "CNNIC 新闻",
        "sourceType": "rss",
        "tier": 1,
        "authorityScore": 0.90,
        "reliabilityScore": 0.85,
        "config": {
            "adapter": "rss",
            "feedUrl": "http://www.cnnic.cn/rss/01.xml",
            "maxItems": 30,
            "region": "CN",
            "tags": ["AI普及率", "互联网发展", "生成式AI"],
        },
    },
    {
        "sourceId": "src_customs",
        "sourceName": "海关总署新闻",
        "sourceType": "rss",
        "tier": 1,
        "authorityScore": 0.93,
        "reliabilityScore": 0.88,
        "config": {
            "adapter": "rss",
            "feedUrl": "http://www.customs.gov.cn/rss/customs/270/index.xml",
            "maxItems": 30,
            "region": "CN",
            "tags": ["进出口", "芯片贸易", "存储器", "设备"],
        },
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
            psycopg2.extras.Json(src["config"]),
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
