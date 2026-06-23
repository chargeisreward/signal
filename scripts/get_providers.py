#!/usr/bin/env python3
"""获取 OpenClaw LLM provider 配置。"""
import json

with open("/home/ubuntu/.openclaw/openclaw.json") as f:
    d = json.load(f)

providers = d.get("models", {}).get("providers", {})
for name, prov in providers.items():
    print(f"=== {name} ===")
    if isinstance(prov, dict):
        for k, v in prov.items():
            if "key" in k.lower() or "token" in k.lower():
                print(f"  {k}: {str(v)[:30]}...")
            elif "url" in k.lower() or "base" in k.lower() or "endpoint" in k.lower():
                print(f"  {k}: {v}")
            elif "model" in k.lower():
                print(f"  {k}: {v}")
