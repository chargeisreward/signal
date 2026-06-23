#!/usr/bin/env python3
"""测试 agnisai API 对明确产业内容的信号抽取。"""
import asyncio
import json
import httpx

API_KEY = "sk-Mp1ljdJ5FcfeHtbx9QfPPBQFZdMP8Iny2XEPRXyb7rqQJFja"
BASE = "https://apihub.agnes-ai.com/v1"
MODEL = "agnes-2.0-flash"

SYSTEM = """你是 AI 算力产业分析师。从信源内容中抽取产业信号。返回 JSON 数组。
每个信号: {"company":"公司名","metric":"指标","direction":"increase/decrease/stable","confidence":0.8,"summary":"中文摘要"}
指标包括: 供需/价格/技术路线/资本开支/公司动态/市场趋势
只返回 JSON，不要其他文字。"""

USER = """请从以下内容中抽取产业信号：

来源: SK Hynix Newsroom
标题: SK Hynix Reports Record Revenue in Q1 2025 Driven by HBM Demand
内容: SK Hynix today announced its first-quarter 2025 financial results, reporting record revenue of 17.639 trillion won, a 22% increase year-over-year. The company attributed the strong performance to robust demand for high-bandwidth memory (HBM) used in AI accelerators, particularly from major customers like NVIDIA. HBM3E sales grew 3x compared to the previous quarter. The company expects HBM supply to remain tight through 2025 as it ramps up HBM4 production for next-generation AI GPUs."""


async def main():
    headers = {"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"}
    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": USER},
        ],
        "max_tokens": 2000,
        "temperature": 0.3,
    }

    print("测试明确产业内容...")
    async with httpx.AsyncClient(timeout=60) as client:
        resp = await client.post(f"{BASE}/chat/completions", json=payload, headers=headers)
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
        usage = data.get("usage", {})
        print(f"usage: {usage}")
        print(f"content: {content}")
        print(f"length: {len(content)}")


if __name__ == "__main__":
    asyncio.run(main())
