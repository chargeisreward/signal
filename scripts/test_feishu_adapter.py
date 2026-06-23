"""测试 FeishuAdapter 导入和飞书推送。"""
import asyncio
import sys
import os

# 添加项目根目录到 sys.path
sys.path.insert(0, "/home/ubuntu/loopeng")

# 加载 .env
try:
    from dotenv import load_dotenv
    load_dotenv(os.path.expanduser("~/.openclaw/.env"))
except ImportError:
    pass


def testImport():
    """测试 FeishuAdapter 导入。"""
    from report_engine.channels.feishu_adapter import FeishuAdapter
    from report_engine.channels import getAdapter, listChannels

    adapter = getAdapter("feishu")
    print(f"[OK] FeishuAdapter 导入成功, channelType={adapter.channelType}")
    print(f"[OK] 所有渠道: {listChannels()}")
    return adapter


def testSyncSend():
    """测试同步便捷函数发送纯文本消息。"""
    from report_engine.channels.feishu_adapter import sendFeishuMessage

    result = sendFeishuMessage(
        "🚀 Loop Engineering 飞书推送测试\n"
        "FeishuAdapter 类已实现，与 openclaw 飞书配置集成成功。\n"
        "日报将通过此渠道推送。"
    )
    if result.success:
        print(f"[OK] 同步发送成功, messageId={result.messageId}")
    else:
        print(f"[FAIL] 同步发送失败: {result.errorMessage}")
    return result


async def testAsyncSend():
    """测试异步 FeishuAdapter.deliver() 发送富文本报告。"""
    from report_engine.channels.feishu_adapter import FeishuAdapter

    report = {
        "reportId": "test_001",
        "reportType": "daily_brief",
        "title": "AI算力产业日报（测试）",
        "markdown": (
            "## 增量信号概览\n\n"
            "本次测试覆盖 3 条信号。\n\n"
            "## 关键变化\n\n"
            "### 1. 飞书推送适配器集成完成\n"
            "- 信号：FeishuAdapter 类实现\n"
            "- 分析：与 openclaw 飞书配置打通\n"
            "- 影响：日报可同时推送到飞书和微信\n\n"
            "## 短期展望\n\n"
            "明日开始通过 crontab 自动推送日报到飞书。"
        ),
    }

    adapter = FeishuAdapter()
    result = await adapter.deliver(report, {}, {})
    if result.success:
        print(f"[OK] 异步发送成功, messageId={result.messageId}")
    else:
        print(f"[FAIL] 异步发送失败: {result.errorMessage}")
    return result


if __name__ == "__main__":
    print("=" * 60)
    print("Step 1: 测试导入")
    print("=" * 60)
    testImport()

    print()
    print("=" * 60)
    print("Step 2: 测试同步便捷函数（纯文本）")
    print("=" * 60)
    testSyncSend()

    print()
    print("=" * 60)
    print("Step 3: 测试异步 FeishuAdapter.deliver()（富文本报告）")
    print("=" * 60)
    asyncio.run(testAsyncSend())

    print()
    print("=" * 60)
    print("全部测试完成")
    print("=" * 60)
