"""
修复 RSS 信源配置：将 config.url 改为 config.feedUrl。

RSS 适配器期望 config.feedUrl，但部分信源插入时用了 config.url，导致拉取失败。
本脚本修复所有 sourceType='rss' 且 config 有 url 但无 feedUrl 的信源。
"""
import sys
import os
import json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import psycopg2
import psycopg2.extras


def main():
    """修复所有 RSS 信源的 config 字段（url -> feedUrl）。"""
    conn = psycopg2.connect(
        host="localhost",
        port=5432,
        dbname="loopengneering",
        user="loop",
        password=os.environ.get("POSTGRES_PASSWORD", "change_me_in_production"),
    )
    cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

    # 查询所有 RSS 信源中 config 有 url 但无 feedUrl 的
    cursor.execute(
        """SELECT "sourceId", "sourceName", config
           FROM sources
           WHERE "sourceType" = 'rss'
             AND config ? 'url'
             AND NOT config ? 'feedUrl'
           ORDER BY "sourceId" """
    )
    rows = cursor.fetchall()

    print(f"找到 {len(rows)} 个 RSS 信源需要修复，开始修复 config 字段...")
    print("=" * 80)

    fixedCount = 0
    for row in rows:
        sourceId = row["sourceId"]
        sourceName = row["sourceName"]
        config = row["config"] or {}

        oldUrl = config.get("url")
        feedUrl = config.get("feedUrl")

        if feedUrl and not oldUrl:
            print(f"[{sourceId}] 已有 feedUrl，跳过")
            continue

        if not oldUrl:
            print(f"[{sourceId}] 无 url 也无 feedUrl，跳过")
            continue

        # 将 url 改为 feedUrl
        newConfig = dict(config)
        newConfig["feedUrl"] = oldUrl
        if "url" in newConfig:
            del newConfig["url"]

        cursor.execute(
            """UPDATE sources SET config = %s WHERE "sourceId" = %s""",
            (psycopg2.extras.Json(newConfig), sourceId),
        )
        fixedCount += 1
        print(f"[{sourceId}] {sourceName}")
        print(f"  旧 config: {json.dumps(config, ensure_ascii=False)}")
        print(f"  新 config: {json.dumps(newConfig, ensure_ascii=False)}")
        print("-" * 80)

    conn.commit()
    conn.close()

    print(f"\n修复完成：共修复 {fixedCount} 个信源")


if __name__ == "__main__":
    main()
