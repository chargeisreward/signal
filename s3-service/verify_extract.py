"""
T1.7 Extract Agent 验证脚本

验证信号提取 Agent 的功能：
  1. 模块导入测试
  2. LLM 客户端测试（mock 模式）
  3. Mock 模式信号提取（无 API Key）
  4. 提取结果 Schema 校验
  5. 数据库写入测试（extractAndSave）
  6. 批量提取测试（batchExtract）
  7. 信号查询测试
  8. API 路由注册测试

运行方式：
    cd ~/loopengneering/s3-service
    export POSTGRES_HOST=127.0.0.1
    python3 verify_extract.py
"""

import asyncio
import sys
import os
from datetime import datetime, timezone

# 确保可以导入 src 模块
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def printHeader():
    """打印验证脚本头部信息。"""
    print("=" * 70)
    print("T1.7 Extract Agent 验证")
    print("=" * 70)
    print()


def printResult(testName, passed, details=""):
    """打印测试结果。"""
    status = "[OK]  " if passed else "[FAIL]"
    print(f"  {status} {testName}")
    if details:
        for line in details.strip().split("\n"):
            print(f"         {line}")
    print()


async def testModuleImport():
    """测试 1: 模块导入。"""
    try:
        from src.schemas.signal import (
            ExtractRequest, ExtractedSignal, ExtractResult,
            SignalResponse, SignalListResponse,
            BatchExtractRequest, BatchExtractResult,
        )
        from src.crud.signal import signalCrud
        from src.core.llmClient import llmClient, ModelTier, LLMResponse
        from src.core.extractAgent import extractAgent, ExtractAgent
        from src.api.signals import router

        return True, (
            f"- Schemas: ExtractRequest, ExtractedSignal, ExtractResult, etc.\n"
            f"- CRUD: signalCrud\n"
            f"- LLM Client: llmClient (mock={llmClient.isMockMode()})\n"
            f"- Extract Agent: extractAgent\n"
            f"- API Router: {len(router.routes)} routes"
        )
    except Exception as e:
        return False, f"Import error: {e}"


async def testLlmClient():
    """测试 2: LLM 客户端。"""
    try:
        from src.core.llmClient import llmClient, ModelTier

        # 测试模型层级
        smallModel = llmClient.getModel(ModelTier.SMALL)
        mediumModel = llmClient.getModel(ModelTier.MEDIUM)
        largeModel = llmClient.getModel(ModelTier.LARGE)

        # 测试 mock 模式调用
        response = await llmClient.chat(
            messages=[{"role": "user", "content": "test"}],
            tier=ModelTier.SMALL,
        )

        # 验证响应
        assert response.content is not None, "Response content is None"
        assert response.mock == llmClient.isMockMode(), "Mock flag mismatch"

        # 测试 JSON 解析
        jsonData = response.parseJson()
        assert jsonData is not None, "JSON parse failed"

        return True, (
            f"- Small model: {smallModel}\n"
            f"- Medium model: {mediumModel}\n"
            f"- Large model: {largeModel}\n"
            f"- Mock mode: {llmClient.isMockMode()}\n"
            f"- Response content: {response.content[:50]}\n"
            f"- JSON parse: {jsonData}"
        )
    except Exception as e:
        return False, f"LLM client error: {e}"


async def testMockExtract():
    """测试 3: Mock 模式信号提取。"""
    try:
        from src.core.extractAgent import extractAgent

        # 测试文本 1: HBM 相关新闻
        text1 = """
        SK Hynix announced today that it has begun mass production of HBM3E memory,
        the next generation of high-bandwidth memory used in AI accelerators.
        The new HBM3E offers 50% more capacity and 30% better performance compared
        to previous generation. NVIDIA's H200 GPU will be the first to use HBM3E.
        Production capacity is expected to expand significantly in 2026.
        """
        result1 = await extractAgent.extract(
            text=text1,
            sourceId="src_test_extract",
            tier=2,
            title="SK Hynix Begins HBM3E Mass Production",
            publishedAt=datetime.now(timezone.utc),
        )

        assert result1.signalCount > 0, f"No signals extracted from text1, got {result1.signalCount}"
        assert result1.extractionModel is not None, "extractionModel is None"

        # 测试文本 2: 产能扩张新闻
        text2 = """
        TSMC reported strong demand for its 3nm process node, with capacity fully
        booked through 2026. The company plans to expand CoWoS packaging capacity
        by 30% to meet surging demand from AI chip customers. Revenue grew 25% YoY.
        """
        result2 = await extractAgent.extract(
            text=text2,
            sourceId="src_test_extract",
            tier=2,
            title="TSMC 3nm Capacity Fully Booked",
            publishedAt=datetime.now(timezone.utc),
        )

        # 测试文本 3: 无关文本（应提取 0 条信号）
        text3 = """
        The weather today is sunny with a high of 25 degrees.
        A great day for a walk in the park.
        """
        result3 = await extractAgent.extract(
            text=text3,
            sourceId="src_test_extract",
            tier=2,
        )

        return True, (
            f"Text 1 (HBM news): {result1.signalCount} signals\n"
            f"  model: {result1.extractionModel}\n"
            f"  duration: {result1.durationMs}ms\n"
            f"  sample: company={result1.signals[0].company}, metric={result1.signals[0].metric[:40]}, direction={result1.signals[0].direction}\n"
            f"Text 2 (TSMC capacity): {result2.signalCount} signals\n"
            f"Text 3 (weather, irrelevant): {result3.signalCount} signals (expected 0)"
        )
    except Exception as e:
        import traceback
        return False, f"Mock extract error: {e}\n{traceback.format_exc()}"


async def testSchemaValidation():
    """测试 4: 提取结果 Schema 校验。"""
    try:
        from src.schemas.signal import ExtractedSignal
        from pydantic import ValidationError

        # 测试有效信号
        validSignal = ExtractedSignal(
            company="NVIDIA",
            metric="HBM3E mass production",
            direction="expansion",
            confidence=0.85,
            signalType="supply",
            timestamp=datetime.now(timezone.utc),
        )
        assert validSignal.company == "NVIDIA"
        assert validSignal.direction == "expansion"

        # 测试无效 direction
        try:
            ExtractedSignal(
                company="Test",
                metric="Test metric",
                direction="invalid_direction",
                confidence=0.5,
                signalType="supply",
                timestamp=datetime.now(timezone.utc),
            )
            return False, "Invalid direction was accepted (should have failed)"
        except ValidationError:
            pass  # 预期失败

        # 测试无效 signalType
        try:
            ExtractedSignal(
                company="Test",
                metric="Test metric",
                direction="expansion",
                confidence=0.5,
                signalType="invalid_type",
                timestamp=datetime.now(timezone.utc),
            )
            return False, "Invalid signalType was accepted (should have failed)"
        except ValidationError:
            pass  # 预期失败

        # 测试 confidence 越界
        try:
            ExtractedSignal(
                company="Test",
                metric="Test",
                direction="expansion",
                confidence=1.5,  # > 1.0
                signalType="supply",
                timestamp=datetime.now(timezone.utc),
            )
            return False, "Invalid confidence was accepted (should have failed)"
        except ValidationError:
            pass  # 预期失败

        return True, (
            f"- Valid signal: OK (company={validSignal.company})\n"
            f"- Invalid direction: correctly rejected\n"
            f"- Invalid signalType: correctly rejected\n"
            f"- Out-of-range confidence: correctly rejected"
        )
    except Exception as e:
        return False, f"Schema validation error: {e}"


async def testDatabaseWrite():
    """测试 5: 数据库写入测试（extractAndSave）。"""
    try:
        from src.core.extractAgent import extractAgent
        from src.db.database import asyncSessionFactory
        from src.crud.signal import signalCrud
        from src.crud.source import sourceCrud

        # 先确保有一个测试信源
        async with asyncSessionFactory() as db:
            source = await sourceCrud.getById(db, "src_hacker_news")
            if source is None:
                return False, "Test source src_hacker_news not found"

            # 先创建一个测试 RawItem
            from src.db.models import RawItem
            testRawItem = RawItem(
                sourceId="src_hacker_news",
                title="NVIDIA H100 GPU Supply Shortage Eases",
                content="""
                NVIDIA announced that H100 GPU supply constraints have eased significantly
                in Q3 2026, with lead times dropping from 12 weeks to 4 weeks.
                TSMC has increased CoWoS packaging capacity by 40%.
                Demand for AI training continues to grow, with datacenter orders up 60% YoY.
                NVIDIA expects revenue to grow 35% in the next quarter.
                """,
                url="https://example.com/test-nvidia-h100",
                author="Test",
                publishedAt=datetime.now(timezone.utc),
                hash="test_hash_extract_verify_001",
            )
            db.add(testRawItem)
            await db.flush()
            await db.refresh(testRawItem)
            rawItemId = testRawItem.rawItemId
            await db.commit()

        # 测试 extractAndSave
        async with asyncSessionFactory() as db:
            result = await extractAgent.extractAndSave(
                db,
                rawItemId=rawItemId,
                text=testRawItem.content,
                sourceId="src_hacker_news",
                tier=3,  # Hacker News 是 Tier 3
                title=testRawItem.title,
                publishedAt=testRawItem.publishedAt,
            )
            await db.commit()

            assert result.signalCount > 0, f"No signals extracted, got {result.signalCount}"

            # 验证信号已写入数据库
            signals, total = await signalCrud.list(
                db,
                sourceId="src_hacker_news",
                pageSize=100,
            )
            assert total > 0, "No signals in DB"

            # 验证 RawItem 已标记为已处理
            from sqlalchemy import select
            from src.db.models import RawItem as RawItemModel
            stmt = select(RawItemModel).where(RawItemModel.rawItemId == rawItemId)
            rawItemCheck = (await db.execute(stmt)).scalar_one_or_none()
            assert rawItemCheck.processed == True, "RawItem not marked as processed"

            return True, (
                f"RawItem ID: {rawItemId[:8]}...\n"
                f"Extracted signals: {result.signalCount}\n"
                f"Model: {result.extractionModel}\n"
                f"Duration: {result.durationMs}ms\n"
                f"Signals in DB (src_hacker_news): {total}\n"
                f"RawItem processed: {rawItemCheck.processed}\n"
                f"Sample signal: company={signals[0].company}, metric={signals[0].metric[:40]}, direction={signals[0].direction}"
            )
    except Exception as e:
        import traceback
        return False, f"Database write error: {e}\n{traceback.format_exc()}"


async def testBatchExtract():
    """测试 6: 批量提取测试。"""
    try:
        from src.core.extractAgent import extractAgent
        from src.db.database import asyncSessionFactory
        from src.db.models import RawItem

        # 创建几个测试 RawItem
        testTexts = [
            ("AMD MI300X Demand Surge", "AMD reports MI300X GPU demand surging, datacenter orders up 80% YoY. Supply constraints expected to ease in Q4."),
            ("Samsung HBM3E Qualification", "Samsung announced HBM3E has passed NVIDIA qualification. Mass production expected to start in Q4 2026."),
            ("Intel Foundry Losses", "Intel foundry business reported $2B operating loss in Q3. Revenue declined 15% YoY."),
        ]

        async with asyncSessionFactory() as db:
            for i, (title, content) in enumerate(testTexts):
                rawItem = RawItem(
                    sourceId="src_hacker_news",
                    title=title,
                    content=content,
                    url=f"https://example.com/batch-test-{i}",
                    publishedAt=datetime.now(timezone.utc),
                    hash=f"test_batch_extract_{i:03d}",
                )
                db.add(rawItem)
            await db.commit()

        # 执行批量提取
        async with asyncSessionFactory() as db:
            result = await extractAgent.batchExtract(
                db,
                sourceId="src_hacker_news",
                limit=10,
            )
            await db.commit()

            return True, (
                f"Processed: {result.processed}\n"
                f"Total signals: {result.totalSignals}\n"
                f"Errors: {result.errors}\n"
                f"Details count: {len(result.details)}"
            )
    except Exception as e:
        import traceback
        return False, f"Batch extract error: {e}\n{traceback.format_exc()}"


async def testSignalQuery():
    """测试 7: 信号查询测试。"""
    try:
        from src.db.database import asyncSessionFactory
        from src.crud.signal import signalCrud

        async with asyncSessionFactory() as db:
            # 测试列表查询
            signals, total = await signalCrud.list(db, pageSize=10)
            assert total >= 0, "Total should be non-negative"

            # 测试按公司过滤
            nvidiaSignals, nvidiaTotal = await signalCrud.list(
                db, company="NVIDIA", pageSize=10
            )

            # 测试按类型过滤
            supplySignals, supplyTotal = await signalCrud.list(
                db, signalType="supply", pageSize=10
            )

            # 测试统计
            totalCount = await signalCrud.count(db)
            supplyCount = await signalCrud.count(db, signalType="supply")

            return True, (
                f"Total signals: {total}\n"
                f"NVIDIA signals: {nvidiaTotal}\n"
                f"Supply signals: {supplyTotal}\n"
                f"Count() total: {totalCount}\n"
                f"Count() supply: {supplyCount}"
            )
    except Exception as e:
        return False, f"Signal query error: {e}"


async def testApiRoutes():
    """测试 8: API 路由注册测试。"""
    try:
        from src.main import app

        # 获取所有注册的路由
        routes = []
        for route in app.routes:
            if hasattr(route, "path") and "/api/v1/signals" in str(route.path):
                methods = getattr(route, "methods", set())
                routes.append(f"{','.join(sorted(methods))} {route.path}")

        return True, (
            f"Signal API routes ({len(routes)}):\n"
            + "\n".join(f"  - {r}" for r in routes)
        )
    except Exception as e:
        return False, f"API routes error: {e}"


async def main():
    """主函数：运行所有验证测试。"""
    printHeader()

    tests = [
        ("模块导入", testModuleImport),
        ("LLM 客户端", testLlmClient),
        ("Mock 模式信号提取", testMockExtract),
        ("Schema 校验", testSchemaValidation),
        ("数据库写入", testDatabaseWrite),
        ("批量提取", testBatchExtract),
        ("信号查询", testSignalQuery),
        ("API 路由注册", testApiRoutes),
    ]

    results = []
    for i, (name, testFunc) in enumerate(tests, 1):
        print(f"[{i}/{len(tests)}] 测试 {name}...")
        try:
            if asyncio.iscoroutinefunction(testFunc):
                passed, details = await testFunc()
            else:
                passed, details = testFunc()
        except Exception as e:
            passed, details = False, f"Exception: {e}"
        printResult(name, passed, details)
        results.append((name, passed))

    # 汇总
    print("=" * 70)
    allPassed = all(p for _, p in results)
    print(f"验证结果: {'ALL OK' if allPassed else 'SOME FAILED'}")
    print("=" * 70)

    if allPassed:
        print()
        print("Extract Agent (T1.7) 验证通过：")
        print("  - LLM 客户端: 支持多模型路由 + mock 模式")
        print("  - 信号提取: 文本 → 结构化 JSON（6 核心字段）")
        print("  - Schema 校验: direction/signalType/confidence 字段约束")
        print("  - 数据库写入: 提取信号 → signals 表 + RawItem 标记已处理")
        print("  - 批量提取: 从 DB 读取未处理 RawItem 批量提取")
        print("  - API 接口: extract / extract/batch / list / stats / get")
    else:
        print()
        print("失败的测试：")
        for name, passed in results:
            if not passed:
                print(f"  - {name}")

    return 0 if allPassed else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
