#!/bin/bash
# Loop Engineering 信源拉取定时任务
# 环境变量配置
export POSTGRES_HOST=localhost
export POSTGRES_PORT=5432
export POSTGRES_DB=loopengneering
export POSTGRES_USER=loop
export POSTGRES_PASSWORD=change_me_in_production
export SERVERFAN_TOKEN=d8sjijgo478opo5g29c0

cd /home/ubuntu/loopeng

# 根据参数执行不同任务
case "$1" in
    tier1)
        # Tier 1 信源：每 30 分钟
        python3 -m scripts.ingest_sources --tier 1 >> /home/ubuntu/loopeng/logs/ingest_tier1.log 2>&1
        ;;
    tier2)
        # Tier 2 信源：每 2 小时
        python3 -m scripts.ingest_sources --tier 2 >> /home/ubuntu/loopeng/logs/ingest_tier2.log 2>&1
        ;;
    tier3)
        # Tier 3 信源：每 6 小时
        python3 -m scripts.ingest_sources --tier 3 >> /home/ubuntu/loopeng/logs/ingest_tier3.log 2>&1
        ;;
    daily-report)
        # 每日报告推送：每天早上 8:00
        python3 -m scripts.ingest_sources --daily-report >> /home/ubuntu/loopeng/logs/daily_report.log 2>&1
        ;;
    *)
        echo "Usage: $0 {tier1|tier2|tier3|daily-report}"
        exit 1
        ;;
esac
