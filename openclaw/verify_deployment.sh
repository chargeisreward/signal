#!/bin/bash
# Phase 5 部署验证脚本
# 测试 OpenClaw Agent 是否正确加载产业分析师人格

TOKEN="56f156d49c7ea4cc3412157d487e2a6269d190fd3b53493284454b7546e4cf8f"
GATEWAY="http://127.0.0.1:18789"

echo "=== 1. Gateway 健康检查 ==="
HEALTH=$(curl -s "$GATEWAY/health")
echo "$HEALTH"

echo ""
echo "=== 2. SOUL.md 内容验证 ==="
head -3 ~/.openclaw/workspace/SOUL.md
echo "行数: $(wc -l < ~/.openclaw/workspace/SOUL.md)"

echo ""
echo "=== 3. HEARTBEAT.md 内容验证 ==="
head -3 ~/.openclaw/workspace/HEARTBEAT.md
echo "行数: $(wc -l < ~/.openclaw/workspace/HEARTBEAT.md)"

echo ""
echo "=== 4. OpenClaw 配置验证 ==="
python3 -c "
import json
with open('/home/ubuntu/.openclaw/openclaw.json') as f:
    cfg = json.load(f)
print('主模型:', cfg['agents']['defaults']['model']['primary'])
print('备用模型:', cfg['agents']['defaults']['model']['fallbacks'])
print('飞书启用:', cfg['channels']['feishu']['enabled'])
print('Cron启用:', cfg['cron']['enabled'])
print('Gateway端口:', cfg['gateway']['port'])
print('工作区:', cfg['agents']['defaults']['workspace'])
"

echo ""
echo "=== 5. Heartbeat 日志验证（最近5条）==="
grep -o '"date":"[^"]*"' /tmp/openclaw/openclaw-2026-06-21.log | tail -5

echo ""
echo "=== 6. Docker 服务状态 ==="
docker ps --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}" 2>/dev/null | grep -E "loopeng|NAMES"

echo ""
echo "=== 部署验证完成 ==="
