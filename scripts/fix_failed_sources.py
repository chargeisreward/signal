#!/usr/bin/env python3
"""修复失败的 RSS 信源，改用 Google News RSS 作为替代。

对于 RSS feed URL 返回 403/404 或解析错误的信源，
更新 config.feedUrl 为 Google News RSS 搜索 URL。
"""
import os
import sys
import json
import psycopg2
import psycopg2.extras
from datetime import datetime, timezone
from urllib.parse import quote_plus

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

# 失败信源 → Google News RSS 关键词映射
# 对于每个失败的信源，定义 Google News 搜索关键词
fixMap = {
    # === 新增的公司 IR（403/404）===
    'src_amazon_ir': {
        'keywords': 'Amazon AWS capex datacenter',
        'region': 'en',
    },
    'src_alphabet_ir': {
        'keywords': 'Alphabet Google capex cloud AI',
        'region': 'en',
    },
    'src_meta_ir': {
        'keywords': 'Meta Platforms capex AI datacenter',
        'region': 'en',
    },
    'src_microsoft_ir': {
        'keywords': 'Microsoft Azure capex OpenAI cloud',
        'region': 'en',
    },
    'src_tencent_ir': {
        'keywords': '腾讯 资本开支 云计算 AI',
        'region': 'cn',
    },
    'src_alibaba_ir': {
        'keywords': '阿里巴巴 资本开支 阿里云 AI',
        'region': 'cn',
    },
    # src_baidu_ir 已成功，不需要修复

    # === 新增的第三方机构（403/404/解析错误）===
    'src_idc': {
        'keywords': 'IDC AI server AI chip market forecast',
        'region': 'en',
    },
    'src_gartner': {
        'keywords': 'Gartner AI spending forecast enterprise',
        'region': 'en',
    },
    'src_caict': {
        'keywords': '中国信通院 AI 产业规模 算力',
        'region': 'cn',
    },
    'src_jll_research': {
        'keywords': 'JLL datacenter capacity power AI',
        'region': 'en',
    },
    'src_deloitte_insights': {
        'keywords': 'Deloitte AI chip inference semiconductor',
        'region': 'en',
    },
    'src_goldman_insights': {
        'keywords': 'Goldman Sachs AI datacenter token power',
        'region': 'en',
    },

    # === 新增的 Token/模型类（404）===
    'src_openrouter_blog': {
        'keywords': 'OpenRouter token API model routing',
        'region': 'en',
    },
    'src_lmsys_blog': {
        'keywords': 'LMSys arena model ranking benchmark',
        'region': 'en',
    },
    'src_anthropic_news': {
        'keywords': 'Anthropic Claude API safety',
        'region': 'en',
    },
    # src_openai_blog 和 src_google_ai_blog 已成功

    # === 新增的政策类（404）===
    'src_miit': {
        'keywords': '工信部 算力基础设施 产业规划',
        'region': 'cn',
    },
    'src_cnnic': {
        'keywords': 'CNNIC 互联网发展 AI 普及率',
        'region': 'cn',
    },
    'src_customs': {
        'keywords': '海关总署 芯片 进出口 半导体',
        'region': 'cn',
    },

    # === 已有信源中失败的（可选修复）===
    'src_nvidia_ir': {
        'keywords': 'NVIDIA investor relations capex datacenter',
        'region': 'en',
    },
    'src_samsung_ir': {
        'keywords': 'Samsung investor relations memory HBM foundry',
        'region': 'en',
    },
    'src_asml_press': {
        'keywords': 'ASML press release EUV lithography',
        'region': 'en',
    },
    'src_micron_ir': {
        'keywords': 'Micron investor relations DRAM NAND HBM',
        'region': 'en',
    },
    'src_skhynix_newsroom': {
        'keywords': 'SK Hynix news HBM DRAM memory',
        'region': 'en',
    },
    'src_trendforce': {
        'keywords': 'TrendForce memory foundry server supply demand',
        'region': 'en',
    },
    'src_digitimes': {
        'keywords': 'Digitimes ODM packaging supply chain Taiwan',
        'region': 'en',
    },
    'src_semi_market': {
        'keywords': 'SEMI semiconductor market data equipment',
        'region': 'en',
    },
    'src_the_information_ai': {
        'keywords': 'The Information AI exclusive startup',
        'region': 'en',
    },
    'src_techpowerup': {
        'keywords': 'TechPowerUp GPU hardware review',
        'region': 'en',
    },
    'src_notebookcheck': {
        'keywords': 'NotebookCheck hardware laptop GPU',
        'region': 'en',
    },
    'src_anandtech': {
        'keywords': 'AnandTech semiconductor CPU GPU review',
        'region': 'en',
    },
}

def buildGoogleNewsUrl(keywords, region='en'):
    """构建 Google News RSS 搜索 URL。"""
    encodedKeywords = quote_plus(keywords)
    if region == 'cn':
        return f"https://news.google.com/rss/search?q={encodedKeywords}&hl=zh-CN&gl=CN&ceid=CN:zh-Hans"
    else:
        return f"https://news.google.com/rss/search?q={encodedKeywords}&hl=en&gl=US&ceid=US:en"

now = datetime.now(timezone.utc)
fixed = 0
skipped = 0

for sourceId, fixInfo in fixMap.items():
    keywords = fixInfo['keywords']
    region = fixInfo.get('region', 'en')
    newFeedUrl = buildGoogleNewsUrl(keywords, region)

    # 查询当前配置
    cur.execute(
        'SELECT config, "sourceName" FROM sources WHERE "sourceId" = %s',
        (sourceId,)
    )
    row = cur.fetchone()
    if not row:
        print(f"  跳过（信源不存在）: {sourceId}")
        skipped += 1
        continue

    currentConfig = row[0]
    sourceName = row[1]

    # 如果已经是 Google News URL，跳过
    currentFeedUrl = currentConfig.get('feedUrl', '') if currentConfig else ''
    if 'news.google.com' in currentFeedUrl:
        print(f"  跳过（已是 Google News）: {sourceName}")
        skipped += 1
        continue

    # 更新 config.feedUrl
    if not currentConfig:
        currentConfig = {}
    oldFeedUrl = currentConfig.get('feedUrl', 'N/A')
    currentConfig['feedUrl'] = newFeedUrl
    currentConfig['originalFeedUrl'] = oldFeedUrl  # 保留原始 URL
    currentConfig['adapter'] = 'rss'

    cur.execute(
        'UPDATE sources SET config = %s, "updatedAt" = %s WHERE "sourceId" = %s',
        (psycopg2.extras.Json(currentConfig), now, sourceId)
    )
    fixed += 1
    print(f"  修复: {sourceName}")
    print(f"    旧: {oldFeedUrl}")
    print(f"    新: {newFeedUrl}")

conn.commit()

# 统计
cur.execute("SELECT count(*) FROM sources WHERE active = true")
total = cur.fetchone()[0]
print(f"\n修复完成：修复 {fixed} 个，跳过 {skipped} 个，总活跃信源 {total} 个")

cur.close()
conn.close()
