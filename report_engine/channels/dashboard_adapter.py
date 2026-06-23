"""
Layer 4 报告引擎 — Dashboard 渠道适配器。

职责：
  - 将报告格式化为前端可渲染的 JSON（含 Markdown + 结构化数据 + 图表数据）
  - 通过 Dashboard API 写入数据库（或返回 JSON 供前端拉取）

JSON 结构：
    {
        "reportId": "rpt_...",
        "reportType": "daily",
        "title": "...",
        "generatedAt": "...",
        "markdown": "...",
        "overallScore": 85.5,
        "overallConfidence": 0.82,
        "charts": {
            "supplyDemand": {...},
            "companyImpact": {...},
            "techShifts": {...}
        },
        "tables": [...],
        "predictions": [...],
        "companies": [...],
        "topics": [...]
    }
"""

from typing import Any, Dict, List

import structlog

from report_engine.channels.channel_base import (
    ChannelAdapter,
    DeliveryResult,
    FormattedMessage,
)

logger = structlog.get_logger(__name__)


class DashboardAdapter(ChannelAdapter):
    """Web Dashboard 渠道适配器。"""

    @property
    def channelType(self) -> str:
        """返回渠道类型标识。"""
        return "dashboard"

    async def _formatImpl(
        self, report: Dict[str, Any], reportContext: Dict[str, Any]
    ) -> FormattedMessage:
        """
        格式化报告为 Dashboard 可渲染的 JSON。

        Args:
            report: 报告对象
            reportContext: 报告上下文

        Returns:
            FormattedMessage: content 为 Dashboard JSON 字典
        """
        reportId = report.get("reportId", "")
        reportType = report.get("reportType", "")
        title = report.get("title", "")
        markdown = report.get("markdown", "")

        # 1. 提取图表数据
        charts = self._generateChartData(reportContext)

        # 2. 提取表格数据
        tables = self._extractTables(markdown)

        # 3. 组装 Dashboard JSON
        dashboardPayload = {
            "reportId": reportId,
            "reportType": reportType,
            "title": title,
            "generatedAt": report.get("generatedAt", ""),
            "markdown": markdown,
            "overallScore": report.get("overallScore", 0),
            "overallConfidence": report.get("overallConfidence", 0),
            "charts": charts,
            "tables": tables,
            "predictions": reportContext.get("predictions", []),
            "companies": reportContext.get("companies", []),
            "topics": reportContext.get("topics", []),
            "regions": reportContext.get("regions", []),
            "triggerEvent": reportContext.get("triggerEvent", {}),
        }

        logger.info(
            "dashboard_format_ok",
            reportId=reportId,
            chartsCount=len(charts),
            tablesCount=len(tables),
        )

        return FormattedMessage(
            channelType=self.channelType,
            content=dashboardPayload,
            segments=[dashboardPayload],
            metadata={
                "reportId": reportId,
                "format": "dashboard_json",
                "chartsCount": len(charts),
                "tablesCount": len(tables),
            },
        )

    async def _sendImpl(
        self, message: FormattedMessage, recipient: Dict[str, Any]
    ) -> DeliveryResult:
        """
        将 Dashboard JSON 写入数据库或推送到 Dashboard API。

        Args:
            message: 格式化后的消息
            recipient: 接收者信息（apiUrl 或 dbPath）

        Returns:
            DeliveryResult: 推送结果
        """
        apiUrl = recipient.get("apiUrl") or recipient.get("url")

        # 模式 1：通过 API 推送
        if apiUrl:
            try:
                import aiohttp

                async with aiohttp.ClientSession() as session:
                    async with session.post(
                        apiUrl,
                        json=message.content,
                        timeout=aiohttp.ClientTimeout(total=15),
                    ) as resp:
                        if 200 <= resp.status < 300:
                            responseBody = await resp.json()
                            logger.info(
                                "dashboard_send_api_ok",
                                apiUrl=apiUrl,
                                status=resp.status,
                            )
                            return DeliveryResult(
                                success=True,
                                channelType=self.channelType,
                                recipientId=apiUrl,
                                messageId=str(responseBody.get("id", "")),
                                responsePayload=responseBody,
                            )

                        errorBody = await resp.text()
                        return DeliveryResult(
                            success=False,
                            channelType=self.channelType,
                            recipientId=apiUrl,
                            errorMessage=f"HTTP {resp.status}: {errorBody}",
                        )
            except Exception as e:
                return DeliveryResult(
                    success=False,
                    channelType=self.channelType,
                    recipientId=apiUrl or "dashboard",
                    errorMessage=str(e),
                )

        # 模式 2：直接写入 SQLite（默认行为）
        dbPath = recipient.get("dbPath")
        try:
            from report_engine.archive import archiveReport
            from report_engine.llm_renderer import RenderResult

            # 构造 RenderResult 用于归档
            renderResult = RenderResult(
                markdown=message.content.get("markdown", ""),
                reportType=message.content.get("reportType", ""),
                templateId="dashboard",
                templateVersion="1.0",
                generatedAt=message.content.get("generatedAt", ""),
                mockMode=False,
                sectionsGenerated=[],
            )

            result = archiveReport(
                renderResult=renderResult,
                reportContext={"deltas": {}, "predictions": message.content.get("predictions", [])},
                reportId=message.content.get("reportId", ""),
                dbPath=dbPath,
                generatedBy="dashboard_adapter",
            )

            if result.success:
                logger.info(
                    "dashboard_send_db_ok",
                    reportId=message.content.get("reportId"),
                )
                return DeliveryResult(
                    success=True,
                    channelType=self.channelType,
                    recipientId="dashboard_db",
                    messageId=message.content.get("reportId", ""),
                    responsePayload={"archived": True, "predictionsArchived": result.predictionsArchived},
                )

            return DeliveryResult(
                success=False,
                channelType=self.channelType,
                recipientId="dashboard_db",
                errorMessage=result.error,
            )
        except Exception as e:
            return DeliveryResult(
                success=False,
                channelType=self.channelType,
                recipientId="dashboard_db",
                errorMessage=str(e),
            )

    # =========================================================================
    # 内部辅助方法
    # =========================================================================
    def _generateChartData(self, reportContext: Dict[str, Any]) -> Dict[str, Any]:
        """
        从 reportContext 生成图表数据。

        Args:
            reportContext: 报告上下文

        Returns:
            Dict: 图表数据字典
        """
        charts: Dict[str, Any] = {}
        deltas = reportContext.get("deltas", {})

        # 1. 供需图表
        supplyDemandDelta = deltas.get("supply_demand_delta", {})
        if supplyDemandDelta:
            charts["supplyDemand"] = {
                "type": "bar",
                "title": "供需约束",
                "data": self._extractSupplyDemandChartData(supplyDemandDelta),
            }

        # 2. 公司影响图表
        companyImpactDelta = deltas.get("company_impact_delta", {})
        if companyImpactDelta:
            charts["companyImpact"] = {
                "type": "scatter",
                "title": "公司影响分布",
                "data": self._extractCompanyImpactChartData(companyImpactDelta),
            }

        # 3. 技术变迁图表
        techRoadmapDelta = deltas.get("tech_roadmap_delta", {})
        if techRoadmapDelta:
            charts["techShifts"] = {
                "type": "timeline",
                "title": "技术路线演进",
                "data": self._extractTechShiftsChartData(techRoadmapDelta),
            }

        # 4. 影响传导图表
        impactPropagationDelta = deltas.get("impact_propagation_delta", {})
        if impactPropagationDelta:
            charts["propagation"] = {
                "type": "network",
                "title": "影响传导路径",
                "data": self._extractPropagationChartData(impactPropagationDelta),
            }

        return charts

    def _extractSupplyDemandChartData(self, delta: Dict[str, Any]) -> List[Dict[str, Any]]:
        """提取供需图表数据。"""
        data: List[Dict[str, Any]] = []
        constraints = delta.get("keyConstraints", [])
        for c in constraints:
            # constraint 可能是 float（约束程度）或 str（约束描述），统一转为字符串
            constraintValue = c.get("constraint", "")
            label = str(constraintValue)[:50] if constraintValue != "" else ""
            data.append({
                "label": label,
                "node": c.get("node", ""),
                "severity": c.get("severity", c.get("direction", "medium")),
                "region": c.get("region", ""),
            })
        return data

    def _extractCompanyImpactChartData(self, delta: Dict[str, Any]) -> List[Dict[str, Any]]:
        """提取公司影响图表数据。"""
        data: List[Dict[str, Any]] = []
        for company in delta.get("globalCompanies", []):
            data.append({
                "ticker": company.get("ticker", ""),
                "name": company.get("name", ""),
                "impactScore": company.get("impactScore", 0),
                "direction": company.get("direction", "neutral"),
                "confidence": company.get("confidence", 0),
            })
        for company in delta.get("chinaCompanies", []):
            data.append({
                "ticker": company.get("ticker", ""),
                "name": company.get("name", ""),
                "impactScore": company.get("impactScore", 0),
                "direction": company.get("direction", "neutral"),
                "confidence": company.get("confidence", 0),
                "region": "CN",
            })
        return data

    def _extractTechShiftsChartData(self, delta: Dict[str, Any]) -> List[Dict[str, Any]]:
        """提取技术变迁图表数据。"""
        data: List[Dict[str, Any]] = []
        for shift in delta.get("techShifts", []):
            data.append({
                "technology": shift.get("technology", ""),
                "direction": shift.get("direction", ""),
                "timing": shift.get("timing", ""),
                "confidence": shift.get("confidence", 0),
            })
        return data

    def _extractPropagationChartData(self, delta: Dict[str, Any]) -> List[Dict[str, Any]]:
        """提取影响传导图表数据。"""
        data: List[Dict[str, Any]] = []
        for path in delta.get("propagationPaths", []):
            data.append({
                "from": path.get("from", ""),
                "to": path.get("to", ""),
                "through": path.get("through", ""),
                "timing": path.get("timing", ""),
                "magnitude": path.get("magnitude", "medium"),
            })
        return data

    def _extractTables(self, markdown: str) -> List[Dict[str, Any]]:
        """
        从 Markdown 提取表格数据。

        Args:
            markdown: 原始 Markdown

        Returns:
            List[Dict]: 表格列表（每个含 caption/headers/rows）
        """
        tables: List[Dict[str, Any]] = []
        lines = markdown.split("\n")
        currentRows: List[List[str]] = []
        currentCaption = ""

        for line in lines:
            stripped = line.strip()
            if stripped.startswith("|") and stripped.endswith("|"):
                # 跳过分隔行
                if stripped.replace("|", "").replace("-", "").replace(":", "").strip() == "":
                    continue
                cells = [c.strip() for c in stripped.strip("|").split("|")]
                currentRows.append(cells)
            else:
                if currentRows:
                    tables.append({
                        "caption": currentCaption,
                        "headers": currentRows[0] if currentRows else [],
                        "rows": currentRows[1:] if len(currentRows) > 1 else [],
                    })
                    currentRows = []
                    currentCaption = ""
                # 标题作为表格 caption
                if stripped.startswith("## ") or stripped.startswith("### "):
                    currentCaption = stripped.lstrip("# ").strip()

        if currentRows:
            tables.append({
                "caption": currentCaption,
                "headers": currentRows[0] if currentRows else [],
                "rows": currentRows[1:] if len(currentRows) > 1 else [],
            })

        return tables
