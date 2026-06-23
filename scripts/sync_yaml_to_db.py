#!/usr/bin/env python3
"""同步 source_config.yaml 到 PostgreSQL sources 表。

不依赖 s3-service 运行，直接用 psycopg2 upsert。
保留已有信源的 lastFetchedAt 字段（避免重复拉取）。
"""
import os
import sys
import yaml
import psycopg2
import psycopg2.extras
from datetime import datetime, timezone
from pathlib import Path

# 加载环境变量
try:
    from dotenv import load_dotenv
    envPath = os.path.expanduser("~/.openclaw/.env")
    if os.path.exists(envPath):
        load_dotenv(envPath)
except ImportError:
    pass

# YAML 配置文件路径
scriptDir = Path(__file__).parent.parent
yamlPath = scriptDir / "s3-service" / "config" / "source_config.yaml"

if not yamlPath.exists():
    print(f"错误：YAML 配置文件不存在: {yamlPath}")
    sys.exit(1)

# 连接数据库
conn = psycopg2.connect(
    host=os.environ.get("POSTGRES_HOST", "localhost"),
    port=int(os.environ.get("POSTGRES_PORT", "5432")),
    user=os.environ.get("POSTGRES_USER", "loop"),
    password=os.environ.get("POSTGRES_PASSWORD", "change_me_in_production"),
    dbname=os.environ.get("POSTGRES_DB", "loopengneering"),
)
cur = conn.cursor()

# 读取 YAML
with open(yamlPath, "r", encoding="utf-8") as f:
    data = yaml.safe_load(f)

sources = data.get("sources", [])
print(f"从 YAML 读取到 {len(sources)} 个信源配置")

now = datetime.now(timezone.utc)
inserted = 0
updated = 0
errors = []

for cfg in sources:
    sourceId = cfg.get("sourceId")
    if not sourceId:
        errors.append("缺少 sourceId 的配置项已跳过")
        continue

    try:
        # 检查数据库中现有 config 是否已被 fix_failed_sources.py 修复
        # 如果 config 中有 originalFeedUrl 字段，说明已改用 Google News RSS，应保留
        cur.execute(
            'SELECT config FROM sources WHERE "sourceId" = %s',
            (sourceId,),
        )
        existingRow = cur.fetchone()
        finalConfig = cfg.get("config", {})
        preservedFix = False
        if existingRow and existingRow[0]:
            existingConfig = existingRow[0]
            if "originalFeedUrl" in existingConfig:
                # 信源已被修复，保留数据库中的 config（不覆盖为 YAML 原始值）
                finalConfig = existingConfig
                preservedFix = True

        # upsert：存在则更新（保留 lastFetchedAt），不存在则插入
        cur.execute(
            """
            INSERT INTO sources
                ("sourceId", "sourceName", "sourceType", tier, url,
                 "authorityScore", "reliabilityScore", "fetchInterval",
                 config, "createdAt", "updatedAt", active)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT ("sourceId") DO UPDATE SET
                "sourceName" = EXCLUDED."sourceName",
                "sourceType" = EXCLUDED."sourceType",
                tier = EXCLUDED.tier,
                url = EXCLUDED.url,
                "authorityScore" = EXCLUDED."authorityScore",
                "reliabilityScore" = EXCLUDED."reliabilityScore",
                "fetchInterval" = EXCLUDED."fetchInterval",
                config = EXCLUDED.config,
                "updatedAt" = EXCLUDED."updatedAt",
                active = EXCLUDED.active
            RETURNING (xmax = 0) AS inserted
            """,
            (
                sourceId,
                cfg["sourceName"],
                cfg["sourceType"],
                cfg["tier"],
                cfg.get("url"),
                cfg.get("authorityScore", 0.7),
                cfg.get("reliabilityScore", 0.7),
                cfg.get("fetchInterval", 3600),
                psycopg2.extras.Json(finalConfig),
                now, now,
                cfg.get("active", True),
            ),
        )
        isInsert = cur.fetchone()[0]
        if isInsert:
            inserted += 1
            print(f"  新增: {cfg['sourceName']} ({sourceId})")
        elif preservedFix:
            updated += 1
            print(f"  更新（保留修复）: {cfg['sourceName']} ({sourceId})")
        else:
            updated += 1
            print(f"  更新: {cfg['sourceName']} ({sourceId})")

    except KeyError as e:
        errors.append(f"{sourceId}: 缺少必填字段 {e}")
    except Exception as e:
        errors.append(f"{sourceId}: {e}")

conn.commit()

# 统计
cur.execute("SELECT count(*) FROM sources WHERE active = true")
total = cur.fetchone()[0]
print(f"\n同步完成：新增 {inserted} 个，更新 {updated} 个，总活跃信源 {total} 个")

if errors:
    print(f"\n错误 ({len(errors)} 个):")
    for err in errors:
        print(f"  - {err}")

cur.close()
conn.close()
