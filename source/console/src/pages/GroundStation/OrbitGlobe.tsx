import { useLayoutEffect, useRef } from "react";
import { createEarthSurface, loadEarthImage } from "./earthSurface";
import "./orbit-globe.css";

export type GlobeSatellite = {
  id: string;
  name: string;
  inclination: number;
  period: number;
  phase: number;
  altitude: number;
  color: string;
};

export type SurfaceTarget = { name: string; lat: number; lon: number };
export type TrackPoint = {
  time: string;
  lat: number;
  lon: number;
  altKm: number;
};

export const westLake = { name: "杭州西湖", lat: 30.25, lon: 120.15 };
function geographicalPoint(lat: number, lon: number, altKm = 0): Point3 {
  const radius = 1 + altKm / 6371;
  const latitude = lat * DEG,
    longitude = lon * DEG;
  return {
    x: radius * Math.cos(latitude) * Math.sin(longitude),
    y: radius * Math.sin(latitude),
    z: radius * Math.cos(latitude) * Math.cos(longitude),
  };
}

type GlobeProps = {
  target?: SurfaceTarget;
  onTarget?: () => void;
  replay?: { track: TrackPoint[]; index: number; satellite: string };
  constellation?: {
    tracks: Record<string, TrackPoint[]>;
    index: number;
    selected: string;
    labels?: boolean;
    opacity?: number;
    closed?: boolean;
    elapsed?: number;
    periods?: Record<string, number>;
  };
  centerTarget?: boolean;
  satellites: GlobeSatellite[];
  selectedId: string;
  onSelect: (id: string) => void;
  time: number;
  showOrbits: boolean;
  resetKey: number;
  zoom: number;
};

const DEG = Math.PI / 180;
const TAU = Math.PI * 2;
const INITIAL_LON = 118 * DEG;
const INITIAL_LAT = 17 * DEG;
// Illustrative ascending nodes for the six demo assets, independent of the camera.
const NODES: Record<string, number> = {
  "TS-1": 170,
  "TS-2": -86,
  "TS-3": 290,
  "TX-1": 113,
  "TX-2": 255,
  "YG-1": 35,
};
const GOLD = "#eecc80";
type Point3 = { x: number; y: number; z: number };
type Marker = {
  id: string;
  x: number;
  y: number;
  z: number;
  side: number;
  labelY: number;
};

function pathFor(sat: GlobeSatellite, index: number, time: number) {
  // Orbit heights are exaggerated uniformly so adjacent low orbits remain legible.
  const radius = 1 + (2.8 * Math.max(0, sat.altitude)) / 6371;
  const node =
    (NODES[sat.id] ?? index * 137.5 + 90) * DEG - (TAU * time) / 86164;
  const tilt = sat.inclination * DEG;
  const sn = Math.sin(node),
    cn = Math.cos(node);
  const st = Math.sin(tilt),
    ct = Math.cos(tilt);
  return (phase: number): Point3 => {
    const a = radius * Math.cos(phase),
      b = radius * Math.sin(phase);
    return { x: sn * a + cn * ct * b, y: b * st, z: cn * a - sn * ct * b };
  };
}

function camera(lon: number, lat: number) {
  const sl = Math.sin(lon),
    cl = Math.cos(lon),
    sp = Math.sin(lat),
    cp = Math.cos(lat);
  return ({ x, y, z }: Point3): Point3 => {
    const depth = x * sl + z * cl;
    return {
      x: x * cl - z * sl,
      y: y * cp - depth * sp,
      z: y * sp + depth * cp,
    };
  };
}

const stars = (() => {
  let seed = 71391;
  const random = () => {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return seed / 4294967296;
  };
  return Array.from({ length: 148 }, () => [
    random(),
    random(),
    random(),
    random(),
  ]);
})();

function drawStars(
  ctx: CanvasRenderingContext2D,
  width: number,
  height: number,
) {
  const count = Math.min(stars.length, Math.round((width * height) / 3300));
  for (let i = 0; i < count; i++) {
    const [u, v, strength, tone] = stars[i];
    const x = u * width,
      y = v * height;
    ctx.beginPath();
    ctx.fillStyle =
      tone < 0.24
        ? `rgba(209,207,180,${0.22 + strength * 0.52})`
        : `rgba(167,201,221,${0.16 + strength * 0.65})`;
    ctx.arc(x, y, 0.34 + strength ** 3 * 0.73, 0, TAU);
    ctx.fill();
  }
}

function drawArc(
  ctx: CanvasRenderingContext2D,
  points: Point3[],
  front: boolean,
  x: number,
  y: number,
  radius: number,
) {
  ctx.beginPath();
  const first = points[0];
  if (!first) return;
  const visible = (point: Point3) => (front ? point.z >= 0 : point.z <= 0);
  if (visible(first)) ctx.moveTo(x + first.x * radius, y - first.y * radius);
  for (let i = 1; i < points.length; i++) {
    const previous = points[i - 1],
      next = points[i];
    const enters = visible(next),
      leaves = visible(previous);
    if (enters !== leaves) {
      const t = previous.z / (previous.z - next.z);
      const px = x + (previous.x + (next.x - previous.x) * t) * radius;
      const py = y - (previous.y + (next.y - previous.y) * t) * radius;
      if (enters) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    }
    if (enters) ctx.lineTo(x + next.x * radius, y - next.y * radius);
  }
  ctx.stroke();
}

// Clip against the projected Earth disk, not the whole rear hemisphere.
// Rear-side orbit segments outside the limb are still visible.
function drawVisibleTrack(
  ctx: CanvasRenderingContext2D,
  points: Point3[],
  cx: number,
  cy: number,
  radius: number,
) {
  ctx.beginPath();
  for (let i = 1; i < points.length; i++) {
    const a = points[i - 1],
      b = points[i];
    const dx = b.x - a.x,
      dy = b.y - a.y,
      dz = b.z - a.z;
    const cuts = [0, 1];
    if (dz !== 0) {
      const t = -a.z / dz;
      if (t > 0 && t < 1) cuts.push(t);
    }
    const A = dx * dx + dy * dy,
      B = 2 * (a.x * dx + a.y * dy),
      C = a.x * a.x + a.y * a.y - 1;
    const discriminant = B * B - 4 * A * C;
    if (A > 1e-16 && discriminant >= 0) {
      const root = Math.sqrt(discriminant);
      for (const t of [(-B - root) / (2 * A), (-B + root) / (2 * A)])
        if (t > 0 && t < 1) cuts.push(t);
    }
    cuts.sort((a, b) => a - b);
    for (let j = 1; j < cuts.length; j++) {
      const start = cuts[j - 1],
        end = cuts[j],
        mid = (start + end) / 2;
      if (end - start < 1e-12) continue;
      const x = a.x + dx * mid,
        y = a.y + dy * mid,
        z = a.z + dz * mid;
      if (z < 0 && x * x + y * y < 1) continue;
      ctx.moveTo(
        cx + (a.x + dx * start) * radius,
        cy - (a.y + dy * start) * radius,
      );
      ctx.lineTo(
        cx + (a.x + dx * end) * radius,
        cy - (a.y + dy * end) * radius,
      );
    }
  }
  ctx.stroke();
}

function atmosphere(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  r: number,
) {
  const glow = ctx.createRadialGradient(x, y, r * 0.97, x, y, r * 1.12);
  glow.addColorStop(0, "rgba(55,153,243,.37)");
  glow.addColorStop(0.22, "rgba(34,117,207,.16)");
  glow.addColorStop(0.55, "rgba(24,95,169,.062)");
  glow.addColorStop(1, "rgba(18,70,130,0)");
  ctx.fillStyle = glow;
  ctx.fillRect(x - r * 1.12, y - r * 1.12, r * 2.24, r * 2.24);
}

function globeScene(
  root: HTMLDivElement,
  canvas: HTMLCanvasElement,
  current: () => GlobeProps,
) {
  const ctx = canvas.getContext("2d");
  const origin = () => {
    const { centerTarget, target } = current();
    return centerTarget && target
      ? [target.lon * DEG, target.lat * DEG]
      : [INITIAL_LON, INITIAL_LAT];
  };
  let [lon, lat] = origin();
  let frame = 0,
    closed = false;
  let drag: {
    id: number;
    x: number;
    y: number;
    lon: number;
    lat: number;
  } | null = null;
  let globe: ReturnType<typeof createEarthSurface> | undefined;
  let lastReset = current().resetKey;
  let radius = 150;

  function draw() {
    frame = 0;
    if (closed || !ctx) return;
    const { satellites, selectedId, showOrbits, time, zoom, resetKey } =
      current();
    if (resetKey !== lastReset) {
      [lon, lat] = origin();
      lastReset = resetKey;
      drag = null;
      delete root.dataset.dragging;
    }
    const w = root.clientWidth,
      h = root.clientHeight;
    if (w < 2 || h < 2) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const dw = Math.round(w * dpr),
      dh = Math.round(h * dpr);
    if (canvas.width !== dw || canvas.height !== dh) {
      canvas.width = dw;
      canvas.height = dh;
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    drawStars(ctx, w, h);
    const cx = w * 0.5,
      cy = h * 0.49;
    radius =
      Math.min(w * 0.283, h * 0.35) * Math.max(0.55, Math.min(2.1, zoom));
    const project = camera(lon, lat);
    const { target, replay } = current();
    const orbitTrack =
      replay?.track.map((p) =>
        project(geographicalPoint(p.lat, p.lon, p.altKm)),
      ) ?? [];
    const trajectories = satellites.map((sat, i) => {
      const path = pathFor(sat, i, time);
      const phase =
        sat.phase * DEG + (TAU * time) / (Math.max(1, sat.period) * 60);
      const points = showOrbits
        ? Array.from({ length: 193 }, (_, k) => project(path((k * TAU) / 192)))
        : [];
      return { sat, points, pos: project(path(phase)) };
    });
    ctx.save();
    ctx.lineCap = "round";
    if (showOrbits) {
      for (const { sat, points } of trajectories) {
        ctx.strokeStyle = sat.id === selectedId ? GOLD : sat.color;
        ctx.globalAlpha = sat.id === selectedId ? 0.5 : 0.23;
        ctx.lineWidth = sat.id === selectedId ? 1.1 : 0.72;
        drawArc(ctx, points, false, cx, cy, radius);
      }
    }
    ctx.globalAlpha = 1;
    atmosphere(ctx, cx, cy, radius);
    if (globe) {
      const surface = globe.get(
        Math.min(1000, Math.max(120, Math.ceil(radius * 2 * dpr))),
        lon,
        lat,
      );
      ctx.drawImage(surface, cx - radius, cy - radius, radius * 2, radius * 2);
    } else {
      // The local bitmap can still be decoding on the first frame.
      const wash = ctx.createRadialGradient(
        cx - radius * 0.35,
        cy - radius * 0.36,
        0,
        cx,
        cy,
        radius,
      );
      wash.addColorStop(0, "#294f69");
      wash.addColorStop(1, "#071320");
      ctx.fillStyle = wash;
      ctx.beginPath();
      ctx.arc(cx, cy, radius, 0, TAU);
      ctx.fill();
    }
    const edge = ctx.createLinearGradient(
      cx - radius,
      cy - radius,
      cx + radius,
      cy + radius,
    );
    edge.addColorStop(0, "rgba(141,219,255,.82)");
    edge.addColorStop(0.53, "rgba(84,157,214,.48)");
    edge.addColorStop(1, "rgba(53,99,139,.18)");
    ctx.strokeStyle = edge;
    ctx.lineWidth = 1.12;
    ctx.beginPath();
    ctx.arc(cx, cy, radius - 0.35, 0, TAU);
    ctx.stroke();
    if (showOrbits) {
      for (const { sat, points } of trajectories) {
        ctx.strokeStyle = sat.id === selectedId ? GOLD : sat.color;
        ctx.globalAlpha = sat.id === selectedId ? 0.86 : 0.57;
        ctx.lineWidth = sat.id === selectedId ? 1.42 : 0.86;
        drawArc(ctx, points, true, cx, cy, radius);
      }
    }
    if (current().constellation) {
      const scene = current().constellation!;
      const labels: { name: string; x: number; y: number; color: string }[] =
        [];
      for (const [name, samples] of Object.entries(scene.tracks)) {
        const points = samples.map((p) =>
          project(geographicalPoint(p.lat, p.lon, p.altKm)),
        );
        const chosen = name === scene.selected;
        const fade = scene.opacity ?? 1;
        const color = ["SCS-01-01", "SCS-01-02"].includes(name)
          ? "#eac783"
          : "#8bead7";
        if (showOrbits) {
          if (scene.closed) {
            // A continuous, faint full ellipse also reveals the part behind Earth.
            ctx.strokeStyle = color;
            ctx.globalAlpha = 0.24;
            ctx.lineWidth = 0.8;
            ctx.beginPath();
            points.forEach((p, i) => {
              const x = cx + p.x * radius,
                y = cy - p.y * radius;
              if (i === 0) ctx.moveTo(x, y);
              else ctx.lineTo(x, y);
            });
            ctx.closePath();
            ctx.stroke();
          }
          // A dark under-stroke keeps real trajectories legible over clouds.
          ctx.strokeStyle = "#061723";
          ctx.globalAlpha = 0.25 * fade;
          ctx.lineWidth = 2.1;
          drawVisibleTrack(ctx, points, cx, cy, radius);
          ctx.strokeStyle = chosen ? "#ffe0a1" : color;
          ctx.globalAlpha = 0.43 * fade;
          ctx.lineWidth = chosen ? 1.3 : 0.9;
          drawVisibleTrack(ctx, points, cx, cy, radius);
        }
        ctx.globalAlpha = fade;
        const sampleIndex =
          scene.closed && scene.periods?.[name]
            ? (((scene.elapsed ?? 0) % scene.periods[name]) /
                scene.periods[name]) *
              (samples.length - 1)
            : scene.index;
        const lo = Math.floor(sampleIndex),
          fraction = sampleIndex - lo;
        const first = samples[lo],
          next = samples[Math.min(lo + 1, samples.length - 1)];
        if (!first || !next) continue;
        const lonDelta = ((next.lon - first.lon + 540) % 360) - 180;
        const point = project(
          geographicalPoint(
            first.lat + (next.lat - first.lat) * fraction,
            first.lon + lonDelta * fraction,
            first.altKm + (next.altKm - first.altKm) * fraction,
          ),
        );
        if (point.z >= 0 || point.x ** 2 + point.y ** 2 > 1) {
          const x = cx + point.x * radius,
            y = cy - point.y * radius;
          ctx.save();
          ctx.translate(x, y);
          ctx.fillStyle = "#071722dd";
          ctx.beginPath();
          ctx.arc(0, 0, 11, 0, TAU);
          ctx.fill();
          ctx.rotate(-Math.PI / 5);
          ctx.scale(1.35, 1.35);
          ctx.fillStyle = "#f2fffa";
          ctx.shadowColor = color;
          ctx.shadowBlur = 9;
          ctx.fillRect(-2.5, -3.5, 5, 7);
          ctx.shadowBlur = 0;
          ctx.fillStyle = color;
          ctx.fillRect(-10, -3.5, 6, 7);
          ctx.fillRect(4, -3.5, 6, 7);
          ctx.strokeStyle = "#193e48";
          ctx.lineWidth = 0.7;
          for (const wing of [-10, 4]) {
            ctx.strokeRect(wing, -3.5, 6, 7);
            ctx.beginPath();
            ctx.moveTo(wing + 3, -3.5);
            ctx.lineTo(wing + 3, 3.5);
            ctx.moveTo(wing, 0);
            ctx.lineTo(wing + 6, 0);
            ctx.stroke();
          }
          ctx.strokeStyle = "#f2fffa";
          ctx.beginPath();
          ctx.moveTo(-4, 0);
          ctx.lineTo(4, 0);
          ctx.stroke();
          ctx.restore();
          if (scene.labels || chosen) labels.push({ name, x, y, color });
        }
      }
      // Side columns and ordered vertical spacing keep clustered satellites readable.
      ctx.font = "600 11px ui-monospace, monospace";
      const labelWidth = 96,
        labelHeight = 25,
        gap = 30;
      for (const left of [true, false]) {
        const column = labels
          .filter((p) => p.x < cx === left)
          .sort((a, b) => a.y - b.y);
        const ys = column.map((p) =>
          Math.max(14, Math.min(h - labelHeight - 14, p.y - labelHeight / 2)),
        );
        for (let i = 1; i < ys.length; i++)
          ys[i] = Math.max(ys[i], ys[i - 1] + gap);
        if (ys.length)
          ys[ys.length - 1] = Math.min(ys[ys.length - 1], h - labelHeight - 14);
        for (let i = ys.length - 2; i >= 0; i--)
          ys[i] = Math.min(ys[i], ys[i + 1] - gap);
        column.forEach((p, i) => {
          const labelX = left
            ? Math.max(12, cx - radius - labelWidth - 30)
            : Math.min(w - labelWidth - 12, cx + radius + 30);
          const labelY = ys[i],
            edge = left ? labelX + labelWidth : labelX;
          ctx.globalAlpha = 0.72 * (scene.opacity ?? 1);
          ctx.strokeStyle = p.color;
          ctx.lineWidth = 0.8;
          ctx.beginPath();
          ctx.moveTo(p.x, p.y);
          ctx.lineTo(edge + (left ? 14 : -14), labelY + labelHeight / 2);
          ctx.lineTo(edge, labelY + labelHeight / 2);
          ctx.stroke();
          ctx.globalAlpha = scene.opacity ?? 1;
          ctx.fillStyle = "#091925ee";
          ctx.beginPath();
          ctx.roundRect(labelX, labelY, labelWidth, labelHeight, 5);
          ctx.fill();
          ctx.strokeStyle = p.color + "77";
          ctx.lineWidth = 0.7;
          ctx.stroke();
          ctx.fillStyle = p.color;
          ctx.fillText(p.name, labelX + 10, labelY + 16.5);
        });
      }
      ctx.globalAlpha = 1;
    }
    if (orbitTrack.length) {
      ctx.strokeStyle = "#ecc475";
      ctx.lineWidth = 2;
      drawVisibleTrack(ctx, orbitTrack, cx, cy, radius);
      const position = orbitTrack[replay!.index];
      if (
        position &&
        (position.z >= 0 || position.x ** 2 + position.y ** 2 > 1)
      ) {
        const x = cx + position.x * radius,
          y = cy - position.y * radius;
        ctx.fillStyle = "#f8d890";
        ctx.beginPath();
        ctx.arc(x, y, 4.5, 0, TAU);
        ctx.fill();
        ctx.font = "600 11px ui-monospace, monospace";
        const label = replay!.satellite;
        const labelX = Math.max(
          5,
          Math.min(w - ctx.measureText(label).width - 8, x + 10),
        );
        ctx.strokeStyle = "#091725";
        ctx.lineWidth = 3;
        ctx.strokeText(label, labelX, y - 8);
        ctx.fillText(label, labelX, y - 8);
      }
    }
    ctx.restore();

    const pin = root.querySelector<HTMLElement>("[data-ground-target]");
    if (pin && target) {
      const p = project(geographicalPoint(target.lat, target.lon));
      pin.hidden = p.z <= 0;
      pin.style.left = cx + radius * p.x + "px";
      pin.style.top = cy - radius * p.y + "px";
    }
    const active: Marker[] = [];
    for (const { sat, pos } of trajectories) {
      const x = cx + pos.x * radius,
        y = cy - pos.y * radius;
      if (
        (pos.z < 0 && pos.x * pos.x + pos.y * pos.y < 1) ||
        x < 10 ||
        y < 10 ||
        x > w - 10 ||
        y > h - 10
      )
        continue;
      let side = x >= cx ? 1 : -1;
      if (x < 92) side = 1;
      if (x > w - 92) side = -1;
      active.push({
        id: sat.id,
        x,
        y,
        z: pos.z,
        side,
        labelY: Math.max(21, Math.min(h - 22, y - 8)),
      });
    }
    // Reflow only labels sharing the same screen neighborhood.
    for (const side of [-1, 1]) {
      const occupied = active
        .filter((p) => p.side === side)
        .sort((a, b) => a.labelY - b.labelY);
      for (let i = 1; i < occupied.length; i++) {
        for (let j = 0; j < i; j++)
          if (Math.abs(occupied[i].x - occupied[j].x) < 99)
            occupied[i].labelY = Math.min(
              h - 17,
              Math.max(occupied[i].labelY, occupied[j].labelY + 24),
            );
      }
    }
    root
      .querySelectorAll<HTMLButtonElement>("[data-satellite]")
      .forEach((button) => {
        const marker = active.find((p) => p.id === button.dataset.satellite);
        button.hidden = !marker;
        if (!marker) return;
        const selected = marker.id === selectedId;
        const offset = marker.side * (selected ? 32 : 24);
        button.dataset.side = marker.side < 0 ? "left" : "right";
        button.style.left = `${marker.x}px`;
        button.style.top = `${marker.y}px`;
        button.style.setProperty("--label-x", `${offset}px`);
        button.style.setProperty("--label-y", `${marker.labelY - marker.y}px`);
        button.style.zIndex = selected ? "5" : String(marker.z > 0 ? 3 : 2);
        ctx.strokeStyle = selected
          ? "rgba(241,206,137,.78)"
          : "rgba(153,199,212,.42)";
        ctx.lineWidth = 0.85;
        ctx.beginPath();
        ctx.moveTo(marker.x + marker.side * 9, marker.y - 1);
        ctx.lineTo(marker.x + marker.side * 17, marker.labelY);
        ctx.lineTo(marker.x + offset, marker.labelY);
        ctx.stroke();
      });
  }
  function requestDraw() {
    if (!closed && !frame) frame = requestAnimationFrame(draw);
  }
  if (ctx) {
    void loadEarthImage()
      .then((image) => {
        if (closed) return;
        globe = createEarthSurface(image);
        requestDraw();
      })
      .catch(() => {
        root.dataset.fallback = "true";
      });
  } else root.dataset.fallback = "true";
  const observer = new ResizeObserver(requestDraw);
  observer.observe(root);
  const down = (e: PointerEvent) => {
    if (e.button !== 0 || (e.target as HTMLElement).closest("button") || drag)
      return;
    drag = { id: e.pointerId, x: e.clientX, y: e.clientY, lon, lat };
    root.setPointerCapture(e.pointerId);
    root.dataset.dragging = "true";
  };
  const move = (e: PointerEvent) => {
    if (!drag || drag.id !== e.pointerId) return;
    lon = drag.lon - (e.clientX - drag.x) / Math.max(50, radius);
    lat = Math.max(
      -1.49,
      Math.min(1.49, drag.lat + (e.clientY - drag.y) / Math.max(50, radius)),
    );
    requestDraw();
  };
  const up = (e: PointerEvent) => {
    if (!drag || drag.id !== e.pointerId) return;
    drag = null;
    delete root.dataset.dragging;
  };
  const key = (e: KeyboardEvent) => {
    if (e.target !== root) return;
    if (e.key === "ArrowRight") lon += 0.12;
    else if (e.key === "ArrowLeft") lon -= 0.12;
    else if (e.key === "ArrowUp") lat = Math.min(1.49, lat + 0.12);
    else if (e.key === "ArrowDown") lat = Math.max(-1.49, lat - 0.12);
    else return;
    e.preventDefault();
    requestDraw();
  };
  root.addEventListener("pointerdown", down);
  root.addEventListener("pointermove", move);
  root.addEventListener("lostpointercapture", up);
  root.addEventListener("pointerup", up);
  root.addEventListener("pointercancel", up);
  root.addEventListener("keydown", key);
  requestDraw();
  return {
    requestDraw,
    release() {
      closed = true;
      cancelAnimationFrame(frame);
      observer.disconnect();
      globe?.release();
      root.removeEventListener("pointerdown", down);
      root.removeEventListener("pointermove", move);
      root.removeEventListener("lostpointercapture", up);
      root.removeEventListener("pointerup", up);
      root.removeEventListener("pointercancel", up);
      root.removeEventListener("keydown", key);
    },
  };
}

function SatelliteGlyph() {
  return (
    <svg className="zju-orbit-icon" viewBox="-13 -10 26 20" aria-hidden="true">
      <g
        transform="rotate(-25)"
        stroke="currentColor"
        strokeWidth="1.05"
        strokeLinejoin="round"
      >
        <path d="M-6 0H6 M0-4v-2" />
        <path
          d="M-10.8-3.1h6v6.2h-6z M4.8-3.1h6v6.2h-6z"
          fill="currentColor"
          fillOpacity=".36"
        />
        <path d="M-7.8-3v6 M7.8-3v6 M-10.4 0h5.2 M5.2 0h5.2" strokeWidth=".6" />
        <path d="M-2.6-3.4h5.2v6.8h-5.2z" fill="currentColor" />
      </g>
    </svg>
  );
}

export default function OrbitGlobe(props: GlobeProps) {
  const root = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const latest = useRef(props);
  const scene = useRef<ReturnType<typeof globeScene> | null>(null);
  useLayoutEffect(() => {
    scene.current = globeScene(
      root.current!,
      canvas.current!,
      () => latest.current,
    );
    return () => {
      scene.current?.release();
      scene.current = null;
    };
  }, []);
  useLayoutEffect(() => {
    latest.current = props;
    scene.current?.requestDraw();
  }, [props]);
  return (
    <div
      ref={root}
      className="zju-orbit-globe"
      role="group"
      tabIndex={0}
      aria-label="轨道地球视图，可拖动或使用方向键旋转。轨道高度按比例放大。"
    >
      <canvas aria-hidden="true" ref={canvas} />
      {props.target &&
        (props.onTarget ? (
          <button
            type="button"
            className="gs-map-pin"
            data-ground-target
            hidden
            onClick={props.onTarget}
            aria-label={`规划${props.target.name}的成像窗口`}
          >
            <i />
            <span>{props.target.name} ›</span>
          </button>
        ) : (
          <span className="gs-map-pin" data-ground-target hidden>
            <i />
            <span>{props.target.name}</span>
          </span>
        ))}
      {props.satellites.map((sat) => (
        <button
          key={sat.id}
          data-satellite={sat.id}
          hidden
          type="button"
          className="zju-orbit-marker"
          aria-label={`选择${sat.name}（${sat.id}）`}
          aria-pressed={sat.id === props.selectedId}
          onClick={() => props.onSelect(sat.id)}
        >
          <SatelliteGlyph />
          <span className="zju-orbit-label" aria-hidden="true">
            {sat.id}
          </span>
        </button>
      ))}
    </div>
  );
}
