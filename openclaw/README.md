# OpenClaw 产业分析配置

## 概述

本目录包含 Loop Engineering 产业版的 OpenClaw 配置文件，用于将云端已有的 OpenClaw 实例配置为 AI 算力产业分析师。

## 云端环境现状

| 组件 | 状态 | 说明 |
|------|------|------|
| OpenClaw | ✅ 已运行 | Gateway 端口 18789，自 Jun17 运行 |
| 多模型路由 | ✅ 已配置 | Agnes(主) + DeepSeek + GLM + Kimi |
| 飞书 | ✅ 已配置 | appId: YOUR_FEISHU_APP_ID |
| Brave 搜索 | ✅ 已配置 | API Key 已设置 |
| Cron/Heartbeat | ✅ 已启用 | 每 30 分钟自动触发 |
| Redis | ✅ 运行中 | 端口 6379 |
| Neo4j | ✅ 运行中 | 端口 7474/7687 |
| PostgreSQL | ✅ 运行中 | 端口 5432 (pgvector) |
| MinIO | ✅ 运行中 | 端口 9000-9001 |
| Telegram | ❌ 待配置 | 需创建 Bot 并配置 |
| 微信 | ❌ 待配置 | 需创建企业微信群机器人 |

## 文件说明

| 文件 | 说明 | 部署位置 |
|------|------|---------|
| `SOUL.md` | 产业分析师人格定义 | `~/.openclaw/workspace/SOUL.md` |
| `HEARTBEAT.md` | 产业监测任务清单 | `~/.openclaw/workspace/HEARTBEAT.md` |
| `model_config.yaml` | 多模型路由配置记录 | 参考文件（实际配置在 openclaw.json） |
| `telegram_config.yaml` | Telegram Bot 配置模板 | 参考文件 |
| `feishu_config.yaml` | 飞书配置记录 | 参考文件（已配置） |
| `wechat_config.yaml` | 微信配置模板 | 参考文件 |
| `tools/` | MCP 插件目录（Phase 6） | `~/.openclaw/workspace/tools/` |
| `prompts/` | 推理 Prompt 库（Phase 7） | `~/.openclaw/workspace/prompts/` |

## 部署步骤

### 步骤 1：备份现有配置

```bash
ssh ubuntu@43.130.62.66
cp ~/.openclaw/workspace/SOUL.md ~/.openclaw/workspace/SOUL.md.bak.$(date +%Y%m%d)
cp ~/.openclaw/workspace/HEARTBEAT.md ~/.openclaw/workspace/HEARTBEAT.md.bak.$(date +%Y%m%d)
```

### 步骤 2：上传产业分析配置

```bash
# 从本地上传到云端
scp -i ~/.ssh/id_ed25519 openclaw/SOUL.md ubuntu@43.130.62.66:~/.openclaw/workspace/SOUL.md
scp -i ~/.ssh/id_ed25519 openclaw/HEARTBEAT.md ubuntu@43.130.62.66:~/.openclaw/workspace/HEARTBEAT.md
```

### 步骤 3：验证配置生效

```bash
ssh ubuntu@43.130.62.66
# 查看 SOUL.md
cat ~/.openclaw/workspace/SOUL.md | head -20
# 查看 HEARTBEAT.md
cat ~/.openclaw/workspace/HEARTBEAT.md | head -20
# 检查 OpenClaw 日志
tail -20 /tmp/openclaw/openclaw-$(date +%Y-%m-%d).log
```

### 步骤 4：配置 Telegram（可选）

1. 通过 @BotFather 创建 Telegram Bot
2. 获取 Bot Token 和 Chat ID
3. 编辑 `~/.openclaw/openclaw.json`，在 `channels` 中添加 `telegram` 配置
4. 重启 OpenClaw Gateway

### 步骤 5：验证 Heartbeat

```bash
# 等待 30 分钟，检查日志是否出现 Heartbeat 执行记录
grep -i "heartbeat" /tmp/openclaw/openclaw-$(date +%Y-%m-%d).log | tail -10
```

## 验收标准

| 标准 | 状态 | 验证方法 |
|------|------|---------|
| T5.1 OpenClaw 容器可启动 | ✅ | Gateway 已运行（端口 18789） |
| T5.2 双模型路由 | ✅ | Agnes + DeepSeek + GLM + Kimi 已配置 |
| T5.3 SOUL.md 产业分析师人格 | ✅ | 已编写并部署 |
| T5.4 HEARTBEAT.md 任务清单 | ✅ | 已编写并部署 |
| T5.5 Telegram 可发送消息 | ⏳ | 需创建 Bot 后配置 |
| T5.6 微信可发送消息 | ⏳ | 需创建企业微信群机器人 |
| T5.7 飞书可发送消息 | ✅ | 已配置（appId: YOUR_FEISHU_APP_ID） |
| T5.8 Heartbeat 30分钟自动触发 | ✅ | Cron 已启用，日志显示 30 分钟周期 |
| T5.9 端到端可用 | ✅ | Gateway + Heartbeat + 飞书已就绪 |

## 注意事项

1. **不破坏现有配置**：SOUL.md 和 HEARTBEAT.md 会替换 workspace 中的文件，已先备份
2. **多项目共存**：workspace 中有其他项目（toronto_news 等），不影响产业分析配置
3. **模型选择**：Heartbeat 使用 Agnes（快速），深度推理使用 DeepSeek Reasoner
4. **飞书推送**：需创建飞书群聊并获取 chat_id 后更新配置
5. **MCP 工具**：Phase 6 开发后，工具将部署到 `~/.openclaw/workspace/tools/`
