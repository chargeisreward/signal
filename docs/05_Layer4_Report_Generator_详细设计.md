# Loop Engineering — Layer 4 Report Generator 详细设计

> **文档版本**：v1.0
> **日期**：2026-06-21
> **模块定位**：Loop Engineering 产业认知闭环系统的第四层（Layer 4）
> **执行底座**：OpenClaw Tools + Gateway
> **依赖关系**：上游依赖 Layer 3 的 4 个 model_delta；下游供用户订阅 + Feedback Loop

---

## 1. 概述

### 1.1 系统定位

Layer 4 是 Loop Engineering 的**报告生成与分发层**。它把 Layer 3 输出的结构化 model_delta 转化为**人类可读的产业分析报告**，并通过多渠道推送给订阅者。

> **核心原则**：report is not the end, but the trigger for feedback.
> 报告不仅是输出，更是 Feedback Loop 的起点——每份报告都含可验证的预测，供后续评估。

### 1.2 在 Loop Engineering 中的位置

```
┌─────────────────────────────────────────────────────────────────┐
│                    Loop Engineering 产业版                       │
│                                                                  │
│  Layer 0/1/2: 数据 → 信号 → 图谱                                │
│                                                                  │
│  ┌──────────────────────────────────────────────────────┐      │
│  │  Layer 3: Reasoning Loop (OpenClaw Agent Loop)       │      │
│  │  → 输出 4 个 model_delta                              │      │
│  └──────────────────────┬───────────────────────────────┘      │
│                         │                                        │
│                         ▼                                        │
│  ┌──────────────────────────────────────────────────────┐      │
│  │  Layer 4: Report Generator (本层)                    │      │
│  │  ┌────────────┐  ┌────────────┐  ┌────────────┐     │      │
│  │  │ 模板引擎   │→ │ 渠道适配器 │→ │ 归档检索   │     │      │
│  │  │ (LLM+模板) │  │ (Gateway)  │  │ (Postgres) │     │      │
│  │  └────────────┘  └────────────┘  └────────────┘     │      │
│  └──────────────────────┬───────────────────────────────┘      │
│                         │                                        │
│                         ▼                                        │
│  ┌──────────────────────────────────────────────────────┐      │
│  │  Layer 5: Feedback Loop                              │      │
│  │  ← 报告中的预测被验证/证伪                            │      │
│  └──────────────────────────────────────────────────────┘      │
│                                                                  │
└─────────────────────────────────────────────────────────────────┘
```

### 1.3 设计目标

| 目标 | 量化指标 | 优先级 |
|------|---------|--------|
| 多报告类型 | 日报/周报/事件驱动/月度复盘 | P0 |
| 多渠道推送 | Telegram/微信/飞书/Webhook/邮件 | P0 |
| 报告可追溯 | 每份报告关联 signalId + deltaId | P0 |
| 预测可验证 | 每份报告含可验证预测项 | P0 |
| 报告归档 | 全量归档 + 全文检索 | P1 |
| 订阅管理 | 用户可订阅特定主题/公司 | P1 |
| 报告质量 | 人工评分 > 4/5 | P2 |

---

## 2. 总体架构

### 2.1 Report Generator 组件图

```
┌─────────────────────────────────────────────────────────────────────┐
│                    Layer 4: Report Generator                         │
│                                                                      │
│  ┌──────────────────────────────────────────────────────────────┐  │
│  │              报告生成引擎（Report Engine）                     │  │
│  │                                                              │  │
│  │  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐   │  │
│  │  │ Delta    │→ │ Template │→ │ LLM      │→ │ Report   │   │  │
│  │  │ Assembler│  │ Selector │  │ Renderer │  │ Validator│   │  │
│  │  │ (汇总4个 │  │ (选模板) │  │ (LLM生成)│  │ (校验)   │   │  │
│  │  │  delta)  │  │          │  │          │  │          │   │  │
│  │  └──────────┘  └──────────┘  └──────────┘  └──────────┘   │  │
│  └──────────────────────────────────────────────────────────────┘  │
│         │                                                            │
│         ▼                                                            │
│  ┌──────────────────────────────────────────────────────────────┐  │
│  │              渠道适配器（Channel Adapters）                    │  │
│  │                                                              │  │
│  │  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐   │  │
│  │  │ Telegram │  │ 微信     │  │ 飞书     │  │ Webhook  │   │  │
│  │  │ Adapter  │  │ Adapter  │  │ Adapter  │  │ Adapter  │   │  │
│  │  └──────────┘  └──────────┘  └──────────┘  └──────────┘   │  │
│  │                                                              │  │
│  │  ┌──────────┐  ┌──────────┐                                │  │
│  │  │ Email    │  │ Dashboard│                                │  │
│  │  │ Adapter  │  │ Adapter  │                                │  │
│  │  └──────────┘  └──────────┘                                │  │
│  └──────────────────────────────────────────────────────────────┘  │
│         │                                                            │
│         ▼                                                            │
│  ┌──────────────────────────────────────────────────────────────┐  │
│  │              归档与检索（Archive & Search）                    │  │
│  │                                                              │  │
│  │  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐   │  │
│  │  │ Report   │  │ Version  │  │ Full-text│  │ Prediction│  │  │
│  │  │ Store    │  │ Manager  │  │ Search   │  │ Tracker   │  │  │
│  │  │ (PG)     │  │          │  │ (pgvector)│  │           │  │  │
│  │  └──────────┘  └──────────┘  └──────────┘  └──────────┘   │  │
│  └──────────────────────────────────────────────────────────────┘  │
│                                                                      │
└─────────────────────────────────────────────────────────────────────┘
```

### 2.2 核心组件职责

| 组件 | 职责 | 实现方式 |
|------|------|---------|
| **Delta Assembler** | 汇总 Layer 3 的 4 个 model_delta | Python 脚本（确定性） |
| **Template Selector** | 根据报告类型选择模板 | 规则引擎（确定性） |
| **LLM Renderer** | 用 LLM 把 delta + 模板渲染为报告 | OpenClaw 子 Agent E（大模型） |
| **Report Validator** | 校验报告完整性 + 提取预测项 | Python 脚本 + LLM |
| **Channel Adapters** | 适配各推送渠道格式 | OpenClaw Gateway + 自定义适配器 |
| **Report Store** | 报告全量归档 | Postgres |
| **Version Manager** | 报告版本管理（修订/重发） | Postgres |
| **Full-text Search** | 报告全文检索 | pgvector |
| **Prediction Tracker** | 提取并跟踪报告中的预测 | Postgres + 定时任务 |

---

## 3. 报告类型设计

### 3.1 报告类型矩阵

| 报告类型 | 触发方式 | 频率 | 内容深度 | 推送渠道 | 优先级 |
|---------|---------|------|---------|---------|--------|
| **日报** | Heartbeat（每日 8:00） | 每日 | 中等 | Telegram + 微信 | P0 |
| **周报** | Heartbeat（每周一 9:00） | 每周 | 深度 | Telegram + 邮件 | P0 |
| **事件驱动报告** | S3/KG Webhook | 事件触发 | 深度 | Telegram + 微信 + 飞书 | P0 |
| **月度复盘** | Heartbeat（每月 1 日） | 每月 | 复盘 | 邮件 + Dashboard | P1 |
| **公司专题** | 用户订阅/手动触发 | 按需 | 深度 | 订阅渠道 | P1 |
| **技术路线专题** | 用户订阅/手动触发 | 按需 | 深度 | 订阅渠道 | P2 |

### 3.2 报告生成决策树

```
触发事件
    │
    ├── Heartbeat（每日 8:00）──▶ 生成日报
    │
    ├── Heartbeat（每周一 9:00）──▶ 生成周报
    │
    ├── S3 Webhook（eventScore > 80）──▶ 生成事件驱动报告
    │
    ├── Heartbeat（每月 1 日）──▶ 生成月度复盘
    │
    └── 用户请求（API/消息）──▶ 生成专题报告
```

---

## 4. 报告模板引擎

### 4.1 模板系统设计

模板系统采用**三层结构**：骨架模板 + 章节模板 + 渲染指令。

```python
# 报告模板 Schema
reportTemplate = {
    "templateId": "tpl_daily_v1",
    "reportType": "daily",                  # daily/weekly/event/monthly/topic
    "version": "1.0",
    "skeleton": {                           # 骨架模板（章节结构）
        "title": "AI 产业日报 — {date}",
        "sections": [
            "executive_summary",
            "supply_side",
            "demand_side",
            "tech_shifts",
            "impact_propagation",
            "company_impact",
            "risk_scenarios",
            "signal_references"
        ]
    },
    "sectionTemplates": {                   # 章节模板
        "executive_summary": {
            "requiredDeltas": ["supply_demand_delta", "company_impact_delta"],
            "renderInstruction": "用一句话总结当日最重要的产业变化，含触发事件、整体判断、置信度",
            "maxLength": 200
        },
        "supply_side": {
            "requiredDeltas": ["supply_demand_delta"],
            "renderInstruction": "列出关键瓶颈环节（constraint > 0.8），含约束强度、趋势、预计缓解时间",
            "format": "table"
        }
        # ... 其他章节
    },
    "renderConfig": {
        "llmModel": "claude-sonnet-4",      # 渲染用 LLM
        "maxTokens": 4000,
        "temperature": 0.3,                 # 低温度保证一致性
        "language": "zh"                    # 中文输出
    }
}
```

### 4.2 日报模板（完整）

```markdown
# AI 产业日报 — {date}

## 📊 Executive Summary

{LLM 生成：一句话总结当日最重要的产业变化}

- **触发事件**：{eventId} — {eventTitle}
- **整体判断**：{overallStatus}（严重度：{severity}/1.0）
- **置信度**：{confidence}

---

## 🔋 供给侧变化

### 关键瓶颈环节

| 环节 | 约束强度 | 趋势 | 预计缓解 | 置信度 |
|------|---------|------|---------|--------|
| {node} | {constraint} | {direction} | {estimatedDuration} | {confidence} |

### 供给信号（近 24 小时）

- **{company}**：{metric} {direction}（score: {score}）
  - 来源：{sourceName}
  - 详情：{signalDetail}

---

## 📈 需求侧变化

### 需求增长指标

| 指标 | 增长率 | 信号评分 | 趋势 |
|------|--------|---------|------|
| {metric} | {growth} | {score} | {trend} |

### 供需缺口分析

| 环节 | 供给增长 | 需求增长 | 缺口 | 状态 |
|------|---------|---------|------|------|
| {node} | {supplyGrowth} | {demandGrowth} | {gap} | {status} |

---

## 🔬 技术路线变化

### 技术代际切换

- **{category}**：{from} → {to}
  - 切换时点：{transitionTiming}
  - 对供给影响：{impactOnSupply}
  - 对需求影响：{impactOnDemand}
  - 置信度：{confidence}

### 架构变化

- {from} → {to}（{timeline}）
  - 影响：{impact}

### 国产替代进度

| 领域 | 进度 | 差距 | 预计追平 |
|------|------|------|---------|
| {field} | {progress} | {gap} | {estimatedParity} |

---

## 🌐 影响传导

### 关键传导路径

**路径 1**：{path}
- 影响强度：{pathStrength}
- 传导时滞：{timeLag}
- 方向：{direction}

### 二阶效应

- {effect}（概率：{probability}，时间：{timeline}）

---

## 🏢 公司影响

### 全球公司

| 公司 | 代码 | 影响方向 | 幅度 | 营收影响 | 时间维度 | 建议 | 置信度 |
|------|------|---------|------|---------|---------|------|--------|
| {company} | {ticker} | {direction} | {magnitude} | {revenueImpact} | {timeHorizon} | {action} | {confidence} |

**重点公司解读**：
- **{company}**：{reasoning}

### 中国公司

| 公司 | 代码 | 影响方向 | 幅度 | 影响类型 | 置信度 |
|------|------|---------|------|---------|--------|
| {company} | {ticker} | {direction} | {magnitude} | {impactType} | {confidence} |

---

## ⚠️ 风险情景

### 竞争假设

| 假设 | 权重 | 关键证据 |
|------|------|---------|
| {hypothesis} | {weight} | {evidence} |

### 关键不确定性

- {uncertainty1}
- {uncertainty2}

---

## 📋 本报告预测项（供后续验证）

| 编号 | 预测内容 | 预测方向 | 预测时点 | 置信度 |
|------|---------|---------|---------|--------|
| P1 | {prediction1} | {direction} | {timing} | {confidence} |
| P2 | {prediction2} | {direction} | {timing} | {confidence} |

---

## 📎 信号引用

- {signalId}: {metric} {direction}（score: {score}, source: {sourceName}）
- ...

---

*报告由 Loop Engineering 系统自动生成*
*生成时间：{generatedAt} | 报告ID：{reportId} | 模板版本：{templateVersion}*
*整体置信度：{overall_confidence}*
```

### 4.3 事件驱动报告模板

```markdown
# 🚨 产业事件深度分析 — {eventTitle}

## 事件概述

| 字段 | 值 |
|------|-----|
| 事件 ID | {eventId} |
| 触发时间 | {timestamp} |
| 事件评分 | {eventScore}/100 |
| 主导方向 | {dominantDirection} |
| 共识度 | {directionConsensus} |
| 支撑信号数 | {signalCount} |

## 事件背景

{LLM 生成：事件背景描述，含 2-3 段}

## 📊 影响分析

### 1. 供需影响

{supplyDemandDelta.trendAnalysis}

**瓶颈变化**：
- {bottleneck1}
- {bottleneck2}

### 2. 技术影响

{techRoadmapDelta 的关键发现}

**技术切换**：
- {techShift1}

### 3. 传导路径

**主传导路径**：
{path} → 影响强度: {pathStrength}，时滞: {timeLag}

**二阶效应**：
- {effect1}（概率: {probability}）

### 4. 公司影响

**受益方**：
- {beneficiary1}: {impact}

**受损方**：
- {casualty1}: {impact}

## 🎯 竞争假设

| 假设 | 权重 | 关键证据 |
|------|------|---------|
| {hypothesis1} | {weight1} | {evidence1} |
| {hypothesis2} | {weight2} | {evidence2} |

## 📌 行动建议

### 短期（1-2 周）
- {shortTermAction1}
- {shortTermAction2}

### 中期（1-3 个月）
- {mediumTermAction1}

### 长期（3-12 个月）
- {longTermAction1}

## 🔍 监控点

- {monitorPoint1}
- {monitorPoint2}

## 📋 本报告预测项

| 编号 | 预测内容 | 预测时点 | 验证方式 |
|------|---------|---------|---------|
| P1 | {prediction1} | {timing} | {verificationMethod} |

---

*事件驱动报告 | 报告ID：{reportId} | 置信度：{confidence}*
*触发事件：{eventId}*
```

### 4.4 周报模板

```markdown
# AI 产业周报 — 第 {weekNumber} 周（{dateRange}）

## 📊 本周概览

{LLM 生成：本周 AI 产业最重要的 3 个变化}

1. {topChange1}
2. {topChange2}
3. {topChange3}

## 📈 本周供需变化总结

### 供需平衡演变

| 指标 | 周初 | 周末 | 变化 |
|------|------|------|------|
| HBM 约束 | {startValue} | {endValue} | {delta} |
| GPU 约束 | {startValue} | {endValue} | {delta} |

### 本周关键事件

| 事件 | 评分 | 方向 | 影响环节 |
|------|------|------|---------|
| {event1} | {score} | {direction} | {impact} |

## 🔬 技术路线进展

{本周技术路线的关键进展}

## 🏢 公司影响汇总

### 本周受益公司 TOP 3

1. {company1}: {impact}
2. {company2}: {impact}
3. {company3}: {impact}

### 本周受损公司 TOP 3

1. {company1}: {impact}
2. {company2}: {impact}

## 📊 上周预测验证

| 预测 | 预测方向 | 实际结果 | 准确度 |
|------|---------|---------|--------|
| {prediction1} | {direction} | {actual} | {accuracy} |

**本周预测准确率**：{accuracyRate}

## 📋 下周关注

- {focusPoint1}
- {focusPoint2}

## 📋 本周预测项

| 编号 | 预测内容 | 预测时点 |
|------|---------|---------|
| P1 | {prediction1} | {timing} |

---

*周报 | 报告ID：{reportId} | 周期：{dateRange}*
```

---

## 5. LLM 渲染流程

### 5.1 渲染流程图

```
4 个 model_delta
    │
    ▼
[Delta Assembler]
    │ 汇总为 reportContext
    ▼
[Template Selector]
    │ 选择模板（日报/周报/事件驱动）
    ▼
[LLM Renderer]（OpenClaw 子 Agent E）
    │
    ├── 1. 加载 SOUL.md（产业分析师人格）
    ├── 2. 加载模板骨架
    ├── 3. 逐章节渲染
    │    ├── executive_summary: LLM 生成摘要
    │    ├── supply_side: 格式化表格 + LLM 解读
    │    ├── demand_side: 格式化表格 + LLM 解读
    │    ├── tech_shifts: LLM 生成技术分析
    │    ├── impact_propagation: LLM 生成传导分析
    │    ├── company_impact: 格式化表格 + LLM 解读
    │    └── risk_scenarios: LLM 生成风险分析
    ├── 4. 提取预测项（Prediction Tracker）
    └── 5. 生成完整报告
    │
    ▼
[Report Validator]
    │ 校验：章节完整性 + 预测项提取 + 信号引用
    ▼
最终报告（Markdown）
```

### 5.2 渲染 Prompt 设计

```python
REPORT_RENDER_PROMPT = """
你是 AI 算力产业分析报告撰写专家。

## 任务
基于以下 4 个 model_delta，生成{reportType}报告。

## 输入
- 供需平衡 delta: {supplyDemandDelta}
- 技术路线 delta: {techRoadmapDelta}
- 影响传导 delta: {impactPropagationDelta}
- 公司映射 delta: {companyImpactDelta}

## 模板
{templateSkeleton}

## 渲染要求
1. 严格按模板章节顺序生成
2. 每个结论必须引用 signalId
3. 表格数据直接从 delta 提取，不做修改
4. 文字解读由你生成，需简洁专业
5. 提取 3-5 个可验证预测项，放入"本报告预测项"章节
6. 中文输出，技术术语保留英文

## 预测项要求
- 必须可验证（有明确的时点和方向）
- 必须有时效（1-12 个月内可验证）
- 必须含置信度

## 输出
完整 Markdown 报告
"""
```

### 5.3 预测项提取

```python
def extractPredictions(reportMarkdown, deltas):
    """
    从报告和 delta 中提取可验证预测项
    :param reportMarkdown: 报告 Markdown
    :param deltas: 4 个 model_delta
    :return: 预测项列表
    """
    predictions = []
    
    # 从公司映射 delta 提取
    for company in deltas["company_impact_delta"]["globalCompanies"]:
        if company["confidence"] > 0.6:
            predictions.append({
                "predictionId": f"pred_{company['ticker']}_{date}",
                "type": "company_impact",
                "company": company["company"],
                "ticker": company["ticker"],
                "prediction": f"{company['company']} 营收影响 {company['revenueImpact']}",
                "direction": company["impactDirection"],
                "predictedTiming": company["timeToImpact"],
                "confidence": company["confidence"],
                "verificationMethod": "财报数据",
                "expiresAt": predictedTiming + 90  # 天
            })
    
    # 从供需 delta 提取
    for bottleneck in deltas["supply_demand_delta"]["bottlenecks"]:
        predictions.append({
            "predictionId": f"pred_{bottleneck['node']}_{date}",
            "type": "supply_constraint",
            "node": bottleneck["node"],
            "prediction": f"{bottleneck['node']} 约束 {bottleneck['direction']}",
            "direction": bottleneck["direction"],
            "predictedTiming": bottleneck["estimatedDuration"],
            "confidence": 0.7 if bottleneck["confidence"] == "high" else 0.5,
            "verificationMethod": "TrendForce 数据",
            "expiresAt": 180
        })
    
    return predictions
```

---

## 6. 渠道适配器设计

### 6.1 渠道适配器接口

```python
class ChannelAdapter:
    """渠道适配器基类"""
    
    def format(self, reportMarkdown, channelConfig):
        """
        格式化报告为渠道特定格式
        :param reportMarkdown: 原始 Markdown 报告
        :param channelConfig: 渠道配置
        :return: 渠道特定格式的消息
        """
        raise NotImplementedError
    
    def send(self, formattedMessage, recipients):
        """
        发送消息到渠道
        :param formattedMessage: 格式化后的消息
        :param recipients: 接收者列表
        :return: 发送结果
        """
        raise NotImplementedError
```

### 6.2 Telegram 适配器

```python
class TelegramAdapter(ChannelAdapter):
    """Telegram 渠道适配器"""
    
    def format(self, reportMarkdown, channelConfig):
        """
        格式化为 Telegram 消息
        - MarkdownV2 格式
        - 消息长度限制 4096 字符，超长分段
        - 表格转为等宽文本
        """
        # 1. 转换 Markdown 表格为等宽文本
        # 2. 按 4096 字符分段
        # 3. 添加分段标识（1/3, 2/3...）
        pass
    
    def send(self, formattedMessage, recipients):
        """
        通过 OpenClaw Gateway 发送到 Telegram
        """
        # 调用 OpenClaw Gateway Telegram 推送
        pass
```

### 6.3 微信适配器

```python
class WeChatAdapter(ChannelAdapter):
    """微信公众号适配器"""
    
    def format(self, reportMarkdown, channelConfig):
        """
        格式化为微信公众号消息
        - HTML 格式
        - 图片需上传素材库
        - 摘要 + 正文分离
        """
        # 1. Markdown 转 HTML
        # 2. 生成摘要（前 120 字）
        # 3. 图片上传微信素材库
        pass
    
    def send(self, formattedMessage, recipients):
        """
        通过微信公众号 API 推送
        """
        pass
```

### 6.4 飞书适配器

```python
class FeishuAdapter(ChannelAdapter):
    """飞书机器人适配器"""
    
    def format(self, reportMarkdown, channelConfig):
        """
        格式化为飞书富文本消息
        - 支持富文本卡片
        - 支持交互按钮（查看详情/订阅/反馈）
        """
        # 1. 转换为飞书卡片 JSON
        # 2. 添加交互按钮
        pass
```

### 6.5 Webhook 适配器

```python
class WebhookAdapter(ChannelAdapter):
    """Webhook 适配器（供外部系统集成）"""
    
    def format(self, reportMarkdown, channelConfig):
        """
        格式化为 JSON payload
        - 含完整报告 + 结构化数据
        """
        return {
            "reportId": reportId,
            "reportType": reportType,
            "generatedAt": timestamp,
            "markdown": reportMarkdown,
            "deltas": deltas,
            "predictions": predictions
        }
    
    def send(self, formattedMessage, recipients):
        """
        POST 到订阅者的 webhook URL
        """
        pass
```

### 6.6 Dashboard 适配器

```python
class DashboardAdapter(ChannelAdapter):
    """Web Dashboard 适配器"""
    
    def format(self, reportMarkdown, channelConfig):
        """
        格式化为前端可渲染的 JSON
        - 含 Markdown + 结构化数据 + 图表数据
        """
        return {
            "reportId": reportId,
            "markdown": reportMarkdown,
            "charts": generateChartData(deltas),
            "tables": extractTables(deltas)
        }
```

---

## 7. 订阅管理

### 7.1 订阅模型

```python
# 订阅者 Schema
subscriber = {
    "subscriberId": "sub_001",
    "name": "张三",
    "channels": [                           # 订阅渠道
        {"type": "telegram", "chatId": "123456"},
        {"type": "email", "address": "zhangsan@example.com"}
    ],
    "subscriptions": [                      # 订阅内容
        {
            "reportType": "daily",          # 日报/周报/事件驱动
            "filters": {                    # 过滤条件
                "minScore": 70,
                "companies": ["NVDA", "TSM"],   # 只关注特定公司
                "topics": ["HBM", "GPU"],       # 只关注特定主题
                "regions": ["CN", "US"]         # 只关注特定区域
            }
        },
        {
            "reportType": "event_driven",
            "filters": {
                "minScore": 80               # 只推送重大事件
            }
        }
    ],
    "timezone": "Asia/Shanghai",
    "active": true,
    "createdAt": "2026-06-21T00:00:00Z"
}
```

### 7.2 订阅过滤逻辑

```python
def shouldSendReport(subscriber, report, deltas):
    """
    判断是否向订阅者发送报告
    :param subscriber: 订阅者
    :param report: 报告
    :param deltas: 4 个 model_delta
    :return: 是否发送
    """
    for sub in subscriber["subscriptions"]:
        # 检查报告类型匹配
        if sub["reportType"] != report["reportType"]:
            continue
        
        filters = sub["filters"]
        
        # 检查最低评分
        if report["overallScore"] < filters.get("minScore", 0):
            continue
        
        # 检查公司过滤
        if "companies" in filters:
            reportCompanies = extractCompaniesFromDeltas(deltas)
            if not set(reportCompanies).intersection(filters["companies"]):
                continue
        
        # 检查主题过滤
        if "topics" in filters:
            reportTopics = extractTopicsFromDeltas(deltas)
            if not set(reportTopics).intersection(filters["topics"]):
                continue
        
        return True
    
    return False
```

---

## 8. 报告归档与检索

### 8.1 数据库设计

```sql
-- 报告主表
CREATE TABLE reports (
    reportId           VARCHAR(64) PRIMARY KEY,
    reportType         VARCHAR(32) NOT NULL,         -- daily/weekly/event/monthly/topic
    title              TEXT NOT NULL,
    markdown           TEXT NOT NULL,                -- 完整 Markdown
    html               TEXT,                         -- HTML 版本（可选）
    triggerEventId     VARCHAR(64),                  -- 触发事件 ID（事件驱动报告）
    deltas             JSONB NOT NULL,               -- 4 个 model_delta
    overallScore       FLOAT NOT NULL,               -- 报告综合分
    overallConfidence  FLOAT NOT NULL,
    templateVersion    VARCHAR(16) NOT NULL,
    generatedAt        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    generatedBy        VARCHAR(64) NOT NULL,         -- 生成者（OpenClaw session ID）
    status             VARCHAR(32) DEFAULT 'published',  -- draft/published/archived
    embedding          vector(1536)                  -- 全文检索向量
);

-- 报告版本表（修订历史）
CREATE TABLE report_versions (
    versionId          BIGSERIAL PRIMARY KEY,
    reportId           VARCHAR(64) NOT NULL REFERENCES reports(reportId),
    version            INTEGER NOT NULL,
    markdown           TEXT NOT NULL,
    changeReason       TEXT,
    createdAt          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(reportId, version)
);

-- 预测项表（从报告提取的可验证预测）
CREATE TABLE predictions (
    predictionId       VARCHAR(64) PRIMARY KEY,
    reportId           VARCHAR(64) NOT NULL REFERENCES reports(reportId),
    type               VARCHAR(32) NOT NULL,         -- company_impact/supply_constraint/tech_shift
    prediction         TEXT NOT NULL,
    direction          VARCHAR(32),
    predictedTiming    VARCHAR(64),
    confidence         FLOAT NOT NULL,
    verificationMethod VARCHAR(128),
    status             VARCHAR(32) DEFAULT 'pending',  -- pending/verified/falsified/expired
    actualOutcome      TEXT,                          -- 实际结果
    accuracyScore      FLOAT,                         -- 准确度 0-1
    verifiedAt         TIMESTAMPTZ,
    expiresAt          TIMESTAMPTZ NOT NULL,
    createdAt          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 推送记录表
CREATE TABLE report_deliveries (
    deliveryId         BIGSERIAL PRIMARY KEY,
    reportId           VARCHAR(64) NOT NULL REFERENCES reports(reportId),
    subscriberId       VARCHAR(64) NOT NULL,
    channel            VARCHAR(32) NOT NULL,         -- telegram/wechat/feishu/email/webhook
    status             VARCHAR(32) NOT NULL,         -- sent/failed/retry
    sentAt             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    errorMessage       TEXT,
    responsePayload    JSONB
);

-- 订阅者表
CREATE TABLE subscribers (
    subscriberId       VARCHAR(64) PRIMARY KEY,
    name               VARCHAR(128),
    channels           JSONB NOT NULL,
    subscriptions      JSONB NOT NULL,
    timezone           VARCHAR(64) DEFAULT 'Asia/Shanghai',
    active             BOOLEAN DEFAULT true,
    createdAt          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updatedAt          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 索引
CREATE INDEX idx_reports_type_date ON reports(reportType, generatedAt DESC);
CREATE INDEX idx_reports_event ON reports(triggerEventId);
CREATE INDEX idx_reports_score ON reports(overallScore DESC);
CREATE INDEX idx_predictions_status ON predictions(status, expiresAt);
CREATE INDEX idx_predictions_report ON predictions(reportId);
CREATE INDEX idx_deliveries_report ON report_deliveries(reportId);
CREATE INDEX idx_reports_embedding ON reports USING ivfflat (embedding vector_cosine_ops);
```

### 8.2 全文检索

```python
def indexReportForSearch(report):
    """
    为报告建立全文检索索引
    :param report: 报告对象
    """
    # 1. 提取报告关键内容
    searchText = f"{report.title} {report.markdown}"
    
    # 2. 生成 embedding
    embedding = generateEmbedding(searchText)
    
    # 3. 存入 reports 表
    updateReport(report.reportId, embedding=embedding)


def searchReports(query, limit=10):
    """
    全文检索报告
    :param query: 查询文本
    :param limit: 返回数量
    :return: 匹配报告列表
    """
    # 1. 生成查询 embedding
    queryEmbedding = generateEmbedding(query)
    
    # 2. pgvector 相似度搜索
    sql = """
        SELECT reportId, title, markdown, generatedAt,
               1 - (embedding <=> %s) as similarity
        FROM reports
        WHERE status = 'published'
        ORDER BY embedding <=> %s
        LIMIT %s
    """
    return executeQuery(sql, [queryEmbedding, queryEmbedding, limit])
```

### 8.3 报告检索 API

```python
# 按类型查询
GET /api/v1/reports?type=daily&limit=20&offset=0

# 按日期范围查询
GET /api/v1/reports?from=2026-06-01&to=2026-06-21

# 按事件查询
GET /api/v1/reports?eventId=evt_hbm4_2026q3

# 全文检索
GET /api/v1/reports/search?q=HBM+短缺&limit=10

# 查询预测项
GET /api/v1/predictions?status=pending&limit=20

# 查询预测验证结果
GET /api/v1/predictions?status=verified&from=2026-06-01

# 获取单份报告
GET /api/v1/reports/{reportId}

# 获取报告版本历史
GET /api/v1/reports/{reportId}/versions
```

---

## 9. Prediction Tracker（预测跟踪器）

### 9.1 预测生命周期

```
预测创建（报告生成时）
    │
    ▼
pending（等待验证）
    │
    ├── 到期──▶ expired（未验证，过期）
    │
    └── 被验证──▶ verified（已证实）或 falsified（已证伪）
                    │
                    ▼
                计算 accuracyScore
                    │
                    ▼
                反馈给 Feedback Loop
```

### 9.2 预测验证任务

```python
# 每周执行的预测验证任务
async def verifyPredictions():
    """
    定时验证预测项（每周一执行）
    """
    # 1. 查询待验证且未过期的预测
    pendingPredictions = queryPredictions(
        status="pending",
        expiresAfter=now()
    )
    
    for prediction in pendingPredictions:
        # 2. 根据预测类型查询实际结果
        if prediction["type"] == "company_impact":
            actual = await verifyCompanyImpact(prediction)
        elif prediction["type"] == "supply_constraint":
            actual = await verifySupplyConstraint(prediction)
        elif prediction["type"] == "tech_shift":
            actual = await verifyTechShift(prediction)
        
        # 3. 计算准确度
        if actual:
            accuracy = calculateAccuracy(prediction, actual)
            updatePrediction(
                predictionId=prediction["predictionId"],
                status="verified" if accuracy > 0.5 else "falsified",
                actualOutcome=actual,
                accuracyScore=accuracy,
                verifiedAt=now()
            )
            
            # 4. 反馈给 Feedback Loop
            recordFeedback(prediction, actual, accuracy)


async def verifyCompanyImpact(prediction):
    """
    验证公司影响预测
    :param prediction: 预测项
    :return: 实际结果
    """
    # 查询最新财报数据
    # 对比预测的营收影响
    # 返回实际结果
    pass


async def verifySupplyConstraint(prediction):
    """
    验证供给约束预测
    :param prediction: 预测项
    :return: 实际结果
    """
    # 查询 TrendForce 最新数据
    # 对比预测的约束方向
    # 返回实际结果
    pass
```

### 9.3 预测准确率统计

```python
def calculatePredictionAccuracy(startDate, endDate):
    """
    计算指定时间段的预测准确率
    :param startDate: 开始日期
    :param endDate: 结束日期
    :return: 准确率统计
    """
    stats = {
        "total": 0,
        "verified": 0,
        "falsified": 0,
        "expired": 0,
        "directionAccuracy": 0.0,      # 方向准确率
        "timingAccuracy": 0.0,         # 时点准确率
        "avgConfidence": 0.0,          # 平均置信度
        "calibrationScore": 0.0        # 置信度校准分
    }
    
    predictions = queryPredictionsByDateRange(startDate, endDate)
    
    for pred in predictions:
        stats["total"] += 1
        if pred["status"] == "verified":
            stats["verified"] += 1
            stats["directionAccuracy"] += pred["accuracyScore"]
        elif pred["status"] == "falsified":
            stats["falsified"] += 1
        elif pred["status"] == "expired":
            stats["expired"] += 1
    
    stats["directionAccuracy"] = stats["directionAccuracy"] / max(stats["verified"], 1)
    
    return stats
```

---

## 10. 与 Layer 3 的集成

### 10.1 数据流

```
Layer 3 输出 4 个 model_delta
    │
    ▼
[Delta Assembler] 汇总为 reportContext
    │
    ▼
[Template Selector] 选择模板
    │
    ▼
[LLM Renderer] OpenClaw 子 Agent E 生成报告
    │
    ▼
[Report Validator] 校验 + 提取预测项
    │
    ├──▶ 存入 reports 表
    ├──▶ 存入 predictions 表
    │
    ▼
[Channel Adapters] 多渠道推送
    │
    ├──▶ Telegram
    ├──▶ 微信
    ├──▶ 飞书
    ├──▶ Webhook
    └──▶ Dashboard
    │
    ▼
[Delivery Records] 记录推送结果
```

### 10.2 OpenClaw 工具调用

```python
# report_tools.py 中的报告生成工具
def generateReport(reportType, triggerEventId=None, date=None):
    """
    生成产业分析报告
    :param reportType: daily/weekly/event/monthly/topic
    :param triggerEventId: 触发事件 ID（事件驱动报告）
    :param date: 报告日期
    :return: 报告对象
    """
    # 1. 获取 4 个 model_delta（从 Layer 3 或缓存）
    deltas = fetchDeltas(reportType, triggerEventId, date)
    
    # 2. 选择模板
    template = selectTemplate(reportType)
    
    # 3. LLM 渲染（OpenClaw 子 Agent E）
    reportMarkdown = llmRender(deltas, template)
    
    # 4. 校验 + 提取预测项
    predictions = extractPredictions(reportMarkdown, deltas)
    
    # 5. 存档
    report = saveReport(reportType, reportMarkdown, deltas, predictions)
    
    # 6. 推送
    deliverReport(report)
    
    return report


def pushReport(reportMarkdown, channels=None, subscribers=None):
    """
    推送报告到多渠道
    :param reportMarkdown: 报告 Markdown
    :param channels: 推送渠道列表
    :param subscribers: 订阅者列表
    :return: 推送结果
    """
    # 1. 获取订阅者（若未指定）
    if not subscribers:
        subscribers = getActiveSubscribers()
    
    # 2. 过滤订阅者
    targetSubscribers = filterSubscribers(subscribers, report)
    
    # 3. 多渠道推送
    for subscriber in targetSubscribers:
        for channel in subscriber["channels"]:
            adapter = getAdapter(channel["type"])
            formatted = adapter.format(reportMarkdown, channel)
            result = adapter.send(formatted, subscriber)
            recordDelivery(report.reportId, subscriber, channel, result)
```

---

## 11. Dashboard 可视化

### 11.1 Dashboard 页面设计

```
┌─────────────────────────────────────────────────────────────────┐
│                AI 产业分析 Dashboard                              │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐       │
│  │ 今日报告 │  │ 活跃事件 │  │ 待验证   │  │ 预测准确 │       │
│  │    3     │  │    5     │  │   12     │  │   72%    │       │
│  └──────────┘  └──────────┘  └──────────┘  └──────────┘       │
│                                                                 │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │  最新报告                                                │   │
│  │  ┌─────────────────────────────────────────────────┐   │   │
│  │  │ AI 产业日报 — 2026-06-21                         │   │   │
│  │  │ 整体判断：shortage（severity: 0.85）             │   │   │
│  │  │ 置信度：0.82                                     │   │   │
│  │  │ [查看全文] [下载] [订阅]                         │   │   │
│  │  └─────────────────────────────────────────────────┘   │   │
│  └─────────────────────────────────────────────────────────┘   │
│                                                                 │
│  ┌──────────────────────────┐  ┌──────────────────────────┐   │
│  │  供需平衡趋势             │  │  预测准确率趋势           │   │
│  │  [折线图]                 │  │  [折线图]                 │   │
│  └──────────────────────────┘  └──────────────────────────┘   │
│                                                                 │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │  待验证预测                                              │   │
│  │  ┌─────────────────────────────────────────────────┐   │   │
│  │  │ P1: SK Hynix 营收 +10-15%  | 2026 Q3  | 0.85   │   │   │
│  │  │ P2: HBM 约束 worsening     | 2028     | 0.75   │   │   │
│  │  └─────────────────────────────────────────────────┘   │   │
│  └─────────────────────────────────────────────────────────┘   │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```

### 11.2 Dashboard API

```python
# Dashboard 数据接口
GET /api/v1/dashboard/stats
→ {
    "todayReports": 3,
    "activeEvents": 5,
    "pendingPredictions": 12,
    "predictionAccuracy": 0.72
  }

GET /api/v1/dashboard/reports/recent?limit=5
→ 最新报告列表

GET /api/v1/dashboard/supply-demand/trend?days=30
→ 供需平衡趋势数据

GET /api/v1/dashboard/prediction-accuracy/trend?weeks=12
→ 预测准确率趋势

GET /api/v1/dashboard/predictions/pending?limit=10
→ 待验证预测列表
```

---

## 12. 实施路线图

### Phase 7：报告引擎核心（1 周）

- [ ] 实现报告模板系统（3 类模板：日报/事件驱动/周报）
- [ ] 实现 Delta Assembler
- [ ] 实现 LLM Renderer（OpenClaw 子 Agent E）
- [ ] 实现 Report Validator
- [ ] 实现 Prediction Tracker
- [ ] 数据库表创建

### Phase 8：渠道适配器（1 周）

- [ ] 实现 Telegram Adapter
- [ ] 实现微信 Adapter
- [ ] 实现飞书 Adapter
- [ ] 实现 Webhook Adapter
- [ ] 实现 Dashboard Adapter
- [ ] 订阅管理模块

### Phase 9：归档与检索（3 天）

- [ ] 实现报告归档
- [ ] 实现全文检索（pgvector）
- [ ] 实现报告检索 API
- [ ] 实现版本管理

### Phase 10：Dashboard 可视化（1 周）

- [ ] Dashboard 前端页面
- [ ] Dashboard API
- [ ] 报告在线查看
- [ ] 预测跟踪可视化

---

## 13. 风险与缓解

| 风险 | 影响 | 缓解措施 |
|------|------|---------|
| LLM 渲染质量不稳定 | 报告质量波动 | 模板约束 + Validator 校验 + 人工抽检 |
| 推送渠道 API 限流 | 推送失败 | 重试机制 + 限流控制 + 多渠道冗余 |
| 预测验证延迟 | Feedback Loop 慢 | 短周期验证 + 自动化数据源 |
| 报告数量膨胀 | 检索变慢 | 定期归档 + pgvector 索引优化 |
| 微信公众号格式限制 | 排版受限 | HTML 适配 + 图片素材管理 |
| 订阅者过滤逻辑错误 | 推送噪声 | 过滤规则可配置 + 用户反馈机制 |

---

## 14. 后续模块预告

本模块完成后，Layer 4 设计完成。下一步将进入：

1. **Layer 5 Feedback Loop 详细设计**：预测验证、信源权重调整、prompt 迭代
2. **MCP 插件代码实现**：S3/KG/Report 工具的 Python 代码
3. **Phase 1 S3 MVP 实施**：开始编码

---

**文档结束**
