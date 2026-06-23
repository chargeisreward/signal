#!/bin/bash
# 探测 OpenClaw Gateway API 响应内容

TOKEN="56f156d49c7ea4cc3412157d487e2a6269d190fd3b53493284454b7546e4cf8f"
GW="http://127.0.0.1:18789"
AUTH="Authorization: Bearer $TOKEN"

echo "=== 1. /health (无认证) ==="
curl -s "$GW/health" | python3 -m json.tool 2>/dev/null || curl -s "$GW/health"

echo ""
echo "=== 2. /status ==="
curl -s -H "$AUTH" "$GW/status" | python3 -m json.tool 2>/dev/null | head -30

echo ""
echo "=== 3. /info ==="
curl -s -H "$AUTH" "$GW/info" | python3 -m json.tool 2>/dev/null | head -30

echo ""
echo "=== 4. /agents ==="
curl -s -H "$AUTH" "$GW/agents" | python3 -m json.tool 2>/dev/null | head -40

echo ""
echo "=== 5. /models ==="
curl -s -H "$AUTH" "$GW/models" | python3 -m json.tool 2>/dev/null | head -40

echo ""
echo "=== 6. /tools ==="
curl -s -H "$AUTH" "$GW/tools" | python3 -m json.tool 2>/dev/null | head -40

echo ""
echo "=== 7. /channels ==="
curl -s -H "$AUTH" "$GW/channels" | python3 -m json.tool 2>/dev/null | head -30

echo ""
echo "=== 8. /heartbeat ==="
curl -s -H "$AUTH" "$GW/heartbeat" | python3 -m json.tool 2>/dev/null | head -30

echo ""
echo "=== 9. /soul ==="
curl -s -H "$AUTH" "$GW/soul" | python3 -m json.tool 2>/dev/null | head -30

echo ""
echo "=== 10. /metrics ==="
curl -s -H "$AUTH" "$GW/metrics" | head -c 500

echo ""
echo "=== 11. /chat (POST 测试) ==="
curl -s -X POST -H "$AUTH" -H "Content-Type: application/json" \
  -d '{"message":"你好，请用一句话介绍你自己","sessionId":"test_verify"}' \
  "$GW/chat" | python3 -m json.tool 2>/dev/null | head -30 || echo "(非JSON响应)"

echo ""
echo "=== 12. /v1/chat (POST 测试) ==="
curl -s -X POST -H "$AUTH" -H "Content-Type: application/json" \
  -d '{"message":"你好","sessionId":"test_v1"}' \
  "$GW/v1/chat" | head -c 500

echo ""
echo "=== 13. 查看 OpenClaw 文档：gateway API ==="
find /home/ubuntu/.npm-global/lib/node_modules/openclaw/docs -name "*.md" | xargs grep -l -i "gateway\|api\|http\|curl" 2>/dev/null | head -10
