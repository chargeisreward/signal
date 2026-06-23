"""测试 Google News RSS 拉取。"""
import asyncio
import sys
sys.path.insert(0, 's3-service')

from src.adapters.rss_adapter import RssAdapter


async def test():
    """测试 Google News RSS 适配器拉取。"""
    adapter = RssAdapter()
    config = {
        'feedUrl': 'https://news.google.com/rss/search?q=NVIDIA+GPU&hl=en&gl=US&ceid=US:en',
        'maxItems': 5
    }
    result = await adapter.fetch('test_gnews', config, None)
    print('total:', result.totalCount)
    print('new:', result.newCount)
    print('errors:', result.errors)
    print('errorCount:', result.errorCount)
    if result.items:
        print('first item title:', result.items[0].title)
        print('first item url:', result.items[0].url)


if __name__ == '__main__':
    asyncio.run(test())
