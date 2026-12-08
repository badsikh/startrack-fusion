import argparse
import json
import os
import math
from datetime import datetime, timezone, timedelta
import sys
import logging

current_dir = os.path.dirname(os.path.abspath(__file__))
if current_dir not in sys.path:
    sys.path.insert(0, current_dir)
from main import main as run_satellite_plan

# ==========================================
# 1. 日志拦截器：抓取底层算法丢弃的窗口信息
# ==========================================
class RejectLogHandler(logging.Handler):
    def __init__(self):
        super().__init__()
        self.reject_data = {}
        self.is_capturing = False
        self.json_buffer = []

    def emit(self, record):
        msg = str(record.msg)
        if "被物理约束剔除的窗口汇总" in msg:
            self.is_capturing = True
            return
        
        if self.is_capturing:
            if "===================" in msg:
                self.is_capturing = False
                try:
                    json_str = "\n".join(self.json_buffer)
                    self.reject_data = json.loads(json_str)
                except Exception as e:
                    print(f"[Warning] 剔除原因日志解析失败: {e}")
            else:
                self.json_buffer.append(msg)


# ==========================================
# 2. Markdown 报告生成器
# ==========================================
def load_report_constraints(task_json_path):
    constraints = {
        "max_roll_deg": None,
        "solar_angle_threshold": None,
        "cloud_thickness_threshold": None,
        "cloud_planning": None,
    }

    try:
        with open(task_json_path, 'r', encoding='utf-8') as f:
            task_data = json.load(f)
        sat_config = task_data.get("uplink_packet", {}).get("data", {}).get("satellite_config", {})
    except Exception:
        return constraints

    max_roll_rad = sat_config.get("satellite_roll", {}).get("max_roll_angle")
    if max_roll_rad is not None:
        constraints["max_roll_deg"] = float(max_roll_rad) * 180.0 / math.pi

    if sat_config.get("solar_angle_threshold") is not None:
        constraints["solar_angle_threshold"] = float(sat_config["solar_angle_threshold"])

    if sat_config.get("cloud_thickness_threshold") is not None:
        constraints["cloud_thickness_threshold"] = float(sat_config["cloud_thickness_threshold"])

    if sat_config.get("cloud_planning") is not None:
        constraints["cloud_planning"] = bool(sat_config["cloud_planning"])

    return constraints


def load_reject_data_from_undo():
    undo_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "output", "commands_execute_online_undo.json")
    if not os.path.exists(undo_path):
        return {}

    try:
        with open(undo_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


def parse_constraint_value(raw_value):
    text = str(raw_value)
    if ":" in text:
        text = text.split(":", 1)[1]
    text = text.replace("°", "").replace("%", "").strip()
    try:
        return float(text)
    except ValueError:
        return None


def evaluate_reject_constraints(cloud_raw, roll_raw, solar_raw, constraints):
    reasons = []

    cloud_val = parse_constraint_value(cloud_raw)
    roll_val = parse_constraint_value(roll_raw)
    solar_val = parse_constraint_value(solar_raw)
    status = {
        "cloud": None,
        "roll": None,
        "solar": None,
    }

    cloud_threshold = constraints.get("cloud_thickness_threshold")
    if constraints.get("cloud_planning"):
        if cloud_val is not None and cloud_threshold is not None:
            status["cloud"] = cloud_val < cloud_threshold
        if status["cloud"] is False:
            reasons.append("云量超过阈值")
    elif constraints.get("cloud_planning") is False:
        status["cloud"] = True

    max_roll_deg = constraints.get("max_roll_deg")
    if roll_val is not None and max_roll_deg is not None:
        status["roll"] = abs(roll_val) <= max_roll_deg
        if status["roll"] is False:
            reasons.append("侧摆角超限")

    solar_threshold = constraints.get("solar_angle_threshold")
    if solar_val is not None and solar_threshold is not None:
        status["solar"] = solar_val >= solar_threshold
        if solar_val < 0.0:
            reasons.append("夜间")
        elif solar_val < solar_threshold:
            reasons.append("光照条件受限")

    if not reasons:
        reasons.append("未满足综合成像质量约束")

    status["reason"] = "；".join(reasons)
    return status


def format_constraint_status(raw_value, passed, constraint_type):
    value = parse_constraint_value(raw_value)
    if value is None:
        display_value = str(raw_value)
    elif constraint_type == "cloud":
        display_value = f"{value * 100:.2f}%"
    elif constraint_type in ("roll", "solar"):
        display_value = f"{value:.2f}°"
    else:
        display_value = str(value)

    if passed is True:
        return f"{display_value} ✅"
    if passed is False:
        return f"{display_value} ❌"
    return display_value


def format_utc_and_beijing_time(utc_time_raw):
    utc_time = str(utc_time_raw).strip()
    utc_without_ms = utc_time.split(".", 1)[0]

    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S"):
        try:
            utc_dt = datetime.strptime(utc_without_ms, fmt)
            beijing_dt = utc_dt + timedelta(hours=8)
            return utc_dt.strftime("%Y-%m-%d %H:%M:%S"), beijing_dt.strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue

    return utc_without_ms, "-"


def append_reject_window_table(md_lines, reject_data, constraints, target=None):
    if target is not None:
        reject_data = {target: reject_data.get(target, [])}

    has_rows = any(windows for windows in reject_data.values())

    md_lines.append("#### 候选窗口剔除明细\n")
    md_lines.append("| 卫星编号 | 时间 (UTC) | 时间 (北京时间) | 云量约束 | 侧摆角约束 | 太阳角约束 | 剔除原因分析 |")
    md_lines.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- |")

    if not has_rows:
        md_lines.append("| - | - | - | - | - | - | 未捕获到具体剔除原因或轨道无交会。 |")
        return

    for _, windows in reject_data.items():
        for win in windows:
            if len(win) >= 5:
                sat = win[0]
                utc_time, beijing_time = format_utc_and_beijing_time(win[1])
                cloud = win[2]
                roll = win[3]
                solar = win[4]
                status = evaluate_reject_constraints(cloud, roll, solar, constraints)
                cloud_display = format_constraint_status(cloud, status["cloud"], "cloud")
                roll_display = format_constraint_status(roll, status["roll"], "roll")
                solar_display = format_constraint_status(solar, status["solar"], "solar")
                md_lines.append(f"| `{sat}` | {utc_time} | {beijing_time} | {cloud_display} | {roll_display} | {solar_display} | {status['reason']} |")


def generate_markdown_report(result, reject_data, observation_mode, constraints=None):
    constraints = constraints or {}
    reject_data = reject_data or load_reject_data_from_undo()
    md_lines = []
    
    if not result.get("success") or not result.get("data"):
        md_lines.append("### ❌ 任务规划失败：无可用观测窗口\n")
        md_lines.append("算法排查了以下候选窗口，但均未满足物理约束条件：\n")

        append_reject_window_table(md_lines, reject_data, constraints)
            
        return "\n".join(md_lines)

    for target, actions in result.get("data", {}).items():
        md_lines.append(f"### 🛰️ 卫星观测计划书 | 目标: `{target}`\n")
        
        task_passes = []
        current_pass = {}
        
        for item in actions:
            if item.get("action") == "attitude-adjust":
                if current_pass:
                    task_passes.append(current_pass)
                current_pass = {
                    "sat_id": item.get("sat_id"),
                    "lat": round(item.get("lat", 0), 4),
                    "lon": round(item.get("lon", 0), 4),
                    "roll": round(item.get("targetRoll", 0), 2),
                    "start": item.get("triggerTime")
                }
            elif item.get("action") == "camera-power-on":
                current_pass["photo_start"] = item.get("triggerTime")
            elif item.get("action") == "camera-power-off":
                current_pass["photo_end"] = item.get("triggerTime")
            elif "Solar_angle" in item:
                current_pass["solar"] = round(float(item["Solar_angle"]), 2)
                current_pass["cloud"] = item["Cloud_thickness"]
                if "WARNING" in item:
                    current_pass["warning"] = item["WARNING"]
            elif "station" in item:
                current_pass["station"] = item["station"]
                current_pass["dl_start"] = item.get("window_start")
                current_pass["dl_end"] = item.get("window_end")
                
        if current_pass:
            task_passes.append(current_pass)

        if observation_mode == "single":
            p = task_passes[0]
            start_utc, start_beijing = format_utc_and_beijing_time(p['start'])
            photo_start_utc, photo_start_beijing = format_utc_and_beijing_time(p.get('photo_start', '-'))
            photo_end_utc, photo_end_beijing = format_utc_and_beijing_time(p.get('photo_end', '-'))
            md_lines.append(f"**执行卫星：** `{p['sat_id']}` | **观测模式：** 单次优选 (Single)\n")
            md_lines.append("| 任务节点 | 时间 (UTC) | 时间 (北京时间) | 关键参数 | 设备/状态 |")
            md_lines.append("| :--- | :--- | :--- | :--- | :--- |")
            md_lines.append(f"| **🛰️ 姿态调整** | {start_utc} | {start_beijing} | 侧摆角: {p['roll']}° <br> 目标: [{p['lat']}°, {p['lon']}°] | 姿控系统 |")
            md_lines.append(f"| **📸 载荷工作** | {photo_start_utc} <br>至 {photo_end_utc} | {photo_start_beijing} <br>至 {photo_end_beijing} | 光照: {p.get('solar', '-')}° <br> 云量: {p.get('cloud', '-')} | 光学相机 |")
            
            if "warning" in p:
                md_lines.append(f"\n> ⚠️ **预警：** {p['warning']}")

        else:
            md_lines.append(f"**观测模式：** 连续动态监测 (Continuous) | **总过境次数：** {len(task_passes)}\n")
            md_lines.append("⏱️ **监测时间轴：**\n")
            for idx, p in enumerate(task_passes, 1):
                start_utc, start_beijing = format_utc_and_beijing_time(p['start'])
                photo_start_utc, photo_start_beijing = format_utc_and_beijing_time(p.get('photo_start', '-'))
                md_lines.append(f"#### 观测窗口 {idx} | 执行星: `{p['sat_id']}`")
                md_lines.append(f"* **🎯 UTC: {start_utc} | 北京时间: {start_beijing} | 目标锁定** 侧摆机动至 {p['roll']}°")
                md_lines.append(f"* **📸 UTC: {photo_start_utc} | 北京时间: {photo_start_beijing} | 成像作业** 环境预测：太阳高度角 {p.get('solar', '-')}°, 云量 {p.get('cloud', '-')}")
                if "warning" in p:
                    md_lines.append(f"  * ⚠️ *{p['warning']}*")
                md_lines.append(f"* **📡 {p.get('dl_start', '-')} | 数据回传** 接力至地面站 `{p.get('station', '-')}`\n")
                md_lines.append("---")

        md_lines.append("")
        append_reject_window_table(md_lines, reject_data, constraints, target=target)
                
    return "\n".join(md_lines)

# ==========================================
# 3. JSON 配置生成器
# ==========================================
def generate_agent_task_json(base_json_path, out_json_path, args):
    """读取基础 JSON，注入 Agent 解析的参数，并保存为新 JSON"""
    with open(base_json_path, 'r', encoding='utf-8') as f:
        data = json.load(f)
        
    if args.plan_time_start:
        start_time = datetime.strptime(args.plan_time_start, '%Y-%m-%d %H:%M:%S')
    else:
        start_time = datetime.now()
        
    end_time = start_time + timedelta(hours=args.duration)
    
    start_str = start_time.strftime('%Y-%m-%d %H:%M:%S.000')
    end_str = end_time.strftime('%Y-%m-%d %H:%M:%S.000')
    
    if 'uplink_packet' in data:
        packet_data = data['uplink_packet'].get('data', {})
        
        if 'satellite_config' in packet_data:
            packet_data['satellite_config']['plan_time_start'] = start_str
            packet_data['satellite_config']['planning_duration'] = args.duration
            
            # ---> 注入最大侧摆角 (角度转弧度) <---
            if args.max_roll is not None:
                if 'satellite_roll' not in packet_data['satellite_config']:
                    packet_data['satellite_config']['satellite_roll'] = {}
                packet_data['satellite_config']['satellite_roll']['max_roll_angle'] = args.max_roll * (math.pi / 180.0)
            
            # ---> 注入云量规划开关 <---
            is_cloud_planning = (args.cloud_planning.lower() == 'true')
            packet_data['satellite_config']['cloud_planning'] = is_cloud_planning
            if is_cloud_planning:
                # 确保不会因为高云量被算法直接剔除，保留窗口用于输出 warning
                packet_data['satellite_config']['cloud_thickness_threshold'] = 1.01
            
        task_list = packet_data.get('task_list', [])
        for task in task_list:
            task['time_constraints'] = {'task_start': start_str, 'task_end': end_str}
            
            if args.observation_mode:
                task['observation_mode'] = args.observation_mode
            if args.lla:
                try:
                    task['LLA'] = [float(x.strip()) for x in args.lla.split(',')]
                except ValueError:
                    print("警告: LLA 格式解析失败，将使用基础 JSON 中的默认值。")
                    
            if args.location:
                task['location'] = args.location
                
    os.makedirs(os.path.dirname(out_json_path), exist_ok=True)
    with open(out_json_path, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        
    return out_json_path
         

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Agent Controlled Task Executor")
    
    # --- 基础路径配置 ---
    parser.add_argument('--work_path', type=str, default=os.path.dirname(os.path.abspath(__file__)))
    parser.add_argument('--base_task_name', type=str, default='uplink_base.json', help="作为模板的基础 JSON")
    parser.add_argument('--config_path', type=str, default='config/satellite_config_base.yaml')
    parser.add_argument('--orbit_dir', type=str, default='dataset/data')
    
    # --- Agent 动态注入参数 ---
    parser.add_argument('--observation_mode', type=str, choices=['single', 'continuous'],default='single', help="观测模式")
    parser.add_argument('--lla', type=str, help="目标经纬高，例如: '30.39,119.98,0.0'")
    parser.add_argument('--location', type=str, help="观测目标的名称，例如 '西湖风景区'")
    parser.add_argument('--max_roll', type=float, default=10.0, help="卫星最大侧摆角限制 (单位：度，如 30)")
    parser.add_argument('--cloud_planning', type=str, choices=['true', 'false'], default='true', help="是否开启云量规划 (true/false)，默认 true")
    parser.add_argument('--plan_time_start', type=str, help="规划起始时间，格式 'YYYY-MM-DD HH:MM:SS'")
    parser.add_argument('--duration', type=float, default=48.0, help="计划时长(小时)，默认为 48")
    
    args = parser.parse_args()
    
    base_json_full_path = os.path.join(args.work_path, args.base_task_name)
    config_full_path = os.path.join(args.work_path, args.config_path)
    
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    temp_task_name = f"dataset/task/uplink_agent_{timestamp}.json"
    temp_task_full_path = os.path.join(args.work_path, temp_task_name)
    
    print(f"[*] 正在基于 {args.base_task_name} 生成新任务配置...")
    generate_agent_task_json(base_json_full_path, temp_task_full_path, args)
    print(f"[*] 新任务配置文件已生成: {temp_task_full_path}")
    
    reject_handler = RejectLogHandler()
    logger = logging.getLogger("sat_planning.utils.satellite")
    logger.addHandler(reject_handler)

    print("[*] 开始调用主程序执行任务规划...")
    result = run_satellite_plan(
        work_path=args.work_path,
        task_path=temp_task_full_path, 
        config_path=config_full_path,
        orbit_determination_dir=args.orbit_dir
    )
    
    logger.removeHandler(reject_handler)

    if result.get("success") and "data" in result:
        for target, actions in result["data"].items():
            for action in actions:
                if "Cloud_thickness" in action:
                    cloud_str = action["Cloud_thickness"].replace("%", "").strip()
                    try:
                        if float(cloud_str) > 80.0:
                            action["WARNING"] = f"高云量预警: 当前云量达 {cloud_str}%，可能影响成像质量。"
                    except ValueError:
                        pass

    # print("\n[*] 规划原始 JSON:")
    # print(json.dumps(result, indent=2, ensure_ascii=False))

    print("\n================== 📊 最终任务报告 ==================")
    report_constraints = load_report_constraints(temp_task_full_path)
    report_md = generate_markdown_report(result, reject_handler.reject_data, args.observation_mode, report_constraints)
    print(report_md)
