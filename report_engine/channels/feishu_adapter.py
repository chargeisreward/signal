"""飞书推送适配器 — 利用 openclaw 的飞书应用配置发送消息。

使用 openclaw 配置中的 appId 和 appSecret 获取 tenant_access_token，
然后通过飞书开放平台 API 发送消息到指定用户。

环境变量（可从 ~/.openclaw/.env 加载）：
    FEISHU_APP_ID: 飞书应用 ID
    FEISHU_APP_SECRET: 飞书应用密钥
    FEISHU_RECEIVE_ID: 接收者 open_id（默认从 openclaw credentials 读取）

openclaw 配置位置：
    ~/.openclaw/openclaw.json → channels.feishu.appId / appSecret
    ~/.openclaw/credentials/feishu-default-allowFrom.json → allowFrom[0] 作为默认接收者
"""

import json
import os
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import httpx
import structlog

from report_engine.channels.channel_base import (
    ChannelAdapter,
    ChannelConfig,
    DeliveryResult,
    FormattedMessage,
)

logger = structlog.get_logger(__name__)


# =============================================================================
# 默认配置（从环境变量读取，避免硬编码敏感信息）
# =============================================================================
DEFAULT_APP_ID = os.environ.get("FEISHU_APP_ID", "")
DEFAULT_APP_SECRET = os.environ.get("FEISHU_APP_SECRET", "")
DEFAULT_RECEIVE_ID = os.environ.get("FEISHU_RECEIVE_ID", "")

# 飞书 API 端点
FEISHU_TOKEN_URL = "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal"
FEISHU_SEND_MSG_URL = "https://open.feishu.cn/open-apis/im/v1/messages"

# 飞书单条消息长度上限（保守值，避免超限）
MAX_POST_CONTENT_LENGTH = 28000
FEISHU_TIMEOUT = 30.0


# =============================================================================
# Token 缓存
# =============================================================================
_tokenCache = {"token": "", "expireAt": 0}


def getTenantAccessToken(appId: str, appSecret: str) -> str:
    """获取飞书 tenant_access_token（带缓存）。

    Args:
        appId: 飞书应用 ID
        appSecret: 飞书应用密钥

    Returns:
        str: tenant_access_token

    Raises:
        RuntimeError: 获取 token 失败
    """
    # 检查缓存（提前 5 分钟过期）
    if _tokenCache["token"] and time.time() < _tokenCache["expireAt"] - 300:
        return _tokenCache["token"]

    resp = httpx.post(
        FEISHU_TOKEN_URL,
        json={"app_id": appId, "app_secret": appSecret},
        timeout=30,
    )
    data = resp.json()

    if data.get("code") != 0:
        raise RuntimeError(f"获取 tenant_access_token 失败: {data.get('msg')}")

    token = data["tenant_access_token"]
    expire = data.get("expire", 7200)

    _tokenCache["token"] = token
    _tokenCache["expireAt"] = time.time() + expire

    logger.info("feishu_token_acquired", expireIn=expire)
    return token


def _loadOpenclawFeishuConfig() -> Dict[str, str]:
    """从 openclaw 配置文件加载飞书配置。

    读取 ~/.openclaw/openclaw.json 中的 channels.feishu 节点，
    以及 ~/.openclaw/credentials/feishu-default-allowFrom.json 中的默认接收者。

    Returns:
        Dict[str, str]: 包含 appId/appSecret/receiveId 的字典（缺失项为空字符串）
    """
    config: Dict[str, str] = {"appId": "", "appSecret": "", "receiveId": ""}

    # 1. 读取 openclaw.json 中的飞书应用配置
    openclawConfigPath = os.path.expanduser("~/.openclaw/openclaw.json")
    try:
        if os.path.exists(openclawConfigPath):
            with open(openclawConfigPath, "r", encoding="utf-8") as f:
                oc = json.load(f)
            feishuCfg = (oc.get("channels") or {}).get("feishu") or {}
            if feishuCfg.get("enabled"):
                config["appId"] = feishuCfg.get("appId", "")
                config["appSecret"] = feishuCfg.get("appSecret", "")
    except Exception as e:
        logger.warning("openclaw_feishu_config_load_failed", error=str(e))

    # 2. 读取默认接收者 open_id
    allowFromPath = os.path.expanduser(
        "~/.openclaw/credentials/feishu-default-allowFrom.json"
    )
    try:
        if os.path.exists(allowFromPath):
            with open(allowFromPath, "r", encoding="utf-8") as f:
                af = json.load(f)
            allowList = af.get("allowFrom") or []
            if allowList:
                config["receiveId"] = allowList[0]
    except Exception as e:
        logger.warning("openclaw_feishu_allowfrom_load_failed", error=str(e))

    return config


# =============================================================================
# FeishuAdapter 渠道适配器
# =============================================================================
class FeishuAdapter(ChannelAdapter):
    """飞书渠道适配器。

    实现 ChannelAdapter 接口，将报告格式化为飞书富文本消息并发送。
    配置优先级：传入 config > 环境变量 > openclaw 配置文件 > 内置默认值。
    """

    def __init__(self, config: Optional[ChannelConfig] = None):
        """初始化飞书适配器。

        Args:
            config: 渠道配置，credentials 中可包含：
                - appId: 飞书应用 ID
                - appSecret: 飞书应用密钥
                - receiveId: 默认接收者 open_id
        """
        super().__init__(config)
        self._appId, self._appSecret, self._receiveId = self._resolveCredentials()

    @property
    def channelType(self) -> str:
        """渠道类型标识。"""
        return "feishu"

    def _resolveCredentials(self):
        """解析飞书凭据（优先配置传入，其次环境变量，再次 openclaw 配置，最后默认值）。"""
        ocConfig = _loadOpenclawFeishuConfig()

        appId = ""
        appSecret = ""
        receiveId = ""

        # 1. 从传入的 config 中读取
        if self.config and self.config.credentials:
            appId = self.config.credentials.get("appId", "")
            appSecret = self.config.credentials.get("appSecret", "")
            receiveId = self.config.credentials.get("receiveId", "")

        # 2. 从环境变量读取
        if not appId:
            appId = os.environ.get("FEISHU_APP_ID", "")
        if not appSecret:
            appSecret = os.environ.get("FEISHU_APP_SECRET", "")
        if not receiveId:
            receiveId = os.environ.get("FEISHU_RECEIVE_ID", "")

        # 3. 从 openclaw 配置读取
        if not appId:
            appId = ocConfig.get("appId", "")
        if not appSecret:
            appSecret = ocConfig.get("appSecret", "")
        if not receiveId:
            receiveId = ocConfig.get("receiveId", "")

        # 4. 兜底默认值
        if not appId:
            appId = DEFAULT_APP_ID
        if not appSecret:
            appSecret = DEFAULT_APP_SECRET
        if not receiveId:
            receiveId = DEFAULT_RECEIVE_ID

        if not appId or not appSecret:
            logger.warning("feishu_credentials_missing")

        return appId, appSecret, receiveId

    async def _formatImpl(
        self, report: Dict[str, Any], reportContext: Dict[str, Any]
    ) -> FormattedMessage:
        """将报告格式化为飞书富文本消息（post 类型）。

        Args:
            report: 报告对象（含 markdown/title/reportType/reportId 等）
            reportContext: 报告上下文

        Returns:
            FormattedMessage: 格式化后的消息，content 为飞书 post JSON 字符串
        """
        title = report.get("title", "AI算力产业日报")
        reportType = report.get("reportType", "daily_brief")
        markdown = report.get("markdown", "")
        reportId = report.get("reportId", "")

        # 构建飞书富文本结构
        # zh_cn.title 为消息标题，content 为二维数组（每个子数组为一行）
        headerLines = [
            f"类型: {reportType}",
            f"时间: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
            "=" * 40,
            "",
        ]

        # 截断过长内容
        bodyText = markdown
        if len(bodyText) > MAX_POST_CONTENT_LENGTH:
            bodyText = bodyText[:MAX_POST_CONTENT_LENGTH] + "\n\n... (内容已截断，完整报告请访问 Dashboard)"

        # 将所有内容按行分割，构建飞书 post content 结构
        allLines = headerLines + bodyText.split("\n")
        postContent: list = []
        for line in allLines:
            # 飞书 post 每行是一个数组，包含若干个文本元素
            # 末尾加 \n 以保留换行
            postContent.append([{"tag": "text", "text": line + "\n"}])

        postBody = {
            "zh_cn": {
                "title": f"📊 {title}",
                "content": postContent,
            }
        }

        return FormattedMessage(
            channelType=self.channelType,
            content=json.dumps(postBody, ensure_ascii=False),
            metadata={
                "title": title,
                "reportType": reportType,
                "reportId": reportId,
                "msgType": "post",
            },
        )

    async def _sendImpl(
        self, message: FormattedMessage, recipient: Dict[str, Any]
    ) -> DeliveryResult:
        """发送消息到飞书。

        Args:
            message: 格式化后的消息（content 应为飞书 post JSON 字符串）
            recipient: 接收者信息（可包含 receiveId/appId/appSecret 覆盖默认配置）

        Returns:
            DeliveryResult: 推送结果
        """
        appId = recipient.get("appId", self._appId)
        appSecret = recipient.get("appSecret", self._appSecret)
        receiveId = recipient.get("receiveId", self._receiveId)
        msgType = recipient.get("msgType", message.metadata.get("msgType", "post"))

        if not appId or not appSecret:
            return DeliveryResult(
                success=False,
                channelType=self.channelType,
                errorMessage="飞书 appId/appSecret 未配置",
            )
        if not receiveId:
            return DeliveryResult(
                success=False,
                channelType=self.channelType,
                errorMessage="飞书 receiveId 未配置",
            )

        try:
            token = getTenantAccessToken(appId, appSecret)
        except Exception as e:
            return DeliveryResult(
                success=False,
                channelType=self.channelType,
                errorMessage=f"获取飞书 token 失败: {e}",
            )

        payload = {
            "receive_id": receiveId,
            "msg_type": msgType,
            "content": message.content,
        }
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }

        try:
            async with httpx.AsyncClient(timeout=FEISHU_TIMEOUT) as client:
                response = await client.post(
                    FEISHU_SEND_MSG_URL,
                    params={"receive_id_type": "open_id"},
                    json=payload,
                    headers=headers,
                )
                data = response.json()

                if data.get("code") != 0:
                    logger.error(
                        "feishu_send_failed",
                        code=data.get("code"),
                        msg=data.get("msg"),
                        title=message.metadata.get("title"),
                    )
                    return DeliveryResult(
                        success=False,
                        channelType=self.channelType,
                        errorMessage=f"飞书发送失败: {data.get('msg')} (code={data.get('code')})",
                        responsePayload=data,
                    )

                messageId = data.get("data", {}).get("message_id", "")
                logger.info(
                    "feishu_send_ok",
                    messageId=messageId,
                    title=message.metadata.get("title"),
                    reportId=message.metadata.get("reportId"),
                )
                return DeliveryResult(
                    success=True,
                    channelType=self.channelType,
                    recipientId=receiveId[:12] + "...",
                    messageId=messageId,
                    sentAt=datetime.now(timezone.utc).isoformat(),
                    responsePayload=data,
                )

        except httpx.TimeoutException:
            logger.error("feishu_timeout")
            return DeliveryResult(
                success=False,
                channelType=self.channelType,
                errorMessage="飞书请求超时",
            )
        except Exception as e:
            logger.error("feishu_error", error=str(e))
            return DeliveryResult(
                success=False,
                channelType=self.channelType,
                errorMessage=str(e),
            )


# =============================================================================
# 便捷函数
# =============================================================================
def sendFeishuMessage(
    content: str,
    *,
    receiveId: Optional[str] = None,
    msgType: str = "text",
    appId: Optional[str] = None,
    appSecret: Optional[str] = None,
) -> "FeishuResult":
    """发送飞书消息到指定用户（同步便捷函数）。

    Args:
        content: 消息内容
            - text 类型: 纯文本
            - post 类型: 富文本（JSON 字符串）
        receiveId: 接收者 open_id（默认从环境变量或 openclaw 配置读取）
        msgType: 消息类型（text/post/interactive）
        appId: 飞书应用 ID（默认从环境变量或 openclaw 配置读取）
        appSecret: 飞书应用密钥（默认从环境变量或 openclaw 配置读取）

    Returns:
        FeishuResult: 推送结果
    """
    from dataclasses import dataclass

    @dataclass
    class FeishuResult:
        """飞书推送结果（便捷函数用）。"""
        success: bool
        errorMessage: str = ""
        messageId: str = ""

    try:
        ocConfig = _loadOpenclawFeishuConfig()

        appId = appId or os.environ.get("FEISHU_APP_ID", "") or ocConfig.get("appId", "") or DEFAULT_APP_ID
        appSecret = (
            appSecret
            or os.environ.get("FEISHU_APP_SECRET", "")
            or ocConfig.get("appSecret", "")
            or DEFAULT_APP_SECRET
        )
        receiveId = (
            receiveId
            or os.environ.get("FEISHU_RECEIVE_ID", "")
            or ocConfig.get("receiveId", "")
            or DEFAULT_RECEIVE_ID
        )

        # 获取 token
        token = getTenantAccessToken(appId, appSecret)

        # 构建消息内容
        if msgType == "text":
            msgContent = json.dumps({"text": content}, ensure_ascii=False)
        elif msgType == "post":
            # content 已是 JSON 字符串
            msgContent = content
        else:
            msgContent = content

        # 发送消息
        resp = httpx.post(
            FEISHU_SEND_MSG_URL,
            params={"receive_id_type": "open_id"},
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
            json={
                "receive_id": receiveId,
                "msg_type": msgType,
                "content": msgContent,
            },
            timeout=30,
        )

        data = resp.json()

        if data.get("code") != 0:
            logger.error(
                "feishu_send_failed",
                code=data.get("code"),
                msg=data.get("msg"),
            )
            return FeishuResult(
                success=False,
                errorMessage=f"飞书发送失败: {data.get('msg')} (code={data.get('code')})",
            )

        messageId = data.get("data", {}).get("message_id", "")
        logger.info("feishu_send_ok", messageId=messageId, contentLen=len(content))
        return FeishuResult(success=True, messageId=messageId)

    except Exception as e:
        logger.error("feishu_send_error", error=str(e))
        return FeishuResult(success=False, errorMessage=str(e))


def sendFeishuPost(
    title: str,
    content: str,
    *,
    receiveId: Optional[str] = None,
) -> "FeishuResult":
    """发送飞书富文本消息（同步便捷函数）。

    Args:
        title: 消息标题
        content: 消息正文（纯文本，会自动按行分段）
        receiveId: 接收者 open_id

    Returns:
        FeishuResult: 推送结果
    """
    # 将内容按行分割为富文本格式
    lines = content.split("\n")
    postLines = []
    for line in lines:
        line = line.strip()
        if line:
            postLines.append([{"tag": "text", "text": line + "\n"}])

    postContent = {
        "zh_cn": {
            "title": title,
            "content": postLines,
        }
    }

    return sendFeishuMessage(
        json.dumps(postContent, ensure_ascii=False),
        receiveId=receiveId,
        msgType="post",
    )


async def sendFeishuReport(
    report: Dict[str, Any],
    *,
    receiveId: Optional[str] = None,
    appId: Optional[str] = None,
    appSecret: Optional[str] = None,
) -> DeliveryResult:
    """异步便捷函数：直接发送报告到飞书。

    Args:
        report: 报告对象（含 markdown/title/reportType 等）
        receiveId: 接收者 open_id
        appId: 飞书应用 ID
        appSecret: 飞书应用密钥

    Returns:
        DeliveryResult: 推送结果
    """
    credentials: Dict[str, Any] = {}
    if receiveId:
        credentials["receiveId"] = receiveId
    if appId:
        credentials["appId"] = appId
    if appSecret:
        credentials["appSecret"] = appSecret

    config = ChannelConfig(channelType="feishu", credentials=credentials)
    adapter = FeishuAdapter(config)
    return await adapter.deliver(report, {}, credentials)


# =============================================================================
# 测试
# =============================================================================
if __name__ == "__main__":
    # 测试发送
    result = sendFeishuMessage("测试消息：Loop Engineering 飞书推送适配器测试")
    if result.success:
        print(f"发送成功！messageId: {result.messageId}")
    else:
        print(f"发送失败: {result.errorMessage}")
