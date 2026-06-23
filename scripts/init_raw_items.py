#!/usr/bin/env python3
"""初始化 raw_items 表（如果不存在）。"""
import os
import psycopg2

def initRawItemsTable():
    """创建 raw_items 表。"""
    conn = psycopg2.connect(
        host=os.environ.get("POSTGRES_HOST", "localhost"),
        port=int(os.environ.get("POSTGRES_PORT", "5432")),
        dbname=os.environ.get("POSTGRES_DB", "loopengneering"),
        user=os.environ.get("POSTGRES_USER", "loop"),
        password=os.environ.get("POSTGRES_PASSWORD", "change_me"),
    )
    cursor = conn.cursor()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS raw_items (
            "rawItemId" SERIAL PRIMARY KEY,
            "sourceId" VARCHAR(100) NOT NULL,
            title TEXT,
            content TEXT,
            url TEXT,
            author VARCHAR(255),
            "publishedAt" TIMESTAMPTZ,
            "fetchedAt" TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            hash VARCHAR(64) UNIQUE,
            status VARCHAR(20) DEFAULT 'pending',
            meta JSONB,
            "createdAt" TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)

    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_raw_items_sourceId ON raw_items("sourceId")
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_raw_items_status ON raw_items(status)
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_raw_items_createdAt ON raw_items("createdAt" DESC)
    """)

    conn.commit()
    conn.close()
    print("raw_items 表已就绪")

if __name__ == "__main__":
    initRawItemsTable()
