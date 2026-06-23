#!/usr/bin/env python3
"""预测验证脚本 — 到达验证日期的预测项用 LLM 评估实际值和准确度。

职责：
  1. 查询待验证预测（status='pending' AND expiresAt <= now）
  2. 对每个预测，拉取预测创建后的相关报告作为上下文
  3. 用 LLM 评估实际结果（actualOutcome）
  4. 计算准确度（方向 0.5 + 幅度 0.3 + 时点 0.2）
  5. 更新 predictions 表：actualOutcome / accuracyScore / status / verifiedAt

状态转换：
  - pending → verified（accuracyScore >= 0.6）
  - pending → falsified（accuracyScore < 0.6）
  - pending → expired（无法获取实际结果且已过期）

用法:
    python3 -m scripts.verify_predictions
    python3 -m scripts.verify_predictions --dry-run
    python3 -m scripts.verify_predictions --min-age-days 0

环境变量:
    AGNISAI_API_KEY — agnisai API 密钥
    FEEDBACK_DB_PATH — SQLite 数据库路径
"""
import argparse
import asyncio
import json
import os
import re
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import httpx
import structlog

# 项目根目录
projectRoot = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, projectRoot)

# 加载 .env 文件
try:
    from dotenv import load_dotenv
    envPath = os.path.expanduser("~/.openclaw/.env")
    if os.path.exists(envPath):
        load_dotenv(envPath)
except ImportError:
    pass

# structlog 配置
structlog.configure(
    processors=[
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.add_log_level,
        structlog.processors.JSONRenderer(),
    ],
)
logger = structlog.get_logger(__name__)

# agnisai API 配置
AGNISAI_API_BASE = "https://apihub.agnes-ai.com/v1"
AGNISAI_MODEL = "agnes-2.0-flash"
AGNISAI_TIMEOUT = 90

# SQLite 配置
SQLITE_DB_PATH = os.environ.get(
    "FEEDBACK_DB_PATH",
    os.path.join(projectRoot, "report_engine/data/reports.db"),
)

# 准确度阈值
ACCURACY_THRESHOLD = 0.6


# =============================================================================
# LLM 调用
# =============================================================================
async def callAgnisai(
    systemPrompt: str,
    userPrompt: str,
    apiKey: str,
    maxTokens: int = 2000,
) -> str:
    """调用 agnisai API（OpenAI 兼容格式）。

    Args:
        systemPrompt: 系统提示词
        userPrompt: 用户提示词
        apiKey: agnisai API Key
        maxTokens: 最大输出 token 数

    Returns:
        str: LLM 返回的文本
    """
    headers = {
        "Authorization": f"Bearer {apiKey}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": AGNISAI_MODEL,
        "messages": [
            {"role": "system", "content": systemPrompt},
            {"role": "user", "content": userPrompt},
        ],
        "max_tokens": maxTokens,
        "temperature": 0.2,
    }

    async with httpx.AsyncClient(timeout=AGNISAI_TIMEOUT) as client:
        response = await client.post(
            f"{AGNISAI_API_BASE}/chat/completions",
            json=payload,
            headers=headers,
        )
        response.raise_for_status()
        data = response.json()
        return data["choices"][0]["message"]["content"]


# =============================================================================
# 数据库操作
# =============================================================================
def findPendingPredictionsForVerification(minAgeDays: int = 0) -> List[Dict[str, Any]]:
    """查询到达验证日期的待验证预测。

    筛选条件：
      - status = 'pending'
      - expiresAt <= now（已到达或超过验证日期）

    Args:
        minAgeDays: 最小年龄（天），默认 0（到达验证日期即可）

    Returns:
        List[Dict]: 待验证预测列表
    """
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=minAgeDays)
    nowIso = now.isoformat()
    cutoffIso = cutoff.isoformat()

    conn = sqlite3.connect(SQLITE_DB_PATH)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute(
        """
        SELECT * FROM predictions
        WHERE status = 'pending'
          AND expiresAt <= ?
          AND createdAt <= ?
        ORDER BY expiresAt ASC
        """,
        (nowIso, cutoffIso),
    )
    rows = [dict(row) for row in cursor.fetchall()]
    conn.close()

    logger.info("found_pending_for_verification", count=len(rows))
    return rows


def fetchReportsSincePrediction(createdAt: str, limit: int = 10) -> List[Dict[str, Any]]:
    """拉取预测创建后的相关报告作为验证上下文。

    Args:
        createdAt: 预测创建时间（ISO 格式）
        limit: 最多拉取的报告数

    Returns:
        List[Dict]: 报告列表（含 title/markdown/generatedAt）
    """
    conn = sqlite3.connect(SQLITE_DB_PATH)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute(
        """
        SELECT reportId, reportType, title, markdown, generatedAt
        FROM reports
        WHERE generatedAt >= ?
          AND reportType IN ('incremental_analysis', 'daily_analysis', 'weekly_report', 'biweekly_report', 'monthly_report')
        ORDER BY generatedAt DESC
        LIMIT ?
        """,
        (createdAt, limit),
    )
    rows = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return rows


def updatePredictionVerification(
    predictionId: str,
    status: str,
    actualOutcome: Dict[str, Any],
    accuracyScore: float,
    verifiedAt: str,
) -> bool:
    """更新预测项的验证结果。

    Args:
        predictionId: 预测 ID
        status: 新状态（verified/falsified/expired）
        actualOutcome: 实际结果字典
        accuracyScore: 准确度分数（0-1）
        verifiedAt: 验证时间（ISO 格式）

    Returns:
        bool: 是否成功更新
    """
    conn = sqlite3.connect(SQLITE_DB_PATH)
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            UPDATE predictions
            SET status = ?,
                accuracyScore = ?,
                actualOutcome = ?,
                verifiedAt = ?
            WHERE predictionId = ? AND status = 'pending'
            """,
            (
                status,
                accuracyScore,
                json.dumps(actualOutcome, ensure_ascii=False),
                verifiedAt,
                predictionId,
            ),
        )
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


def markExpiredPredictions() -> int:
    """将超过验证日期 30 天仍未验证的预测标记为 expired。

    Returns:
        int: 标记为 expired 的预测数
    """
    now = datetime.now(timezone.utc)
    expiredCutoff = (now - timedelta(days=30)).isoformat()

    conn = sqlite3.connect(SQLITE_DB_PATH)
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            UPDATE predictions
            SET status = 'expired',
                verifiedAt = ?
            WHERE status = 'pending'
              AND expiresAt <= ?
            """,
            (now.isoformat(), expiredCutoff),
        )
        conn.commit()
        return cursor.rowcount
    finally:
        conn.close()


# =============================================================================
# 财报数据验证（company_impact 类型优先）
# =============================================================================
def verifyWithEarningsData(prediction: Dict[str, Any]) -> Dict[str, Any]:
    """用财报数据验证 company_impact 类型的预测。

    从 earnings_calendar 表查询该公司最近一次已发布的财报，
    用 actualGrowth 验证预测的 direction。

    Args:
        prediction: 预测项字典（需包含 prediction 文本）

    Returns:
        Dict: 验证结果（含 status/actualOutcome/accuracyScore）。
              如果无法用财报验证（无匹配公司或无财报数据），返回 {"verified": False}
    """
    predText = prediction.get("prediction", "")
    if not predText:
        return {"verified": False, "reason": "无预测文本"}

    # 从预测文本中识别公司名称
    monitoredCompanies = [
        "NVIDIA", "AMD", "Intel", "TSMC", "Micron",
        "Google", "Microsoft", "Meta", "Amazon",
        "英伟达", "台积电", "美光",
    ]

    matchedCompany = None
    for company in monitoredCompanies:
        if company.lower() in predText.lower():
            # 标准化公司名称
            companyMap = {
                "英伟达": "NVIDIA", "台积电": "TSMC", "美光": "Micron",
            }
            matchedCompany = companyMap.get(company, company)
            break

    if not matchedCompany:
        return {"verified": False, "reason": "预测文本中未识别到监控公司"}

    # 查询该公司最近一次已发布的财报
    try:
        # 导入 fetch_earnings_calendar 模块的查询函数
        sys.path.insert(0, projectRoot)
        from scripts.fetch_earnings_calendar import getRecentEarningsForCompany

        earnings = getRecentEarningsForCompany(matchedCompany, days=180)
        if not earnings:
            return {"verified": False, "reason": f"{matchedCompany} 无已发布的财报数据"}

        actualGrowth = earnings.get("actualGrowth")
        if actualGrowth is None:
            return {"verified": False, "reason": f"{matchedCompany} 财报无增长率数据"}

        # 判断实际方向
        if actualGrowth > 5:
            actualDirection = "up"
        elif actualGrowth < -5:
            actualDirection = "down"
        else:
            actualDirection = "flat"

        # 比较预测方向与实际方向
        predictedDirection = prediction.get("direction", "")
        directionMatch = False
        if predictedDirection == "up" and actualDirection == "up":
            directionMatch = True
        elif predictedDirection == "down" and actualDirection == "down":
            directionMatch = True
        elif predictedDirection == "flat" and actualDirection == "flat":
            directionMatch = True

        # 计算准确度（方向 0.5 + 幅度 0.3 + 时点 0.2）
        # 幅度匹配：预测值与实际值在 ±50% 范围内
        predictedValue = prediction.get("predictedValue", "")
        magnitudeMatch = False
        if predictedValue and actualGrowth is not None:
            # 尝试从预测值中提取数字
            import re
            numbers = re.findall(r"[\d.]+", predictedValue)
            if numbers:
                try:
                    predNum = float(numbers[0])
                    # 如果预测值是百分比，直接比较
                    if "%" in predictedValue or predNum < 100:
                        if abs(predNum - actualGrowth) <= predNum * 0.5:
                            magnitudeMatch = True
                except ValueError:
                    pass

        # 时点匹配：财报日期在预测时点的合理范围内（±1 个季度）
        timingMatch = True  # 简化处理，财报已发布即视为时点匹配

        directionScore = 1.0 if directionMatch else 0.0
        magnitudeScore = 1.0 if magnitudeMatch else 0.0
        timingScore = 1.0 if timingMatch else 0.0
        accuracyScore = directionScore * 0.5 + magnitudeScore * 0.3 + timingScore * 0.2

        # 确定状态
        if accuracyScore >= ACCURACY_THRESHOLD:
            status = "verified"
        else:
            status = "falsified"

        return {
            "verified": True,
            "status": status,
            "actualOutcome": {
                "actual": f"{matchedCompany} 财报显示增长率 {actualGrowth}%",
                "actualDirection": actualDirection,
                "actualMagnitude": f"{actualGrowth}%",
                "actualTiming": earnings.get("reportDate", ""),
                "reasoning": f"财报数据验证：预测方向={predictedDirection}，实际方向={actualDirection}，方向匹配={directionMatch}",
                "earningsSource": "financial_report",
                "earningsDate": earnings.get("reportDate", ""),
            },
            "accuracyScore": round(accuracyScore, 3),
            "directionScore": directionScore,
            "magnitudeScore": magnitudeScore,
            "timingScore": timingScore,
            "llmConfidence": 0.9,  # 财报数据验证置信度高
        }

    except Exception as e:
        logger.error("earnings_verification_failed", error=str(e), company=matchedCompany)
        return {"verified": False, "reason": f"财报验证异常: {e}"}


# =============================================================================
# LLM 验证
# =============================================================================
VERIFICATION_SYSTEM_PROMPT = """你是一位 AI 算力产业分析师。你的任务是验证之前提出的预测项是否已经发生或被反驳。

你会收到：
1. 原始预测项（预测内容、方向、预测时点、验证方式）
2. 预测创建后至今的相关报告摘要

请基于报告内容判断预测的实际结果，返回 JSON：
{
  "actualOutcome": "实际结果的简短描述（如已发生/未发生/部分发生/相反）",
  "actualDirection": "实际方向（up/down/flat/shortage/oversupply/transition，与预测方向对应）",
  "actualMagnitude": "实际幅度（如 +30%、-15%、未发生=0%）",
  "actualTiming": "实际发生时点（如 2026 Q3、未发生）",
  "directionMatch": true/false,
  "magnitudeMatch": true/false,
  "timingMatch": true/false,
  "confidence": 0.0-1.0,
  "reasoning": "判断依据的简短说明"
}

判断规则：
- directionMatch: 实际方向与预测方向一致（如预测 up，实际也是 up → true）
- magnitudeMatch: 实际幅度在预测幅度的合理范围内（±50%）
- timingMatch: 实际发生时点在预测时点的合理范围内（±1 个季度）
- 如果报告中没有相关信息，actualDirection 设为 "unknown"，所有 match 设为 false，confidence 设为 0
- 只返回 JSON，不要其他文字"""


async def verifyPredictionWithLlm(
    prediction: Dict[str, Any],
    apiKey: str,
) -> Dict[str, Any]:
    """用 LLM 验证单个预测项。

    增强功能：
    - company_impact 类型优先用财报数据验证
    - 财报验证失败则回退到 LLM + 报告上下文验证

    Args:
        prediction: 预测项字典
        apiKey: agnisai API Key

    Returns:
        Dict: 验证结果（含 actualOutcome/accuracyScore/status）
    """
    predictionId = prediction.get("predictionId", "unknown")
    createdAt = prediction.get("createdAt", "")

    # 优先用财报数据验证 company_impact 类型
    if prediction.get("type") == "company_impact":
        earningsResult = verifyWithEarningsData(prediction)
        if earningsResult.get("verified"):
            logger.info(
                "prediction_verified_by_earnings",
                predictionId=predictionId,
                status=earningsResult.get("status"),
                accuracy=earningsResult.get("accuracyScore"),
            )
            return earningsResult
        # 财报验证失败，回退到 LLM 验证
        logger.info(
            "earnings_verification_skipped",
            predictionId=predictionId,
            reason=earningsResult.get("reason", "未知"),
        )

    # 拉取预测创建后的报告作为上下文
    reports = fetchReportsSincePrediction(createdAt, limit=10)

    if not reports:
        # 没有后续报告，无法验证
        return {
            "status": "pending",
            "actualOutcome": {"actual": "无后续报告数据", "reasoning": "预测创建后无新报告"},
            "accuracyScore": 0.0,
            "reason": "无后续报告",
        }

    # 构造报告上下文（截取每份报告的前 1500 字符）
    reportsContext = []
    for r in reports[:5]:
        md = r.get("markdown", "")[:1500]
        reportsContext.append(f"### {r.get('title', '')} ({r.get('generatedAt', '')})\n{md}")
    reportsText = "\n\n---\n\n".join(reportsContext)

    # 构造用户提示
    userPrompt = f"""## 原始预测项
- 预测内容: {prediction.get('prediction', '')}
- 预测方向: {prediction.get('direction', '')}
- 预测时点: {prediction.get('predictedTiming', '')}
- 验证方式: {prediction.get('verificationMethod', '')}
- 预测创建时间: {createdAt}
- 预测过期时间: {prediction.get('expiresAt', '')}

## 预测创建后的相关报告（共 {len(reports)} 份，取最近 5 份）
{reportsText}

请基于上述报告内容，验证预测项的实际结果。"""

    # 调用 LLM
    try:
        response = await callAgnisai(
            systemPrompt=VERIFICATION_SYSTEM_PROMPT,
            userPrompt=userPrompt,
            apiKey=apiKey,
            maxTokens=1500,
        )
    except Exception as e:
        logger.error("llm_call_failed", predictionId=predictionId, error=str(e))
        return {
            "status": "pending",
            "actualOutcome": {"actual": "LLM 调用失败", "error": str(e)},
            "accuracyScore": 0.0,
            "reason": f"LLM 调用失败: {e}",
        }

    # 解析 LLM 返回的 JSON
    try:
        # 移除可能的 markdown 代码块标记
        response = response.strip()
        if response.startswith("```"):
            response = re.sub(r"^```(?:json)?\s*", "", response)
            response = re.sub(r"\s*```$", "", response)
        result = json.loads(response)
    except json.JSONDecodeError as e:
        logger.error("llm_response_parse_failed", predictionId=predictionId, response=response[:200])
        return {
            "status": "pending",
            "actualOutcome": {"actual": "LLM 返回解析失败", "raw": response[:200]},
            "accuracyScore": 0.0,
            "reason": f"JSON 解析失败: {e}",
        }

    # 计算准确度（方向 0.5 + 幅度 0.3 + 时点 0.2）
    directionScore = 1.0 if result.get("directionMatch") else 0.0
    magnitudeScore = 1.0 if result.get("magnitudeMatch") else 0.0
    timingScore = 1.0 if result.get("timingMatch") else 0.0
    accuracyScore = directionScore * 0.5 + magnitudeScore * 0.3 + timingScore * 0.2

    # 确定状态
    llmConfidence = float(result.get("confidence", 0))
    if llmConfidence < 0.3:
        # LLM 信心不足，暂不验证
        status = "pending"
    elif accuracyScore >= ACCURACY_THRESHOLD:
        status = "verified"
    else:
        status = "falsified"

    return {
        "status": status,
        "actualOutcome": {
            "actual": result.get("actualOutcome", ""),
            "actualDirection": result.get("actualDirection", ""),
            "actualMagnitude": result.get("actualMagnitude", ""),
            "actualTiming": result.get("actualTiming", ""),
            "reasoning": result.get("reasoning", ""),
        },
        "accuracyScore": round(accuracyScore, 3),
        "directionScore": directionScore,
        "magnitudeScore": magnitudeScore,
        "timingScore": timingScore,
        "llmConfidence": llmConfidence,
    }


# =============================================================================
# 主流程
# =============================================================================
async def runVerification(dryRun: bool = False, minAgeDays: int = 0) -> Dict[str, Any]:
    """执行预测验证流程。

    Args:
        dryRun: 干跑模式（不写入数据库）
        minAgeDays: 最小年龄（天）

    Returns:
        Dict: 验证汇总
    """
    apiKey = os.environ.get("AGNISAI_API_KEY")
    if not apiKey:
        print("错误：未设置 AGNISAI_API_KEY 环境变量")
        return {"error": "missing_api_key"}

    print(f"\n{'=' * 60}")
    print(f"预测验证引擎")
    print(f"{'=' * 60}")
    print(f"模式: {'干跑（不写入数据库）' if dryRun else '正式（写入数据库）'}")
    print(f"最小年龄: {minAgeDays} 天")

    # Step 1: 标记长期过期的预测为 expired
    if not dryRun:
        expiredCount = markExpiredPredictions()
        if expiredCount > 0:
            print(f"\n标记 {expiredCount} 个长期过期预测为 expired")

    # Step 2: 查询待验证预测
    predictions = findPendingPredictionsForVerification(minAgeDays=minAgeDays)
    print(f"\n找到 {len(predictions)} 个待验证预测")

    if not predictions:
        print("无待验证预测，退出")
        return {"total": 0, "verified": 0, "falsified": 0, "skipped": 0}

    # Step 3: 逐个验证
    summary = {
        "total": len(predictions),
        "verified": 0,
        "falsified": 0,
        "skipped": 0,
        "errors": 0,
        "results": [],
    }

    for i, pred in enumerate(predictions, 1):
        predictionId = pred.get("predictionId", "unknown")
        predText = pred.get("prediction", "")[:60]
        print(f"\n[{i}/{len(predictions)}] 验证: {predictionId}")
        print(f"  预测: {predText}...")

        try:
            result = await verifyPredictionWithLlm(pred, apiKey)
            status = result.get("status", "pending")
            accuracy = result.get("accuracyScore", 0.0)

            if status == "verified":
                summary["verified"] += 1
                print(f"  结果: ✓ 已验证 (准确度: {accuracy:.1%})")
            elif status == "falsified":
                summary["falsified"] += 1
                print(f"  结果: ✗ 已证伪 (准确度: {accuracy:.1%})")
            else:
                summary["skipped"] += 1
                print(f"  结果: - 跳过 ({result.get('reason', '未知原因')})")

            actual = result.get("actualOutcome", {}).get("actual", "")
            print(f"  实际: {actual[:80]}")

            # 写入数据库
            if not dryRun and status in ("verified", "falsified"):
                verifiedAt = datetime.now(timezone.utc).isoformat()
                updated = updatePredictionVerification(
                    predictionId=predictionId,
                    status=status,
                    actualOutcome=result.get("actualOutcome", {}),
                    accuracyScore=accuracy,
                    verifiedAt=verifiedAt,
                )
                if updated:
                    print(f"  数据库: 已更新")
                else:
                    print(f"  数据库: 更新失败（可能已被其他进程处理）")

            summary["results"].append({
                "predictionId": predictionId,
                "status": status,
                "accuracyScore": accuracy,
                "actualOutcome": result.get("actualOutcome", {}),
            })

        except Exception as e:
            summary["errors"] += 1
            print(f"  错误: {e}")
            logger.exception("verification_failed", predictionId=predictionId, error=str(e))

    # 汇总
    print(f"\n{'=' * 60}")
    print(f"验证汇总")
    print(f"{'=' * 60}")
    print(f"总数: {summary['total']}")
    print(f"  已验证: {summary['verified']}")
    print(f"  已证伪: {summary['falsified']}")
    print(f"  跳过: {summary['skipped']}")
    print(f"  错误: {summary['errors']}")
    print(f"{'=' * 60}\n")

    # 验证完成后触发反馈分发（路径A：即时触发，仅信源通道）
    if not dryRun and (summary["verified"] > 0 or summary["falsified"] > 0):
        print("触发反馈分发（信源权重调整）...")
        try:
            from feedback.feedback_dispatcher import FeedbackDispatcher, CHANNEL_SOURCE
            dispatcher = FeedbackDispatcher(
                dryRun=False,
                channels=[CHANNEL_SOURCE],
            )
            dispatchResult = dispatcher.dispatch()
            print(
                f"  分发完成: dispatchId={dispatchResult.dispatchId}, "
                f"成功通道={dispatchResult.successChannels}"
            )
            summary["feedbackDispatch"] = dispatchResult.toDict()
        except Exception as e:
            print(f"  反馈分发失败: {e}")
            logger.error("feedback_dispatch_failed", error=str(e))

    return summary


# =============================================================================
# CLI 入口
# =============================================================================
def main():
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="预测验证引擎 — 验证到达验证日期的预测项")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="干跑模式（不写入数据库）",
    )
    parser.add_argument(
        "--min-age-days",
        type=int,
        default=0,
        help="待验证预测的最小年龄（天，默认 0=到达验证日期即可）",
    )
    args = parser.parse_args()

    summary = asyncio.run(runVerification(
        dryRun=args.dry_run,
        minAgeDays=args.min_age_days,
    ))

    if args.dry_run:
        print("\n（干跑模式，未写入数据库）")


if __name__ == "__main__":
    main()
