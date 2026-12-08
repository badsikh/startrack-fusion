import { useCallback, useEffect, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import {
  Activity,
  Bot,
  ChevronRight,
  CircleDot,
  Clock3,
  FileText,
  Layers3,
  Orbit,
  RadioTower,
  RefreshCw,
  Satellite,
  ScanLine,
} from "lucide-react";
import { listGroundAgents, openAgentChat, type GroundAgent } from "./groundOps";
import {
  demoAssets,
  formatUTC,
  orbitalPeriod,
  specialists,
  type StationAsset,
  type StationEvent,
} from "./stationModel";
import CommandPanel from "./CommandPanel";
import PlanningPanel from "./PlanningPanel";
import StationControls from "./StationControls";
import OrbitPanel from "./OrbitPanel";
import { EventHistory, EventsPanel, TelemetryPanel } from "./TelemetryPanel";
import "./station.css";

const sectionTabs = [
  { key: "overview", label: "任务总览", icon: Orbit },
  { key: "planning", label: "成像规划", icon: ScanLine },
  { key: "agents", label: "专业智能体", icon: Bot },
  { key: "events", label: "任务记录", icon: FileText },
] as const;
type Tab = (typeof sectionTabs)[number]["key"];
type Session = {
  assets: StationAsset[];
  selectedId: string;
  events: StationEvent[];
};
const sessionKey = "zju.ground-station.scenario.v1";
function initialSession(): Session {
  try {
    const saved = JSON.parse(
      sessionStorage.getItem(sessionKey) || "null",
    ) as Session | null;
    if (
      saved &&
      Array.isArray(saved.assets) &&
      saved.assets.length === demoAssets.length &&
      demoAssets.every(
        (a, i) =>
          saved.assets[i].id === a.id &&
          Number.isFinite(saved.assets[i].altitude) &&
          Number.isFinite(saved.assets[i].inclination),
      ) &&
      demoAssets.some((a) => a.id === saved.selectedId) &&
      Array.isArray(saved.events)
    )
      return saved;
  } catch {
    // Session storage may be unavailable in private browsing.
  }
  return {
    assets: demoAssets,
    selectedId: demoAssets[0].id,
    events: [
      {
        id: "startup",
        type: "system",
        time: Date.now(),
        title: "轨道沙盘已就绪",
        detail: "已载入 6 颗仿真卫星",
      },
    ],
  };
}

function GroundClock() {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, []);
  return (
    <div className="gs-clock" aria-label="地面站 UTC 时间">
      <Clock3 size={15} />
      <div>
        <small>
          {new Date(now).toISOString().slice(0, 10).replace(/-/g, ".")}
        </small>
        <b>
          {formatUTC(now)} <em>UTC</em>
        </b>
      </div>
    </div>
  );
}

const groupIcons = {
  taiyi: Activity,
  guihua: ScanLine,
  yingzheng: Orbit,
  lisi: FileText,
  gande: RadioTower,
  gande_v2: Satellite,
};
function AgentDirectory({
  agents,
  loading,
  error,
  refresh,
  start,
}: {
  agents: GroundAgent[];
  loading: boolean;
  error: string;
  refresh: () => void;
  start: (id: string) => void;
}) {
  const sorted = Object.keys(specialists)
    .map((id) => agents.find((a) => a.id === id))
    .filter((a): a is GroundAgent => !!a);
  return (
    <div className="gs-directory">
      <div className="gs-directory-head">
        <span>
          已恢复的专业工作区 <b>{agents.length}</b>
        </span>
        <button className="gs-textbutton" onClick={refresh} disabled={loading}>
          <RefreshCw size={14} />
          刷新
        </button>
      </div>
      {loading && !agents.length && (
        <p className="gs-empty">正在读取本机智能体…</p>
      )}
      {error && (
        <div className="gs-error" role="alert">
          {error}
        </div>
      )}
      {!loading && !error && !agents.length && (
        <p className="gs-empty">当前实例中暂无已恢复的专业智能体。</p>
      )}
      <div className="gs-agent-grid">
        {sorted.map((agent) => {
          const Icon = groupIcons[agent.id as keyof typeof groupIcons] || Bot;
          const disabled = !agent.enabled || agent.status === "failed";
          return (
            <article className="gs-panel gs-agent-card" key={agent.id}>
              <div className="gs-agent-top">
                <span className="gs-agent-symbol">
                  <Icon size={23} />
                </span>
                <span className="gs-mode-tag">
                  {agent.id === "guihua" ? "GUIHUA" : "ZHIZI"}
                </span>
              </div>
              <small>{agent.role}</small>
              <h2>{agent.name}</h2>
              <p>{specialists[agent.id]?.summary}</p>
              <div className="gs-agent-bottom">
                <span>
                  {agent.model.replace(/^deepseek-v4-/i, "DeepSeek V4 ")}
                </span>
                <button disabled={disabled} onClick={() => start(agent.id)}>
                  {disabled ? "暂不可用" : "新建会话"}
                  <ChevronRight size={13} />
                </button>
              </div>
            </article>
          );
        })}
      </div>
    </div>
  );
}

export default function GroundStation() {
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const tab: Tab =
    sectionTabs.find((t) => t.key === params.get("view"))?.key || "overview";
  const [state, setState] = useState(initialSession);
  const [planRequest, setPlanRequest] = useState({ prompt: "", key: 0 });
  const [visitedPlanning, setVisitedPlanning] = useState(tab === "planning");
  const [agents, setAgents] = useState<GroundAgent[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [focusCommand, setFocusCommand] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  useEffect(() => {
    if (!focusCommand || tab !== "overview") return;
    const panel = document.getElementById("gs-command-panel");
    const target =
      panel?.querySelector<HTMLElement>("textarea, .gs-result-bar button") ??
      panel;
    target?.focus({ preventScroll: true });
    panel?.scrollIntoView({ block: "nearest" });
    setFocusCommand(false);
  }, [focusCommand, tab]);
  useEffect(() => {
    try {
      sessionStorage.setItem(sessionKey, JSON.stringify(state));
    } catch {
      // In-memory mode.
    }
  }, [state]);
  useEffect(() => {
    let alive = true;
    setLoading(true);
    setError("");
    listGroundAgents()
      .then((items) => {
        if (alive) setAgents(items);
      })
      .catch((e) => {
        if (alive) setError(e instanceof Error ? e.message : "无法读取智能体");
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [refreshKey]);
  const selected =
    state.assets.find((a) => a.id === state.selectedId) || state.assets[0];
  const select = useCallback(
    (id: string) =>
      setState((prev) =>
        prev.selectedId === id ? prev : { ...prev, selectedId: id },
      ),
    [],
  );
  const log = useCallback(
    (type: StationEvent["type"], title: string, detail: string) =>
      setState((prev) => ({
        ...prev,
        events: [
          { id: crypto.randomUUID(), type, title, detail, time: Date.now() },
          ...prev.events,
        ].slice(0, 120),
      })),
    [],
  );
  const apply = useCallback(
    (
      id: string,
      changes: {
        altitudeKm?: number;
        inclinationDeg?: number;
        payloadMode?: string;
      },
    ) => {
      setState((prev) => ({
        ...prev,
        assets: prev.assets.map((a) =>
          a.id === id
            ? {
                ...a,
                altitude: changes.altitudeKm ?? a.altitude,
                inclination: changes.inclinationDeg ?? a.inclination,
                payloadMode: changes.payloadMode ?? a.payloadMode,
                period: orbitalPeriod(changes.altitudeKm ?? a.altitude),
              }
            : a,
        ),
      }));
    },
    [],
  );
  const changeTab = (key: Tab) => {
    setNotice("");
    if (key === "planning") setVisitedPlanning(true);
    setParams(key === "overview" ? {} : { view: key });
  };
  function openPlanning(prompt: string) {
    setPlanRequest((prev) => ({ prompt, key: prev.key + 1 }));
    changeTab("planning");
  }
  async function start(id: string, draft?: string) {
    setNotice("");
    try {
      await openAgentChat(id, navigate, draft);
    } catch (e) {
      setNotice(e instanceof Error ? e.message : "未能打开会话，请重试。");
    }
  }
  return (
    <div className="gs-shell">
      <a className="gs-skip" href="#gs-content">
        跳至工作区
      </a>
      <header className="gs-top">
        <div className="gs-head-inner">
          <button
            className="gs-brand"
            onClick={() => changeTab("overview")}
            aria-label="卫星地面工作台首页"
          >
            <img src="/zju-mark.png" alt="浙江大学校徽" />
            <span>
              <b>卫星地面工作台</b>
              <small>
                浙江大学 <i /> ZHEJIANG UNIVERSITY
              </small>
            </span>
          </button>
          <nav className="gs-nav" aria-label="工作台导航">
            {sectionTabs.map(({ key, label, icon: Icon }) => (
              <button
                key={key}
                className={tab === key ? "active" : ""}
                aria-current={tab === key ? "page" : undefined}
                onClick={() => changeTab(key)}
              >
                <Icon size={15} />
                {label}
              </button>
            ))}
          </nav>
          <StationControls
            onCommand={() => {
              if (tab !== "overview") changeTab("overview");
              setFocusCommand(true);
            }}
          />
        </div>
      </header>
      <main className="gs-main" id="gs-content">
        <div className="gs-page-head">
          <div className="gs-title">
            <span className="gs-online">
              <i />
              {tab === "planning" ? "轨道档案" : "仿真模式"}
            </span>
            <h1>
              {tab === "overview"
                ? "轨道运行总览"
                : tab === "planning"
                ? "星轨成像规划"
                : tab === "agents"
                ? "专业智能体"
                : "任务记录"}
            </h1>
          </div>
          <GroundClock />
        </div>
        {notice && (
          <div role="alert" className="gs-notice">
            {notice}
            <button onClick={() => setNotice("")}>关闭</button>
          </div>
        )}
        {tab === "overview" && (
          <div className="gs-work-grid">
            <OrbitPanel
              onPlanning={() => openPlanning("查询杭州西湖的成像窗口")}
              assets={state.assets}
              selected={selected}
              select={select}
            />
            <CommandPanel
              assets={state.assets}
              selected={selected}
              select={select}
              apply={apply}
              log={log}
              experts={() => changeTab("agents")}
              onPlanning={openPlanning}
              handoff={start}
            />
            <TelemetryPanel asset={selected} />
            <EventsPanel
              events={state.events}
              open={() => changeTab("events")}
            />
          </div>
        )}
        {(tab === "planning" || visitedPlanning) && (
          <div hidden={tab !== "planning"}>
            <PlanningPanel
              key={planRequest.key}
              active={tab === "planning"}
              initialPrompt={planRequest.prompt}
              log={(title, detail) => log("plan", title, detail)}
            />
          </div>
        )}
        {tab === "agents" && (
          <AgentDirectory
            agents={agents}
            loading={loading}
            error={error}
            refresh={() => setRefreshKey((x) => x + 1)}
            start={start}
          />
        )}
        {tab === "events" && <EventHistory events={state.events} />}
        <footer className="gs-footer">
          <span>
            <CircleDot size={12} />
            {tab === "planning" ? "星轨规划服务" : "本机仿真环境"}
          </span>
          <span>
            <Layers3 size={12} />
            {tab === "planning"
              ? "归档轨道计算"
              : state.assets.length + " 颗模拟卫星"}
          </span>
          <button onClick={() => changeTab("agents")}>
            <Bot size={12} />
            {loading
              ? "读取中"
              : error
              ? "智能体未连接"
              : agents.length + " 个专业智能体"}
          </button>
          <span className="gs-footer-last">QwenPaw 2.0.1</span>
        </footer>
      </main>
    </div>
  );
}
