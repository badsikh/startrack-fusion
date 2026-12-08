import { useMemo } from "react";
import {
  Activity,
  BatteryMedium,
  CheckCheck,
  ChevronRight,
  Clock3,
  FileCheck2,
  Layers3,
  Radio,
  Thermometer,
  Zap,
} from "lucide-react";
import { analyzeTelemetry } from "./groundOps";
import {
  formatUTC,
  type StationAsset,
  type StationEvent,
} from "./stationModel";

function Sparkline({ values, color }: { values: number[]; color: string }) {
  if (!values.length) return null;
  const low = Math.min(...values),
    high = Math.max(...values),
    delta = Math.max(high - low, 0.01);
  const points = values
    .map(
      (v, i) =>
        ((i * 144) / Math.max(values.length - 1, 1)).toFixed(1) +
        "," +
        (25 - ((v - low) * 18) / delta).toFixed(1),
    )
    .join(" ");
  return (
    <svg
      viewBox="0 0 144 30"
      className="gs-spark"
      aria-hidden="true"
      preserveAspectRatio="none"
    >
      <polygon
        points={"0,30 " + points + " 144,30"}
        fill={color}
        opacity=".07"
      />
      <polyline
        points={points}
        stroke={color}
        strokeWidth="1.6"
        fill="none"
        vectorEffect="non-scaling-stroke"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export function TelemetryPanel({ asset }: { asset: StationAsset }) {
  const report = useMemo(() => analyzeTelemetry(asset.name), [asset.name]);
  return (
    <section className="gs-panel gs-telemetry">
      <div className="gs-card-head">
        <div className="gs-panel-heading">
          <Activity size={18} />
          <h2>遥测快照</h2>
        </div>
        <span className="gs-dim">{asset.name} · 样例数据</span>
      </div>
      <div className="gs-metric-grid">
        {report.metrics.slice(0, 3).map((m, i) => {
          const Icon = /温/.test(m.label)
            ? Thermometer
            : /电池|电量|荷电/.test(m.label)
            ? BatteryMedium
            : /压|流|功/.test(m.label)
            ? Zap
            : Radio;
          const color =
            m.status === "attention"
              ? "#f5bc67"
              : ["#72dcc7", "#87bdea", "#a9a4f0"][i];
          return (
            <div className="gs-metric" key={m.label}>
              <div>
                <Icon size={14} />
                <span>{m.label}</span>
              </div>
              <strong>
                {m.reading}
                <em>{m.unit}</em>
              </strong>
              <Sparkline values={m.samples} color={color} />
            </div>
          );
        })}
      </div>
    </section>
  );
}

const eventIcons = {
  system: Radio,
  analysis: Activity,
  plan: Layers3,
  command: FileCheck2,
};
export function EventRows({ events }: { events: StationEvent[] }) {
  return (
    <ol className="gs-events">
      {events.map((e) => {
        const Icon = eventIcons[e.type];
        return (
          <li key={e.id}>
            <span className={"gs-event-icon " + e.type}>
              <Icon size={14} />
            </span>
            <div>
              <b>{e.title}</b>
              <small>{e.detail}</small>
            </div>
            <time>{formatUTC(e.time)}</time>
          </li>
        );
      })}
    </ol>
  );
}
export function EventsPanel({
  events,
  open,
}: {
  events: StationEvent[];
  open: () => void;
}) {
  return (
    <section className="gs-panel gs-activity">
      <div className="gs-card-head">
        <div className="gs-panel-heading">
          <Clock3 size={17} />
          <h2>任务动态</h2>
        </div>
        <button className="gs-textbutton" onClick={open}>
          全部
          <ChevronRight size={13} />
        </button>
      </div>
      <EventRows events={events.slice(0, 2)} />
    </section>
  );
}
export function EventHistory({ events }: { events: StationEvent[] }) {
  return (
    <section className="gs-panel gs-history">
      <div className="gs-card-head">
        <div className="gs-panel-heading">
          <CheckCheck size={18} />
          <h2>本次会话</h2>
        </div>
        <span className="gs-dim">{events.length} 条记录 · UTC</span>
      </div>
      <EventRows events={events} />
    </section>
  );
}
