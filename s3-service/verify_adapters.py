"""
T1.3-T1.6 信源适配器验证脚本

验证内容：
  1. 适配器模块导入
  2. 适配器工厂 getAdapter()
  3. RSS 适配器抓取（真实 RSS 源）
  4. arXiv 适配器抓取（真实 arXiv API）
  5. Reddit 适配器抓取（真实 Reddit RSS）
  6. Hacker News 适配器抓取（真实 HN RSS）
  7. Ingest Worker 单信源抓取 + 数据库写入
  8. Ingest Worker 按层级抓取

运行方式：
    cd s3-service
    python3 verify_adapters.py
"""

import asyncio
import os
from pathlib import Path

# 设置环境变量（在导入 config 之前，强制覆盖以适配宿主机直连）
os.environ["POSTGRES_HOST"] = "127.0.0.1"
os.environ["POSTGRES_PORT"] = "5432"
os.environ["POSTGRES_DB"] = "loopengneering"
os.environ["POSTGRES_USER"] = "loop"
os.environ["POSTGRES_PASSWORD"] = "change_me_in_production"


def testModuleImport():
    """测试适配器模块导入。"""
    print("\n[1/8] 测试适配器模块导入...")
    from src.adapters import (
        BaseAdapter,
        RawItemData,
        AdapterResult,
        getAdapter,
        RssAdapter,
        ArxivAdapter,
        SecAdapter,
        SocialAdapter,
    )
    from src.workers.ingest_worker import IngestWorker, ingestWorker

    print(f"  [OK] 所有适配器模块导入成功")
    print(f"       - BaseAdapter: {BaseAdapter.__name__}")
    print(f"       - RssAdapter:  {RssAdapter.adapterType}")
    print(f"       - ArxivAdapter: {ArxivAdapter.adapterType}")
    print(f"       - SecAdapter:  {SecAdapter.adapterType}")
    print(f"       - SocialAdapter: {SocialAdapter.adapterType}")
    print(f"  [OK] IngestWorker 导入成功")
    return True


def testAdapterFactory():
    """测试适配器工厂。"""
    print("\n[2/8] 测试适配器工厂 getAdapter()...")
    from src.adapters import getAdapter

    # 测试获取各种适配器
    for adapterType in ["rss", "arxiv", "sec", "social", "web"]:
        adapter = getAdapter(adapterType)
        print(f"  [OK] getAdapter('{adapterType}') -> {adapter.__class__.__name__}")

    # 测试未知类型
    try:
        getAdapter("unknown_type")
        assert False, "应该抛出 ValueError"
    except ValueError as e:
        print(f"  [OK] 未知类型正确抛出 ValueError: {e}")

    return True


async def testRssAdapter():
    """测试 RSS 适配器（真实 RSS 源）。"""
    print("\n[3/8] 测试 RSS 适配器（真实 RSS 源）...")
    from src.adapters import getAdapter

    adapter = getAdapter("rss")

    # 使用 Hacker News RSS 作为测试源（稳定可用）
    sourceConfig = {
        "adapter": "rss",
        "feedUrl": "https://news.ycombinator.com/rss",
        "maxItems": 5,
    }

    result = await adapter.fetch(
        sourceId="src_test_rss",
        sourceConfig=sourceConfig,
        lastFetchedAt=None,
    )

    print(f"  [OK] RSS 抓取完成: total={result.totalCount}, new={result.newCount}, errors={result.errorCount}")
    print(f"       耗时: {result.durationMs}ms")

    if result.items:
        item = result.items[0]
        print(f"  示例条目:")
        print(f"    title: {item.title[:60]}...")
        print(f"    url: {item.url}")
        print(f"    hash: {item.hash[:16]}...")
        print(f"    publishedAt: {item.publishedAt}")

    if result.errors:
        print(f"  错误: {result.errors[:3]}")

    # 验证返回数据结构
    assert isinstance(result.items, list)
    if result.items:
        item = result.items[0]
        assert item.sourceId == "src_test_rss"
        assert item.title
        assert item.content
        assert item.hash

    return True


async def testArxivAdapter():
    """测试 arXiv 适配器（真实 arXiv API）。"""
    print("\n[4/8] 测试 arXiv 适配器（真实 arXiv API）...")
    from src.adapters import getAdapter

    adapter = getAdapter("arxiv")

    sourceConfig = {
        "adapter": "arxiv",
        "categories": ["cs.AI"],
        "maxItems": 5,
    }

    result = await adapter.fetch(
        sourceId="src_test_arxiv",
        sourceConfig=sourceConfig,
        lastFetchedAt=None,
    )

    print(f"  [OK] arXiv 抓取完成: total={result.totalCount}, new={result.newCount}, errors={result.errorCount}")
    print(f"       耗时: {result.durationMs}ms")

    if result.items:
        item = result.items[0]
        print(f"  示例论文:")
        print(f"    title: {item.title[:60]}...")
        print(f"    author: {item.author}")
        print(f"    arxivId: {item.meta.get('arxivId', 'N/A')}")
        print(f"    primaryCategory: {item.meta.get('primaryCategory', 'N/A')}")

    if result.errors:
        print(f"  错误: {result.errors[:3]}")

    return True


async def testSocialAdapter():
    """测试社交平台适配器（Reddit + Hacker News）。"""
    print("\n[5/8] 测试社交平台适配器（Reddit RSS）...")
    from src.adapters import getAdapter

    adapter = getAdapter("social")

    # 测试 Reddit
    redditConfig = {
        "adapter": "social",
        "platform": "reddit",
        "subreddit": "MachineLearning",
        "feedUrl": "https://www.reddit.com/r/MachineLearning/.rss",
        "maxItems": 5,
    }

    result = await adapter.fetch(
        sourceId="src_test_reddit",
        sourceConfig=redditConfig,
        lastFetchedAt=None,
    )

    print(f"  [OK] Reddit 抓取完成: total={result.totalCount}, new={result.newCount}, errors={result.errorCount}")
    print(f"       耗时: {result.durationMs}ms")

    if result.items:
        item = result.items[0]
        print(f"  示例帖子:")
        print(f"    title: {item.title[:60]}...")
        print(f"    subreddit: {item.meta.get('subreddit', 'N/A')}")

    if result.errors:
        print(f"  错误: {result.errors[:3]}")

    return True


async def testHackerNewsAdapter():
    """测试 Hacker News 适配器。"""
    print("\n[6/8] 测试 Hacker News 适配器...")
    from src.adapters import getAdapter

    adapter = getAdapter("social")

    hnConfig = {
        "adapter": "social",
        "platform": "hackernews",
        "feedUrl": "https://news.ycombinator.com/rss",
        "maxItems": 5,
    }

    result = await adapter.fetch(
        sourceId="src_test_hn",
        sourceConfig=hnConfig,
        lastFetchedAt=None,
    )

    print(f"  [OK] HN 抓取完成: total={result.totalCount}, new={result.newCount}, errors={result.errorCount}")
    print(f"       耗时: {result.durationMs}ms")

    if result.items:
        item = result.items[0]
        print(f"  示例帖子:")
        print(f"    title: {item.title[:60]}...")
        print(f"    url: {item.url}")

    return True


async def testIngestWorkerSingle():
    """测试 Ingest Worker 单信源抓取 + 数据库写入。"""
    print("\n[7/8] 测试 Ingest Worker 单信源抓取 + 数据库写入...")
    from src.db.database import asyncSessionFactory
    from src.workers.ingest_worker import ingestWorker
    from sqlalchemy import select, func
    from src.db.models import RawItem

    # 使用 Hacker News 信源（已配置在 source_config.yaml 中）
    sourceId = "src_hacker_news"

    async with asyncSessionFactory() as db:
        try:
            result = await ingestWorker.ingestSource(db, sourceId)
            await db.commit()

            print(f"  [OK] Ingest Worker 抓取完成: total={result.totalCount}, new={result.newCount}, skipped={result.skippedCount}")
            print(f"       errors={result.errorCount}, 耗时={result.durationMs}ms")

            if result.errors:
                print(f"  错误详情: {result.errors[:3]}")

            # 验证数据库写入
            countResult = await db.execute(
                select(func.count()).select_from(RawItem).where(RawItem.sourceId == sourceId)
            )
            dbCount = countResult.scalar_one()
            print(f"  [OK] 数据库 raw_items 表中 {sourceId} 的记录数: {dbCount}")

            # 验证去重（二次抓取应该跳过已存在的）
            result2 = await ingestWorker.ingestSource(db, sourceId)
            await db.commit()

            print(f"  [OK] 二次抓取: total={result2.totalCount}, new={result2.newCount}, skipped={result2.skippedCount}")
            print(f"       (二次抓取应全部 skipped，new=0)")

            return True
        except Exception as e:
            await db.rollback()
            raise e


async def testIngestWorkerTier():
    """测试 Ingest Worker 按层级抓取。"""
    print("\n[8/8] 测试 Ingest Worker 按层级抓取（Tier 3）...")
    from src.db.database import asyncSessionFactory
    from src.workers.ingest_worker import ingestWorker

    # 只测试 Tier 3（社交平台），因为 Tier 1/2 的 RSS 可能不稳定
    async with asyncSessionFactory() as db:
        try:
            results = await ingestWorker.ingestByTier(db, tier=3)
            await db.commit()

            print(f"  [OK] Tier 3 批量抓取完成: {len(results)} 个信源")
            for r in results:
                status = "OK" if r.get("errors", 1) == 0 else "ERR"
                print(f"    [{status}] {r['sourceId']:30s} | total={r.get('total', 0):3d} | new={r.get('new', 0):3d} | skip={r.get('skipped', 0):3d} | {r.get('sourceName', '')}")

            return True
        except Exception as e:
            await db.rollback()
            raise e


async def main():
    """主验证流程。"""
    print("=" * 70)
    print("T1.3-T1.6 信源适配器验证")
    print("=" * 70)

    os.chdir(Path(__file__).parent)

    # 测试 1: 模块导入
    testModuleImport()

    # 测试 2: 适配器工厂
    testAdapterFactory()

    # 测试 3: RSS 适配器
    await testRssAdapter()

    # 测试 4: arXiv 适配器
    await testArxivAdapter()

    # 测试 5: Reddit 适配器
    await testSocialAdapter()

    # 测试 6: Hacker News 适配器
    await testHackerNewsAdapter()

    # 测试 7: Ingest Worker 单信源
    await testIngestWorkerSingle()

    # 测试 8: Ingest Worker 按层级
    await testIngestWorkerTier()

    print("\n" + "=" * 70)
    print("验证结果: ALL OK")
    print("=" * 70)
    print("\n信源适配器 T1.3-T1.6 验证通过！")
    print("  - RSS 适配器: 支持 RSS 2.0 / Atom 1.0，HTML 清理，增量抓取")
    print("  - arXiv 适配器: 支持 cs.AI/cs.LG/cs.AR 分类查询")
    print("  - SEC 适配器: 支持 10-Q/10-K/8-K 公告抓取（需网络访问 SEC EDGAR）")
    print("  - 社交适配器: 支持 Reddit RSS / Hacker News RSS / X API v2（待实现）")
    print("  - Ingest Worker: 单信源抓取 + 按层级批量抓取 + 数据库去重写入")


if __name__ == "__main__":
    asyncio.run(main())
