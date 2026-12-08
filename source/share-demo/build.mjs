import {readFile, writeFile, mkdir, copyFile} from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import {fileURLToPath} from "node:url";
import {createHash} from "node:crypto";
import { createRequire } from "node:module";
const requireConsole = createRequire(new URL("../console/package.json", import.meta.url));
const requireVite = createRequire(requireConsole.resolve("vite"));
const esbuild = requireVite("esbuild");

const work = dirname(fileURLToPath(import.meta.url));
const repo = resolve(work, "../console");
const source = join(repo,"src/pages/GroundStation");
const station = join(work, "station");
const output = resolve(work,"../../demo/卫星地面工作台.html");
await mkdir(join(station, "assets"), {recursive:true});
await mkdir(dirname(output), {recursive:true});

const common = ["OrbitPanel.tsx","OrbitGlobe.tsx","TelemetryPanel.tsx","earthSurface.ts","stationModel.ts","station.css","assets/blue-marble-2002.jpg"];
await Promise.all(common.map(name => copyFile(join(source,name),join(station,name))));
await copyFile(join(repo,"public/zju-mark.png"),join(station,"assets/university.png"));
const publicSimulation = await readFile(join(source,"groundOps.ts"), "utf8");
const start = publicSimulation.indexOf("const assetNumbers:");
if (start < 0) throw Error("Could not isolate simulation operations");
await writeFile(join(station,"groundOps.ts"), 'import { demoAssets } from "./stationModel";\n' + publicSimulation.slice(start));

const panel = await readFile(join(source, "CommandPanel.tsx"), "utf8");
function replaceChecked(text, from, to) {
  if (!text.includes(from)) throw Error("Review shared panel source before packaging");
  return text.replace(from, to);
}
const handler = panel.indexOf("  function sendToExpert()");
const section = panel.indexOf("  return (\n    <section", handler);
if (handler < 0 || section < 0) throw Error("Review expert handoff before packaging");
let offline = panel.slice(0, handler) + panel.slice(section);
offline = replaceChecked(offline, "  handoff: (agentId: string, draft: string) => Promise<void>;\n", "");
offline = replaceChecked(offline, "  handoff,\n", "");
offline = replaceChecked(offline, "onClick={sendToExpert}", "onClick={experts}");
offline = replaceChecked(offline, '{feedback || request.trim() ? "带入专业智能体会话" : "专业智能体会话"}', "查看专业智能体角色");
await writeFile(join(station, "CommandPanel.tsx"), offline);
const css = await readFile(join(source, "orbit-globe.css"), "utf8");
await writeFile(join(station, "orbit-globe.css"), replaceChecked(css,'url("./assets/blue-marble-2002.jpg")', "var(--share-earth)"));

const bundle = await esbuild.build({
  absWorkingDir:work,entryPoints:["ShareApp.tsx"],outdir:"build",entryNames:"bundle",
  nodePaths:[join(repo,"node_modules")], bundle:true,minify:true,write:false,metafile:true,
  target:["es2020"],platform:"browser",format:"iife",jsx:"automatic",charset:"utf8",
  define:{"process.env.NODE_ENV":'"production"'},loader:{".jpg":"dataurl",".png":"dataurl"},legalComments:"eof",
});
const allowedPackages = ["react","react-dom","scheduler","lucide-react"];
for (const file of Object.keys(bundle.metafile.inputs)) {
  if (file==='ShareApp.tsx' || file==='share.css' || file.startsWith('station/')) continue;
  if (allowedPackages.some(pkg => file.includes("/node_modules/" + pkg + "/"))) continue;
  throw Error("Unexpected build input: " + file);
}
await writeFile(join(work,"inputs.json"), JSON.stringify(Object.keys(bundle.metafile.inputs).filter(file => file.startsWith("station/") || file.startsWith("Share")),null,2));
const js = bundle.outputFiles.find(f=>f.path.endsWith(".js")).text.replace(/<\/script/gi,"<\\/script");
const styles = bundle.outputFiles.find(f=>f.path.endsWith(".css")).text;
const sha = createHash("sha256").update(js).digest("base64");
const policy = "default-src 'none'; script-src 'sha256-"+sha+"'; style-src 'unsafe-inline'; img-src data:; connect-src 'none'; form-action 'none'; base-uri 'none'; object-src 'none'";
const html = `<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="${policy}">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="description" content="卫星地面工作台离线演示。六颗模拟卫星的轨道、遥测、成像窗口与仿真指令。">
<meta name="theme-color" content="#080f16"><link rel="icon" href="data:,">
<title>卫星地面工作台 · 离线演示</title><style>${styles}</style></head>
<body><div id="app"><noscript>请使用支持 JavaScript 的浏览器打开卫星地面工作台离线演示。</noscript></div><script>${js}</script></body></html>`;
await writeFile(output, html);
console.log("bytes",Buffer.byteLength(html),"inputs",Object.keys(bundle.metafile.inputs).length,"script-sha256",sha);
