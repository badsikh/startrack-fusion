#!/usr/bin/env python3
"""
经验蒸馏引擎 — 核心脚本
解析 Agent 会话日志 → 识别 4 种试错模式 → 去重 → 分级 → 注入

用法:
    python3 distiller.py --agent gande_v2
    python3 distiller.py --agent gande_v2 --session-file /path/to/session.json
    python3 distiller.py --agent gande_v2 --dry-run
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# ── 常量 ──────────────────────────────────────────────

QWENPAW_HOME = Path(os.environ.get("QWENPAW_WORKING_DIR", Path.home() / ".qwenpaw"))
WORKSPACES_DIR = QWENPAW_HOME / "workspaces"

# 文件读取类工具
FILE_READ_TOOLS = {"read_file", "grep_search", "glob_search"}
# 可能有错误输出的工具
ERROR_PRONE_TOOLS = {"execute_shell_command", "write_file"}

# 经验注入位置
INJECT_TARGETS = {
    "hard": "SOUL.md",       # 🔴 硬约束
    "rule": "AGENTS.md",     # 🟡 操作规则
    "ref": "MEMORY.md",      # 🟢 参考知识
}

# ── 数据结构 ──────────────────────────────────────────

class ToolCall:
    """单个工具调用记录"""
    def __init__(self, call_id: str, name: str, input_params: dict,
                 result_text: str = "", is_error: bool = False,
                 msg_index: int = 0):
        self.id = call_id
        self.name = name
        self.input = input_params
        self.result_text = result_text
        self.is_error = is_error
        self.msg_index = msg_index

    def __repr__(self):
        path = self.input.get("file_path", self.input.get("command", ""))[:60]
        status = "❌" if self.is_error else "✅"
        return f"ToolCall({self.name} {status} {path})"


class Experience:
    """一条蒸馏出的经验"""
    def __init__(self, pattern: str, tier: str, rule: str,
                 trigger_condition: str, evidence: str,
                 session_id: str = "", agent_id: str = ""):
        self.pattern = pattern       # 文件定位 / 参数修正 / 流程跳过 / 函数替换
        self.tier = tier             # hard / rule / ref
        self.rule = rule             # 简练的决策指令
        self.trigger = trigger_condition  # 什么时候适用
        self.evidence = evidence     # 试错路径简述
        self.date = datetime.now().strftime("%Y-%m-%d")
        self.session_id = session_id
        self.agent_id = agent_id

    def to_markdown(self, index: int = 1) -> str:
        tier_emoji = {"hard": "🔴", "rule": "🟡", "ref": "🟢"}
        return (
            f"## 经验 #{index}（自动蒸馏）\n"
            f"- **日期**：{self.date}\n"
            f"- **模式**：{self.pattern}\n"
            f"- **层级**：{tier_emoji.get(self.tier, '⚪')} {self.tier}\n"
            f"- **触发条件**：{self.trigger}\n"
            f"- **规则**：{self.rule}\n"
            f"- **证据**：{self.evidence}\n"
        )

    def fingerprint(self) -> str:
        """生成去重指纹：模式 + 触发条件 + 规则关键词"""
        # 提取规则中的关键名词和动词，忽略具体路径
        keywords = re.findall(r'[\u4e00-\u9fff]{2,}|[a-zA-Z_]{3,}', self.rule)
        return f"{self.pattern}|{self.trigger[:40]}|{'+'.join(keywords[:5])}"


# ── 日志解析 ──────────────────────────────────────────

def parse_session(session_path: str) -> List[ToolCall]:
    """解析会话 JSON，提取完整工具调用序列（含结果）"""
    with open(session_path, "r") as f:
        data = json.load(f)

    messages = data.get("agent", {}).get("memory", {}).get("content", [])
    if not messages:
        # 尝试其他可能的键名
        messages = data.get("messages", [])

    # 第一遍：收集所有 tool_use
    tool_uses: Dict[str, dict] = {}  # call_id → tool_use info
    for mi, msg in enumerate(messages):
        if not isinstance(msg, list) or len(msg) < 1:
            continue
        meta = msg[0] if isinstance(msg[0], dict) else {}
        for block in meta.get("content", []):
            if isinstance(block, dict) and block.get("type") == "tool_use":
                tool_uses[block["id"]] = {
                    "name": block.get("name", ""),
                    "input": block.get("input", {}),
                    "msg_index": mi,
                }

    # 第二遍：收集所有 tool_result
    tool_results: Dict[str, tuple] = {}  # call_id → (result_text, is_error)
    for msg in messages:
        if not isinstance(msg, list) or len(msg) < 1:
            continue
        meta = msg[0] if isinstance(msg[0], dict) else {}
        for block in meta.get("content", []):
            if isinstance(block, dict) and block.get("type") == "tool_result":
                call_id = block.get("id", "")
                output = block.get("output", [])
                result_text = ""
                is_error = False
                if isinstance(output, list) and output:
                    text = output[0].get("text", "") if isinstance(output[0], dict) else str(output[0])
                    result_text = text
                    # 检测错误
                    is_error = _is_error_result(block.get("name", ""), text)
                tool_results[call_id] = (result_text, is_error)

    # 第三遍：组装 ToolCall 列表（按 msg_index 排序）
    calls = []
    for call_id, info in tool_uses.items():
        result_text, is_error = tool_results.get(call_id, ("", False))
        calls.append(ToolCall(
            call_id=call_id,
            name=info["name"],
            input_params=info["input"],
            result_text=result_text,
            is_error=is_error,
            msg_index=info["msg_index"],
        ))

    calls.sort(key=lambda c: c.msg_index)
    return calls


def _is_error_result(tool_name: str, text: str) -> bool:
    """判断工具调用结果是否为错误"""
    if not text:
        return False
    # shell 命令返回非零/错误关键词
    if tool_name == "execute_shell_command":
        error_patterns = [
            r"\bError\b", r"\bTraceback\b", r"\bcommand not found\b",
            r"\bNo such file\b", r"\bPermission denied\b",
            r"\bModuleNotFoundError\b", r"\bImportError\b",
            r"\bSyntaxError\b", r"\bexit status [1-9]\b",
        ]
        for pat in error_patterns:
            if re.search(pat, text, re.IGNORECASE):
                return True
    elif tool_name == "read_file":
        # 空文件或文件不存在
        if "Error:" in text or "No such file" in text:
            return True
    elif tool_name == "write_file":
        if "Error:" in text:
            return True
    return False


# ── 模式匹配 ──────────────────────────────────────────

def _is_standard_exploration(file_path: str) -> bool:
    """判断文件是否属于标准探索流程（读 config、SKILL.md、模块文档等），不应标记为试错"""
    if not file_path:
        return False
    path_lower = file_path.lower()
    # 配置类文件
    if "configs/" in path_lower or path_lower.endswith(".yaml") or path_lower.endswith(".yml"):
        return True
    # 文档类文件
    doc_patterns = ["skill.md", "readme", "profile.md", "soul.md", "agents.md",
                    "memory.md", "modules/", "heartbeat.md"]
    for pat in doc_patterns:
        if pat in path_lower:
            return True
    return False


def _extract_file_path(call: ToolCall) -> str:
    """从工具调用中提取文件路径"""
    return call.input.get("file_path",
           call.input.get("path",
           call.input.get("pattern", "")))


def match_file_location(calls: List[ToolCall]) -> List[Experience]:
    """
    模式 1：文件定位（v1.1 优化）
    
    改进：
    - 排除标准探索文件（config、SKILL.md、modules 等）
    - 只标记「返回错误」或「路径明显无关」的读取为试错
    - 避免把「读 config → 读 SKILL.md → 读代码」这种正常流程当试错
    """
    experiences = []
    # 仅保留非标准探索的文件读取调用
    file_calls = [
        (i, c) for i, c in enumerate(calls)
        if c.name in FILE_READ_TOOLS and not _is_standard_exploration(_extract_file_path(c))
    ]

    if len(file_calls) < 2:
        return experiences

    i = 0
    while i < len(file_calls) - 1:
        cluster = [file_calls[i]]
        j = i + 1
        while j < len(file_calls):
            gap = file_calls[j][0] - cluster[-1][0]
            if gap <= 3:
                prev_paths = {_extract_file_path(c[1]) for c in cluster}
                curr_path = _extract_file_path(file_calls[j][1])
                if curr_path and curr_path not in prev_paths:
                    cluster.append(file_calls[j])
            else:
                break
            j += 1

        if len(cluster) >= 3:  # 至少 3 个不同文件
            # 分类：返回错误的 vs 成功的
            errors = [c for c in cluster if c[1].is_error]
            successes = [c for c in cluster if not c[1].is_error]

            # 必须有至少 2 个不同的错误读取 OR 2 个错误 + 1 个成功
            if len(errors) >= 2 or (len(errors) >= 1 and len(successes) >= 1):
                wasted = [c[1] for c in errors]

                # 如果有成功读取，把最后一个成功作为"最终定位"
                if successes:
                    final = successes[-1][1]
                else:
                    final = cluster[-1][1]

                # 确认 final 之后有后续成功操作
                final_idx = cluster[-1][0] if not successes else successes[-1][0]
                has_follow_up = any(
                    calls[k].name not in FILE_READ_TOOLS and not calls[k].is_error
                    for k in range(final_idx + 1, min(final_idx + 6, len(calls)))
                )

                if has_follow_up:
                    wasted_paths = _summarize_paths(wasted)
                    final_path = _summarize_path(final)

                    experiences.append(Experience(
                        pattern="文件定位",
                        tier="rule",
                        rule=f"做相关任务时，直接读取 {final_path}，不要尝试 {wasted_paths}",
                        trigger_condition=f"需要定位相关文件时",
                        evidence=f"本次尝试了 {len(wasted)} 个无效路径（{wasted_paths}），最终定位到 {final_path}",
                    ))

        i = j

    return experiences


def match_parameter_correction(calls: List[ToolCall]) -> List[Experience]:
    """
    模式 2：参数修正
    识别 shell 命令失败 → 改参数重试 → 成功的模式
    """
    experiences = []
    shell_calls = [(i, c) for i, c in enumerate(calls) if c.name == "execute_shell_command"]

    for i in range(len(shell_calls) - 1):
        idx1, call1 = shell_calls[i]
        idx2, call2 = shell_calls[i + 1]

        # call1 失败，call2 成功，间隔不超过 5 个消息
        if call1.is_error and not call2.is_error and (idx2 - idx1) <= 5:
            cmd1 = call1.input.get("command", "")
            cmd2 = call2.input.get("command", "")
            diff = _diff_params(cmd1, cmd2)
            if diff:
                experiences.append(Experience(
                    pattern="参数修正",
                    tier="ref",
                    rule=f"执行类似命令时，用 {diff}",
                    trigger_condition=f"执行 {_cmd_summary(cmd1)} 相关命令时",
                    evidence=f"先执行 `{cmd1[:80]}` 失败，改用 {diff} 后成功",
                ))

    return experiences


def match_process_skip(calls: List[ToolCall]) -> List[Experience]:
    """
    模式 3：流程跳过
    识别关键步骤缺失 → 出错 → 回头补上的模式
    """
    experiences = []
    # 查找错误中包含"缺失/未找到"关键词的工具调用
    for i, call in enumerate(calls):
        if not call.is_error:
            continue
        text = call.result_text.lower()
        missing_patterns = [
            (r"no such file.*?['\"]?(/[\w./-]+)", "文件"),
            (r"module.*?not found.*?['\"]?(\w+)", "模块"),
            (r"cannot import.*?['\"]?(\w+)", "导入"),
            (r"keyerror.*?['\"]?(\w+)", "键"),
        ]
        for pat, category in missing_patterns:
            m = re.search(pat, text)
            if m:
                missing_thing = m.group(1)
                # 查找后续是否有补救操作
                for j in range(i + 1, min(i + 6, len(calls))):
                    later = calls[j]
                    if later.name == "execute_shell_command" and missing_thing in later.input.get("command", ""):
                        experiences.append(Experience(
                            pattern="流程跳过",
                            tier="hard",
                            rule=f"在调用相关功能前，必须先确保 {missing_thing} 可用",
                            trigger_condition=f"进行相关操作前",
                            evidence=f"本次因缺少 {missing_thing} 报错，后续补充后才成功",
                        ))
                        break
                break  # 只取第一个匹配

    return experiences


def match_function_replacement(calls: List[ToolCall]) -> List[Experience]:
    """
    模式 4：函数/API 替换
    识别调用 A 报错 → 换 B 成功的模式
    """
    experiences = []
    for i in range(len(calls) - 1):
        call1 = calls[i]
        call2 = calls[i + 1]

        if not call1.is_error or call1.name != "execute_shell_command":
            continue
        if call2.name != "execute_shell_command" or call2.is_error:
            continue

        cmd1 = call1.input.get("command", "")
        cmd2 = call2.input.get("command", "")

        # 寻找导入/调用路径替换
        import_change = _detect_import_change(cmd1, cmd2)
        if import_change:
            experiences.append(Experience(
                pattern="函数替换",
                tier="rule",
                rule=f"{import_change}",
                trigger_condition=f"需要导入相关模块时",
                evidence=f"先尝试 `{cmd1[:80]}` 失败，改用 `{cmd2[:80]}` 成功",
            ))

    return experiences


# ── 辅助函数 ──────────────────────────────────────────

def _summarize_paths(calls: List[ToolCall]) -> str:
    """将多个调用中的路径总结为简短描述"""
    paths = []
    for c in calls:
        p = c.input.get("file_path", c.input.get("path", c.input.get("pattern", "")))
        if p:
            # 提取最后 2-3 段
            parts = Path(p).parts
            short = "/".join(parts[-3:]) if len(parts) > 3 else str(Path(p))
            paths.append(f"`{short}`")
    return "、".join(paths[:3])


def _summarize_path(call: ToolCall) -> str:
    """总结单个调用的路径"""
    p = call.input.get("file_path", call.input.get("path", call.input.get("pattern", "")))
    if not p:
        return "未知路径"
    parts = Path(p).parts
    return "/".join(parts[-3:]) if len(parts) > 3 else str(Path(p))


def _diff_params(cmd1: str, cmd2: str) -> str:
    """提取两个命令的关键差异"""
    diffs = []
    # encoding 变化
    enc1 = re.search(r"encoding[= ]+['\"]?(\w+[-]?\w*)", cmd1)
    enc2 = re.search(r"encoding[= ]+['\"]?(\w+[-]?\w*)", cmd2)
    if enc1 and enc2 and enc1.group(1) != enc2.group(1):
        diffs.append(f"encoding='{enc2.group(1)}' 而非 '{enc1.group(1)}'")

    # 路径变化
    path1 = re.search(r"['\"]?(/[\w./-]+)['\"]?", cmd1)
    path2 = re.search(r"['\"]?(/[\w./-]+)['\"]?", cmd2)
    if path1 and path2 and path1.group(1) != path2.group(1):
        diffs.append(f"路径 `{Path(path2.group(1)).name}` 而非 `{Path(path1.group(1)).name}`")

    # 参数变化 (--flag)
    flags1 = set(re.findall(r"--(\w[-\w]*)", cmd1))
    flags2 = set(re.findall(r"--(\w[-\w]*)", cmd2))
    added = flags2 - flags1
    if added:
        diffs.append(f"加上 `--{list(added)[0]}` 参数")

    return "；".join(diffs) if diffs else ""


def _cmd_summary(cmd: str) -> str:
    """命令简述"""
    # 提取命令的第一个词
    words = cmd.strip().split()
    if words:
        return words[0]
    return "命令"


def _detect_import_change(cmd1: str, cmd2: str) -> str:
    """检测导入路径或函数调用的变化"""
    # from X import Y → from A import B
    imp1 = re.search(r"from\s+(\S+)\s+import\s+(\S+)", cmd1)
    imp2 = re.search(r"from\s+(\S+)\s+import\s+(\S+)", cmd2)
    if imp1 and imp2:
        if imp1.group(1) != imp2.group(1):
            return f"用 `from {imp2.group(1)} import {imp2.group(2)}`，别用 `from {imp1.group(1)} import {imp1.group(1)}`"
    return ""


# ── 去重 ──────────────────────────────────────────────

def deduplicate(new_exps: List[Experience],
                existing_text: str) -> List[Experience]:
    """
    与已有经验去重：同模式 + 同触发条件 + 规则关键词相似 → 跳过
    """
    # 从已有文本提取经验指纹
    existing_fingerprints = set()
    # 匹配已有经验区块中的规则行
    for m in re.finditer(r"-\s\*\*规则\*\*：(.+)", existing_text):
        rule = m.group(1)
        keywords = re.findall(r'[\u4e00-\u9fff]{2,}|[a-zA-Z_]{3,}', rule)
        # 用简化指纹
        existing_fingerprints.add("+".join(keywords[:5]))

    filtered = []
    for exp in new_exps:
        fp = exp.fingerprint()
        fp_keywords = re.findall(r'[\u4e00-\u9fff]{2,}|[a-zA-Z_]{3,}', exp.rule)
        fp_simple = "+".join(fp_keywords[:5])

        # 检查是否与已有经验高度重叠
        is_dup = False
        for efp in existing_fingerprints:
            common = set(fp_simple.split("+")) & set(efp.split("+"))
            if len(common) >= min(3, len(fp_simple.split("+")), len(efp.split("+"))):
                is_dup = True
                break

        if not is_dup:
            filtered.append(exp)

    # 新经验内部去重
    seen = set()
    unique = []
    for exp in filtered:
        fp_simple = "+".join(re.findall(r'[\u4e00-\u9fff]{2,}|[a-zA-Z_]{3,}', exp.rule)[:5])
        if fp_simple not in seen:
            seen.add(fp_simple)
            unique.append(exp)

    return unique


# ── 分级 ──────────────────────────────────────────────

def classify(experiences: List[Experience]) -> List[Experience]:
    """
    三级分级：根据模式自动判定，但保留手动指定的 tier
    """
    for exp in experiences:
        if exp.tier:  # 已在匹配时指定
            continue
        # 自动分级
        if exp.pattern == "流程跳过":
            exp.tier = "hard"
        elif exp.pattern in ("文件定位", "函数替换"):
            exp.tier = "rule"
        else:
            exp.tier = "ref"
    return experiences


# ── 注入 ──────────────────────────────────────────────

def inject_experiences(experiences: List[Experience],
                       agent_workspace: str,
                       dry_run: bool = False) -> Dict[str, List[Experience]]:
    """
    将经验按分级注入到目标 Agent 的 SOUL.md / AGENTS.md / MEMORY.md
    返回：{target_file: [injected_experiences]}
    """
    tier_to_file = {
        "hard": "SOUL.md",
        "rule": "AGENTS.md",
        "ref": "MEMORY.md",
    }

    injections: Dict[str, List[Experience]] = {}

    for tier, filename in tier_to_file.items():
        tier_exps = [e for e in experiences if e.tier == tier]
        if not tier_exps:
            continue

        filepath = os.path.join(agent_workspace, filename)
        if not os.path.exists(filepath):
            print(f"  ⚠️ 目标文件不存在: {filepath}")
            continue

        with open(filepath, "r") as f:
            existing = f.read()

        # 去重
        tier_exps = deduplicate(tier_exps, existing)
        if not tier_exps:
            continue

        # 生成经验区块
        tier_emoji = {"hard": "🔴", "rule": "🟡", "ref": "🟢"}
        header = f"\n\n## {tier_emoji[tier]} 自动蒸馏经验（{datetime.now().strftime('%Y-%m-%d %H:%M')}）\n\n"

        blocks = []
        for i, exp in enumerate(tier_exps, 1):
            blocks.append(exp.to_markdown(i))

        injection = header + "\n".join(blocks)

        if dry_run:
            print(f"\n  📝 [DRY RUN] 将注入 {filename}：")
            print(injection[:500])
        else:
            # 追加到文件末尾
            with open(filepath, "a") as f:
                f.write(injection)
            print(f"  ✅ 已注入 {len(tier_exps)} 条经验到 {filename}")

        injections[filename] = tier_exps

    return injections


# ── 报告生成 ──────────────────────────────────────────

def generate_report(experiences: List[Experience],
                    agent_id: str,
                    session_path: str,
                    total_calls: int,
                    injections: Dict[str, List[Experience]],
                    agent_workspace: str) -> str:
    """生成复盘报告"""
    lines = [
        f"# 经验蒸馏复盘 — {agent_id}",
        f"",
        f"**时间**：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"**来源会话**：{Path(session_path).name}",
        f"**工具调用总数**：{total_calls}",
        f"**蒸馏经验数**：{len(experiences)}",
        f"",
        f"## 蒸馏结果",
        f"",
    ]

    if experiences:
        for i, exp in enumerate(experiences, 1):
            lines.append(exp.to_markdown(i))
    else:
        lines.append("> 本次会话未检测到明显的试错模式。")

    if injections:
        lines.append("")
        lines.append("## 注入情况")
        for fname, exps in injections.items():
            lines.append(f"- **{fname}**：{len(exps)} 条")

    lines.append("")
    lines.append("---")
    lines.append(f"*由 experience-distiller 自动生成*")

    return "\n".join(lines)


# ── 主流程 ────────────────────────────────────────────

def find_latest_session(agent_id: str) -> Optional[str]:
    """找目标 Agent 的最新会话文件"""
    session_dir = WORKSPACES_DIR / agent_id / "sessions" / "console"
    if not session_dir.exists():
        # 尝试其他可能的路径
        alt_dir = WORKSPACES_DIR / agent_id / "sessions"
        if alt_dir.exists():
            for sub in alt_dir.iterdir():
                if sub.is_dir():
                    session_dir = sub
                    break

    if not session_dir.exists():
        print(f"❌ 找不到会话目录: {session_dir}")
        return None

    json_files = sorted(session_dir.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True)
    if not json_files:
        print(f"❌ 目录下无 JSON 文件: {session_dir}")
        return None

    latest = json_files[0]
    print(f"📂 最新会话文件: {latest.name} ({latest.stat().st_size // 1024} KB)")
    return str(latest)


def distiller(agent_id: str,
              session_file: Optional[str] = None,
              dry_run: bool = False) -> int:
    """主蒸馏流程"""
    print(f"🔬 经验蒸馏引擎启动 — Agent: {agent_id}")
    print(f"{'='*60}")

    # 1. 定位会话文件
    if session_file:
        session_path = session_file
    else:
        session_path = find_latest_session(agent_id)
        if not session_path:
            return 1

    # 2. 定位 Agent workspace
    agent_workspace = WORKSPACES_DIR / agent_id
    if not agent_workspace.exists():
        print(f"❌ Agent workspace 不存在: {agent_workspace}")
        return 1

    # 3. 解析会话
    print(f"\n📖 解析会话日志...")
    try:
        calls = parse_session(session_path)
        print(f"   共 {len(calls)} 条工具调用")
    except Exception as e:
        print(f"❌ 解析失败: {e}")
        return 1

    if len(calls) < 3:
        print("   ⚠️ 工具调用太少，跳过蒸馏")
        return 0

    # 4. 模式匹配
    print(f"\n🔍 模式匹配中...")
    all_experiences: List[Experience] = []

    # 模式 1：文件定位
    exps = match_file_location(calls)
    if exps:
        print(f"   文件定位: {len(exps)} 条")
        for exp in exps:
            exp.agent_id = agent_id
        all_experiences.extend(exps)

    # 模式 2：参数修正
    exps = match_parameter_correction(calls)
    if exps:
        print(f"   参数修正: {len(exps)} 条")
        for exp in exps:
            exp.agent_id = agent_id
        all_experiences.extend(exps)

    # 模式 3：流程跳过
    exps = match_process_skip(calls)
    if exps:
        print(f"   流程跳过: {len(exps)} 条")
        for exp in exps:
            exp.agent_id = agent_id
        all_experiences.extend(exps)

    # 模式 4：函数替换
    exps = match_function_replacement(calls)
    if exps:
        print(f"   函数替换: {len(exps)} 条")
        for exp in exps:
            exp.agent_id = agent_id
        all_experiences.extend(exps)

    if not all_experiences:
        print("   ⚠️ 未检测到试错模式")
        return 0

    # 5. 分级
    print(f"\n📊 分级中...")
    all_experiences = classify(all_experiences)
    for tier in ["hard", "rule", "ref"]:
        count = sum(1 for e in all_experiences if e.tier == tier)
        emoji = {"hard": "🔴", "rule": "🟡", "ref": "🟢"}
        print(f"   {emoji[tier]} {tier}: {count} 条")

    # 6. 注入
    print(f"\n💉 注入经验到 {agent_id}...")
    if dry_run:
        print("   ⚠️ DRY RUN 模式 — 不会实际写入")
    injections = inject_experiences(all_experiences, str(agent_workspace), dry_run)

    # 7. 生成报告
    report = generate_report(
        all_experiences, agent_id, session_path,
        len(calls), injections, str(agent_workspace)
    )

    # 保存报告
    report_dir = Path("checkpoints") / "distiller" / agent_id
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path = report_dir / f"{datetime.now().strftime('%Y-%m-%d_%H%M%S')}.md"
    with open(report_path, "w") as f:
        f.write(report)

    print(f"\n📄 复盘报告: {report_path}")
    print(f"{'='*60}")
    print(f"✅ 蒸馏完成: {len(all_experiences)} 条经验 → 注入 {sum(len(v) for v in injections.values())} 条")
    return 0


# ── CLI ────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="经验蒸馏引擎 — 从 Agent 会话中提炼工作经验",
    )
    parser.add_argument("--agent", "-a", required=True,
                        help="目标 Agent ID (如 gande_v2)")
    parser.add_argument("--session-file", "-s", default=None,
                        help="指定会话文件路径（不指定则自动找最新）")
    parser.add_argument("--dry-run", "-n", action="store_true",
                        help="预览模式，不实际写入")
    args = parser.parse_args()

    sys.exit(distiller(args.agent, args.session_file, args.dry_run))


if __name__ == "__main__":
    main()
