export type StationAsset = {
  id: string;
  name: string;
  altitude: number;
  inclination: number;
  phase: number;
  color: string;
  period: number;
  kind: string;
  payloadMode: string;
};

export function orbitalPeriod(altitude: number) {
  return (2 * Math.PI * Math.sqrt((6371 + altitude) ** 3 / 398600.44)) / 60;
}

const catalog = [
  {
    id: "TS-1",
    name: "天枢一号",
    altitude: 550,
    inclination: 97.6,
    phase: 23,
    color: "#5cdcc6",
    kind: "太阳同步轨道",
  },
  {
    id: "TS-2",
    name: "天枢二号",
    altitude: 420,
    inclination: 51.6,
    phase: 120,
    color: "#6aabd8",
    kind: "低地球轨道",
  },
  {
    id: "TS-3",
    name: "天枢三号",
    altitude: 780,
    inclination: 98.2,
    phase: 252,
    color: "#8eaada",
    kind: "近极地轨道",
  },
  {
    id: "TX-1",
    name: "天璇一号",
    altitude: 650,
    inclination: 43,
    phase: 69,
    color: "#9d94d8",
    kind: "低地球轨道",
  },
  {
    id: "TX-2",
    name: "天璇二号",
    altitude: 500,
    inclination: 63.4,
    phase: 172,
    color: "#73b5a5",
    kind: "低地球轨道",
  },
  {
    id: "YG-1",
    name: "摇光一号",
    altitude: 600,
    inclination: 28.5,
    phase: 298,
    color: "#93bdca",
    kind: "低地球轨道",
  },
];

export const demoAssets: StationAsset[] = catalog.map((asset) => ({
  ...asset,
  period: orbitalPeriod(asset.altitude),
  payloadMode: "待机",
}));

export type StationEvent = {
  id: string;
  time: number;
  title: string;
  detail: string;
  type: "system" | "analysis" | "plan" | "command";
};

export const specialists: Record<string, { area: string; summary: string }> = {
  taiyi: {
    area: "健康诊断",
    summary: "分析热控、测传和蓄电池遥测，评估整星及分系统状态。",
  },
  guihua: {
    area: "任务规划",
    summary: "梳理成像需求，分析轨道与观测机会，生成规划方案。",
  },
  yingzheng: {
    area: "任务调度",
    summary: "接收健康管理需求，协调遥测分析、分系统诊断和报告任务。",
  },
  lisi: { area: "诊断报告", summary: "将诊断结论和图表整理为结构化报告。" },
  gande: {
    area: "遥测数据",
    summary: "整理遥测参数和原始数据，进行初步分析并交给诊断专家。",
  },
  gande_v2: {
    area: "遥测分析",
    summary: "按分析任务调用专业技能，处理健康巡检数据与异常线索。",
  },
};

export function formatUTC(value: number) {
  return new Date(value).toISOString().slice(11, 19);
}
