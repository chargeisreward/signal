"""
T1.11 Ingest Worker (Celery) 验证脚本

验证内容：
  1. 模块导入（celery_app, tasks, api.ingest）
  2. Celery 应用配置（broker, backend, beat_schedule）
  3. 任务定义存在（5 个任务）
  4. 任务路由配置
  5. Ingest Worker 单例
  6. API 路由注册
  7. 异步函数执行（ingestTier 直接调用，不通过 broker）
  8. processPending 异步函数执行
  9. 健康检查接口

运行方式：
  cd ~/loopengneering/s3-service
  python3 verify_ingest.py
"""

import os
import sys
import asyncio
import json

# 主机直连 Postgres/Redis 需要设置（Docker 容器名无法解析）
os.environ.setdefault("POSTGRES_HOST", "127.0.0.1")
os.environ.setdefault("REDIS_HOST", "127.0.0.1")
os.environ.setdefault("POSTGRES_USER", "loop")
os.environ.setdefault("POSTGRES_PASSWORD", "change_me_in_production")
os.environ.setdefault("POSTGRES_DB", "loopengneering")

# 确保从项目根目录运行
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def printHeader():
    """打印验证头。"""
    print("=" * 70)
    print("T1.11 Ingest Worker (Celery) 验证")
    print("=" * 70)


def printResult(idx: int, name: str, ok: bool, detail: str = ""):
    """打印单项验证结果。"""
    status = "OK" if ok else "FAIL"
    print(f"[{idx}/9] {name}: {status}")
    if detail:
        for line in detail.strip().split("\n"):
            print(f"       {line}")
    if not ok:
        print(f"       !!! 验证失败 !!!")
    return ok


async def main():
    """主验证流程。"""
    printHeader()
    allOk = True

    # ---- 1. 模块导入 ----
    try:
        from src.celery_app import celeryApp, buildBrokerUrl, buildBackendUrl
        from src.tasks.ingestTasks import (
            ingestTier,
            ingestSource,
            processSource,
            processPending,
            processRawItem,
            _ingestTierAsync,
            _ingestSourceAsync,
            _processSourceAsync,
            _processPendingAsync,
            _processRawItemAsync,
        )
        from src.api.ingest import router as ingestRouter
        from src.workers.ingest_worker import ingestWorker
        ok = True
        detail = "celery_app + tasks + api.ingest + ingestWorker 全部导入成功"
    except Exception as e:
        ok = False
        detail = f"导入失败: {e}"
    allOk &= printResult(1, "模块导入", ok, detail)

    # ---- 2. Celery 应用配置 ----
    try:
        brokerUrl = buildBrokerUrl()
        backendUrl = buildBackendUrl()
        beatSchedule = celeryApp.conf.beat_schedule
        assert "redis://" in brokerUrl, f"broker URL 错误: {brokerUrl}"
        assert "redis://" in backendUrl, f"backend URL 错误: {backendUrl}"
        assert len(beatSchedule) == 4, f"beat schedule 数量错误: {len(beatSchedule)}"
        expectedTasks = {
            "ingest-tier1", "ingest-tier2", "ingest-tier3", "process-pending"
        }
        assert set(beatSchedule.keys()) == expectedTasks, f"beat schedule 键错误: {set(beatSchedule.keys())}"
        ok = True
        detail = (
            f"broker={brokerUrl}\n"
            f"backend={backendUrl}\n"
            f"beat_schedule={list(beatSchedule.keys())}"
        )
    except Exception as e:
        ok = False
        detail = f"配置错误: {e}"
    allOk &= printResult(2, "Celery 应用配置", ok, detail)

    # ---- 3. 任务定义存在 ----
    try:
        tasks = [ingestTier, ingestSource, processSource, processPending, processRawItem]
        for t in tasks:
            assert hasattr(t, "delay"), f"任务 {t} 缺少 delay 方法"
            assert hasattr(t, "apply_async"), f"任务 {t} 缺少 apply_async 方法"
        # 验证任务名称
        expectedNames = {
            "src.tasks.ingestTasks.ingestTier",
            "src.tasks.ingestTasks.ingestSource",
            "src.tasks.ingestTasks.processSource",
            "src.tasks.ingestTasks.processPending",
            "src.tasks.ingestTasks.processRawItem",
        }
        actualNames = {t.name for t in tasks}
        assert actualNames == expectedNames, f"任务名称错误: {actualNames}"
        ok = True
        detail = f"5 个任务全部定义: {sorted(actualNames)}"
    except Exception as e:
        ok = False
        detail = f"任务定义错误: {e}"
    allOk &= printResult(3, "任务定义存在", ok, detail)

    # ---- 4. 任务路由配置 ----
    try:
        routes = celeryApp.conf.task_routes
        assert "src.tasks.ingestTasks.ingestTier" in routes
        assert "src.tasks.ingestTasks.processPending" in routes
        assert routes["src.tasks.ingestTasks.ingestTier"]["queue"] == "ingest"
        assert routes["src.tasks.ingestTasks.processPending"]["queue"] == "process"
        ok = True
        detail = (
            f"ingest 队列: {routes['src.tasks.ingestTasks.ingestTier']}\n"
            f"process 队列: {routes['src.tasks.ingestTasks.processPending']}"
        )
    except Exception as e:
        ok = False
        detail = f"路由配置错误: {e}"
    allOk &= printResult(4, "任务路由配置", ok, detail)

    # ---- 5. Ingest Worker 单例 ----
    try:
        from src.workers.ingest_worker import ingestWorker as w
        assert w.maxConcurrent == 5, f"maxConcurrent 错误: {w.maxConcurrent}"
        assert w.rateLimitPerSecond == 1.0, f"rateLimitPerSecond 错误: {w.rateLimitPerSecond}"
        assert hasattr(w, "ingestSource"), "缺少 ingestSource 方法"
        assert hasattr(w, "ingestByTier"), "缺少 ingestByTier 方法"
        assert hasattr(w, "ingestAll"), "缺少 ingestAll 方法"
        assert hasattr(w, "_saveRawItems"), "缺少 _saveRawItems 方法"
        ok = True
        detail = f"ingestWorker 单例正常, maxConcurrent={w.maxConcurrent}"
    except Exception as e:
        ok = False
        detail = f"Worker 单例错误: {e}"
    allOk &= printResult(5, "Ingest Worker 单例", ok, detail)

    # ---- 6. API 路由注册 ----
    try:
        from src.main import app
        routes = [r.path for r in app.routes]
        expectedRoutes = [
            "/api/v1/ingest/tier/{tier}",
            "/api/v1/ingest/source/{sourceId}",
            "/api/v1/ingest/process/{sourceId}",
            "/api/v1/ingest/process-pending",
            "/api/v1/ingest/raw-item/{rawItemId}",
            "/api/v1/ingest/tasks/{taskId}",
            "/api/v1/ingest/health",
        ]
        missing = [r for r in expectedRoutes if r not in routes]
        assert not missing, f"缺失路由: {missing}"
        ok = True
        detail = f"7 个 ingest 路由全部注册, 总路由数={len(routes)}"
    except Exception as e:
        ok = False
        detail = f"路由注册错误: {e}"
    allOk &= printResult(6, "API 路由注册", ok, detail)

    # ---- 7. 异步执行 ingestTier (Tier 1) ----
    try:
        result = await _ingestTierAsync(1)
        assert "tier" in result, f"结果缺少 tier 字段: {result}"
        assert result["tier"] == 1, f"tier 错误: {result['tier']}"
        assert "sourceCount" in result, "结果缺少 sourceCount"
        assert "totalNew" in result, "结果缺少 totalNew"
        ok = True
        detail = (
            f"tier={result['tier']}, sourceCount={result['sourceCount']}, "
            f"new={result['totalNew']}, skipped={result.get('totalSkipped', 0)}, "
            f"errors={result['totalErrors']}"
        )
    except Exception as e:
        ok = False
        detail = f"ingestTier 执行错误: {e}"
    allOk &= printResult(7, "异步执行 ingestTier(1)", ok, detail)

    # ---- 8. 异步执行 processPending ----
    try:
        result = await _processPendingAsync(limit=10)
        assert "sourceCount" in result, "结果缺少 sourceCount"
        assert "totalProcessed" in result, "结果缺少 totalProcessed"
        ok = True
        detail = (
            f"sourceCount={result['sourceCount']}, "
            f"processed={result['totalProcessed']}, "
            f"extracted={result['totalExtracted']}, "
            f"errors={result.get('totalErrors', 0)}"
        )
    except Exception as e:
        ok = False
        detail = f"processPending 执行错误: {e}"
    allOk &= printResult(8, "异步执行 processPending", ok, detail)

    # ---- 9. 健康检查接口 ----
    try:
        from src.api.ingest import healthCheck
        result = await healthCheck()
        # Redis 可能未连接，但接口应该返回 dict
        assert "status" in result, "结果缺少 status"
        assert "beatScheduleCount" in result, "结果缺少 beatScheduleCount"
        assert result["beatScheduleCount"] == 4, f"beat schedule 数量错误: {result['beatScheduleCount']}"
        ok = True
        detail = (
            f"status={result['status']}, celery={result['celery']}, "
            f"redis={result['redis']}, beatScheduleCount={result['beatScheduleCount']}, "
            f"queues={result['queues']}"
        )
    except Exception as e:
        ok = False
        detail = f"健康检查错误: {e}"
    allOk &= printResult(9, "健康检查接口", ok, detail)

    # ---- 总结 ----
    print()
    print("=" * 70)
    if allOk:
        print("ALL OK — T1.11 Ingest Worker (Celery) 验证通过")
    else:
        print("FAILED — 部分验证未通过，请检查上述 FAIL 项")
    print("=" * 70)
    return 0 if allOk else 1


if __name__ == "__main__":
    rc = asyncio.run(main())
    sys.exit(rc)
