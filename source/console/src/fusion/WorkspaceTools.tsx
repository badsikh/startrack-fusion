import { useState, useEffect } from "react";
import { ArrowUp, Database, Loader2, PlugZap } from "lucide-react";
type Obj = Record<string, any>;
type Request = (path: string, body?: Obj, method?: string) => Promise<any>;
export function TaskCreator({
  catalog,
  coverage,
  datasets,
  source,
  setSource,
  busy,
  onRun,
}: {
  catalog: Obj | null;
  coverage: Obj | null;
  datasets: Obj[];
  source: string;
  setSource: (s: string) => void;
  busy: boolean;
  onRun: (q: string) => void;
}) {
  const [mode, M] = useState("plan"),
    [sites, Places] = useState("南京、苏州、上海"),
    [date, DateValue] = useState("2026-07-31"),
    [angle, Angle] = useState(20),
    [sun, Sun] = useState(15),
    [gap, Gap] = useState(120),
    [analysis, Analysis] = useState("thermal"),
    [sat, Sat] = useState("SCS-01-01"),
    [start, Start] = useState(""),
    [end, End] = useState(""),
    [asset, Asset] = useState("天枢一号"),
    [action, Action] = useState("altitude"),
    [value, Value] = useState("600");
  const selected = datasets.find((d) => "upload:" + d.id === source);
  useEffect(() => {
    if (selected) Sat(selected.satellite);
    Start("");
    End("");
  }, [source]);
  const analyses = catalog?.analyses || [];
  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    let q = "";
    if (mode === "plan")
      q = `请规划 ${date} ${sites}各拍一次，最大离轴角${angle}度，太阳高度至少${sun}度，同星任务间隔至少${gap}秒，给出候选窗口和推荐排程。`;
    else if (mode === "health")
      q = `对 ${sat} 使用${
        source === "archive"
          ? "原备份历史遥测"
          : source === "synthetic"
          ? "当前选定的模拟遥测"
          : "当前选定的导入数据集"
      }做${
        analyses.find((a: Obj) => a.id === analysis)?.name || "热控状态评估"
      }，${
        start && end ? `时间为北京时间${start}至${end}` : "使用数据集完整时段"
      }，给出证据、限制和报告。`;
    else if (mode === "orbit")
      q = `请查询 ${sat} 在 ${date} 北京时间 08:00 至 10:00 的运行轨迹。`;
    else
      q =
        action === "signal"
          ? `让${asset}向${value}发信号，仅生成仿真指令草案。`
          : `将${asset}${
              action === "altitude"
                ? "轨道高度调整至" + value + "公里"
                : action === "inclination"
                ? "轨道倾角调整至" + value + "度"
                : "载荷切换为" + value + "模式"
            }，仅生成仿真指令草案。`;
    onRun(q);
  };
  return (
    <section className="gs-panel fx-task-create">
      <header>
        <div>
          <span className="fx-eyebrow">CREATE A MISSION</span>
          <h2>从任务开始</h2>
        </div>
        <span className="fx-muted">也可直接在右侧描述需求</span>
      </header>
      <div className="fx-mode-tabs" role="tablist" aria-label="创建任务类型">
        {[
          ["plan", "成像规划"],
          ["health", "遥测诊断"],
          ["orbit", "卫星轨迹"],
          ["command", "指令验证"],
        ].map(([id, label]) => (
          <button
            role="tab"
            aria-selected={mode === id}
            key={id}
            onClick={() => {
              M(id);
              if (id === "orbit") Sat("SCS-01-03");
              if (id === "health") Sat(selected?.satellite || "SCS-01-01");
            }}
          >
            {label}
          </button>
        ))}
      </div>
      <form onSubmit={submit}>
        <div className="fx-form-grid">
          {(mode === "plan" || mode === "orbit") && (
            <label>
              轨道日期
              <select value={date} onChange={(e) => DateValue(e.target.value)}>
                {[
                  ...new Set([
                    ...Object.keys(coverage?.archives || {}),
                    ...(coverage?.public?.days || []),
                    date,
                  ]),
                ]
                  .sort()
                  .map((d) => (
                    <option key={d}>{d}</option>
                  ))}
              </select>
            </label>
          )}
          {mode === "plan" && (
            <>
              <label className="wide">
                观测地点
                <input
                  required
                  value={sites}
                  onChange={(e) => Places(e.target.value)}
                  placeholder="城市、地标或纬度,经度"
                />
              </label>
              <label>
                最大离轴角（°）
                <input
                  type="number"
                  min="0"
                  max="60"
                  required
                  value={angle}
                  onChange={(e) => Angle(+e.target.value)}
                />
              </label>
              <label>
                最低太阳高度（°）
                <input
                  type="number"
                  min="-90"
                  max="90"
                  required
                  value={sun}
                  onChange={(e) => Sun(+e.target.value)}
                />
              </label>
              <label>
                同星间隔（秒）
                <input
                  type="number"
                  min="0"
                  required
                  value={gap}
                  onChange={(e) => Gap(+e.target.value)}
                />
              </label>
            </>
          )}
          {(mode === "health" || mode === "orbit") && (
            <label>
              卫星
              <select value={sat} onChange={(e) => Sat(e.target.value)}>
                {Array.from(
                  { length: mode === "health" ? 2 : 12 },
                  (_, i) => "SCS-01-" + String(i + 1).padStart(2, "0"),
                ).map((s) => (
                  <option key={s}>{s}</option>
                ))}
              </select>
            </label>
          )}
          {mode === "health" && (
            <>
              <label>
                分析项目
                <select
                  aria-label="分析项目"
                  value={analysis}
                  onChange={(e) => Analysis(e.target.value)}
                >
                  {analyses.map((a: Obj) => (
                    <option key={a.id} value={a.id}>
                      {a.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="wide">
                数据源
                <select
                  value={source}
                  onChange={(e) => setSource(e.target.value)}
                >
                  {catalog?.datasets?.some((d: Obj) => d.id === "archive") && (
                    <option value="archive">
                      原备份历史热控 · 2026-07-10 至 07-12
                    </option>
                  )}
                  <option value="synthetic">
                    模拟遥测 · 2026-07-20 10:00–13:00
                  </option>
                  {datasets.map((d) => (
                    <option key={d.id} value={"upload:" + d.id}>
                      {d.name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                起始时间（留空用完整范围）
                <input
                  type="datetime-local"
                  value={start}
                  required={!!end}
                  onChange={(e) => Start(e.target.value)}
                />
              </label>
              <label>
                结束时间（北京时间）
                <input
                  type="datetime-local"
                  value={end}
                  required={!!start}
                  onChange={(e) => End(e.target.value)}
                />
              </label>
            </>
          )}
          {mode === "command" && (
            <>
              <label>
                仿真卫星
                <select value={asset} onChange={(e) => Asset(e.target.value)}>
                  {[
                    "天枢一号",
                    "天枢二号",
                    "天枢三号",
                    "天璇一号",
                    "天璇二号",
                    "摇光一号",
                  ].map((a) => (
                    <option key={a}>{a}</option>
                  ))}
                </select>
              </label>
              <label>
                动作
                <select
                  value={action}
                  onChange={(e) => {
                    Action(e.target.value);
                    Value(
                      e.target.value === "payload"
                        ? "成像"
                        : e.target.value === "signal"
                        ? "北京"
                        : e.target.value === "inclination"
                        ? "60"
                        : "600",
                    );
                  }}
                >
                  <option value="altitude">调整轨道高度</option>
                  <option value="inclination">调整轨道倾角</option>
                  <option value="payload">切换载荷模式</option>
                  <option value="signal">地面信号验证</option>
                </select>
              </label>
              <label>
                目标值
                {action === "payload" ? (
                  <select value={value} onChange={(e) => Value(e.target.value)}>
                    {["成像", "待机", "关闭"].map((v) => (
                      <option key={v}>{v}</option>
                    ))}
                  </select>
                ) : (
                  <input
                    required
                    value={value}
                    onChange={(e) => Value(e.target.value)}
                  />
                )}
              </label>
            </>
          )}
        </div>
        <footer>
          <p>
            {mode === "health"
              ? "缺少参数或判据时会明确提示，不会自动改用另一份数据。"
              : mode === "command"
              ? "先生成草案，核对后人工确认；此处不会直接执行指令。"
              : "轨道数据决定可查询日期；规划结果仍需核验实际任务执行条件。"}
          </p>
          <button className="fx-primary" disabled={busy}>
            {busy ? <Loader2 size={15} /> : <ArrowUp size={15} />}{" "}
            {mode === "command" ? "生成草案" : "运行任务"}
          </button>
        </footer>
      </form>
    </section>
  );
}
export function ConnectionPanel({
  request,
  onImported,
  onError,
}: {
  request: Request;
  onImported: (d: Obj) => void;
  onError: (e: string) => void;
}) {
  const [config, C] = useState<Obj>({
      host: "",
      port: 8123,
      secure: false,
      database: "",
      table: "telemetry_raw_01",
      username: "default",
      password: "",
    }),
    [status, S] = useState<Obj | null>(null),
    [working, W] = useState(false),
    [saved, Saved] = useState(false),
    [sat, Sat] = useState("SCS-01-01"),
    [start, Start] = useState(""),
    [end, End] = useState("");
  useEffect(() => {
    request("fusion/connections")
      .then((d) => {
        if (d.telemetry) {
          C({ ...d.telemetry, password: "" });
          Saved(true);
        }
      })
      .catch((e) => onError(String(e)));
  }, []);
  const edit = (k: string, v: any) => {
    C((p) => ({ ...p, [k]: v }));
    Saved(false);
    S(null);
  };
  async function save(e: React.FormEvent) {
    e.preventDefault();
    W(true);
    try {
      const { hasPassword, ...body } = config;
      if (!body.password) delete body.password;
      const d = await request("fusion/connections", body, "PUT");
      C({ ...d, password: "" });
      Saved(true);
      S({ message: "连接配置已保存，尚未测试连接。" });
    } catch (e) {
      onError(String(e));
    } finally {
      W(false);
    }
  }
  return (
    <details className="fx-details fx-connection">
      <summary>
        <span>
          <PlugZap size={16} /> 遥测数据库接入
        </span>
      </summary>
      <div>
        <p>
          接入原包使用的 ClickHouse
          解码长表。凭据只保存在本服务器，不发送给模型。先测试结构，再读取指定时段的数据快照。
        </p>
        <form onSubmit={save}>
          <div className="fx-form-grid">
            {[
              ["host", "服务器地址"],
              ["port", "HTTP 端口"],
              ["database", "数据库"],
              ["table", "遥测表"],
              ["username", "只读用户名"],
              [
                "password",
                config.hasPassword ? "密码（留空保留已存密码）" : "密码",
              ],
            ].map(([key, label]) => (
              <label key={key}>
                {label}
                <input
                  aria-label={label}
                  type={
                    key === "password"
                      ? "password"
                      : key === "port"
                      ? "number"
                      : "text"
                  }
                  required={!["password"].includes(key)}
                  autoComplete={key === "password" ? "new-password" : "off"}
                  value={config[key]}
                  onChange={(e) =>
                    edit(key, key === "port" ? +e.target.value : e.target.value)
                  }
                />
              </label>
            ))}
          </div>
          <label className="fx-confirm">
            <input
              type="checkbox"
              checked={config.secure}
              onChange={(e) => edit("secure", e.target.checked)}
            />
            使用 HTTPS
          </label>
          <div className="fx-actions">
            <button disabled={working} type="submit">
              保存连接
            </button>
            <button
              disabled={working || !saved}
              type="button"
              onClick={async () => {
                W(true);
                try {
                  S(await request("fusion/connections/test", {}));
                } catch (e) {
                  S({ message: String(e), compatible: false });
                } finally {
                  W(false);
                }
              }}
            >
              {working ? "正在处理…" : "测试连接与表结构"}
            </button>
          </div>
        </form>
        {status && (
          <div role="status" className="fx-note">
            {status.message}
          </div>
        )}
        <p className="fx-muted">
          表结构：id（卫星）、param_code（遥测代号）、value（已解码物理值）、onboard_time_utc（UTC
          时间）。
        </p>
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            W(true);
            try {
              const d = await request("fusion/connections/import", {
                satellite: sat,
                start,
                end,
              });
              onImported(d);
              S({
                compatible: true,
                message: "已读取数据库快照，已选为当前分析数据源。",
              });
            } catch (e) {
              onError(String(e));
            } finally {
              W(false);
            }
          }}
        >
          <div className="fx-form-grid">
            <label>
              卫星
              <select value={sat} onChange={(e) => Sat(e.target.value)}>
                <option>SCS-01-01</option>
                <option>SCS-01-02</option>
              </select>
            </label>
            <label>
              开始时间（北京时间）
              <input
                type="datetime-local"
                required
                value={start}
                onChange={(e) => Start(e.target.value)}
              />
            </label>
            <label>
              结束时间（北京时间）
              <input
                type="datetime-local"
                required
                value={end}
                onChange={(e) => End(e.target.value)}
              />
            </label>
          </div>
          <button
            disabled={working || !saved || !status?.compatible}
            className="fx-primary"
          >
            <Database size={15} />
            读取时段并用于分析
          </button>
        </form>
        <p className="fx-muted">
          单次最多 7 天、50
          万条记录。查询失败不会换成模拟数据。真实上注仍需提供并验证控制协议与回执，当前仅可仿真。
        </p>
      </div>
    </details>
  );
}

export function ArchiveSnapshots({
  request,
  onImported,
  onError,
}: {
  request: Request;
  onImported: (d: Obj) => void;
  onError: (e: string) => void;
}) {
  const [items, Items] = useState<Obj[]>([]),
    [basis, Basis] = useState(""),
    [busy, Busy] = useState(false);
  useEffect(() => {
    request("fusion/archive-snapshots")
      .then(Items)
      .catch((e) => onError(String(e)));
  }, []);
  return (
    <>
      {items.map((d) => (
        <section className="gs-panel fx-report" key={d.id}>
          <div className="fx-card-title">
            <h2>{d.name}</h2>
            <span className="fx-tag gold">待确认时区</span>
          </div>
          <p className="fx-muted">
            {d.start} — {d.end}（原记录时间）· {d.rows} 条记录 · {d.parameters}{" "}
            个参数
          </p>
          <p className="fx-muted">
            {d.note} {d.timezone}
          </p>
          <div className="fx-actions">
            <select
              aria-label="原包历史快照的时区解释"
              value={basis}
              onChange={(e) => Basis(e.target.value)}
            >
              <option value="">选择记录的时间解释…</option>
              <option value="Asia/Shanghai">按北京时间解释</option>
              <option value="UTC">按 UTC 解释并转换为北京时间</option>
            </select>
            <button
              disabled={!basis || busy}
              onClick={async () => {
                Busy(true);
                try {
                  onImported(
                    await request(
                      "fusion/archive-snapshots/" + d.id + "/import",
                      { time_basis: basis },
                    ),
                  );
                } catch (e) {
                  onError(String(e));
                } finally {
                  Busy(false);
                }
              }}
            >
              {busy ? "正在导入…" : "确认时区并用于分析"}
            </button>
          </div>
        </section>
      ))}
    </>
  );
}
