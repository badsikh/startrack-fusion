import { useCallback, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  Activity, Bot, CircleDot, Clock3, FileText, Layers3, Orbit, RadioTower,
  Satellite, ScanLine, Terminal
} from "lucide-react";
import OrbitPanel from "./station/OrbitPanel";
import CommandPanel from "./station/CommandPanel";
import { EventHistory, EventsPanel, TelemetryPanel } from "./station/TelemetryPanel";
import { demoAssets, formatUTC, orbitalPeriod, specialists, type StationEvent, type StationAsset } from "./station/stationModel";
import type { SimChanges } from "./station/groundOps";
import earthImage from "./station/assets/blue-marble-2002.jpg";
import universityMark from "./station/assets/university.png";
import "./station/station.css";
import "./share.css";

const sections = [
  { key: "overview", label: "任务总览", icon: Orbit },
  { key: "agents", label: "专业智能体", icon: Bot },
  { key: "events", label: "任务记录", icon: FileText },
] as const;
type Tab = typeof sections[number]["key"];
type State = { assets: StationAsset[]; selectedId: string; events: StationEvent[] };
const cacheKey = "zju.static-ground-station.public-demo.v1";
const roleIcons = [Activity, ScanLine, Orbit, FileText, RadioTower, Satellite];
const eventTypes = ["system", "analysis", "plan", "command"];
const validEvent = (e: StationEvent) =>
  e && typeof e.id === "string" && eventTypes.includes(e.type) &&
  Number.isFinite(e.time) && Math.abs(e.time) <= 8.64e15 &&
  typeof e.title === "string" && typeof e.detail === "string";
function scenario(): State {
  try {
    const saved = JSON.parse(sessionStorage.getItem(cacheKey) || "null");
    if (saved && Array.isArray(saved.events) && saved.events.every(validEvent) &&
        Array.isArray(saved.assets) && saved.assets.length === demoAssets.length &&
        demoAssets.some(a => a.id === saved.selectedId)) {
      const assets = demoAssets.map((a, i) => {
        const s = saved.assets[i];
        if (s?.id !== a.id || !Number.isFinite(s.altitude) || s.altitude < 200 ||
            s.altitude > 2000 || !Number.isFinite(s.inclination) || s.inclination < 0 ||
            s.inclination > 180 || !["待机", "成像"].includes(s.payloadMode))
          throw new Error();
        return { ...a, altitude: s.altitude, inclination: s.inclination, payloadMode: s.payloadMode, period: orbitalPeriod(s.altitude) };
      });
      return { assets, selectedId: saved.selectedId, events: saved.events.slice(0, 120) };
    }
  } catch { /* A private browser or a corrupted local sample can start fresh. */ }
  return {
    assets: demoAssets, selectedId: demoAssets[0].id,
    events: [{ id: "startup", type: "system", time: Date.now(), title: "轨道沙盘已就绪", detail: "已载入 6 颗仿真卫星" }],
  };
}
function Clock() {
  const [time, setTime] = useState(Date.now);
  useEffect(() => {
    const timer = window.setInterval(() => setTime(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  return <div className="gs-clock" aria-label="地面站 UTC 时间"><Clock3 size={15} />
    <div><small>{new Date(time).toISOString().slice(0, 10).replace(/-/g, ".")}</small>
      <b>{formatUTC(time)} <em>UTC</em></b></div></div>;
}
function Roles() {
  return <section className="gs-directory" aria-label="专业智能体角色介绍">
    <div className="gs-directory-head"><span>角色介绍 <b>{Object.keys(specialists).length}</b></span></div>
    <p className="share-role-note">这些角色负责地面工作台中的不同任务。智能体对话需在已部署的 QwenPaw 中打开。</p>
    <div className="gs-agent-grid">
      {Object.entries(specialists).map(([key, role], index) => {
        const Icon = roleIcons[index] ?? Bot;
        return <article className="gs-panel gs-agent-card" key={key}>
          <div className="gs-agent-top"><span className="gs-agent-symbol"><Icon size={23} /></span>
            <span className="gs-mode-tag">{key === "guihua" ? "GUIHUA" : "ZHIZI"}</span></div>
          <h2>{role.area}</h2><p>{role.summary}</p>
        </article>;
      })}
    </div>
  </section>;
}
function ShareApp() {
  const [tab, setTab] = useState<Tab>("overview");
  const [state, setState] = useState<State>(scenario);
  const [focusCommand, setFocusCommand] = useState(false);
  const eventSequence = useRef(0);
  const scroller = useRef<HTMLDivElement>(null);
  const selected = state.assets.find(a => a.id === state.selectedId) || state.assets[0];
  useEffect(() => {
    try { sessionStorage.setItem(cacheKey, JSON.stringify(state)); } catch { /* In-memory demo. */ }
  }, [state]);
  useEffect(() => { scroller.current?.scrollTo(0, 0); }, [tab]);
  useEffect(() => {
    if (!focusCommand || tab !== "overview") return;
    const panel = document.getElementById("gs-command-panel");
    (panel?.querySelector<HTMLElement>("textarea, .gs-result-bar button") ?? panel)?.focus({ preventScroll: true });
    panel?.scrollIntoView({ block: "nearest" });
    setFocusCommand(false);
  }, [focusCommand, tab]);
  const select = useCallback((id: string) => setState(prev => prev.selectedId === id ? prev : { ...prev, selectedId: id }), []);
  const log = useCallback((type: StationEvent["type"], title: string, detail: string) => {
    const time = Date.now();
    const event: StationEvent = { id: time.toString(36) + "-" + (++eventSequence.current).toString(36), time, type, title, detail };
    setState(prev => ({ ...prev, events: [event, ...prev.events].slice(0, 120) }));
  }, []);
  const apply = useCallback((id: string, changes: SimChanges) => setState(prev => ({
    ...prev, assets: prev.assets.map(a => a.id !== id ? a : {
      ...a, altitude: changes.altitudeKm ?? a.altitude, inclination: changes.inclinationDeg ?? a.inclination,
      payloadMode: changes.payloadMode ?? a.payloadMode, period: orbitalPeriod(changes.altitudeKm ?? a.altitude),
    }),
  })), []);
  return <div ref={scroller} className="gs-shell">
    <a className="gs-skip" href="#gs-content">跳至工作区</a>
    <header className="gs-top"><div className="gs-head-inner">
      <button className="gs-brand" onClick={() => setTab("overview")} aria-label="卫星地面工作台首页">
        <img src={universityMark} alt="浙江大学校徽" /><span><b>卫星地面工作台</b>
          <small>浙江大学 <i /> ZHEJIANG UNIVERSITY</small></span>
      </button>
      <nav className="gs-nav" aria-label="工作台导航">{sections.map(({key, label, icon: Icon}) =>
        <button key={key} className={key === tab ? "active" : ""} aria-current={key === tab ? "page" : undefined}
          onClick={() => setTab(key)}><Icon size={15}/>{label}</button>)}</nav>
      <div className="gs-controls"><button className="gs-console" onClick={() => {setTab("overview"); setFocusCommand(true);}}>
        <Terminal size={15}/>任务指令</button></div>
    </div></header>
    <main className="gs-main" id="gs-content">
      <div className="gs-page-head"><div className="gs-title"><span className="gs-online"><i/>离线演示</span>
        <h1>{tab === "overview" ? "轨道运行总览" : tab === "agents" ? "专业智能体" : "任务记录"}</h1>
      </div><Clock/></div>
      {tab === "overview" && <div className="gs-work-grid">
        <OrbitPanel assets={state.assets} selected={selected} select={select}/>
        <CommandPanel assets={state.assets} selected={selected} select={select} apply={apply}
          log={log} experts={() => setTab("agents")}/>
        <TelemetryPanel asset={selected}/><EventsPanel events={state.events} open={() => setTab("events")}/>
      </div>}
      {tab === "agents" && <Roles/>}
      {tab === "events" && <EventHistory events={state.events}/>}
      <footer className="gs-footer">
        <span><CircleDot size={12}/>本地仿真环境</span><span><Layers3 size={12}/>{state.assets.length} 颗模拟卫星</span>
        <button onClick={() => setTab("agents")}><Bot size={12}/>专业智能体角色</button>
        <span className="gs-footer-last">地球影像 · NASA Blue Marble</span>
      </footer>
    </main>
  </div>;
}
document.documentElement.style.setProperty("--share-earth", 'url("' + earthImage + '")');
createRoot(document.getElementById("app")!).render(<ShareApp/>);
