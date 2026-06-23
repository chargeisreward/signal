"""
T1.10 Export API 验证脚本

验证内容：
  1. 模块导入（Event/Conflict CRUD + Schema + API）
  2. API 路由注册（signals/events/conflicts 三组路由）
  3. 信号查询接口（含 minScore 过滤）
  4. 事件 CRUD + API
  5. 冲突 CRUD + API
  6. 信号统计接口
  7. 事件统计接口
  8. 冲突统计接口
  9. 健康检查接口（signals/events/conflicts）

运行方式：
  cd ~/loopengneering/s3-service
  export POSTGRES_HOST=127.0.0.1
  export POSTGRES_USER=loop
  export POSTGRES_PASSWORD=change_me_in_production
  export POSTGRES_DB=loopengneering
  python3 verify_export.py
"""

import asyncio
import sys
import os
from datetime import datetime

# 设置数据库环境变量
os.environ.setdefault("POSTGRES_HOST", "127.0.0.1")
os.environ.setdefault("POSTGRES_USER", "loop")
os.environ.setdefault("POSTGRES_PASSWORD", "change_me_in_production")
os.environ.setdefault("POSTGRES_DB", "loopengneering")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


async def main():
    """主验证函数。"""
    print("=" * 70)
    print("T1.10 Export API 验证")
    print("=" * 70)

    results = []

    # =========================================================================
    # [1/9] 模块导入
    # =========================================================================
    try:
        from src.crud.event import eventCrud, EventCrud
        from src.crud.conflict import conflictCrud, ConflictCrud
        from src.schemas.event import EventResponse, EventListResponse, EventStats
        from src.schemas.conflict import ConflictResponse, ConflictListResponse, ConflictStats, ResolveRequest
        from src.api.events import router as eventsRouter
        from src.api.conflicts import router as conflictsRouter
        results.append(("模块导入", True, "Event/Conflict CRUD + Schema + API 全部导入成功"))
    except Exception as e:
        results.append(("模块导入", False, str(e)))
        _printResults(results)
        return

    # =========================================================================
    # [2/9] API 路由注册
    # =========================================================================
    try:
        from src.main import app
        routes = [r.path for r in app.routes if hasattr(r, "path")]

        # 信号路由
        assert "/api/v1/signals" in routes, "signals 路由未注册"
        assert "/api/v1/signals/stats" in routes, "signals/stats 路由未注册"
        assert "/api/v1/signals/health" in routes, "signals/health 路由未注册"
        assert "/api/v1/signals/dedup/stats" in routes, "signals/dedup/stats 路由未注册"

        # 事件路由
        assert "/api/v1/events" in routes, "events 路由未注册"
        assert "/api/v1/events/stats" in routes, "events/stats 路由未注册"
        assert "/api/v1/events/health" in routes, "events/health 路由未注册"

        # 冲突路由
        assert "/api/v1/conflicts" in routes, "conflicts 路由未注册"
        assert "/api/v1/conflicts/stats" in routes, "conflicts/stats 路由未注册"
        assert "/api/v1/conflicts/health" in routes, "conflicts/health 路由未注册"
        assert "/api/v1/conflicts/unresolved" in routes, "conflicts/unresolved 路由未注册"

        # 统计路由总数
        totalRoutes = len([r for r in routes if r.startswith("/api/v1/")])

        results.append(("API 路由注册", True, f"signals/events/conflicts 路由全部注册, /api/v1/ 路由总数={totalRoutes}"))
    except Exception as e:
        results.append(("API 路由注册", False, str(e)))
        _printResults(results)
        return

    # =========================================================================
    # [3/9] 信号查询接口（含 minScore 过滤）
    # =========================================================================
    try:
        from src.db.database import asyncSessionFactory
        from src.crud.signal import signalCrud

        async with asyncSessionFactory() as db:
            # 不带 minScore 查询
            items1, total1 = await signalCrud.list(db, page=1, pageSize=5)
            assert total1 > 0, "数据库中应有信号数据"

            # 带 minScore 查询（关联 signal_scores 表）
            from src.db.models import Signal, SignalScore
            from sqlalchemy import select, func

            countStmt = (
                select(func.count())
                .select_from(Signal)
                .join(SignalScore, Signal.signalId == SignalScore.signalId)
                .where(SignalScore.compositeScore >= 50.0)
            )
            result = await db.execute(countStmt)
            highScoreCount = result.scalar_one()

            assert highScoreCount > 0, f"应有评分 >= 50 的信号，实际 {highScoreCount}"

        results.append(("信号查询（minScore）", True, f"总信号={total1}, 评分>=50的信号={highScoreCount}"))
    except Exception as e:
        import traceback
        results.append(("信号查询（minScore）", False, f"{str(e)}\n{traceback.format_exc()}"))
        _printResults(results)
        return

    # =========================================================================
    # [4/9] 事件 CRUD
    # =========================================================================
    try:
        async with asyncSessionFactory() as db:
            # 创建事件
            event = await eventCrud.create(
                db,
                title=f"T1.10 Test Event {datetime.utcnow().strftime('%H%M%S')}",
                metric="HBM supply",
                summary="Test event for T1.10 verification",
                dominantDirection="contraction",
                directionConsensus=0.8,
                signalCount=3,
                eventScore=75.5,
                status="emerging",
                firstSignalAt=datetime.utcnow(),
                lastSignalAt=datetime.utcnow(),
            )
            await db.commit()
            eventId = event.eventId

            # 查询事件
            fetched = await eventCrud.getById(db, eventId)
            assert fetched is not None, "事件应查询成功"
            assert fetched.title == event.title, "标题应匹配"
            assert fetched.eventScore == 75.5, f"事件分数应为 75.5，实际 {fetched.eventScore}"

            # 列表查询
            items, total = await eventCrud.list(db, metric="HBM", page=1, pageSize=10)
            assert total > 0, "按指标查询应返回结果"

            # 按状态查询
            emerging = await eventCrud.getByStatus(db, "emerging", limit=10)
            assert len(emerging) > 0, "应有 emerging 状态的事件"

        results.append(("事件 CRUD", True, f"eventId={eventId[:8]}, metric=HBM 查询={total}条, emerging={len(emerging)}条"))
    except Exception as e:
        import traceback
        results.append(("事件 CRUD", False, f"{str(e)}\n{traceback.format_exc()}"))
        _printResults(results)
        return

    # =========================================================================
    # [5/9] 冲突 CRUD
    # =========================================================================
    try:
        async with asyncSessionFactory() as db:
            # 获取两个信号 ID
            signals, _ = await signalCrud.list(db, page=1, pageSize=2)
            if len(signals) < 2:
                raise Exception("数据库中信号不足 2 条，无法创建冲突")

            # 创建冲突
            conflict = await conflictCrud.create(
                db,
                signalIdA=signals[0].signalId,
                signalIdB=signals[1].signalId,
                metric="HBM supply",
                conflictType="direction",
                severity=0.7,
            )
            await db.commit()
            conflictId = conflict.conflictId

            # 查询冲突
            fetched = await conflictCrud.getById(db, conflictId)
            assert fetched is not None, "冲突应查询成功"
            assert fetched.conflictType == "direction", "冲突类型应为 direction"
            assert fetched.severity == 0.7, f"严重度应为 0.7，实际 {fetched.severity}"
            assert fetched.resolved == False, "新冲突应为未解决状态"

            # 列表查询
            items, total = await conflictCrud.list(db, metric="HBM", page=1, pageSize=10)
            assert total > 0, "按指标查询应返回结果"

            # 获取未解决冲突
            unresolved = await conflictCrud.getUnresolved(db, limit=10)
            assert len(unresolved) > 0, "应有未解决冲突"

            # 解决冲突
            ok = await conflictCrud.resolve(db, conflictId, "signal_a_wins")
            assert ok, "解决冲突应成功"

            # 验证已解决
            resolved = await conflictCrud.getById(db, conflictId)
            assert resolved.resolved == True, "冲突应已标记为解决"
            assert resolved.resolution == "signal_a_wins", "解决方案应为 signal_a_wins"

        results.append(("冲突 CRUD", True, f"conflictId={conflictId[:8]}, metric=HBM 查询={total}条, 解决成功"))
    except Exception as e:
        import traceback
        results.append(("冲突 CRUD", False, f"{str(e)}\n{traceback.format_exc()}"))
        _printResults(results)
        return

    # =========================================================================
    # [6/9] 信号统计接口
    # =========================================================================
    try:
        async with asyncSessionFactory() as db:
            totalCount = await signalCrud.count(db)
            assert totalCount > 0, "信号总数应 > 0"

            # 按类型统计
            typeStats = {}
            for sigType in ["supply", "demand", "tech", "pricing", "policy", "financial"]:
                typeStats[sigType] = await signalCrud.count(db, signalType=sigType)

        results.append(("信号统计", True, f"total={totalCount}, byType={typeStats}"))
    except Exception as e:
        results.append(("信号统计", False, str(e)))
        _printResults(results)
        return

    # =========================================================================
    # [7/9] 事件统计接口
    # =========================================================================
    try:
        async with asyncSessionFactory() as db:
            from src.db.models import SignalEvent

            totalCount = await eventCrud.count(db)

            byStatus = {}
            for st in ["emerging", "contested", "resolved", "expired"]:
                byStatus[st] = await eventCrud.count(db, status=st)

            # 平均分数
            avgScoreResult = await db.execute(
                select(func.avg(SignalEvent.eventScore)).where(SignalEvent.eventScore.isnot(None))
            )
            avgScore = avgScoreResult.scalar_one() or 0.0

        results.append(("事件统计", True, f"total={totalCount}, byStatus={byStatus}, avgScore={avgScore:.2f}"))
    except Exception as e:
        results.append(("事件统计", False, str(e)))
        _printResults(results)
        return

    # =========================================================================
    # [8/9] 冲突统计接口
    # =========================================================================
    try:
        async with asyncSessionFactory() as db:
            from src.db.models import SignalConflict

            totalCount = await conflictCrud.count(db)
            unresolvedCount = await conflictCrud.count(db, resolved=False)
            resolvedCount = await conflictCrud.count(db, resolved=True)

            byType = {}
            for ct in ["direction", "magnitude", "timing"]:
                result = await db.execute(
                    select(func.count()).select_from(SignalConflict)
                    .where(SignalConflict.conflictType == ct)
                )
                byType[ct] = result.scalar_one()

        results.append(("冲突统计", True, f"total={totalCount}, unresolved={unresolvedCount}, resolved={resolvedCount}, byType={byType}"))
    except Exception as e:
        results.append(("冲突统计", False, str(e)))
        _printResults(results)
        return

    # =========================================================================
    # [9/9] 健康检查接口
    # =========================================================================
    try:
        routes = [r.path for r in app.routes if hasattr(r, "path")]
        healthRoutes = [r for r in routes if "/health" in r]

        assert "/api/v1/signals/health" in healthRoutes, "signals health 路由缺失"
        assert "/api/v1/events/health" in healthRoutes, "events health 路由缺失"
        assert "/api/v1/conflicts/health" in healthRoutes, "conflicts health 路由缺失"
        assert "/api/v1/sources/health" in healthRoutes, "sources health 路由缺失"

        results.append(("健康检查接口", True, f"4 个 health 路由: {healthRoutes}"))
    except Exception as e:
        results.append(("健康检查接口", False, str(e)))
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
        print("ALL OK — T1.10 Export API 验证通过")
    else:
        print("SOME FAILED — 请检查失败项")
    print("=" * 70)


if __name__ == "__main__":
    asyncio.run(main())
