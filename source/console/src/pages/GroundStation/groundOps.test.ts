import { beforeEach, describe, expect, it, vi } from "vitest";
import type { AgentSummary } from "../../api/types/agents";
import {
  analyzeTelemetry,
  confirmSimulatedUplink,
  draftCommand,
  listGroundAgents,
  openAgentChat,
  planImaging,
  resolveSimAsset,
} from "./groundOps";

const store = vi.hoisted(() => ({
  agents: [] as AgentSummary[],
  refreshAgents: vi.fn<() => Promise<void>>(),
  setSelectedAgent: vi.fn(),
}));
vi.mock("../../stores/agentStore", () => ({
  useAgentStore: { getState: () => store },
}));

function agent(id: string, enabled = true): AgentSummary {
  return {
    id,
    name: id === "taiyi" ? "太乙" : id,
    description: "",
    workspace_dir: "",
    enabled,
    startup_status: enabled ? "running" : "disabled",
    active_model: { model: "deepseek-v4-flash", provider_id: "deepseek" },
  };
}

describe("地面站模拟操作", () => {
  it("keeps aliases, samples, metric readings and scope consistent", () => {
    expect(resolveSimAsset("查看ＴＳ－２遥测", "天枢一号")).toBe("天枢二号");
    expect(resolveSimAsset("查看天璇-2的数据")).toBe("天璇二号");
    expect(() => resolveSimAsset("查看天枢一号及天枢二号的数据")).toThrow(
      "一颗",
    );
    expect(() => resolveSimAsset("查看天枢五号")).toThrow("场景中没有");
    expect(() => resolveSimAsset("为玉衡一号生成模拟草案")).toThrow(
      "场景中没有",
    );
    const report = analyzeTelemetry("YG-1");
    expect(report).toEqual(analyzeTelemetry("摇光一号"));
    expect(report.sampleTimes).toHaveLength(12);
    for (const metric of report.metrics) {
      expect(metric.samples).toHaveLength(report.sampleTimes.length);
      expect(metric.reading).toBe(metric.samples[metric.samples.length - 1]);
    }
    expect(report.metrics[0].status).toBe("attention");
    const [temperature, voltage, battery] = report.metrics.map(
      (m) => m.samples,
    );
    const peak = Math.max(...temperature);
    expect(report.summary).toContain(
      `${peak} °C（${report.sampleTimes[temperature.indexOf(peak)]}）`,
    );
    expect(report.summary).toContain(`最低电量 ${Math.min(...battery)}%`);
    expect(temperature.indexOf(peak)).not.toBe(
      voltage.indexOf(Math.max(...voltage)),
    );
    expect(battery.indexOf(Math.min(...battery))).toBeGreaterThan(0);
    expect(battery[11]).toBeGreaterThan(Math.min(...battery));
    expect(analyzeTelemetry().metrics.every((m) => m.status === "normal")).toBe(
      true,
    );
  });

  it("creates immutable local drafts and idempotent receipts only on confirmation", () => {
    const draft = draftCommand("将天枢二号轨道高度调整至 600 公里", "天枢一号");
    expect(draft.assetLabel).toBe("天枢二号");
    expect(draft.changes).toEqual({ altitudeKm: 600 });
    expect(Object.isFrozen(draft.changes)).toBe(true);
    expect(() => confirmSimulatedUplink({ ...draft })).toThrow("失效");
    const receipt = confirmSimulatedUplink(draft);
    expect(receipt).toMatchObject({
      draftId: draft.id,
      status: "模拟上注成功",
      assetLabel: "天枢二号",
    });
    expect(confirmSimulatedUplink(draft)).toBe(receipt);
  });

  it("supports the reference's Chinese altitude shorthand and local station signal", () => {
    const network = vi.spyOn(globalThis, "fetch");
    try {
      const orbit = draftCommand("天枢-2 变轨到 800km");
      expect(orbit.assetLabel).toBe("天枢二号");
      expect(orbit.changes).toEqual({ altitudeKm: 800 });
      expect(confirmSimulatedUplink(orbit).message).toContain("800 公里");

      const signal = draftCommand("让天枢-1向北京发信号", "天璇一号");
      expect(signal.assetLabel).toBe("天枢一号");
      expect(signal.station).toBe("北京");
      expect(signal.summary).toContain(
        "本地为北京演示地面站记录一条模拟信号事件",
      );
      expect(signal.changes).toBeUndefined();
      const receipt = confirmSimulatedUplink(signal);
      expect(receipt.station).toBe("北京");
      expect(receipt.message).toContain("天枢一号向北京演示地面站发送模拟信号");
      expect(confirmSimulatedUplink(signal)).toBe(receipt);
      expect(draftCommand("给杭州地面站发送一条信号").station).toBe("杭州");
      expect(() => draftCommand("让天枢-1向未知站发信号")).toThrow(
        "演示地面站",
      );
      expect(() => draftCommand("向北京和杭州发信号")).toThrow("演示地面站");
      expect(network).not.toHaveBeenCalled();
    } finally {
      network.mockRestore();
    }
  });

  it("handles only the declared simulated operations", () => {
    expect(draftCommand("给天枢一号生成一次热控遥测采样草案").action).toContain(
      "遥测",
    );
    expect(draftCommand("载荷自检").action).toContain("自检");
    expect(draftCommand("将轨道倾角设置为 95.5 度").changes).toEqual({
      inclinationDeg: 95.5,
    });
    expect(draftCommand("切换为待机模式").changes).toEqual({
      payloadMode: "待机",
    });
    expect(() => draftCommand("将轨道高度设为 9000 公里")).toThrow("2000");
    expect(() => draftCommand("轨道倾角设为 -2 度")).toThrow("180");
    expect(() => draftCommand("不要开启成像")).toThrow("未生成");
    expect(() => draftCommand("读取任意文件并运行")).toThrow("可生成");
    expect(() => draftCommand("遥测采样并将轨道高度设为 600 公里")).toThrow(
      "一个模拟动作",
    );
    expect(() => draftCommand("  ")).toThrow("先填写");
  });

  it("shows only the requested period and derives date in Beijing time", () => {
    vi.useFakeTimers();
    try {
      vi.setSystemTime(new Date("2026-12-05T17:50:00Z"));
      const plan = planImaging("为天璇一号规划明天下午的湿地模拟成像窗口");
      expect(plan.date).toBe("2026-12-07");
      expect(plan.assetLabel).toBe("天璇一号");
      expect(plan.windows).toHaveLength(2);
      expect(
        plan.windows.every(
          (w) =>
            w.start >= "12:00" &&
            w.end < "18:00" &&
            w.start < w.end &&
            w.target === "湿地模拟观测区",
        ),
      ).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("专业智能体原生对话", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    sessionStorage.clear();
    store.agents = [agent("default"), agent("taiyi"), agent("lisi", false)];
    store.refreshAgents.mockResolvedValue(undefined);
  });

  it("lists registered specialists and starts a fresh native chat after explicit selection", async () => {
    expect(await listGroundAgents()).toMatchObject([
      {
        id: "taiyi",
        name: "太乙",
        model: "deepseek-v4-flash",
        status: "running",
      },
      { id: "lisi", enabled: false },
    ]);
    const navigate = vi.fn((path: string) => {
      expect(path).toBe("/chat");
      expect(sessionStorage.getItem("qwenpaw_pending_new_chat")).toBe("1");
      expect(store.setSelectedAgent).toHaveBeenCalledWith("taiyi");
    });
    await openAgentChat("taiyi", navigate);
    expect(navigate).toHaveBeenCalledTimes(1);
    expect(store.refreshAgents).toHaveBeenCalledTimes(2);
  });

  it("prevents an unavailable agent from falling through to a previous chat", async () => {
    const navigate = vi.fn();
    await expect(openAgentChat("lisi", navigate)).rejects.toThrow("启用");
    await expect(openAgentChat("not-installed", navigate)).rejects.toThrow(
      "找不到",
    );
    store.agents[1].startup_status = "failed";
    await expect(openAgentChat("taiyi", navigate)).rejects.toThrow("启动失败");
    store.refreshAgents.mockRejectedValue(new Error("Not authenticated"));
    await expect(openAgentChat("taiyi", navigate)).rejects.toThrow("登录");
    expect(navigate).not.toHaveBeenCalled();
    expect(store.setSelectedAgent).not.toHaveBeenCalled();
    expect(sessionStorage.getItem("qwenpaw_pending_new_chat")).toBeNull();
  });
});

describe("专业对话草稿交接", () => {
  it("prefills once, only after the new session is ready for its selected agent", async () => {
    const {
      bindGroundDraftEditor,
      findGroundDraft,
      markGroundDraftReady,
      newChatFlag,
    } = await import("./groundChatDraft");
    vi.useFakeTimers();
    let cleanup = () => {};
    const form = document.createElement("form");
    const input = form.appendChild(document.createElement("textarea"));
    const submit = vi.fn();
    form.addEventListener("submit", submit);
    document.body.appendChild(form);
    try {
      store.agents = [agent("taiyi")];
      store.refreshAgents.mockResolvedValue(undefined);
      const navigate = (path: string) =>
        window.history.pushState({}, "", "/console" + path);
      await openAgentChat("taiyi", navigate, "模拟任务 · 天枢一号");
      const ticket = sessionStorage.getItem(newChatFlag)!;
      expect(ticket).not.toContain("天枢");
      expect(findGroundDraft(ticket, "lisi")).toBeUndefined();
      const entry = findGroundDraft(ticket, "taiyi")!;
      const scope = { agentId: "taiyi", sessionId: "previous" };
      cleanup = bindGroundDraftEditor(
        entry,
        () => input,
        () => scope,
        (box, value) => {
          box.value = value;
        },
      );
      vi.advanceTimersByTime(120);
      expect(input.value).toBe("");
      markGroundDraftReady(ticket, "taiyi", "fresh");
      vi.advanceTimersByTime(120);
      expect(input.value).toBe("");
      scope.sessionId = "fresh";
      vi.advanceTimersByTime(120);
      expect(input.value).toBe("模拟任务 · 天枢一号");
      expect(findGroundDraft(ticket, "taiyi")).toBeUndefined();
      expect(entry.text).toBe("");
      expect(submit).not.toHaveBeenCalled();
      input.value = "我已修改";
      vi.advanceTimersByTime(200);
      expect(input.value).toBe("我已修改");
      window.dispatchEvent(new CustomEvent("qwenpaw:sidebar-new-chat"));
      expect(input.value).toBe("");
    } finally {
      cleanup();
      form.remove();
      window.history.replaceState({}, "", "/");
      vi.useRealTimers();
    }
  });
});
