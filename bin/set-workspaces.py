import json
import os
from pathlib import Path

os.umask(0o077)
state = Path(__file__).resolve().parents[1] / "state"
config_file = state / "config.json"
config = json.loads(config_file.read_text())
updates = {}
for name, profile in config["agents"]["profiles"].items():
    workspace = (state / "workspaces" / name).resolve()
    if workspace.parent != state / "workspaces":
        raise ValueError("Unexpected workspace location")
    agent_file = workspace / "agent.json"
    agent = json.loads(agent_file.read_text())
    profile["workspace_dir"] = str(workspace)
    agent["workspace_dir"] = str(workspace)
    updates[agent_file] = agent
updates[config_file] = config
for path, value in updates.items():
    temporary = path.with_suffix(".linux.tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(path)
print(f"Configured {len(updates) - 1} Linux workspaces")
