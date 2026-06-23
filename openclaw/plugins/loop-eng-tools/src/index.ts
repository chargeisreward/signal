/**
 * Loop Engineering 产业版 — OpenClaw 工具插件入口。
 *
 * 注册 10 个产业分析工具，通过 HTTP 调用 MCP 工具服务器（Python FastAPI）。
 *
 * 工具列表：
 *   S3 工具（3 个）：querySignals / queryEvents / queryConflicts
 *   KG 工具（4 个）：querySupplyChain / queryConstraints / queryPath / queryRegionIndustry
 *   报告工具（3 个）：generateReport / pushReport / recordFeedback
 *
 * 架构：
 *   OpenClaw Agent → 本插件（TypeScript）→ HTTP → MCP 服务器（Python, 端口 8002）
 */

import { Type } from "typebox";
import { defineToolPlugin } from "openclaw/plugin-sdk/tool-plugin";

// =============================================================================
// HTTP 调用封装
// =============================================================================

/**
 * 调用 MCP 工具服务器。
 *
 * @param serverUrl - MCP 服务器地址（如 http://localhost:8002）
 * @param toolName - 工具名称
 * @param params - 工具参数
 * @returns 工具执行结果（OpenClaw 兼容格式）
 */
async function callMcpTool(
  serverUrl: string,
  toolName: string,
  params: Record<string, unknown>,
): Promise<{ content: Array<{ type: string; text: string }> }> {
  const url = `${serverUrl}/tools/${toolName}`;
  try {
    const resp = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(params),
    });

    if (!resp.ok) {
      const errorText = await resp.text();
      return {
        content: [
          {
            type: "text",
            text: `[${toolName}] MCP 服务器返回 HTTP ${resp.status}: ${errorText.slice(0, 200)}`,
          },
        ],
      };
    }

    const data = await resp.json();
    return data;
  } catch (error) {
    const errorMsg = error instanceof Error ? error.message : String(error);
    return {
      content: [
        {
          type: "text",
          text: `[${toolName}] MCP 服务器调用失败: ${errorMsg}`,
        },
      ],
    };
  }
}

// =============================================================================
// 工具参数 Schema 定义
// =============================================================================

const querySignalsParams = Type.Object({
  minScore: Type.Optional(Type.Number({ description: "最低综合评分（0-100）" })),
  signalType: Type.Optional(
    Type.String({
      description: "信号类型: supply/demand/tech/pricing/policy/financial",
    }),
  ),
  company: Type.Optional(Type.String({ description: "公司名（模糊匹配）" })),
  direction: Type.Optional(
    Type.String({
      description: "方向: expansion/contraction/neutral/unclear",
    }),
  ),
  region: Type.Optional(Type.String({ description: "区域" })),
  minConfidence: Type.Optional(
    Type.Number({ minimum: 0, maximum: 1, description: "最低置信度" }),
  ),
  page: Type.Optional(Type.Integer({ minimum: 1, default: 1 })),
  pageSize: Type.Optional(Type.Integer({ minimum: 1, maximum: 100, default: 20 })),
});

const queryEventsParams = Type.Object({
  status: Type.Optional(
    Type.String({
      description: "事件状态: emerging/contested/resolved/expired",
    }),
  ),
  metric: Type.Optional(Type.String({ description: "指标名（模糊匹配）" })),
  direction: Type.Optional(
    Type.String({ description: "主导方向: expansion/contraction/neutral/mixed" }),
  ),
  minScore: Type.Optional(Type.Number({ description: "最低事件分数" })),
  page: Type.Optional(Type.Integer({ minimum: 1, default: 1 })),
  pageSize: Type.Optional(Type.Integer({ minimum: 1, maximum: 100, default: 20 })),
});

const queryConflictsParams = Type.Object({
  resolved: Type.Optional(Type.Boolean({ description: "解决状态" })),
  conflictType: Type.Optional(
    Type.String({ description: "冲突类型: direction/magnitude/timing" }),
  ),
  metric: Type.Optional(Type.String({ description: "指标名" })),
  minSeverity: Type.Optional(
    Type.Number({ minimum: 0, maximum: 1, description: "最低严重度" }),
  ),
  page: Type.Optional(Type.Integer({ minimum: 1, default: 1 })),
  pageSize: Type.Optional(Type.Integer({ minimum: 1, maximum: 100, default: 20 })),
});

const querySupplyChainParams = Type.Object({
  companyId: Type.Optional(Type.String({ description: "公司节点 ID（如 co_nvidia）" })),
  productId: Type.Optional(Type.String({ description: "产品节点 ID（如 prod_hbm3e）" })),
  depth: Type.Optional(Type.Integer({ minimum: 1, maximum: 3, default: 2 })),
  direction: Type.Optional(
    Type.String({
      description: "方向: upstream/downstream/both",
      default: "upstream",
    }),
  ),
});

const queryConstraintsParams = Type.Object({
  productId: Type.String({ description: "产品节点 ID（如 prod_hbm3e）" }),
  maxHops: Type.Optional(Type.Integer({ minimum: 1, maximum: 5, default: 3 })),
});

const queryPathParams = Type.Object({
  fromNode: Type.String({ description: "起始节点 ID" }),
  toNode: Type.String({ description: "目标节点 ID" }),
  maxHops: Type.Optional(Type.Integer({ minimum: 1, maximum: 6, default: 4 })),
  minWeight: Type.Optional(Type.Number({ minimum: 0, maximum: 1, default: 0 })),
});

const queryRegionIndustryParams = Type.Object({
  regionCode: Type.String({ description: "区域代码: cn/tw/kr/jp/us" }),
  depth: Type.Optional(Type.Integer({ minimum: 1, maximum: 3, default: 2 })),
});

const generateReportParams = Type.Object({
  reportType: Type.String({
    description: "报告类型: daily_brief/weekly_report/event_alert/thematic_deep_dive",
  }),
  title: Type.String({ description: "报告标题" }),
  sections: Type.Array(
    Type.Object({
      heading: Type.String({ description: "章节标题" }),
      content: Type.String({ description: "章节内容（Markdown）" }),
      data: Type.Optional(Type.Object({}, { additionalProperties: true })),
    }),
    { description: "报告章节列表" },
  ),
  summary: Type.Optional(Type.String({ description: "报告摘要" })),
  metadata: Type.Optional(Type.Object({}, { additionalProperties: true })),
});

const pushReportParams = Type.Object({
  reportId: Type.String({ description: "报告 ID" }),
  channel: Type.Optional(
    Type.String({
      description: "推送渠道: file/feishu/telegram/wechat",
      default: "file",
    }),
  ),
  recipient: Type.Optional(Type.String({ description: "接收者 ID" })),
  message: Type.Optional(Type.String({ description: "附加消息" })),
});

const recordFeedbackParams = Type.Object({
  reportId: Type.String({ description: "报告 ID" }),
  feedback: Type.String({ description: "反馈内容" }),
  score: Type.Optional(Type.Integer({ minimum: 1, maximum: 5, description: "评分 1-5" })),
  feedbackType: Type.Optional(
    Type.String({
      description: "反馈类型: general/accuracy/timeliness/usefulness",
      default: "general",
    }),
  ),
  userId: Type.Optional(Type.String({ default: "anonymous" })),
});

// =============================================================================
// 插件定义
// =============================================================================

export default defineToolPlugin({
  id: "loop-eng-tools",
  name: "Loop Engineering Tools",
  description:
    "Loop Engineering 产业版工具集 — 10 个产业分析工具（S3 信号查询/KG 图谱查询/报告生成）",
  configSchema: Type.Object({
    mcpServerUrl: Type.Optional(
      Type.String({
        default: "http://localhost:8002",
        description: "MCP 工具服务器地址",
      }),
    ),
  }),
  tools: (tool) => [
    // ---- S3 工具（3 个）----
    tool({
      name: "querySignals",
      label: "查询信号",
      description:
        "查询 S3 信号列表（支持 minScore/signalType/company/direction/region 等过滤）。返回信号列表含公司、类型、方向、评分等字段。",
      parameters: querySignalsParams,
      async execute(params, config) {
        const serverUrl = (config.mcpServerUrl as string) || "http://localhost:8002";
        return callMcpTool(serverUrl, "querySignals", params);
      },
    }),
    tool({
      name: "queryEvents",
      label: "查询事件",
      description:
        "查询 S3 事件列表（信号聚类后的事件，支持 status/metric/direction/minScore 过滤）。",
      parameters: queryEventsParams,
      async execute(params, config) {
        const serverUrl = (config.mcpServerUrl as string) || "http://localhost:8002";
        return callMcpTool(serverUrl, "queryEvents", params);
      },
    }),
    tool({
      name: "queryConflicts",
      label: "查询冲突",
      description:
        "查询 S3 冲突列表（信号间冲突，支持 resolved/conflictType/minSeverity 过滤）。",
      parameters: queryConflictsParams,
      async execute(params, config) {
        const serverUrl = (config.mcpServerUrl as string) || "http://localhost:8002";
        return callMcpTool(serverUrl, "queryConflicts", params);
      },
    }),

    // ---- KG 工具（4 个）----
    tool({
      name: "querySupplyChain",
      label: "查询供应链",
      description:
        "查询公司或产品的供应链上下游（支持 companyId 或 productId，depth 1-3 跳）。",
      parameters: querySupplyChainParams,
      async execute(params, config) {
        const serverUrl = (config.mcpServerUrl as string) || "http://localhost:8002";
        return callMcpTool(serverUrl, "querySupplyChain", params);
      },
    }),
    tool({
      name: "queryConstraints",
      label: "查询约束链",
      description: "查询产品约束链（瓶颈/产能/技术节点约束）。",
      parameters: queryConstraintsParams,
      async execute(params, config) {
        const serverUrl = (config.mcpServerUrl as string) || "http://localhost:8002";
        return callMcpTool(serverUrl, "queryConstraints", params);
      },
    }),
    tool({
      name: "queryPath",
      label: "查询传导路径",
      description: "查询两个节点之间的传导路径（如 HBM → Token）。",
      parameters: queryPathParams,
      async execute(params, config) {
        const serverUrl = (config.mcpServerUrl as string) || "http://localhost:8002";
        return callMcpTool(serverUrl, "queryPath", params);
      },
    }),
    tool({
      name: "queryRegionIndustry",
      label: "查询区域产业",
      description: "查询区域产业链结构（cn/tw/kr/jp/us 等）。",
      parameters: queryRegionIndustryParams,
      async execute(params, config) {
        const serverUrl = (config.mcpServerUrl as string) || "http://localhost:8002";
        return callMcpTool(serverUrl, "queryRegionIndustry", params);
      },
    }),

    // ---- 报告工具（3 个）----
    tool({
      name: "generateReport",
      label: "生成报告",
      description:
        "生成产业分析报告（Markdown 格式），支持 daily_brief/weekly_report/event_alert 等类型。",
      parameters: generateReportParams,
      async execute(params, config) {
        const serverUrl = (config.mcpServerUrl as string) || "http://localhost:8002";
        return callMcpTool(serverUrl, "generateReport", params);
      },
    }),
    tool({
      name: "pushReport",
      label: "推送报告",
      description: "推送报告到渠道（file/feishu/telegram/wechat）。",
      parameters: pushReportParams,
      async execute(params, config) {
        const serverUrl = (config.mcpServerUrl as string) || "http://localhost:8002";
        return callMcpTool(serverUrl, "pushReport", params);
      },
    }),
    tool({
      name: "recordFeedback",
      label: "记录反馈",
      description: "记录用户对报告的反馈（评分+文本）。",
      parameters: recordFeedbackParams,
      async execute(params, config) {
        const serverUrl = (config.mcpServerUrl as string) || "http://localhost:8002";
        return callMcpTool(serverUrl, "recordFeedback", params);
      },
    }),
  ],
});
