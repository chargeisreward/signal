#!/usr/bin/env python3
"""添加 Token/模型调用类信源到 PostgreSQL。

这些信源提供模型层和应用层的高频边际数据：
  - Token 调用量、模型份额
  - 模型能力排名
  - 产品发布、API 生态

对应 next task.md 第 2.4 节"Token与模型调用信源"。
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

# Token/模型调用类 RSS 信源
newSources = [
    # Tier 2 — 模型层高频边际数据
    {
        "sourceId": "src_openrouter_blog",
        "sourceName": "OpenRouter Blog",
        "sourceType": "rss",
        "tier": 2,
        "authorityScore": 0.82,
        "reliabilityScore": 0.78,
        "config": {
            "adapter": "rss",
            "feedUrl": "https://openrouter.ai/blog/rss.xml",
            "maxItems": 30,
            "region": "GLOBAL",
            "tags": ["token", "modelShare", "inference", "API"],
        },
    },
    {
        "sourceId": "src_lmsys_blog",
        "sourceName": "LMSys Blog",
        "sourceType": "rss",
        "tier": 2,
        "authorityScore": 0.83,
        "reliabilityScore": 0.80,
        "config": {
            "adapter": "rss",
            "feedUrl": "https://lmsys.org/blog/index.xml",
            "maxItems": 30,
            "region": "GLOBAL",
            "tags": ["modelRanking", "arena", "benchmark", "capability"],
        },
    },
    {
        "sourceId": "src_openai_blog",
        "sourceName": "OpenAI Blog",
        "sourceType": "rss",
        "tier": 2,
        "authorityScore": 0.88,
        "reliabilityScore": 0.84,
        "config": {
            "adapter": "rss",
            "feedUrl": "https://openai.com/blog/rss.xml",
            "maxItems": 30,
            "region": "US",
            "tags": ["GPT", "API", "product", "research"],
        },
    },
    {
        "sourceId": "src_anthropic_news",
        "sourceName": "Anthropic News",
        "sourceType": "rss",
        "tier": 2,
        "authorityScore": 0.87,
        "reliabilityScore": 0.83,
        "config": {
            "adapter": "rss",
            "feedUrl": "https://www.anthropic.com/news/rss",
            "maxItems": 30,
            "region": "US",
            "tags": ["Claude", "API", "safety", "product"],
        },
    },
    {
        "sourceId": "src_google_ai_blog",
        "sourceName": "Google AI Blog",
        "sourceType": "rss",
        "tier": 2,
        "authorityScore": 0.88,
        "reliabilityScore": 0.84,
        "config": {
            "adapter": "rss",
            "feedUrl": "https://blog.google/technology/ai/rss/",
            "maxItems": 30,
            "region": "US",
            "tags": ["Gemini", "TPU", "DeepMind", "research"],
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
