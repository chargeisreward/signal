# Loop Engineering 产业版

> AI 算力产业认知闭环系统 — 持续监测、供需分析、技术演进、公司影响、自动报告

## 项目简介

本系统是一个持续运行的"AI 产业经济学仿真系统"，通过 Loop Engineering 方法论不断修正对供需、技术与公司价值的理解。

### 5 层架构

| Layer | 模块 | 职责 |
|-------|------|------|
| Layer 1 | S3 (Signal Scoring System) | 信源采集 + 信号提取 + 6 维评分 + 冲突检测 |
| Layer 2 | KG (Knowledge Graph) | 产业结构图谱 + 动态权重 + 传导路径 |
| Layer 3 | Reasoning Loop (OpenClaw) | 4 类推理：供需/技术/传导/公司 |
| Layer 4 | Report Generator | 报告生成 + 多渠道推送 + 预测提取 |
| Layer 5 | Feedback Loop | 预测验证 + 4 类反馈通道 + Prompt 迭代 |

## 快速启动

### 前置条件

- Docker 28+
- Docker Compose v2+
- OpenClaw 已部署运行

### 1. 配置环境变量

```bash
cp .env.example .env
# 编辑 .env，填入 API Key、密码等
```

### 2. 启动基础设施（Postgres + Neo4j + Redis + MinIO）

```bash
cd docker
docker-compose up -d postgres neo4j redis minio
```

### 3. 验证服务

```bash
# Postgres
docker-compose exec postgres psql -U loop -d loopengneering -c '\dt'

# Neo4j
# 浏览器访问 http://localhost:7474

# Redis
docker-compose exec redis redis-cli ping

# MinIO
# 浏览器访问 http://localhost:9001
```

### 4. 启动应用服务

```bash
# 启动全部服务
docker-compose --profile full up -d

# 或单独启动某个服务
docker-compose --profile s3 up -d
```

## 目录结构

```
loopengneering/
├── docs/                    # 设计文档（6 份架构设计 + 1 份实施清单）
├── s3-service/              # Layer 1: 信号评分系统
├── kg-service/              # Layer 2: 知识图谱
├── openclaw/                # Layer 3: OpenClaw 配置（SOUL/HEARTBEAT/MCP 插件）
├── report-service/          # Layer 4: 报告生成器
├── feedback-service/        # Layer 5: 反馈闭环
├── dashboard/               # 前端 Dashboard
├── docker/                  # Docker 配置
│   ├── docker-compose.yml
│   ├── postgres/init.sql
│   ├── neo4j/init.cypher
│   └── nginx/nginx.conf
├── scripts/                 # 运维脚本
├── .env.example
└── README.md
```

## 服务端口

| 服务 | 端口 | 说明 |
|------|------|------|
| Postgres | 5432 | 主数据库 |
| Neo4j | 7474 / 7687 | 图数据库（HTTP / Bolt） |
| Redis | 6379 | 缓存与队列 |
| MinIO | 9000 / 9001 | 对象存储（API / Console） |
| S3 Service | 8001 | 信号评分 API |
| KG Service | 8002 | 知识图谱 API |
| Report Service | 8003 | 报告生成 API |
| Feedback Service | 8004 | 反馈闭环 API |
| Nginx | 80 | 反向代理 |
| OpenClaw | 18789 | Agent Gateway（云端已运行） |

## 设计文档

详细架构设计见 `docs/` 目录：

1. [01_Signal_Scoring_System_架构设计.md](docs/01_Signal_Scoring_System_架构设计.md) — Layer 1
2. [02_Knowledge_Graph_架构设计.md](docs/02_Knowledge_Graph_架构设计.md) — Layer 2
3. [03_OpenClaw整合评估与架构调整.md](docs/03_OpenClaw整合评估与架构调整.md) — 架构调整
4. [04_Layer3_Reasoning_Loop_详细设计.md](docs/04_Layer3_Reasoning_Loop_详细设计.md) — Layer 3
5. [05_Layer4_Report_Generator_详细设计.md](docs/05_Layer4_Report_Generator_详细设计.md) — Layer 4
6. [06_Layer5_Feedback_Loop_详细设计.md](docs/06_Layer5_Feedback_Loop_详细设计.md) — Layer 5
7. [07_实施任务清单.md](docs/07_实施任务清单.md) — 实施计划

## 开发环境

- **云端开发**：Remote SSH 连接 `43.130.62.66`
- **OpenClaw**：已部署运行，Gateway 在 `127.0.0.1:18789`
- **工作区**：`~/.openclaw/workspace/`（SOUL.md / HEARTBEAT.md）

## 技术栈

- **后端**：Python 3.10 + FastAPI + SQLAlchemy
- **数据库**：Postgres 16 + pgvector（向量检索）
- **图数据库**：Neo4j 5 Community
- **缓存**：Redis 7
- **对象存储**：MinIO
- **LLM**：OpenAI GPT-4o + Anthropic Claude
- **Agent 框架**：OpenClaw
- **前端**：React / Vue（待定）
- **部署**：Docker Compose
