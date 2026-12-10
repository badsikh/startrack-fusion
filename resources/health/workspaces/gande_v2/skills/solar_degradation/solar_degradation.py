#!/usr/bin/env python3
"""
Q12 太阳翼输出衰降评估 — 甘德二代诊断 skill

判断卫星进入阴影区的时刻点，找到太阳翼稳定放电时刻点数据，
对太阳翼输出电流进行归一化，评估太阳阵衰降程度。

依赖：telemetry_core (read_utils, extra_models)
"""

import sys
import logging
import time
from pathlib import Path
from typing import Any, Dict, Union

import numpy as np
import pandas as pd

_CORE_PATH = Path(__file__).resolve().parent.parent / "telemetry_core"
if str(_CORE_PATH) not in sys.path:
    sys.path.insert(0, str(_CORE_PATH))

from utils.read_utils import find_closest_csv, read_multiple_csv, safe_select_columns, trimmed_mean
from utils.extra_models import solar_array_assessment_physical_model, sail_sun_angle

logger = logging.getLogger("gande_v2.solar_degradation")


def solar_array_degradation_assessment(
    log_dir: Union[str, Path],
    input_time: Dict[str, Any],
    regular: bool = False,
    apid_info: Union[Dict, None] = None,
    **kwargs: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Q12 太阳阵衰降评估
    
    Args:
        log_dir: 日志文件目录路径
        input_time: 包含时间范围信息的字典
        regular: 是否为定期任务调用
        **kwargs: 其他配置，含 apid_info、solar_array_degradation_assessment_data、_model、configuration_parameter
    
    Returns:
        Dict[str, Any]: 太阳阵衰降评估结果
    
    Author: Meizhm
    """
    time_stats: Dict[str, float] = {}
    t_total = time.time()

    def _ret(data: Any, degradation: Any, data_time_val: Any = None) -> Dict[str, Any]:
        time_stats["total"] = round(time.time() - t_total, 3)
        data_time = data_time_val if data_time_val is not None else input_time
        return {
            "key_parameters": {
                "相对平均衰降率": degradation,
                "数据时间": data_time,
                "太阳阵衰降评估数据": data,
                "性能统计": time_stats,
            },
            "full_data": {}
        }

    try:
        logger.info("   <solar_array_degradation_assessment>进入太阳阵衰降评估模块")
        log_dir = Path(log_dir)
        start_time = input_time.get("start_time", "")
        end_time = input_time.get("end_time", "")
        target_time = input_time.get("target_time")

        if target_time and (not start_time or not end_time):
            from datetime import datetime, timedelta

            try:
                tt = datetime.fromisoformat(str(target_time).replace("T", " ").split("+")[0].split("Z")[0])
            except Exception:
                tt = datetime.strptime(str(target_time)[:19], "%Y-%m-%dT%H:%M:%S")
            start_time = (tt - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S")
            end_time = (tt + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S")

        if apid_info is None:
            apid_info = kwargs.get("apid_info", {})
        task_kwargs = kwargs.get("Q12", {})
        focus_parameters = task_kwargs.get("solar_array_degradation_assessment_data", [])
        data_parameters = task_kwargs.get("solar_array_degradation_assessment_model", [])
        config_params = task_kwargs.get("configuration_parameter", {})

        if not apid_info:
            return _ret("缺少 apid_info，无法定位遥测文件", {})
        if not focus_parameters:
            return _ret("缺少 Q12.solar_array_degradation_assessment_data 配置", {})
        if len(data_parameters) < 5:
            return _ret("Q12.solar_array_degradation_assessment_model 配置格式错误", {})

        focus_apid = list(apid_info.keys())
        logger.info(f"  <solar_array_degradation_assessment>模块需要的参数信息：{focus_parameters}")

        t0 = time.time()
        filepath, _ = find_closest_csv(log_dir, focus_apid, start_time=start_time, end_time=end_time)
        time_stats["find_closest_csv"] = round(time.time() - t0, 3)
        if not filepath:
            return _ret(f"未找到{start_time}到{end_time}时间区间内的遥测文件", {})
        logger.info(f"    <solar_array_degradation_assessment>✅ 匹配文件长度: {len(filepath)}")

        t0 = time.time()
        df_raw = read_multiple_csv(filepath, verbose=True)
        time_stats["read_multiple_csv"] = round(time.time() - t0, 3)
        try:
            time_min = str(df_raw['timestamp'].min())
            time_max = str(df_raw['timestamp'].max())
            data_time = time_min if time_min == time_max else {"开始时间": time_min, "结束时间": time_max}
        except Exception:
            data_time = input_time
        if df_raw.empty:
            return _ret("遥测数据为空，无法进行太阳阵衰降评估", {})

        t0 = time.time()
        df = safe_select_columns(df_raw, focus_parameters).dropna()
        time_stats["safe_select_columns"] = round(time.time() - t0, 3)
        if df.empty:
            return _ret("筛选参数后无有效数据", {})

        available_focus_parameters = [col for col in focus_parameters if col in df.columns]
        if not available_focus_parameters:
            return _ret("关注参数在数据中全部缺失", {})

        for col in available_focus_parameters:
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce")

        timestamp_series = pd.to_datetime(df["timestamp"], errors="coerce")
        valid_mask = timestamp_series.notna()
        df = df[valid_mask].copy()
        timestamp_series = timestamp_series[valid_mask].reset_index(drop=True)
        if df.empty:
            return _ret("时间戳转换后无有效数据", {})

        window_len = max(int(config_params.get("window_length", 6)), 1)
        df_part = df[available_focus_parameters].rolling(window=window_len, min_periods=1).apply(trimmed_mean, raw=True)
        df_part = df_part.reset_index(drop=True)

        swd_data: Dict[str, Any] = {"df_part_time": timestamp_series}

        if not data_parameters[3]:
            return _ret("太阳阵电流参数为空，无法进行太阳阵衰降评估", {})

        solar_cols = [c for c in data_parameters[3] if c in df_part.columns]
        if not solar_cols:
            return _ret("太阳阵电流参数在遥测数据中缺失", {})

        electricity_judge = np.min(df_part[solar_cols], axis=1)
        swd_data["electricity_judge"] = electricity_judge

        if data_parameters[1]:
            shunt_cols = [c for c in data_parameters[1] if c in df_part.columns]
            if len(shunt_cols) >= 2:
                shunt_level_vs_voltage_table1 = task_kwargs.get("shunt_level_vs_voltage_table1", kwargs.get("shunt_level_vs_voltage_table1", {}))
                shunt_level_vs_voltage_table2 = task_kwargs.get("shunt_level_vs_voltage_table2", kwargs.get("shunt_level_vs_voltage_table2", {}))
                shunt_level_1 = df_part[shunt_cols[0]].apply(
                    lambda x: next((k for k, v in shunt_level_vs_voltage_table1.items() if v[0] <= x <= v[1]), 0.0)
                )
                shunt_level_2 = df_part[shunt_cols[1]].apply(
                    lambda x: next((k for k, v in shunt_level_vs_voltage_table2.items() if v[0] <= x <= v[1]), 0.0)
                )
                shunt_ratio = float(config_params.get("shunt_ratio", 1.05))
                if len(solar_cols) >= 2:
                    solar_electricity_1 = df_part[solar_cols[0]] * (12 / (shunt_ratio * shunt_level_1 + 12 - shunt_level_1))
                    solar_electricity_2 = df_part[solar_cols[1]] * (12 / (shunt_ratio * shunt_level_2 + 12 - shunt_level_2))
                    solar_electricity = solar_electricity_1 + solar_electricity_2
                else:
                    solar_electricity = np.sum(df_part[solar_cols], axis=1)
                swd_data["shunt_state_judge"] = np.max(df_part[shunt_cols], axis=1)
                swd_data["solar_electricity"] = solar_electricity
            else:
                swd_data["solar_electricity"] = np.sum(df_part[solar_cols], axis=1)
        else:
            swd_data["solar_electricity"] = np.sum(df_part[solar_cols], axis=1)

        if data_parameters[0]:
            bus_cols = [c for c in data_parameters[0] if c in df_part.columns]
            if bus_cols:
                swd_data["bus_voltage"] = np.min(df_part[bus_cols], axis=1)

        if data_parameters[2]:
            ang_cols = [c for c in (data_parameters[2][0] if isinstance(data_parameters[2][0], list) else data_parameters[2]) if c in df_part.columns]
            if ang_cols:
                swd_data["saiSunAng"] = sail_sun_angle(df_part[ang_cols])

        if data_parameters[4]:
            temp_cols = [c for c in data_parameters[4] if c in df_part.columns]
            if temp_cols:
                swd_data["solar_temperature"] = np.max(df_part[temp_cols], axis=1)

        t0 = time.time()
        normalized_results = solar_array_assessment_physical_model(swd_data, config_params)
        time_stats["solar_array_assessment_physical_model"] = round(time.time() - t0, 3)

        payload = {
            "时间": normalized_results.get("time_list", []),
            "归一化太阳阵总电流": [float(x) for x in normalized_results.get("normalized_electricity_list", [])],
            "太阳阵总电流": [float(x) for x in normalized_results.get("solar_array_total_electricity_list", [])],
        }
        degradation = normalized_results.get("mean_degradation", "无效")
        time_stats["total"] = round(time.time() - t_total, 3)
        return {
            "key_parameters": {
                "相对平均衰降率": degradation,
                "数据时间": data_time,
                "性能统计": time_stats,
            },
            "full_data": {
                "太阳阵衰降评估数据": payload,
            }
        }

    except Exception as e:
        logger.exception(f"    <solar_array_degradation_assessment>太阳阵衰降评估出错: {e}", exc_info=True)
        return _ret(f"评估过程出错: {str(e)}", {})
