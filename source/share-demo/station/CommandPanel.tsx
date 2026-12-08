import { useState } from "react";
import {
  Activity,
  CalendarRange,
  Check,
  ChevronRight,
  CircleCheck,
  FileCheck2,
  Keyboard,
  ListRestart,
  RadioTower,
  ScanLine,
  Send,
  ShieldCheck,
  Terminal,
} from "lucide-react";
import {
  analyzeTelemetry,
  confirmSimulatedUplink,
  draftCommand,
  planImaging,
  resolveSimAsset,
} from "./groundOps";
import type { StationAsset, StationEvent } from "./stationModel";

type Feedback =
  | { type: "analysis"; data: ReturnType<typeof analyzeTelemetry> }
  | { type: "plan"; data: ReturnType<typeof planImaging> }
  | { type: "draft"; data: ReturnType<typeof draftCommand> }
  | { type: "receipt"; data: ReturnType<typeof confirmSimulatedUplink> };

function PlanTimeline({ plan }: { plan: ReturnType<typeof planImaging> }) {
  const minutes = (clock: string) => {
    const [h, m] = clock.split(":").map(Number);
    return h * 60 + m;
  };
  return (
    <div className="gs-plan-timeline" aria-label="一天中的模拟成像窗口">
      <div>
        {plan.windows.map((w) => (
          <span
            key={w.id}
            title={w.start + "–" + w.end + " " + w.target}
            style={{
              left: ((minutes(w.start) - 360) / 960) * 100 + "%",
              width: ((minutes(w.end) - minutes(w.start)) / 960) * 100 + "%",
            }}
          />
        ))}
      </div>
      <small>
        <b>06:00</b>
        <b>14:00</b>
        <b>22:00</b>
      </small>
    </div>
  );
}

type Props = {
  assets: StationAsset[];
  selected: StationAsset;
  select: (id: string) => void;
  apply: (
    id: string,
    changes: NonNullable<ReturnType<typeof draftCommand>["changes"]>,
  ) => void;
  log: (type: StationEvent["type"], title: string, detail: string) => void;
  experts: () => void;
};

export default function CommandPanel({
  assets,
  selected,
  select,
  apply,
  log,
  experts,
}: Props) {
  const [request, setRequest] = useState("");
  const [feedback, setFeedback] = useState<Feedback | null>(null);
  const [error, setError] = useState("");
  const [targetId, setTargetId] = useState(selected.id);
  const examples = [
    {
      icon: Activity,
      title: "遥测分析",
      text: "评估" + selected.name + "最近的热控状态",
    },
    {
      icon: ScanLine,
      title: "成像规划",
      text: "为" + selected.name + "规划下午的湿地模拟成像窗口",
    },
    {
      icon: RadioTower,
      title: "仿真上注",
      text: "将" + selected.name + "轨道高度调整至 600 公里",
    },
  ];
  function parse() {
    if (!request.trim()) {
      setError("请先输入一条任务指令。");
      return;
    }
    try {
      setError("");
      const target = resolveSimAsset(request, selected.name);
      const asset = assets.find((a) => a.name === target);
      if (!asset) throw new Error("当前沙盘找不到请求中的卫星。");
      setTargetId(asset.id);
      select(asset.id);
      if (
        /规划|窗口|过境|成像计划/.test(request) &&
        !/上注|确认执行/.test(request)
      ) {
        const data = planImaging(request, asset.name);
        setFeedback({ type: "plan", data });
        log(
          "plan",
          "生成成像规划",
          asset.name + " · " + data.windows.length + " 个候选窗口",
        );
      } else if (
        /分析|评估|诊断|健康|趋势|状态如何|温度如何/.test(request) &&
        !/采样|调整|上注/.test(request)
      ) {
        const data = analyzeTelemetry(asset.name);
        setFeedback({ type: "analysis", data });
        log("analysis", "完成遥测分析", asset.name + " · 样例遥测");
      } else {
        const data = draftCommand(request, asset.name);
        setFeedback({ type: "draft", data });
        log("command", "生成指令草案", asset.name + " · 等待确认");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "解析失败，请改写指令。");
    }
  }
  function confirm() {
    if (feedback?.type !== "draft") return;
    try {
      const data = confirmSimulatedUplink(feedback.data);
      if (feedback.data.changes) apply(targetId, feedback.data.changes);
      setFeedback({ type: "receipt", data });
      setError("");
      log("command", "收到仿真上注回执", data.assetLabel + " · " + data.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "指令未执行。");
    }
  }
  const reset = () => {
    setFeedback(null);
    setError("");
  };
  return (
    <section
      className="gs-panel gs-command"
      id="gs-command-panel"
      tabIndex={-1}
      aria-label="任务指令"
    >
      <div className="gs-card-head">
        <div className="gs-panel-heading">
          <Terminal size={19} />
          <h2>任务指令</h2>
        </div>
        <span className="gs-mode-tag">本地仿真</span>
      </div>
      {!feedback ? (
        <div className="gs-composer">
          <div className="gs-field-title">
            <label htmlFor="gs-mission-input">自然语言指令</label>
            <span className="gs-target-code">
              <i />
              {selected.id}
            </span>
          </div>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              parse();
            }}
          >
            <div className="gs-textbox">
              <textarea
                id="gs-mission-input"
                maxLength={400}
                value={request}
                onChange={(e) => {
                  setRequest(e.target.value);
                  setError("");
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
                    e.preventDefault();
                    parse();
                  }
                }}
                placeholder={
                  "描述任务，例如：评估" + selected.name + "最近的热控状态…"
                }
              />
              <span>
                <Keyboard size={13} />⌘ / Ctrl + Enter
              </span>
            </div>
            {error && (
              <p role="alert" className="gs-error">
                {error}
              </p>
            )}
            <button className="gs-primary" type="submit">
              <Send size={15} />
              解析指令
            </button>
          </form>
          <div className="gs-field-title gs-template-label">指令示例</div>
          <div className="gs-templates">
            {examples.map(({ icon: Icon, title, text }) => (
              <button
                key={title}
                onClick={() => {
                  setRequest(text);
                  setError("");
                  document.getElementById("gs-mission-input")?.focus();
                }}
              >
                <Icon size={15} />
                {title}
                <ChevronRight size={13} />
              </button>
            ))}
          </div>
        </div>
      ) : (
        <div className="gs-feedback" aria-live="polite">
          <div className="gs-result-bar">
            <span>
              {assets.find((a) => a.id === targetId)?.name} · {targetId}
            </span>
            <button onClick={reset}>
              <ListRestart size={14} />
              返回输入
            </button>
          </div>
          <div className="gs-request-echo">{request}</div>
          {feedback.type === "analysis" && (
            <>
              <h3>
                <Activity />
                {feedback.data.title}
              </h3>
              <p>{feedback.data.summary}</p>
              <div className="gs-result-list">
                {feedback.data.metrics.map((m) => (
                  <div key={m.label}>
                    <span>{m.label}</span>
                    <strong>{m.value}</strong>
                  </div>
                ))}
              </div>
              <small>{feedback.data.sampleRange} · 模拟样本</small>
            </>
          )}
          {feedback.type === "plan" && (
            <>
              <h3>
                <CalendarRange />
                {feedback.data.title}
              </h3>
              <p>{feedback.data.summary}</p>
              <small>{feedback.data.date} · 北京时间 · 模拟</small>
              <PlanTimeline plan={feedback.data} />
              <div className="gs-window-list">
                {feedback.data.windows.map((w) => (
                  <div key={w.id}>
                    <strong>
                      {w.start} – {w.end}
                    </strong>
                    <span>
                      {w.target} · {w.priority}
                    </span>
                  </div>
                ))}
              </div>
            </>
          )}
          {feedback.type === "draft" && (
            <>
              <h3>
                <FileCheck2 />
                待确认的指令草案
              </h3>
              <p>{feedback.data.summary}</p>
              <div className="gs-result-list">
                <div>
                  <span>目标</span>
                  <b>{feedback.data.assetLabel}</b>
                </div>
                <div>
                  <span>动作</span>
                  <b>{feedback.data.title}</b>
                </div>
              </div>
              <button className="gs-primary" onClick={confirm}>
                <Check size={16} />
                确认仿真上注
              </button>
              <button
                className="gs-cancel"
                onClick={() => {
                  log("command", "取消指令草案", feedback.data.assetLabel);
                  reset();
                }}
              >
                取消草案
              </button>
            </>
          )}
          {feedback.type === "receipt" && (
            <>
              <h3>
                <CircleCheck />
                仿真上注完成
              </h3>
              <p>{feedback.data.message}</p>
              <div className="gs-result-list">
                <div>
                  <span>回执编号</span>
                  <b>{feedback.data.id}</b>
                </div>
                <div>
                  <span>目标卫星</span>
                  <b>{feedback.data.assetLabel}</b>
                </div>
              </div>
            </>
          )}
          {error && (
            <p role="alert" className="gs-error">
              {error}
            </p>
          )}
        </div>
      )}
      <button className="gs-expert-link" onClick={experts}>
        <span>
          <ShieldCheck size={16} />
          查看专业智能体角色
        </span>
        <ChevronRight size={14} />
      </button>
    </section>
  );
}
