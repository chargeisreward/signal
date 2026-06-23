#!/usr/bin/env python3
"""检查 OpenClaw 配置中的 LLM API Key。"""
import json
import os

configPath = os.path.expanduser("~/.openclaw/openclaw.json")
if not os.path.exists(configPath):
    print("openclaw.json 不存在")
    exit(1)

with open(configPath) as f:
    config = json.load(f)

# 查找 providers / models 配置
providers = config.get("providers", {})
models = config.get("models", {})

print("=== Providers ===")
for name, prov in providers.items():
    apiKey = prov.get("apiKey", prov.get("key", ""))
    baseUrl = prov.get("baseUrl", prov.get("url", ""))
    if apiKey:
        print(f"  {name}: key={apiKey[:15]}... url={baseUrl}")
    else:
        print(f"  {name}: no key, url={baseUrl}")

print("\n=== Models ===")
if isinstance(models, dict):
    for name, model in models.items():
        provider = model.get("provider", "") if isinstance(model, dict) else ""
        print(f"  {name}: provider={provider}")
elif isinstance(models, list):
    for model in models:
        name = model.get("name", model.get("id", ""))
        provider = model.get("provider", "")
        print(f"  {name}: provider={provider}")

print("\n=== Gateway ===")
gateway = config.get("gateway", {})
print(f"  port: {gateway.get('port', 'N/A')}")
print(f"  defaultModel: {gateway.get('defaultModel', gateway.get('default', 'N/A'))}")
