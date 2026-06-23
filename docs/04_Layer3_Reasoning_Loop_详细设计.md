# Loop Engineering — Layer 3 Reasoning Loop 详细设计

> **文档版本**：v1.0
> **日期**：2026-06-21
> **模块定位**：Loop Engineering 产业认知闭环系统的第三层（Layer 3）
> **执行底座**：OpenClaw Agent Loop + Heartbeat
> **依赖关系**：上游依赖 S3（信号）+ KG（图谱）；下游供 Report Generator + Feedback Loop

---

## 1. 概述

### 1.1 系统定位

Layer 3 是 Loop Engineering 的**推理引擎层**。它基于 OpenClaw 的 Agent Loop，把 S3 的离散信号和 KG 的结构化图谱转化为**可解释的产业判断**。

> **核心原则**：reasoning is not free-form text generation, but structured model correction.
> 每一轮 Loop 的输出不是"一篇文章"，而是对供需模型、技术路径模型、公司影响模型的**修正**。

### 1.2 在 Loop Engineering 中的位置

```
┌─────────────────────────────────────────────────────────────────┐
│                    Loop Engineering 产业版                       │
│                                                                  │
│  ┌──────────┐   ┌──────────┐   ┌──────────────────────┐        │
│  │ Data     │ → │ Signal   │ → │  Layer 3 (本层)       │        │
│  │ Ingestion│   │ Scoring  │   │  Reasoning Loop       │        │
│  │ (Layer 0)│   │ (S3)     │   │  ┌────────────────┐  │        │
│  └──────────┘   └──────────┘   │  │ OpenClaw Agent │  │        │
│                                 │  │ Loop           │  │        │
│  ┌──────────┐                   │  │                │  │        │
│  │ Knowledge│ ────────────────▶│  │ 4 类推理流程   │  │        │
│  │ Graph    │                   │  │                │  │        │
│  │ (KG)     │                   │  └────────────────┘  │        │
│  └──────────┘                   └──────────┬───────────┘        │
│                                            │                     │
│                                 ┌──────────▼───────────┐        │
│                                 │  Layer 4: Report     │        │
│                                 │  Generator           │        │
│                                 └──────────┬───────────┘        │
│                                            │                     │
│                                 ┌──────────▼───────────┐        │
│                                 │  Layer 5: Feedback   │        │
│                                 │  Loop                │        │
│                                 └──────────────────────┘        │
│                                                                  │
└─────────────────────────────────────────────────────────────────┘
```

### 1.3 设计目标

| 目标 | 量化指标 | 优先级 |
|------|---------|--------|
| 4 类推理流程全覆盖 | 供需/技术/传导/公司映射 | P0 |
| 模型修正可追溯 | 每次推理输出 model_delta | P0 |
| 多假设并存 | 冲突场景保留 competing hypotheses | P0 |
| 主/子 Agent 隔离 | 重任务在子 session 执行 | P1 |
| 推理延迟 | 单轮推理 P95 < 60 秒 | P1 |
| 成本控制 | 单轮推理 LLM 调用 < 5 次 | P2 |

---

## 2. Agent Loop 总体架构

### 2.1 OpenClaw Agent Loop 机制回顾

OpenClaw 的 Agent Loop 是一个"想一步、做一步、再想下一步"的推理执行循环：

```
┌─────────────────────────────────────────────────────────┐
│                  OpenClaw Agent Loop                     │
│                                                          │
│  ┌─────────────┐                                        │
│  │ 1. 加载上下文│                                        │
│  │   - SOUL.md │                                        │
│  │   - HEARTBEAT│                                       │
│  │   - Memory   │                                       │
│  └──────┬──────┘                                        │
│         │                                                │
│         ▼                                                │
│  ┌─────────────┐     ┌─────────────┐                    │
│  │ 2. LLM 推理 │────▶│ 3. 工具调用 │                    │
│  │   (想一步)  │     │   (做一步)  │                    │
│  └─────────────┘     └──────┬──────┘                    │
│         ▲                   │                            │
│         │                   ▼                            │
│         │            ┌─────────────┐                    │
│         └────────────│ 4. 结果反馈 │                    │
│                      │   (再想)    │                    │
│                      └─────────────┘                    │
│                                                          │
│  循环直到：任务完成 / 达到 turn 限制 / HEARTBEAT_OK       │
└─────────────────────────────────────────────────────────┘
```

### 2.2 本项目的 Agent Loop 定制

本项目将 OpenClaw Agent Loop 定制为**双层架构**：

```
┌─────────────────────────────────────────────────────────────────┐
│                    双层 Agent Loop 架构                           │
│                                                                  │
│  ┌──────────────────────────────────────────────────────────┐  │
│  │              主 Agent（调度层，长期在线）                  │  │
│  │                                                          │  │
│  │  职责：                                                   │  │
│  │  - 监听 Heartbeat（每 30 分钟）                           │  │
│  │  - 监听 S3/KG Webhook（事件驱动）                         │  │
│  │  - 判断是否需要深度分析                                    │  │
│  │  - 调度子 Agent 执行重任务                                 │  │
│  │  - 汇总结果，推送报告                                      │  │
│  │  - 记录反馈到 Memory                                       │  │
│  │                                                          │  │
│  │  上下文：轻量（SOUL.md + HEARTBEAT.md + 最近 10 轮摘要）  │  │
│  │  LLM：小模型（Claude Haiku / GPT-4o-mini）                │  │
│  └──────────────────────────────────────────────────────────┘  │
│         │                                                        │
│         │ 调度                                                    │
│         ▼                                                        │
│  ┌──────────────────────────────────────────────────────────┐  │
│  │              子 Agent（执行层，按需启动）                  │  │
│  │                                                          │  │
│  │  ┌────────────┐ ┌────────────┐ ┌────────────┐          │  │
│  │  │ 供需平衡   │ │ 技术路线   │ │ 影响传导   │          │  │
│  │  │ 推理 Agent │ │ 推理 Agent │ │ 推理 Agent │          │  │
│  │  └────────────┘ └────────────┘ └────────────┘          │  │
│  │                                                          │  │
│  │  ┌────────────┐ ┌────────────┐                          │  │
│  │  │ 公司映射   │ │ 报告撰写   │                          │  │
│  │  │ 推理 Agent │ │ Agent      │                          │  │
│  │  └────────────┘ └────────────┘                          │  │
│  │                                                          │  │
│  │  上下文：重量（完整信号 + 图谱路径 + 历史报告）           │  │
│  │  LLM：大模型（Claude Sonnet / GPT-4o）                   │  │
│  │  隔离：独立 session，崩溃不影响主 Agent                    │  │
│  └──────────────────────────────────────────────────────────┘  │
│                                                                  │
└─────────────────────────────────────────────────────────────────┘
```

### 2.3 主/子 Agent 协作流程

```
主 Agent Heartbeat 触发
    │
    ▼
[主 Agent] 查询 S3 新信号（Tool: querySignals）
    │
    ▼
[主 Agent] 查询 KG 活跃事件（Tool: queryEvents）
    │
    ▼
[主 Agent] 判断：是否有重大事件（eventScore > 80）？
    │
    ├──否──▶ 返回 HEARTBEAT_OK（本轮无操作）
    │
    └──是──▶ 调度子 Agent
                │
                ├──▶ [子 Agent A] 供需平衡推理
                │       │
                │       └──▶ 返回 supply_demand_delta
                │
                ├──▶ [子 Agent B] 技术路线推理
                │       │
                │       └──▶ 返回 tech_roadmap_delta
                │
                ├──▶ [子 Agent C] 影响传导推理
                │       │
                │       └──▶ 返回 impact_propagation_delta
                │
                └──▶ [子 Agent D] 公司映射推理
                        │
                        └──▶ 返回 company_impact_delta
                │
                ▼
[主 Agent] 汇总 4 个 delta
    │
    ▼
[子 Agent E] 报告撰写
    │
    └──▶ 返回 report_markdown
    │
    ▼
[主 Agent] 推送报告（Tool: pushReport）
    │
    ▼
[主 Agent] 记录反馈（Tool: recordFeedback）
    │
    ▼
本轮 Loop 结束，等待下一次 Heartbeat
```

---

## 3. 四类推理流程详细设计

### 3.1 推理流程 1：Supply vs Demand Balance（供需平衡推理）

#### 3.1.1 目标

判断当前 AI 算力产业链的**供需平衡状态**，识别紧缺/过剩环节。

#### 3.1.2 输入

```python
# 供需平衡推理的输入
supplyDemandInput = {
    "triggerEvent": {                      # 触发事件（来自 S3）
        "eventId": "evt_hbm4_2026q3",
        "metric": "HBM4 mass production",
        "direction": "expansion",
        "eventScore": 85.0
    },
    "supplySignals": [                     # 供给侧信号（来自 S3）
        {"company": "SK Hynix", "metric": "HBM 产能", "direction": "expansion", "score": 87},
        {"company": "Samsung", "metric": "HBM 产能", "direction": "expansion", "score": 82},
        {"company": "Micron", "metric": "HBM 产能", "direction": "expansion", "score": 78}
    ],
    "demandSignals": [                     # 需求侧信号（来自 S3）
        {"metric": "Cloud Capex", "direction": "expansion", "score": 85},
        {"metric": "Token Demand", "direction": "expansion", "score": 90}
    ],
    "constraintChain": [                   # 约束链（来自 KG）
        {"from": "HBM", "to": "GPU", "constraint": 0.95, "weight": 0.92},
        {"from": "CoWoS", "to": "GPU", "constraint": 0.90, "weight": 0.88},
        {"from": "GPU", "to": "Cloud Capex", "constraint": 0.85, "weight": 0.85}
    ]
}
```

#### 3.1.3 推理流程

```
[子 Agent A] 供需平衡推理
    │
    ▼
Step 1: 查询 KG 当前供需状态
    Tool: queryPath(from="supply", to="demand", maxHops=3)
    → 获取完整供需传导链
    │
    ▼
Step 2: 查询 S3 各环节信号
    Tool: querySignals(signalType="supply", minScore=70)
    Tool: querySignals(signalType="demand", minScore=70)
    → 获取各环节的供需信号
    │
    ▼
Step 3: LLM 推理供需平衡
    Prompt: "基于以下供需信号和约束链，判断当前供需平衡状态..."
    │
    ├──▶ 识别瓶颈环节（constraint > 0.8）
    ├──▶ 计算供需缺口（supply_growth vs demand_growth）
    ├──▶ 判断平衡状态（shortage/balance/oversupply）
    └──▶ 识别缓解/恶化趋势
    │
    ▼
Step 4: 输出 supply_demand_delta
```

#### 3.1.4 输出（model_delta）

```python
# 供需平衡推理输出
supplyDemandDelta = {
    "deltaType": "supply_demand_balance",
    "timestamp": "2026-06-21T08:30:00Z",
    "triggerEvent": "evt_hbm4_2026q3",
    
    "overallStatus": "shortage",           # shortage/balance/oversupply
    "severity": 0.85,                      # 0-1，紧缺严重度
    
    "bottlenecks": [                       # 瓶颈环节
        {
            "node": "HBM",
            "constraint": 0.95,
            "direction": "worsening",      # worsening/easing/stable
            "estimatedDuration": "2028",   # 预计缓解时间
            "confidence": "high"
        },
        {
            "node": "CoWoS",
            "constraint": 0.90,
            "direction": "stable",
            "estimatedDuration": "2027",
            "confidence": "medium"
        }
    ],
    
    "supplyDemandGap": {                   # 供需缺口
        "HBM": {"supplyGrowth": 0.30, "demandGrowth": 0.58, "gap": -0.28},
        "GPU": {"supplyGrowth": 0.35, "demandGrowth": 0.50, "gap": -0.15},
        "Cloud": {"supplyGrowth": 0.40, "demandGrowth": 0.45, "gap": -0.05}
    },
    
    "trendAnalysis": "HBM 短缺加剧，GPU 短缺缓解中，Cloud 接近平衡",
    
    "competingHypotheses": [               # 竞争假设
        {
            "hypothesis": "HBM 短缺持续到 2028",
            "weight": 0.75,
            "evidence": ["SK Hynix 产能售罄", "TSMC CoWoS 扩产不足"]
        },
        {
            "hypothesis": "HBM 短缺 2027 缓解",
            "weight": 0.25,
            "evidence": ["三星 HBM4 领先 6 个月", "美光扩产"]
        }
    ],
    
    "confidence": 0.82,
    "supportingSignals": ["sig_001", "sig_002", "sig_003"]
}
```

---

### 3.2 推理流程 2：Technology Roadmap Evolution（技术路线演进推理）

#### 3.2.1 目标

追踪 AI 算力产业链的**技术路线演进**，识别架构变化对供需的影响。

#### 3.2.2 输入

```python
techRoadmapInput = {
    "triggerEvent": {
        "eventId": "evt_hbm4_2026q3",
        "metric": "HBM4 mass production",
        "direction": "expansion"
    },
    "techSignals": [                       # 技术信号（来自 S3）
        {"technology": "HBM3E", "direction": "maturing", "score": 85},
        {"technology": "HBM4", "direction": "emerging", "score": 82},
        {"technology": "CoWoS", "direction": "expansion", "score": 80}
    ],
    "techGraph": {                         # 技术图谱（来自 KG）
        "hbm": ["HBM2E", "HBM3", "HBM3E", "HBM4"],
        "packaging": ["CoWoS", "InFO", "EMIB", "XDFOI"],
        "process": ["7nm", "5nm", "3nm", "2nm"]
    }
}
```

#### 3.2.3 推理流程

```
[子 Agent B] 技术路线推理
    │
    ▼
Step 1: 查询 KG 技术节点链
    Tool: queryTechnology(category="Memory", depth=3)
    → 获取 HBM/封装/制程的技术演进链
    │
    ▼
Step 2: 查询 S3 技术信号
    Tool: querySignals(signalType="tech", minScore=70)
    → 获取各技术节点的最新信号
    │
    ▼
Step 3: LLM 推理技术演进
    Prompt: "基于以下技术信号和图谱，判断技术路线演进方向..."
    │
    ├──▶ 识别技术代际切换（如 HBM3E → HBM4）
    ├──│  判断切换时点（mass production 时间）
    ├──▶ 识别架构变化（如 Transformer → MoE）
    ├──│  判断对供需的影响
    ├──▶ 识别国产替代进度
    └──▶ 预测下一代技术节点
    │
    ▼
Step 4: 输出 tech_roadmap_delta
```

#### 3.2.4 输出（model_delta）

```python
techRoadmapDelta = {
    "deltaType": "tech_roadmap_evolution",
    "timestamp": "2026-06-21T08:35:00Z",
    "triggerEvent": "evt_hbm4_2026q3",
    
    "techShifts": [                        # 技术代际切换
        {
            "category": "Memory",
            "from": "HBM3E",
            "to": "HBM4",
            "transitionTiming": "2026 Q4",
            "impactOnSupply": "HBM4 初期产能受限，加剧短缺",
            "impactOnDemand": "带宽需求驱动 HBM4 渗透",
            "confidence": "high"
        },
        {
            "category": "Packaging",
            "from": "CoWoS",
            "to": "CPO (Co-Packaged Optics)",
            "transitionTiming": "2026 H2",
            "impactOnSupply": "CPO 量产初期良率挑战",
            "impactOnDemand": "AI 集群 scale-up 需求驱动",
            "confidence": "medium"
        }
    ],
    
    "architectureShifts": [                # 架构变化
        {
            "from": "Dense Transformer",
            "to": "MoE (Mixture of Experts)",
            "impact": "训练算力需求分散，推理算力需求集中",
            "timeline": "2026-2027"
        },
        {
            "from": "Training Dominant",
            "to": "Inference Dominant",
            "impact": "推理占比 2/3，改变 GPU 需求结构",
            "timeline": "2026"
        }
    ],
    
    "chinaSubstitution": {                 # 国产替代进度
        "HBM": {
            "progress": 0.30,
            "gap": "制程差距 + 设备封锁",
            "estimatedParity": "2028"
        },
        "GPU": {
            "progress": 0.35,
            "leader": "华为昇腾",
            "estimatedParity": "2027"
        }
    },
    
    "nextGenPrediction": {                 # 下一代预测
        "HBM5": {"expectedTiming": "2028", "keyDriver": "带宽需求"},
        "1nm process": {"expectedTiming": "2027", "keyDriver": "GAA 晶体管"}
    },
    
    "confidence": 0.78,
    "supportingSignals": ["sig_004", "sig_005", "sig_006"]
}
```

---

### 3.3 推理流程 3：Impact Propagation（影响传导推理）

#### 3.3.1 目标

基于 KG 的传导路径，推理**产业事件如何沿供应链传导**，识别受益/受损方。

#### 3.3.2 输入

```python
impactPropagationInput = {
    "triggerEvent": {
        "eventId": "evt_hbm4_2026q3",
        "metric": "HBM4 mass production delayed",
        "direction": "contraction"
    },
    "propagationPaths": [                  # 传导路径（来自 KG）
        {
            "path": ["HBM", "GPU", "Cloud", "Token", "Model Price"],
            "pathStrength": 0.72,
            "hops": 4
        },
        {
            "path": ["HBM", "GPU", "NVIDIA Revenue"],
            "pathStrength": 0.85,
            "hops": 2
        }
    ]
}
```

#### 3.3.3 推理流程

```
[子 Agent C] 影响传导推理
    │
    ▼
Step 1: 查询 KG 传导路径
    Tool: queryPath(from="HBM", to="Token", maxHops=5)
    → 获取所有可能的传导路径
    │
    ▼
Step 2: 查询 KG 约束链
    Tool: queryConstraints(productId="hbm4")
    → 获取 HBM4 的约束强度
    │
    ▼
Step 3: LLM 推理传导影响
    Prompt: "基于以下传导路径和约束链，推理事件影响..."
    │
    ├──▶ 沿每条路径推理影响方向（正向/负向）
    ├──│  计算影响强度（pathStrength × constraint）
    ├──▶ 识别受益方（如 HBM 供应商）
    ├──│  识别受损方（如云厂商成本上升）
    ├──▶ 估算影响时滞（传导到各环节的时间）
    └──▶ 识别二阶效应（如价格变化引发的需求抑制）
    │
    ▼
Step 4: 输出 impact_propagation_delta
```

#### 3.3.4 输出（model_delta）

```python
impactPropagationDelta = {
    "deltaType": "impact_propagation",
    "timestamp": "2026-06-21T08:40:00Z",
    "triggerEvent": "evt_hbm4_2026q3",
    
    "propagationPaths": [                  # 传导路径分析
        {
            "path": ["HBM4 延期", "HBM 产能↓", "GPU 出货↓", "Cloud Capex↓", "Token 供给↓", "推理价格↑"],
            "pathStrength": 0.72,
            "direction": "negative",       # 对终端用户为负面
            "timeLag": "3-6 个月",         # 传导时滞
            "confidence": "high"
        },
        {
            "path": ["HBM4 延期", "HBM 价格↑", "SK Hynix 毛利率↑", "SK Hynix 股价↑"],
            "pathStrength": 0.85,
            "direction": "positive",       # 对 SK Hynix 为正面
            "timeLag": "1-2 个月",
            "confidence": "high"
        }
    ],
    
    "beneficiaries": [                     # 受益方
        {
            "company": "SK Hynix",
            "ticker": "000660.KS",
            "impact": "HBM 价格上涨，毛利率提升",
            "magnitude": "high",
            "timeToImpact": "1-2 个月",
            "confidence": 0.85
        },
        {
            "company": "Samsung",
            "ticker": "005930.KS",
            "impact": "HBM4 领先 6 个月，抢占份额",
            "magnitude": "medium",
            "timeToImpact": "6-12 个月",
            "confidence": 0.70
        }
    ],
    
    "casualties": [                        # 受损方
        {
            "company": "NVIDIA",
            "ticker": "NVDA",
            "impact": "GPU 出货受限，短期营收承压",
            "magnitude": "medium",
            "timeToImpact": "3-6 个月",
            "confidence": 0.75
        },
        {
            "company": "OpenAI",
            "impact": "推理成本上升，毛利率下降",
            "magnitude": "medium",
            "timeToImpact": "6-12 个月",
            "confidence": 0.65
        }
    ],
    
    "secondOrderEffects": [                # 二阶效应
        {
            "effect": "推理价格上升 → 需求抑制",
            "probability": 0.40,
            "timeline": "12-18 个月"
        },
        {
            "effect": "国产替代加速 → 中国 GPU 厂商受益",
            "probability": 0.60,
            "timeline": "6-12 个月"
        }
    ],
    
    "confidence": 0.78,
    "supportingSignals": ["sig_007", "sig_008"]
}
```

---

### 3.4 推理流程 4：Company Impact Mapping（公司影响映射推理）

#### 3.4.1 目标

把产业事件的影响**映射到具体上市公司**，生成公司级影响评估。

#### 3.4.2 输入

```python
companyImpactInput = {
    "triggerEvent": "evt_hbm4_2026q3",
    "propagationDelta": impactPropagationDelta,  # 上游传导结果
    "companyUniverse": {                        # 公司池（来自 KG）
        "global": ["NVDA", "AMD", "TSMC", "ASML", "Broadcom", "MSFT", "GOOGL", "META"],
        "china": ["中芯国际", "海光信息", "寒武纪", "工业富联", "中际旭创"]
    }
}
```

#### 3.4.3 推理流程

```
[子 Agent D] 公司影响映射推理
    │
    ▼
Step 1: 查询 KG 公司供应链
    Tool: querySupplyChain(companyId="co_nvidia", depth=2)
    → 获取每个公司的上下游
    │
    ▼
Step 2: 查询 KG 公司关联事件
    Tool: queryCompanyEvents(companyId="co_nvidia")
    → 获取公司当前关联的所有事件
    │
    ▼
Step 3: LLM 推理公司影响
    Prompt: "基于传导结果和公司供应链，映射影响到具体公司..."
    │
    ├──▶ 对每个公司判断影响方向（正面/负面/中性）
    ├──│  估算影响幅度（营收/毛利率/股价）
    ├──▶ 区分短期影响 vs 长期影响
    ├──│  评估影响确定性
    └──▶ 识别中国公司国产替代机会
    │
    ▼
Step 4: 输出 company_impact_delta
```

#### 3.4.4 输出（model_delta）

```python
companyImpactDelta = {
    "deltaType": "company_impact_mapping",
    "timestamp": "2026-06-21T08:45:00Z",
    "triggerEvent": "evt_hbm4_2026q3",
    
    "globalCompanies": [                    # 全球公司影响
        {
            "company": "NVIDIA",
            "ticker": "NVDA",
            "impactDirection": "negative",
            "impactMagnitude": "medium",    # low/medium/high
            "revenueImpact": "-2% to -5%", # 营收影响
            "marginImpact": "neutral",
            "timeHorizon": "short",        # short/medium/long
            "confidence": 0.75,
            "reasoning": "HBM4 延期 → GPU 出货受限 → 短期营收承压",
            "action": "monitor"            # monitor/buy/sell/hold
        },
        {
            "company": "SK Hynix",
            "ticker": "000660.KS",
            "impactDirection": "positive",
            "impactMagnitude": "high",
            "revenueImpact": "+10% to +15%",
            "marginImpact": "positive",
            "timeHorizon": "medium",
            "confidence": 0.85,
            "reasoning": "HBM 价格上涨 + 市占率 57% → 量价齐升",
            "action": "buy"
        },
        {
            "company": "TSMC",
            "ticker": "TSM",
            "impactDirection": "neutral",
            "impactMagnitude": "low",
            "revenueImpact": "neutral",
            "marginImpact": "neutral",
            "timeHorizon": "long",
            "confidence": 0.70,
            "reasoning": "CoWoS 需求不变，但 HBM4 延期影响先进封装节奏",
            "action": "hold"
        }
    ],
    
    "chinaCompanies": [                     # 中国公司影响
        {
            "company": "中芯国际",
            "ticker": "00981.HK",
            "impactDirection": "positive",
            "impactMagnitude": "medium",
            "impactType": "substitution_acceleration",
            "reasoning": "HBM4 延期 → 国产替代紧迫性上升 → 中芯先进制程需求增加",
            "confidence": 0.65,
            "timeHorizon": "long"
        },
        {
            "company": "中际旭创",
            "ticker": "300308.SZ",
            "impactDirection": "positive",
            "impactMagnitude": "high",
            "impactType": "demand_growth",
            "reasoning": "GPU 短缺 → 云厂商加大光模块采购 → 800G/1.6T 需求旺盛",
            "confidence": 0.80,
            "timeHorizon": "medium"
        },
        {
            "company": "寒武纪",
            "ticker": "688256.SH",
            "impactDirection": "positive",
            "impactMagnitude": "medium",
            "impactType": "substitution_acceleration",
            "reasoning": "NVIDIA GPU 短缺 → 国产推理芯片需求上升",
            "confidence": 0.60,
            "timeHorizon": "medium"
        }
    ],
    
    "confidence": 0.75,
    "supportingSignals": ["sig_009", "sig_010"]
}
```

---

## 4. 推理流程编排

### 4.1 单事件触发的推理编排

当一个重大事件触发时，4 类推理的执行顺序：

```
事件触发（eventScore > 80）
    │
    ▼
┌─────────────────────────────────────────────────────────┐
│  并行执行（无依赖关系）                                   │
│                                                         │
│  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐   │
│  │ 供需平衡    │  │ 技术路线    │  │ 公司映射    │   │
│  │ 推理        │  │ 推理        │  │ 推理        │   │
│  │ (子 Agent A)│  │ (子 Agent B)│  │ (子 Agent D)│   │
│  └──────┬──────┘  └──────┬──────┘  └──────┬──────┘   │
│         │                │                │            │
└─────────┼────────────────┼────────────────┼───────────┘
          │                │                │
          └────────────────┼────────────────┘
                           │
                           ▼
              ┌─────────────────────┐
              │  影响传导推理       │
              │  (子 Agent C)       │
              │                     │
              │  依赖：供需平衡结果  │
              │  + 技术路线结果     │
              └──────────┬──────────┘
                         │
                         ▼
              ┌─────────────────────┐
              │  汇总 4 个 delta    │
              │  (主 Agent)         │
              └──────────┬──────────┘
                         │
                         ▼
              ┌─────────────────────┐
              │  报告撰写           │
              │  (子 Agent E)       │
              └─────────────────────┘
```

**依赖关系**：
- 供需平衡（A）、技术路线（B）、公司映射（D）**可并行**（无依赖）
- 影响传导（C）**依赖** A + B 的结果（需要供需状态和技术演进作为输入）
- 报告撰写（E）**依赖** A + B + C + D 全部完成

### 4.2 并行执行优化

OpenClaw 支持子 session 并行，主 Agent 可同时启动多个子 Agent：

```python
# 主 Agent 调度逻辑（伪代码）
async def orchestrateReasoning(triggerEvent):
    """
    编排 4 类推理流程
    :param triggerEvent: 触发事件
    :return: 汇总报告
    """
    # 并行启动 A/B/D（无依赖）
    taskA = launchSubAgent("supply_demand", triggerEvent)
    taskB = launchSubAgent("tech_roadmap", triggerEvent)
    taskD = launchSubAgent("company_mapping", triggerEvent)
    
    # 等待 A/B 完成
    deltaA, deltaB = await asyncio.gather(taskA, taskB)
    
    # 启动 C（依赖 A/B）
    taskC = launchSubAgent("impact_propagation", triggerEvent, deltaA, deltaB)
    deltaC = await taskC
    
    # 等待 D 完成
    deltaD = await taskD
    
    # 汇总
    allDeltas = [deltaA, deltaB, deltaC, deltaD]
    
    # 启动报告撰写
    report = await launchSubAgent("report_writer", allDeltas)
    
    return report
```

---

## 5. 报告生成模板

### 5.1 日报模板（Daily Report）

```markdown
# AI 产业日报 — {date}

## Executive Summary
{一句话总结当日最重要的产业变化}
- 触发事件：{eventId}
- 整体判断：{overallStatus}（severity: {severity}）
- 置信度：{confidence}

## 1. Supply Side Changes（供给侧变化）
### 1.1 关键瓶颈
| 环节 | 约束强度 | 趋势 | 预计缓解 |
|------|---------|------|---------|
| {node} | {constraint} | {direction} | {estimatedDuration} |

### 1.2 供给信号
- {company}: {metric} {direction}（score: {score}）

## 2. Demand Side Changes（需求侧变化）
### 2.1 需求增长
- {metric}: {growth}（score: {score}）

### 2.2 供需缺口
| 环节 | 供给增长 | 需求增长 | 缺口 |
|------|---------|---------|------|
| {node} | {supplyGrowth} | {demandGrowth} | {gap} |

## 3. Technology Shifts（技术路线变化）
### 3.1 技术代际切换
- {from} → {to}（时点：{timing}）
  - 对供给影响：{impactOnSupply}
  - 对需求影响：{impactOnDemand}

### 3.2 架构变化
- {from} → {to}（时间：{timeline}）
  - 影响：{impact}

## 4. Impact Propagation（影响传导）
### 4.1 传导路径
{path} → 影响强度: {pathStrength}，时滞: {timeLag}

### 4.2 二阶效应
- {effect}（概率: {probability}，时间: {timeline}）

## 5. Company Impact（公司影响）
### 5.1 全球公司
| 公司 | 代码 | 影响方向 | 幅度 | 营收影响 | 建议 |
|------|------|---------|------|---------|------|
| {company} | {ticker} | {direction} | {magnitude} | {revenueImpact} | {action} |

### 5.2 中国公司
| 公司 | 代码 | 影响方向 | 幅度 | 影响类型 |
|------|------|---------|------|---------|
| {company} | {ticker} | {direction} | {magnitude} | {impactType} |

## 6. Risk Scenarios（风险情景）
### 6.1 竞争假设
- 假设 1: {hypothesis}（权重: {weight}）
- 假设 2: {hypothesis}（权重: {weight}）

### 6.2 关键不确定性
- {uncertainty1}
- {uncertainty2}

## 7. Signal References（信号引用）
- {signalId}: {metric} {direction}（score: {score}）

---
*报告由 Loop Engineering 系统自动生成 | 置信度: {overall_confidence}*
```

### 5.2 事件驱动报告模板（Event-Driven Report）

当重大事件触发时，生成更聚焦的深度报告：

```markdown
# 产业事件深度分析 — {eventTitle}

## 事件概述
- 事件 ID: {eventId}
- 触发时间: {timestamp}
- 事件评分: {eventScore}
- 主导方向: {dominantDirection}
- 共识度: {directionConsensus}

## 事件背景
{事件背景描述}

## 影响分析

### 1. 供需影响
{supplyDemandDelta.trendAnalysis}

### 2. 技术影响
{techRoadmapDelta 的关键发现}

### 3. 传导路径
{impactPropagationDelta 的关键路径}

### 4. 公司影响
{companyImpactDelta 的关键公司}

## 竞争假设
{competingHypotheses}

## 行动建议
- 短期: {shortTermAction}
- 中期: {mediumTermAction}
- 长期: {longTermAction}

## 监控点
- {monitorPoint1}
- {monitorPoint2}

---
*事件驱动报告 | 置信度: {confidence}*
```

---

## 6. Feedback Loop 设计

### 6.1 反馈数据结构

```python
# 反馈记录（存入 OpenClaw Memory）
feedbackRecord = {
    "feedbackId": "fb_20260621_001",
    "signalId": "sig_20260621_hbm4_001",
    "eventId": "evt_hbm4_2026q3",
    
    "prediction": {                        # 原预测
        "direction": "expansion",
        "magnitude": "high",
        "timeToImpact": "1-2 个月",
        "predictedAt": "2026-06-21T08:30:00Z"
    },
    
    "actualOutcome": {                     # 实际结果
        "direction": "delayed",
        "actualTiming": "2026 Q4",
        "verifiedAt": "2026-09-15T00:00:00Z"
    },
    
    "accuracyScore": 0.30,                 # 准确度 0-1（0=完全错误）
    "errorType": "timing_error",           # direction_error/magnitude_error/timing_error
    
    "rootCause": "低估了 CoWoS 封装良率挑战",
    
    "lessonsLearned": "CoWoS 良率信号权重需提升",
    
    "signalWeightAdjustment": {            # 信号权重调整建议
        "sourceId": "src_skhynix_newsroom",
        "oldAuthorityScore": 0.95,
        "newAuthorityScore": 0.90,
        "reason": "SK Hynix 官方时间表过于乐观"
    }
}
```

### 6.2 反馈循环流程

```
┌─────────────────────────────────────────────────────────────────┐
│                    Feedback Loop                                 │
│                                                                  │
│  ┌──────────────┐                                                │
│  │ 推理输出      │                                                │
│  │ (prediction) │                                                │
│  └──────┬───────┘                                                │
│         │                                                        │
│         ▼                                                        │
│  ┌──────────────┐                                                │
│  │ 存入 Memory  │ ← 记录预测，等待验证                            │
│  └──────┬───────┘                                                │
│         │                                                        │
│         ▼                                                        │
│  ┌──────────────┐                                                │
│  │ 定时验证     │ ← 每周检查预测是否被证实/证伪                    │
│  │ (每周一次)   │                                                │
│  └──────┬───────┘                                                │
│         │                                                        │
│         ▼                                                        │
│  ┌──────────────┐                                                │
│  │ 计算准确率   │ ← 对比 prediction vs actualOutcome              │
│  └──────┬───────┘                                                │
│         │                                                        │
│         ▼                                                        │
│  ┌──────────────┐                                                │
│  │ 调整权重     │ ← 反馈给 S3，调整信源权威性                     │
│  └──────┬───────┘                                                │
│         │                                                        │
│         ▼                                                        │
│  ┌──────────────┐                                                │
│  │ 更新 prompt  │ ← 优化推理 prompt                              │
│  └──────────────┘                                                │
│                                                                  │
└─────────────────────────────────────────────────────────────────┘
```

### 6.3 评估指标

| 指标 | 定义 | 目标 |
|------|------|------|
| **方向准确率** | 预测方向与实际方向一致的比例 | > 70% |
| **幅度准确率** | 预测幅度与实际幅度匹配的比例 | > 60% |
| **时点准确率** | 预测时点 ±2 个月内的比例 | > 50% |
| **置信度校准** | 高置信度（>0.8）预测的准确率 | > 75% |
| **信号源可靠性** | 各信源历史准确率 | 持续更新 |

---

## 7. 推理 Prompt 设计

### 7.1 供需平衡推理 Prompt

```python
SUPPLY_DEMAND_PROMPT = """
你是 AI 算力产业链的供需分析专家。

## 任务
基于以下信号和约束链，判断当前供需平衡状态。

## 输入
- 触发事件: {triggerEvent}
- 供给信号: {supplySignals}
- 需求信号: {demandSignals}
- 约束链: {constraintChain}

## 分析要求
1. 识别瓶颈环节（constraint > 0.8）
2. 计算各环节供需缺口（supplyGrowth - demandGrowth）
3. 判断整体平衡状态（shortage/balance/oversupply）
4. 识别趋势（worsening/easing/stable）
5. 保留竞争假设（不强制合并冲突）

## 输出格式
严格按 supply_demand_delta JSON schema 输出，含：
- overallStatus, severity
- bottlenecks[]
- supplyDemandGap{}
- trendAnalysis
- competingHypotheses[]
- confidence, supportingSignals

## 原则
- 证据驱动：每个结论引用 signalId
- 多假设并存：冲突不强制合并
- 时间衰减：旧信号权重低
"""
```

### 7.2 技术路线推理 Prompt

```python
TECH_ROADMAP_PROMPT = """
你是 AI 算力技术路线分析专家。

## 任务
基于以下技术信号和图谱，判断技术路线演进方向。

## 输入
- 触发事件: {triggerEvent}
- 技术信号: {techSignals}
- 技术图谱: {techGraph}

## 分析要求
1. 识别技术代际切换（如 HBM3E → HBM4）
2. 判断切换时点（mass production 时间）
3. 识别架构变化（如 Transformer → MoE）
4. 评估国产替代进度
5. 预测下一代技术节点

## 输出格式
严格按 tech_roadmap_delta JSON schema 输出，含：
- techShifts[]
- architectureShifts[]
- chinaSubstitution{}
- nextGenPrediction{}
- confidence

## 原则
- 区分成熟技术 vs 新兴技术
- 关注技术切换对供需的二阶影响
- 国产替代进度需区分"战略储备"vs"短期业绩"
"""
```

### 7.3 影响传导推理 Prompt

```python
IMPACT_PROPAGATION_PROMPT = """
你是 AI 算力产业链影响传导分析专家。

## 任务
基于传导路径和约束链，推理事件影响沿供应链的传导。

## 输入
- 触发事件: {triggerEvent}
- 传导路径: {propagationPaths}
- 约束链: {constraintChain}
- 供需平衡结果: {supplyDemandDelta}
- 技术路线结果: {techRoadmapDelta}

## 分析要求
1. 沿每条路径推理影响方向（正面/负面）
2. 计算影响强度（pathStrength × constraint）
3. 识别受益方和受损方
4. 估算传导时滞
5. 识别二阶效应

## 输出格式
严格按 impact_propagation_delta JSON schema 输出，含：
- propagationPaths[]
- beneficiaries[]
- casualties[]
- secondOrderEffects[]
- confidence

## 原则
- 传导有时滞，不是即时
- 二阶效应概率需标注
- 受益/受损需区分短期 vs 长期
"""
```

### 7.4 公司影响映射 Prompt

```python
COMPANY_IMPACT_PROMPT = """
你是 AI 算力产业公司影响分析专家。

## 任务
把产业事件的影响映射到具体上市公司。

## 输入
- 触发事件: {triggerEvent}
- 传导结果: {impactPropagationDelta}
- 公司池: {companyUniverse}
- 公司供应链: {supplyChains}

## 分析要求
1. 对每个公司判断影响方向（正面/负面/中性）
2. 估算影响幅度（营收/毛利率）
3. 区分短期 vs 长期影响
4. 评估影响确定性
5. 中国公司需评估国产替代机会

## 输出格式
严格按 company_impact_delta JSON schema 输出，含：
- globalCompanies[]
- chinaCompanies[]
- confidence

## 原则
- 区分"逻辑影响"vs"业绩影响"
- 国产替代需评估进度和确定性
- action 建议: monitor/buy/sell/hold
"""
```

---

## 8. 与 S3/KG 的集成时序

### 8.1 事件驱动的完整时序

```
T+0:    S3 检测到新 SignalEvent（score > 80）
        │
        ▼
T+1s:   S3 Webhook → OpenClaw Gateway
        │
        ▼
T+2s:   OpenClaw 主 Agent 启动 Agent Loop
        │
        ▼
T+3s:   主 Agent 调用 S3 API 查询事件详情
        │
        ▼
T+5s:   主 Agent 调用 KG API 查询传导路径
        │
        ▼
T+10s:  主 Agent 并行启动子 Agent A/B/D
        │
        ├──▶ 子 Agent A（供需平衡）
        │    ├── T+15s: 查询 S3 供需信号
        │    ├── T+20s: 查询 KG 约束链
        │    ├── T+30s: LLM 推理
        │    └── T+35s: 返回 deltaA
        │
        ├──▶ 子 Agent B（技术路线）
        │    ├── T+15s: 查询 S3 技术信号
        │    ├── T+20s: 查询 KG 技术图谱
        │    ├── T+30s: LLM 推理
        │    └── T+35s: 返回 deltaB
        │
        └──▶ 子 Agent D（公司映射）
             ├── T+15s: 查询 KG 公司供应链
             ├── T+25s: LLM 推理
             └── T+30s: 返回 deltaD
        
T+35s:  主 Agent 启动子 Agent C（影响传导，依赖 A/B）
        │
        ├── T+40s: LLM 推理（用 deltaA + deltaB）
        └── T+50s: 返回 deltaC
        
T+50s:  主 Agent 汇总 4 个 delta
        │
        ▼
T+52s:  主 Agent 启动子 Agent E（报告撰写）
        │
        └── T+58s: 返回 report_markdown
        
T+58s:  主 Agent 推送报告（Gateway → Telegram/微信）
        │
        ▼
T+60s:  主 Agent 记录反馈到 Memory
        │
        ▼
T+60s:  本轮 Loop 结束

总延迟: ~60 秒
```

### 8.2 Heartbeat 驱动的常规时序

```
T+0:    Heartbeat 触发（每 30 分钟）
        │
        ▼
T+2s:   主 Agent 查询 S3 最近 30 分钟新信号
        │
        ▼
T+5s:   主 Agent 查询 KG 活跃事件
        │
        ├──无重大事件──▶ 返回 HEARTBEAT_OK（本轮结束）
        │
        └──有重大事件──▶ 进入事件驱动流程（同上）
```

---

## 9. 成本控制

### 9.1 LLM 调用预算

| 场景 | LLM 调用次数 | 模型 | 单次成本 | 总成本 |
|------|-------------|------|---------|--------|
| Heartbeat 常规（无事件） | 1 | 小模型 | $0.01 | $0.01 |
| 事件驱动（单事件） | 5 | 4×大模型 + 1×大模型（报告） | $0.10 | $0.50 |
| 日报生成（每日 1 次） | 5 | 同上 | $0.10 | $0.50 |
| 周报生成（每周 1 次） | 8 | 6×大模型 + 2×大模型 | $0.10 | $0.80 |

### 9.2 日均成本估算

- Heartbeat 48 次/天 × $0.01 = $0.48
- 事件驱动 2 次/天 × $0.50 = $1.00
- 日报 1 次/天 × $0.50 = $0.50
- **Layer 3 日均 ≈ $2.00**

---

## 10. 实施路线图

### Phase 5：OpenClaw 部署（1 周）

- [ ] 云端 Docker 部署 OpenClaw
- [ ] 配置多模型路由
- [ ] 编写 SOUL.md（产业分析师人格）
- [ ] 编写 HEARTBEAT.md（任务清单）
- [ ] 配置 Gateway（Telegram + 微信）
- [ ] 验证 Heartbeat 自动触发

### Phase 6：MCP 插件开发（1 周）

- [ ] 开发 `s3_tools.py`（信号查询工具）
- [ ] 开发 `kg_tools.py`（图谱查询工具）
- [ ] 开发 `report_tools.py`（报告生成工具）
- [ ] 注册插件到 OpenClaw
- [ ] 验证 Agent Loop 能调用 S3/KG API

### Phase 7：推理流程调试（1 周）

- [ ] 实现供需平衡推理 Prompt + 子 Agent
- [ ] 实现技术路线推理 Prompt + 子 Agent
- [ ] 实现影响传导推理 Prompt + 子 Agent
- [ ] 实现公司映射推理 Prompt + 子 Agent
- [ ] 实现报告撰写 Prompt + 子 Agent
- [ ] 实现主 Agent 编排逻辑（并行调度）
- [ ] 端到端测试：事件 → 推理 → 报告

### Phase 8：Feedback Loop（1 周）

- [ ] 实现反馈记录到 Memory
- [ ] 实现定时验证任务（每周）
- [ ] 实现准确率计算
- [ ] 实现信源权重调整反馈
- [ ] 实现 prompt 版本管理

---

## 11. 风险与缓解

| 风险 | 影响 | 缓解措施 |
|------|------|---------|
| LLM 推理幻觉 | delta 失真 | confidence 维度 + 人工抽检 |
| 推理延迟过长 | 报告不及时 | 子 Agent 并行 + turn 限制 |
| 上下文膨胀 | 推理质量下降 | 主/子 session 隔离 + 上下文压缩 |
| 传导路径过深 | 推理爆炸 | 限制 maxHops=5 + 路径强度阈值 |
| 反馈延迟 | 权重调整慢 | 短周期验证（每周）+ 长周期验证（每月） |
| OpenClaw 版本变更 | 接口不稳定 | 抽象层隔离 + 版本锁定 |

---

## 12. 后续模块预告

本模块完成后，下一步将进入：

1. **Layer 4 Report Generator 详细设计**：报告模板引擎、多渠道推送、报告归档
2. **MCP 插件代码实现**：S3/KG 工具的具体代码
3. **Phase 1 S3 MVP 实施**：开始编码 S3 核心模块

---

**文档结束**
