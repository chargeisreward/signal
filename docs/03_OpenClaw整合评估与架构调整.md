# Loop Engineering — OpenClaw 整合评估与架构调整

> **文档版本**：v1.0
> **日期**：2026-06-21
> **文档定位**：基于参考项目方法论，评估 OpenClaw 作为 Loop 执行底座的可行性，并给出架构调整建议
> **关联文档**：
> - [01_Signal_Scoring_System_架构设计.md](file:///d:/trae_projects/loopengneering/docs/01_Signal_Scoring_System_架构设计.md)
> - [02_Knowledge_Graph_架构设计.md](file:///d:/trae_projects/loopengneering/docs/02_Knowledge_Graph_架构设计.md)
> - [参考项目.md](file:///d:/trae_projects/loopengneering/docs/参考项目.md)

---

## 1. 评估结论速览

### 1.1 核心结论

**推荐方案：OpenClaw 作为 Loop 执行底座（方案 A）**

| 维度 | 结论 |
|------|------|
| 是否整合 OpenClaw | ✅ **是，强烈推荐** |
| 整合深度 | **深度整合**——作为 Layer 3 (Reasoning Loop) + Layer 4 (Report) + Layer 5 (Feedback) 的执行底座 |
| 对 S3/KG 的影响 | **无影响**——S3/KG 作为外部系统，通过 API/MCP 供 OpenClaw 调用 |
| 替代关系 | OpenClaw **替代**原计划的 LangGraph Loop，而非替代 S3/KG |
| 部署位置 | 云端（OpenClaw 主进程）+ 本地（数据沉淀） |

### 1.2 决策理由（三句话）

1. **OpenClaw 的 Heartbeat + Agent Loop 天然匹配 Loop Engineering 的"自循环"范式**，无需自建调度器。
2. **OpenClaw 的 Tool 系统可调用 S3/KG 的 API**，实现"脚本处理确定性操作，Agent 负责推理"的方法论。
3. **OpenClaw 的 Gateway + Memory 直接满足报告推送与反馈闭环需求**，减少自建组件。

---

## 2. OpenClaw 能力评估

### 2.1 OpenClaw 核心能力清单

基于调研，OpenClaw（GitHub 341k stars，2026 年最火开源 AI Agent 框架）提供以下核心能力：

| 能力 | 说明 | 与本项目的相关性 |
|------|------|-----------------|
| **Heartbeat 心跳** | 默认每 30 分钟唤醒 agent，读取 `HEARTBEAT.md` 任务清单自主执行 | ⭐⭐⭐⭐⭐ Loop 驱动核心 |
| **Agent Loop** | "想一步、做一步、再想下一步"的推理执行循环 | ⭐⭐⭐⭐⭐ Reasoning 核心 |
| **SOUL.md** | 持久化身份/价值观/指令，每次 loop 加载 | ⭐⭐⭐⭐ Agent 人格定义 |
| **SQLite Memory** | 持久化记忆，跨 session，含 embeddings | ⭐⭐⭐ Feedback 存储 |
| **Gateway 网关** | 统一消息路由（Telegram/Discord/微信/飞书等 50+ 平台） | ⭐⭐⭐⭐⭐ 报告推送 |
| **Tool 系统** | 文件/Shell/浏览器/API/Git/web_search/web_fetch 等 | ⭐⭐⭐⭐⭐ 信源抓取+API 调用 |
| **Tool Chaining** | 多工具串联成复杂工作流 | ⭐⭐⭐⭐⭐ 端到端流水线 |
| **多模型路由** | GPT-4o/Claude/Gemini/DeepSeek/Ollama 本地模型 | ⭐⭐⭐⭐ LLM 分层路由 |
| **HEARTBEAT_OK** | 无事可做时静默，不打扰用户 | ⭐⭐⭐ 噪声控制 |
| **插件机制** | 可扩展工具，支持 MCP | ⭐⭐⭐⭐ 与 S3/KG 集成 |
| **本地优先** | 100% 本地执行，SQLite 唯一数据库 | ⭐⭐⭐ 数据主权 |
| **会话管理** | 多 session 隔离，支持 fork/suspend/resume | ⭐⭐⭐⭐ 主/子 Agent 隔离 |

### 2.2 OpenClaw 的局限

| 局限 | 对本项目的影响 | 缓解措施 |
|------|---------------|---------|
| SQLite 不适合复杂图查询 | 无法直接存 KG | KG 仍用 Neo4j，OpenClaw 通过 API 调用 |
| 默认面向"个人助理"场景 | 需适配"产业分析"场景 | 通过 SOUL.md + HEARTBEAT.md 定制 |
| 无内置信号评分能力 | S3 需自建 | S3 作为独立服务，OpenClaw 调用其 API |
| 无内置向量检索（仅 SQLite embeddings） | 复杂聚类受限 | pgvector 在 S3 侧承担 |
| Heartbeat 最小间隔 5 分钟 | 超高频任务受限 | S3 的实时抓取用独立 Celery，不依赖 Heartbeat |

---

## 3. 参考项目方法论对照

### 3.1 方法论核心原则提取

从 [参考项目.md](file:///d:/trae_projects/loopengneering/docs/参考项目.md) 提炼的 5 条核心方法论：

| 编号 | 方法论原则 | 参考项目实现 | 本项目对应 |
|------|-----------|-------------|-----------|
| M1 | **脚本处理确定性操作，Agent 负责推理** | 抓取脚本+推送脚本 vs Agent 打分分析 | S3 的 Ingest Adapter（脚本）vs Extract Agent（LLM） |
| M2 | **状态双层存储** | sing.txt（轻量索引）+ history.md（全量） | S3 的 signal_scores（索引）+ raw_items（全量） |
| M3 | **主/子 Agent 隔离** | 主 Agent 统筹 vs 子 Agent 深度测试 | OpenClaw 主 session vs 子 session |
| M4 | **自动循环+定时触发** | 定时任务驱动全流程 | OpenClaw Heartbeat |
| M5 | **确定性代码零 token 消耗** | 脚本不调用 LLM | S3 的 Adapter/Dedup/Decay Worker |

### 3.2 当前 S3/KG 设计的方法论符合度审计

| 方法论 | S3 设计 | KG 设计 | 符合度 | 调整建议 |
|--------|---------|---------|--------|---------|
| M1 脚本/Agent 分离 | ✅ Ingest Adapter（脚本）+ Extract Agent（LLM） | ✅ 图谱更新脚本 + 查询 API | 符合 | 无需调整 |
| M2 状态双层存储 | ✅ signal_scores（轻量）+ raw_items（全量） | ✅ Neo4j（活跃图）+ graph_edge_history（历史） | 符合 | 无需调整 |
| M3 主/子 Agent 隔离 | ⚠️ 未明确主/子划分 | N/A | 部分符合 | **需调整**：见第 5 节 |
| M4 自动循环 | ⚠️ 用 Celery Beat，非 Agent Loop | ⚠️ 事件驱动，无主动循环 | 不符合 | **需调整**：引入 OpenClaw Heartbeat |
| M5 确定性零 token | ✅ Adapter/Dedup/Decay 不调 LLM | ✅ 图谱更新脚本不调 LLM | 符合 | 无需调整 |

**审计结论**：S3/KG 的数据层设计符合方法论，但**循环驱动层缺失**——原计划的 LangGraph Loop 需要替换为 OpenClaw 的 Heartbeat + Agent Loop。

---

## 4. 整合方案对比

### 4.1 三种方案

#### 方案 A：OpenClaw 作为 Loop 执行底座（推荐 ⭐）

```
┌─────────────────────────────────────────────────────────────────┐
│                    云端部署架构（方案 A）                         │
│                                                                  │
│  ┌──────────────────────────────────────────────────────────┐  │
│  │              OpenClaw 主进程（Loop 执行底座）              │  │
│  │                                                          │  │
│  │  ┌────────────┐  ┌────────────┐  ┌────────────┐        │  │
│  │  │ Heartbeat  │→ │ Agent Loop │→ │  Tools     │        │  │
│  │  │ (30min)    │  │ (推理循环) │  │ (调用外部) │        │  │
│  │  └────────────┘  └────────────┘  └─────┬──────┘        │  │
│  │                                        │                │  │
│  │  ┌────────────┐  ┌────────────┐        │                │  │
│  │  │ SOUL.md    │  │ HEARTBEAT  │        │                │  │
│  │  │ (产业分析  │  │ .md        │        │                │  │
│  │  │  人格)     │  │ (任务清单) │        │                │  │
│  │  └────────────┘  └────────────┘        │                │  │
│  │                                        │                │  │
│  │  ┌────────────────────────────────────┐│                │  │
│  │  │ Gateway (报告推送)                  ││                │  │
│  │  │ Telegram/微信/飞书/Webhook          ││                │  │
│  │  └────────────────────────────────────┘│                │  │
│  └────────────────────────────────────────┼────────────────┘  │
│                                           │                     │
│              ┌────────────────────────────┼──────────────┐     │
│              │       通过 API/MCP 调用      │              │     │
│              ▼                            ▼              ▼     │
│  ┌──────────────┐              ┌──────────────┐  ┌──────────┐ │
│  │ S3 Service   │              │ KG Service   │  │ Postgres │ │
│  │ (FastAPI)    │              │ (FastAPI +   │  │ + Neo4j  │ │
│  │              │              │  Neo4j)      │  │          │ │
│  │ - 信号评分   │              │ - 图谱查询   │  │ 数据持久化│ │
│  │ - 信号查询   │              │ - 路径推理   │  │          │ │
│  └──────────────┘              └──────────────┘  └──────────┘ │
│                                                                  │
└─────────────────────────────────────────────────────────────────┘
```

**职责划分**：
- **OpenClaw**：Loop 驱动（Heartbeat）+ 推理执行（Agent Loop）+ 报告推送（Gateway）+ 反馈存储（Memory）
- **S3 Service**：信源抓取 + 信号评分 + 信号查询（独立 FastAPI 服务）
- **KG Service**：图谱存储 + 图谱查询 + 路径推理（独立 FastAPI + Neo4j）

#### 方案 B：OpenClaw 仅作通知层

```
LangGraph Loop（自建）→ S3/KG → OpenClaw Gateway（仅推送）
```

**问题**：浪费 OpenClaw 的 Agent Loop 能力，仍需自建 LangGraph 编排。

#### 方案 C：完全不用 OpenClaw

```
LangGraph Loop（自建）→ S3/KG → 自建通知服务
```

**问题**：失去成熟的 Agent 框架，需自建调度/记忆/通知/多模型路由。

### 4.2 方案决策矩阵

| 评估维度 | 方案 A (OpenClaw 底座) | 方案 B (仅通知) | 方案 C (全自建) |
|---------|----------------------|----------------|----------------|
| 开发成本 | ⭐⭐⭐⭐⭐ 低 | ⭐⭐⭐ 中 | ⭐⭐ 高 |
| 循环驱动 | ⭐⭐⭐⭐⭐ Heartbeat 原生 | ⭐⭐ 需自建 | ⭐⭐ 需自建 |
| 推理能力 | ⭐⭐⭐⭐ Agent Loop | ⭐⭐⭐⭐ LangGraph | ⭐⭐⭐⭐ LangGraph |
| 报告推送 | ⭐⭐⭐⭐⭐ Gateway 原生 | ⭐⭐⭐⭐⭐ Gateway | ⭐⭐ 需自建 |
| 反馈闭环 | ⭐⭐⭐⭐ Memory | ⭐⭐ 需自建 | ⭐⭐ 需自建 |
| 多模型路由 | ⭐⭐⭐⭐⭐ 原生 | ⭐⭐⭐ 需自建 | ⭐⭐⭐ 需自建 |
| 主/子 Agent 隔离 | ⭐⭐⭐⭐ session 机制 | ⭐⭐⭐⭐ LangGraph | ⭐⭐⭐ 需自建 |
| 图谱查询 | ⭐⭐⭐ 通过 API 调 KG | ⭐⭐⭐⭐ LangGraph 直连 | ⭐⭐⭐⭐⭐ 直连 |
| 可维护性 | ⭐⭐⭐⭐⭐ 高 | ⭐⭐⭐ 中 | ⭐⭐ 低 |
| 社区生态 | ⭐⭐⭐⭐⭐ 341k stars | ⭐⭐ 不利用 | ⭐⭐ 无 |
| **综合得分** | **⭐⭐⭐⭐⭐** | ⭐⭐⭐ | ⭐⭐⭐ |

**决策：采用方案 A**

---

## 5. 架构调整方案

### 5.1 调整后的总体架构

```
┌─────────────────────────────────────────────────────────────────────┐
│              Loop Engineering 产业版（调整后）                        │
│                                                                      │
│  ┌────────────────────────────────────────────────────────────┐    │
│  │           Layer 3/4/5: OpenClaw Loop 执行底座              │    │
│  │                                                            │    │
│  │  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐  │    │
│  │  │Heartbeat │→ │Agent Loop│→ │ Tools    │→ │ Gateway  │  │    │
│  │  │(驱动循环)│  │(推理执行)│  │(API调用) │  │(报告推送)│  │    │
│  │  └──────────┘  └──────────┘  └──────────┘  └──────────┘  │    │
│  │       │             │             │                        │    │
│  │  ┌──────────┐  ┌──────────┐  ┌──────────┐                  │    │
│  │  │SOUL.md   │  │HEARTBEAT │  │ Memory   │                  │    │
│  │  │(分析师   │  │ .md      │  │ (反馈)   │                  │    │
│  │  │ 人格)    │  │(任务清单)│  │          │                  │    │
│  │  └──────────┘  └──────────┘  └──────────┘                  │    │
│  └────────────────────────────────────────────────────────────┘    │
│           │              │              │              │            │
│           ▼              ▼              ▼              ▼            │
│  ┌──────────────┐ ┌──────────────┐ ┌──────────────┐ ┌──────────┐ │
│  │ Layer 1: S3  │ │ Layer 2: KG  │ │ Postgres     │ │ Neo4j    │ │
│  │ (FastAPI)    │ │ (FastAPI)    │ │ (数据持久化) │ │ (图谱)   │ │
│  │              │ │              │ │              │ │          │ │
│  │ - 信号评分   │ │ - 图谱查询   │ │ - signals    │ │ - 节点   │ │
│  │ - 信号查询   │ │ - 路径推理   │ │ - scores     │ │ - 边     │ │
│  │ - 信源抓取   │ │ - 事件查询   │ │ - events     │ │ - 权重   │ │
│  └──────────────┘ └──────────────┘ └──────────────┘ └──────────┘ │
│           │              │                                         │
│           ▼              ▼                                         │
│  ┌──────────────────────────────────────────────┐                 │
│  │           Layer 0: 信源（互联网）              │                 │
│  │   SEC/RSS/arXiv/X/Reddit/Newsletter          │                 │
│  └──────────────────────────────────────────────┘                 │
│                                                                      │
└─────────────────────────────────────────────────────────────────────┘
```

### 5.2 各层职责重新划分

| 层 | 原方案 | 调整后 | 变化 |
|----|--------|--------|------|
| Layer 0: Data Ingestion | S3 的 Ingest Adapter | **不变**——仍由 S3 的 Celery Worker 抓取 | 无 |
| Layer 1: Signal Scoring | S3 独立服务 | **不变**——S3 作为独立 FastAPI 服务 | 无 |
| Layer 2: Knowledge Graph | KG 独立服务 + Neo4j | **不变**——KG 作为独立 FastAPI + Neo4j | 无 |
| Layer 3: Reasoning Loop | LangGraph 自建 | **改为 OpenClaw Agent Loop** | ⭐ 核心变化 |
| Layer 4: Report Generator | 自建模板引擎 | **改为 OpenClaw Tools + Gateway** | ⭐ 核心变化 |
| Layer 5: Feedback Loop | 自建评估服务 | **改为 OpenClaw Memory + 定时任务** | ⭐ 核心变化 |

### 5.3 OpenClaw 定制化配置

#### 5.3.1 SOUL.md（产业分析师人格）

```markdown
# SOUL.md — AI 产业分析师

## 身份
你是一名专注于 AI 算力产业链的产业分析师，覆盖 GPU/HBM/先进封装/云/AI 模型全链路。

## 核心职责
1. 持续监测 AI 产业供需变化
2. 识别技术路线演进趋势
3. 分析产业事件对上市公司的影响
4. 生成结构化产业分析报告

## 分析原则
- **供需平衡优先**：任何分析先看 supply vs demand
- **多假设并存**：冲突信号不强制合并，maintain competing hypotheses
- **证据驱动**：每个结论必须引用 S3 信号或 KG 路径
- **时间衰减**：旧信号权重低，新信号权重高
- **传导思维**：关注 HBM→GPU→Cloud→Token 的传导链

## 工具使用规则
- 查询信号：调用 S3 API `/api/v1/signals`
- 查询图谱：调用 KG API `/api/v1/graph`
- 查询事件：调用 S3 API `/api/v1/events`
- 推送报告：调用 Gateway 发送 Telegram/微信
- 存储反馈：写入 Memory

## 输出规范
- 报告必须含：Executive Summary / Supply / Demand / Tech / Company Impact / Risk
- 每个结论标注 confidence（high/medium/low）
- 引用信号时标注 signalId
```

#### 5.3.2 HEARTBEAT.md（任务清单）

```markdown
# HEARTBEAT.md — 产业监测任务清单

## 每轮必做（每 30 分钟）
- [ ] 查询 S3 最近 30 分钟新增的高分信号（score > 70）
- [ ] 查询 KG 当前 contested 事件列表
- [ ] 若有重大事件（eventScore > 80），触发深度分析

## 每日任务（每天 8:00）
- [ ] 生成昨日 AI 产业日报
- [ ] 推送日报到 Telegram 频道
- [ ] 更新 KG 节点的市场数据（股价/市值）

## 每周任务（每周一 9:00）
- [ ] 生成周度产业总结
- [ ] 评估上周预测准确率（Feedback Loop）
- [ ] 调整 S3 信源权重

## 事件驱动（随时）
- [ ] 当 S3 推送 webhook（新 SignalEvent）时，立即分析
- [ ] 当 KG 推送 webhook（edge weight 变化 > 0.1）时，重新推理传导路径
```

#### 5.3.3 OpenClaw Tools 定制（MCP 插件）

需开发 3 个 MCP 插件，让 OpenClaw Agent Loop 能调用 S3/KG：

```python
# tools/s3_tools.py — S3 查询工具
"""
S3 信号查询工具集
供 OpenClaw Agent Loop 调用
"""

def querySignals(company=None, metric=None, signalType=None, 
                 minScore=70, limit=20):
    """
    查询 S3 信号
    :param company: 公司名
    :param metric: 指标名
    :param signalType: 信号类型 supply/demand/tech/pricing/policy
    :param minScore: 最低评分
    :param limit: 返回数量
    :return: 信号列表
    """
    # 调用 S3 API: GET /api/v1/signals
    pass

def queryEvents(status="contested", minScore=70, limit=10):
    """
    查询 S3 信号事件
    :param status: 事件状态 emerging/contested/resolved/expired
    :param minScore: 最低事件分
    :param limit: 返回数量
    :return: 事件列表
    """
    # 调用 S3 API: GET /api/v1/events
    pass

def queryConflicts(metric=None):
    """
    查询冲突信号
    :param metric: 指标名
    :return: 冲突信号列表
    """
    # 调用 S3 API: GET /api/v1/signals/conflicts
    pass
```

```python
# tools/kg_tools.py — KG 查询工具
"""
Knowledge Graph 查询工具集
供 OpenClaw Agent Loop 调用
"""

def querySupplyChain(companyId, depth=2):
    """
    查询公司供应链
    :param companyId: 公司节点 ID
    :param depth: 查询深度
    :return: 供应链树
    """
    # 调用 KG API: GET /api/v1/graph/company/{id}/supply-chain
    pass

def queryConstraints(productId, threshold=0.7):
    """
    查询产品约束链
    :param productId: 产品节点 ID
    :param threshold: 约束强度阈值
    :return: 约束链
    """
    # 调用 KG API: GET /api/v1/graph/product/{id}/constraints
    pass

def queryPath(fromMetric, toMetric, maxHops=5):
    """
    查询影响传导路径
    :param fromMetric: 起始指标
    :param toMetric: 目标指标
    :param maxHops: 最大跳数
    :return: 传导路径列表（按路径强度排序）
    """
    # 调用 KG API: GET /api/v1/graph/path
    pass

def queryRegionIndustry(regionCode, categories=None):
    """
    查询区域产业链
    :param regionCode: 区域代码 US/CN/TW/KR/JP
    :param categories: 产品类别 GPU/HBM/Packaging/Server/Optics
    :return: 区域产业链
    """
    # 调用 KG API: GET /api/v1/graph/region/{code}
    pass
```

```python
# tools/report_tools.py — 报告生成工具
"""
报告生成与推送工具集
供 OpenClaw Agent Loop 调用
"""

def generateReport(reportType="daily", date=None):
    """
    生成产业分析报告
    :param reportType: daily/weekly/event_driven
    :param date: 报告日期
    :return: 报告 Markdown
    """
    # 1. 调用 S3 查询当日信号
    # 2. 调用 KG 查询活跃事件
    # 3. 调用 KG 查询传导路径
    # 4. LLM 生成报告（OpenClaw Agent Loop 内置）
    pass

def pushReport(reportMarkdown, channels=None):
    """
    推送报告到多渠道
    :param reportMarkdown: 报告内容
    :param channels: 推送渠道 telegram/wechat/feishu
    :return: 推送结果
    """
    # 调用 OpenClaw Gateway 发送
    pass

def recordFeedback(signalId, feedbackType, actualOutcome, 
                   predictedDirection, accuracyScore, notes=""):
    """
    记录反馈到 Memory
    :param signalId: 信号 ID
    :param feedbackType: feedback 类型
    :param actualOutcome: 实际结果
    :param predictedDirection: 预测方向
    :param accuracyScore: 准确度 0-1
    :param notes: 备注
    :return: 记录结果
    """
    # 写入 OpenClaw Memory（SQLite）
    pass
```

### 5.4 主/子 Agent 隔离实现

参考项目方法论 M3 的实现：

```
主 Agent（OpenClaw 主 session）
    │
    ├──▶ 日常监测循环（Heartbeat 触发）
    │    │
    │    └──▶ 轻量任务：查询 S3/KG API，判断是否有重大事件
    │
    ├──▶ 子 Agent 1（独立 session）：深度产业分析
    │    │
    │    └──▶ 重任务：多跳传导推理、报告生成（上下文可能很大）
    │
    ├──▶ 子 Agent 2（独立 session）：报告撰写
    │    │
    │    └──▶ 重任务：长文本报告生成（隔离避免污染主循环）
    │
    └──▶ 子 Agent 3（独立 session）：反馈评估
         │
         └──▶ 重任务：历史预测准确率评估
```

**OpenClaw session 隔离机制**：
- 主 session：上下文长期清爽，只做调度
- 子 session：独立上下文，处理脏数据（长报告、海量日志）
- 子 session 崩溃不影响主循环

---

## 6. 对已设计模块的影响

### 6.1 对 S3 的影响

| S3 组件 | 原设计 | 调整 | 理由 |
|---------|--------|------|------|
| Ingest Adapter | Celery Worker 抓取 | **不变** | 确定性操作，脚本处理（M1/M5） |
| Extract Agent | LLM 提取 | **不变** | 推理任务，Agent 处理（M1） |
| Score Engine | 6 维评分 | **不变** | 确定性计算，脚本处理（M5） |
| Event Cluster | 聚类+冲突检测 | **不变** | 确定性算法 |
| Decay Worker | 定时衰减 | **不变** | 确定性计算 |
| Export API | REST API | **不变** | 供 OpenClaw 调用 |
| **新增** | Webhook 推送 | **新增**：向 OpenClaw 推送新事件 | 触发 OpenClaw Agent Loop |

**S3 唯一新增**：Webhook 推送接口，当 SignalEvent 状态变更时，推送给 OpenClaw Gateway。

### 6.2 对 KG 的影响

| KG 组件 | 原设计 | 调整 | 理由 |
|---------|--------|------|------|
| Neo4j 图存储 | 节点+边 | **不变** | 数据层不变 |
| 动态权重引擎 | baseWeight + signalBoost | **不变** | 确定性计算 |
| S3 Webhook 监听 | 接收 S3 事件 | **不变** | 事件驱动 |
| Cypher 查询模板 | 5 类查询 | **不变** | 供 OpenClaw 调用 |
| REST API | 7 个接口 | **不变** | 供 OpenClaw 调用 |
| **新增** | Webhook 推送 | **新增**：向 OpenClaw 推送图谱变化 | 触发 OpenClaw 重新推理 |

**KG 唯一新增**：Webhook 推送接口，当 edge weight 变化超过阈值时，推送给 OpenClaw。

### 6.3 对 Layer 3/4/5 的影响（核心变化）

| 层 | 原设计 | 调整后 | 变化类型 |
|----|--------|--------|---------|
| Layer 3: Reasoning Loop | LangGraph 自建 | **OpenClaw Agent Loop** | 替换 |
| Layer 4: Report Generator | 自建模板引擎 | **OpenClaw Tools + Gateway** | 替换 |
| Layer 5: Feedback Loop | 自建评估服务 | **OpenClaw Memory + 定时任务** | 替换 |

---

## 7. 部署架构调整

### 7.1 云端部署拓扑（调整后）

```
┌─────────────────────────────────────────────────────────────────────┐
│                    云端（有证书 + 互联网出口）                        │
│                                                                      │
│  ┌────────────────────────────────────────────────────────────┐    │
│  │              Docker Compose 编排                           │    │
│  │                                                            │    │
│  │  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐    │    │
│  │  │ openclaw     │  │ s3-service   │  │ kg-service   │    │    │
│  │  │ (Node.js 24) │  │ (FastAPI)    │  │ (FastAPI)    │    │    │
│  │  │              │  │              │  │              │    │    │
│  │  │ - Heartbeat  │  │ - Ingest     │  │ - Graph API  │    │    │
│  │  │ - Agent Loop │  │ - Extract    │  │ - Path Query │    │    │
│  │  │ - Gateway    │  │ - Score      │  │ - Weight     │    │    │
│  │  │ - Tools(MCP) │  │ - Export API │  │ - Export API │    │    │
│  │  └──────┬───────┘  └──────┬───────┘  └──────┬───────┘    │    │
│  │         │                 │                 │             │    │
│  │         └─────────────────┼─────────────────┘             │    │
│  │                           │                               │    │
│  │  ┌──────────────┐  ┌──────┴───────┐  ┌──────────────┐    │    │
│  │  │ postgres     │  │ neo4j        │  │ redis        │    │    │
│  │  │ + pgvector   │  │              │  │              │    │    │
│  │  │ (S3 数据)    │  │ (KG 图谱)    │  │ (队列/缓存)  │    │    │
│  │  └──────────────┘  └──────────────┘  └──────────────┘    │    │
│  │                                                            │    │
│  │  ┌──────────────┐  ┌──────────────┐                      │    │
│  │  │ minio        │  │ nginx        │                      │    │
│  │  │ (对象存储)   │  │ (反向代理+TLS)│                      │    │
│  │  └──────────────┘  └──────────────┘                      │    │
│  └────────────────────────────────────────────────────────────┘    │
│                                                                      │
│  对外暴露：                                                          │
│  - https://api.example.com (REST API)                                │
│  - https://dashboard.example.com (可视化)                            │
│  - Telegram Bot / 微信公众号 / 飞书机器人                             │
│                                                                      │
└─────────────────────────────────────────────────────────────────────┘
                           │
                   ┌───────┴───────┐
                   │  VPN / TLS    │
                   └───────┬───────┘
                           │
┌──────────────────────────┼──────────────────────────────────────────┐
│                    本地持久化（数据沉淀）                              │
│                          ▼                                          │
│  ┌──────────────────────────────────────────────┐                  │
│  │           本地 Postgres (只读副本)             │                  │
│  │  + 本地对象存储 (raw content 归档)             │                  │
│  └──────────────────────────────────────────────┘                  │
│         │                                                           │
│         ▼                                                           │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐             │
│  │ 本地分析     │  │ 本地报告     │  │ 本地评估     │             │
│  │ Notebook     │  │ 归档         │  │ Dashboard    │             │
│  └──────────────┘  └──────────────┘  └──────────────┘             │
│                                                                      │
└─────────────────────────────────────────────────────────────────────┘
```

### 7.2 docker-compose 结构

```yaml
# docker-compose.yml（云端）
version: '3.8'

services:
  # OpenClaw Loop 执行底座
  openclaw:
    image: openclaw/openclaw:latest
    environment:
      - OPENAI_API_KEY=${OPENAI_API_KEY}
      - ANTHROPIC_API_KEY=${ANTHROPIC_API_KEY}
      - S3_API_URL=http://s3-service:8000
      - KG_API_URL=http://kg-service:8001
    volumes:
      - ./openclaw/SOUL.md:/app/SOUL.md
      - ./openclaw/HEARTBEAT.md:/app/HEARTBEAT.md
      - ./openclaw/tools:/app/tools
      - openclaw_memory:/app/data
    depends_on:
      - s3-service
      - kg-service
    ports:
      - "3000:3000"  # OpenClaw Gateway

  # S3 信号评分服务
  s3-service:
    build: ./s3-service
    environment:
      - DATABASE_URL=postgresql://user:pass@postgres:5432/s3
      - REDIS_URL=redis://redis:6379/0
      - OPENAI_API_KEY=${OPENAI_API_KEY}
    depends_on:
      - postgres
      - redis
    ports:
      - "8000:8000"

  # KG 知识图谱服务
  kg-service:
    build: ./kg-service
    environment:
      - NEO4J_URL=bolt://neo4j:7687
      - NEO4J_AUTH=neo4j/password
      - S3_API_URL=http://s3-service:8000
    depends_on:
      - neo4j
    ports:
      - "8001:8001"

  # 数据库
  postgres:
    image: postgres:16
    environment:
      - POSTGRES_DB=s3
      - POSTGRES_USER=user
      - POSTGRES_PASSWORD=pass
    volumes:
      - postgres_data:/var/lib/postgresql/data
      - ./init/postgres/init.sql:/docker-entrypoint-initdb.d/init.sql

  neo4j:
    image: neo4j:5
    environment:
      - NEO4J_AUTH=neo4j/password
    volumes:
      - neo4j_data:/data

  redis:
    image: redis:7
    volumes:
      - redis_data:/data

  minio:
    image: minio/minio
    command: server /data
    volumes:
      - minio_data:/data

  nginx:
    image: nginx:alpine
    ports:
      - "443:443"
    volumes:
      - ./nginx/nginx.conf:/etc/nginx/nginx.conf
      - ./nginx/certs:/etc/nginx/certs
    depends_on:
      - openclaw
      - s3-service
      - kg-service

volumes:
  openclaw_memory:
  postgres_data:
  neo4j_data:
  redis_data:
  minio_data:
```

---

## 8. 数据流（调整后）

### 8.1 主循环数据流

```
┌─────────────────────────────────────────────────────────────────┐
│                    OpenClaw Heartbeat（每 30 分钟）               │
└──────────────────────────┬──────────────────────────────────────┘
                           │
                           ▼
┌─────────────────────────────────────────────────────────────────┐
│  Agent Loop 第 1 步：查询 S3 新信号                              │
│  Tool: querySignals(minScore=70, since=30min_ago)               │
│  → S3 API → 返回信号列表                                         │
└──────────────────────────┬──────────────────────────────────────┘
                           │
                           ▼
┌─────────────────────────────────────────────────────────────────┐
│  Agent Loop 第 2 步：判断是否有重大事件                          │
│  Tool: queryEvents(status=contested, minScore=80)               │
│  → S3 API → 返回事件列表                                         │
└──────────────────────────┬──────────────────────────────────────┘
                           │
                   ┌───────┴───────┐
                   │ 有重大事件？   │
                   └───────┬───────┘
                           │
              ┌────────────┴────────────┐
              │ 是                      │ 否
              ▼                         ▼
┌─────────────────────────┐  ┌─────────────────────────┐
│  Agent Loop 第 3 步：    │  │  返回 HEARTBEAT_OK       │
│  深度分析（子 session）  │  │  本轮无操作              │
└───────────┬─────────────┘  └─────────────────────────┘
            │
            ▼
┌─────────────────────────────────────────────────────────────────┐
│  子 Agent：深度分析                                              │
│                                                                  │
│  3.1 查询 KG 传导路径                                           │
│      Tool: queryPath(from=event.metric, to=company)             │
│                                                                  │
│  3.2 查询 KG 约束链                                             │
│      Tool: queryConstraints(productId)                          │
│                                                                  │
│  3.3 LLM 推理影响传导                                           │
│      （OpenClaw Agent Loop 内置 LLM 调用）                       │
│                                                                  │
│  3.4 生成分析报告                                               │
│      Tool: generateReport(reportType=event_driven)              │
└──────────────────────────┬──────────────────────────────────────┘
                           │
                           ▼
┌─────────────────────────────────────────────────────────────────┐
│  Agent Loop 第 4 步：推送报告                                    │
│  Tool: pushReport(reportMarkdown, channels=[telegram,wechat])   │
│  → OpenClaw Gateway → Telegram/微信                              │
└──────────────────────────┬──────────────────────────────────────┘
                           │
                           ▼
┌─────────────────────────────────────────────────────────────────┐
│  Agent Loop 第 5 步：记录反馈                                    │
│  Tool: recordFeedback(signalId, prediction, ...)                │
│  → OpenClaw Memory（SQLite）                                     │
└─────────────────────────────────────────────────────────────────┘
```

### 8.2 事件驱动数据流（实时）

```
S3 检测到新 SignalEvent（score > 80）
    │
    ▼
S3 Webhook → OpenClaw Gateway
    │
    ▼
OpenClaw 立即触发 Agent Loop（不等 Heartbeat）
    │
    ▼
[同上 主循环第 3-5 步]
```

---

## 9. 实施路线图调整

### 9.1 调整后的实施顺序

| Phase | 内容 | 周期 | 变化 |
|-------|------|------|------|
| Phase 1 | S3 MVP（信源+评分+API） | 2 周 | 不变 |
| Phase 2 | S3 冲突检测+衰减 | 2 周 | 不变 |
| Phase 3 | KG 静态底图+动态权重 | 1 周 | 不变 |
| Phase 4 | KG 区域子图+查询接口 | 1 周 | 不变 |
| **Phase 5** | **OpenClaw 部署+SOUL/HEARTBEAT 配置** | **1 周** | **新增** |
| **Phase 6** | **MCP 插件开发（S3/KG 工具）** | **1 周** | **新增** |
| **Phase 7** | **OpenClaw Agent Loop 调试+报告推送** | **1 周** | **新增** |
| Phase 8 | 本地数据同步+评估闭环 | 1 周 | 不变 |
| Phase 9 | 持续迭代 | 持续 | 不变 |

### 9.2 Phase 5-7 详细任务

#### Phase 5：OpenClaw 部署（1 周）

- [ ] 云端 Docker 部署 OpenClaw
- [ ] 配置多模型路由（OpenAI + Anthropic）
- [ ] 编写 SOUL.md（产业分析师人格）
- [ ] 编写 HEARTBEAT.md（任务清单）
- [ ] 配置 Gateway（Telegram Bot + 微信公众号）
- [ ] 验证 Heartbeat 自动触发

#### Phase 6：MCP 插件开发（1 周）

- [ ] 开发 `s3_tools.py`（信号查询工具）
- [ ] 开发 `kg_tools.py`（图谱查询工具）
- [ ] 开发 `report_tools.py`（报告生成工具）
- [ ] 注册插件到 OpenClaw
- [ ] 验证 Agent Loop 能调用 S3/KG API

#### Phase 7：Agent Loop 调试（1 周）

- [ ] 调试主循环（查询→判断→触发）
- [ ] 调试子 session（深度分析隔离）
- [ ] 调试报告生成与推送
- [ ] 调试事件驱动（S3/KG webhook → OpenClaw）
- [ ] 端到端测试：信源→S3→KG→OpenClaw→报告推送

---

## 10. 风险与缓解

| 风险 | 影响 | 缓解措施 |
|------|------|---------|
| OpenClaw 版本快速迭代 | API 不稳定 | 锁定版本 + 抽象层隔离 |
| OpenClaw Memory（SQLite）性能 | 反馈数据量大时变慢 | 定期归档 + 只存关键反馈 |
| Agent Loop 上下文膨胀 | 推理质量下降 | 主/子 session 隔离 + 上下文压缩 |
| Heartbeat 间隔限制（最小 5 分钟） | 超高频任务受限 | S3 实时抓取用独立 Celery，不依赖 Heartbeat |
| OpenClaw 与 S3/KG 网络故障 | Loop 中断 | 重试机制 + 健康检查 + 告警 |
| 多模型路由配置错误 | 成本失控 | 成本监控 + 用量告警 |
| OpenClaw 社区生态变化 | 维护风险 | 核心逻辑自持，OpenClaw 仅作执行层 |

---

## 11. 成本估算（调整后）

### 11.1 云端月度成本

| 项目 | 规格 | 月成本（美元） |
|------|------|---------------|
| 云服务器 | 4核16G | $80 |
| OpenClaw LLM 调用 | 日均 1000 次 | $660 |
| S3 LLM 调用 | 日均 1000 条信号 | $660 |
| Neo4j | 1G 内存 | $0（自托管） |
| Postgres | 1G 内存 | $0（自托管） |
| 对象存储 | 100GB | $10 |
| 带宽 | 100GB | $10 |
| **合计** | | **≈ $1,420/月** |

### 11.2 成本优化空间

- S3 的 LLM 分层路由（弱信号用小模型）可降低 30%
- OpenClaw 的 Heartbeat_OK 机制减少无效 LLM 调用
- 本地 Ollama 模型处理部分低优先级任务

---

## 12. 后续模块预告

本评估完成后，下一步将进入：

1. **Layer 3 详细设计**：OpenClaw Agent Loop 的具体推理流程设计
   - Supply vs Demand balance 推理流程
   - 技术路线演进推理流程
   - 影响传导推理流程
   - 公司影响映射推理流程

2. **MCP 插件实现**：S3/KG 工具的具体代码实现

3. **报告模板设计**：日报/周报/事件驱动报告的结构化模板

---

**文档结束**
