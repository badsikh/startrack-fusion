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
  onPlanning?: (prompt: string) => void;
  handoff: (agentId: string, draft: string) => Promise<void>;
};

export default function CommandPanel({
  assets,
  selected,
  select,
  apply,
  log,
  experts,
  onPlanning,
  handoff,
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
      if (
        onPlanning &&
        !/仿真|模拟|上注/.test(request) &&
        /成像|观测|拍摄|过境窗口/.test(request)
      ) {
        onPlanning(request);
        return;
      }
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
  function sendToExpert() {
    if (!feedback && !request.trim()) {
      experts();
      return;
    }
    let assetName = feedback?.data.assetLabel;
    if (!assetName) {
      try {
        assetName = resolveSimAsset(request, selected.name);
      } catch (err) {
        setError(err instanceof Error ? err.message : "请确认目标卫星。");
        return;
      }
    }
    const asset = assets.find((a) => a.name === assetName) ?? selected;
    const planning =
      feedback?.type === "plan" || /规划|成像|轨道|变轨|观测/.test(request);
    const context = [
      "本地仿真场景 · " + asset.name + "（" + asset.id + "）",
      "任务：" + request,
      "当前沙盘轨道高度 " +
        asset.altitude +
        " km，倾角 " +
        asset.inclination +
        "°，载荷" +
        asset.payloadMode +
        "。",
    ];
    if (feedback?.type === "analysis") {
      context.push(
        feedback.data.summary,
        feedback.data.sampleRange,
        ...feedback.data.metrics.map((m) => m.label + "：" + m.value),
      );
    } else if (feedback?.type === "plan") {
      context.push(
        feedback.data.summary,
        feedback.data.date + "（北京时间）",
        ...feedback.data.windows.map(
          (w) => w.start + "–" + w.end + " " + w.target + " · " + w.priority,
        ),
      );
    } else if (feedback?.type === "receipt") {
      context.push(feedback.data.message, "仿真回执：" + feedback.data.id);
    } else if (feedback?.type === "draft") {
      context.push("尚未确认的草案：" + feedback.data.summary);
    }
    context.push("请根据以上模拟场景给出专业分析。");
    void handoff(planning ? "guihua" : "taiyi", context.join("\n"));
  }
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
                  if (title === "成像规划" && onPlanning) {
                    onPlanning("查询杭州西湖的成像窗口");
                    return;
                  }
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
      <button className="gs-expert-link" onClick={sendToExpert}>
        <span>
          <ShieldCheck size={16} />
          {feedback || request.trim() ? "带入专业智能体会话" : "专业智能体会话"}
        </span>
        <ChevronRight size={14} />
      </button>
    </section>
  );
}
