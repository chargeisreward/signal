#!/bin/bash
# 启动 dashboard 服务
pkill -f 'uvicorn dashboard.api' 2>/dev/null
sleep 1
cd /home/ubuntu/loopeng
set -a
source /home/ubuntu/.openclaw/.env
set +a
nohup /usr/bin/python3 -m uvicorn dashboard.api:app --host 0.0.0.0 --port 8005 > /home/ubuntu/loopeng/logs/dashboard.log 2>&1 &
sleep 3
echo "=== 进程检查 ==="
ps aux | grep 'uvicorn dashboard' | grep -v grep
echo "=== 健康检查 ==="
curl -s http://localhost:8005/api/v1/dashboard/health
echo ""
echo "=== 日志尾部 ==="
tail -10 /home/ubuntu/loopeng/logs/dashboard.log
