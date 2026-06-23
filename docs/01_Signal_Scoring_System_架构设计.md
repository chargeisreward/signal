# Loop Engineering — Signal Scoring System 架构设计文档

> **文档版本**：v1.0
> **日期**：2026-06-21
> **模块定位**：Loop Engineering 产业认知闭环系统的第一块基石
> **依赖关系**：本模块是后续 Knowledge Graph（edge weight 数据源）与 LangGraph Loop（routing 优先级依据）的前置依赖

---

## 1. 概述

### 1.1 系统定位

Signal Scoring System（以下简称 **S3**）是 Loop Engineering 产业版的**信号量化层**。它的核心使命不是"抓取新闻"，而是把异构信源输入的原始信息转化为**可比较、可衰减、可仲裁、可追溯**的量化信号。

> **核心原则**：loop is about model correction, not text generation。
> S3 的输出不是文章，而是结构化信号对象，供下游 Knowledge Graph 加权、Reasoning Loop 推理、Report Generator 引用。

### 1.2 在 Loop Engineering 中的位置

```
┌─────────────────────────────────────────────────────────────────┐
│                    Loop Engineering 产业版                       │
│                                                                  │
│  ┌──────────┐   ┌──────────┐   ┌──────────┐   ┌──────────┐     │
│  │ Data     │ → │ Signal   │ → │ Knowledge│ → │ Reasoning│     │
│  │ Ingestion│   │ Scoring  │   │ Graph    │   │ Loop     │     │
│  │ (Layer 0)│   │ (S3)     │   │ (Layer 2)│   │ (Layer 3)│     │
│  └──────────┘   └────┬─────┘   └──────────┘   └──────────┘     │
│       ↑              │                                          │
│       │              ↓                                          │
│  ┌────┴─────┐   ┌──────────┐                                   │
│  │ Feedback │ ← │ Report   │                                   │
│  │ Loop     │   │ Generator│                                   │
│  │ (Layer 5)│   │ (Layer 4)│                                   │
│  └──────────┘   └──────────┘                                   │
│                                                                  │
└─────────────────────────────────────────────────────────────────┘
```

S3 处于 Layer 1，承接 Data Ingestion 的原始数据，输出标准化信号对象给下游所有模块。

### 1.3 设计目标

| 目标 | 量化指标 | 优先级 |
|------|---------|--------|
| 信号质量量化 | 每条信号输出 0-100 综合分 + 6 维子分 | P0 |
| 时效性 | 从信源更新到信号入库 < 30 分钟（一手信源 < 10 分钟） | P0 |
| 冲突检测 | 同一指标多源冲突自动标注，uncertainty 量化 | P0 |
| 信号衰减 | 时间衰减 + 证据强化机制，避免旧信号污染 | P1 |
| 可追溯 | 每条信号可回溯到原始信源、提取过程、评分依据 | P1 |
| 成本控制 | 弱信号用小模型，冲突仲裁才用大模型，LLM 调用成本 < $X/天 | P2 |

---

## 2. 信源分层与推荐清单

### 2.1 信源分层模型

S3 采用**三层信源分级**，每层有不同的 freshness、authority、noise 特征，直接影响评分权重。

| 层级 | 名称 | 特征 | freshness | authority | noise | 评分权重基准 |
|------|------|------|-----------|-----------|-------|-------------|
| Tier 1 | 一手信源 | 市场变化发生地 | 最高（分钟级） | 最高 | 最低 | 1.0 |
| Tier 2 | 专业信源 | 经分析师加工 | 中（小时-天） | 高 | 低 | 0.7 |
| Tier 3 | 弱信号 | 工程师/社区讨论 | 高（分钟级） | 低 | 高 | 0.4 |

> **关键洞察**：Tier 3 的价值在于"早"，不在于"准"。它的作用是触发 Tier 1/2 的验证 loop，而非直接进入 reasoning。

### 2.2 信源推荐清单（含 Newsletter / RSS）

#### 2.2.1 Tier 1 — 一手信源（必接）

| 信源 | 类型 | 覆盖领域 | 接入方式 | 频率 | 备注 |
|------|------|---------|---------|------|------|
| **SEC EDGAR** | API | 美股 10-Q/10-K/8-K | REST API + RSS | 事件驱动 | NVIDIA/AMD/Micron/Broadcom 必监 |
| **TSMC 月营收** | Web | 晶圆代工产能/需求 | 爬虫 + RSS | 每月10日 | 领先指标，市场最关注 |
| **SK Hynix Newsroom** | RSS | HBM 供给/技术路线 | RSS | 不定期 | HBM 龙头，2026 市占 57% |
| **Micron IR** | RSS | DRAM/NAND/HBM | RSS | 季度+事件 | 美光投资者关系页 |
| **Samsung IR** | RSS | 存储/代工/先进封装 | RSS | 季度+事件 | HBM 第七代领先 6 个月 |
| **ASML Press** | RSS | EUV/光刻机出货 | RSS | 季度+事件 | 制程瓶颈指标 |
| **NVIDIA IR** | RSS | GPU/数据中心 | RSS | 季度+事件 | 产业风向标 |
| **上交所/深交所公告** | API | 中国上市公司公告 | REST API | 事件驱动 | 中芯国际/海光/寒武纪等 |
| **USPTO / CNIPA** | API | 专利申请 | REST API | 每周 | 技术路线 early signal |
| **arXiv cs.AI/cs.LG/cs.AR** | RSS | 架构/算法创新 | RSS | 每日 | 技术路线 early signal |

#### 2.2.2 Tier 2 — 专业 Newsletter / RSS（推荐接入）

以下是经过调研筛选的**高质量专业 Newsletter 与 RSS 源**，按优先级排序：

##### 🔷 P0 必订（产业研究核心）

| Newsletter | 覆盖领域 | 频率 | 订阅方式 | 推荐理由 |
|-----------|---------|------|---------|---------|
| **SemiAnalysis** (公开版) | 半导体+AI 深度分析 | 不定期 | 邮箱订阅 | 业内最硬核的半导体分析，supply chain forensics |
| **SemiAnalysis Core Research** | 供应链+股权映射 | 每周+ad hoc | 付费 | 信号密度最高，pre-consensus catalysts（付费，$X/年） |
| **Stratechery** (Ben Thompson) | 科技产业战略 | 每周4篇 | 邮箱订阅 | 战略视角，适合公司影响映射 |
| **TrendForce 免费简报** | 存储/晶圆/服务器 | 每双周 | RSS + 邮箱 | 供需数据权威，免费版已有摘要 |
| **SEMI Market Data Pulse** | 半导体市场数据 | 每季度 | RSS | 行业协会官方数据 |

##### 🟢 P1 推荐订（技术路线 + 供需细节）

| Newsletter | 覆盖领域 | 频率 | 订阅方式 | 推荐理由 |
|-----------|---------|------|---------|---------|
| **The Information — AI** | AI 产业独家 | 每日 | 付费 | 独家报道多，early signal |
| **The Elec** (韩国) | Samsung/SK Hynix 供应链 | 不定期 | 付费 RSS | 韩国供应链独家，thelec.net |
| **Digitimes** | 台湾供应链 | 每日 | RSS + 付费 | 台湾 ODM/封装动态 |
| **AnandTech / ServeTheHome** | 硬件技术深度 | 不定期 | RSS | GPU/服务器硬件拆解 |
| **SemiEngineering** | 芯片设计工程 | 每日 | RSS | 先进封装/EDA 动态 |
| **Tom's Hardware** | 硬件新闻 | 每日 | RSS | 大众硬件，价格/供货信号 |
| **IEEE Spectrum** | 技术趋势 | 每周 | RSS | 技术路线权威 |

##### 🟡 P2 可选订（中国产业 + 弱信号补充）

| Newsletter | 覆盖领域 | 频率 | 订阅方式 | 推荐理由 |
|-----------|---------|------|---------|---------|
| **集邦咨询 TrendForce 中文** | 中文半导体 | 每双周 | RSS | 中文版，国内视角 |
| **半导体行业观察** | 中国半导体 | 每日 | 微信公众号 RSS | 国内产业深度 |
| **电子工程专辑** | 中国电子产业 | 每日 | RSS | 国内供应链 |
| **光通信女人** / **光纤在线** | 光模块/光通信 | 每日 | RSS | 中际旭创/新易盛赛道 |
| **机器之心** | AI 技术 | 每日 | RSS | AI 模型/算法动态 |
| **量子位** | AI 产业 | 每日 | RSS | AI 产业新闻 |

#### 2.2.3 Tier 3 — 弱信号源（高频早信号）

| 信源 | 类型 | 接入方式 | 备注 |
|------|------|---------|------|
| **X (Twitter)** | 社交 | API v2 (付费) | 关注 @dylan522p, @gustavoeduardo, @CathieDWood 等KOL |
| **Reddit r/MachineLearning** | 社交 | RSS | 算法/模型讨论 |
| **Reddit r/Semiconductors** | 社交 | RSS | 产业讨论 |
| **Reddit r/hardware** | 社交 | RSS | 硬件讨论 |
| **GitHub Trending** | 代码 | RSS + API | 推理优化/训练框架 |
| **Hacker News** | 社交 | RSS | 技术社区早信号 |
| **PyTorch / TensorFlow blog** | 官方 | RSS | 框架更新 |

> **接入策略**：Tier 3 信号必须经过 S3 评分过滤，仅当 score > 60 时才进入下游 reasoning，否则只入库存档。

### 2.3 信源元数据 Schema

每个信源在 S3 中注册为 `Source` 对象：

```python
# 信源注册 Schema
{
  "sourceId": "src_skhynix_newsroom",          # 全局唯一 ID
  "name": "SK Hynix Newsroom",
  "tier": 1,                                    # 1/2/3
  "category": "supply",                         # supply/demand/tech/pricing/policy
  "region": "KR",                               # US/CN/KR/TW/GLOBAL
  "accessMethod": "rss",                        # rss/api/scrape/newsletter
  "accessConfig": {
    "url": "https://news.skhynix.com/feed",
    "authRequired": false,
    "rateLimitPerHour": 100
  },
  "defaultAuthorityScore": 0.95,                # 信源权威性基准分
  "defaultFreshnessScore": 0.90,                # 信源时效性基准分
  "defaultNoiseScore": 0.15,                    # 信源噪声基准分（越低越好）
  "tags": ["HBM", "DRAM", "memory", "supply"],
  "enabled": true,
  "lastFetchedAt": "2026-06-21T08:00:00Z"
}
```

---

## 3. Signal Scoring System 架构设计

### 3.1 总体架构

```
┌─────────────────────────────────────────────────────────────────────┐
│                        Signal Scoring System                         │
│                                                                      │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐            │
│  │ Ingest   │→ │ Extract  │→ │ Score    │→ │ Resolve  │            │
│  │ Adapter  │  │ Agent    │  │ Engine   │  │ & Merge  │            │
│  │ (多源)   │  │ (LLM)    │  │ (规则+ML)│  │ (冲突)   │            │
│  └──────────┘  └──────────┘  └──────────┘  └──────────┘            │
│       ↓              ↓              ↓              ↓                │
│  ┌─────────────────────────────────────────────────────────┐       │
│  │              Signal Store (Postgres + pgvector)          │       │
│  │  raw_items | signals | signal_scores | signal_events     │       │
│  └─────────────────────────────────────────────────────────┘       │
│       ↓              ↓              ↓              ↓                │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐            │
│  │ Decay    │  │ Dedup    │  │ Event    │  │ Export   │            │
│  │ Worker   │  │ Worker   │  │ Cluster  │  │ API      │            │
│  │ (定时)   │  │ (simhash)│  │ (聚类)   │  │ (下游)   │            │
│  └──────────┘  └──────────┘  └──────────┘  └──────────┘            │
│                                                                      │
└─────────────────────────────────────────────────────────────────────┘
```

### 3.2 核心组件

#### 3.2.1 Ingest Adapter（信源适配器）

**职责**：把异构信源（RSS/API/Newsletter/爬虫）的原始数据统一为 `RawItem` 格式。

**设计要点**：
- 每个信源一个 Adapter，实现统一接口 `fetch() -> List[RawItem]`
- 内置 rate limiter + retry + circuit breaker
- 支持增量抓取（基于 `lastFetchedAt` 或 ETag）
- 原始内容存 S3/本地磁盘，数据库只存元数据 + 内容指针

```python
# RawItem Schema
{
  "rawId": "raw_20260621_skhn_001",
  "sourceId": "src_skhynix_newsroom",
  "externalId": "https://news.skhynix.com/2026-hbm4-update",  # 信源内唯一ID
  "title": "SK Hynix Announces HBM4 Mass Production Timeline",
  "contentUrl": "https://news.skhynix.com/...",
  "contentRaw": "<HTML 内容>",                                 # 存 S3，DB 存指针
  "contentText": "提取后的纯文本",                              # LLM 提取用
  "publishedAt": "2026-06-21T03:00:00Z",
  "fetchedAt": "2026-06-21T08:05:00Z",
  "language": "en",
  "contentHash": "sha256:abc123...",                           # 去重用
  "status": "pending_extraction"                              # pending/extraction_done/scored/merged/archived
}
```

#### 3.2.2 Extract Agent（信号提取 Agent）

**职责**：用 LLM 从 `RawItem` 中提取结构化信号。

**设计要点**：
- **分层路由**（成本控制关键）：
  - Tier 3 弱信号 → 用小模型（如 GPT-4o-mini / Claude Haiku）做粗筛
  - Tier 1/2 一手/专业信源 → 用大模型（如 GPT-4o / Claude Sonnet）做精提取
  - 冲突仲裁 → 用最强模型（如 Claude Opus）做判断
- 输出 `Signal` 对象，含 6 个核心字段

```python
# Signal Schema（核心）
{
  "signalId": "sig_20260621_hbm4_001",
  "rawId": "raw_20260621_skhn_001",                           # 来源 RawItem
  "sourceId": "src_skhynix_newsroom",
  "company": "SK Hynix",
  "companyTicker": "000660.KS",
  "signalType": "supply",                                     # supply/demand/tech/pricing/policy
  "metric": "HBM4 mass production timeline",
  "value": "2026 Q3 mass production start",
  "direction": "expansion",                                   # expansion/contraction/neutral/unclear
  "magnitude": "high",                                        # low/medium/high
  "confidence": 0.85,                                         # LLM 自评置信度
  "extractedAt": "2026-06-21T08:06:00Z",
  "extractionModel": "claude-sonnet-4",
  "extractionPrompt": "v1.2",                                 # prompt 版本，便于回归测试
  "entities": ["HBM4", "mass production", "2026 Q3"],        # 关键实体
  "tags": ["HBM", "memory", "supply", "roadmap"]
}
```

#### 3.2.3 Score Engine（评分引擎）⭐ 核心模块

**职责**：对每条 `Signal` 计算 0-100 综合分 + 6 维子分。

**评分模型设计（6 维度）**：

| 维度 | 权重 | 计算方式 | 说明 |
|------|------|---------|------|
| **Authority（权威性）** | 25% | `source.defaultAuthorityScore × sourceReliabilityMultiplier` | 信源权威性 × 历史准确率 |
| **Freshness（时效性）** | 20% | `exp(-Δt / τ)`，τ 按 tier 分层 | Tier1 τ=24h, Tier2 τ=72h, Tier3 τ=12h |
| **Specificity（具体性）** | 15% | LLM 评估：是否含具体数字/日期/公司 | 模糊信号低分，具体信号高分 |
| **Corroboration（佐证度）** | 20% | 同指标多源佐证数 × 佐证源平均权威性 | 多源验证加分 |
| **Conflict（冲突度）** | 10% | `1 - max(conflictingSignalScores) / 100` | 冲突越大分越低，但保留 uncertainty |
| **ExtractionConfidence（提取置信度）** | 10% | LLM 自评 confidence | 提取质量 |

**综合分公式**：

```
compositeScore = (
    authorityScore * 0.25 +
    freshnessScore * 0.20 +
    specificityScore * 0.15 +
    corroborationScore * 0.20 +
    conflictScore * 0.10 +
    extractionConfidence * 0.10
) * 100
```

**SignalScore Schema**：

```python
{
  "signalId": "sig_20260621_hbm4_001",
  "compositeScore": 87.5,                    # 0-100
  "authorityScore": 0.95,                    # 0-1
  "freshnessScore": 0.92,                    # 0-1
  "specificityScore": 0.85,                  # 0-1
  "corroborationScore": 0.80,                # 0-1
  "conflictScore": 0.90,                     # 0-1, 越高越无冲突
  "extractionConfidence": 0.85,              # 0-1
  "uncertainty": 0.15,                       # 0-1, 综合不确定性
  "scoredAt": "2026-06-21T08:07:00Z",
  "scoreVersion": "v1.0",                    # 评分模型版本
  "scoreBreakdown": {                        # 评分明细，便于追溯
    "authority": {"base": 0.95, "multiplier": 1.0, "final": 0.95},
    "freshness": {"deltaHours": 5, "tau": 24, "final": 0.92},
    "specificity": {"hasNumber": true, "hasDate": true, "hasCompany": true, "final": 0.85},
    "corroboration": {"corroboratingSources": 2, "avgAuthority": 0.85, "final": 0.80},
    "conflict": {"conflictingSignals": 0, "maxConflictingScore": 0, "final": 0.90},
    "extraction": {"llmConfidence": 0.85, "final": 0.85}
  }
}
```

#### 3.2.4 Resolve & Merge（冲突检测与合并）

**职责**：检测同一指标的多源冲突，维护 competing hypotheses。

**设计要点**：
- 基于 `(company, metric, timeWindow)` 做信号聚类
- 同一聚类内若出现 `direction` 冲突（如 expansion vs contraction），标记为 `conflict_cluster`
- **不强制合并**，保留 competing hypotheses，仅更新 `conflictScore`
- 当某一方向的证据权重超过阈值（如 0.8），才标记为 `resolved`

```python
# SignalEvent Schema（信号事件，聚类后的"产业事件"）
{
  "eventId": "evt_hbm4_2026q3_production",
  "metric": "HBM4 mass production timeline",
  "company": "SK Hynix",
  "cluster": [                                # 聚类内的信号 ID 列表
    "sig_20260621_hbm4_001",
    "sig_20260620_trendforce_hbm4",
    "sig_20260619_digitimes_hbm4"
  ],
  "dominantDirection": "expansion",           # 主导方向
  "directionConsensus": 0.85,                 # 共识度 0-1
  "competingHypotheses": [                    # 竞争假设
    {
      "direction": "expansion",
      "weight": 0.85,
      "supportingSignals": ["sig_001", "sig_002"]
    },
    {
      "direction": "delayed",
      "weight": 0.15,
      "supportingSignals": ["sig_003"]
    }
  ],
  "status": "contested",                      # emerging/contested/resolved/expired
  "firstSignalAt": "2026-06-19T10:00:00Z",
  "lastSignalAt": "2026-06-21T08:06:00Z",
  "eventScore": 82.3                          # 事件级综合分
}
```

#### 3.2.5 Decay Worker（信号衰减器）

**职责**：定时对历史信号做时间衰减，避免旧信号污染当前 reasoning。

**衰减公式**：

```python
# 信号有效权重计算
def effectiveWeight(signal, currentTime):
    deltaTime = currentTime - signal.scoredAt  # 小时
    tau = TAU_BY_TIER[signal.sourceTier]       # Tier1=24h, Tier2=72h, Tier3=12h
    decayFactor = math.exp(-deltaTime / tau)
    
    # 证据强化：被佐证的信号衰减更慢
    corroborationBoost = 1 + 0.5 * signal.corroborationScore
    
    return signal.compositeScore * decayFactor * corroborationBoost / 100
```

**调度**：每小时跑一次，更新所有 `scoredAt > now - 30天` 的信号的有效权重。

#### 3.2.6 Dedup Worker（去重器）

**职责**：基于内容指纹去重，避免同一事件多源报道爆量。

**方法**：
- `contentHash`（SHA256）做精确去重
- `simhash`（64-bit）做近似去重，汉明距离 < 3 视为重复
- 重复信号不删除，标记为 `duplicate_of`，但不进入评分

#### 3.2.7 Event Cluster（事件聚类器）

**职责**：把同一产业事件的多条信号聚类为 `SignalEvent`。

**方法**：
- 基于 `(company, metric, timeWindow=7d)` 做初步聚类
- 用 embedding 相似度（pgvector）做二次聚类
- 输出 `SignalEvent` 对象，含 competing hypotheses

#### 3.2.8 Export API（对外接口）

**职责**：为下游 Knowledge Graph / Reasoning Loop / Report Generator 提供查询接口。

**核心接口**：

```python
# 查询高分信号
GET /api/v1/signals?minScore=70&signalType=supply&company=SK Hynix&limit=20

# 查询事件
GET /api/v1/events?status=contested&metric=HBM4&limit=10

# 查询冲突信号
GET /api/v1/signals/conflicts?metric=HBM_shortage

# 查询信源统计
GET /api/v1/sources/stats

# 推送新信号（webhook，供下游订阅）
POST /webhooks/new-signal
```

---

## 4. 数据流架构

### 4.1 主数据流（端到端）

```
信源更新
   │
   ▼
[Ingest Adapter] ──fetch──▶ RawItem ──▶ Postgres (raw_items)
   │                                          │
   │                                          ▼
   │                                   [Extract Agent]
   │                                    (LLM 提取)
   │                                          │
   │                                          ▼
   │                                       Signal ──▶ Postgres (signals)
   │                                          │
   │                                          ▼
   │                                   [Score Engine]
   │                                    (6维评分)
   │                                          │
   │                                          ▼
   │                                  SignalScore ──▶ Postgres (signal_scores)
   │                                          │
   │                                          ▼
   │                                  [Event Cluster]
   │                                   (聚类+冲突检测)
   │                                          │
   │                                          ▼
   │                                  SignalEvent ──▶ Postgres (signal_events)
   │                                          │
   │                                          ▼
   │                                  [Export API]
   │                                   (供下游订阅)
   │                                          │
   ▼                                          ▼
[Decay Worker] ◀───── 每小时 ──── 更新有效权重
[Dedup Worker] ◀───── 实时 ─────── 标记重复
```

### 4.2 LLM 调用路由（成本控制）

```
RawItem 进入 Extract Agent
   │
   ├─ Tier 3 弱信号 ──▶ 小模型（GPT-4o-mini / Claude Haiku）
   │                     │
   │                     └─▶ 粗筛：score > 50 才进入精提取
   │
   ├─ Tier 1/2 一手/专业 ──▶ 大模型（GPT-4o / Claude Sonnet）
   │
   └─ 冲突仲裁 ──▶ 最强模型（Claude Opus）
                     │
                     └─▶ 仅在 conflict cluster 出现时触发
```

**预估成本**（日活 1000 条 RawItem）：
- Tier 3（70% = 700 条）× 小模型 ≈ $2/天
- Tier 1/2（30% = 300 条）× 大模型 ≈ $15/天
- 冲突仲裁（5% = 50 条）× 最强模型 ≈ $5/天
- **总计 ≈ $22/天 ≈ $660/月**

---

## 5. 本地持久化 + 云端部署混合架构

### 5.1 部署拓扑

```
┌─────────────────────────────────────────────────────────────────────┐
│                        云端（有证书 + 互联网出口）                    │
│                                                                      │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐              │
│  │ Ingest       │  │ Extract      │  │ Export API   │              │
│  │ Service      │  │ Service      │  │ (HTTPS)      │              │
│  │ (信源抓取)   │  │ (LLM 调用)   │  │ 对外提供     │              │
│  └──────────────┘  └──────────────┘  └──────────────┘              │
│         │                │                  │                       │
│         └────────────────┼──────────────────┘                       │
│                          ▼                                          │
│  ┌──────────────────────────────────────────────┐                  │
│  │           云端 Postgres + pgvector            │                  │
│  │  (signals, scores, events, sources)           │                  │
│  └──────────────────────────────────────────────┘                  │
│                          │                                          │
│                          │ 定时同步                                  │
│                          ▼                                          │
└──────────────────────────┼──────────────────────────────────────────┘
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
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐              │
│  │ 本地分析     │  │ 本地报告     │  │ 本地评估     │              │
│  │ Notebook     │  │ 生成         │  │ Dashboard    │              │
│  └──────────────┘  └──────────────┘  └──────────────┘              │
│                                                                      │
└─────────────────────────────────────────────────────────────────────┘
```

### 5.2 分工原则

| 组件 | 部署位置 | 理由 |
|------|---------|------|
| Ingest Service | **云端** | 需要互联网出口抓取信源 |
| Extract Service (LLM) | **云端** | 需要调用 LLM API |
| Score Engine | **云端** | 实时评分，低延迟 |
| Postgres 主库 | **云端** | 实时写入 |
| Export API | **云端** | 对外提供 HTTPS 访问 |
| 可视化前端 | **云端** | 对外访问 |
| Postgres 只读副本 | **本地** | 数据沉淀，离线分析 |
| 原始内容归档 | **本地** | 长期存储，合规 |
| 评估 Dashboard | **本地** | 内部使用 |
| 离线分析 Notebook | **本地** | 数据科学工作流 |

### 5.3 数据同步策略

- **云端 → 本地**：Postgres 逻辑复制（logical replication），准实时（< 1 分钟延迟）
- **原始内容归档**：云端 S3/MinIO → 本地 NAS，每日批量同步
- **本地 → 云端**：仅反馈数据（人工标注、评估结果），通过 API 上报

---

## 6. 技术选型

### 6.1 核心技术栈

| 层 | 技术 | 选型理由 |
|----|------|---------|
| **语言** | Python 3.11+ | 生态成熟，LLM SDK 丰富 |
| **Web 框架** | FastAPI | 异步、自动 OpenAPI 文档、性能好 |
| **任务队列** | Celery + Redis | 成熟稳定，支持定时任务和异步任务 |
| **调度器** | Celery Beat | 轻量，满足定时抓取需求 |
| **主数据库** | PostgreSQL 16 | 支持 JSONB、pgvector、逻辑复制 |
| **向量库** | pgvector (Postgres 扩展) | 与主库合一，减少组件数 |
| **对象存储** | MinIO (本地) / S3 (云端) | 兼容 S3 API，可迁移 |
| **LLM 编排** | LangChain (轻量使用) | 仅用其 prompt 管理 + 模型路由 |
| **LLM 提供商** | OpenAI + Anthropic | 双供应商，避免单点依赖 |
| **监控** | Prometheus + Grafana | 标准组合 |
| **日志** | structlog + ELK | 结构化日志 |
| **容器化** | Docker + Docker Compose | 单机部署足够，后续可迁 K8s |

### 6.2 关键决策记录（ADR）

#### ADR-001：选择 pgvector 而非独立向量库（Pinecone/Weaviate）

- **状态**：Accepted
- **上下文**：信号去重和事件聚类需要向量相似度搜索
- **决策**：使用 pgvector 扩展，而非独立向量库
- **理由**：
  - 信号量级预估 < 100 万条，pgvector 性能足够
  - 减少组件数，降低运维复杂度
  - 向量与结构化数据在同一库，支持 JOIN 查询
- **后果**：若未来信号量 > 1000 万，需迁移到独立向量库

#### ADR-002：选择 Celery 而非 Airflow

- **状态**：Accepted
- **上下文**：需要定时抓取 + 异步提取的任务调度
- **决策**：使用 Celery + Beat，而非 Airflow
- **理由**：
  - Airflow 偏重 DAG 编排，S3 的任务流较简单（fetch → extract → score）
  - Celery 更轻量，部署简单
  - 后续 LangGraph Loop 会接管复杂编排，S3 不需要重调度器
- **后果**：若后续需要复杂 DAG，再引入 Airflow

#### ADR-003：LLM 分层路由策略

- **状态**：Accepted
- **上下文**：LLM 调用成本需控制
- **决策**：按信源 tier 和任务复杂度分层路由 LLM
- **理由**：
  - Tier 3 弱信号占 70% 但价值低，用小模型粗筛
  - 冲突仲裁频率低但价值高，用最强模型
- **后果**：需要维护模型路由配置，prompt 需适配多模型

---

## 7. 数据库设计

### 7.1 核心表结构

```sql
-- 信源注册表
CREATE TABLE sources (
    sourceId           VARCHAR(64) PRIMARY KEY,
    name               VARCHAR(256) NOT NULL,
    tier               SMALLINT NOT NULL CHECK (tier IN (1,2,3)),
    category           VARCHAR(32) NOT NULL,
    region             VARCHAR(16) NOT NULL,
    accessMethod       VARCHAR(32) NOT NULL,
    accessConfig       JSONB NOT NULL,
    defaultAuthorityScore    FLOAT NOT NULL DEFAULT 0.5,
    defaultFreshnessScore    FLOAT NOT NULL DEFAULT 0.5,
    defaultNoiseScore        FLOAT NOT NULL DEFAULT 0.5,
    tags               TEXT[],
    enabled            BOOLEAN NOT NULL DEFAULT true,
    lastFetchedAt      TIMESTAMPTZ,
    createdAt          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updatedAt          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 原始条目表
CREATE TABLE raw_items (
    rawId              VARCHAR(64) PRIMARY KEY,
    sourceId           VARCHAR(64) NOT NULL REFERENCES sources(sourceId),
    externalId         VARCHAR(512) NOT NULL,
    title              TEXT NOT NULL,
    contentUrl         TEXT,
    contentRawPath     TEXT,                    -- S3/本地路径
    contentText        TEXT,
    publishedAt        TIMESTAMPTZ,
    fetchedAt          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    language           VARCHAR(8) DEFAULT 'en',
    contentHash        VARCHAR(64) NOT NULL,
    simhash            BIGINT,
    status             VARCHAR(32) NOT NULL DEFAULT 'pending_extraction',
    UNIQUE(sourceId, externalId)
);

-- 信号表
CREATE TABLE signals (
    signalId           VARCHAR(64) PRIMARY KEY,
    rawId              VARCHAR(64) NOT NULL REFERENCES raw_items(rawId),
    sourceId           VARCHAR(64) NOT NULL REFERENCES sources(sourceId),
    company            VARCHAR(128),
    companyTicker      VARCHAR(32),
    signalType         VARCHAR(32) NOT NULL,
    metric             TEXT NOT NULL,
    value              TEXT,
    direction          VARCHAR(32),
    magnitude          VARCHAR(16),
    confidence         FLOAT,
    extractedAt        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    extractionModel    VARCHAR(64),
    extractionPrompt   VARCHAR(32),
    entities           TEXT[],
    tags               TEXT[],
    embedding          vector(1536)             -- pgvector，用于聚类
);

-- 信号评分表
CREATE TABLE signal_scores (
    signalId           VARCHAR(64) PRIMARY KEY REFERENCES signals(signalId),
    compositeScore     FLOAT NOT NULL,
    authorityScore     FLOAT NOT NULL,
    freshnessScore     FLOAT NOT NULL,
    specificityScore   FLOAT NOT NULL,
    corroborationScore FLOAT NOT NULL,
    conflictScore      FLOAT NOT NULL,
    extractionConfidence FLOAT NOT NULL,
    uncertainty        FLOAT NOT NULL,
    scoredAt           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    scoreVersion       VARCHAR(16) NOT NULL,
    scoreBreakdown     JSONB NOT NULL,
    effectiveWeight    FLOAT NOT NULL,          -- 衰减后的有效权重
    lastDecayUpdate    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 信号事件表（聚类后的产业事件）
CREATE TABLE signal_events (
    eventId            VARCHAR(64) PRIMARY KEY,
    metric             TEXT NOT NULL,
    company            VARCHAR(128),
    cluster            TEXT[] NOT NULL,          -- signalId 列表
    dominantDirection  VARCHAR(32),
    directionConsensus FLOAT,
    competingHypotheses JSONB NOT NULL,
    status             VARCHAR(32) NOT NULL DEFAULT 'emerging',
    firstSignalAt      TIMESTAMPTZ,
    lastSignalAt       TIMESTAMPTZ,
    eventScore         FLOAT,
    createdAt          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updatedAt          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 索引
CREATE INDEX idx_signals_company_metric ON signals(company, metric);
CREATE INDEX idx_signals_type_scored ON signals(signalType, extractedAt);
CREATE INDEX idx_raw_items_hash ON raw_items(contentHash);
CREATE INDEX idx_raw_items_simhash ON raw_items(simhash);
CREATE INDEX idx_scores_composite ON signal_scores(compositeScore DESC);
CREATE INDEX idx_scores_effective ON signal_scores(effectiveWeight DESC);
CREATE INDEX idx_signals_embedding ON signals USING ivfflat (embedding vector_cosine_ops);
```

---

## 8. 与下游模块的集成接口

### 8.1 与 Knowledge Graph 的接口

S3 向 Knowledge Graph 提供：
- **Signal 列表**（按 company/metric 查询），用于构建图的 edge
- **SignalScore**，作为 edge weight 的数据源
- **SignalEvent**，作为 graph 上的"事件节点"

```python
# Knowledge Graph 调用 S3 的典型查询
GET /api/v1/signals?company=SK Hynix&metric=HBM4&minScore=70
→ 返回信号列表，Graph 用 compositeScore 作为 edge weight
```

### 8.2 与 Reasoning Loop 的接口

S3 向 Reasoning Loop 提供：
- **当前活跃事件**（status != expired），作为 reasoning 的输入
- **competing hypotheses**，供 loop 维护多假设推理
- **uncertainty**，供 loop 决定是否需要更多信息

### 8.3 与 Feedback Loop 的接口

Feedback Loop 向 S3 回传：
- **预测准确率**：某信号预测的方向是否被后续事实验证
- **信号源可靠性**：基于历史准确率调整 `sourceReliabilityMultiplier`
- **人工标注**：误判/漏判的信号，用于评分模型迭代

```python
# Feedback Loop 回传接口
POST /api/v1/feedback
{
  "signalId": "sig_20260621_hbm4_001",
  "feedbackType": "prediction_accuracy",
  "actualOutcome": "delayed",              # 实际结果
  "predictedDirection": "expansion",       # 信号预测方向
  "accuracyScore": 0.0,                    # 0=完全错误, 1=完全正确
  "notes": "HBM4 实际延期到 2026 Q4"
}
```

---

## 9. 评估指标

### 9.1 S3 自身评估

| 指标 | 定义 | 目标 |
|------|------|------|
| **信号覆盖率** | 监控的关键指标数 / 总关键指标数 | > 80% |
| **信号延迟** | 信源发布到信号入库的 P95 时间 | < 30 分钟 |
| **评分准确率** | 高分信号（>80）被后续事实验证的比例 | > 70% |
| **冲突检测召回率** | 实际冲突被 S3 检出的比例 | > 90% |
| **LLM 成本效率** | 每千条信号的成本 | < $25 |
| **去重准确率** | 正确去重 / 总去重标记 | > 95% |

### 9.2 评分模型回归测试

建立 **prompt regression test suite**：
- 维护 100 条标注样本（含正确提取结果）
- 每次 prompt / 模型变更，跑回归测试
- 监控提取准确率、评分分布偏移

---

## 10. 实施路线图

### Phase 1：MVP（2 周）

- [ ] 搭建 Postgres + pgvector + Celery 基础设施
- [ ] 实现 3 个 Tier 1 信源 Adapter（SEC EDGAR / SK Hynix RSS / arXiv）
- [ ] 实现 Extract Agent（单模型，先不路由）
- [ ] 实现 Score Engine（6 维评分，先不含 corroboration 和 conflict）
- [ ] 实现 Export API（基础查询）
- [ ] 部署到云端（Docker Compose）

### Phase 2：冲突检测 + 衰减（2 周）

- [ ] 实现 Event Cluster（聚类 + 冲突检测）
- [ ] 实现 Decay Worker
- [ ] 实现 Dedup Worker（simhash）
- [ ] 接入 5 个 Tier 2 Newsletter RSS
- [ ] 补全 corroboration 和 conflict 评分维度

### Phase 3：LLM 分层路由 + 本地同步（1 周）

- [ ] 实现 LLM 分层路由（小模型粗筛 + 大模型精提取）
- [ ] 搭建本地 Postgres 只读副本
- [ ] 实现云端 → 本地数据同步
- [ ] 接入 Tier 3 弱信号（X API / Reddit RSS）

### Phase 4：评估闭环 + 迭代（持续）

- [ ] 建立评分模型回归测试套件
- [ ] 实现 Feedback Loop 回传接口
- [ ] 基于实际数据调优评分权重
- [ ] 接入更多信源（中国公告 / 专利数据库）

---

## 11. 风险与缓解

| 风险 | 影响 | 缓解措施 |
|------|------|---------|
| LLM 提取幻觉 | 信号失真 | extractionConfidence 维度 + 人工抽检 |
| 信源 API 变更 | 抓取中断 | Adapter 健康检查 + 告警 + 多源冗余 |
| 评分模型过拟合 | 评分失真 | prompt regression test + 权重可配置 |
| 成本超预期 | 预算压力 | LLM 分层路由 + 弱信号粗筛 |
| 向量库性能瓶颈 | 聚类变慢 | 监控查询延迟，必要时迁移独立向量库 |
| 信源付费墙 | 覆盖率下降 | 优先免费源，付费源按价值评估 |

---

## 12. 后续模块预告

本模块完成后，下一步将进入：

1. **Knowledge Graph（Layer 2）**：基于 S3 输出的 Signal 和 SignalScore，构建 GPU → HBM → Packaging → Cloud → Model → Token Demand 的动态产业结构图，edge weight 由 S3 的 `compositeScore` 驱动。

2. **LangGraph Loop（Layer 3）**：基于 Knowledge Graph，实现 Supply vs Demand balance、技术路线演进、公司影响传导的多 agent reasoning loop，loop 的 routing 优先级由 S3 的 `effectiveWeight` 决定。

---

**文档结束**
