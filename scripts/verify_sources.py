#!/usr/bin/env python3
"""验证信源已添加到数据库。"""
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

# 总数统计
cur.execute("""
    SELECT tier, COUNT(*) as cnt
    FROM sources WHERE active = true
    GROUP BY tier ORDER BY tier
""")
print("=== Source stats by tier ===")
for tier, cnt in cur.fetchall():
    print(f"  Tier {tier}: {cnt}")

cur.execute("SELECT count(*) FROM sources WHERE active = true")
total = cur.fetchone()[0]
print(f"  Total active: {total}")

# 新增信源验证
newSourceIds = [
    'src_idc','src_gartner','src_caict','src_jll_research','src_deloitte_insights','src_goldman_insights',
    'src_amazon_ir','src_alphabet_ir','src_meta_ir','src_microsoft_ir','src_tencent_ir','src_alibaba_ir','src_baidu_ir',
    'src_openrouter_blog','src_lmsys_blog','src_openai_blog','src_anthropic_news','src_google_ai_blog',
    'src_miit','src_cnnic','src_customs'
]
placeholders = ','.join(['%s'] * len(newSourceIds))
cur.execute(f"""
    SELECT "sourceId", "sourceName", tier, config->>'feedUrl' as feedUrl
    FROM sources
    WHERE "sourceId" IN ({placeholders})
    ORDER BY tier, "sourceName"
""", newSourceIds)

print("\n=== New sources list ===")
found = 0
for sourceId, sourceName, tier, feedUrl in cur.fetchall():
    print(f"  [T{tier}] {sourceName} | {sourceId}")
    print(f"        feedUrl: {feedUrl}")
    found += 1

print(f"\nNew sources verified: {found}/21")

cur.close()
conn.close()
