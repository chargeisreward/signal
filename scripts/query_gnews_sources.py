"""查询 Google News 信源配置。"""
import sys
import os
import json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import psycopg2
import psycopg2.extras


def main():
    """查询所有 Google News 信源配置。"""
    conn = psycopg2.connect(
        host="localhost",
        port=5432,
        dbname="loopengneering",
        user="loop",
        password=os.environ.get("POSTGRES_PASSWORD", "change_me_in_production"),
    )
    cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

    cursor.execute(
        """SELECT "sourceId", "sourceName", "sourceType", tier, config, "lastFetchedAt"
           FROM sources WHERE "sourceId" LIKE 'src_gnews_%' ORDER BY "sourceId" """
    )
    rows = cursor.fetchall()

    print(f"找到 {len(rows)} 个 Google News 信源:")
    print("=" * 80)
    for row in rows:
        print(f"sourceId: {row['sourceId']}")
        print(f"  sourceName: {row['sourceName']}")
        print(f"  sourceType: {row['sourceType']}")
        print(f"  tier: {row['tier']}")
        print(f"  config: {json.dumps(row['config'], ensure_ascii=False)}")
        print(f"  lastFetchedAt: {row['lastFetchedAt']}")
        print("-" * 80)

    conn.close()


if __name__ == "__main__":
    main()
