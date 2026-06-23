"""查询所有 RSS 类型信源的 config.feedUrl 是否存在。"""
import sys
import os
import json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import psycopg2
import psycopg2.extras


def main():
    """查询所有 RSS 信源，检查 config 中是否有 feedUrl。"""
    conn = psycopg2.connect(
        host="localhost",
        port=5432,
        dbname="loopengneering",
        user="loop",
        password=os.environ.get("POSTGRES_PASSWORD", "change_me_in_production"),
    )
    cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

    cursor.execute(
        """SELECT "sourceId", "sourceName", "sourceType", config
           FROM sources WHERE "sourceType" = 'rss' ORDER BY "sourceId" """
    )
    rows = cursor.fetchall()

    print(f"找到 {len(rows)} 个 RSS 信源:")
    print("=" * 80)
    for row in rows:
        config = row["config"] or {}
        hasFeedUrl = "feedUrl" in config
        hasUrl = "url" in config
        status = "OK" if hasFeedUrl else ("MISSING feedUrl (has url)" if hasUrl else "MISSING feedUrl")
        print(f"[{row['sourceId']}] {row['sourceName']} - {status}")
        if not hasFeedUrl:
            print(f"  config: {json.dumps(config, ensure_ascii=False)}")

    conn.close()


if __name__ == "__main__":
    main()
