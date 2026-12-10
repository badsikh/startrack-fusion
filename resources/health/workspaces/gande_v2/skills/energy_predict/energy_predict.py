#!/usr/bin/env python3
"""
Q18 在轨能源平衡预测 — 甘德二代诊断 skill

获取历史遥测数据，使用 SatelliteEnergyModel 进行在轨能源平衡预测和 SoC 时间线模拟。

依赖：telemetry_core (get_df_data, extra_models.SatelliteEnergyModel)
"""

import sys
import logging
import time
from pathlib import Path
from typing import Any, Dict, Union

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

_CORE_PATH = Path(__file__).resolve().parent.parent / "telemetry_core"
if str(_CORE_PATH) not in sys.path:
    sys.path.insert(0, str(_CORE_PATH))

from utils.read_utils import get_df_data
from utils.extra_models import SatelliteEnergyModel

logger = logging.getLogger("gande_v2.energy_predict")


def energy_balance_predict(
    log_dir: Union[str, Path],
    input_time: Dict[str, Any],
    regular: bool = False,
    apid_info: Union[Dict, None] = None,
    **kwargs,
) -> Dict[str, Any]:
    """
    Q18 在轨能源平衡预测
    
    Args:
        log_dir: 遥测日志目录
        input_time: 时间参数
        regular: 定期任务标记
        **kwargs: battery_cfg, solar_cfg, consumption_cfg, mission_plan, orbit_info, soc_csv_path
    
    Returns:
        Dict: 预测结果
    """
    time_stats: Dict[str, float] = {}
    t_total = time.time()

    def _ret(kp: Dict[str, Any], fd: Dict[str, Any] = None) -> Dict[str, Any]:
        time_stats["total"] = round(time.time() - t_total, 3)
        if fd is None:
            fd = {}
        kp["性能统计"] = time_stats
        return {"key_parameters": kp, "full_data": fd}

    task_kwargs = kwargs.get("Q18", {})
    battery_cfg = task_kwargs.get(
        "battery",
        {
            "capacity_ah": 65.01,
            "voltage_nominal": 29.2,
            "safe_soc_threshold": 0.4,
        },
    )
    solar_cfg = task_kwargs.get(
        "solar_array",
        {
            "p_max_static": 768.0,
            "efficiency_factor": 0.96,
        },
    )
    consumption_cfg = task_kwargs.get(
        "consumption",
        {
            "base_load_work": 176.0,
            "load_work": 420.0,
            "laser_work": 231.0,
            "db_laser_work": 286.0,
            "track_ctrl_work": 592.0,
        },
    )
    mission_plan = task_kwargs.get("mission_plan")
    orbit_info = task_kwargs.get("orbit_info", {"period_min": 92, "eclipse_ratio": 0.38})

    if not mission_plan:
        return _ret({"错误": "缺少 Q18.mission_plan，无法进行能源预测", "数据时间": input_time})

    focus_params = task_kwargs.get("energy_balance", ["TMD019", "TMD017", "TMD018"])
    if not focus_params:
        return _ret({"错误": "缺少 Q18.energy_balance 参数", "数据时间": input_time})

    t0 = time.time()
    try:
        df_history = get_df_data(log_dir, input_time, kwargs, focus_params, soft=False, apid_info=apid_info)
    except Exception as e:
        return _ret({"错误": f"获取遥测数据失败: {str(e)}", "数据时间": input_time})
    time_stats["get_df_data"] = round(time.time() - t0, 3)

    try:
        time_min = str(df_history['timestamp'].min())
        time_max = str(df_history['timestamp'].max())
        data_time = time_min if time_min == time_max else {"开始时间": time_min, "结束时间": time_max}
    except Exception:
        data_time = input_time

    if df_history.empty:
        return _ret({"错误": "未获取到能源预测所需遥测数据", "数据时间": input_time})

    soc_csv = task_kwargs.get("soc_csv_path")
    model = SatelliteEnergyModel(
        battery_cfg=battery_cfg,
        solar_cfg=solar_cfg,
        consumption_cfg=consumption_cfg,
        soc_csv_path=soc_csv,
    )

    t0 = time.time()
    current_soc = model.estimate_current_soc(df_history, voltage_col=focus_params[0])
    time_stats["estimate_current_soc"] = round(time.time() - t0, 3)

    try:
        t0 = time.time()
        prediction = model.predict_energy_balance(
            current_soc=current_soc,
            mission_plan=mission_plan,
            orbit_info=orbit_info,
        )
        timeline = model.predict_soc_timeline(current_soc, mission_plan, orbit_info)
        time_stats["predict_energy_balance"] = round(time.time() - t0, 3)
    except Exception as e:
        return _ret({"错误": f"能源平衡仿真失败: {str(e)}", "数据时间": data_time})

    save_path = task_kwargs.get("save_path") or kwargs.get("save_path")
    if save_path:
        try:
            output_dir = Path(save_path)
            output_dir.mkdir(parents=True, exist_ok=True)
            plt.figure(figsize=(10, 5))
            plt.plot(timeline["times"], [s * 100 for s in timeline["soc_values"]], label="SoC %", color="b")
            plt.axhline(y=battery_cfg["safe_soc_threshold"] * 100, color="r", linestyle="--", label="Safe Threshold")
            plt.title("Satellite SoC Prediction (Minute-by-Minute)")
            plt.xlabel("Time (minutes)")
            plt.ylabel("SoC (%)")
            plt.grid(True, alpha=0.3)
            plt.legend()
            plt.savefig(output_dir / "soc_prediction.png", dpi=300)
            plt.close()
        except Exception as e:
            logger.warning(f"<energy_balance_predict> SoC 曲线保存失败，不影响主流程: {e}")

    merged_result = dict(prediction) if isinstance(prediction, dict) else {"预测结果": prediction}
    return _ret(
        {
            "initial_soc": merged_result.get("initial_soc"),
            "final_soc": merged_result.get("final_soc"),
            "min_soc_during_mission": merged_result.get("min_soc_during_mission"),
            "risk_level": merged_result.get("risk_level"),
            "suggestion": merged_result.get("suggestion"),
            "当前SoC估算": current_soc,
            "数据时间": data_time,
        },
        {
            "orbit_details": merged_result.get("orbit_details", []),
            "times": timeline.get("times", []),
            "soc_values": timeline.get("soc_values", []),
        }
    )
