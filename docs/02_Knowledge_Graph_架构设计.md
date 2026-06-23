# Loop Engineering — Knowledge Graph 架构设计文档

> **文档版本**：v1.0
> **日期**：2026-06-21
> **模块定位**：Loop Engineering 产业认知闭环系统的第二层（Layer 2）
> **依赖关系**：上游依赖 Signal Scoring System（S3）的 Signal + SignalScore；下游供 Reasoning Loop 推理使用

---

## 1. 概述

### 1.1 系统定位

Knowledge Graph（以下简称 **KG**）是 Loop Engineering 产业版的**结构化认知层**。它把 S3 输出的离散信号编织成一张**动态产业结构图**，让下游 Reasoning Loop 不再面对"一堆信号"，而是面对"一个可推理的产业模型"。

> **核心原则**：graph is not a static map, but a living model of the industry.
> KG 的 edge weight 由 S3 的 `compositeScore` 驱动，随信号衰减而衰减，随新信号到来而更新——它本身就是 loop 的一部分。

### 1.2 在 Loop Engineering 中的位置

```
┌─────────────────────────────────────────────────────────────────┐
│                    Loop Engineering 产业版                       │
│                                                                  │
│  ┌──────────┐   ┌──────────┐   ┌──────────┐   ┌──────────┐     │
│  │ Data     │ → │ Signal   │ → │ Knowledge│ → │ Reasoning│     │
│  │ Ingestion│   │ Scoring  │   │ Graph    │   │ Loop     │     │
│  │ (Layer 0)│   │ (S3)     │   │ (KG) ◀── │   │ (Layer 3)│     │
│  └──────────┘   └──────────┘   └────┬─────┘   └──────────┘     │
│       ↑              │              │                          │
│       │              ↓              ▼                          │
│  ┌────┴─────┐   ┌──────────┐   ┌──────────┐                   │
│  │ Feedback │ ← │ Report   │ ← │ Graph    │                   │
│  │ Loop     │   │ Generator│   │ Queries  │                   │
│  │ (Layer 5)│   │ (Layer 4)│   │          │                   │
│  └──────────┘   └──────────┘   └──────────┘                   │
│                                                                  │
└─────────────────────────────────────────────────────────────────┘
```

KG 处于 Layer 2，是连接"信号世界"与"推理世界"的桥梁。

### 1.3 设计目标

| 目标 | 量化指标 | 优先级 |
|------|---------|--------|
| 产业结构建模 | 覆盖 GPU→HBM→封装→云→模型→Token 全链路 | P0 |
| 动态权重 | edge weight 由 S3 信号实时驱动，更新延迟 < 5 分钟 | P0 |
| 区域供应链 | 中国/美国/台湾/韩国/日本供应链子图 | P0 |
| 公司影响映射 | 全球 + 中国上市公司映射到图谱节点 | P0 |
| 传导推理 | 支持单跳/多跳影响传导查询 | P1 |
| 冲突可视化 | 同一 edge 上的 competing hypotheses 可见 | P1 |
| 历史回溯 | 图谱任意时间点状态可回溯 | P2 |

---

## 2. 图谱 Schema 设计

### 2.1 节点类型（Node Labels）

KG 采用**多标签图模型**，每个节点有一个主标签 + 多个属性标签。

#### 2.1.1 核心节点类型

| 节点类型 | 标签 | 说明 | 示例 |
|---------|------|------|------|
| **Company** | `Company` | 公司实体 | NVIDIA, SK Hynix, 中芯国际 |
| **Product** | `Product` | 具体产品 | H100, HBM3E, CoWoS |
| **Technology** | `Technology` | 技术节点/路线 | 3nm, EUV, Chiplet, CPO |
| **Facility** | `Facility` | 产能/工厂 | TSMC Fab18, SK Hynix M15X |
| **Market** | `Market` | 市场指标 | GPU市场, HBM市场, Cloud Capex |
| **Region** | `Region` | 地理区域 | US, CN, TW, KR, JP |
| **Event** | `Event` | 产业事件（来自 S3 SignalEvent） | HBM4量产事件 |
| **Metric** | `Metric` | 量化指标 | HBM产能, GPU出货量, Token需求 |

#### 2.1.2 节点属性 Schema

```python
# Company 节点
{
  "nodeId": "co_nvidia",
  "label": "Company",
  "name": "NVIDIA",
  "ticker": "NVDA",
  "region": "US",
  "sector": "AI Chips",
  "marketCap": 3800000000000,           # 美元
  "tier": 1,                             # 产业地位 1=龙头 2=重要 3=跟随
  "tags": ["GPU", "AI", "datacenter"],
  "description": "AI 加速器龙头",
  "updatedAt": "2026-06-21T08:00:00Z"
}

# Product 节点
{
  "nodeId": "prod_h100",
  "label": "Product",
  "name": "H100",
  "category": "GPU",                     # GPU/HBM/Packaging/Server/Optics
  "vendor": "co_nvidia",
  "generation": "Hopper",
  "processNode": "4nm",
  "hbmCapacity": "80GB HBM3",
  "launchDate": "2022-10",
  "status": "shipping",                  # rumored/announced/shipping/eol
  "tags": ["datacenter", "AI training"]
}

# Technology 节点
{
  "nodeId": "tech_hbm3e",
  "label": "Technology",
  "name": "HBM3E",
  "category": "Memory",                 # Memory/Process/Packaging/Interconnect
  "generation": "3E",
  "bandwidth": "1.2 TB/s",
  "maturity": "mass_production",         # research/pilot/mass_production/eol
  "suppliers": ["co_skhynix", "co_micron", "co_samsung"],
  "successor": "tech_hbm4"
}

# Facility 节点
{
  "nodeId": "fac_tsmc_fab18",
  "label": "Facility",
  "name": "TSMC Fab18",
  "owner": "co_tsmc",
  "region": "TW",
  "location": "Tainan",
  "processNodes": ["3nm", "2nm"],
  "capacityWafersPerMonth": 150000,
  "status": "operating"
}

# Market 节点
{
  "nodeId": "mkt_hbm",
  "label": "Market",
  "name": "HBM Market",
  "category": "Memory",
  "size2026": 54600000000,               # 美元
  "growthYoY": 0.58,
  "status": "shortage",                  # shortage/balance/oversupply
  "severity": 0.85                       # 紧缺严重度 0-1
}

# Metric 节点（量化指标，由 S3 信号驱动）
{
  "nodeId": "met_hbm_capacity",
  "label": "Metric",
  "name": "HBM 产能",
  "category": "supply",
  "unit": "wafers/month",
  "currentValue": 250000,
  "previousValue": 180000,
  "direction": "expansion",
  "lastUpdated": "2026-06-21T08:00:00Z",
  "sourceSignalIds": ["sig_20260620_hbm_cap_001"]
}

# Event 节点（来自 S3 SignalEvent）
{
  "nodeId": "evt_hbm4_2026q3",
  "label": "Event",
  "eventId": "evt_hbm4_2026q3_production",  # 对应 S3 的 SignalEvent
  "metric": "HBM4 mass production timeline",
  "company": "SK Hynix",
  "status": "contested",                     # emerging/contested/resolved/expired
  "dominantDirection": "expansion",
  "directionConsensus": 0.85,
  "eventScore": 82.3,
  "firstSignalAt": "2026-06-19T10:00:00Z",
  "lastSignalAt": "2026-06-21T08:06:00Z"
}

# Region 节点
{
  "nodeId": "reg_cn",
  "label": "Region",
  "name": "China",
  "code": "CN",
  "role": "both",                            # supplier/demand/both
  "notes": "国产替代加速，推理芯片崛起"
}
```

### 2.2 边类型（Relationship Types）

#### 2.2.1 核心边类型

| 边类型 | 方向 | 说明 | 权重来源 |
|--------|------|------|---------|
| `SUPPLIES` | Company → Product | 公司供应产品 | 静态 + 信号强化 |
| `PRODUCES_AT` | Company → Facility | 公司在工厂生产 | 静态 |
| `USES_TECH` | Product → Technology | 产品使用技术 | 静态 |
| `SUPPLIED_BY` | Product → Product | 产品间供应关系（如 GPU←HBM） | **动态（S3 驱动）** |
| `PART_OF` | Product → Market | 产品属于市场 | 静态 |
| `COMPETES_WITH` | Company → Company | 公司竞争 | 静态 |
| `IMPACTS` | Event → Node | 事件影响节点 | **动态（S3 驱动）** |
| `DRIVES` | Metric → Metric | 指标驱动指标（传导链） | **动态（S3 驱动）** |
| `LOCATED_IN` | Company/Facility → Region | 地理归属 | 静态 |
| `DEPENDS_ON` | Company → Company | 供应链依赖 | **动态（S3 驱动）** |
| `SUBSTITUTE_OF` | Product → Product | 替代关系 | 静态 + 信号强化 |

#### 2.2.2 边属性 Schema（动态权重核心）

```python
# 动态边（SUPPLIED_BY / DRIVES / DEPENDS_ON / IMPACTS）
{
  "edgeId": "edge_gpu_hbm_001",
  "type": "SUPPLIED_BY",
  "fromNode": "prod_h100",
  "toNode": "prod_hbm3e",
  "weight": 0.92,                          # 0-1, 当前动态权重
  "baseWeight": 0.85,                      # 静态基础权重（产业结构决定）
  "signalBoost": 0.07,                     # 信号强化量
  "direction": "constraint",               # constraint/enabler/neutral
  "constraint": 0.90,                      # 约束强度 0-1（HBM 约束 GPU）
  "lastSignalAt": "2026-06-21T08:06:00Z",
  "supportingSignals": [                   # 支撑此边的信号
    {
      "signalId": "sig_20260621_hbm4_001",
      "compositeScore": 87.5,
      "effectiveWeight": 0.82,
      "direction": "expansion"
    },
    {
      "signalId": "sig_20260620_trendforce_hbm4",
      "compositeScore": 82.0,
      "effectiveWeight": 0.75,
      "direction": "expansion"
    }
  ],
  "competingHypotheses": [                 # 竞争假设（冲突时存在）
    {
      "direction": "constraint_easing",
      "weight": 0.15,
      "signals": ["sig_20260619_analyst_hbm_ease"]
    }
  ],
  "uncertainty": 0.18,                     # 综合不确定性
  "updatedAt": "2026-06-21T08:07:00Z"
}
```

---

## 3. 产业结构建模

### 3.1 AI 算力产业链主图

这是 KG 的核心子图，描述 AI 算力从最底层硅片到最上层 Token 需求的完整链路。

```
┌─────────────────────────────────────────────────────────────────────┐
│                    AI 算力产业链主图                                  │
│                                                                      │
│  [硅片/设备]                                                          │
│      │                                                               │
│      ▼                                                               │
│  [晶圆制造] ─── TSMC, Samsung, SMIC, Intel Foundry                  │
│      │                                                               │
│      ├──▶ [GPU/AI芯片] ─── NVIDIA, AMD, Broadcom, 寒武纪, 海光       │
│      │        │                                                      │
│      │        ├──▶ [HBM] ─── SK Hynix, Samsung, Micron              │
│      │        │        │                                             │
│      │        │        └──▶ (constraint: HBM 约束 GPU 出货)          │
│      │        │                                                      │
│      │        └──▶ [先进封装] ─── TSMC CoWoS, ASE, 长电科技          │
│      │                 │                                             │
│      │                 └──▶ (constraint: CoWoS 约束 GPU 出货)        │
│      │                                                               │
│      ├──▶ [光模块] ─── 中际旭创, 新易盛, Coherent                    │
│      │                                                               │
│      └──▶ [电源/散热] ─── 台达, Vertiv, 英维克                       │
│                                                                      │
│  [AI 服务器] ─── 工业富联, 浪潮, Supermicro, Dell                    │
│      │                                                               │
│      ▼                                                               │
│  [云/数据中心] ─── AWS, Azure, GCP, Meta, Oracle, 字节, 阿里          │
│      │                                                               │
│      ▼                                                               │
│  [AI 模型] ─── OpenAI, Anthropic, Google, Meta, DeepSeek            │
│      │                                                               │
│      ▼                                                               │
│  [Token 需求] ─── 终端用户/企业 API 调用                             │
│                                                                      │
└─────────────────────────────────────────────────────────────────────┘
```

### 3.2 关键约束链（Constraint Chain）

产业分析的核心是识别"卡脖子"环节。KG 用 `constraint` 边属性建模：

```
HBM ──constraint:0.95──▶ GPU
 │                          │
 │ CoWoS ──constraint:0.90──▶ GPU
 │                          │
 ▼                          ▼
[GPU 出货量] ──drives:0.85──▶ [Cloud Capex]
                              │
                              ▼
                         [Token 供给]
                              │
                              ▼
                         [Token 需求] ──constraint:0.80──▶ [模型价格]
```

**关键约束链**（2026 年现状）：
1. **HBM → GPU**：constraint = 0.95（最紧）
2. **CoWoS → GPU**：constraint = 0.90
3. **GPU → Cloud Capex**：constraint = 0.85
4. **Cloud Capex → Token 供给**：constraint = 0.80

### 3.3 传导路径示例

当 S3 输出一个新信号"HBM4 量产延期"，KG 的传导推理路径：

```
[Event: HBM4 延期]
    │
    ▼ IMPACTS:0.90
[Metric: HBM 产能]
    │
    ▼ DRIVES:0.95 (constraint)
[Metric: GPU 出货量]
    │
    ▼ DRIVES:0.85
[Metric: Cloud Capex]
    │
    ▼ DRIVES:0.80
[Metric: Token 供给]
    │
    ▼ DRIVES:0.75
[Metric: 模型推理价格]  → 方向: 上涨
    │
    ▼ IMPACTS:0.70
[Company: OpenAI]  → 影响: 成本上升
[Company: Anthropic] → 影响: 成本上升
```

---

## 4. 区域供应链子图

### 4.1 全球供应链分区

```
┌─────────────────────────────────────────────────────────────────────┐
│                      全球 AI 芯片供应链分区                           │
│                                                                      │
│  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐                │
│  │   美国      │  │   台湾      │  │   韩国      │                │
│  │  (设计/云)  │  │  (代工/封)  │  │  (存储)     │                │
│  ├─────────────┤  ├─────────────┤  ├─────────────┤                │
│  │ NVIDIA      │  │ TSMC        │  │ SK Hynix    │                │
│  │ AMD         │  │ ASE         │  │ Samsung     │                │
│  │ Broadcom    │  │ 联发科      │  │ (HBM 龙头)  │                │
│  │ Micron      │  │ (CoWoS)     │  │              │                │
│  │ Intel       │  │              │  │              │                │
│  │ AWS/Azure/  │  │              │  │              │                │
│  │ GCP/Meta    │  │              │  │              │                │
│  └─────────────┘  └─────────────┘  └─────────────┘                │
│       │                │                │                           │
│       └────────────────┼────────────────┘                           │
│                        │                                            │
│                        ▼                                            │
│  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐                │
│  │   日本      │  │   中国      │  │   欧洲      │                │
│  │ (材料/设备) │  │ (国产替代)  │  │ (政策/车)   │                │
│  ├─────────────┤  ├─────────────┤  ├─────────────┤                │
│  │ 信越化学    │  │ 中芯国际    │  │ ASML        │                │
│  │ JSR         │  │ 海光信息    │  │ Infineon    │                │
│  │ 东京电子    │  │ 寒武纪      │  │ ST          │                │
│  │ (光刻胶)    │  │ 工业富联    │  │ (EUV 垄断)  │                │
│  │              │  │ 中际旭创    │  │              │                │
│  │              │  │ 长电科技    │  │              │                │
│  │              │  │ 长鑫存储    │  │              │                │
│  └─────────────┘  └─────────────┘  └─────────────┘                │
│                                                                      │
└─────────────────────────────────────────────────────────────────────┘
```

### 4.2 中国国产替代子图

中国供应链是特殊关注对象，需要单独建模"国产替代"路径：

```
[进口依赖]                          [国产替代路径]
NVIDIA GPU ──────────SUBSTITUTE_OF──▶ 华为昇腾 / 寒武纪 / 海光
SK Hynix HBM ────────SUBSTITUTE_OF──▶ 长鑫存储 (DRAM 前端) + 长江存储 (3D 封装)
TSMC CoWoS ──────────SUBSTITUTE_OF──▶ 长电科技 XDFOI / 通富微电 (2.5D/3D)
ASML EUV ────────────SUBSTITUTE_OF──▶ 上海微电子 (SMEE) [差距大]
Coherent 光模块 ─────SUBSTITUTE_OF──▶ 中际旭创 / 新易盛 / 光迅科技
```

**国产替代边的特殊属性**：

```python
{
  "edgeId": "edge_substitute_nvidia_huawei",
  "type": "SUBSTITUTE_OF",
  "fromNode": "prod_ascend_910c",
  "toNode": "prod_h100",
  "substitutionProgress": 0.35,           # 国产替代进度 0-1
  "performanceGap": 0.40,                # 性能差距 0-1（越小越好）
  "ecosystemMaturity": 0.30,             # 生态成熟度 0-1
  "policySupport": 0.90,                 # 政策支持力度 0-1
  "estimatedTimeToParity": "2028",       # 预计追平时间
  "constraints": ["制程差距", "EDA 工具", "生态"]
}
```

---

## 5. 动态权重机制（核心）

### 5.1 权重计算公式

KG 的动态 edge weight 由三部分组成：

```python
def computeEdgeWeight(edge, signals, currentTime):
    """
    计算边的动态权重
    :param edge: 边对象
    :param signals: 支撑此边的信号列表
    :param currentTime: 当前时间
    :return: 动态权重 0-1
    """
    # 1. 静态基础权重（产业结构决定）
    baseWeight = edge.baseWeight  # 如 HBM→GPU 约束 = 0.85
    
    # 2. 信号强化量（来自 S3 的有效权重）
    signalBoost = 0.0
    for signal in signals:
        # 使用 S3 的 effectiveWeight（已含衰减）
        signalBoost += signal.effectiveWeight * directionAlignment(edge, signal)
    signalBoost = min(signalBoost, 0.20)  # 上限 20%
    
    # 3. 冲突折扣（competing hypotheses 存在时）
    conflictDiscount = 0.0
    if edge.competingHypotheses:
        totalCompetingWeight = sum(h["weight"] for h in edge.competingHypotheses)
        conflictDiscount = totalCompetingWeight * 0.3
    
    # 综合权重
    dynamicWeight = baseWeight + signalBoost - conflictDiscount
    dynamicWeight = max(0.0, min(1.0, dynamicWeight))
    
    return dynamicWeight
```

### 5.2 权重更新触发机制

KG 的 edge weight 不是定时全量重算，而是**事件驱动 + 定时兜底**：

| 触发方式 | 频率 | 场景 |
|---------|------|------|
| **事件驱动** | 实时 | S3 输出新 SignalEvent 时，立即更新相关 edge |
| **定时兜底** | 每小时 | 全量重算所有 edge（处理信号衰减） |
| **手动触发** | 按需 | 用户查询时按需重算特定路径 |

### 5.3 信号到边的映射规则

S3 的信号如何映射到 KG 的边？这是两个系统集成的核心。

```python
# 信号到边的映射规则
SIGNAL_TO_EDGE_MAPPING = {
    # signalType → edgeType + 映射逻辑
    "supply": {
        "edgeType": "SUPPLIED_BY",
        "mapping": "根据 signal.company 和 signal.metric 匹配 Product 节点"
    },
    "demand": {
        "edgeType": "DRIVES",
        "mapping": "根据 signal.metric 匹配 Metric 节点"
    },
    "tech": {
        "edgeType": "USES_TECH",
        "mapping": "根据 signal.entities 中的技术名匹配 Technology 节点"
    },
    "pricing": {
        "edgeType": "DRIVES",
        "mapping": "根据 signal.metric 匹配 Market 节点的价格属性"
    },
    "policy": {
        "edgeType": "IMPACTS",
        "mapping": "根据 signal.entities 中的公司/地区匹配节点"
    }
}
```

---

## 6. 与 S3 的集成接口

### 6.1 S3 → KG 的数据流

```
S3 输出 SignalEvent
    │
    ▼
[KG Event Listener]（订阅 S3 webhook）
    │
    ├──▶ 1. 创建/更新 Event 节点
    │
    ├──▶ 2. 根据 signalType 映射到 edge
    │
    ├──▶ 3. 更新 edge 的 supportingSignals
    │
    ├──▶ 4. 重算 edge weight
    │
    ├──▶ 5. 若有冲突，更新 competingHypotheses
    │
    └──▶ 6. 触发下游 Reasoning Loop（通过 webhook）
```

### 6.2 S3 Webhook 接口

S3 在 SignalEvent 状态变更时，向 KG 推送 webhook：

```python
# S3 → KG 的 webhook payload
POST /webhooks/s3/signal-event
{
  "eventType": "signal_event_updated",
  "event": {
    "eventId": "evt_hbm4_2026q3_production",
    "metric": "HBM4 mass production timeline",
    "company": "SK Hynix",
    "status": "contested",
    "dominantDirection": "expansion",
    "directionConsensus": 0.85,
    "eventScore": 82.3,
    "cluster": ["sig_001", "sig_002", "sig_003"],
    "competingHypotheses": [...]
  },
  "signals": [                           # 聚类内的信号详情
    {
      "signalId": "sig_20260621_hbm4_001",
      "signalType": "supply",
      "company": "SK Hynix",
      "metric": "HBM4 mass production timeline",
      "direction": "expansion",
      "compositeScore": 87.5,
      "effectiveWeight": 0.82,
      "uncertainty": 0.15
    }
  ]
}
```

### 6.3 KG → S3 的反馈

KG 在图谱推理过程中，可能发现"信号缺失"的环节，向 S3 反馈"需要补充信号"：

```python
# KG → S3 的信号需求反馈
POST /api/v1/s3/signal-requests
{
  "requestId": "req_20260621_hbm4_supply",
  "metric": "HBM4 实际产能",
  "company": "SK Hynix",
  "reason": "KG 推理 HBM4→GPU 传导链时，发现 HBM4 产能数据缺失",
  "priority": "high",
  "requestedSignalTypes": ["supply", "pricing"]
}
```

---

## 7. 查询接口设计

### 7.1 核心 Cypher 查询模板

#### 7.1.1 查询某公司的供应链上下游

```cypher
// 查询 NVIDIA 的上游供应商（2 跳）
MATCH (nvidia:Company {name: 'NVIDIA'})<-[:SUPPLIED_BY*1..2]-(supplier:Company)
RETURN supplier.name, supplier.region, 
       collect(relationships(p)) as supplyChains
ORDER BY supplier.region
```

#### 7.1.2 查询某产品的约束链

```cypher
// 查询 H100 GPU 的所有约束环节
MATCH (gpu:Product {name: 'H100'})<-[r:SUPPLIED_BY]-(supplier:Product)
WHERE r.constraint > 0.7
RETURN supplier.name, r.constraint, r.weight, r.lastSignalAt
ORDER BY r.constraint DESC
```

#### 7.1.3 查询影响传导路径

```cypher
// 查询从 HBM 产能到 Token 价格的传导路径
MATCH path = (hbm:Metric {name: 'HBM 产能'})
             -[r:DRIVES*1..5]->
             (token:Metric {name: '模型推理价格'})
RETURN path, 
       [r in relationships(path) | r.weight] as weights,
       reduce(total = 1.0, r in relationships(path) | total * r.weight) as pathStrength
ORDER BY pathStrength DESC
LIMIT 5
```

#### 7.1.4 查询某区域的产业链

```cypher
// 查询中国 AI 芯片产业链
MATCH (c:Company)-[:LOCATED_IN]->(r:Region {code: 'CN'})
MATCH (c)-[:SUPPLIES|PRODUCES_AT|USES_TECH]-(related)
WHERE related.category IN ['GPU', 'HBM', 'Packaging', 'Server', 'Optics']
RETURN c.name, c.sector, collect(related.name) as products
```

#### 7.1.5 查询冲突事件

```cypher
// 查询当前所有 contested 事件
MATCH (e:Event {status: 'contested'})
RETURN e.metric, e.company, e.dominantDirection, 
       e.directionConsensus, e.competingHypotheses, e.eventScore
ORDER BY e.eventScore DESC
```

### 7.2 REST API 接口

```python
# 查询公司供应链
GET /api/v1/graph/company/{companyId}/supply-chain?depth=2

# 查询产品约束链
GET /api/v1/graph/product/{productId}/constraints?threshold=0.7

# 查询传导路径
GET /api/v1/graph/path?from=met_hbm_capacity&to=met_inference_price&maxHops=5

# 查询区域产业链
GET /api/v1/graph/region/{regionCode}?categories=GPU,HBM,Packaging

# 查询活跃事件
GET /api/v1/graph/events?status=contested&minScore=70

# 查询图谱快照（历史回溯）
GET /api/v1/graph/snapshot?timestamp=2026-06-01T00:00:00Z

# 图谱可视化数据（供前端）
GET /api/v1/graph/visualize?center=nvidia&depth=2&layout=force
```

---

## 8. 技术选型

### 8.1 图数据库选型

| 选项 | 优势 | 劣势 | 决策 |
|------|------|------|------|
| **Neo4j** | 成熟、Cypher 强大、生态丰富、ACID | 单机扩展性有限、社区版无集群 | ✅ **选定** |
| ArangoDB | 多模型（图+文档+KV）、集群 | Cypher 支持弱、学习曲线陡 | ❌ |
| NebulaGraph | 分布式、性能好 | 生态弱、运维复杂 | ❌ |
| RedisGraph | 轻量、快 | 功能有限、不适合复杂图 | ❌ |
| TigerGraph | 性能强、分布式 | 商业贵、学习曲线陡 | ❌ |

**决策理由**：
- 产业图谱节点量预估 < 10万，Neo4j 单机足够
- Cypher 查询能力强，适合复杂传导路径查询
- 生态成熟，可视化工具丰富（Neo4j Bloom / Gephi）
- 后续若需分布式，可迁移 NebulaGraph

### 8.2 完整技术栈

| 层 | 技术 | 选型理由 |
|----|------|---------|
| **图数据库** | Neo4j 5.x Community | 成熟、Cypher 强大 |
| **图可视化** | Neo4j Bloom（内部）+ vis.js（前端） | 内部探索 + 对外展示 |
| **图算法** | Neo4j GDS (Graph Data Science) | 路径分析、中心性、社区检测 |
| **集成层** | Python + neo4j-driver | 官方驱动，异步支持 |
| **Webhook 监听** | FastAPI + asyncio | 与 S3 同栈 |
| **定时任务** | Celery Beat（复用 S3 基础设施） | 减少组件 |
| **缓存** | Redis（复用） | 缓存高频查询结果 |

### 8.3 关键决策记录（ADR）

#### ADR-004：选择 Neo4j 而非多模型数据库

- **状态**：Accepted
- **上下文**：需要图查询能力，且未来可能需要文档存储
- **决策**：使用 Neo4j 作为专用图库，结构化数据仍存 Postgres
- **理由**：
  - 专用图库的查询能力远强于多模型库
  - Postgres 已承担结构化数据，职责分离
  - Neo4j + Postgres 双库，通过 nodeId 关联
- **后果**：需维护双库一致性（通过事件驱动保证）

#### ADR-005：图节点 ID 与 Postgres 主键统一

- **状态**：Accepted
- **上下文**：Neo4j 和 Postgres 都存储实体信息，需保证一致
- **决策**：Neo4j 节点的 `nodeId` 属性 = Postgres 表的主键
- **理由**：
  - 避免双库 ID 映射表
  - 跨库 JOIN 通过应用层完成
- **后果**：删除操作需双库同步

---

## 9. 数据库设计

### 9.1 Neo4j 图模型

```cypher
// 创建约束（唯一性）
CREATE CONSTRAINT company_id IF NOT EXISTS
FOR (c:Company) REQUIRE c.nodeId IS UNIQUE;

CREATE CONSTRAINT product_id IF NOT EXISTS
FOR (p:Product) REQUIRE p.nodeId IS UNIQUE;

CREATE CONSTRAINT technology_id IF NOT EXISTS
FOR (t:Technology) REQUIRE t.nodeId IS UNIQUE;

CREATE CONSTRAINT facility_id IF NOT EXISTS
FOR (f:Facility) REQUIRE f.nodeId IS UNIQUE;

CREATE CONSTRAINT market_id IF NOT EXISTS
FOR (m:Market) REQUIRE m.nodeId IS UNIQUE;

CREATE CONSTRAINT metric_id IF NOT EXISTS
FOR (m:Metric) REQUIRE m.nodeId IS UNIQUE;

CREATE CONSTRAINT event_id IF NOT EXISTS
FOR (e:Event) REQUIRE e.nodeId IS UNIQUE;

CREATE CONSTRAINT region_id IF NOT EXISTS
FOR (r:Region) REQUIRE r.nodeId IS UNIQUE;

// 索引
CREATE INDEX company_name IF NOT EXISTS FOR (c:Company) ON (c.name);
CREATE INDEX product_category IF NOT EXISTS FOR (p:Product) ON (p.category);
CREATE INDEX event_status IF NOT EXISTS FOR (e:Event) ON (e.status);
```

### 9.2 Postgres 辅助表（图谱元数据）

```sql
-- 图谱边历史表（用于回溯）
CREATE TABLE graph_edge_history (
    historyId          BIGSERIAL PRIMARY KEY,
    edgeId             VARCHAR(64) NOT NULL,
    edgeType           VARCHAR(32) NOT NULL,
    fromNode           VARCHAR(64) NOT NULL,
    toNode             VARCHAR(64) NOT NULL,
    weight             FLOAT NOT NULL,
    baseWeight         FLOAT NOT NULL,
    signalBoost        FLOAT NOT NULL,
    conflictDiscount   FLOAT NOT NULL,
    supportingSignals  JSONB NOT NULL,
    competingHypotheses JSONB,
    uncertainty        FLOAT NOT NULL,
    recordedAt         TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 图谱快照表（定期快照，用于历史回溯）
CREATE TABLE graph_snapshots (
    snapshotId         VARCHAR(64) PRIMARY KEY,
    snapshotAt         TIMESTAMPTZ NOT NULL,
    nodeCount          INTEGER NOT NULL,
    edgeCount          INTEGER NOT NULL,
    snapshotData       JSONB NOT NULL,          -- 完整图谱序列化
    createdAt          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 信号到边的映射日志
CREATE TABLE signal_edge_mappings (
    mappingId          BIGSERIAL PRIMARY KEY,
    signalId           VARCHAR(64) NOT NULL,
    edgeId             VARCHAR(64) NOT NULL,
    mappingRule        VARCHAR(32) NOT NULL,
    mappedAt           TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
```

---

## 10. 图谱初始化与维护

### 10.1 初始化数据源

KG 需要一份**静态产业结构底图**作为基础，动态信号在此之上叠加：

| 数据源 | 用途 | 获取方式 |
|--------|------|---------|
| 公司列表 | 创建 Company 节点 | 手动维护 + S3 信源补充 |
| 产品目录 | 创建 Product 节点 | 手动维护 + 财报提取 |
| 技术路线图 | 创建 Technology 节点 | TrendForce / SemiAnalysis |
| 工厂列表 | 创建 Facility 节点 | 公司 IR + 公开数据 |
| 供应链关系 | 创建静态 edge | SemiAnalysis / 公司公告 |

### 10.2 初始化脚本结构

```python
# 图谱初始化脚本结构
"""
init_graph/
├── 01_companies.py          # 创建公司节点
├── 02_products.py           # 创建产品节点
├── 03_technologies.py       # 创建技术节点
├── 04_facilities.py         # 创建工厂节点
├── 05_markets.py            # 创建市场节点
├── 06_metrics.py            # 创建指标节点
├── 07_regions.py            # 创建区域节点
├── 08_static_edges.py       # 创建静态边（SUPPLIES, USES_TECH 等）
└── 09_validation.py         # 图谱完整性校验
```

### 10.3 图谱健康检查

```python
def graphHealthCheck():
    """
    图谱健康检查
    :return: 健康报告
    """
    checks = {
        "orphan_nodes": "MATCH (n) WHERE NOT (n)--() RETURN count(n)",  # 孤立节点
        "self_loops": "MATCH (n)-[r]->(n) RETURN count(r)",             # 自环
        "stale_edges": "MATCH ()-[r]->() WHERE r.lastSignalAt < NOW() - INTERVAL '30 days' RETURN count(r)",  # 过期边
        "low_confidence_edges": "MATCH ()-[r]->() WHERE r.uncertainty > 0.5 RETURN count(r)",  # 高不确定性边
        "contested_events": "MATCH (e:Event {status: 'contested'}) RETURN count(e)"  # 争议事件
    }
    return checks
```

---

## 11. 与下游 Reasoning Loop 的接口

### 11.1 Reasoning Loop 调用 KG 的典型场景

```python
# 场景1：Supply vs Demand balance 推理
# KG 提供当前供需状态
GET /api/v1/graph/metrics?category=supply&company=NVIDIA
GET /api/v1/graph/metrics?category=demand&market=Cloud

# 场景2：技术路线演进推理
# KG 提供技术节点链
GET /api/v1/graph/technology/hbm/successors?depth=3

# 场景3：影响传导推理
# KG 提供传导路径
GET /api/v1/graph/path?from=met_hbm_capacity&to=co_nvidia&maxHops=5

# 场景4：公司影响映射
# KG 提供公司关联的所有活跃事件
GET /api/v1/graph/company/co_nvidia/events?status=active
```

### 11.2 KG 向 Reasoning Loop 推送

当 KG 检测到**重大图谱变化**时，主动推送 Reasoning Loop：

```python
# KG → Reasoning Loop 的 webhook
POST /webhooks/kg/graph-update
{
  "updateType": "constraint_change",
  "edge": {
    "from": "prod_hbm3e",
    "to": "prod_h100",
    "type": "SUPPLIED_BY",
    "oldWeight": 0.85,
    "newWeight": 0.95,
    "reason": "HBM 产能约束加剧",
    "triggeringEvent": "evt_hbm4_2026q3_production"
  },
  "affectedPaths": [                       # 受影响的传导路径
    "HBM→GPU→Cloud→Token",
    "HBM→GPU→NVIDIA Revenue"
  ],
  "priority": "high"
}
```

---

## 12. 评估指标

### 12.1 KG 自身评估

| 指标 | 定义 | 目标 |
|------|------|------|
| **图谱覆盖率** | 已建模的关键产业节点 / 总关键节点 | > 90% |
| **边权重准确率** | 高权重边（>0.8）被事实验证的比例 | > 75% |
| **传导路径召回率** | 实际发生的影响传导被 KG 路径覆盖的比例 | > 80% |
| **更新延迟** | S3 信号到 KG 边更新的 P95 时间 | < 5 分钟 |
| **冲突检测率** | 实际冲突被 KG 标注的比例 | > 85% |
| **图谱一致性** | 孤立节点 / 总节点 | < 5% |

### 12.2 图谱质量回归测试

建立**产业场景测试集**：
- 维护 20 个历史产业事件（如"HBM 短缺导致 GPU 涨价"）
- 每次图谱模型变更，验证 KG 能否正确还原传导路径
- 监控路径召回率、权重准确率

---

## 13. 实施路线图

### Phase 1：静态底图（1 周）

- [ ] 搭建 Neo4j 5.x + GDS
- [ ] 编写初始化脚本，创建 50 个核心公司节点
- [ ] 创建 100 个产品节点（GPU/HBM/封装/服务器/光模块）
- [ ] 创建技术节点（HBM3E/HBM4/CoWoS/3nm/2nm）
- [ ] 建立静态供应链边（SUPPLIES/USES_TECH/PART_OF）
- [ ] 图谱完整性校验

### Phase 2：动态权重 + S3 集成（2 周）

- [ ] 实现 S3 webhook 监听
- [ ] 实现信号到边的映射引擎
- [ ] 实现动态权重计算（baseWeight + signalBoost - conflictDiscount）
- [ ] 实现 Event 节点同步
- [ ] 实现 competingHypotheses 管理
- [ ] 实现定时兜底重算（每小时）

### Phase 3：区域子图 + 查询接口（1 周）

- [ ] 建立中国国产替代子图
- [ ] 建立区域供应链关系
- [ ] 实现 Cypher 查询模板库
- [ ] 实现 REST API 接口
- [ ] 实现图谱可视化数据接口

### Phase 4：历史回溯 + 评估（1 周）

- [ ] 实现图谱快照机制（每日快照）
- [ ] 实现边历史记录
- [ ] 建立产业场景测试集
- [ ] 实现图谱健康检查 Dashboard

---

## 14. 风险与缓解

| 风险 | 影响 | 缓解措施 |
|------|------|---------|
| 静态底图过时 | 图谱基础错误 | 季度人工审核 + S3 信号触发节点更新 |
| 信号到边映射错误 | 边权重失真 | 映射规则可配置 + 人工抽检 |
| 图谱膨胀 | 查询变慢 | 定期归档过期节点 + 索引优化 |
| 双库不一致 | 数据冲突 | 事件驱动同步 + 一致性校验任务 |
| Neo4j 单点故障 | 服务中断 | 每日备份 + 快速恢复预案 |
| 传导路径过深 | 推理爆炸 | 限制最大跳数（5 跳）+ 路径强度阈值 |

---

## 15. 后续模块预告

本模块完成后，下一步将进入：

1. **LangGraph Loop（Layer 3）**：基于 KG 的产业结构图，实现多 agent reasoning loop：
   - Supply vs Demand balance agent
   - 技术路线演进 agent
   - 影响传导推理 agent
   - 公司影响映射 agent
   - Loop 的 routing 优先级由 S3 的 `effectiveWeight` 和 KG 的 `edge.weight` 共同决定

2. **Report Generator（Layer 4）**：基于 Reasoning Loop 的输出，生成结构化产业报告

---

**文档结束**
