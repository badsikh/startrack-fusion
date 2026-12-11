import { memo, useEffect, useState } from "react";
import {
  ChevronDown,
  Crosshair,
  Layers,
  Maximize2,
  Minimize2,
  Minus,
  MousePointer2,
  Orbit,
  Pause,
  Play,
  Plus,
  Satellite,
} from "lucide-react";
import OrbitGlobe, { westLake } from "./OrbitGlobe";
import type { StationAsset } from "./stationModel";

type Props = {
  assets: StationAsset[];
  selected: StationAsset;
  select: (id: string) => void;
  initialZoom?: number;
  onPlanning?: () => void;
};

type Playback = {
  start: number;
  elapsed: number;
  playing: boolean;
  speed: number;
};
const playbackKey = "zju.ground-station.playback.v1";
const elapsedAt = (p: Playback, now: number) =>
  p.elapsed + (p.playing ? (Math.max(0, now - p.start) * p.speed) / 1000 : 0);
function readPlayback(): Playback {
  try {
    const p = JSON.parse(sessionStorage.getItem(playbackKey) || "null");
    if (
      p &&
      Number.isFinite(p.start) &&
      Number.isFinite(p.elapsed) &&
      typeof p.playing === "boolean" &&
      [1, 10, 30, 60, 120].includes(p.speed)
    )
      return p;
  } catch {
    /* Keep simulation available without session storage. */
  }
  return { start: Date.now(), elapsed: 0, playing: true, speed: 30 };
}

function OrbitPanel({
  assets,
  selected,
  select,
  initialZoom = 1,
  onPlanning,
}: Props) {
  const [playback, setPlayback] = useState(readPlayback);
  const [time, setTime] = useState(() => elapsedAt(playback, Date.now()));
  const { playing, speed } = playback;
  const [orbits, setOrbits] = useState(true);
  const [resetKey, setResetKey] = useState(0);
  const [zoom, setZoom] = useState(initialZoom);
  const [expanded, setExpanded] = useState(false);
  useEffect(() => {
    try {
      sessionStorage.setItem(playbackKey, JSON.stringify(playback));
    } catch {
      /* Optional persistence. */
    }
    const tick = () => setTime(elapsedAt(playback, Date.now()));
    tick();
    if (!playback.playing) return;
    const timer = window.setInterval(tick, 100);
    return () => window.clearInterval(timer);
  }, [playback]);
  function updatePlayback(next: Partial<Pick<Playback, "speed" | "playing">>) {
    const now = Date.now();
    setPlayback((p) => ({
      ...p,
      ...next,
      elapsed: elapsedAt(p, now),
      start: now,
    }));
  }
  useEffect(() => {
    if (!expanded) return;
    function dismiss(event: KeyboardEvent) {
      if (event.key === "Escape") setExpanded(false);
    }
    window.addEventListener("keydown", dismiss);
    return () => window.removeEventListener("keydown", dismiss);
  }, [expanded]);
  const focus = () => {
    setZoom(initialZoom);
    setResetKey((v) => v + 1);
  };
  return (
    <section
      className={"gs-panel gs-orbit-panel" + (expanded ? " expanded" : "")}
      aria-label="轨道态势视图"
    >
      <div className="gs-scene">
        <div className="gs-globe-wrap">
          <OrbitGlobe
            target={onPlanning ? westLake : undefined}
            onTarget={onPlanning}
            satellites={assets}
            selectedId={selected.id}
            onSelect={select}
            time={time}
            showOrbits={orbits}
            resetKey={resetKey}
            zoom={zoom}
          />
        </div>
        <div className="gs-orbit-heading">
          <div className="gs-panel-heading">
            <Orbit size={19} />
            <h2>轨道态势</h2>
          </div>
          <span
            className="gs-scene-meta"
            title="轨道离地高度在视图中放大 2.8 倍。地表与云层底图：NASA Blue Marble（2002）。"
          >
            近地轨道星座 · 高度示意
          </span>
        </div>
        <div className="gs-layers">
          <button
            className={"gs-layer-button" + (orbits ? " active" : "")}
            onClick={() => setOrbits((v) => !v)}
            aria-pressed={orbits}
          >
            <Layers size={14} />
            轨迹
          </button>
          <button
            className="gs-square"
            aria-label={expanded ? "退出展开视图" : "展开轨道视图"}
            title={expanded ? "退出展开视图" : "展开轨道视图"}
            onClick={() => setExpanded((v) => !v)}
          >
            {expanded ? <Minimize2 /> : <Maximize2 />}
          </button>
        </div>
        <div className="gs-scene-navigation">
          <button
            className="gs-square"
            aria-label="放大地球"
            disabled={zoom >= 1.6}
            onClick={() => setZoom((z) => Math.min(1.6, z + 0.15))}
          >
            <Plus />
          </button>
          <button
            className="gs-square"
            aria-label="缩小地球"
            disabled={zoom <= 0.7}
            onClick={() => setZoom((z) => Math.max(0.7, z - 0.15))}
          >
            <Minus />
          </button>
          <button
            className="gs-square"
            aria-label="重置轨道视角"
            title="重置轨道视角"
            onClick={focus}
          >
            <Crosshair />
          </button>
        </div>
        <div className="gs-scene-bottom">
          <div className="gs-playback">
            <button
              aria-label={playing ? "暂停仿真" : "继续仿真"}
              onClick={() => updatePlayback({ playing: !playing })}
            >
              {playing ? (
                <Pause size={13} fill="currentColor" />
              ) : (
                <Play size={13} fill="currentColor" />
              )}
            </button>
            <span className="gs-speed">
              <select
                aria-label="仿真速度"
                value={speed}
                onChange={(e) =>
                  updatePlayback({ speed: Number(e.target.value) })
                }
              >
                {[1, 10, 30, 60, 120].map((n) => (
                  <option value={n} key={n}>
                    {n}×
                  </option>
                ))}
              </select>
              <ChevronDown size={11} />
            </span>
          </div>
          <span className="gs-drag-hint">
            <MousePointer2 size={12} />
            拖动旋转 · 点选卫星
            {expanded && " · 地球底图 NASA Blue Marble"}
          </span>
        </div>
      </div>
      <div className="gs-asset-strip">
        <div className="gs-asset-select">
          <span className="gs-sat-icon">
            <Satellite size={22} />
          </span>
          <label>
            <small>跟踪卫星 · {selected.payloadMode}</small>
            <span>
              <select
                aria-label="跟踪卫星"
                value={selected.id}
                onChange={(e) => select(e.target.value)}
              >
                {assets.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.name} · {a.id}
                  </option>
                ))}
              </select>
              <ChevronDown size={13} />
            </span>
          </label>
        </div>
        <div>
          <small>轨道高度</small>
          <strong>
            {selected.altitude}
            <em> km</em>
          </strong>
        </div>
        <div>
          <small>轨道倾角</small>
          <strong>
            {selected.inclination.toFixed(1)}
            <em>°</em>
          </strong>
        </div>
        <div>
          <small>运行周期</small>
          <strong>
            {selected.period.toFixed(1)}
            <em> min</em>
          </strong>
        </div>
      </div>
    </section>
  );
}
export default memo(OrbitPanel);
