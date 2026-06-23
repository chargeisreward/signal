#!/usr/bin/env python3
"""调试 agnisai API 信号抽取。"""
import asyncio
import json
import os
import httpx

AGNISAI_API_BASE = "https://apihub.agnes-ai.com/v1"
AGNISAI_MODEL = "agnes-2.0-flash"
API_KEY = "sk-Mp1ljdJ5FcfeHtbx9QfPPBQFZdMP8Iny2XEPRXyb7rqQJFja"

SYSTEM_PROMPT = """你是一位 AI 算力产业分析师。从给定的信源内容中抽取产业信号。

每个信号包含：
- company: 相关公司（如 NVIDIA/TSMC/SK Hynix/AMD/Intel 等，无则填 "N/A"）
- metric: 指标（如 产能利用率/出货量/价格/技术路线/供需/库存/资本开支 等）
- direction: 方向（increase/decrease/stable/unknown）
- confidence: 置信度（0.0-1.0）
- summary: 一句话摘要（中文，30字以内）

只抽取与 AI 算力产业相关的信号（芯片/半导体/算力硬件/数据中心/AI 模型等）。

返回 JSON 数组，格式：
[{"company": "NVIDIA", "metric": "供需", "direction": "increase", "confidence": 0.8, "summary": "NVIDIA GPU 供应紧张加剧"}]

如果没有产业信号，返回空数组 []。只返回 JSON，不要其他文字。"""

USER_PROMPT = """请从以下 2 条信源内容中抽取产业信号：

[1] 来源: Reddit r/MachineLearning
标题: I released a softmax-free attention model at GPT-2 Medium scale
内容: I released a softmax-free attention model at GPT-2 Medium scale (~354M params, 11.5B tokens): structural sparsity + tile-skipping kernels for long-context VRAM savings. Open weights + custom Triton kernels

[2] 来源: Hacker News
标题: Pledging Another $400k to the Zig Software Foundation
内容: Comments on pledging money to Zig Software Foundation"""


async def main():
    headers = {
        "Authorization": f"Bearer {API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": AGNISAI_MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": USER_PROMPT},
        ],
        "max_tokens": 2000,
        "temperature": 0.3,
    }

    print("调用 agnisai API...")
    async with httpx.AsyncClient(timeout=60) as client:
        response = await client.post(
            f"{AGNISAI_API_BASE}/chat/completions",
            json=payload,
            headers=headers,
        )
        print(f"状态码: {response.status_code}")
        print(f"响应头: {dict(response.headers)}")

        data = response.json()
        print(f"\nmodel: {data.get('model')}")
        print(f"usage: {data.get('usage')}")

        content = data["choices"][0]["message"]["content"]
        print(f"\n=== LLM 返回内容 ===")
        print(content)
        print(f"=== 长度: {len(content)} ===")

        # 尝试解析 JSON
        try:
            result = content.strip()
            if result.startswith("```"):
                import re
                result = re.sub(r"^```(?:json)?\s*", "", result)
                result = re.sub(r"\s*```$", "", result)
            signals = json.loads(result)
            print(f"\nJSON 解析成功: {len(signals)} 条信号")
            print(json.dumps(signals, ensure_ascii=False, indent=2))
        except json.JSONDecodeError as e:
            print(f"\nJSON 解析失败: {e}")
            print(f"原始内容: {repr(content[:200])}")


if __name__ == "__main__":
    asyncio.run(main())
