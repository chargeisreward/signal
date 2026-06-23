"""
T1.9 信号去重模块验证脚本

验证内容：
  1. 模块导入
  2. Embedding 客户端（mock 模式）
  3. 去重引擎初始化
  4. 单信号去重（首次写入，无重复）
  5. 重复信号检测（相同内容，应被去重）
  6. 不同信号不被误去重
  7. 批量去重
  8. 去重统计 API
  9. API 路由注册

运行方式：
  cd ~/loopengneering/s3-service
  export POSTGRES_HOST=127.0.0.1
  export POSTGRES_USER=loop
  export POSTGRES_PASSWORD=change_me_in_production
  export POSTGRES_DB=loopengneering
  python3 verify_dedup.py
"""

import asyncio
import sys
import os
from datetime import datetime

# 设置数据库环境变量（主机直接运行时需要）
os.environ.setdefault("POSTGRES_HOST", "127.0.0.1")
os.environ.setdefault("POSTGRES_USER", "loop")
os.environ.setdefault("POSTGRES_PASSWORD", "change_me_in_production")
os.environ.setdefault("POSTGRES_DB", "loopengneering")

# 确保导入路径
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


async def main():
    """主验证函数。"""
    print("=" * 70)
    print("T1.9 信号去重模块验证")
    print("=" * 70)

    results = []

    # =========================================================================
    # [1/9] 模块导入
    # =========================================================================
    try:
        from src.core.embeddingClient import embeddingClient, EmbeddingClient, EMBEDDING_DIM
        from src.core.dedup import dedupEngine, DedupEngine, buildEmbeddingText
        from src.schemas.dedup import DedupResult, BatchDedupResult, DedupStats
        from src.crud.signal import signalCrud
        results.append(("模块导入", True, "所有模块导入成功"))
    except Exception as e:
        results.append(("模块导入", False, str(e)))
        _printResults(results)
        return

    # =========================================================================
    # [2/9] Embedding 客户端
    # =========================================================================
    try:
        assert embeddingClient.isMockMode(), "应为 mock 模式（无 API Key）"
        assert EMBEDDING_DIM == 1536, f"embedding 维度应为 1536，实际 {EMBEDDING_DIM}"

        # 测试单条 embedding
        text1 = "NVIDIA HBM3E mass production timeline expansion supply"
        emb1 = await embeddingClient.embed(text1)
        assert len(emb1.embedding) == 1536, f"embedding 长度应为 1536，实际 {len(emb1.embedding)}"

        # 测试相同文本生成相同向量（确定性）
        emb1Again = await embeddingClient.embed(text1)
        assert emb1.embedding == emb1Again.embedding, "相同文本应生成相同向量"

        # 测试相似文本生成相近向量
        text2 = "NVIDIA HBM3E mass production expansion supply"
        emb2 = await embeddingClient.embed(text2)

        # 计算余弦相似度
        import math
        dot = sum(a * b for a, b in zip(emb1.embedding, emb2.embedding))
        norm1 = math.sqrt(sum(a * a for a in emb1.embedding))
        norm2 = math.sqrt(sum(b * b for b in emb2.embedding))
        similarity = dot / (norm1 * norm2) if norm1 > 0 and norm2 > 0 else 0

        assert similarity > 0.5, f"相似文本相似度应 > 0.5，实际 {similarity:.4f}"

        results.append((
            "Embedding 客户端",
            True,
            f"mock={emb1.mock}, dim={len(emb1.embedding)}, 相似文本相似度={similarity:.4f}"
        ))
    except Exception as e:
        results.append(("Embedding 客户端", False, str(e)))
        _printResults(results)
        return

    # =========================================================================
    # [3/9] 去重引擎初始化
    # =========================================================================
    try:
        assert dedupEngine.threshold == 0.92, f"默认阈值应为 0.92，实际 {dedupEngine.threshold}"
        assert dedupEngine.mockMode == True, "应为 mock 模式"
        results.append((
            "去重引擎初始化",
            True,
            f"threshold={dedupEngine.threshold}, mockMode={dedupEngine.mockMode}"
        ))
    except Exception as e:
        results.append(("去重引擎初始化", False, str(e)))
        _printResults(results)
        return

    # =========================================================================
    # [4/9] buildEmbeddingText 测试
    # =========================================================================
    try:
        from src.schemas.signal import ExtractedSignal

        sig = ExtractedSignal(
            company="NVIDIA",
            metric="HBM3E mass production timeline",
            direction="expansion",
            confidence=0.8,
            signalType="supply",
            timestamp=datetime.utcnow(),
            region="US",
            value="2026 Q3",
            magnitude="high",
        )
        text = buildEmbeddingText(sig)
        assert "NVIDIA" in text, "文本应包含公司名"
        assert "HBM3E" in text, "文本应包含指标"
        assert "expansion" in text, "文本应包含方向"
        assert "supply" in text, "文本应包含信号类型"

        results.append(("buildEmbeddingText", True, f"生成文本: {text[:80]}..."))
    except Exception as e:
        results.append(("buildEmbeddingText", False, str(e)))
        _printResults(results)
        return

    # =========================================================================
    # [5/9] 数据库连接 + 单信号去重（首次写入）
    # =========================================================================
    try:
        from src.db.database import asyncSessionFactory
        from src.crud.source import sourceCrud

        async with asyncSessionFactory() as db:
            # 获取一个信源
            sources, _ = await sourceCrud.list(db, page=1, pageSize=1)
            if not sources:
                raise Exception("数据库中无信源，请先运行 T1.2 初始化信源")
            source = sources[0]

            # 创建一条新信号（使用独特的内容避免与已有信号重复）
            uniqueMetric = f"T1.9 Dedup Test {datetime.utcnow().strftime('%H%M%S%f')}"
            sig = ExtractedSignal(
                company="TestCompany",
                metric=uniqueMetric,
                direction="expansion",
                confidence=0.8,
                signalType="supply",
                timestamp=datetime.utcnow(),
            )

            result = await dedupEngine.checkAndInsert(
                db,
                signal=sig,
                sourceId=source.sourceId,
            )
            await db.commit()

            assert not result.isDuplicate, "首次写入不应为重复"
            assert result.newSignalId is not None, "应返回新信号 ID"
            assert "no duplicate" in result.reason.lower() or "inserted" in result.reason.lower(), \
                f"原因应表明无重复，实际: {result.reason}"

            # 记录新信号 ID 供后续测试
            newSignalId = result.newSignalId

            results.append((
                "单信号去重（首次写入）",
                True,
                f"newSignalId={newSignalId[:8]}, isDuplicate={result.isDuplicate}"
            ))
    except Exception as e:
        import traceback
        results.append(("单信号去重（首次写入）", False, f"{str(e)}\n{traceback.format_exc()}"))
        _printResults(results)
        return

    # =========================================================================
    # [6/9] 重复信号检测
    # =========================================================================
    try:
        async with asyncSessionFactory() as db:
            # 使用与上一步完全相同的信号内容
            sig2 = ExtractedSignal(
                company="TestCompany",
                metric=uniqueMetric,
                direction="expansion",
                confidence=0.8,
                signalType="supply",
                timestamp=datetime.utcnow(),
            )

            result2 = await dedupEngine.checkAndInsert(
                db,
                signal=sig2,
                sourceId=source.sourceId,
            )
            await db.commit()

            assert result2.isDuplicate, f"相同内容应被检测为重复，reason: {result2.reason}"
            assert result2.duplicateOf is not None, "应返回重复的信号 ID"
            assert result2.similarity >= 0.92, f"相似度应 >= 0.92，实际 {result2.similarity:.4f}"

            results.append((
                "重复信号检测",
                True,
                f"isDuplicate={result2.isDuplicate}, similarity={result2.similarity:.4f}, "
                f"duplicateOf={result2.duplicateOf[:8]}"
            ))
    except Exception as e:
        import traceback
        results.append(("重复信号检测", False, f"{str(e)}\n{traceback.format_exc()}"))
        _printResults(results)
        return

    # =========================================================================
    # [7/9] 不同信号不被误去重
    # =========================================================================
    try:
        async with asyncSessionFactory() as db:
            # 使用完全不同的内容
            sig3 = ExtractedSignal(
                company="DifferentCompany",
                metric=f"Completely different metric {datetime.utcnow().strftime('%H%M%S%f')}",
                direction="contraction",
                confidence=0.7,
                signalType="demand",
                timestamp=datetime.utcnow(),
                region="CN",
            )

            result3 = await dedupEngine.checkAndInsert(
                db,
                signal=sig3,
                sourceId=source.sourceId,
            )
            await db.commit()

            assert not result3.isDuplicate, f"不同内容不应被误判为重复，reason: {result3.reason}"
            assert result3.newSignalId is not None, "应写入新信号"

            results.append((
                "不同信号不被误去重",
                True,
                f"isDuplicate={result3.isDuplicate}, newSignalId={result3.newSignalId[:8]}"
            ))
    except Exception as e:
        import traceback
        results.append(("不同信号不被误去重", False, f"{str(e)}\n{traceback.format_exc()}"))
        _printResults(results)
        return

    # =========================================================================
    # [8/9] 批量去重
    # =========================================================================
    try:
        async with asyncSessionFactory() as db:
            # 构造批量信号：1 条新信号 + 1 条重复信号
            batchSignals = [
                ExtractedSignal(
                    company="BatchCompany",
                    metric=f"Batch new metric {datetime.utcnow().strftime('%H%M%S%f')}",
                    direction="expansion",
                    confidence=0.8,
                    signalType="tech",
                    timestamp=datetime.utcnow(),
                ),
                ExtractedSignal(
                    company="TestCompany",
                    metric=uniqueMetric,  # 与第 5 步相同，应被去重
                    direction="expansion",
                    confidence=0.8,
                    signalType="supply",
                    timestamp=datetime.utcnow(),
                ),
            ]

            batchResult = await dedupEngine.batchCheckAndInsert(
                db,
                signals=batchSignals,
                sourceId=source.sourceId,
            )
            await db.commit()

            assert batchResult.total == 2, f"总数应为 2，实际 {batchResult.total}"
            assert batchResult.inserted == 1, f"新增应为 1，实际 {batchResult.inserted}"
            assert batchResult.duplicates == 1, f"重复应为 1，实际 {batchResult.duplicates}"
            assert batchResult.errors == 0, f"错误应为 0，实际 {batchResult.errors}"

            results.append((
                "批量去重",
                True,
                f"total={batchResult.total}, inserted={batchResult.inserted}, "
                f"duplicates={batchResult.duplicates}, errors={batchResult.errors}"
            ))
    except Exception as e:
        import traceback
        results.append(("批量去重", False, f"{str(e)}\n{traceback.format_exc()}"))
        _printResults(results)
        return

    # =========================================================================
    # [9/9] 去重统计 + API 路由
    # =========================================================================
    try:
        async with asyncSessionFactory() as db:
            stats = await dedupEngine.getStats(db)
            assert stats.totalSignals > 0, "信号总数应 > 0"
            assert stats.signalsWithEmbedding > 0, "有 embedding 的信号应 > 0"
            assert stats.threshold == 0.92, f"阈值应为 0.92，实际 {stats.threshold}"
            assert stats.mockMode == True, "应为 mock 模式"

        # 检查 API 路由
        from src.main import app
        routes = [r.path for r in app.routes if hasattr(r, "path")]
        dedupRoute = "/api/v1/signals/dedup/stats"
        assert dedupRoute in routes, f"去重统计路由未注册: {dedupRoute}"

        results.append((
            "去重统计 + API 路由",
            True,
            f"totalSignals={stats.totalSignals}, signalsWithEmbedding={stats.signalsWithEmbedding}, "
            f"threshold={stats.threshold}, route={dedupRoute} registered"
        ))
    except Exception as e:
        import traceback
        results.append(("去重统计 + API 路由", False, f"{str(e)}\n{traceback.format_exc()}"))
        _printResults(results)
        return

    _printResults(results)


def _printResults(results):
    """打印验证结果。"""
    print()
    allOk = True
    for i, (name, ok, detail) in enumerate(results, 1):
        status = "OK" if ok else "FAIL"
        print(f"[{i}/{len(results)}] {name}: {status}")
        if detail:
            print(f"       {detail}")
        if not ok:
            allOk = False

    print()
    print("=" * 70)
    if allOk:
        print("ALL OK — T1.9 信号去重模块验证通过")
    else:
        print("SOME FAILED — 请检查失败项")
    print("=" * 70)


if __name__ == "__main__":
    asyncio.run(main())
