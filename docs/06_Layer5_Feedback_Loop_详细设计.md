# Loop Engineering — Layer 5 Feedback Loop 详细设计

> **文档版本**：v1.0
> **日期**：2026-06-21
> **模块定位**：Loop Engineering 产业认知闭环系统的第五层（Layer 5）——**闭环的闭环**
> **执行底座**：OpenClaw Memory + 定时任务 + 子 Agent
> **依赖关系**：上游接收 Layer 4 的 Prediction Tracker；下游反馈给 S3 / KG / Layer 3

---

## 1. 概述

### 1.1 系统定位

Layer 5 是 Loop Engineering 的**自我修正层**。它让系统从"持续运行"升级为"持续改进"——这是 Loop Engineering 与传统 ETL 系统的本质区别。

> **核心原则**：a loop without feedback is just a pipeline.
> 没有反馈的循环只是流水线。真正的 Loop Engineering 必须能根据历史表现**自动修正自身参数**。

### 1.2 在 Loop Engineering 中的位置

```
┌─────────────────────────────────────────────────────────────────┐
│                    Loop Engineering 产业版                       │
│                                                                  │
│  Layer 0: Data Ingestion                                        │
│     ↓                                                           │
│  Layer 1: Signal Scoring (S3) ←──┐                              │
│     ↓                            │ 信源权重调整                  │
│  Layer 2: Knowledge Graph (KG) ←─┼──┐                           │
│     ↓                            │  │ 边权重校准                 │
│  Layer 3: Reasoning Loop ←───────┼──┼──┐                        │
│     ↓                            │  │  │ Prompt 迭代             │
│  Layer 4: Report Generator       │  │  │                         │
│     ↓                            │  │  │                         │
│  ┌──────────────────────────┐    │  │  │                         │
│  │ Layer 5: Feedback Loop   │────┴──┴──┘                        │
│  │ (本层)                    │                                  │
│  │                          │                                   │
│  │  ┌─────────┐ ┌─────────┐ │                                   │
│  │  │预测验证 │→│反馈分发 │─┼──▶ 修正 S3/KG/Layer 3             │
│  │  └─────────┘ └─────────┘ │                                   │
│  │  ┌─────────┐ ┌─────────┐ │                                   │
│  │  │准确率   │ │系统评估 │ │                                   │
│  │  │统计     │ │仪表盘   │ │                                   │
│  │  └─────────┘ └─────────┘ │                                   │
│  └──────────────────────────┘                                   │
│                                                                  │
└─────────────────────────────────────────────────────────────────┘
```

### 1.3 设计目标

| 目标 | 量化指标 | 优先级 |
|------|---------|--------|
| 预测验证闭环 | 100% 预测项被跟踪 | P0 |
| 信源权重自动调整 | 准确率 < 50% 的信源权重自动降级 | P0 |
| KG 边权重校准 | 传导路径准确率持续提升 | P0 |
| Prompt 版本迭代 | 推理错误模式识别 + prompt 优化 | P1 |
| 系统级 KPI | 5 个核心指标可视化 | P1 |
| 人工反馈接入 | 用户可对报告打分 | P2 |

---

## 2. 总体架构

### 2.1 Feedback Loop 组件图

```
┌─────────────────────────────────────────────────────────────────────┐
│                    Layer 5: Feedback Loop                            │
│                                                                      │
│  ┌──────────────────────────────────────────────────────────────┐  │
│  │              预测验证引擎（Prediction Verifier）              │  │
│  │                                                              │  │
│  │  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐   │  │
│  │  │ 定时     │→ │ 实际结果 │→ │ 准确度   │→ │ 反馈     │   │  │
│  │  │ 触发     │  │ 查询     │  │ 计算     │  │ 记录     │   │  │
│  │  │ (每周)   │  │ (多源)   │  │          │  │          │   │  │
│  │  └──────────┘  └──────────┘  └──────────┘  └──────────┘   │  │
│  └──────────────────────────────────────────────────────────────┘  │
│         │                                                            │
│         ▼                                                            │
│  ┌──────────────────────────────────────────────────────────────┐  │
│  │              反馈分发器（Feedback Dispatcher）                 │  │
│  │                                                              │  │
│  │  ┌──────────────────────────────────────────────────────┐   │  │
│  │  │  4 类反馈通道                                         │   │  │
│  │  │                                                      │   │  │
│  │  │  ┌──────────┐  ┌──────────┐  ┌──────────┐          │   │  │
│  │  │  │ 信源反馈 │  │ 推理反馈 │  │ 图谱反馈 │          │   │  │
│  │  │  │ → S3     │  │ → Layer3 │  │ → KG     │          │   │  │
│  │  │  └──────────┘  └──────────┘  └──────────┘          │   │  │
│  │  │                                                      │   │  │
│  │  │  ┌──────────┐                                       │   │  │
│  │  │  │ Prompt   │                                       │   │  │
│  │  │  │ 反馈     │                                       │   │  │
│  │  │  │ → Layer3 │                                       │   │  │
│  │  │  └──────────┘                                       │   │  │
│  │  └──────────────────────────────────────────────────────┘   │  │
│  └──────────────────────────────────────────────────────────────┘  │
│         │                                                            │
│         ▼                                                            │
│  ┌──────────────────────────────────────────────────────────────┐  │
│  │              评估仪表盘（Evaluation Dashboard）                │  │
│  │                                                              │  │
│  │  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐   │  │
│  │  │ 预测     │  │ 信源     │  │ 推理     │  │ 系统     │   │  │
│  │  │ 准确率   │  │ 排行榜   │  │ 错误     │  │ 健康     │   │  │
│  │  │          │  │          │  │ 模式     │  │ 度       │   │  │
│  │  └──────────┘  └──────────┘  └──────────┘  └──────────┘   │  │
│  └──────────────────────────────────────────────────────────────┘  │
│                                                                      │
└─────────────────────────────────────────────────────────────────────┘
```

### 2.2 核心组件职责

| 组件 | 职责 | 反馈目标 |
|------|------|---------|
| **Prediction Verifier** | 定时验证 Layer 4 的预测项 | → Feedback Dispatcher |
| **Feedback Dispatcher** | 把验证结果分发到 4 类反馈通道 | → S3 / KG / Layer 3 |
| **Source Feedback Channel** | 调整 S3 信源权重 | → S3 authorityScore |
| **Reasoning Feedback Channel** | 识别推理错误模式 | → Layer 3 prompt 优化 |
| **Graph Feedback Channel** | 校准 KG 边权重 | → KG baseWeight |
| **Prompt Feedback Channel** | 迭代 Layer 3 的 prompt 版本 | → Layer 3 prompt 库 |
| **Evaluation Dashboard** | 系统级 KPI 可视化 | → 人工监控 |

---

## 3. 预测验证引擎

### 3.1 预测验证流程

```
┌─────────────────────────────────────────────────────────────────┐
│                    预测验证流程（每周一执行）                      │
│                                                                  │
│  Step 1: 查询待验证预测                                          │
│  ┌──────────────────────────────────────────────────────┐      │
│  │ SELECT * FROM predictions                            │      │
│  │ WHERE status = 'pending'                             │      │
│  │   AND expiresAt > NOW()                              │      │
│  │   AND createdAt < NOW() - INTERVAL '7 days'          │      │
│  └──────────────────────────────────────────────────────┘      │
│         │                                                        │
│         ▼                                                        │
│  Step 2: 按预测类型查询实际结果                                   │
│  ┌──────────────────────────────────────────────────────┐      │
│  │ type = 'company_impact'                              │      │
│  │   → 查询最新财报数据（营收/毛利率）                   │      │
│  │                                                      │      │
│  │ type = 'supply_constraint'                           │      │
│  │   → 查询 TrendForce / SEMI 最新数据                  │      │
│  │                                                      │      │
│  │ type = 'tech_shift'                                  │      │
│  │   → 查询公司公告 / SemiAnalysis                      │      │
│  │                                                      │      │
│  │ type = 'price_change'                                │      │
│  │   → 查询市场数据（GPU/HBM 价格）                     │      │
│  └──────────────────────────────────────────────────────┘      │
│         │                                                        │
│         ▼                                                        │
│  Step 3: 计算准确度                                              │
│  ┌──────────────────────────────────────────────────────┐      │
│  │ direction_accuracy: 预测方向 vs 实际方向              │      │
│  │ magnitude_accuracy: 预测幅度 vs 实际幅度              │      │
│  │ timing_accuracy: 预测时点 vs 实际时点                 │      │
│  │ composite_accuracy: 加权综合                         │      │
│  └──────────────────────────────────────────────────────┘      │
│         │                                                        │
│         ▼                                                        │
│  Step 4: 更新预测状态                                            │
│  ┌──────────────────────────────────────────────────────┐      │
│  │ accuracy > 0.6 → status = 'verified'                 │      │
│  │ accuracy <= 0.6 → status = 'falsified'               │      │
│  │ expiresAt < NOW() → status = 'expired'               │      │
│  └──────────────────────────────────────────────────────┘      │
│         │                                                        │
│         ▼                                                        │
│  Step 5: 触发反馈分发                                            │
│  ┌──────────────────────────────────────────────────────┐      │
│  │ → Source Feedback（信源权重调整）                     │      │
│  │ → Reasoning Feedback（推理错误模式）                  │      │
│  │ → Graph Feedback（图谱边校准）                        │      │
│  │ → Prompt Feedback（prompt 迭代）                      │      │
│  └──────────────────────────────────────────────────────┘      │
│                                                                  │
└─────────────────────────────────────────────────────────────────┘
```

### 3.2 准确度计算

```python
def calculateAccuracy(prediction, actualOutcome):
    """
    计算预测准确度
    :param prediction: 预测项
    :param actualOutcome: 实际结果
    :return: 综合准确度 0-1
    """
    # 1. 方向准确度（最重要，权重 0.5）
    directionAccuracy = 1.0 if prediction["direction"] == actualOutcome["direction"] else 0.0
    
    # 2. 幅度准确度（权重 0.3）
    magnitudeAccuracy = calculateMagnitudeAccuracy(
        prediction["magnitude"],
        actualOutcome["magnitude"]
    )
    
    # 3. 时点准确度（权重 0.2）
    timingAccuracy = calculateTimingAccuracy(
        prediction["predictedTiming"],
        actualOutcome["actualTiming"]
    )
    
    # 综合准确度
    compositeAccuracy = (
        directionAccuracy * 0.5 +
        magnitudeAccuracy * 0.3 +
        timingAccuracy * 0.2
    )
    
    return {
        "composite": compositeAccuracy,
        "direction": directionAccuracy,
        "magnitude": magnitudeAccuracy,
        "timing": timingAccuracy,
        "errorType": identifyErrorType(prediction, actualOutcome)
    }


def calculateMagnitudeAccuracy(predicted, actual):
    """
    计算幅度准确度
    :param predicted: 预测幅度（如 "+10% to +15%"）
    :param actual: 实际幅度（如 "+12%"）
    :return: 准确度 0-1
    """
    # 解析预测区间
    predLow, predHigh = parseRange(predicted)
    actualValue = parseValue(actual)
    
    # 若实际值落在预测区间内，准确度 = 1.0
    if predLow <= actualValue <= predHigh:
        return 1.0
    
    # 否则按偏离程度计算
    deviation = min(abs(actualValue - predLow), abs(actualValue - predHigh))
    return max(0.0, 1.0 - deviation / 100)


def calculateTimingAccuracy(predictedTiming, actualTiming):
    """
    计算时点准确度
    :param predictedTiming: 预测时点（如 "2026 Q3"）
    :param actualTiming: 实际时点（如 "2026 Q4"）
    :return: 准确度 0-1
    """
    # 转换为季度差
    predQuarter = parseQuarter(predictedTiming)
    actualQuarter = parseQuarter(actualTiming)
    
    quarterDiff = abs(predQuarter - actualQuarter)
    
    # 0 季度差 = 1.0，每差 1 季度扣 0.25
    return max(0.0, 1.0 - quarterDiff * 0.25)
```

### 3.3 实际结果数据源

```python
# 预测验证的数据源
VERIFICATION_SOURCES = {
    "company_impact": {
        "primarySource": "财报数据",
        "sources": [
            {"name": "SEC EDGAR", "type": "api", "url": "https://api.sec.gov/"},
            {"name": "AkShare", "type": "api", "url": "akshare.stock_financial_report"},
            {"name": "公司 IR", "type": "web", "url": "公司投资者关系页面"}
        ],
        "verificationField": "营收增长率 / 毛利率",
        "updateFrequency": "季度"
    },
    "supply_constraint": {
        "primarySource": "TrendForce / SEMI",
        "sources": [
            {"name": "TrendForce", "type": "web", "url": "https://www.trendforce.com/"},
            {"name": "SEMI", "type": "api", "url": "https://www.semi.org/"},
            {"name": "SemiAnalysis", "type": "api", "url": "订阅 API"}
        ],
        "verificationField": "产能 / 出货量 / 约束状态",
        "updateFrequency": "月度"
    },
    "tech_shift": {
        "primarySource": "公司公告 / SemiAnalysis",
        "sources": [
            {"name": "公司公告", "type": "web", "url": "公司 IR"},
            {"name": "SemiAnalysis", "type": "api", "url": "订阅 API"},
            {"name": "TrendForce", "type": "web", "url": "https://www.trendforce.com/"}
        ],
        "verificationField": "量产时间 / 良率 / 渗透率",
        "updateFrequency": "季度"
    },
    "price_change": {
        "primarySource": "市场数据",
        "sources": [
            {"name": "GPU 价格", "type": "api", "url": "电商/二手市场"},
            {"name": "HBM 价格", "type": "api", "url": "TrendForce"},
            {"name": "云定价", "type": "api", "url": "云厂商定价页"}
        ],
        "verificationField": "价格变化",
        "updateFrequency": "周度"
    }
}
```

---

## 4. 四类反馈通道

### 4.1 反馈通道 1：信源反馈（→ S3）

#### 4.1.1 目标

根据信源历史预测准确率，**自动调整 S3 的 authorityScore**，让准确率高的信源获得更高权重。

#### 4.1.2 反馈逻辑

```python
def applySourceFeedback(verifiedPredictions):
    """
    应用信源反馈，调整 S3 信源权重
    :param verifiedPredictions: 已验证的预测列表
    """
    # 1. 按信源聚合准确率
    sourceStats = aggregateAccuracyBySource(verifiedPredictions)
    # 输出示例：
    # {
    #   "src_skhynix_newsroom": {"total": 15, "verified": 12, "accuracy": 0.80},
    #   "src_analyst_bernstein": {"total": 8, "verified": 4, "accuracy": 0.50},
    #   "src_reddit_ml": {"total": 20, "verified": 8, "accuracy": 0.40}
    # }
    
    # 2. 计算权重调整
    for sourceId, stats in sourceStats.items():
        # 样本量不足（< 5）不调整
        if stats["total"] < 5:
            continue
        
        currentAuthority = getSourceAuthority(sourceId)
        
        # 准确率 > 0.7：权重提升（最多 +0.1）
        if stats["accuracy"] > 0.7:
            adjustment = min(0.1, (stats["accuracy"] - 0.7) * 0.3)
            newAuthority = min(1.0, currentAuthority + adjustment)
        
        # 准确率 < 0.5：权重降低（最多 -0.2）
        elif stats["accuracy"] < 0.5:
            adjustment = max(-0.2, (0.5 - stats["accuracy"]) * 0.4)
            newAuthority = max(0.1, currentAuthority + adjustment)
        
        # 准确率 0.5-0.7：维持不变
        else:
            newAuthority = currentAuthority
        
        # 3. 调用 S3 API 更新信源权重
        if newAuthority != currentAuthority:
            updateSourceAuthority(sourceId, newAuthority, {
                "reason": f"历史准确率 {stats['accuracy']:.2f}",
                "sampleSize": stats["total"],
                "previousValue": currentAuthority,
                "newValue": newAuthority,
                "adjustedAt": now()
            })
```

#### 4.1.3 信源权重调整规则

| 历史准确率 | 样本量 | 权重调整 | 说明 |
|-----------|--------|---------|------|
| > 0.7 | ≥ 5 | +0.05 ~ +0.10 | 优质信源，提升权重 |
| 0.5 ~ 0.7 | ≥ 5 | 不变 | 中等信源，维持 |
| < 0.5 | ≥ 5 | -0.05 ~ -0.20 | 低质信源，降权 |
| 任意 | < 5 | 不变 | 样本不足，不调整 |

### 4.2 反馈通道 2：推理反馈（→ Layer 3）

#### 4.2.1 目标

识别 Layer 3 推理的**系统性错误模式**，为 prompt 优化提供依据。

#### 4.2.2 错误模式识别

```python
def identifyReasoningErrors(verifiedPredictions):
    """
    识别推理错误模式
    :param verifiedPredictions: 已验证的预测列表
    :return: 错误模式报告
    """
    errorPatterns = {
        "direction_errors": [],      # 方向预测错误
        "magnitude_overestimate": [], # 幅度高估
        "magnitude_underestimate": [],# 幅度低估
        "timing_too_early": [],      # 时点过早
        "timing_too_late": [],       # 时点过晚
        "missing_factors": []        # 遗漏关键因素
    }
    
    for pred in verifiedPredictions:
        if pred["status"] != "falsified":
            continue
        
        accuracy = pred["accuracyScore"]
        
        # 方向错误
        if accuracy["direction"] == 0:
            errorPatterns["direction_errors"].append({
                "predictionId": pred["predictionId"],
                "predicted": pred["direction"],
                "actual": pred["actualOutcome"]["direction"],
                "reasoning": pred["reasoning"],
                "rootCause": analyzeRootCause(pred)
            })
        
        # 幅度错误
        if accuracy["magnitude"] < 0.5:
            if pred["magnitude"] > pred["actualOutcome"]["magnitude"]:
                errorPatterns["magnitude_overestimate"].append(pred)
            else:
                errorPatterns["magnitude_underestimate"].append(pred)
        
        # 时点错误
        if accuracy["timing"] < 0.5:
            if isEarlier(pred["predictedTiming"], pred["actualOutcome"]["actualTiming"]):
                errorPatterns["timing_too_early"].append(pred)
            else:
                errorPatterns["timing_too_late"].append(pred)
    
    # 生成错误模式总结
    return generateErrorPatternReport(errorPatterns)


def analyzeRootCause(falsifiedPrediction):
    """
    分析预测错误的根因
    :param falsifiedPrediction: 被证伪的预测
    :return: 根因分析
    """
    # 用 LLM 分析根因
    prompt = f"""
    分析以下预测错误的根因：
    
    预测：{falsifiedPrediction['prediction']}
    预测方向：{falsifiedPrediction['direction']}
    实际方向：{falsifiedPrediction['actualOutcome']['direction']}
    推理依据：{falsifiedPrediction['reasoning']}
    支撑信号：{falsifiedPrediction['supportingSignals']}
    
    请分析：
    1. 哪个信号误导了推理？
    2. 推理逻辑哪里出错？
    3. 遗漏了哪些关键因素？
    4. 如何避免类似错误？
    """
    return llmAnalyze(prompt)
```

#### 4.2.3 推理错误模式报告

```python
errorPatternReport = {
    "reportPeriod": "2026-06-01 to 2026-06-30",
    "totalPredictions": 45,
    "verified": 32,
    "falsified": 13,
    "overallAccuracy": 0.71,
    
    "errorPatterns": {
        "direction_errors": {
            "count": 5,
            "examples": [
                {
                    "prediction": "HBM 短缺持续到 2028",
                    "predicted": "worsening",
                    "actual": "easing",
                    "rootCause": "低估了三星 HBM3E 扩产速度"
                }
            ],
            "commonFactor": "对三星产能扩张估计不足"
        },
        "magnitude_overestimate": {
            "count": 4,
            "commonFactor": "对 GPU 出货影响高估"
        },
        "timing_too_early": {
            "count": 3,
            "commonFactor": "对量产时间过于乐观"
        }
    },
    
    "recommendations": [
        "提升三星相关信号的权重",
        "在 HBM 产能预测中加入良率因子",
        "对量产时间预测增加 1 个季度的缓冲"
    ]
}
```

### 4.3 反馈通道 3：图谱反馈（→ KG）

#### 4.3.1 目标

根据传导路径的**历史准确率**，校准 KG 的 `baseWeight`，让图谱更接近真实产业关系。

#### 4.3.2 边权重校准逻辑

```python
def applyGraphFeedback(verifiedPredictions):
    """
    应用图谱反馈，校准 KG 边权重
    :param verifiedPredictions: 已验证的预测列表
    """
    # 1. 按传导路径聚合准确率
    pathStats = aggregateAccuracyByPath(verifiedPredictions)
    # 输出示例：
    # {
    #   "HBM→GPU→Cloud": {"total": 10, "verified": 8, "accuracy": 0.80},
    #   "HBM→GPU→NVIDIA Revenue": {"total": 8, "verified": 4, "accuracy": 0.50}
    # }
    
    # 2. 校准路径上各边的 baseWeight
    for pathKey, stats in pathStats.items():
        if stats["total"] < 3:
            continue
        
        pathEdges = parsePathEdges(pathKey)
        
        for edge in pathEdges:
            currentBaseWeight = getEdgeBaseWeight(edge)
            
            # 准确率高 → 提升 baseWeight（最多 +0.05）
            if stats["accuracy"] > 0.7:
                adjustment = min(0.05, (stats["accuracy"] - 0.7) * 0.2)
                newBaseWeight = min(1.0, currentBaseWeight + adjustment)
            
            # 准确率低 → 降低 baseWeight（最多 -0.10）
            elif stats["accuracy"] < 0.5:
                adjustment = max(-0.10, (0.5 - stats["accuracy"]) * 0.2)
                newBaseWeight = max(0.1, currentBaseWeight + adjustment)
            
            else:
                newBaseWeight = currentBaseWeight
            
            # 调用 KG API 更新边权重
            if newBaseWeight != currentBaseWeight:
                updateEdgeBaseWeight(edge, newBaseWeight, {
                    "reason": f"路径历史准确率 {stats['accuracy']:.2f}",
                    "sampleSize": stats["total"]
                })
```

#### 4.3.3 边权重校准规则

| 路径准确率 | 样本量 | baseWeight 调整 | 说明 |
|-----------|--------|----------------|------|
| > 0.7 | ≥ 3 | +0.02 ~ +0.05 | 强传导路径，提升 |
| 0.5 ~ 0.7 | ≥ 3 | 不变 | 中等传导，维持 |
| < 0.5 | ≥ 3 | -0.05 ~ -0.10 | 弱传导路径，降权 |

### 4.4 反馈通道 4：Prompt 反馈（→ Layer 3）

#### 4.4.1 目标

基于推理错误模式，**迭代 Layer 3 的 prompt 版本**，让推理质量持续提升。

#### 4.4.2 Prompt 版本管理

```sql
-- Prompt 版本表
CREATE TABLE prompt_versions (
    versionId          VARCHAR(64) PRIMARY KEY,        -- 如 "supply_demand_v1.2"
    promptType         VARCHAR(32) NOT NULL,           -- supply_demand/tech_roadmap/impact/company
    version            VARCHAR(16) NOT NULL,           -- 1.0, 1.1, 1.2...
    content            TEXT NOT NULL,                  -- prompt 全文
    changeReason       TEXT,                           -- 变更原因
    parentVersion      VARCHAR(64),                    -- 上一版本
    status             VARCHAR(32) DEFAULT 'active',   -- draft/active/deprecated
    accuracyBefore     FLOAT,                          -- 迭代前准确率
    accuracyAfter      FLOAT,                          -- 迭代后准确率
    createdAt          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    activatedAt        TIMESTAMPTZ,
    UNIQUE(promptType, version)
);
```

#### 4.4.3 Prompt 迭代流程

```python
async def iteratePrompt(promptType, errorPatternReport):
    """
    基于 errorPatternReport 迭代 prompt
    :param promptType: prompt 类型
    :param errorPatternReport: 错误模式报告
    :return: 新 prompt 版本
    """
    # 1. 获取当前 active prompt
    currentPrompt = getActivePrompt(promptType)
    currentAccuracy = getCurrentAccuracy(promptType)
    
    # 2. 用 LLM 生成改进建议
    improvementSuggestions = await llmGenerateImprovements(
        currentPrompt,
        errorPatternReport
    )
    
    # 3. 生成新 prompt（A/B 测试模式）
    newPrompt = await llmRewritePrompt(
        currentPrompt,
        improvementSuggestions
    )
    
    # 4. 保存为 draft 版本
    newVersion = incrementVersion(currentPrompt.version)
    savePromptVersion({
        "versionId": f"{promptType}_{newVersion}",
        "promptType": promptType,
        "version": newVersion,
        "content": newPrompt,
        "changeReason": improvementSuggestions["summary"],
        "parentVersion": currentPrompt.versionId,
        "status": "draft",
        "accuracyBefore": currentAccuracy
    })
    
    # 5. A/B 测试（新 prompt 跑 20% 流量）
    startABTest(currentPrompt, newPrompt, trafficSplit=0.2)
    
    return newPrompt


async def evaluateABTest(promptType):
    """
    评估 A/B 测试结果，决定是否激活新 prompt
    """
    # 1. 收集 A/B 测试期间的预测准确率
    controlAccuracy = getAccuracy(currentPrompt)
    treatmentAccuracy = getAccuracy(newPrompt)
    
    # 2. 统计显著性检验（需足够样本）
    if sampleSize < 20:
        return "insufficient_sample"
    
    # 3. 若新 prompt 显著更好（准确率提升 > 5%）
    if treatmentAccuracy > controlAccuracy + 0.05:
        activateNewPrompt(newPrompt)
        deactivateOldPrompt(currentPrompt)
        return "activated"
    
    # 4. 若新 prompt 显著更差
    elif treatmentAccuracy < controlAccuracy - 0.03:
        deprecateNewPrompt(newPrompt)
        return "deprecated"
    
    # 5. 无显著差异，继续测试
    else:
        return "continue_testing"
```

#### 4.4.4 Prompt 迭代规则

| 触发条件 | 动作 | 频率限制 |
|---------|------|---------|
| 错误模式报告显示系统性问题 | 生成新 prompt draft | 每月最多 1 次 |
| A/B 测试新 prompt 准确率提升 > 5% | 激活新 prompt | 样本量 ≥ 20 |
| A/B 测试新 prompt 准确率下降 > 3% | 废弃新 prompt | 立即 |
| A/B 测试无显著差异 | 继续测试或废弃 | 测试 4 周后决策 |

---

## 5. 人工反馈接入

### 5.1 用户反馈渠道

```python
# 用户反馈 Schema
userFeedback = {
    "feedbackId": "uf_001",
    "reportId": "rpt_20260621_daily",
    "userId": "user_001",
    "feedbackType": "report_quality",     # report_quality/prediction_accuracy/missing_info
    "rating": 4,                          # 1-5 分
    "comments": "HBM 部分分析准确，但缺少对三星 HBM4 领先的分析",
    "specificIssues": [
        {
            "section": "tech_shifts",
            "issue": "missing_factor",
            "description": "未提及三星 HBM4 领先 SK Hynix 6 个月"
        }
    ],
    "submittedAt": "2026-06-21T10:00:00Z"
}
```

### 5.2 反馈处理流程

```
用户提交反馈
    │
    ▼
[反馈分类]
    │
    ├── report_quality ──▶ 影响 prompt 迭代
    │
    ├── prediction_accuracy ──▶ 影响 Prediction Tracker
    │
    └── missing_info ──▶ 影响 S3 信源 + KG 节点
```

---

## 6. 评估仪表盘

### 6.1 核心 KPI

| KPI | 定义 | 目标 | 频率 |
|-----|------|------|------|
| **预测准确率** | verified / (verified + falsified) | > 70% | 每周 |
| **方向准确率** | 方向预测正确率 | > 75% | 每周 |
| **信源质量分布** | 各信源准确率分布 | Top 5 信源 > 70% | 每月 |
| **图谱路径准确率** | 传导路径预测准确率 | > 65% | 每月 |
| **系统健康度** | 综合 4 个维度评分 | > 80/100 | 实时 |

### 6.2 仪表盘页面

```
┌─────────────────────────────────────────────────────────────────┐
│                Feedback Loop 评估仪表盘                          │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐       │
│  │ 预测     │  │ 方向     │  │ 信源     │  │ 系统     │       │
│  │ 准确率   │  │ 准确率   │  │ 质量分布 │  │ 健康度   │       │
│  │  72%     │  │  78%     │  │  Top5:75%│  │  85/100  │       │
│  │  ↑ 3%    │  │  ↑ 2%    │  │  ↑ 5%    │  │  ↑ 2     │       │
│  └──────────┘  └──────────┘  └──────────┘  └──────────┘       │
│                                                                 │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │  预测准确率趋势（12 周）                                  │   │
│  │  [折线图：周度准确率变化]                                 │   │
│  │  目标线：70%                                              │   │
│  └─────────────────────────────────────────────────────────┘   │
│                                                                 │
│  ┌──────────────────────────┐  ┌──────────────────────────┐   │
│  │  信源准确率排行榜         │  │  推理错误模式             │   │
│  │                          │  │                          │   │
│  │  1. SK Hynix IR    85%   │  │  方向错误：5 次           │   │
│  │  2. SemiAnalysis   82%   │  │  幅度高估：4 次           │   │
│  │  3. TrendForce     78%   │  │  时点过早：3 次           │   │
│  │  4. TSMC IR        75%   │  │                          │   │
│  │  5. Bernstein      70%   │  │  常见根因：               │   │
│  │  ...                    │  │  - 三星产能估计不足        │   │
│  │  15. Reddit r/ML   35%   │  │  - 良率因子遗漏           │   │
│  └──────────────────────────┘  └──────────────────────────┘   │
│                                                                 │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │  Prompt 版本管理                                          │   │
│  │  ┌─────────────────────────────────────────────────┐     │   │
│  │  │ supply_demand: v1.2 (active) | 准确率 75%       │     │   │
│  │  │ tech_roadmap:  v1.1 (active) | 准确率 72%       │     │   │
│  │  │ impact:        v1.3 (draft)  | A/B 测试中       │     │   │
│  │  └─────────────────────────────────────────────────┘     │   │
│  └─────────────────────────────────────────────────────────┘   │
│                                                                 │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │  最近反馈动作                                             │   │
│  │  - 2026-06-21: 信源 "Reddit r/ML" 权重 -0.10            │   │
│  │  - 2026-06-20: KG 边 "HBM→GPU" baseWeight +0.03         │   │
│  │  - 2026-06-19: Prompt "impact" v1.3 进入 A/B 测试       │   │
│  └─────────────────────────────────────────────────────────┘   │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```

### 6.3 Dashboard API

```python
# Feedback Loop Dashboard API
GET /api/v1/feedback/dashboard/stats
→ {
    "predictionAccuracy": 0.72,
    "directionAccuracy": 0.78,
    "sourceQualityTop5": 0.75,
    "systemHealth": 85,
    "trends": {
        "predictionAccuracy": "+3%",
        "directionAccuracy": "+2%",
        "sourceQuality": "+5%",
        "systemHealth": "+2"
    }
  }

GET /api/v1/feedback/accuracy/trend?weeks=12
→ 预测准确率 12 周趋势

GET /api/v1/feedback/sources/ranking?limit=20
→ 信源准确率排行榜

GET /api/v1/feedback/errors/patterns?from=2026-06-01
→ 推理错误模式报告

GET /api/v1/feedback/prompts/versions
→ Prompt 版本管理状态

GET /api/v1/feedback/actions/recent?limit=10
→ 最近反馈动作日志
```

---

## 7. 数据库设计

### 7.1 新增表

```sql
-- 反馈记录表
CREATE TABLE feedback_records (
    feedbackId         VARCHAR(64) PRIMARY KEY,
    predictionId       VARCHAR(64) REFERENCES predictions(predictionId),
    feedbackType       VARCHAR(32) NOT NULL,         -- source/reasoning/graph/prompt
    targetSystem       VARCHAR(32) NOT NULL,         -- s3/kg/layer3
    targetId           VARCHAR(64),                  -- 信源ID/边ID/prompt版本
    action             VARCHAR(32) NOT NULL,         -- weight_adjust/prompt_iterate/edge_calibrate
    beforeValue        FLOAT,
    afterValue         FLOAT,
    reason             TEXT,
    accuracyScore      FLOAT,
    appliedAt          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    status             VARCHAR(32) DEFAULT 'applied'  -- applied/rolled_back/pending
);

-- 信源准确率统计表（物化视图，每日刷新）
CREATE TABLE source_accuracy_stats (
    sourceId           VARCHAR(64) NOT NULL,
    period             VARCHAR(16) NOT NULL,         -- weekly/monthly
    periodStart        DATE NOT NULL,
    periodEnd          DATE NOT NULL,
    totalPredictions   INTEGER NOT NULL,
    verifiedCount      INTEGER NOT NULL,
    falsifiedCount     INTEGER NOT NULL,
    accuracyRate       FLOAT NOT NULL,
    avgConfidence      FLOAT,
    calculatedAt       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (sourceId, period, periodStart)
);

-- 推理错误模式表
CREATE TABLE reasoning_error_patterns (
    patternId          BIGSERIAL PRIMARY KEY,
    periodStart        DATE NOT NULL,
    periodEnd          DATE NOT NULL,
    errorType          VARCHAR(32) NOT NULL,         -- direction/magnitude_over/magnitude_under/timing_early/timing_late
    count              INTEGER NOT NULL,
    commonFactor       TEXT,
    examples           JSONB,
    recommendations    JSONB,
    createdAt          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Prompt A/B 测试表
CREATE TABLE prompt_ab_tests (
    testId             VARCHAR(64) PRIMARY KEY,
    promptType         VARCHAR(32) NOT NULL,
    controlVersion     VARCHAR(64) NOT NULL,
    treatmentVersion   VARCHAR(64) NOT NULL,
    trafficSplit       FLOAT DEFAULT 0.2,
    startTime          TIMESTAMPTZ NOT NULL,
    endTime            TIMESTAMPTZ,
    controlAccuracy    FLOAT,
    treatmentAccuracy  FLOAT,
    controlSampleSize  INTEGER,
    treatmentSampleSize INTEGER,
    result             VARCHAR(32),                  -- activated/deprecated/continue/insufficient
    decidedAt          TIMESTAMPTZ
);

-- 用户反馈表
CREATE TABLE user_feedback (
    feedbackId         VARCHAR(64) PRIMARY KEY,
    reportId           VARCHAR(64) REFERENCES reports(reportId),
    userId             VARCHAR(64) NOT NULL,
    feedbackType       VARCHAR(32) NOT NULL,
    rating             INTEGER,
    comments           TEXT,
    specificIssues     JSONB,
    submittedAt        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 索引
CREATE INDEX idx_feedback_records_target ON feedback_records(targetSystem, targetId);
CREATE INDEX idx_feedback_records_type ON feedback_records(feedbackType, appliedAt DESC);
CREATE INDEX idx_source_stats_period ON source_accuracy_stats(period, periodStart DESC);
CREATE INDEX idx_error_patterns_period ON reasoning_error_patterns(periodStart DESC);
CREATE INDEX idx_ab_tests_prompt ON prompt_ab_tests(promptType, startTime DESC);
```

---

## 8. 定时任务设计

### 8.1 任务调度

```python
# OpenClaw Heartbeat 触发的 Feedback Loop 任务
FEEDBACK_TASKS = [
    {
        "taskName": "verify_predictions_weekly",
        "schedule": "0 9 * * 1",                # 每周一 9:00
        "description": "验证待验证预测项",
        "action": "verifyPredictions"
    },
    {
        "taskName": "apply_source_feedback_weekly",
        "schedule": "0 10 * * 1",               # 每周一 10:00
        "description": "应用信源权重调整",
        "action": "applySourceFeedback"
    },
    {
        "taskName": "apply_graph_feedback_weekly",
        "schedule": "0 11 * * 1",               # 每周一 11:00
        "description": "校准 KG 边权重",
        "action": "applyGraphFeedback"
    },
    {
        "taskName": "identify_error_patterns_monthly",
        "schedule": "0 9 * * 2",                # 每月第一个周二
        "description": "识别推理错误模式",
        "action": "identifyReasoningErrors"
    },
    {
        "taskName": "iterate_prompt_monthly",
        "schedule": "0 10 * * 2",               # 每月第一个周二
        "description": "迭代 prompt 版本",
        "action": "iteratePrompt"
    },
    {
        "taskName": "evaluate_ab_tests_weekly",
        "schedule": "0 12 * * 1",               # 每周一 12:00
        "description": "评估 A/B 测试结果",
        "action": "evaluateABTest"
    },
    {
        "taskName": "refresh_accuracy_stats_daily",
        "schedule": "0 2 * * *",                # 每日 2:00
        "description": "刷新准确率统计物化视图",
        "action": "refreshAccuracyStats"
    }
]
```

### 8.2 任务执行流程

```
每周一 9:00 - verify_predictions_weekly
    │
    ▼ 查询待验证预测 → 查询实际结果 → 计算准确度 → 更新状态
    │
    ▼
每周一 10:00 - apply_source_feedback_weekly
    │
    ▼ 聚合信源准确率 → 计算权重调整 → 调用 S3 API
    │
    ▼
每周一 11:00 - apply_graph_feedback_weekly
    │
    ▼ 聚合路径准确率 → 校准边权重 → 调用 KG API
    │
    ▼
每周一 12:00 - evaluate_ab_tests_weekly
    │
    ▼ 评估 A/B 测试 → 激活/废弃新 prompt
```

---

## 9. 与各层的集成

### 9.1 反馈到 S3

```python
# Layer 5 → S3 的 API 调用
POST /api/v1/s3/sources/{sourceId}/authority
{
  "newAuthority": 0.85,
  "reason": "历史准确率 0.80",
  "sampleSize": 15,
  "adjustedBy": "feedback_loop",
  "adjustedAt": "2026-06-21T10:00:00Z"
}
```

### 9.2 反馈到 KG

```python
# Layer 5 → KG 的 API 调用
POST /api/v1/kg/edges/{edgeId}/base-weight
{
  "newBaseWeight": 0.88,
  "reason": "路径历史准确率 0.80",
  "sampleSize": 10,
  "adjustedBy": "feedback_loop",
  "adjustedAt": "2026-06-21T11:00:00Z"
}
```

### 9.3 反馈到 Layer 3

```python
# Layer 5 → Layer 3 的 prompt 更新
POST /api/v1/layer3/prompts/{promptType}/activate
{
  "versionId": "supply_demand_v1.2",
  "reason": "A/B 测试准确率提升 7%",
  "controlAccuracy": 0.68,
  "treatmentAccuracy": 0.75,
  "activatedBy": "feedback_loop",
  "activatedAt": "2026-06-21T12:00:00Z"
}
```

---

## 10. 系统健康度计算

```python
def calculateSystemHealth():
    """
    计算系统健康度（0-100）
    :return: 健康度评分
    """
    # 1. 预测准确率维度（权重 30%）
    predictionScore = min(100, predictionAccuracy * 100 / 0.70 * 100)  # 目标 70%
    
    # 2. 信源质量维度（权重 25%）
    top5SourceAccuracy = getTop5SourceAccuracy()
    sourceScore = min(100, top5SourceAccuracy * 100 / 0.70 * 100)
    
    # 3. 图谱准确率维度（权重 20%）
    pathAccuracy = getPathAccuracy()
    graphScore = min(100, pathAccuracy * 100 / 0.65 * 100)
    
    # 4. 推理质量维度（权重 15%）
    errorRate = getErrorRate()
    reasoningScore = max(0, 100 - errorRate * 200)
    
    # 5. 系统稳定性维度（权重 10%）
    uptime = getSystemUptime()
    stabilityScore = uptime * 100
    
    # 综合健康度
    healthScore = (
        predictionScore * 0.30 +
        sourceScore * 0.25 +
        graphScore * 0.20 +
        reasoningScore * 0.15 +
        stabilityScore * 0.10
    )
    
    return {
        "overall": healthScore,
        "dimensions": {
            "prediction": predictionScore,
            "source": sourceScore,
            "graph": graphScore,
            "reasoning": reasoningScore,
            "stability": stabilityScore
        },
        "trend": compareWithLastWeek(healthScore)
    }
```

---

## 11. 实施路线图

### Phase 8：预测验证引擎（1 周）

- [ ] 实现预测验证定时任务
- [ ] 实现 4 类预测的实际结果查询
- [ ] 实现准确度计算（方向/幅度/时点）
- [ ] 实现预测状态更新
- [ ] 数据库表创建

### Phase 9：反馈通道（1 周）

- [ ] 实现信源反馈通道（→ S3）
- [ ] 实现推理反馈通道（→ Layer 3）
- [ ] 实现图谱反馈通道（→ KG）
- [ ] 实现 Prompt 反馈通道（→ Layer 3）
- [ ] 反馈记录归档

### Phase 10：Prompt 迭代（1 周）

- [ ] 实现 Prompt 版本管理
- [ ] 实现 A/B 测试框架
- [ ] 实现 A/B 测试评估
- [ ] 实现 Prompt 自动迭代

### Phase 11：评估仪表盘（3 天）

- [ ] 实现系统健康度计算
- [ ] 实现 Dashboard API
- [ ] 实现 Dashboard 前端
- [ ] 实现用户反馈接入

---

## 12. 风险与缓解

| 风险 | 影响 | 缓解措施 |
|------|------|---------|
| 预测验证数据源不可用 | 验证延迟 | 多源冗余 + 人工补录 |
| 样本量不足 | 权重调整不可靠 | 最低样本量阈值（5/3） |
| A/B 测试污染 | 结果不可信 | 流量隔离 + 时间窗口 |
| Prompt 迭代倒退 | 准确率下降 | 回滚机制 + 显著性检验 |
| 反馈过度调整 | 系统震荡 | 调整幅度上限 + 冷却期 |
| 人工反馈偏差 | 权重失真 | 反馈加权 + 异常检测 |

---

## 13. Loop Engineering 完整闭环

至此，Loop Engineering 产业版的 5 层架构设计完成。完整闭环如下：

```
┌─────────────────────────────────────────────────────────────────┐
│              Loop Engineering 产业版完整闭环                      │
│                                                                  │
│  ┌──────────────────────────────────────────────────────┐      │
│  │  Layer 0: Data Ingestion                             │      │
│  │  信源抓取（SEC/RSS/arXiv/X/Reddit/Newsletter）        │      │
│  └──────────────────────┬───────────────────────────────┘      │
│                         ↓                                        │
│  ┌──────────────────────────────────────────────────────┐      │
│  │  Layer 1: Signal Scoring (S3)                        │      │
│  │  信号提取 + 6 维评分 + 冲突检测 + 衰减                │      │
│  └──────────────────────┬───────────────────────────────┘      │
│                         ↓                                        │
│  ┌──────────────────────────────────────────────────────┐      │
│  │  Layer 2: Knowledge Graph (KG)                       │      │
│  │  产业结构图 + 动态权重 + 传导路径                     │      │
│  └──────────────────────┬───────────────────────────────┘      │
│                         ↓                                        │
│  ┌──────────────────────────────────────────────────────┐      │
│  │  Layer 3: Reasoning Loop (OpenClaw Agent Loop)       │      │
│  │  4 类推理：供需/技术/传导/公司                        │      │
│  └──────────────────────┬───────────────────────────────┘      │
│                         ↓                                        │
│  ┌──────────────────────────────────────────────────────┐      │
│  │  Layer 4: Report Generator                           │      │
│  │  报告生成 + 多渠道推送 + 预测提取                     │      │
│  └──────────────────────┬───────────────────────────────┘      │
│                         ↓                                        │
│  ┌──────────────────────────────────────────────────────┐      │
│  │  Layer 5: Feedback Loop (本层)                       │      │
│  │  预测验证 + 4 类反馈通道 + 评估仪表盘                 │      │
│  └──────────────────────┬───────────────────────────────┘      │
│                         │                                        │
│         ┌───────────────┼───────────────┐                       │
│         ↓               ↓               ↓                       │
│    → S3 信源权重    → KG 边权重    → Layer 3 Prompt             │
│    (authorityScore) (baseWeight)    (版本迭代)                  │
│         │               │               │                       │
│         └───────────────┴───────────────┘                       │
│                         │                                        │
│                         ↓                                        │
│              系统越用越准（Loop 的本质）                          │
│                                                                  │
└─────────────────────────────────────────────────────────────────┘
```

---

## 14. 后续步骤

5 层架构设计全部完成。下一步进入**实施阶段**：

1. **Phase 1: S3 MVP 实施**（2 周）
   - 信源 Adapter 开发
   - Extract Agent 开发
   - Score Engine 开发
   - Export API 开发

2. **MCP 插件代码实现**
   - S3/KG/Report 工具的 Python 代码

3. **项目脚手架搭建**
   - Docker Compose 配置
   - 数据库初始化脚本
   - OpenClaw 配置文件

---

**文档结束**

**Loop Engineering 产业版 5 层架构设计全部完成** ✅
