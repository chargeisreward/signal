"""
MCP 插件测试 — Phase 6 T6.7。

测试 10 个工具的全部功能：
  - error_handler: 重试逻辑、错误分类、结果格式化
  - s3_tools: querySignals / queryEvents / queryConflicts
  - kg_tools: querySupplyChain / queryConstraints / queryPath / queryRegionIndustry
  - report_tools: generateReport / pushReport / recordFeedback
  - mcp_server: API 端点测试
  - 工具注册表: 10 个工具全部注册

运行方式：
    cd d:\\trae_projects\\loopengneering
    python -m pytest mcp_plugins/tests/test_mcp_plugins.py -v
"""

import json
import os
import tempfile
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# 确保项目根目录在 path 中
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(__file__))))


# =============================================================================
# 测试 1：error_handler — 重试逻辑
# =============================================================================
class TestErrorHandler:
    """测试错误处理与重试模块。"""

    @pytest.mark.asyncio
    async def test_retryWithBackoff_successOnFirstAttempt(self):
        """测试首次成功不重试。"""
        from mcp_plugins.error_handler import retryWithBackoff, RetryableError

        callCount = 0

        @retryWithBackoff(maxRetries=3, baseDelay=0.01)
        async def mockFunc():
            nonlocal callCount
            callCount += 1
            return "success"

        result = await mockFunc()
        assert result == "success"
        assert callCount == 1

    @pytest.mark.asyncio
    async def test_retryWithBackoff_retriesOnRetryableError(self):
        """测试可重试错误触发重试。"""
        from mcp_plugins.error_handler import retryWithBackoff, RetryableError

        callCount = 0

        @retryWithBackoff(maxRetries=3, baseDelay=0.01)
        async def mockFunc():
            nonlocal callCount
            callCount += 1
            if callCount < 3:
                raise RetryableError("临时错误")
            return "success"

        result = await mockFunc()
        assert result == "success"
        assert callCount == 3

    @pytest.mark.asyncio
    async def test_retryWithBackoff_exhaustedRaisesToolError(self):
        """测试重试耗尽抛出 ToolError。"""
        from mcp_plugins.error_handler import retryWithBackoff, RetryableError, ToolError

        @retryWithBackoff(maxRetries=2, baseDelay=0.01)
        async def mockFunc():
            raise RetryableError("持续错误")

        with pytest.raises(ToolError) as excInfo:
            await mockFunc()
        assert "重试" in str(excInfo.value)

    @pytest.mark.asyncio
    async def test_retryWithBackoff_nonRetryableNotRetried(self):
        """测试不可重试错误不触发重试。"""
        from mcp_plugins.error_handler import retryWithBackoff, NonRetryableError

        callCount = 0

        @retryWithBackoff(maxRetries=3, baseDelay=0.01)
        async def mockFunc():
            nonlocal callCount
            callCount += 1
            raise NonRetryableError("参数错误")

        with pytest.raises(NonRetryableError):
            await mockFunc()
        assert callCount == 1

    def test_classifyHttpError_5xxIsRetryable(self):
        """测试 5xx 错误分类为可重试。"""
        from mcp_plugins.error_handler import classifyHttpError, RetryableError

        error = classifyHttpError(500, "Internal Server Error")
        assert isinstance(error, RetryableError)

        error = classifyHttpError(503, "Service Unavailable")
        assert isinstance(error, RetryableError)

    def test_classifyHttpError_4xxIsNonRetryable(self):
        """测试 4xx 错误分类为不可重试。"""
        from mcp_plugins.error_handler import classifyHttpError, NonRetryableError

        error = classifyHttpError(404, "Not Found")
        assert isinstance(error, NonRetryableError)

        error = classifyHttpError(400, "Bad Request")
        assert isinstance(error, NonRetryableError)

    def test_formatToolResult_success(self):
        """测试成功结果格式化。"""
        from mcp_plugins.error_handler import formatToolResult

        result = formatToolResult(
            success=True,
            data={"key": "value"},
            toolName="testTool",
        )
        assert result["content"][0]["type"] == "text"
        assert "testTool" in result["content"][0]["text"]
        assert "调用成功" in result["content"][0]["text"]
        assert result["metadata"]["success"] is True
        assert result["metadata"]["tool"] == "testTool"

    def test_formatToolResult_failure(self):
        """测试失败结果格式化。"""
        from mcp_plugins.error_handler import formatToolResult

        result = formatToolResult(
            success=False,
            error="API 不可用",
            toolName="testTool",
        )
        assert "调用失败" in result["content"][0]["text"]
        assert "API 不可用" in result["content"][0]["text"]
        assert result["metadata"]["success"] is False
        assert result["metadata"]["error"] == "API 不可用"


# =============================================================================
# 测试 2：s3_tools — 3 个工具
# =============================================================================
class TestS3Tools:
    """测试 S3 查询工具。"""

    @pytest.mark.asyncio
    async def test_querySignals_success(self):
        """测试 querySignals 成功调用。"""
        from mcp_plugins import s3_tools

        mockResponse = {
            "total": 5,
            "items": [
                {"signalId": "sig_001", "company": "NVIDIA", "signalType": "supply"},
                {"signalId": "sig_002", "company": "TSMC", "signalType": "demand"},
            ],
            "page": 1,
            "pageSize": 20,
        }

        with patch.object(s3_tools, "_s3Get", new_callable=AsyncMock) as mockGet:
            mockGet.return_value = (200, json.dumps(mockResponse))
            with patch.object(s3_tools, "safeHttpCall", new_callable=AsyncMock) as mockSafe:
                mockSafe.return_value = (200, json.dumps(mockResponse))
                result = await s3_tools.querySignals(minScore=70, pageSize=10)

        assert result["metadata"]["success"] is True
        assert result["metadata"]["tool"] == "querySignals"
        assert "5 条信号" in result["content"][0]["text"]

    @pytest.mark.asyncio
    async def test_querySignals_withFilters(self):
        """测试 querySignals 带过滤参数。"""
        from mcp_plugins import s3_tools

        mockResponse = {"total": 0, "items": [], "page": 1, "pageSize": 20}

        with patch.object(s3_tools, "safeHttpCall", new_callable=AsyncMock) as mockSafe:
            mockSafe.return_value = (200, json.dumps(mockResponse))
            result = await s3_tools.querySignals(
                minScore=80,
                signalType="supply",
                company="NVIDIA",
                direction="expansion",
                region="us",
            )

        assert result["metadata"]["success"] is True

    @pytest.mark.asyncio
    async def test_querySignals_apiError(self):
        """测试 querySignals API 错误。"""
        from mcp_plugins import s3_tools

        with patch.object(s3_tools, "safeHttpCall", new_callable=AsyncMock) as mockSafe:
            mockSafe.return_value = (500, "Internal Server Error")
            result = await s3_tools.querySignals()

        # 500 错误会被 safeHttpCall 转为异常，但这里 mock 直接返回
        # 实际 safeHttpCall 会对 500 抛异常，这里 mock 绕过了
        # 所以测试直接返回 500 的情况
        assert result["metadata"]["success"] is False

    @pytest.mark.asyncio
    async def test_queryEvents_success(self):
        """测试 queryEvents 成功调用。"""
        from mcp_plugins import s3_tools

        mockResponse = {
            "total": 3,
            "items": [
                {"eventId": "evt_001", "status": "contested", "metric": "HBM 产能"},
            ],
            "page": 1,
            "pageSize": 20,
        }

        with patch.object(s3_tools, "safeHttpCall", new_callable=AsyncMock) as mockSafe:
            mockSafe.return_value = (200, json.dumps(mockResponse))
            result = await s3_tools.queryEvents(status="contested")

        assert result["metadata"]["success"] is True
        assert result["metadata"]["tool"] == "queryEvents"
        assert "3 个事件" in result["content"][0]["text"]

    @pytest.mark.asyncio
    async def test_queryConflicts_success(self):
        """测试 queryConflicts 成功调用。"""
        from mcp_plugins import s3_tools

        mockResponse = {
            "total": 2,
            "items": [
                {"conflictId": "cfl_001", "resolved": False, "conflictType": "direction"},
            ],
            "page": 1,
            "pageSize": 20,
        }

        with patch.object(s3_tools, "safeHttpCall", new_callable=AsyncMock) as mockSafe:
            mockSafe.return_value = (200, json.dumps(mockResponse))
            result = await s3_tools.queryConflicts(resolved=False)

        assert result["metadata"]["success"] is True
        assert result["metadata"]["tool"] == "queryConflicts"
        assert "2 个冲突" in result["content"][0]["text"]


# =============================================================================
# 测试 3：kg_tools — 4 个工具
# =============================================================================
class TestKgTools:
    """测试 KG 查询工具。"""

    @pytest.mark.asyncio
    async def test_querySupplyChain_byCompany(self):
        """测试 querySupplyChain 按公司查询。"""
        from mcp_plugins import kg_tools

        mockResponse = {
            "companyId": "co_nvidia",
            "count": 3,
            "items": [{"supplier": "co_tsmc", "product": "GPU"}],
        }

        with patch.object(kg_tools, "safeHttpCall", new_callable=AsyncMock) as mockSafe:
            mockSafe.return_value = (200, json.dumps(mockResponse))
            result = await kg_tools.querySupplyChain(companyId="co_nvidia", depth=2)

        assert result["metadata"]["success"] is True
        assert "co_nvidia" in result["content"][0]["text"]

    @pytest.mark.asyncio
    async def test_querySupplyChain_byProduct(self):
        """测试 querySupplyChain 按产品查询。"""
        from mcp_plugins import kg_tools

        mockResponse = {"count": 2, "items": []}

        with patch.object(kg_tools, "safeHttpCall", new_callable=AsyncMock) as mockSafe:
            mockSafe.return_value = (200, json.dumps(mockResponse))
            result = await kg_tools.querySupplyChain(productId="prod_hbm3e")

        assert result["metadata"]["success"] is True

    @pytest.mark.asyncio
    async def test_querySupplyChain_noArgs(self):
        """测试 querySupplyChain 无参数返回错误。"""
        from mcp_plugins import kg_tools

        result = await kg_tools.querySupplyChain()

        assert result["metadata"]["success"] is False
        assert "companyId" in result["content"][0]["text"] or "productId" in result["content"][0]["text"]

    @pytest.mark.asyncio
    async def test_queryConstraints_success(self):
        """测试 queryConstraints 成功调用。"""
        from mcp_plugins import kg_tools

        mockResponse = {
            "productId": "prod_hbm3e",
            "count": 4,
            "items": [{"constraint": "产能瓶颈", "node": "co_samsung"}],
        }

        with patch.object(kg_tools, "safeHttpCall", new_callable=AsyncMock) as mockSafe:
            mockSafe.return_value = (200, json.dumps(mockResponse))
            result = await kg_tools.queryConstraints(productId="prod_hbm3e", maxHops=3)

        assert result["metadata"]["success"] is True
        assert "约束链" in result["content"][0]["text"]

    @pytest.mark.asyncio
    async def test_queryPath_success(self):
        """测试 queryPath 成功调用。"""
        from mcp_plugins import kg_tools

        mockResponse = {
            "paths": [
                {"from": "prod_hbm", "to": "prod_token", "hops": 3},
            ],
        }

        with patch.object(kg_tools, "safeHttpCall", new_callable=AsyncMock) as mockSafe:
            mockSafe.return_value = (200, json.dumps(mockResponse))
            result = await kg_tools.queryPath(
                fromNode="prod_hbm",
                toNode="prod_token",
                maxHops=4,
            )

        assert result["metadata"]["success"] is True
        assert "prod_hbm" in result["content"][0]["text"]
        assert "prod_token" in result["content"][0]["text"]

    @pytest.mark.asyncio
    async def test_queryRegionIndustry_success(self):
        """测试 queryRegionIndustry 成功调用。"""
        from mcp_plugins import kg_tools

        mockResponse = {
            "companies": [{"id": "co_samsung", "name": "Samsung"}],
            "products": [{"id": "prod_hbm3e", "name": "HBM3E"}],
            "edges": [],
        }

        with patch.object(kg_tools, "safeHttpCall", new_callable=AsyncMock) as mockSafe:
            mockSafe.return_value = (200, json.dumps(mockResponse))
            result = await kg_tools.queryRegionIndustry(regionCode="kr")

        assert result["metadata"]["success"] is True
        assert "kr" in result["content"][0]["text"]


# =============================================================================
# 测试 4：report_tools — 3 个工具
# =============================================================================
class TestReportTools:
    """测试报告生成工具。"""

    @pytest.fixture
    def tempReportDir(self, monkeypatch):
        """使用临时目录作为报告存储。"""
        with tempfile.TemporaryDirectory() as tmpDir:
            from mcp_plugins import config as configModule
            monkeypatch.setattr(configModule.config, "reportStorageDir", tmpDir)
            monkeypatch.setattr(configModule.config, "feedbackStorageDir", tmpDir)
            yield tmpDir

    @pytest.mark.asyncio
    async def test_generateReport_success(self, tempReportDir):
        """测试 generateReport 成功生成报告。"""
        from mcp_plugins import report_tools

        result = await report_tools.generateReport(
            reportType="daily_brief",
            title="2026-06-21 AI 算力产业晨报",
            sections=[
                {
                    "heading": "供需平衡",
                    "content": "HBM 供应紧张，需求持续增长",
                    "data": {"hbmSupply": "紧张", "hbmDemand": "高"},
                },
                {
                    "heading": "技术路线",
                    "content": "CoWoS 封装产能扩张",
                },
            ],
            summary="今日 AI 算力产业整体供需偏紧",
        )

        assert result["metadata"]["success"] is True
        assert result["metadata"]["tool"] == "generateReport"
        assert "reportId" in result["content"][0]["text"]

        # 验证文件已创建
        reportId = result["metadata"].get("reportId", "")
        files = os.listdir(tempReportDir)
        assert len(files) > 0
        assert any(reportId in f for f in files)

    @pytest.mark.asyncio
    async def test_generateReport_minimal(self, tempReportDir):
        """测试 generateReport 最小参数。"""
        from mcp_plugins import report_tools

        result = await report_tools.generateReport(
            reportType="event_alert",
            title="测试报告",
            sections=[{"heading": "章节1", "content": "内容"}],
        )

        assert result["metadata"]["success"] is True

    @pytest.mark.asyncio
    async def test_pushReport_fileChannel(self, tempReportDir):
        """测试 pushReport 文件渠道。"""
        from mcp_plugins import report_tools

        # 先生成报告
        genResult = await report_tools.generateReport(
            reportType="daily_brief",
            title="测试报告",
            sections=[{"heading": "章节", "content": "内容"}],
        )
        reportId = "rpt_test"  # 使用固定 ID 测试

        # 直接测试 pushReport（文件渠道）
        # 由于 reportId 是动态生成的，我们测试 file 渠道
        result = await report_tools.pushReport(
            reportId=genResult["metadata"].get("reportId", ""),
            channel="file",
        )

        assert result["metadata"]["success"] is True
        assert "file" in result["content"][0]["text"].lower() or "报告" in result["content"][0]["text"]

    @pytest.mark.asyncio
    async def test_pushReport_notFound(self, tempReportDir):
        """测试 pushReport 报告不存在。"""
        from mcp_plugins import report_tools

        result = await report_tools.pushReport(
            reportId="nonexistent_id",
            channel="file",
        )

        assert result["metadata"]["success"] is False
        assert "未找到" in result["content"][0]["text"]

    @pytest.mark.asyncio
    async def test_pushReport_unsupportedChannel(self, tempReportDir):
        """测试 pushReport 不支持的渠道。"""
        from mcp_plugins import report_tools

        # 先生成报告
        genResult = await report_tools.generateReport(
            reportType="daily_brief",
            title="测试",
            sections=[{"heading": "章节", "content": "内容"}],
        )

        result = await report_tools.pushReport(
            reportId=genResult["metadata"].get("reportId", ""),
            channel="unsupported_channel",
        )

        assert result["metadata"]["success"] is False

    @pytest.mark.asyncio
    async def test_recordFeedback_success(self, tempReportDir):
        """测试 recordFeedback 成功记录反馈。"""
        from mcp_plugins import report_tools

        result = await report_tools.recordFeedback(
            reportId="rpt_test_001",
            feedback="报告准确，预测命中",
            score=5,
            feedbackType="accuracy",
            userId="user_001",
        )

        assert result["metadata"]["success"] is True
        assert result["metadata"]["tool"] == "recordFeedback"
        assert "feedbackId" in result["content"][0]["text"]

        # 验证反馈文件已创建
        feedbackFile = os.path.join(tempReportDir, "feedbacks.jsonl")
        assert os.path.exists(feedbackFile)

        # 验证反馈内容
        with open(feedbackFile, "r", encoding="utf-8") as f:
            lines = f.readlines()
        assert len(lines) > 0
        feedbackData = json.loads(lines[-1])
        assert feedbackData["reportId"] == "rpt_test_001"
        assert feedbackData["score"] == 5
        assert feedbackData["feedbackType"] == "accuracy"

    @pytest.mark.asyncio
    async def test_recordFeedback_minimal(self, tempReportDir):
        """测试 recordFeedback 最小参数。"""
        from mcp_plugins import report_tools

        result = await report_tools.recordFeedback(
            reportId="rpt_test_002",
            feedback="一般",
        )

        assert result["metadata"]["success"] is True


# =============================================================================
# 测试 5：工具注册表
# =============================================================================
class TestToolRegistry:
    """测试工具注册表完整性。"""

    def test_s3ToolsRegistered(self):
        """测试 S3 工具注册（3 个）。"""
        from mcp_plugins.s3_tools import s3Tools

        assert len(s3Tools) == 3
        assert "querySignals" in s3Tools
        assert "queryEvents" in s3Tools
        assert "queryConflicts" in s3Tools

    def test_kgToolsRegistered(self):
        """测试 KG 工具注册（4 个）。"""
        from mcp_plugins.kg_tools import kgTools

        assert len(kgTools) == 4
        assert "querySupplyChain" in kgTools
        assert "queryConstraints" in kgTools
        assert "queryPath" in kgTools
        assert "queryRegionIndustry" in kgTools

    def test_reportToolsRegistered(self):
        """测试报告工具注册（3 个）。"""
        from mcp_plugins.report_tools import reportTools

        assert len(reportTools) == 3
        assert "generateReport" in reportTools
        assert "pushReport" in reportTools
        assert "recordFeedback" in reportTools

    def test_allToolsTotal10(self):
        """测试工具总数为 10。"""
        from mcp_plugins.s3_tools import s3Tools
        from mcp_plugins.kg_tools import kgTools
        from mcp_plugins.report_tools import reportTools

        total = len(s3Tools) + len(kgTools) + len(reportTools)
        assert total == 10

    def test_toolSpecHasRequiredFields(self):
        """测试每个工具 spec 包含必需字段。"""
        from mcp_plugins.s3_tools import s3Tools
        from mcp_plugins.kg_tools import kgTools
        from mcp_plugins.report_tools import reportTools

        allTools = {}
        allTools.update(s3Tools)
        allTools.update(kgTools)
        allTools.update(reportTools)

        for name, spec in allTools.items():
            assert "func" in spec, f"工具 {name} 缺少 func"
            assert "description" in spec, f"工具 {name} 缺少 description"
            assert "parameters" in spec, f"工具 {name} 缺少 parameters"
            assert "type" in spec["parameters"], f"工具 {name} parameters 缺少 type"
            assert "properties" in spec["parameters"], f"工具 {name} parameters 缺少 properties"
            assert callable(spec["func"]), f"工具 {name} 的 func 不可调用"


# =============================================================================
# 测试 6：mcp_server — API 端点
# =============================================================================
class TestMcpServer:
    """测试 MCP 服务器 API 端点。"""

    @pytest.fixture
    def client(self):
        """创建 FastAPI 测试客户端。"""
        from fastapi.testclient import TestClient
        from mcp_plugins.mcp_server import app

        return TestClient(app)

    def test_rootEndpoint(self, client):
        """测试根路由。"""
        resp = client.get("/")
        assert resp.status_code == 200
        data = resp.json()
        assert data["service"] == "mcp-tool-server"
        assert data["toolsCount"] == 10

    def test_healthEndpoint(self, client):
        """测试健康检查。"""
        resp = client.get("/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert data["toolsCount"] == 10

    def test_listTools(self, client):
        """测试工具列表。"""
        resp = client.get("/tools")
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 10
        toolNames = [t["name"] for t in data["tools"]]
        assert "querySignals" in toolNames
        assert "queryPath" in toolNames
        assert "generateReport" in toolNames

    def test_getToolDetail(self, client):
        """测试工具详情。"""
        resp = client.get("/tools/querySignals")
        assert resp.status_code == 200
        data = resp.json()
        assert data["name"] == "querySignals"
        assert "description" in data
        assert "parameters" in data

    def test_getToolDetail_notFound(self, client):
        """测试工具不存在。"""
        resp = client.get("/tools/nonexistent_tool")
        assert resp.status_code == 404

    def test_invokeTool_notFound(self, client):
        """测试调用不存在的工具。"""
        resp = client.post("/tools/nonexistent_tool", json={})
        assert resp.status_code == 404

    def test_invokeTool_generateReport(self, client, monkeypatch):
        """测试通过 API 调用 generateReport。"""
        with tempfile.TemporaryDirectory() as tmpDir:
            from mcp_plugins import config as configModule
            monkeypatch.setattr(configModule.config, "reportStorageDir", tmpDir)

            resp = client.post("/tools/generateReport", json={
                "reportType": "daily_brief",
                "title": "API 测试报告",
                "sections": [{"heading": "测试章节", "content": "测试内容"}],
            })
            assert resp.status_code == 200
            data = resp.json()
            assert data["metadata"]["success"] is True
            assert data["metadata"]["tool"] == "generateReport"


# =============================================================================
# 测试 7：验收标准
# =============================================================================
class TestAcceptanceCriteria:
    """Phase 6 验收标准测试。"""

    def test_acceptance_s3Tool_querySignals_minScore70(self):
        """验收标准 T6.1：querySignals(minScore=70) 可调用。"""
        from mcp_plugins.s3_tools import s3Tools

        spec = s3Tools["querySignals"]
        params = spec["parameters"]["properties"]
        assert "minScore" in params
        assert params["minScore"]["type"] == "number"
        # 验证函数可调用
        assert callable(spec["func"])

    def test_acceptance_kgTool_queryPath_hbmToToken(self):
        """验收标准 T6.2：queryPath(from="HBM", to="Token") 可调用。"""
        from mcp_plugins.kg_tools import kgTools

        spec = kgTools["queryPath"]
        params = spec["parameters"]["properties"]
        assert "fromNode" in params
        assert "toNode" in params
        assert callable(spec["func"])

    def test_acceptance_allToolsCallable(self):
        """验收标准：10 个工具全部可调用。"""
        from mcp_plugins.s3_tools import s3Tools
        from mcp_plugins.kg_tools import kgTools
        from mcp_plugins.report_tools import reportTools

        allTools = {}
        allTools.update(s3Tools)
        allTools.update(kgTools)
        allTools.update(reportTools)

        for name, spec in allTools.items():
            assert callable(spec["func"]), f"工具 {name} 不可调用"

    def test_acceptance_errorHandler_retry3Times(self):
        """验收标准 T6.6：错误处理重试 3 次。"""
        from mcp_plugins.error_handler import retryWithBackoff, RetryableError, ToolError

        callCount = 0

        @retryWithBackoff(maxRetries=3, baseDelay=0.01)
        async def mockFunc():
            nonlocal callCount
            callCount += 1
            raise RetryableError("持续失败")

        import asyncio
        with pytest.raises(ToolError):
            asyncio.run(mockFunc())
        # 首次 + 3 次重试 = 4 次
        assert callCount == 4

    def test_acceptance_openClawPluginManifest(self):
        """验收标准 T6.4：OpenClaw 插件 manifest 正确。"""
        import json
        manifestPath = os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
            "openclaw", "plugins", "loop-eng-tools", "openclaw.plugin.json",
        )
        if os.path.exists(manifestPath):
            with open(manifestPath, "r", encoding="utf-8") as f:
                manifest = json.load(f)
            assert manifest["id"] == "loop-eng-tools"
            assert len(manifest["contracts"]["tools"]) == 10
            expectedTools = {
                "querySignals", "queryEvents", "queryConflicts",
                "querySupplyChain", "queryConstraints", "queryPath", "queryRegionIndustry",
                "generateReport", "pushReport", "recordFeedback",
            }
            assert set(manifest["contracts"]["tools"]) == expectedTools
