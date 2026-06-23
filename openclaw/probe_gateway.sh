#!/bin/bash
# 探测 OpenClaw Gateway API 端点

OPENCLAW_BIN="/home/ubuntu/.npm-global/bin/openclaw"
TOKEN="56f156d49c7ea4cc3412157d487e2a6269d190fd3b53493284454b7546e4cf8f"
GW="http://127.0.0.1:18789"

echo "=== 1. OpenClaw 版本 ==="
$OPENCLAW_BIN --version 2>&1

echo ""
echo "=== 2. Gateway 帮助 ==="
$OPENCLAW_BIN gateway --help 2>&1 | head -20

echo ""
echo "=== 3. 探测常见 API 路径 ==="
for path in /health /api /api/health /api/v1 /v1 /v1/health /agent /agents /chat /message /send /tools /plugins /models /channels /cron /heartbeat /soul /status /info /metrics; do
    resp=$(curl -s -o /dev/null -w "%{http_code}" -H "Authorization: Bearer $TOKEN" "$GW$path" 2>/dev/null)
    echo "  $path -> HTTP $resp"
done

echo ""
echo "=== 4. 探测 /api/ 子路径 ==="
for path in /api/chat /api/message /api/send /api/agent /api/agents /api/tools /api/plugins /api/models /api/channels /api/cron /api/heartbeat /api/status /api/info; do
    resp=$(curl -s -o /dev/null -w "%{http_code}" -H "Authorization: Bearer $TOKEN" "$GW$path" 2>/dev/null)
    echo "  $path -> HTTP $resp"
done

echo ""
echo "=== 5. 查找 OpenClaw 源码中的路由 ==="
grep -rOh '"/[a-z][^"]*"' /home/ubuntu/.npm-global/lib/node_modules/openclaw/dist/ 2>/dev/null | sort -u | head -50

echo ""
echo "=== 6. 查找 OpenClaw 文档 ==="
find /home/ubuntu/.npm-global/lib/node_modules/openclaw/docs -name "*.md" 2>/dev/null | head -10
