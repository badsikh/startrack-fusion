"""Register this QwenPaw plugin and create its separate console build directory."""

import importlib.util
import os
from pathlib import Path
import sys

root = Path(__file__).resolve().parent
state = Path(os.environ["QWENPAW_WORKING_DIR"]).resolve()
console = Path(importlib.util.find_spec("qwenpaw").origin).parent / "console"
public = root.parent / "startrack-public"
if not (
    state / "workspaces/guihua/skills/sat-planning/scripts/archive_plan.py"
).is_file():
    sys.exit("请先恢复 guihua 并将 archive_plan.py 安装到 sat-planning/scripts。")
public.mkdir(mode=0o700, exist_ok=True)


def link(path, target):
    if path.is_symlink() and path.resolve() == target.resolve():
        return
    path.symlink_to(target)


(state / "plugins").mkdir(exist_ok=True)
link(state / "plugins/startrack", root)
for entry in console.iterdir():
    if entry.name == "assets" or entry.suffix in {".svg", ".png", ".ico"}:
        link(public / entry.name, entry)
link(public / "startrack", root / "web")
link(public / "plan.html", root / "web/index.html")
redirect = '<script>if (location.pathname === "/" && !location.search) location.replace("/plan.html"+location.hash);</script>'
index = (console / "index.html").read_text().replace("<head>", "<head>" + redirect, 1)
(public / "index.html").write_text(index)
(public / "demo.html").write_text(
    '<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="0;url=/plan.html"><a href="/plan.html">打开星轨</a>'
)
print("QWENPAW_CONSOLE_STATIC_DIR=" + str(public))
