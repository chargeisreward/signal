"""
S3 Service — Ingest Worker 模块

导出 Ingest Worker，负责调度信源适配器抓取数据并写入数据库。
"""

from src.workers.ingest_worker import IngestWorker, ingestWorker

__all__ = [
    "IngestWorker",
    "ingestWorker",
]
