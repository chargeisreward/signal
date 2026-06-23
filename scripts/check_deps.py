#!/usr/bin/env python3
"""检查 Python 依赖是否齐全。"""
import sys

deps = ["httpx", "tenacity", "structlog", "psycopg2", "feedparser"]
missing = []
for dep in deps:
    try:
        __import__(dep)
        print(f"  OK: {dep}")
    except ImportError:
        print(f"  MISSING: {dep}")
        missing.append(dep)

if missing:
    print(f"\n缺失依赖: {', '.join(missing)}")
    print("安装命令: pip3 install " + " ".join(missing))
    sys.exit(1)
else:
    print("\n所有依赖已安装")
