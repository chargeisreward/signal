#!/bin/bash
# 探测 OpenClaw CLI 命令和文档

OPENCLAW="/home/ubuntu/.npm-global/bin/openclaw"

echo "=== 1. OpenClaw 顶级命令 ==="
$OPENCLAW --help 2>&1 | head -60

echo ""
echo "=== 2. OpenClaw chat 子命令 ==="
$OPENCLAW chat --help 2>&1 | head -30

echo ""
echo "=== 3. OpenClaw send 子命令 ==="
$OPENCLAW send --help 2>&1 | head -30

echo ""
echo "=== 4. OpenClaw agent 子命令 ==="
$OPENCLAW agent --help 2>&1 | head -30

echo ""
echo "=== 5. OpenClaw heartbeat 子命令 ==="
$OPENCLAW heartbeat --help 2>&1 | head -30

echo ""
echo "=== 6. Gateway 文档 ==="
cat /home/ubuntu/.npm-global/lib/node_modules/openclaw/docs/automation/cron-vs-heartbeat.md 2>/dev/null | head -50

echo ""
echo "=== 7. WebSocket 端点探测 ==="
# 尝试 WebSocket 升级
curl -s -i -N \
  -H "Connection: Upgrade" \
  -H "Upgrade: websocket" \
  -H "Sec-WebSocket-Version: 13" \
  -H "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==" \
  -H "Authorization: Bearer 56f156d49c7ea4cc3412157d487e2a6269d190fd3b53493284454b7546e4cf8f" \
  "http://127.0.0.1:18789/ws" 2>&1 | head -20

echo ""
echo "=== 8. /ws 路径 ==="
curl -s -o /dev/null -w "HTTP %{http_code}" "http://127.0.0.1:18789/ws" 2>&1

echo ""
echo "=== 9. OpenClaw 文档目录 ==="
find /home/ubuntu/.npm-global/lib/node_modules/openclaw/docs -name "*.md" -path "*/gateway/*" 2>/dev/null
find /home/ubuntu/.npm-global/lib/node_modules/openclaw/docs -name "*.md" -path "*/api/*" 2>/dev/null
ls /home/ubuntu/.npm-global/lib/node_modules/openclaw/docs/ 2>/dev/null
