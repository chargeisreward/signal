"""重置所有 RSS 信源的 lastFetchedAt，以便重新拉取。"""
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import psycopg2


def main():
    """重置所有 RSS 信源的 lastFetchedAt 为 NULL。"""
    conn = psycopg2.connect(
        host="localhost",
        port=5432,
        dbname="loopengneering",
        user="loop",
        password=os.environ.get("POSTGRES_PASSWORD", "change_me_in_production"),
    )
    cursor = conn.cursor()

    cursor.execute(
        """UPDATE sources SET "lastFetchedAt" = NULL
           WHERE "sourceType" = 'rss'
             AND ("sourceId" LIKE 'src_gnews_%'
                  OR "sourceId" IN ('src_anandtech', 'src_eetimes', 'src_notebookcheck',
                                    'src_semiengineering', 'src_servethehome',
                                    'src_techpowerup', 'src_toms_hardware'))"""
    )
    affected = cursor.rowcount
    conn.commit()
    conn.close()
    print(f"已重置 {affected} 个 RSS 信源的 lastFetchedAt")


if __name__ == "__main__":
    main()
