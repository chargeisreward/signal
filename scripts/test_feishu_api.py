"""测试飞书 API：获取 tenant_access_token 并查看 bot 信息。

使用 openclaw 配置中的 appId 和 appSecret。
"""
import json
import sys
import httpx


def main():
    """测试飞书 API 连通性。"""
    import os
    appId = os.environ.get("FEISHU_APP_ID", "YOUR_FEISHU_APP_ID")
    appSecret = os.environ.get("FEISHU_APP_SECRET", "YOUR_FEISHU_APP_SECRET")

    # 1. 获取 tenant_access_token
    print("1. 获取 tenant_access_token...")
    resp = httpx.post(
        "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
        json={"app_id": appId, "app_secret": appSecret},
        timeout=30,
    )
    print(f"   状态码: {resp.status_code}")
    data = resp.json()
    print(f"   响应: {json.dumps(data, ensure_ascii=False, indent=2)[:500]}")

    if data.get("code") != 0:
        print("   获取 token 失败")
        return

    token = data["tenant_access_token"]
    print(f"   token: {token[:20]}...")

    # 2. 查看 bot 信息
    print("\n2. 查看 bot 信息...")
    resp = httpx.get(
        "https://open.feishu.cn/open-apis/bot/v3/info",
        headers={"Authorization": f"Bearer {token}"},
        timeout=30,
    )
    print(f"   状态码: {resp.status_code}")
    print(f"   响应: {json.dumps(resp.json(), ensure_ascii=False, indent=2)[:500]}")

    # 3. 查看 bot 所在的群聊列表
    print("\n3. 查看 bot 所在的群聊列表...")
    resp = httpx.get(
        "https://open.feishu.cn/open-apis/im/v1/chats",
        headers={"Authorization": f"Bearer {token}"},
        timeout=30,
    )
    print(f"   状态码: {resp.status_code}")
    chatsData = resp.json()
    print(f"   响应: {json.dumps(chatsData, ensure_ascii=False, indent=2)[:1000]}")

    if chatsData.get("code") == 0 and chatsData.get("data", {}).get("items"):
        print("\n   群聊列表:")
        for chat in chatsData["data"]["items"]:
            print(f"   - chatId: {chat.get('chat_id')}, name: {chat.get('name')}, chatType: {chat.get('chat_type')}")


if __name__ == "__main__":
    main()
