#!/usr/bin/env python3
"""
Q15 卫星能源危机评估 — 甘德二代诊断 skill

依赖：telemetry_core (get_df_data, extra_models.energy_judge_tool)
"""

import sys
import logging
import time
from pathlib import Path
from typing import Any, Dict, Union

import pandas as pd

_CORE_PATH = Path(__file__).resolve().parent.parent / "telemetry_core"
if str(_CORE_PATH) not in sys.path:
    sys.path.insert(0, str(_CORE_PATH))

from utils.read_utils import get_df_data
from utils.extra_models import energy_judge_tool

logger = logging.getLogger("gande_v2.energy_crisis")


def energy_crisis_judge(log_dir: Union[str, Path], input_time: Dict[str, Any], regular: bool = False, apid_info: Union[Dict, None] = None, **kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """
    Q15 
    根据遥测参数判断卫星是否有能源危机
    
    Args:
        log_dir: 遥测日志文件所在的目录路径
        input_time: 包含目标时间信息的字典
        **kwargs: 其他关键字参数
    
    Returns:
        Dict[str, Any]
    
    Author: Meizhm
    """
    time_stats: Dict[str, float] = {}
    t_total = time.time()

    def _ret(data: Dict[str, Any], data_time_val: Any = None) -> Dict[str, Any]:
        time_stats["total"] = round(time.time() - t_total, 3)
        data_time = data_time_val if data_time_val is not None else input_time
        return {"key_parameters": {"能源危机记录": data, "数据时间": data_time, "性能统计": time_stats}, "full_data": {}}

    try:
        logger.info("   <energy_crisis_judge>进入能源危机评估模块")
        task_kwargs = kwargs.get("Q15", {})
        focus_parameters = task_kwargs.get("energy_crisis_judge_data", [])
        config_params = task_kwargs.get("configuration_parameter", {})
        if len(focus_parameters) < 4:
            return _ret({"错误": "Q15.energy_crisis_judge_data 参数不足，需4个遥测参数"})

        t0 = time.time()
        df = get_df_data(log_dir, input_time, kwargs, focus_parameters, apid_info=apid_info)
        time_stats["get_df_data"] = round(time.time() - t0, 3)
        try:
            time_min = str(df['timestamp'].min())
            time_max = str(df['timestamp'].max())
            data_time = time_min if time_min == time_max else {"开始时间": time_min, "结束时间": time_max}
        except Exception:
            data_time = input_time
        if df.empty:
            return _ret({"错误": "未获取到卫星能源危机评估所需遥测数据"}, data_time_val=input_time)

        missing_cols = [c for c in focus_parameters if c not in df.columns]
        if missing_cols:
            return _ret({"错误": f"缺少遥测字段: {missing_cols}"}, data_time_val=data_time)

        df_part = df[focus_parameters]
        df_part_time = pd.to_datetime(df["timestamp"], errors="coerce")

        energy_data = {"timestamp": df_part_time}
        energy_data.update({"energy_crisis_sign": df_part[focus_parameters[0]]})
        energy_data.update({"discharge_switch_status": df_part[focus_parameters[1]]})
        energy_data.update({"battery_pack_discharge_current": df_part[focus_parameters[2]]})
        energy_data.update({"battery_pack_voltage": df_part[focus_parameters[3]]})

        logger.info(f"  <energy_crisis_judge> 输入参数为: {list(energy_data.keys())}")
        t0 = time.time()
        judge_results = energy_judge_tool(energy_data, config_params)
        time_stats["energy_judge_tool"] = round(time.time() - t0, 3)
        time_stats["total"] = round(time.time() - t_total, 3)
        return {
            "key_parameters": {
                "能源危机记录": judge_results,
                "数据时间": data_time,
                "性能统计": time_stats,
            },
            "full_data": {
                "能源危机记录": judge_results
            }
        }
    except Exception as e:
        logger.exception(f"    <energy_crisis_judge>卫星能源危机评估出错: {e}", exc_info=True)
        return _ret({"错误": f"卫星能源危机评估出错: {str(e)}"})
