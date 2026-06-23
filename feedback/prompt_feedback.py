"""
Prompt 反馈通道（→ Layer 3）

基于推理错误模式报告迭代 prompt 版本，通过 A/B 测试验证改进效果。

A/B 测试规则：
    - 新版本 prompt 上线时分配 20% 流量进行 A/B 测试
    - 准确率提升 > 5% 且样本 ≥ 10：激活新版本（全量切换）
    - 准确率下降 > 3% 且样本 ≥ 10：废弃新版本（回滚）
    - 其他情况：继续测试

数据流：
    1. 从 reasoning_error_patterns 表获取错误模式
    2. 基于错误模式生成 prompt 改进建议
    3. 创建 A/B 测试记录
    4. 评估 A/B 测试结果
    5. 根据评估结果激活或废弃 prompt
    6. 记录到 feedback_records 表
"""

import json
import os
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from feedback.db import getFeedbackDb, dumpsJson, loadsJson

import structlog

logger = structlog.get_logger(__name__)


# =============================================================================
# 常量
# =============================================================================

# Prompt 类型
PROMPT_TYPE_SUPPLY_DEMAND = "supply_demand"
PROMPT_TYPE_TECH_ROADMAP = "tech_roadmap"
PROMPT_TYPE_IMPACT = "impact"
PROMPT_TYPE_COMPANY = "company"

VALID_PROMPT_TYPES = {
    PROMPT_TYPE_SUPPLY_DEMAND,
    PROMPT_TYPE_TECH_ROADMAP,
    PROMPT_TYPE_IMPACT,
    PROMPT_TYPE_COMPANY,
}

# A/B 测试结果状态
RESULT_CONTINUE = "continue"
RESULT_ACTIVATED = "activated"
RESULT_DEPRECATED = "deprecated"
RESULT_INSUFFICIENT = "insufficient"

VALID_RESULTS = {
    RESULT_CONTINUE,
    RESULT_ACTIVATED,
    RESULT_DEPRECATED,
    RESULT_INSUFFICIENT,
}

# 默认流量分配
DEFAULT_TRAFFIC_SPLIT = 0.2

# 激活/废弃阈值
ACTIVATION_IMPROVEMENT = 0.05  # 准确率提升 > 5% 激活
DEPRECATION_DROP = 0.03  # 准确率下降 > 3% 废弃
MIN_SAMPLE_SIZE = 10  # 最小样本量

# 反馈类型
FEEDBACK_TYPE = "prompt"
TARGET_SYSTEM = "layer3"
ACTION_PROMPT_ITERATE = "prompt_iterate"

# 错误类型到 prompt 改进建议的映射
ERROR_TYPE_SUGGESTIONS = {
    "direction": [
        "在 prompt 中增加方向判断的明确指引",
        "要求模型列出支持方向判断的关键证据",
        "增加反向思考环节，验证方向判断的稳健性",
    ],
    "magnitude_over": [
        "在 prompt 中强调保守估计幅度",
        "要求模型提供幅度的上下界区间",
        "增加幅度高估的历史案例作为参考",
    ],
    "magnitude_under": [
        "在 prompt 中鼓励更充分的幅度估计",
        "要求模型考虑极端情景下的影响幅度",
        "增加幅度低估的历史案例作为参考",
    ],
    "timing_early": [
        "在 prompt 中要求更谨慎的时点判断",
        "增加时点判断的依赖条件清单",
        "要求模型列出影响时点的关键里程碑",
    ],
    "timing_late": [
        "在 prompt 中鼓励更积极的时点预判",
        "要求模型识别早期信号指标",
        "增加时点预判的前瞻性指引",
    ],
}


# =============================================================================
# 数据类
# =============================================================================

@dataclass
class PromptSuggestion:
    """Prompt 改进建议。"""

    suggestionId: str
    promptType: str
    errorType: str
    suggestions: List[str] = field(default_factory=list)
    createdAt: str = ""

    def toDict(self) -> Dict[str, Any]:
        """转换为字典。"""
        return {
            "suggestionId": self.suggestionId,
            "promptType": self.promptType,
            "errorType": self.errorType,
            "suggestions": self.suggestions,
            "createdAt": self.createdAt,
        }


@dataclass
class PromptAbTest:
    """Prompt A/B 测试。"""

    testId: str
    promptType: str
    controlVersion: str
    treatmentVersion: str
    trafficSplit: float = DEFAULT_TRAFFIC_SPLIT
    startTime: str = ""
    endTime: str = ""
    controlAccuracy: Optional[float] = None
    treatmentAccuracy: Optional[float] = None
    controlSampleSize: int = 0
    treatmentSampleSize: int = 0
    result: str = RESULT_CONTINUE
    decidedAt: str = ""

    def toDict(self) -> Dict[str, Any]:
        """转换为字典。"""
        return {
            "testId": self.testId,
            "promptType": self.promptType,
            "controlVersion": self.controlVersion,
            "treatmentVersion": self.treatmentVersion,
            "trafficSplit": self.trafficSplit,
            "startTime": self.startTime,
            "endTime": self.endTime,
            "controlAccuracy": self.controlAccuracy,
            "treatmentAccuracy": self.treatmentAccuracy,
            "controlSampleSize": self.controlSampleSize,
            "treatmentSampleSize": self.treatmentSampleSize,
            "result": self.result,
            "decidedAt": self.decidedAt,
        }


@dataclass
class PromptFeedbackResult:
    """Prompt 反馈结果。"""

    totalSuggestions: int = 0
    totalTests: int = 0
    activatedTests: int = 0
    deprecatedTests: int = 0
    continuedTests: int = 0
    insufficientTests: int = 0
    suggestions: List[PromptSuggestion] = field(default_factory=list)
    testResults: List[PromptAbTest] = field(default_factory=list)
    appliedAt: str = ""

    def toDict(self) -> Dict[str, Any]:
        """转换为字典。"""
        return {
            "totalSuggestions": self.totalSuggestions,
            "totalTests": self.totalTests,
            "activatedTests": self.activatedTests,
            "deprecatedTests": self.deprecatedTests,
            "continuedTests": self.continuedTests,
            "insufficientTests": self.insufficientTests,
            "suggestions": [s.toDict() for s in self.suggestions],
            "testResults": [t.toDict() for t in self.testResults],
            "appliedAt": self.appliedAt,
        }


# =============================================================================
# 核心类
# =============================================================================

class PromptFeedbackChannel:
    """Prompt 反馈通道。

    基于推理错误模式报告迭代 prompt 版本，通过 A/B 测试验证改进效果。

    Attributes:
        dbPath: 数据库路径
        dryRun: 干跑模式（不写入数据库表）
    """

    def __init__(
        self,
        dbPath: Optional[str] = None,
        dryRun: bool = False,
    ) -> None:
        """初始化 Prompt 反馈通道。

        Args:
            dbPath: 数据库路径（默认使用 feedback.db.DEFAULT_FEEDBACK_DB_PATH）
            dryRun: 干跑模式
        """
        self.dbPath = dbPath
        self.dryRun = dryRun

    # =========================================================================
    # 公开方法
    # =========================================================================

    def applyFeedback(self) -> PromptFeedbackResult:
        """应用 Prompt 反馈（主入口）。

        流程：
            1. 基于错误模式生成改进建议
            2. 评估进行中的 A/B 测试
            3. 记录到 feedback_records 表

        Returns:
            PromptFeedbackResult: 反馈结果
        """
        logger.info("prompt_feedback_started", dryRun=self.dryRun)
        nowIso = datetime.now(timezone.utc).isoformat()

        result = PromptFeedbackResult(appliedAt=nowIso)

        # 1. 生成改进建议
        suggestions = self.generateSuggestions()
        result.suggestions = suggestions
        result.totalSuggestions = len(suggestions)

        # 2. 评估进行中的 A/B 测试
        activeTests = self.getActiveTests()
        for test in activeTests:
            evaluated = self.evaluateAbTest(test.testId)
            if evaluated is not None:
                result.testResults.append(evaluated)
                result.totalTests += 1

                if evaluated.result == RESULT_ACTIVATED:
                    result.activatedTests += 1
                elif evaluated.result == RESULT_DEPRECATED:
                    result.deprecatedTests += 1
                elif evaluated.result == RESULT_INSUFFICIENT:
                    result.insufficientTests += 1
                else:
                    result.continuedTests += 1

        # 3. 记录结果
        logger.info(
            "prompt_feedback_completed",
            totalSuggestions=result.totalSuggestions,
            totalTests=result.totalTests,
            activatedTests=result.activatedTests,
            deprecatedTests=result.deprecatedTests,
            dryRun=self.dryRun,
        )

        # 4. 记录到 feedback_records 表
        if not self.dryRun:
            self._recordFeedback(result)

        return result

    def generateSuggestions(self) -> List[PromptSuggestion]:
        """基于错误模式生成 prompt 改进建议。

        Returns:
            List[PromptSuggestion]: 改进建议列表
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            # 查询最近的错误模式
            cursor = conn.execute(
                """
                SELECT errorType, count, periodStart
                FROM reasoning_error_patterns
                WHERE count >= 3
                ORDER BY periodStart DESC, count DESC
                """
            )

            suggestions: List[PromptSuggestion] = []
            seenErrorTypes = set()
            nowIso = datetime.now(timezone.utc).isoformat()

            for row in cursor:
                errorType = row["errorType"]
                if errorType in seenErrorTypes:
                    continue
                seenErrorTypes.add(errorType)

                # 根据错误类型生成建议
                suggestionList = ERROR_TYPE_SUGGESTIONS.get(errorType, [])
                if not suggestionList:
                    continue

                # 为每种 prompt 类型生成建议
                for promptType in VALID_PROMPT_TYPES:
                    suggestion = PromptSuggestion(
                        suggestionId=f"sgt_{uuid.uuid4().hex[:12]}",
                        promptType=promptType,
                        errorType=errorType,
                        suggestions=list(suggestionList),
                        createdAt=nowIso,
                    )
                    suggestions.append(suggestion)

            return suggestions
        finally:
            conn.close()

    def createAbTest(
        self,
        promptType: str,
        controlVersion: str,
        treatmentVersion: str,
        trafficSplit: float = DEFAULT_TRAFFIC_SPLIT,
    ) -> PromptAbTest:
        """创建 A/B 测试。

        Args:
            promptType: Prompt 类型
            controlVersion: 对照组版本
            treatmentVersion: 实验组版本
            trafficSplit: 流量分配比例（0-1）

        Returns:
            PromptAbTest: 创建的 A/B 测试
        """
        if promptType not in VALID_PROMPT_TYPES:
            raise ValueError(f"无效的 prompt 类型: {promptType}")

        nowIso = datetime.now(timezone.utc).isoformat()
        test = PromptAbTest(
            testId=f"abt_{uuid.uuid4().hex[:12]}",
            promptType=promptType,
            controlVersion=controlVersion,
            treatmentVersion=treatmentVersion,
            trafficSplit=trafficSplit,
            startTime=nowIso,
            result=RESULT_CONTINUE,
        )

        if not self.dryRun:
            self._saveAbTest(test)

        logger.info(
            "ab_test_created",
            testId=test.testId,
            promptType=promptType,
            controlVersion=controlVersion,
            treatmentVersion=treatmentVersion,
        )

        return test

    def evaluateAbTest(self, testId: str) -> Optional[PromptAbTest]:
        """评估 A/B 测试结果。

        规则：
            - 准确率提升 > 5% 且样本 ≥ 10：激活
            - 准确率下降 > 3% 且样本 ≥ 10：废弃
            - 样本 < 10：不足
            - 其他：继续

        Args:
            testId: 测试 ID

        Returns:
            Optional[PromptAbTest]: 评估后的测试，如果测试不存在返回 None
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            cursor = conn.execute(
                "SELECT * FROM prompt_ab_tests WHERE testId = ?",
                (testId,),
            )
            row = cursor.fetchone()
            if row is None:
                return None

            test = self._rowToAbTest(row)

            # 如果已经有结果，直接返回
            if test.result != RESULT_CONTINUE:
                return test

            # 检查样本量是否足够
            if (
                test.controlSampleSize < MIN_SAMPLE_SIZE
                or test.treatmentSampleSize < MIN_SAMPLE_SIZE
            ):
                test.result = RESULT_INSUFFICIENT
            elif (
                test.controlAccuracy is not None
                and test.treatmentAccuracy is not None
            ):
                improvement = test.treatmentAccuracy - test.controlAccuracy

                if improvement > ACTIVATION_IMPROVEMENT:
                    test.result = RESULT_ACTIVATED
                elif improvement < -DEPRECATION_DROP:
                    test.result = RESULT_DEPRECATED
                else:
                    test.result = RESULT_CONTINUE

            test.decidedAt = (
                datetime.now(timezone.utc).isoformat()
                if test.result != RESULT_CONTINUE
                else ""
            )
            test.endTime = test.decidedAt

            # 更新数据库
            if not self.dryRun and test.result != RESULT_CONTINUE:
                self._updateAbTestResult(test)

            return test
        finally:
            conn.close()

    def getActiveTests(self) -> List[PromptAbTest]:
        """获取进行中的 A/B 测试。

        Returns:
            List[PromptAbTest]: 进行中的测试列表
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            cursor = conn.execute(
                """
                SELECT * FROM prompt_ab_tests
                WHERE result = ?
                ORDER BY startTime DESC
                """,
                (RESULT_CONTINUE,),
            )
            return [self._rowToAbTest(row) for row in cursor.fetchall()]
        finally:
            conn.close()

    def getAllTests(self, limit: int = 100) -> List[PromptAbTest]:
        """获取所有 A/B 测试。

        Args:
            limit: 返回条数上限

        Returns:
            List[PromptAbTest]: 测试列表
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            cursor = conn.execute(
                """
                SELECT * FROM prompt_ab_tests
                ORDER BY startTime DESC
                LIMIT ?
                """,
                (limit,),
            )
            return [self._rowToAbTest(row) for row in cursor.fetchall()]
        finally:
            conn.close()

    def updateTestMetrics(
        self,
        testId: str,
        controlAccuracy: float,
        treatmentAccuracy: float,
        controlSampleSize: int,
        treatmentSampleSize: int,
    ) -> bool:
        """更新 A/B 测试的指标数据。

        Args:
            testId: 测试 ID
            controlAccuracy: 对照组准确率
            treatmentAccuracy: 实验组准确率
            controlSampleSize: 对照组样本量
            treatmentSampleSize: 实验组样本量

        Returns:
            bool: 是否成功更新
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            conn.execute(
                """
                UPDATE prompt_ab_tests
                SET controlAccuracy = ?,
                    treatmentAccuracy = ?,
                    controlSampleSize = ?,
                    treatmentSampleSize = ?
                WHERE testId = ?
                """,
                (
                    controlAccuracy,
                    treatmentAccuracy,
                    controlSampleSize,
                    treatmentSampleSize,
                    testId,
                ),
            )
            conn.commit()
            return True
        except sqlite3.Error as e:
            logger.error("update_test_metrics_failed", error=str(e))
            return False
        finally:
            conn.close()

    def getFeedbackRecords(self, limit: int = 100) -> List[Dict[str, Any]]:
        """获取反馈记录。

        Args:
            limit: 返回条数上限

        Returns:
            List[Dict[str, Any]]: 反馈记录列表
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            cursor = conn.execute(
                """
                SELECT * FROM feedback_records
                WHERE feedbackType = ?
                ORDER BY appliedAt DESC
                LIMIT ?
                """,
                (FEEDBACK_TYPE, limit),
            )
            return [dict(row) for row in cursor.fetchall()]
        finally:
            conn.close()

    # =========================================================================
    # 内部方法
    # =========================================================================

    def _rowToAbTest(self, row: sqlite3.Row) -> PromptAbTest:
        """将数据库行转换为 PromptAbTest 对象。

        Args:
            row: 数据库行

        Returns:
            PromptAbTest: A/B 测试对象
        """
        return PromptAbTest(
            testId=row["testId"],
            promptType=row["promptType"],
            controlVersion=row["controlVersion"],
            treatmentVersion=row["treatmentVersion"],
            trafficSplit=row["trafficSplit"],
            startTime=row["startTime"],
            endTime=row["endTime"] or "",
            controlAccuracy=row["controlAccuracy"],
            treatmentAccuracy=row["treatmentAccuracy"],
            controlSampleSize=row["controlSampleSize"] or 0,
            treatmentSampleSize=row["treatmentSampleSize"] or 0,
            result=row["result"] or RESULT_CONTINUE,
            decidedAt=row["decidedAt"] or "",
        )

    def _saveAbTest(self, test: PromptAbTest) -> None:
        """保存 A/B 测试到数据库。

        Args:
            test: A/B 测试对象
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            conn.execute(
                """
                INSERT INTO prompt_ab_tests
                    (testId, promptType, controlVersion, treatmentVersion,
                     trafficSplit, startTime, endTime, controlAccuracy,
                     treatmentAccuracy, controlSampleSize, treatmentSampleSize,
                     result, decidedAt)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    test.testId,
                    test.promptType,
                    test.controlVersion,
                    test.treatmentVersion,
                    test.trafficSplit,
                    test.startTime,
                    test.endTime or None,
                    test.controlAccuracy,
                    test.treatmentAccuracy,
                    test.controlSampleSize,
                    test.treatmentSampleSize,
                    test.result,
                    test.decidedAt or None,
                ),
            )
            conn.commit()
        except sqlite3.Error as e:
            logger.error("save_ab_test_failed", error=str(e))
        finally:
            conn.close()

    def _updateAbTestResult(self, test: PromptAbTest) -> None:
        """更新 A/B 测试结果。

        Args:
            test: A/B 测试对象
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            conn.execute(
                """
                UPDATE prompt_ab_tests
                SET result = ?, decidedAt = ?, endTime = ?,
                    controlAccuracy = ?, treatmentAccuracy = ?,
                    controlSampleSize = ?, treatmentSampleSize = ?
                WHERE testId = ?
                """,
                (
                    test.result,
                    test.decidedAt or None,
                    test.endTime or None,
                    test.controlAccuracy,
                    test.treatmentAccuracy,
                    test.controlSampleSize,
                    test.treatmentSampleSize,
                    test.testId,
                ),
            )
            conn.commit()
        except sqlite3.Error as e:
            logger.error("update_ab_test_result_failed", error=str(e))
        finally:
            conn.close()

    def _recordFeedback(self, result: PromptFeedbackResult) -> None:
        """记录反馈到 feedback_records 表。

        Args:
            result: Prompt 反馈结果
        """
        conn = getFeedbackDb(self.dbPath)
        try:
            feedbackId = f"fb_{uuid.uuid4().hex[:12]}"
            reason = (
                f"生成 {result.totalSuggestions} 条建议，"
                f"评估 {result.totalTests} 个 A/B 测试"
            )
            conn.execute(
                """
                INSERT INTO feedback_records
                    (feedbackId, predictionId, feedbackType, targetSystem, targetId,
                     action, beforeValue, afterValue, reason, accuracyScore, appliedAt, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    feedbackId,
                    None,
                    FEEDBACK_TYPE,
                    TARGET_SYSTEM,
                    None,
                    ACTION_PROMPT_ITERATE,
                    None,
                    None,
                    reason,
                    None,
                    result.appliedAt,
                    "applied",
                ),
            )
            conn.commit()
        except sqlite3.Error as e:
            logger.error("feedback_record_failed", error=str(e))
        finally:
            conn.close()


# =============================================================================
# 模块级便捷函数
# =============================================================================

def applyPromptFeedback(
    dbPath: Optional[str] = None,
    dryRun: bool = False,
) -> PromptFeedbackResult:
    """应用 Prompt 反馈（模块级便捷函数）。

    Args:
        dbPath: 数据库路径
        dryRun: 干跑模式

    Returns:
        PromptFeedbackResult: 反馈结果
    """
    channel = PromptFeedbackChannel(dbPath=dbPath, dryRun=dryRun)
    return channel.applyFeedback()


def generatePromptSuggestions(
    dbPath: Optional[str] = None,
) -> List[PromptSuggestion]:
    """生成 Prompt 改进建议（模块级便捷函数）。

    Args:
        dbPath: 数据库路径

    Returns:
        List[PromptSuggestion]: 改进建议列表
    """
    channel = PromptFeedbackChannel(dbPath=dbPath)
    return channel.generateSuggestions()


def createPromptAbTest(
    promptType: str,
    controlVersion: str,
    treatmentVersion: str,
    dbPath: Optional[str] = None,
    trafficSplit: float = DEFAULT_TRAFFIC_SPLIT,
) -> PromptAbTest:
    """创建 Prompt A/B 测试（模块级便捷函数）。

    Args:
        promptType: Prompt 类型
        controlVersion: 对照组版本
        treatmentVersion: 实验组版本
        dbPath: 数据库路径
        trafficSplit: 流量分配比例

    Returns:
        PromptAbTest: 创建的 A/B 测试
    """
    channel = PromptFeedbackChannel(dbPath=dbPath)
    return channel.createAbTest(
        promptType=promptType,
        controlVersion=controlVersion,
        treatmentVersion=treatmentVersion,
        trafficSplit=trafficSplit,
    )
