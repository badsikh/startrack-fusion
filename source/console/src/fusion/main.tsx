import React, { useState, useEffect, useLayoutEffect, useRef, useCallback } from "react";
import { createRoot } from "react-dom/client";
import Markdown from "react-markdown";
import type { Nodes, Root } from "hast";
import remarkGfm from "remark-gfm";
import {
  Orbit,
  Activity,
  Bot,
  FileText,
  Database,
  History,
  Plus,
  ArrowUp,
  ArrowLeft,
  Square,
  ChevronDown,
  ChevronRight,
  Download,
  LogOut,
  Satellite,
  Play,
  Pause,
  Check,
  PanelRightClose,
  PanelRightOpen,
  Loader2,
  MessageSquare,
  X,
  Trash2,
} from "lucide-react";
import OrbitGlobe from "../pages/GroundStation/OrbitGlobe";
import OrbitPanel from "../pages/GroundStation/OrbitPanel";
import { demoAssets, orbitalPeriod } from "../pages/GroundStation/stationModel";
import "../pages/GroundStation/station.css";
import "./style.css";

import {
  TaskCreator,
  ConnectionPanel,
  ArchiveSnapshots,
} from "./WorkspaceTools";

type Obj = Record<string, any>;
type Turn = {
  id: string;
  question: string;
  status: string;
  steps: Obj[];
  result?: Obj;
  task?: Obj;
  error?: string;
  created: number;
  finished?: number;
};
type WorkTab = "overview" | "chat" | "planning" | "health" | "command" | "records" | "data";
function resultTab(turn: Turn): WorkTab {
  switch (turn.result?.kind) {
    case "command": return "command";
    case "health": return "health";
    case "knowledge": return "data";
  }
  if (turn.task?.mode === "reply") return "chat";
  return turn.task?.mode || Array.isArray(turn.result?.rows) ? "planning" : "chat";
}
const tokenKey = "qwenpaw_auth_token";
const api = async (path: string, body?: Obj, method?: string) => {
  const response = await fetch("/api/" + path, {
    method: method || (body ? "POST" : "GET"),
    headers: {
      "Content-Type": "application/json",
      Authorization: "Bearer " + localStorage.getItem(tokenKey),
      "X-Agent-Id": "guihua",
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (response.status === 401) {
    window.dispatchEvent(new Event("fusion-auth-expired"));
    throw Error("登录已过期，请重新登录。");
  }
  const value = await response.json();
  if (!response.ok)
    throw Error(
      typeof value.detail === "string"
        ? value.detail
        : JSON.stringify(value.detail),
    );
  return value;
};
const st = (path: string, body?: Obj, method?: string) =>
  api("startrack/" + path, body, method);
async function download(path: string, name: string) {
  const r = await fetch("/api/startrack/" + path, {
    headers: { Authorization: "Bearer " + localStorage.getItem(tokenKey) },
  });
  if (!r.ok) throw Error("文件未能下载");
  const u = URL.createObjectURL(await r.blob());
  const a = document.createElement("a");
  a.href = u;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(u), 1000);
}
function jsonDownload(data: unknown, name: string) {
  const u = URL.createObjectURL(
    new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }),
  );
  const a = document.createElement("a");
  a.href = u;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(u), 1000);
}
const time = (t: number) =>
  new Date(t * 1000).toLocaleString("zh-CN", {
    timeZone: "Asia/Shanghai",
    hour12: false,
  });
const fmt = (n: any) =>
  typeof n === "number"
    ? Number(n.toFixed(3)).toString()
    : n == null
    ? "—"
    : String(n);
// Older saved tasks may still identify the workbench by its provider.
const workbenchLabel = (text?: string | null) =>
  (text ?? "").replace(/deepseek(?:-[a-z0-9]+(?:\.\d+)*)*(?:[ \t]*工作区)?/gi, "工作台");

function workbenchProse() {
  function rename(node: Nodes) {
    if (node.type === "text") node.value = workbenchLabel(node.value);
    else if ("children" in node) node.children.forEach(rename);
  }
  return (root: Root) => rename(root);
}

function Text({
  text,
  generated = false,
}: {
  text: string;
  generated?: boolean;
}) {
  return (
    <div className="fx-markdown">
      <Markdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={generated ? [workbenchProse] : []}
        components={{
          h1: ({ children }) => <h3>{children}</h3>,
          h2: ({ children }) => <h3>{children}</h3>,
        }}
      >
        {text}
      </Markdown>
    </div>
  );
}
function Details({
  title,
  children,
  open = false,
}: {
  title: React.ReactNode;
  children: React.ReactNode;
  open?: boolean;
}) {
  return (
    <details open={open || undefined} className="fx-details">
      <summary>
        <span>{title}</span>
        <ChevronDown size={15} />
      </summary>
      <div>{children}</div>
    </details>
  );
}
function Login({ done }: { done: () => void }) {
  const [user, U] = useState("guihua"),
    [password, P] = useState(""),
    [err, E] = useState(""),
    [busy, B] = useState(false);
  return (
    <div className="gs-shell fx-login">
      <form
        onSubmit={async (e) => {
          e.preventDefault();
          B(true);
          E("");
          try {
            const r = await api("auth/login", { username: user, password });
            localStorage.setItem(tokenKey, r.access_token || r.token);
            done();
          } catch (e) {
            E(String(e));
          } finally {
            B(false);
          }
        }}
      >
        <div className="fx-brand">
          <Orbit size={30} />
          <div>
            <h1>卫星地面工作台</h1>
            <small>STARTRACK FUSION</small>
          </div>
        </div>
        <p>规划、遥测、诊断与任务执行</p>
        <label>
          账号
          <input
            autoComplete="username"
            value={user}
            onChange={(e) => U(e.target.value)}
          />
        </label>
        <label>
          密码
          <input
            autoComplete="current-password"
            type="password"
            value={password}
            onChange={(e) => P(e.target.value)}
          />
        </label>
        {err && (
          <p role="alert" className="fx-error">
            {err}
          </p>
        )}
        <button className="fx-primary" disabled={busy}>
          {busy ? "正在登录…" : "进入工作台"}
        </button>
        <small>使用服务器现有 QwenPaw 账号</small>
      </form>
    </div>
  );
}
function Spark({ values }: { values: number[] }) {
  const valid = values.filter(Number.isFinite);
  if (!valid.length) return null;
  const lo = Math.min(...valid),
    hi = Math.max(...valid);
  const points = values
    .map(
      (n, i) =>
        `${(i * 440) / Math.max(1, values.length - 1)},${
          85 - ((n - lo) / Math.max(0.001, hi - lo)) * 70
        }`,
    )
    .join(" ");
  return (
    <svg
      viewBox="0 0 440 100"
      role="img"
      aria-label={`趋势范围 ${fmt(lo)} 至 ${fmt(hi)}`}
    >
      <line x1="0" x2="440" y1="85" y2="85" stroke="#26343f" />
      <polyline
        fill="none"
        stroke="#83e6cb"
        strokeWidth="1.8"
        points={points}
      />
    </svg>
  );
}
function HealthView({
  item,
  onError,
}: {
  item: Turn;
  onError: (s: string) => void;
}) {
  const r = item.result!;
  return (
    <>
      <div className="fx-section-head">
        <div>
          <span className="fx-eyebrow">HEALTH & TELEMETRY</span>
          <h1>{workbenchLabel(r.title)}</h1>
          <p>
            {r.source.satellite} · {r.source.label}
          </p>
        </div>
        <span
          className={"fx-tag " + (r.source.kind === "synthetic" ? "gold" : "")}
        >
          {r.source.kind === "synthetic"
            ? "模拟数据"
            : r.source.kind === "uploaded"
            ? "导入遥测"
            : "历史数据"}
        </span>
      </div>
      <div className="fx-source">
        <Database size={17} />
        <div>
          <b>
            {r.source.start} — {r.source.end}
          </b>
          <p>
            北京时间 · {r.source.samples} 个时间点 · {r.dataColumns} 个数据列
          </p>
          <small>{r.source.warning}</small>
        </div>
      </div>
      <div className="fx-stats">
        <article>
          <small>具备评价条件的覆盖率</small>
          <strong>{fmt(r.health.coverage_ratio)}%</strong>
        </article>
        <article>
          <small>异常样本涉及的指标</small>
          <strong>{r.metrics.filter((m: Obj) => m.abnormal > 0).length}</strong>
        </article>
        <article>
          <small>缺少判据或样本的指标</small>
          <strong>
            {r.metrics.filter((m: Obj) => m.status === "未评价").length}
          </strong>
        </article>
      </div>
      <>
        {r.qualityGate && (
          <Details title="专业判读的证据条件">
            <p>
              {r.qualityGate.passed
                ? "已满足原包质量门禁；仍受数据来源与判据适用范围限制。"
                : r.qualityGate.reasons.join(" ")}
            </p>
            <p>
              请求时段覆盖率：{fmt(r.qualityGate.time_coverage)}
              %；已审定关键指标覆盖率：{fmt(r.qualityGate.key_metric_coverage)}
              %。
            </p>
          </Details>
        )}
      </>
      <div className="fx-chart-grid">
        {r.charts.map((c: Obj) => (
          <article className="gs-panel fx-chart" key={c.code}>
            <header>
              <b>{c.name}</b>
              <code>{c.code}</code>
            </header>
            <Spark values={c.values} />
            <div>
              <small>{c.times[0]}</small>
              <span>
                {fmt(c.min)} ～ {fmt(c.max)}
              </span>
              <small>{c.times.at(-1)}</small>
            </div>
          </article>
        ))}
      </div>
      {r.limitations?.length > 0 && (
        <div className="fx-note">{r.limitations.join(" ")}</div>
      )}
      <section className="gs-panel fx-report">
        <h2>诊断与建议</h2>
        <Text text={r.text} generated />
        <div className="fx-actions">
          {(r.report_files || []).map((f: string) => (
            <button
              key={f}
              onClick={() =>
                download(`turns/${item.id}/reports/${f}`, f).catch((e) =>
                  onError(e.message),
                )
              }
            >
              <Download size={14} />
              {f}
            </button>
          ))}
        </div>
      </section>
      <section className="gs-panel fx-report">
        <h2>遥测判据与统计</h2>
        <div className="fx-table-wrap">
          <table>
            <thead>
              <tr>
                <th>参数</th>
                <th>名称</th>
                <th>最小 / 最大</th>
                <th>异常样本</th>
                <th>判读</th>
                <th>判据来源</th>
              </tr>
            </thead>
            <tbody>
              {r.metrics.map((m: Obj) => (
                <tr key={m.code}>
                  <td>
                    <code>{m.code}</code>
                  </td>
                  <td>{m.name}</td>
                  <td>
                    {fmt(m.min)} / {fmt(m.max)}
                  </td>
                  <td>{m.abnormal}</td>
                  <td className={m.abnormal ? "fx-warn" : ""}>{m.status}</td>
                  <td>{m.rule || "未配置"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      <Details title="计算方法与原始算法结果">
        <p>{r.algorithm}</p>
        <p>
          配置 {r.config} · SHA-256 {r.configSha256}
        </p>
        <pre>{JSON.stringify(r.raw, null, 2)}</pre>
      </Details>
    </>
  );
}
function Replay({ item, focus }: { item: Turn; focus: number }) {
  const [data, D] = useState<Obj | null>(null),
    [error, E] = useState(""),
    [index, I] = useState(0),
    [playing, P] = useState(false),
    [sat, S] = useState("");
  const row = item.result?.rows?.[focus];
  useEffect(() => {
    let alive = true;
    D(null);
    E("");
    st(`turns/${item.id}/scene`)
      .then((d) => {
        if (alive) {
          if (row?.sec) {
            const keep = d.times
              .map((t: number, i: number) =>
                Math.abs(t - row.sec) <= 1200 ? i : -1,
              )
              .filter((i: number) => i >= 0);
            if (keep.length > 1) {
              d = {
                ...d,
                times: keep.map((i: number) => d.times[i]),
                tracks: Object.fromEntries(
                  Object.entries(d.tracks).map(([s, v]) => [
                    s,
                    keep.map((i: number) => (v as number[][])[i]),
                  ]),
                ),
              };
            }
          }
          D(d);
          const s = row?.sat || Object.keys(d.tracks)[0];
          S(s);
          I(
            Math.max(
              0,
              d.times.findIndex((t: number) => t >= (row?.sec || d.begin)),
            ),
          );
        }
      })
      .catch((e) => alive && E(e.message));
    return () => {
      alive = false;
    };
  }, [item.id, focus]);
  useEffect(() => {
    if (!playing || !data) return;
    const t = setInterval(
      () =>
        I((i) => {
          if (i >= data.times.length - 1) {
            P(false);
            return i;
          }
          return i + 1;
        }),
      80,
    );
    return () => clearInterval(t);
  }, [playing, data]);
  const track =
    data && sat
      ? data.times.map((t: number, i: number) => ({
          time: new Date(t * 1000).toISOString(),
          lat: data.tracks[sat][i][0],
          lon: data.tracks[sat][i][1],
          altKm: data.tracks[sat][i][2],
        }))
      : [];
  const target = item.result?.points?.find((p: any) => p[0] === row?.target);
  return (
    <section className="gs-panel fx-replay">
      <header>
        <div>
          <Orbit size={17} />
          <b>规划轨道回放</b>
        </div>
        <span className="fx-tag">
          {item.task?.source?.type === "public"
            ? "公开轨道预报"
            : "归档轨道计算"}
        </span>
      </header>
      <div className="fx-replay-globe">
        {data && track.length ? (
          <OrbitGlobe
            satellites={[]}
            selectedId=""
            onSelect={() => {}}
            time={0}
            showOrbits
            zoom={1.05}
            resetKey={focus}
            target={
              target
                ? { name: target[0], lat: target[1], lon: target[2] }
                : undefined
            }
            centerTarget={!!target}
            replay={{ track, index, satellite: sat }}
          />
        ) : (
          <p>{error || "正在计算三维轨迹…"}</p>
        )}
      </div>
      {data && (
        <div className="fx-playback">
          <button
            aria-label={playing ? "暂停回放" : "播放回放"}
            onClick={() => P(!playing)}
          >
            {playing ? <Pause size={16} /> : <Play size={16} />}
          </button>
          <select
            aria-label="回放卫星"
            value={sat}
            onChange={(e) => S(e.target.value)}
          >
            {Object.keys(data.tracks).map((s) => (
              <option key={s}>{s}</option>
            ))}
          </select>
          <input
            aria-label="回放时间"
            type="range"
            min="0"
            max={data.times.length - 1}
            value={index}
            onChange={(e) => {
              I(+e.target.value);
              P(false);
            }}
          />
          <time>{time(data.times[index])}</time>
        </div>
      )}
    </section>
  );
}
function Mission({
  item,
  onError,
  onUpdate,
}: {
  item: Turn;
  onError: (s: string) => void;
  onUpdate: () => void;
}) {
  const isSim = item.result?.kind === "command";
  const [review, R] = useState<Obj | null>(isSim ? item.result! : null),
    [receipts, H] = useState<Obj[]>([]),
    [confirm, C] = useState(false),
    [scenario, S] = useState("accept"),
    [busy, B] = useState(false);
  const [error, E] = useState("");
  const [readiness, Readiness] = useState<Obj | null>(null);
  useEffect(() => {
    st(`turns/${item.id}/readiness`)
      .then(Readiness)
      .catch((e) => E(String(e)));
  }, [item.id]);
  const load = useCallback(async () => {
    try {
      if (isSim) {
        const all = await st("fusion/receipts");
        H(all.filter((x: Obj) => x.turn === item.id));
      } else {
        const [r, h] = await Promise.all([
          st(`turns/${item.id}/mission`),
          st(`turns/${item.id}/submissions`),
        ]);
        R(r);
        H(h);
      }
    } catch (e) {
      E(String(e));
    }
  }, [item.id, isSim]);
  useEffect(() => {
    load();
  }, [load]);
  useEffect(() => {
    if (!receipts.some((r) => ["submitted", "validating"].includes(r.status)))
      return;
    const t = setInterval(load, 1000);
    return () => clearInterval(t);
  }, [receipts, load]);
  async function submit() {
    B(true);
    try {
      await st(`turns/${item.id}/` + (isSim ? "simulation" : "submissions"), {
        id: crypto.randomUUID(),
        revision: review!.revision,
        confirmed: true,
        scenario,
        mode: "simulation",
      });
      C(false);
      await load();
      onUpdate();
    } catch (e) {
      onError(String(e));
    } finally {
      B(false);
    }
  }
  return (
    <section className="gs-panel fx-report">
      <h2>{isSim ? "沙盘控制指令" : "成像任务指令"}</h2>
      <p className="fx-muted">人工确认后提交至本机模拟端 · 回执持久保存</p>
      {error && <p className="fx-error">{workbenchLabel(error)}</p>}
      {readiness && (
        <Details title="任务执行条件核对" open>
          <div className="fx-readiness">
            {readiness.checks.map((c: Obj) => (
              <div key={c.name}>
                <span
                  className={
                    "fx-tag " +
                    (["computed", "linked"].includes(c.status) ? "" : "gold")
                  }
                >
                  {c.name}
                </span>
                <p>{c.detail}</p>
              </div>
            ))}
          </div>
        </Details>
      )}
      {review && (
        <>
          <Details title="核对任务 JSON">
            <pre>{JSON.stringify(review.packet, null, 2)}</pre>
          </Details>
          <div className="fx-actions">
            <button onClick={() => jsonDownload(review.packet, "mission.json")}>
              <Download size={15} />
              下载任务
            </button>
            <select
              aria-label="模拟回执场景"
              value={scenario}
              onChange={(e) => S(e.target.value)}
            >
              <option value="accept">模拟成功</option>
              <option value="reject">模拟拒绝</option>
              <option value="timeout">模拟超时</option>
            </select>
          </div>
          {review.superseded ? (
            <p className="fx-warn">该方案已有后续版本，请提交最新方案。</p>
          ) : (
            <>
              <label className="fx-confirm">
                <input
                  type="checkbox"
                  checked={confirm}
                  onChange={(e) => C(e.target.checked)}
                />
                我已核对卫星、动作、时刻与参数，确认仅执行仿真
              </label>
              <button
                className="fx-primary"
                disabled={!confirm || busy || (isSim && !!receipts.length)}
                onClick={submit}
              >
                {busy ? "正在提交…" : "确认仿真上注"}
              </button>
            </>
          )}
        </>
      )}
      {receipts.map((r) => (
        <div className="fx-receipt" key={r.id}>
          <header>
            <b>
              {(
                {
                  accepted: "执行成功",
                  rejected: "已拒绝",
                  unknown: "状态未知",
                  submitted: "已提交",
                  validating: "正在校验",
                } as Obj
              )[r.status] || r.status}
            </b>
            <span className="fx-tag">模拟回执</span>
          </header>
          <p>
            {r.message ||
              r.receipts?.at(-1)?.message ||
              r.events?.at(-1)?.message}
          </p>
          <code>{r.id}</code>
          <button onClick={() => jsonDownload(r, "receipt.json")}>
            <Download size={13} />
            导出回执
          </button>
        </div>
      ))}
    </section>
  );
}
const columns: Obj = {
  sat: "卫星",
  id: "NORAD",
  role: "角色",
  target: "目标",
  start: "窗口开始",
  end: "窗口结束",
  best: "推荐时刻",
  angle: "离轴角 °",
  sun: "太阳高度 °",
  lat: "纬度",
  lon: "经度",
  alt: "高度",
  time: "时刻",
  height: "高度",
};
function PlanView({
  item,
  onError,
  onUpdate,
}: {
  item: Turn;
  onError: (s: string) => void;
  onUpdate: () => void;
}) {
  const [focus, F] = useState(item.result?.selected?.[0] || 0);
  const r = item.result || {},
    rows = r.rows || [];
  const keys = Object.keys(rows[0] || {}).filter((k) => columns[k]);
  const orbital = ["plan", "windows", "track", "position", "discover"].includes(
    item.task?.mode || "",
  );
  return (
    <>
      <div className="fx-section-head">
        <div>
          <span className="fx-eyebrow">IMAGING & SCHEDULING</span>
          <h1>星轨任务规划</h1>
          <p>{item.question}</p>
        </div>
        <button
          onClick={() =>
            jsonDownload({ task: item.task, result: r }, "planning-result.json")
          }
        >
          <Download size={16} />
          导出结果
        </button>
      </div>
      {orbital && <Replay key={item.id} item={item} focus={focus} />}
      <section className="gs-panel fx-report">
        <div className="fx-card-title">
          <h2>
            {item.task?.mode === "members" ? "星座成员" : "候选与排程结果"}
          </h2>
          <span>
            {rows.length} 条结果 · {r.selected?.length || 0} 条入选
          </span>
        </div>
        <div className="fx-table-wrap">
          <table>
            <thead>
              <tr>
                {keys.map((k) => (
                  <th key={k}>{columns[k]}</th>
                ))}
                {orbital && <th>排程</th>}
              </tr>
            </thead>
            <tbody>
              {rows.slice(0, 500).map((row: Obj, i: number) => (
                <tr
                  key={i}
                  className={i === focus ? "chosen" : ""}
                  onClick={() => F(i)}
                >
                  {keys.map((k) => (
                    <td key={k}>
                      {k === "best" ? (
                        <button onClick={() => F(i)}>{row[k]}</button>
                      ) : (
                        fmt(row[k])
                      )}
                    </td>
                  ))}
                  {orbital && (
                    <td>
                      {r.selected?.includes(i) ? (
                        <span className="fx-tag">
                          <Check size={12} />
                          已选
                        </span>
                      ) : (
                        "候选"
                      )}
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {!rows.length && (
          <p className="fx-muted">
            本轮未产生符合条件的窗口。可检查数据覆盖和约束。
          </p>
        )}
        {r.text && <Text text={r.text} generated />}
      </section>
      {r.selected?.length > 0 && item.task?.mode === "plan" && (
        <Mission item={item} onError={onError} onUpdate={onUpdate} />
      )}
      <div className="fx-note">
        规划时刻来自轨道计算。历史或模拟遥测不等于当前载荷、天气和任务占用状态，未接入的执行条件仍需核验。
      </div>
      <Details title="任务条件、数据来源与未入选原因">
        <pre>
          {JSON.stringify(
            {
              task: item.task,
              rejected: r.rejected,
              points: r.points,
              heights: r.heights,
              pointSources: r.pointSources,
            },
            null,
            2,
          )}
        </pre>
      </Details>
      <Details title="完整工具输出">
        <pre>{JSON.stringify(r, null, 2)}</pre>
      </Details>
    </>
  );
}
const tabs = [
  ["overview", "任务工作区", Orbit],
  ["records", "任务档案", History],
  ["data", "数据与接入", Database],
] as const;
function App() {
  const [signed, Auth] = useState(!!localStorage.getItem(tokenKey)),
    [view, setView] = useState<{ tab: WorkTab; active: Turn | null }>({ tab: "overview", active: null }),
    [catalog, Catalog] = useState<Obj | null>(null),
    [coverage, Coverage] = useState<Obj | null>(null),
    [sid, Sid] = useState(
      () => localStorage.getItem("fusion_conversation") || crypto.randomUUID(),
    ),
    [turns, Turns] = useState<Turn[]>([]),
    [history, HistoryList] = useState<Obj[]>([]),
    [prompt, Prompt] = useState(""),
    [agent, Agent] = useState("auto"),
    [source, Source] = useState("archive"),
    [scenario, Scenario] = useState("anomaly"),
    [assets, Assets] = useState(demoAssets),
    [selected, Selected] = useState("TS-1"),
    [error, ErrorMsg] = useState(""),
    [historyOpen, HistoryOpen] = useState(false),
    [showChat, ShowChat] = useState(true),
    [sending, Sending] = useState(false),
    [filter, Filter] = useState(""),
    [allReceipts, AllReceipts] = useState<Obj[]>([]),
    [datasets, Datasets] = useState<Obj[]>([]),
    [uploading, Uploading] = useState(false),
    [uploadSat, UploadSat] = useState("SCS-01-01"),
    [inventory, Inventory] = useState<Obj | null>(null),
    [experience, Experience] = useState<Obj | null>(null),
    [reviewing, Reviewing] = useState(false),
    [connected, Connected] = useState(false),
    [searchQuery, SearchQuery] = useState(""),
    [searchResult, SearchResult] = useState<Obj | null>(null),
    [searching, Searching] = useState(false);
  const scroll = useRef<HTMLDivElement>(null),
    input = useRef<HTMLTextAreaElement>(null),
    workspace = useRef<HTMLElement>(null),
    body = useRef<HTMLDivElement>(null),
    homeButton = useRef<HTMLButtonElement>(null),
    knowledgeResult = useRef<HTMLElement>(null),
    pendingFocus = useRef(false),
    autoOpen = useRef<string | null>(null),
    currentSid = useRef(sid);
  const { tab, active } = view;
  const section = tab === "records" || tab === "data" ? tab : "overview";
  const navigate = useCallback((destination: WorkTab, item: Turn | null = null) => {
    autoOpen.current = null;
    pendingFocus.current = true;
    HistoryOpen(false);
    if (destination === "chat") ShowChat(true);
    setView({ tab: destination, active: item });
  }, []);
  useLayoutEffect(() => {
    if (!pendingFocus.current) return;
    if (tab === "chat") {
      const turn = active ?? turns.at(-1);
      const target = turn && document.getElementById("fx-turn-" + turn.id);
      if (!target) {
        scroll.current?.scrollIntoView({ block: "nearest" });
        return;
      }
      target.focus({ preventScroll: true });
      target.scrollIntoView({ block: "start" });
    } else if (tab === "data" && active && knowledgeResult.current) {
      knowledgeResult.current.focus({ preventScroll: true });
      knowledgeResult.current.scrollIntoView({ block: "start" });
    } else {
      body.current?.scrollTo(0, 0);
      workspace.current?.scrollTo(0, 0);
      if (tab === "overview") homeButton.current?.focus({ preventScroll: true });
    }
    pendingFocus.current = false;
  }, [view, turns, showChat]);
  const busy = sending || turns.at(-1)?.status === "running";
  const trackedAsset =
    assets.find((asset) => asset.id === selected) ?? assets[0];
  const reportError = useCallback(
    (s: string) => ErrorMsg(s.replace(/^Error: /, "")),
    [],
  );
  const refreshSimulation = useCallback(() => {
    st("fusion/simulation")
      .then((s) =>
        Assets(
          s.assets.length
            ? s.assets.map((a: Obj) => ({
                ...a,
                period: orbitalPeriod(a.altitude),
              }))
            : demoAssets,
        ),
      )
      .catch((e) => reportError(e.message));
    st("fusion/receipts")
      .then(AllReceipts)
      .catch((e) => reportError(e.message));
  }, [reportError]);
  useEffect(() => {
    const expired = () => Auth(false);
    window.addEventListener("fusion-auth-expired", expired);
    return () => window.removeEventListener("fusion-auth-expired", expired);
  }, []);
  useEffect(() => {
    if (!signed) return;
    let alive = true;
    const ping = () =>
      fetch("/api/auth/status", { cache: "no-store" })
        .then((r) => {
          if (alive) Connected(r.ok);
        })
        .catch(() => {
          if (alive) Connected(false);
        });
    ping();
    const t = setInterval(ping, 30000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [signed]);
  const reloadHistory = useCallback(
    () =>
      st("conversations")
        .then(HistoryList)
        .catch((e) => reportError(e.message)),
    [reportError],
  );
  useEffect(() => {
    if (!signed) return;
    st("fusion/catalog")
      .then((value) => {
        Catalog(value);
        Source((current) =>
          current === "archive" && value.defaultDataSource === "synthetic"
            ? "synthetic"
            : current,
        );
      })
      .catch((e) => reportError(e.message));
    st("coverage")
      .then(Coverage)
      .catch((e) => reportError(e.message));
    reloadHistory();
    refreshSimulation();
    st("fusion/datasets")
      .then(Datasets)
      .catch((e) => reportError(e.message));
    st("fusion/inventory")
      .then(Inventory)
      .catch((e) => reportError(e.message));
  }, [signed, reloadHistory, refreshSimulation]);
  useEffect(() => {
    if (!signed) return;
    localStorage.setItem("fusion_conversation", sid);
    let live = true;
    const refresh = () =>
      st("conversations/" + sid)
        .then((items) => {
          if (live && currentSid.current === sid) Turns((current) => [
            ...items,
            ...current.filter((turn) => !items.some((item: Turn) => item.id === turn.id)),
          ]);
        })
        .catch((e) => live && reportError(e.message));
    refresh();
    return () => {
      live = false;
    };
  }, [sid, signed, reportError]);
  const runningKey =
    turns.at(-1)?.status === "running" ? turns.at(-1)?.id : undefined;
  useEffect(() => {
    if (!runningKey) return;
    let live = true;
    const refresh = () =>
      st("turns/" + runningKey)
        .then((t) => {
          if (live) Turns((p) => p.map((x) => (x.id === t.id ? t : x)));
        })
        .catch((e) => live && reportError(e.message));
    const timer = setInterval(refresh, 1200);
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, [runningKey, reportError]);
  useEffect(() => {
    const latest = turns.at(-1);
    if (latest?.status === "done" && autoOpen.current === latest.id) {
      const destination = resultTab(latest);
      autoOpen.current = null;
      if (destination === "health") {
        if (latest.task?.source) Source(latest.task.source);
        if (latest.task?.scenario) Scenario(latest.task.scenario);
      }
      if (destination !== "chat") navigate(destination, latest);
      reloadHistory();
    }
    if (scroll.current && tab !== "chat") {
      const s = scroll.current;
      if (s.scrollHeight - s.scrollTop - s.clientHeight < 400)
        s.scrollTop = s.scrollHeight;
    }
  }, [turns, reloadHistory, navigate, tab]);
  const selectConversation = (id: string) => {
    if (currentSid.current !== id) {
      currentSid.current = id;
      Turns([]);
      Sid(id);
    }
  };
  const newChat = () => {
    selectConversation(crypto.randomUUID());
    navigate("overview");
    Prompt("");
  };
  const openHistory = (id: string) => {
    selectConversation(id);
    navigate("chat");
  };
  const showResult = (item: Turn) => {
    navigate(resultTab(item), item);
  };
  async function send(override?: string, forceAgent?: string) {
    const text = override ?? prompt;
    if (!text.trim() || busy) return;
    const id = crypto.randomUUID();
    autoOpen.current = id;
    Sending(true);
    Prompt("");
    try {
      const item = await st("conversations/" + sid, {
        id,
        question: text,
        parent: turns.at(-1)?.id || null,
        agent: forceAgent || agent,
        data_source: source,
        scenario,
        sim_asset: trackedAsset.id,
      });
      reloadHistory();
      if (currentSid.current !== sid) return;
      Turns((p) => [...p.filter((t) => t.id !== item.id), item]);
      setTimeout(
        () =>
          scroll.current?.scrollTo({
            top: scroll.current.scrollHeight,
            behavior: "smooth",
          }),
        50,
      );
    } catch (e) {
      if (currentSid.current !== sid) return;
      Prompt(text);
      reportError(String(e));
    } finally {
      Sending(false);
    }
  }
  async function upload(file: File) {
    Uploading(true);
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("satellite", uploadSat);
      const r = await fetch("/api/startrack/fusion/datasets", {
        method: "POST",
        headers: { Authorization: "Bearer " + localStorage.getItem(tokenKey) },
        body: form,
      });
      const d = await r.json();
      if (!r.ok) throw Error(d.detail || "导入失败");
      Datasets((p) => [d, ...p]);
      Source("upload:" + d.id);
    } catch (e) {
      reportError(String(e));
    } finally {
      Uploading(false);
    }
  }
  const focusedHealth =
    active?.result?.kind === "health"
      ? active
      : [...turns].reverse().find((t) => t.result?.kind === "health");
  const focusedPlan = active && resultTab(active) === "planning"
    ? active
    : [...turns].reverse().find((t) => t.status === "done" && resultTab(t) === "planning");
  const docDownload = (id: string, name: string) =>
    download("fusion/documents/" + id, name).catch((e) =>
      reportError(e.message),
    );
  if (!signed) return <Login done={() => Auth(true)} />;
  return (
    <div className="gs-shell fx-app">
      <header className="fx-top">
        <div className="fx-brand">
          <Orbit size={29} />
          <div>
            <b>卫星地面工作台</b>
            <small>STARTRACK FUSION</small>
          </div>
        </div>
        <nav aria-label="主导航">
          {tabs.map(([id, label, Icon]) => (
            <button
              key={id}
              ref={id === "overview" ? homeButton : undefined}
              className={section === id ? "active" : ""}
              onClick={() => navigate(id)}
              aria-current={tab === id ? "page" : undefined}
            >
              {id === "overview" && tab !== "overview" ? (
                <><ArrowLeft size={16} />返回首页</>
              ) : (
                <><Icon size={16} />{label}</>
              )}
            </button>
          ))}
        </nav>
        <div className="fx-user">
          <span className="fx-status fx-hide-mobile">
            {connected ? "服务器已连接" : "正在连接服务器"}
          </span>
          <button
            aria-label={showChat ? "收起对话面板" : "展开对话面板"}
            onClick={() => {
              if (showChat && tab === "chat") navigate("overview");
              ShowChat(!showChat);
            }}
          >
            {showChat ? (
              <PanelRightClose size={17} />
            ) : (
              <PanelRightOpen size={17} />
            )}
          </button>
          <button
            aria-label="退出登录"
            onClick={() => {
              localStorage.removeItem(tokenKey);
              Auth(false);
            }}
          >
            <LogOut size={15} />
          </button>
        </div>
      </header>
      {error && (
        <div role="alert" className="fx-error fx-alert">
          {workbenchLabel(error)}
          <button aria-label="关闭提示" onClick={() => ErrorMsg("")}>
            <X size={15} />
          </button>
        </div>
      )}
      <div className="fx-body" ref={body}>
        <main className="fx-workspace" ref={workspace}>
          {section === "overview" && (
            <>
              <div className="fx-taskbar">
                <div>
                  <span className="fx-eyebrow">MISSION WORKSPACE</span>
                  <b>{turns[0]?.question || "新任务"}</b>
                </div>
                <button onClick={newChat}>
                  <Plus size={14} />
                  新建任务
                </button>
                {turns.length > 0 && (
                  <button
                    disabled={busy}
                    onClick={() =>
                      download(
                        "conversations/" + sid + "/bundle",
                        "startrack-task.zip",
                      ).catch((e) => reportError(e.message))
                    }
                  >
                    <Download size={14} />
                    导出任务包
                  </button>
                )}
              </div>
              <div className="fx-worknav">
                {([
                  ["overview", "态势与执行"],
                  ["planning", "规划结果"],
                  ["health", "诊断报告"],
                ] as const).map(([id, label]) => (
                  <button
                    key={id}
                    className={(tab === "chat" ? "overview" : tab) === id ? "active" : ""}
                    onClick={() => navigate(id)}
                  >
                    {label}
                  </button>
                ))}
                <span>
                  {turns.filter((t) => t.status === "done").length} 项已完成 ·{" "}
                  {busy ? "正在处理" : "结果自动归档"}
                </span>
              </div>
            </>
          )}
          {(tab === "overview" || tab === "chat") && (
            <div className="fx-overview">
              <OrbitPanel
                assets={assets}
                selected={trackedAsset}
                select={Selected}
                initialZoom={1.3}
              />
              <Details title="创建任务 · 规划 / 诊断 / 轨迹 / 指令">
                <TaskCreator
                  catalog={catalog}
                  coverage={coverage}
                  datasets={datasets}
                  source={source}
                  setSource={Source}
                  busy={!!busy}
                  onRun={(q) => {
                    ShowChat(true);
                    send(q, "auto");
                  }}
                />
              </Details>

              {turns.length > 0 && (
                <section className="gs-panel fx-report">
                  <div className="fx-card-title">
                    <h2>任务进展与交付物</h2>
                    <span>需求 → 数据 → 分析 → 审核 → 归档</span>
                  </div>
                  <div className="fx-mission-items">
                    {turns.map((t) => (
                      <button
                        key={t.id}
                        disabled={t.status !== "done"}
                        onClick={() => showResult(t)}
                      >
                        <span>
                          {t.status === "done" ? (
                            <Check size={15} />
                          ) : t.status === "running" ? (
                            <Loader2 size={15} />
                          ) : (
                            <X size={15} />
                          )}
                        </span>
                        <div>
                          <b>{workbenchLabel(t.result?.title) || t.question}</b>
                          <small>
                            {t.result?.source?.label ||
                              workbenchLabel(t.error) ||
                              (t.status === "running"
                                ? "工具正在执行"
                                : t.result?.kind === "command"
                                ? "指令草案待核对"
                                : resultTab(t) === "planning"
                                ? "轨道与任务计算"
                                : "任务答复")}
                          </small>
                        </div>
                        <ChevronRight size={14} />
                      </button>
                    ))}
                  </div>
                </section>
              )}
              {allReceipts.length > 0 && (
                <Details title="最近的仿真执行回执">
                  {allReceipts.slice(0, 4).map((r) => (
                    <div className="fx-list-item" key={r.id}>
                      <div>
                        <b>
                          {r.packet.asset} · {r.packet.command} →{" "}
                          {String(r.packet.value)}
                        </b>
                        <small>
                          {time(r.time)} · {r.message}
                        </small>
                      </div>
                    </div>
                  ))}
                </Details>
              )}
            </div>
          )}
          {tab === "command" && active && (
            <Mission
              key={active.id}
              item={active}
              onError={reportError}
              onUpdate={refreshSimulation}
            />
          )}
          {tab === "planning" &&
            (focusedPlan ? (
              <PlanView
                key={focusedPlan.id}
                item={focusedPlan}
                onError={reportError}
                onUpdate={refreshSimulation}
              />
            ) : (
              <>
                <div className="fx-section-head">
                  <div>
                    <span className="fx-eyebrow">IMAGING & SCHEDULING</span>
                    <h1>星轨任务规划</h1>
                    <p>SCS-01 星座 · 10 颗成像星 · 轨道计算与多轮约束调整</p>
                  </div>
                </div>
                <div className="fx-empty">
                  <Satellite size={36} />
                  <h2>把观测需求变成可审核的方案</h2>
                  <p>
                    在右侧输入地点、日期和约束。计算完成后，这里会显示候选窗口、推荐卫星、三维回放和任务指令。
                  </p>
                </div>
                <Details title="可查询日期与数据含义" open>
                  <p>
                    归档可用日期：
                    {Object.keys(coverage?.archives || {}).join("、") ||
                      "正在读取"}
                  </p>
                  <p>
                    公开轨道有效日期：
                    {coverage?.public?.days?.join("、") ||
                      "当前没有通过验证的公开数据"}
                  </p>
                  <p>
                    历史轨道用于复现当日观测几何；公开轨道仅在有效范围内传播，不能替代实际天气、载荷和任务占用信息。
                  </p>
                </Details>
              </>
            ))}
          {tab === "health" &&
            (focusedHealth ? (
              <HealthView item={focusedHealth} onError={reportError} />
            ) : (
              <>
                <div className="fx-section-head">
                  <div>
                    <span className="fx-eyebrow">HEALTH & TELEMETRY</span>
                    <h1>遥测与健康诊断</h1>
                    <p>甘德数据提供 · 原包分析算法 · 太乙诊断 · 李斯报告</p>
                  </div>
                </div>
                <div className="fx-empty">
                  <Activity size={36} />
                  <h2>从数据出发的专业分析</h2>
                  <p>
                    在右侧选定历史或模拟遥测，再输入要评估的分系统。完成后会展示趋势、判据、异常和可下载报告。
                  </p>
                </div>
                <div className="fx-cards" style={{ marginTop: 18 }}>
                  {catalog?.datasets?.map((d: Obj) => (
                    <article className="gs-panel fx-card" key={d.id}>
                      <Database size={23} />
                      <h2>{d.name}</h2>
                      <p>{d.range}</p>
                      <p>{d.note}</p>
                      <button onClick={() => Source(d.id)}>
                        {source === d.id ? "已选数据源" : "选择此数据源"}
                      </button>
                    </article>
                  ))}
                </div>
              </>
            ))}
          {tab === "records" && (
            <>
              <div className="fx-section-head">
                <div>
                  <span className="fx-eyebrow">MISSION HISTORY</span>
                  <h1>任务档案</h1>
                  <p>服务器持久保存会话、计算结果、报告和仿真回执</p>
                </div>
                <button onClick={reloadHistory}>刷新记录</button>
              </div>
              <section className="gs-panel">
                {history.map((h) => (
                  <div className="fx-list-item" key={h.sid}>
                    <MessageSquare size={18} />
                    <div>
                      <b>{h.title}</b>
                      <small>{time(h.time)}</small>
                    </div>
                    <button onClick={() => openHistory(h.sid)}>
                      打开会话
                      <ChevronRight size={14} />
                    </button>
                    <button
                      aria-label={"删除会话 " + h.title}
                      onClick={async () => {
                        if (
                          !window.confirm(
                            "删除此会话及其报告、回执？此操作不可恢复。",
                          )
                        )
                          return;
                        try {
                          await st(
                            "conversations/" + h.sid,
                            undefined,
                            "DELETE",
                          );
                          if (h.sid === sid) newChat();
                          reloadHistory();
                          refreshSimulation();
                        } catch (e) {
                          reportError(String(e));
                        }
                      }}
                    >
                      <Trash2 size={14} />
                    </button>
                  </div>
                ))}
                {!history.length && <p className="fx-empty">还没有任务记录</p>}
              </section>
              {turns.length > 0 && (
                <section className="gs-panel fx-report">
                  <div className="fx-card-title">
                    <h2>当前任务的交付物</h2>
                    <button
                      disabled={busy}
                      onClick={() =>
                        download(
                          "conversations/" + sid + "/bundle",
                          "startrack-task.zip",
                        ).catch((e) => reportError(e.message))
                      }
                    >
                      <Download size={14} />
                      导出完整任务包
                    </button>
                  </div>
                  {turns.map((t) => (
                    <div className="fx-list-item" key={t.id}>
                      <div>
                        <b>{t.question}</b>
                        <small>
                          {t.status} · {time(t.created)}
                        </small>
                      </div>
                      <button
                        disabled={t.status !== "done"}
                        onClick={() => showResult(t)}
                      >
                        查看结果
                      </button>
                    </div>
                  ))}
                </section>
              )}
            </>
          )}
          {tab === "data" && (
            <>
              <div className="fx-section-head">
                <div>
                  <span className="fx-eyebrow">DATA & PROVENANCE</span>
                  <h1>数据与接入</h1>
                  <p>管理分析数据与外部连接，查阅专业资料和功能来源</p>
                </div>
              </div>
              <ArchiveSnapshots
                request={st}
                onError={reportError}
                onImported={(d) => {
                  Datasets((p) => [d, ...p.filter((x) => x.id !== d.id)]);
                  Source("upload:" + d.id);
                }}
              />
              <ConnectionPanel
                request={st}
                onError={reportError}
                onImported={(d) => {
                  Datasets((p) => [d, ...p]);
                  Source("upload:" + d.id);
                }}
              />
              <section className="gs-panel fx-report">
                <h2>分析数据集</h2>
                <p className="fx-muted">
                  上传已解码 CSV 或 Excel
                  后，右侧对话可以直接调用原包分析算法。宽表使用 timestamp 与
                  TMD019 等遥测代号；长表使用 timestamp、param_code、value，可附
                  param_name。Excel
                  读取第一张工作表。时间默认北京时间，数值单位应与原包参数定义一致。
                </p>
                <div className="fx-actions">
                  <select
                    aria-label="导入数据的卫星"
                    value={uploadSat}
                    onChange={(e) => UploadSat(e.target.value)}
                  >
                    <option>SCS-01-01</option>
                    <option>SCS-01-02</option>
                  </select>
                  <label className="fx-upload">
                    {uploading ? "正在校验…" : "选择 CSV / Excel 并导入"}
                    <input
                      aria-label="上传遥测 CSV"
                      disabled={uploading}
                      type="file"
                      accept=".csv,.xlsx"
                      onChange={(e) => {
                        if (e.target.files?.[0]) upload(e.target.files[0]);
                        e.target.value = "";
                      }}
                    />
                  </label>
                </div>
                {datasets.map((d) => (
                  <div className="fx-list-item" key={d.id}>
                    <Database size={16} />
                    <div>
                      <b>
                        {d.name} · {d.satellite}
                      </b>
                      <small>
                        {d.start} — {d.end} · {d.samples} 个时间点 ·{" "}
                        {d.parameters} 个参数
                      </small>
                    </div>
                    <button onClick={() => Source("upload:" + d.id)}>
                      {source === "upload:" + d.id ? "已选" : "用于分析"}
                    </button>
                    <button
                      aria-label={"删除数据集 " + d.name}
                      onClick={async () => {
                        if (
                          !window.confirm(
                            "删除此导入文件？已生成报告会保留，后续分析将无法继续读取此文件。",
                          )
                        )
                          return;
                        try {
                          await st(
                            "fusion/datasets/" + d.id,
                            undefined,
                            "DELETE",
                          );
                          Datasets((p) => p.filter((x) => x.id !== d.id));
                          if (source === "upload:" + d.id)
                            Source(catalog?.defaultDataSource || "synthetic");
                        } catch (e) {
                          reportError(String(e));
                        }
                      }}
                    >
                      <Trash2 size={14} />
                    </button>
                  </div>
                ))}
              </section>
              <section className="gs-panel fx-report">
                <h2>数据范围与用途</h2>
                {catalog?.datasets?.map((d: Obj) => (
                  <div className="fx-list-item" key={d.id}>
                    <Database size={17} />
                    <div>
                      <b>{d.name}</b>
                      <small>
                        {d.range} · {d.note}
                      </small>
                    </div>
                  </div>
                ))}
                <div className="fx-list-item">
                  <Orbit size={17} />
                  <div>
                    <b>guihua 轨道归档</b>
                    <small>
                      {Object.keys(coverage?.archives || {}).join("、")} ·
                      用于轨道回放、成像窗口与排程
                    </small>
                  </div>
                </div>
                <Details title="外部服务接入状态">
                  <pre>{JSON.stringify(catalog?.external, null, 2)}</pre>
                </Details>
              </section>
              {active?.result?.kind === "knowledge" && (
                <section className="gs-panel fx-report" ref={knowledgeResult} tabIndex={-1}>
                  <h2>资料检索结果</h2>
                  {active.result.hits.map((h: Obj) => (
                    <Details key={h.id} title={h.name} open>
                      <p>{h.source}</p>
                      {h.matched_terms?.length > 0 && (
                        <p className="fx-muted">
                          命中关键词：{h.matched_terms.join("、")}
                        </p>
                      )}
                      <Text text={h.snippets.join("\n\n")} />
                      <button onClick={() => docDownload(h.id, h.name)}>
                        <Download size={13} />
                        下载原文
                      </button>
                    </Details>
                  ))}
                </section>
              )}
              <Details
                title={
                  (inventory?.title || "项目资源清单") +
                  " · " +
                  (inventory?.files?.length || 0) +
                  " 个文件"
                }
              >
                <p className="fx-muted">
                  清单记录每个原文件的哈希和用途。保留文件不等于启用外部服务；运行入口与数据适配以实际验证为准。
                </p>
                <div className="fx-table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>备份</th>
                        <th>用途分类</th>
                        <th>文件数</th>
                      </tr>
                    </thead>
                    <tbody>
                      {inventory?.summary?.map((v: Obj, i: number) => (
                        <tr key={i}>
                          <td>{v.package}</td>
                          <td>{v.category}</td>
                          <td>{v.files}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <button
                  onClick={() =>
                    jsonDownload(inventory, "backup-inventory.json")
                  }
                >
                  <Download size={14} />
                  导出逐文件接入清单
                </button>
              </Details>
              <Details title="技能映射与接入状态">
                <p className="fx-muted">
                  清单逐项对应原压缩包。“已接入 /
                  已适配”表示有业务实现，不等于所有原工具均已执行；未启用、仅保留和数据目录单独列出。
                </p>
                <div className="fx-table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>角色 / 技能</th>
                        <th>状态</th>
                        <th>实际用途与入口</th>
                        <th>验证依据</th>
                      </tr>
                    </thead>
                    <tbody>
                      {catalog?.capabilities?.map((c: Obj, i: number) => (
                        <tr key={i}>
                          <td>
                            {c.agent}
                            <br />
                            <small>{c.skill}</small>
                          </td>
                          <td>{c.status}</td>
                          <td>
                            {workbenchLabel(c.implementation)}
                            <br />
                            <small>{workbenchLabel(c.entry)}</small>
                          </td>
                          <td>
                            <small>
                              {workbenchLabel(c.verification?.summary) || "尚无本轮执行证据"}
                            </small>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <button
                  onClick={() =>
                    jsonDownload(catalog?.capabilities, "capabilities.json")
                  }
                >
                  <Download size={14} />
                  导出功能接入清单
                </button>
              </Details>
              <Details title="原包调试经验复盘">
                <p>
                  本地运行原经验蒸馏规则，统计历史工具调用中的文件定位、参数修正、流程跳过和函数替换。不会自动改写运行提示词。
                </p>
                <button
                  disabled={reviewing}
                  onClick={async () => {
                    Reviewing(true);
                    try {
                      Experience(await st("fusion/experience", {}));
                    } catch (e) {
                      reportError(String(e));
                    } finally {
                      Reviewing(false);
                    }
                  }}
                >
                  {reviewing ? "正在读取历史日志…" : "复盘原包调试经验"}
                </button>
                {experience && (
                  <>
                    <p>{experience.source}</p>
                    <div className="fx-table-wrap">
                      <table>
                        <thead>
                          <tr>
                            <th>角色</th>
                            <th>会话 / 工具调用</th>
                            <th>识别的试错模式</th>
                          </tr>
                        </thead>
                        <tbody>
                          {experience.results.map((e: Obj) => (
                            <tr key={e.agent}>
                              <td>{e.agent}</td>
                              <td>
                                {e.sessions} / {e.toolCalls}
                              </td>
                              <td>
                                {Object.entries(e.patterns)
                                  .map(([k, v]) => k + " " + v)
                                  .join(" · ")}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                    <p>{experience.note}</p>
                  </>
                )}
              </Details>
              <section className="gs-panel fx-report">
                <h2>专业资料库</h2>
                <form
                  className="fx-library-search"
                  onSubmit={async (e) => {
                    e.preventDefault();
                    Searching(true);
                    try {
                      SearchResult(
                        await st(
                          "fusion/search?q=" + encodeURIComponent(searchQuery),
                        ),
                      );
                    } catch (e) {
                      reportError(String(e));
                    } finally {
                      Searching(false);
                    }
                  }}
                >
                  <input
                    aria-label="检索专业资料正文"
                    required
                    maxLength={180}
                    value={searchQuery}
                    onChange={(e) => SearchQuery(e.target.value)}
                    placeholder="检索参数、风险处置、PDF / Word 报告内容…"
                  />
                  <button disabled={searching}>
                    {searching ? "检索中…" : "全文检索"}
                  </button>
                  <button
                    type="button"
                    disabled={searching}
                    onClick={async () => {
                      Searching(true);
                      try {
                        const r = await st("fusion/library/reindex", {});
                        SearchResult({
                          text:
                            "已建立 " +
                            r.indexed +
                            " 份资料索引；" +
                            r.errors.length +
                            " 份解析失败。" +
                            r.note,
                          hits: [],
                        });
                      } catch (e) {
                        reportError(String(e));
                      } finally {
                        Searching(false);
                      }
                    }}
                  >
                    刷新索引
                  </button>
                </form>
                {searchResult && (
                  <div className="fx-search-results">
                    <p>{searchResult.text}</p>
                    {searchResult.hits.map((h: Obj) => (
                      <Details key={h.id} title={h.name}>
                        {h.matched_terms?.length > 0 && (
                          <p className="fx-muted">
                            命中关键词：{h.matched_terms.join("、")}
                          </p>
                        )}
                        <Text text={h.snippets.join("\n\n")} />
                        <button onClick={() => docDownload(h.id, h.name)}>
                          下载原文
                        </button>
                      </Details>
                    ))}
                  </div>
                )}
                <input
                  className="fx-data-filter"
                  aria-label="筛选资料"
                  placeholder="按文件名或专业角色筛选…"
                  value={filter}
                  onChange={(e) => Filter(e.target.value)}
                />
                {catalog?.documents
                  ?.filter((d: Obj) =>
                    (d.name + " " + d.agent).includes(filter),
                  )
                  .map((d: Obj) => (
                    <div className="fx-list-item" key={d.id}>
                      <FileText size={17} />
                      <div>
                        <b>{d.name}</b>
                        <small>
                          {d.agent} · {(d.bytes / 1024).toFixed(1)} KB
                        </small>
                      </div>
                      <button
                        aria-label={"下载 " + d.name}
                        onClick={() => docDownload(d.id, d.name)}
                      >
                        <Download size={15} />
                      </button>
                    </div>
                  ))}
              </section>
            </>
          )}
          <footer className="fx-footer">
            <span>STARTRACK · 卫星地面工作台</span>
            <span>北京时间 · 历史 / 模拟数据分源管理</span>
          </footer>
        </main>
        {showChat && (
          <aside className="fx-sidebar" aria-label="工作台">
            <div className="fx-chat-head">
              <Bot size={17} />
              <b>工作台</b>
              <button
                aria-label="会话历史"
                onClick={() => HistoryOpen(!historyOpen)}
              >
                <History size={16} />
              </button>
              <button aria-label="新建对话" onClick={newChat}>
                <Plus size={18} />
              </button>
            </div>
            {historyOpen && (
              <div className="fx-history-pop">
                {history.map((h) => (
                  <button key={h.sid} onClick={() => openHistory(h.sid)}>
                    {h.title}
                  </button>
                ))}
                {!history.length && <p className="fx-muted">暂无历史会话</p>}
              </div>
            )}
            <div className="fx-chat-title">
              {turns[0]?.question || "新会话"}
            </div>
            <div className="fx-chat-scroll" ref={scroll}>
              {!turns.length && (
                <div className="fx-chat-empty">
                  <Orbit size={29} />
                  <h2>今天要完成什么任务？</h2>
                  <p>
                    描述观测需求、指定遥测分析，或起草一条仿真指令。工作台会调用专业工具，并将结果放到左侧对应工作区。
                  </p>
                </div>
              )}
              {turns.map((t) => (
                <article className="fx-turn" id={"fx-turn-" + t.id} key={t.id} tabIndex={-1}>
                  <div className="fx-question">{t.question}</div>
                  <div className="fx-answer">
                    {t.steps.length > 0 && (
                      <Details
                        title={
                          <span
                            className={
                              "fx-step " +
                              (t.status === "running" ? "fx-working" : "")
                            }
                          >
                            {t.status === "running" ? (
                              <Loader2 size={13} />
                            ) : (
                              <Check size={13} />
                            )}{" "}
                            {t.status === "running"
                              ? workbenchLabel(t.steps.at(-1)?.label) || "处理中"
                              : `${
                                  t.status === "done" ? "处理完成" : "处理结束"
                                } · ${(
                                  (t.finished || Date.now() / 1000) - t.created
                                ).toFixed(1)} 秒`}
                          </span>
                        }
                      >
                        <div>
                          {t.steps.map((s: Obj, i: number) => (
                            <p className="fx-step" key={i}>
                              {i + 1}. {workbenchLabel(s.label)}
                              {s.detail ? " · " + workbenchLabel(s.detail) : ""}
                            </p>
                          ))}
                        </div>
                      </Details>
                    )}
                    {t.error && <p className="fx-error">{workbenchLabel(t.error)}</p>}
                    {t.result?.text && <Text text={t.result.text} generated />}{" "}
                    {t.status === "done" &&
                      resultTab(t) !== "chat" && (
                        <div className="fx-tool-card">
                          <header>
                            {t.result?.kind === "health" ? (
                              <Activity size={15} />
                            ) : t.result?.kind === "command" ? (
                              <Satellite size={15} />
                            ) : (
                              <Orbit size={15} />
                            )}
                            <b>
                              {workbenchLabel(t.result?.title) ||
                                (
                                  {
                                    command: "仿真指令草案",
                                    knowledge: "原包资料检索",
                                  } as Obj
                                )[t.result?.kind] ||
                                "规划工具结果"}
                            </b>
                          </header>
                          <p>
                            {t.result?.source?.label ||
                              (t.result?.rows?.length ?? 0) + " 条计算结果"}
                            {t.result?.selected?.length
                              ? " · " + t.result.selected.length + " 条入选"
                              : ""}
                          </p>
                          <button onClick={() => showResult(t)}>
                            在工作区查看
                            <ChevronRight size={13} />
                          </button>
                        </div>
                      )}
                  </div>
                </article>
              ))}
            </div>
            <div className="fx-input-wrap">
              <div className="fx-context">
                <select
                  aria-label="专业角色"
                  value={agent}
                  onChange={(e) => Agent(e.target.value)}
                >
                  <option value="auto">自动调度</option>
                  {catalog?.roles?.map((r: Obj) => (
                    <option value={r.id} key={r.id}>
                      {r.name}
                    </option>
                  ))}
                </select>
                <select
                  aria-label="健康分析数据源"
                  value={source}
                  onChange={(e) => Source(e.target.value)}
                >
                  {catalog?.datasets?.some((d: Obj) => d.id === "archive") && (
                    <option value="archive">健康 · 历史遥测</option>
                  )}
                  <option value="synthetic">健康 · 模拟遥测</option>
                  {datasets.map((d) => (
                    <option key={d.id} value={"upload:" + d.id}>
                      {"导入 · " + d.name}
                    </option>
                  ))}
                </select>
                {source === "synthetic" && (
                  <select
                    aria-label="遥测模拟场景"
                    value={scenario}
                    onChange={(e) => Scenario(e.target.value)}
                  >
                    <option value="anomaly">含异常注入</option>
                    <option value="baseline">基准场景</option>
                  </select>
                )}
              </div>
              <form
                className="fx-compose"
                onSubmit={(e) => {
                  e.preventDefault();
                  send();
                }}
              >
                <textarea
                  ref={input}
                  aria-label="任务消息"
                  placeholder="输入任务，Shift + Enter 换行"
                  value={prompt}
                  maxLength={1400}
                  onChange={(e) => Prompt(e.target.value)}
                  onKeyDown={(e) => {
                    if (
                      e.key === "Enter" &&
                      !e.shiftKey &&
                      !e.nativeEvent.isComposing
                    ) {
                      e.preventDefault();
                      send();
                    }
                  }}
                />
                <div className="fx-compose-bottom">
                  <small>工具执行</small>
                  {busy ? (
                    <button
                      type="button"
                      aria-label="停止任务"
                      disabled={sending}
                      onClick={() =>
                        st(`turns/${turns.at(-1)!.id}/stop`, {}).catch((e) =>
                          reportError(e.message),
                        )
                      }
                    >
                      <Square size={13} />
                    </button>
                  ) : (
                    <button aria-label="发送消息" disabled={!prompt.trim()}>
                      <ArrowUp size={17} />
                    </button>
                  )}
                </div>
              </form>
              <div className="fx-input-hint">
                执行进度与结果可追溯 · 仿真指令需人工确认
              </div>
            </div>
          </aside>
        )}
      </div>
    </div>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
