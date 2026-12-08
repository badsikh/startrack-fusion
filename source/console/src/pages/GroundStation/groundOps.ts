import type { AgentStartupStatus } from "../../api/types/agents";
import { useAgentStore } from "../../stores/agentStore";

import { newChatFlag, stageGroundDraft } from "./groundChatDraft";
import { demoAssets, specialists } from "./stationModel";

export interface GroundAgent {
  id: string;
  name: string;
  role: string;
  model: string;
  enabled: boolean;
  status: AgentStartupStatus;
}

export async function listGroundAgents(): Promise<GroundAgent[]> {
  try {
    await useAgentStore.getState().refreshAgents();
  } catch (error) {
    if (error instanceof Error && error.message === "Not authenticated") {
      throw new Error("登录已过期，请重新登录后打开智能体。");
    }
    throw new Error("无法读取本机智能体列表，请检查 QwenPaw 服务后重试。");
  }
  return useAgentStore
    .getState()
    .agents.filter((agent) =>
      Object.prototype.hasOwnProperty.call(specialists, agent.id),
    )
    .map((agent) => ({
      id: agent.id,
      name: agent.name,
      role: specialists[agent.id].area,
      model: agent.active_model?.model || "跟随全局模型",
      enabled: agent.enabled,
      status: agent.enabled ? agent.startup_status ?? "pending" : "disabled",
    }));
}

export async function openAgentChat(
  agentId: string,
  navigate: (path: string) => void,
  draftText?: string,
): Promise<void> {
  const agent = (await listGroundAgents()).find((item) => item.id === agentId);
  if (!agent) throw new Error("当前实例中找不到该智能体，请刷新列表。");
  if (!agent.enabled || agent.status === "disabled") {
    throw new Error(`请先在智能体管理中启用${agent.name}。`);
  }
  if (agent.status === "failed") {
    throw new Error(`${agent.name}启动失败，请在智能体管理中检查运行状态。`);
  }
  // This is the same cross-page handoff as the native sidebar's “new chat”.
  // ChatSessionInitializer consumes the flag and creates a fresh session.
  const ticket = stageGroundDraft(agentId, draftText);
  try {
    window.sessionStorage.setItem(newChatFlag, ticket);
  } catch {
    throw new Error("浏览器无法创建新会话，请允许此站点使用会话存储后重试。");
  }
  useAgentStore.getState().setSelectedAgent(agentId);
  navigate("/chat");
}

const assetNumbers: Record<string, string> = {
  一: "1",
  二: "2",
  三: "3",
  四: "4",
  五: "5",
  六: "6",
  七: "7",
  八: "8",
  九: "9",
  十: "10",
  零: "0",
  两: "2",
};
const familyPrefixes: Record<string, string> = {
  天枢: "TS",
  天璇: "TX",
  摇光: "YG",
  瑶光: "YG",
};
const namedAssets =
  /(天枢|天璇|摇光|瑶光|\bTS|\bTX|\bYG)\s*[-－—]?\s*([零一二两三四五六七八九十]+|\d+)\s*号?/gi;

function findNamedAssets(text: string) {
  const ids = new Set<string>();
  for (const match of text.normalize("NFKC").matchAll(namedAssets)) {
    const family = familyPrefixes[match[1]] || match[1].toUpperCase();
    const number = assetNumbers[match[2]] || match[2];
    const asset = demoAssets.find((item) => item.id === `${family}-${number}`);
    if (!asset)
      throw new Error(`演示场景中没有${match[0].trim()}，请选择列表中的卫星。`);
    ids.add(asset.name);
  }
  const unrecognized = text
    .normalize("NFKC")
    .replace(namedAssets, "")
    .match(
      /[\u3400-\u9fff]{2}[-－—]?(?:[一二两三四五六七八九十]+|\d+)号|\b[A-Z]{2,5}-\d+\b/i,
    );
  if (unrecognized)
    throw new Error(`演示场景中没有${unrecognized[0]}，请选择列表中的卫星。`);
  if (ids.size > 1) throw new Error("一次操作只支持一颗模拟卫星，请分别提交。");
  return ids.values().next().value as string | undefined;
}

/** Explicit request target takes precedence over the currently selected asset. */
export function resolveSimAsset(
  request: string,
  fallback = "天枢一号",
): string {
  const explicit = findNamedAssets(request);
  if (explicit) return explicit;
  const selected = findNamedAssets(fallback);
  if (!selected) throw new Error("请选择一颗演示卫星。");
  return selected;
}

export interface TelemetryMetric {
  label: string;
  reading: number;
  value: string;
  unit: string;
  status: "normal" | "attention";
  samples: number[];
}
export interface TelemetryReport {
  assetLabel: string;
  title: string;
  summary: string;
  metrics: TelemetryMetric[];
  sampleRange: string;
  sampleTimes: string[];
  source: "模拟遥测";
}

function clockLabel(minutes: number): string {
  return [Math.floor(minutes / 60), minutes % 60]
    .map((value) => String(value).padStart(2, "0"))
    .join(":");
}

function sampleMetric(
  label: string,
  unit: string,
  readings: number[],
  lower: number,
  upper: number,
): TelemetryMetric {
  const reading = readings[readings.length - 1];
  return {
    label,
    unit,
    reading,
    samples: readings,
    value: `${reading} ${unit}`,
    status: readings.some((point) => point < lower || point > upper)
      ? "attention"
      : "normal",
  };
}

export function analyzeTelemetry(assetLabel = "天枢一号"): TelemetryReport {
  const asset = resolveSimAsset("", assetLabel);
  const index = demoAssets.findIndex((item) => item.name === asset);
  const sampleTimes = Array.from({ length: 12 }, (_, i) =>
    clockLabel(9 * 60 + i * 5),
  );
  // Synchronized 5-minute fixtures show different physical trends: a delayed
  // thermal peak, small bus ripple, and a battery discharge/recharge cycle.
  const offset = (points: number[], delta: number) =>
    points.map((point) => Math.round((point + delta) * 10) / 10);
  const temperature = offset(
    [20.2, 20.1, 20.2, 20.4, 20.8, 21.6, 22.7, 23.4, 23.8, 23.6, 23, 22.4],
    index * 0.9,
  );
  const voltage = offset(
    [28.1, 28, 28.2, 27.9, 28.1, 28, 27.8, 28.1, 28, 28.2, 28.1, 28],
    index * 0.05,
  );
  const battery = offset(
    [90, 89.5, 88.8, 88.1, 87.3, 86.6, 86.3, 86.5, 87.1, 87.9, 88.7, 89.4],
    -index * 3,
  );
  const metrics = [
    sampleMetric("平台温度", "°C", temperature, 15, 26),
    sampleMetric("母线电压", "V", voltage, 27, 29),
    sampleMetric("蓄电池电量", "%", battery, 70, 100),
  ];
  const watch = metrics
    .filter((metric) => metric.status === "attention")
    .map((metric) => metric.label);
  const assessment = watch.length
    ? `12 组模拟采样中，${watch.join(
        "、",
      )}曾超出演示参考范围，建议查看曲线峰值。`
    : "12 组模拟采样中，平台温度、母线电压和蓄电池电量均在演示参考范围内。";
  const peak = Math.max(...temperature);
  const summary = `${assessment}温度峰值 ${peak} °C（${
    sampleTimes[temperature.indexOf(peak)]
  }），蓄电池最低电量 ${Math.min(...battery)}%。`;
  return {
    assetLabel: asset,
    title: `${asset}遥测分析`,
    source: "模拟遥测",
    summary,
    metrics,
    sampleRange: `${sampleTimes[0]}–${
      sampleTimes[sampleTimes.length - 1]
    }（北京时间）`,
    sampleTimes,
  };
}

export interface SimChanges {
  altitudeKm?: number;
  inclinationDeg?: number;
  payloadMode?: string;
}
const demoStations = ["北京", "杭州", "宁波"] as const;
type DemoStation = (typeof demoStations)[number];

export interface CommandDraft {
  id: string;
  assetLabel: string;
  title: string;
  action: string;
  request: string;
  summary: string;
  changes?: Readonly<SimChanges>;
  station?: DemoStation;
}
export interface SimReceipt {
  id: string;
  draftId: string;
  assetLabel: string;
  action: string;
  status: "模拟上注成功";
  station?: DemoStation;
  time: string;
  message: string;
}
const issued = new WeakSet<CommandDraft>();
const receipts = new WeakMap<CommandDraft, SimReceipt>();
let sequence = 0;
function id(prefix: string) {
  sequence += 1;
  return `${prefix}-${Date.now().toString(36).toUpperCase()}-${sequence
    .toString(36)
    .toUpperCase()}`;
}
const chinaClock = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai",
  hourCycle: "h23",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
});

function readRequest(request: string): string {
  const text = request.trim().normalize("NFKC");
  if (!text) throw new Error("请先填写演示请求。");
  if (text.length > 400) throw new Error("请将单条演示请求限制在 400 字以内。");
  return text;
}

type DraftOperation = {
  action: string;
  effect: string;
  changes?: SimChanges;
  station?: DemoStation;
};
function viewParameter(text: string, altitude: boolean): DraftOperation {
  const match = altitude
    ? text.match(
        /(?:轨道高度|轨高|高度|变轨)\s*(?:调整到|调整至|调整为|调为|调至|调到|设置为|设置到|设为|改为|降到|升到|到|至|为|=)?\s*([+-]?\d+(?:\.\d+)?)\s*(?:公里|千米|km)/i,
      )
    : text.match(
        /(?:轨道倾角|倾角)\s*(?:调整到|调整至|调整为|调为|调至|调到|设置为|设置到|设为|改为|到|至|为|=)?\s*([+-]?\d+(?:\.\d+)?)\s*(?:度|°)/,
      );
  const value = match ? Number(match[1]) : NaN;
  const min = altitude ? 200 : 0;
  const max = altitude ? 2000 : 180;
  const unit = altitude ? "公里" : "度";
  const label = altitude ? "轨道高度" : "轨道倾角";
  if (!Number.isFinite(value) || value < min || value > max) {
    throw new Error(
      `演示图层的${label}支持 ${min}–${max} ${unit}，请填写数值和单位。`,
    );
  }
  return {
    action: `调整模拟${label}`,
    effect: `将场景内${label}设为 ${value} ${unit}`,
    changes: altitude ? { altitudeKm: value } : { inclinationDeg: value },
  };
}

function parseOperation(text: string): DraftOperation {
  if (/不要|不必|禁止|取消|撤销|无需|别再/.test(text)) {
    throw new Error("未生成草案。如需更改操作，请重新填写一条肯定的模拟请求。");
  }
  const operations: DraftOperation[] = [];
  if (/轨道高度|轨高|高度|变轨/.test(text))
    operations.push(viewParameter(text, true));
  if (/倾角/.test(text)) operations.push(viewParameter(text, false));
  if (
    /(?:发(?:送)?|传送)\s*(?:一[条个次]\s*)?信号|信号\s*(?:发往|发送到)/.test(
      text,
    )
  ) {
    const target =
      text.match(
        /(?:向|给|往)\s*([\u3400-\u9fff]+?)\s*(?:发(?:送)?|传送)\s*(?:一[条个次]\s*)?信号/,
      )?.[1] ?? text.match(/信号\s*(?:发往|发送到)\s*([\u3400-\u9fff]+)/)?.[1];
    const city = target?.replace(
      /(?:模拟地面站|演示地面站|地面站|模拟站|演示站|站)$/,
      "",
    );
    const station = demoStations.find((name) => name === city);
    if (
      !station ||
      demoStations.filter((name) => text.includes(name)).length !== 1
    ) {
      throw new Error(
        "请选择一座演示地面站：北京、杭州或宁波。例如：让天枢一号向北京发信号。",
      );
    }
    operations.push({
      action: `模拟向${station}站发信号`,
      effect: `在本地为${station}演示地面站记录一条模拟信号事件`,
      station,
    });
  }
  if (/自检/.test(text))
    operations.push({
      action: "模拟载荷自检",
      effect: "在演示台记录一次载荷自检",
    });
  if (/遥测|采样|采集|快照|读取.{0,5}状态/.test(text)) {
    operations.push({
      action: "模拟遥测采样",
      effect: "在演示台记录一次遥测快照",
    });
  }
  if (
    /成像模式|待机模式|观测模式|载荷.{0,10}(待机|成像|观测)|开启.{0,4}成像|启动.{0,4}成像/.test(
      text,
    )
  ) {
    if (/待机/.test(text) && /成像|观测/.test(text)) {
      throw new Error("请选择一种模拟载荷模式：待机或成像。");
    }
    const mode = /待机/.test(text) ? "待机" : "成像";
    operations.push({
      action: "切换模拟载荷模式",
      effect: `将演示载荷模式设为${mode}`,
      changes: { payloadMode: mode },
    });
  }
  if (operations.length > 1)
    throw new Error("每份草案只包含一个模拟动作，请拆分请求。");
  if (!operations.length)
    throw new Error(
      "可生成遥测采样、载荷自检、模式切换、轨道高度、倾角或地面站信号的模拟草案。例如：将轨道高度调整至 600 公里。",
    );
  return operations[0];
}

export function draftCommand(
  request: string,
  assetLabel = "天枢一号",
): CommandDraft {
  const text = readRequest(request);
  const target = resolveSimAsset(text, assetLabel);
  const operation = parseOperation(text);
  const draft: CommandDraft = Object.freeze({
    id: id("SIM-D"),
    assetLabel: target,
    request: text,
    title: `${target} · ${operation.action}`,
    action: operation.action,
    summary: `${operation.effect}。请核对目标后确认模拟上注。`,
    ...(operation.changes && { changes: Object.freeze(operation.changes) }),
    ...(operation.station && { station: operation.station }),
  });
  issued.add(draft);
  return draft;
}

/** Confirm only a draft issued in this page. Repeated clicks reuse its receipt. */
export function confirmSimulatedUplink(draft: CommandDraft): SimReceipt {
  if (!issued.has(draft))
    throw new Error("草案已失效，请在本页重新生成并确认。");
  const existing = receipts.get(draft);
  if (existing) return existing;
  let message = `${draft.assetLabel}已在本地场景接收「${draft.action}」。`;
  if (draft.station) {
    message = `本地已记录${draft.assetLabel}向${draft.station}演示地面站发送模拟信号的事件。`;
  } else if (draft.changes?.altitudeKm !== undefined) {
    message = `本地场景已将${draft.assetLabel}的模拟轨道高度设为 ${draft.changes.altitudeKm} 公里。`;
  }
  const receipt: SimReceipt = Object.freeze({
    id: id("SIM-R"),
    draftId: draft.id,
    assetLabel: draft.assetLabel,
    action: draft.action,
    time: chinaClock.format(new Date()),
    status: "模拟上注成功",
    message,
    ...(draft.station && { station: draft.station }),
  });
  receipts.set(draft, receipt);
  return receipt;
}

export interface ImagingWindow {
  id: string;
  start: string;
  end: string;
  target: string;
  priority: "优先" | "常规";
}
export interface ImagingPlan {
  assetLabel: string;
  title: string;
  summary: string;
  date: string;
  timezone: "北京时间";
  windows: ImagingWindow[];
}

function demoDate(dayOffset: number) {
  return new Date(Date.now() + (8 + dayOffset * 24) * 3_600_000)
    .toISOString()
    .slice(0, 10);
}

export function planImaging(
  request: string,
  assetLabel = "天枢一号",
): ImagingPlan {
  const text = readRequest(request);
  const asset = resolveSimAsset(text, assetLabel);
  const index = demoAssets.findIndex((item) => item.name === asset);
  const dayOffset = /后天/.test(text) ? 2 : /明[日天]/.test(text) ? 1 : 0;
  const date = demoDate(dayOffset);
  const target = text.match(
    /杭州湾|长三角|长江口|杭州|宁波|浙江|东海|华东|青海湖|洞庭湖|鄱阳湖|湿地|森林|湖泊|沿海|海岸|农田|城市/,
  )?.[0];
  const region = target ? `${target}模拟观测区` : "模拟观测区 A";
  const slots = [
    8 * 60 + 18,
    10 * 60 + 36,
    13 * 60 + 24,
    15 * 60 + 42,
    19 * 60 + 12,
  ];
  const period = /上午|早上|早晨/.test(text)
    ? "上午"
    : /下午/.test(text)
    ? "下午"
    : /晚上|夜间|晚间/.test(text)
    ? "晚上"
    : "";
  const windows: ImagingWindow[] = slots.flatMap((slot, i) => {
    const start = slot + index * 3;
    if (period === "上午" && start >= 12 * 60) return [];
    if (period === "下午" && (start < 12 * 60 || start >= 18 * 60)) return [];
    if (period === "晚上" && start < 18 * 60) return [];
    return [
      {
        id: `SIM-W-${date}-${demoAssets[index].id}-${i + 1}`,
        start: clockLabel(start),
        end: clockLabel(start + 6 + (i % 3)),
        target: region,
        priority: /优先|紧急/.test(text) || i % 2 === 0 ? "优先" : "常规",
      },
    ];
  });
  return {
    assetLabel: asset,
    title: `${asset}成像窗口`,
    date,
    timezone: "北京时间",
    windows,
    summary: `${date} ${period}可展示 ${windows.length} 个${region}的预设窗口。时段来自本地演示表。`,
  };
}
