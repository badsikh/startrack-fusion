import { useEffect, useRef, useState } from "react";
import {
  Aperture,
  CalendarRange,
  Check,
  ChevronRight,
  Download,
  MapPin,
  Pause,
  Play,
  RotateCcw,
  Satellite,
  ScanLine,
  Send,
} from "lucide-react";
import { buildAuthHeaders } from "../../api/authHeaders";
import { getApiUrl } from "../../api/config";
import OrbitGlobe, {
  westLake,
  type SurfaceTarget,
  type TrackPoint,
} from "./OrbitGlobe";
import "./planning.css";

type Target = SurfaceTarget & { id: string };
type Catalog = {
  dates: string[];
  defaultDate: string;
  targets: Target[];
  source: string;
};
type Pass = {
  id: string;
  targetId: string;
  targetName: string;
  satellite: string;
  start: string;
  end: string;
  best: string;
  angle: number;
  sun: number;
  selected: boolean;
  track: TrackPoint[];
};
type Plan = {
  date: string;
  source: string;
  targets: Target[];
  windows: Pass[];
  mission: null | { revision: string; packet: object };
};
type Scenario = "accept" | "reject" | "timeout";
type Receipt = { mode: string; code: string; message: string; status: string };
const clock = (iso: string) =>
  new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Shanghai",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(new Date(iso));

async function planningRequest<T>(
  route: string,
  signal: AbortSignal,
  data?: object,
): Promise<T> {
  const response = await fetch(getApiUrl("/fusion/planning/" + route), {
    method: data ? "POST" : "GET",
    headers: {
      ...buildAuthHeaders(),
      ...(data ? { "Content-Type": "application/json" } : {}),
    },
    body: data ? JSON.stringify(data) : undefined,
    signal,
  });
  const content = response.headers.get("Content-Type");
  if (!content?.includes("application/json"))
    throw new Error("未连接到星轨规划服务，请检查融合版后端。");
  const body = await response.json();
  if (!response.ok)
    throw new Error(
      typeof body.detail === "string"
        ? body.detail
        : `规划服务返回 ${response.status}，请检查输入后重试。`,
    );
  return body;
}

function PassGlobe({ pass, target }: { pass?: Pass; target: SurfaceTarget }) {
  const [frame, setFrame] = useState(() =>
    Math.max(0, pass?.track.findIndex((p) => p.time >= pass.best) ?? 0),
  );
  const [playing, setPlaying] = useState(false);
  const [reset, setReset] = useState(0);
  const frames = pass?.track.length ?? 0;
  useEffect(() => {
    if (!playing || frames < 2) return;
    const timer = window.setInterval(
      () => setFrame((i) => Math.min(i + 1, frames - 1)),
      150,
    );
    return () => window.clearInterval(timer);
  }, [playing, frames]);
  useEffect(() => {
    if (playing && frame >= frames - 1) setPlaying(false);
  }, [frame, frames, playing]);
  return (
    <section className="gs-panel gs-plan-globe">
      <div className="gs-scene">
        <div className="gs-globe-wrap">
          <OrbitGlobe
            satellites={[]}
            selectedId=""
            onSelect={() => {}}
            time={0}
            showOrbits
            zoom={1.2}
            resetKey={reset}
            target={target}
            centerTarget
            replay={
              pass
                ? { track: pass.track, index: frame, satellite: pass.satellite }
                : undefined
            }
          />
        </div>
        <div className="gs-orbit-heading">
          <div className="gs-panel-heading">
            <Satellite size={19} />
            <h2>轨道回放</h2>
          </div>
          <span className="gs-scene-meta">
            {pass
              ? pass.satellite + " · " + pass.targetName
              : "观测目标 · " + target.name}
          </span>
        </div>
        <button
          className="gs-square gs-plan-reset"
          type="button"
          aria-label="重置目标视角"
          onClick={() => setReset((v) => v + 1)}
        >
          <RotateCcw />
        </button>
      </div>
      <div className="gs-plan-transport">
        <button
          className="gs-square"
          type="button"
          aria-label={playing ? "暂停轨道回放" : "播放轨道回放"}
          disabled={frames < 2}
          onClick={() => {
            if (frame === frames - 1) setFrame(0);
            setPlaying(!playing);
          }}
        >
          {playing ? <Pause /> : <Play />}
        </button>
        {pass && frames ? (
          <>
            <input
              type="range"
              aria-label="回放时间"
              min={0}
              max={frames - 1}
              value={frame}
              onChange={(e) => {
                setPlaying(false);
                setFrame(Number(e.target.value));
              }}
            />
            <time>
              {clock(pass.track[frame].time)} <small>北京时间</small>
            </time>
          </>
        ) : (
          <span>
            {pass
              ? "此窗口暂无可回放的轨道采样。"
              : "计算后可回放观测窗口附近的卫星轨迹。"}
          </span>
        )}
      </div>
    </section>
  );
}

function MissionActions({
  mission,
  date,
  onLog,
}: {
  mission: NonNullable<Plan["mission"]>;
  date: string;
  onLog: (s: string) => void;
}) {
  const [scenario, setScenario] = useState<Scenario>("accept");
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const pending = useRef<AbortController>();
  useEffect(() => () => pending.current?.abort(), []);
  async function submit() {
    if (pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    setBusy(true);
    setError("");
    setReceipt(null);
    try {
      const value = await planningRequest<Receipt>(
        "receipt",
        controller.signal,
        { revision: mission.revision, scenario },
      );
      setReceipt(value);
      onLog(value.message);
    } catch (ex) {
      if (!controller.signal.aborted)
        setError(ex instanceof Error ? ex.message : "未取得模拟回执。");
    } finally {
      pending.current = undefined;
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  function download() {
    const url = URL.createObjectURL(
      new Blob([JSON.stringify(mission.packet, null, 2)], {
        type: "application/json",
      }),
    );
    const a = document.createElement("a");
    a.href = url;
    a.download = "星轨成像任务-" + date + ".json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  return (
    <div className="gs-plan-mission">
      <button type="button" className="gs-plan-action" onClick={download}>
        <Download size={15} />
        下载任务 JSON
      </button>
      <label>
        回执场景{" "}
        <select
          aria-label="回执场景"
          value={scenario}
          disabled={busy}
          onChange={(e) => {
            setScenario(e.target.value as Scenario);
            setReceipt(null);
            setError("");
          }}
        >
          <option value="accept">接收</option>
          <option value="reject">拒绝</option>
          <option value="timeout">超时</option>
        </select>
      </label>
      <button
        type="button"
        className="gs-plan-action"
        onClick={submit}
        disabled={busy}
      >
        <Send size={14} />
        {busy ? "模拟中…" : "模拟上注"}
      </button>
      {receipt && (
        <p role="status">
          模拟回执 · {receipt.message} <small>{receipt.code}</small>
        </p>
      )}
      {error && (
        <p className="gs-error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}

export default function PlanningPanel({
  initialPrompt,
  log,
  active: visible,
}: {
  active: boolean;
  initialPrompt: string;
  log: (title: string, detail: string) => void;
}) {
  const [prompt, setPrompt] = useState(
    initialPrompt || "查询杭州西湖的成像窗口",
  );
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [date, setDate] = useState("");
  const [error, setError] = useState("");
  const [plan, setPlan] = useState<Plan | null>(null);
  const [current, setCurrent] = useState("");
  const [busy, setBusy] = useState(false);
  const active = useRef<AbortController>();
  useEffect(() => {
    const controller = new AbortController();
    setError("");
    planningRequest<Catalog>("catalog", controller.signal)
      .then((c) => {
        if (
          !Array.isArray(c.dates) ||
          !c.dates.includes(c.defaultDate) ||
          !Array.isArray(c.targets)
        )
          throw new Error("规划服务没有提供可用的档案日期。");
        setCatalog(c);
        setDate(c.defaultDate);
      })
      .catch((ex) => {
        if (!controller.signal.aborted)
          setError(ex instanceof Error ? ex.message : "无法读取规划目录。");
      });
    return () => {
      controller.abort();
      active.current?.abort();
    };
  }, [attempt]);
  async function compute() {
    if (!catalog || !prompt.trim() || active.current) return;
    setError("");
    setPlan(null);
    setBusy(true);
    const controller = new AbortController();
    active.current = controller;
    try {
      const p = await planningRequest<Plan>("plan", controller.signal, {
        date,
        prompt: prompt.trim(),
      });
      if (!Array.isArray(p.windows) || !Array.isArray(p.targets))
        throw new Error("服务未返回完整的规划结果。");
      setPlan(p);
      setCurrent((p.windows.find((w) => w.selected) ?? p.windows[0])?.id ?? "");
      log(
        "完成星轨窗口计算",
        p.date +
          " · " +
          p.targets.map((t) => t.name).join("、") +
          " · " +
          p.windows.length +
          " 个窗口",
      );
    } catch (ex) {
      if (!controller.signal.aborted)
        setError(ex instanceof Error ? ex.message : "计算失败，请重试。");
    } finally {
      active.current = undefined;
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  const pass = plan?.windows.find((w) => w.id === current);
  const target =
    plan?.targets.find((t) => t.id === pass?.targetId) ??
    plan?.targets[0] ??
    catalog?.targets.find((t) => prompt.includes(t.name)) ??
    catalog?.targets.find((t) => t.id === "west-lake") ??
    westLake;
  return (
    <div className="gs-plan-layout">
      {visible && (
        <PassGlobe key={pass?.id ?? target.name} pass={pass} target={target} />
      )}
      <section className="gs-panel gs-plan-request">
        <div className="gs-card-head">
          <div className="gs-panel-heading">
            <Aperture size={19} />
            <h2>观测需求</h2>
          </div>
          <span className="gs-mode-tag">星轨</span>
        </div>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void compute();
          }}
        >
          <label htmlFor="gs-plan-prompt">想观测哪里？</label>
          <textarea
            id="gs-plan-prompt"
            maxLength={400}
            value={prompt}
            disabled={busy}
            onChange={(e) => {
              setPrompt(e.target.value);
              const iso = e.target.value.match(/\d{4}-\d{2}-\d{2}/)?.[0];
              if (iso && catalog?.dates.includes(iso)) setDate(iso);
            }}
          />
          {catalog && (
            <div className="gs-plan-locations">
              {catalog.targets.slice(0, 5).map((t) => (
                <button
                  type="button"
                  key={t.id}
                  disabled={busy}
                  onClick={() => setPrompt("查询" + t.name + "的成像窗口")}
                >
                  <MapPin size={12} />
                  {t.name}
                </button>
              ))}
            </div>
          )}
          <label htmlFor="gs-plan-date">
            <CalendarRange size={14} /> 轨道档案日期 <small>北京时间</small>
          </label>
          <select
            id="gs-plan-date"
            value={date}
            disabled={!catalog || busy}
            onChange={(e) => {
              setDate(e.target.value);
              setPrompt((p) => p.replace(/\d{4}-\d{2}-\d{2}/, e.target.value));
            }}
          >
            {!catalog && <option>读取中…</option>}
            {catalog?.dates.map((v) => <option key={v}>{v}</option>)}
          </select>
          <button
            type="submit"
            className="gs-primary"
            disabled={!catalog || busy || !prompt.trim()}
          >
            <ScanLine size={16} />
            {busy ? "正在计算窗口…" : "计算成像窗口"}
          </button>
          {error && (
            <div role="alert" className="gs-error">
              {error}{" "}
              {!catalog && (
                <button
                  type="button"
                  className="gs-textbutton"
                  onClick={() => setAttempt((i) => i + 1)}
                >
                  重试
                </button>
              )}
            </div>
          )}
        </form>
      </section>
      {plan && (
        <section className="gs-panel gs-plan-results" aria-label="成像规划结果">
          <div className="gs-card-head">
            <div className="gs-panel-heading">
              <CalendarRange size={18} />
              <h2>观测窗口</h2>
            </div>
            <span className="gs-dim">
              {plan.date} · {plan.windows.length} 个窗口
            </span>
          </div>
          <p className="gs-plan-source">{plan.source} · 北京时间</p>
          {plan.windows.length ? (
            <div className="gs-plan-table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>观测目标</th>
                    <th>卫星</th>
                    <th>窗口起止</th>
                    <th>最佳时刻</th>
                    <th>排程</th>
                    <th>轨迹</th>
                  </tr>
                </thead>
                <tbody>
                  {plan.windows.map((w) => (
                    <tr
                      key={w.id}
                      className={w.id === current ? "current" : ""}
                    >
                      <td>{w.targetName}</td>
                      <td>{w.satellite}</td>
                      <td>
                        {clock(w.start)} – {clock(w.end)}
                      </td>
                      <td>{clock(w.best)}</td>
                      <td>
                        {w.selected ? (
                          <span className="gs-plan-match">
                            <Check size={13} /> 已入选
                          </span>
                        ) : (
                          "候选"
                        )}
                      </td>
                      <td>
                        <button
                          type="button"
                          aria-pressed={w.id === current}
                          onClick={() => setCurrent(w.id)}
                        >
                          {w.id === current ? "已选" : "查看"}
                          <ChevronRight size={13} />
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="gs-empty">
              这一天没有符合条件的成像窗口，可更换日期或地点再算一次。
            </p>
          )}
          {plan.mission && (
            <MissionActions
              key={plan.mission.revision}
              mission={plan.mission}
              date={plan.date}
              onLog={(s) => log("星轨模拟上注回执", s)}
            />
          )}
        </section>
      )}
    </div>
  );
}
