#!/usr/bin/env python3
"""检查 OpenClaw 配置。"""
import json

with open("/home/ubuntu/.openclaw/openclaw.json") as f:
    d = json.load(f)

# 打印顶层键
print("顶层键:", list(d.keys()))

# 打印 models 配置
m = d.get("models", {})
print("\n=== models 类型:", type(m).__name__)
if isinstance(m, dict):
    print("models 键:", list(m.keys()))
    for k, v in m.items():
        if isinstance(v, dict):
            print(f"  {k}: {list(v.keys())}")
        elif isinstance(v, list):
            print(f"  {k}: list[{len(v)}]")
            if v:
                print(f"    第一个: {v[0] if not isinstance(v[0], dict) else list(v[0].keys())}")
        else:
            print(f"  {k}: {v}")
