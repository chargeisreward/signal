#!/bin/bash
# 双周报生成 wrapper — 每周三执行，仅在偶数周生成
# 用法: crontab: 0 8 * * 3 /home/ubuntu/loopeng/scripts/run_biweekly.sh

set -e

# 判断当前 ISO 周数是否为偶数
WEEK_NUM=$(date +%V)
if [ $((WEEK_NUM % 2)) -ne 0 ]; then
    echo "$(date): 奇数周($WEEK_NUM)，跳过双周报生成"
    exit 0
fi

echo "$(date): 偶数周($WEEK_NUM)，开始生成双周报"

cd /home/ubuntu/loopeng
set -a
source /home/ubuntu/.openclaw/.env
set +a

/usr/bin/python3 -m scripts.generate_periodic_report --type biweekly
