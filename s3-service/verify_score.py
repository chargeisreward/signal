"""
T1.8 Score Engine 验证脚本

验证评分引擎的功能：
  1. 模块导入测试
  2. 评分引擎初始化测试（权重和衰减参数）
  3. 单信号评分测试（6 维评分计算）
  4. 数据库写入测试（scoreAndSave）
  5. 批量评分测试（batchScore）
  6. 高分信号查询测试
  7. 评分统计测试
  8. API 路由注册测试

运行方式：
    cd ~/loopengneering/s3-service
    export POSTGRES_HOST=127.0.0.1
    export POSTGRES_USER=loop
    export POSTGRES_PASSWORD=change_me_in_production
    export POSTGRES_DB=loopengneering
    python3 verify_score.py
"""

import asyncio
import sys
import os
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def printHeader():
    """打印验证脚本头部信息。"""
    print("=" * 70)
    print("T1.8 Score Engine 验证")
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
        from src.core.scoreEngine import scoreEngine, ScoreEngine, ScoreResult
        from src.crud.score import scoreCrud, ScoreCrud
        from src.schemas.score import (
            ScoreResponse, BatchScoreRequest, BatchScoreResult, ScoreStats,
        )

        return True, (
            f"- ScoreEngine: scoreEngine\n"
            f"- ScoreResult: dataclass\n"
            f"- ScoreCrud: scoreCrud\n"
            f"- Schemas: ScoreResponse, BatchScoreRequest, etc."
        )
    except Exception as e:
        return False, f"Import error: {e}"


async def testEngineInit():
    """测试 2: 评分引擎初始化。"""
    try:
        from src.core.scoreEngine import scoreEngine

        # 验证权重
        assert scoreEngine.weightAuthority == 0.25, f"weightAuthority={scoreEngine.weightAuthority}"
        assert scoreEngine.weightFreshness == 0.20, f"weightFreshness={scoreEngine.weightFreshness}"
        assert scoreEngine.weightSpecificity == 0.15
        assert scoreEngine.weightCorroboration == 0.20
        assert scoreEngine.weightConflict == 0.10
        assert scoreEngine.weightExtraction == 0.10

        # 验证权重总和为 1.0
        totalWeight = (
            scoreEngine.weightAuthority
            + scoreEngine.weightFreshness
            + scoreEngine.weightSpecificity
            + scoreEngine.weightCorroboration
            + scoreEngine.weightConflict
            + scoreEngine.weightExtraction
        )
        assert abs(totalWeight - 1.0) < 0.001, f"权重总和={totalWeight}，应为 1.0"

        # 验证衰减参数
        assert scoreEngine.decayTau[1] == 43200, f"Tier1 tau={scoreEngine.decayTau[1]}"
        assert scoreEngine.decayTau[2] == 86400, f"Tier2 tau={scoreEngine.decayTau[2]}"
        assert scoreEngine.decayTau[3] == 21600, f"Tier3 tau={scoreEngine.decayTau[3]}"

        return True, (
            f"- 权重: A={scoreEngine.weightAuthority}, F={scoreEngine.weightFreshness}, "
            f"S={scoreEngine.weightSpecificity}, C={scoreEngine.weightCorroboration}, "
            f"Conf={scoreEngine.weightConflict}, E={scoreEngine.weightExtraction}\n"
            f"- 权重总和: {totalWeight}\n"
            f"- 衰减常数: Tier1={scoreEngine.decayTau[1]}s, Tier2={scoreEngine.decayTau[2]}s, Tier3={scoreEngine.decayTau[3]}s"
        )
    except Exception as e:
        return False, f"Engine init error: {e}"


async def testSingleScore():
    """测试 3: 单信号评分测试。"""
    try:
        from src.core.scoreEngine import scoreEngine
        from src.db.database import asyncSessionFactory
        from src.crud.signal import signalCrud
        from src.db.models import Signal
        from sqlalchemy import select

        # 从数据库获取一条信号
        async with asyncSessionFactory() as db:
            stmt = select(Signal).limit(1)
            result = await db.execute(stmt)
            signal = result.scalar_one_or_none()

            if signal is None:
                return False, "No signals in DB, run verify_extract.py first"

            # 评分
            scoreResult = await scoreEngine.scoreSignal(db, signal)

            # 验证 6 维评分
            assert 0 <= scoreResult.authorityScore <= 100, f"authorityScore={scoreResult.authorityScore}"
            assert 0 <= scoreResult.freshnessScore <= 100, f"freshnessScore={scoreResult.freshnessScore}"
            assert 0 <= scoreResult.specificityScore <= 100, f"specificityScore={scoreResult.specificityScore}"
            assert 0 <= scoreResult.corroborationScore <= 100, f"corroborationScore={scoreResult.corroborationScore}"
            assert 0 <= scoreResult.conflictScore <= 100, f"conflictScore={scoreResult.conflictScore}"
            assert 0 <= scoreResult.extractionScore <= 100, f"extractionScore={scoreResult.extractionScore}"
            assert 0 <= scoreResult.compositeScore <= 100, f"compositeScore={scoreResult.compositeScore}"
            assert 0 <= scoreResult.effectiveWeight <= 100, f"effectiveWeight={scoreResult.effectiveWeight}"

            # 验证综合分计算（手动验证）
            expectedComposite = (
                scoreEngine.weightAuthority * scoreResult.authorityScore
                + scoreEngine.weightFreshness * scoreResult.freshnessScore
                + scoreEngine.weightSpecificity * scoreResult.specificityScore
                + scoreEngine.weightCorroboration * scoreResult.corroborationScore
                + scoreEngine.weightConflict * scoreResult.conflictScore
                + scoreEngine.weightExtraction * scoreResult.extractionScore
            )
            assert abs(scoreResult.compositeScore - expectedComposite) < 0.01, (
                f"compositeScore={scoreResult.compositeScore}, expected={expectedComposite}"
            )

            return True, (
                f"Signal: {signal.signalId[:8]}... (company={signal.company})\n"
                f"  Authority:     {scoreResult.authorityScore:.1f}\n"
                f"  Freshness:     {scoreResult.freshnessScore:.1f}\n"
                f"  Specificity:   {scoreResult.specificityScore:.1f}\n"
                f"  Corroboration: {scoreResult.corroborationScore:.1f}\n"
                f"  Conflict:      {scoreResult.conflictScore:.1f}\n"
                f"  Extraction:    {scoreResult.extractionScore:.1f}\n"
                f"  Composite:     {scoreResult.compositeScore:.1f}\n"
                f"  Effective:     {scoreResult.effectiveWeight:.1f}"
            )
    except Exception as e:
        import traceback
        return False, f"Single score error: {e}\n{traceback.format_exc()}"


async def testScoreAndSave():
    """测试 4: 数据库写入测试。"""
    try:
        from src.core.scoreEngine import scoreEngine
        from src.db.database import asyncSessionFactory
        from src.crud.score import scoreCrud
        from src.crud.signal import signalCrud
        from src.db.models import Signal
        from sqlalchemy import select

        async with asyncSessionFactory() as db:
            # 获取第一条信号
            stmt = select(Signal).limit(1)
            result = await db.execute(stmt)
            signal = result.scalar_one_or_none()

            if signal is None:
                return False, "No signals in DB"

            # 评分并写入
            scoreResult = await scoreEngine.scoreAndSave(db, signal)
            await db.commit()

            # 验证写入
            savedScore = await scoreCrud.getBySignalId(db, signal.signalId)
            assert savedScore is not None, "Score not saved to DB"
            assert abs(savedScore.compositeScore - scoreResult.compositeScore) < 0.01

            return True, (
                f"Signal: {signal.signalId[:8]}...\n"
                f"  Composite: {savedScore.compositeScore:.1f}\n"
                f"  Effective: {savedScore.effectiveWeight:.1f}\n"
                f"  ScoredAt: {savedScore.scoredAt}\n"
                f"  DecayedAt: {savedScore.decayedAt}"
            )
    except Exception as e:
        import traceback
        return False, f"Score and save error: {e}\n{traceback.format_exc()}"


async def testBatchScore():
    """测试 5: 批量评分测试。"""
    try:
        from src.core.scoreEngine import scoreEngine
        from src.db.database import asyncSessionFactory
        from src.crud.score import scoreCrud

        async with asyncSessionFactory() as db:
            # 先删除所有评分，确保有未评分的信号
            from src.db.models import SignalScore
            from sqlalchemy import delete
            await db.execute(delete(SignalScore))
            await db.commit()

            # 批量评分
            result = await scoreEngine.batchScore(db, limit=50)
            await db.commit()

            assert result["scored"] > 0, f"No signals scored, got {result}"
            assert result["errors"] == 0, f"Errors: {result['errors']}"

            return True, (
                f"Processed: {result['processed']}\n"
                f"Scored: {result['scored']}\n"
                f"Errors: {result['errors']}\n"
                f"Avg Composite: {result['avgCompositeScore']}"
            )
    except Exception as e:
        import traceback
        return False, f"Batch score error: {e}\n{traceback.format_exc()}"


async def testHighScoreQuery():
    """测试 6: 高分信号查询测试。"""
    try:
        from src.db.database import asyncSessionFactory
        from src.crud.score import scoreCrud

        async with asyncSessionFactory() as db:
            # 查询高分信号（minScore=0 获取所有）
            allScores = await scoreCrud.getHighScore(db, minScore=0, limit=100)
            assert len(allScores) > 0, "No scores found"

            # 查询高分信号（minScore=70）
            highScores = await scoreCrud.getHighScore(db, minScore=70, limit=100)

            # 验证排序（降序）
            for i in range(1, len(allScores)):
                assert allScores[i-1].compositeScore >= allScores[i].compositeScore, "Not sorted descending"

            return True, (
                f"Total scores: {len(allScores)}\n"
                f"High scores (>=70): {len(highScores)}\n"
                f"Top 3: {[(s.signalId[:8], round(s.compositeScore, 1)) for s in allScores[:3]]}"
            )
    except Exception as e:
        return False, f"High score query error: {e}"


async def testScoreStats():
    """测试 7: 评分统计测试。"""
    try:
        from src.db.database import asyncSessionFactory
        from src.crud.score import scoreCrud

        async with asyncSessionFactory() as db:
            stats = await scoreCrud.getStats(db)

            assert stats["totalScored"] > 0, f"totalScored={stats['totalScored']}"
            assert 0 <= stats["avgComposite"] <= 100
            assert 0 <= stats["avgAuthority"] <= 100
            assert 0 <= stats["avgFreshness"] <= 100

            return True, (
                f"Total scored: {stats['totalScored']}\n"
                f"Avg Composite: {stats['avgComposite']}\n"
                f"Avg Authority: {stats['avgAuthority']}\n"
                f"Avg Freshness: {stats['avgFreshness']}\n"
                f"Avg Specificity: {stats['avgSpecificity']}\n"
                f"Avg Corroboration: {stats['avgCorroboration']}\n"
                f"Avg Conflict: {stats['avgConflict']}\n"
                f"Avg Extraction: {stats['avgExtraction']}\n"
                f"High score count (>=70): {stats['highScoreCount']}"
            )
    except Exception as e:
        return False, f"Score stats error: {e}"


async def testApiRoutes():
    """测试 8: API 路由注册测试。"""
    try:
        from src.main import app

        routes = []
        for route in app.routes:
            if hasattr(route, "path") and "/api/v1/signals" in str(route.path):
                methods = getattr(route, "methods", set())
                routes.append(f"{','.join(sorted(methods))} {route.path}")

        # 验证评分相关路由
        scoreRoutes = [r for r in routes if "score" in r.lower()]
        assert len(scoreRoutes) >= 4, f"Expected >=4 score routes, got {len(scoreRoutes)}"

        return True, (
            f"Signal API routes ({len(routes)} total, {len(scoreRoutes)} score-related):\n"
            + "\n".join(f"  - {r}" for r in routes)
        )
    except Exception as e:
        return False, f"API routes error: {e}"


async def main():
    """主函数：运行所有验证测试。"""
    printHeader()

    tests = [
        ("模块导入", testModuleImport),
        ("引擎初始化", testEngineInit),
        ("单信号评分", testSingleScore),
        ("数据库写入", testScoreAndSave),
        ("批量评分", testBatchScore),
        ("高分信号查询", testHighScoreQuery),
        ("评分统计", testScoreStats),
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
        print("Score Engine (T1.8) 验证通过：")
        print("  - 6 维评分: Authority/Freshness/Specificity/Corroboration/Conflict/Extraction")
        print("  - 综合分: compositeScore = Σ(weight_i × score_i)")
        print("  - 有效权重: effectiveWeight = compositeScore × exp(-Δt/τ)")
        print("  - 数据库写入: signal_scores 表 upsert")
        print("  - 批量评分: 自动评分未评分的信号")
        print("  - 高分查询: GET /api/v1/signals/scores/high?minScore=70")
        print("  - 评分统计: GET /api/v1/signals/scores/stats")
    else:
        print()
        print("失败的测试：")
        for name, passed in results:
            if not passed:
                print(f"  - {name}")

    return 0 if allPassed else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
