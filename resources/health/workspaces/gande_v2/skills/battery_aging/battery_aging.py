#!/usr/bin/env python3
"""
Q11 蓄电池工况与寿命评估 — 甘德二代诊断 skill

识别电池在负载工作区间的时间段，计算容量增量指标 (IC)，
评估蓄电池健康状态 (SOH)。

依赖：telemetry_core (get_df_data, extra_models)
"""

import sys
import logging
import time
from pathlib import Path
from typing import Any, Dict, Union, List, Tuple
from datetime import datetime

import numpy as np
import pandas as pd

_CORE_PATH = Path(__file__).resolve().parent.parent / "telemetry_core"
if str(_CORE_PATH) not in sys.path:
    sys.path.insert(0, str(_CORE_PATH))

from utils.read_utils import get_df_data
from utils.extra_models import adaptive_noise_filter, battery_aging_IC

logger = logging.getLogger("gande_v2.battery_aging")


# ── 内部 helper 函数 ──

def find_battery_working_intervals_with_load(
    discurrent_df, solarcurrent_df, discurrent_threshold=0, solarcurrent_threshold=1
):
    """识别电池在负载工作区间的时间段"""
    try:
        discurrent_df = discurrent_df.dropna(subset=['timestamp'])
        solarcurrent_df = solarcurrent_df.dropna(subset=['timestamp'])
        discurrent_df['binary'] = np.where(discurrent_df['参数值'] < discurrent_threshold, 0, 1)
        solarcurrent_df['binary'] = np.where(solarcurrent_df['参数值'] < solarcurrent_threshold, -1, 1)
        discurrent_df.set_index('timestamp', inplace=True)
        solarcurrent_df.set_index('timestamp', inplace=True)
        merged_df = discurrent_df[['binary']].join(
            solarcurrent_df[['binary']], how='inner', lsuffix='_discurrent', rsuffix='_solar'
        )
        merged_df['result'] = merged_df['binary_discurrent'] * merged_df['binary_solar']
        merged_df['state_change'] = (merged_df['result'] != merged_df['result'].shift(1)).astype(int)
        merged_df['group'] = merged_df['state_change'].cumsum()
        battery_intervals = []
        for group_id, group_data in merged_df.groupby('group'):
            if group_data['result'].iloc[0] == -1:
                start_time = group_data.index[0]
                end_time = group_data.index[-1]
                if start_time != end_time:
                    battery_intervals.append((start_time, end_time))
        return sorted(battery_intervals, key=lambda x: x[0])
    except Exception as e:
        logger.warning(f"find_battery_working_intervals_with_load 出错: {e}")
        return []


def filter_interval_data(df_original, time_interval):
    """根据时间区间筛选DataFrame数据"""
    start_time, end_time = time_interval
    mask = (df_original['timestamp'] >= start_time) & (df_original['timestamp'] <= end_time)
    return df_original[mask].copy()


def fill_nan_with_neighbor_mean(data, column=None):
    """用相邻值的均值填充NaN"""
    if column:
        series = data[column].copy()
    else:
        series = data.copy() if isinstance(data, pd.Series) else data
    series = pd.Series(series).reset_index(drop=True)
    for i in range(len(series)):
        if pd.isna(series.iloc[i]):
            prev_val = None
            next_val = None
            for j in range(i - 1, -1, -1):
                if not pd.isna(series.iloc[j]):
                    prev_val = series.iloc[j]
                    break
            for j in range(i + 1, len(series)):
                if not pd.isna(series.iloc[j]):
                    next_val = series.iloc[j]
                    break
            if prev_val is not None and next_val is not None:
                series.iloc[i] = (prev_val + next_val) / 2
            elif prev_val is not None:
                series.iloc[i] = prev_val
            elif next_val is not None:
                series.iloc[i] = next_val
    return series


# ── 主诊断函数 ──

def battery_aging_assessment(
    log_dir: Union[str, Path],
    input_time: Dict[str, Any],
    regular: bool = False,
    apid_info: Union[Dict, None] = None,
    **kwargs: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Q11：获取历史时间段内最近一次工况运行期间的蓄电池状态信息

    Author: cc
    """
    time_stats: Dict[str, float] = {}
    t_total = time.time()

    def _ret(kp: Dict[str, Any], fd: Dict[str, Any] = None) -> Dict[str, Any]:
        time_stats["total"] = round(time.time() - t_total, 3)
        if fd is None:
            fd = {}
        kp["性能统计"] = time_stats
        return {"key_parameters": kp, "full_data": fd}

    try:
        log_data = {}
        result = {"历史时间段内最近一次工况期间能源参数信息": log_data, "time_range": ""}
        logger.info("    <battery_aging_assessment>进行历史时段工况运行期间能源数据查询")

        task_kwargs = kwargs.get("Q11", {})
        battery_aging_assessment_args = task_kwargs.get("battery_aging_assessment", [])
        if len(battery_aging_assessment_args) < 6:
            return _ret({"错误": "Q11.battery_aging_assessment 参数不足，需6个参数", "数据时间": input_time})
        battery_aging_assessment_args = list(battery_aging_assessment_args)
        total_solar_current_name = battery_aging_assessment_args[0]
        discharge_current_name = battery_aging_assessment_args[1]
        battery_voltage_name = battery_aging_assessment_args[2]
        discurrent_threshold = battery_aging_assessment_args[3]
        solarcurrent_threshold = battery_aging_assessment_args[4]
        csv_path = battery_aging_assessment_args[5]

        focus_parameters = [total_solar_current_name, discharge_current_name, battery_voltage_name]
        if not (total_solar_current_name and discharge_current_name and battery_voltage_name):
            logger.warning("    <battery_aging_assessment>未找到所需的能源参数名称")
            result["数据时间"] = input_time
            return _ret(result)

        t0 = time.time()
        df = get_df_data(log_dir, input_time, kwargs, focus_parameters, apid_info=apid_info)
        time_stats["get_df_data"] = round(time.time() - t0, 3)
        try:
            time_min = str(df['timestamp'].min())
            time_max = str(df['timestamp'].max())
            data_time = time_min if time_min == time_max else {"开始时间": time_min, "结束时间": time_max}
        except Exception:
            data_time = input_time
        missing_cols = [col for col in focus_parameters if col not in df.columns]

        if df.empty or len(missing_cols) > 0:
            error_msg = f"数据不全，缺失字段: {missing_cols}" if missing_cols else "获取到的数据为空"
            return _ret({"错误": f"获取蓄电池状态信息时出错: {error_msg}", "数据时间": input_time})

        t0 = time.time()
        df_clean = adaptive_noise_filter(df)
        time_stats["adaptive_noise_filter"] = round(time.time() - t0, 3)
        timestamps = pd.to_datetime(df_clean['timestamp'], utc=True, errors='coerce')

        data_columns = {
            'discurrent_df': discharge_current_name,
            'solarcurrent_df': total_solar_current_name,
            'batteryvol_df': battery_voltage_name,
        }
        result_dfs = {}
        for df_name, col_name in data_columns.items():
            values = fill_nan_with_neighbor_mean(df_clean[col_name])
            result_dfs[df_name] = pd.DataFrame({'timestamp': timestamps, '参数值': values}, copy=False)

        discurrent_df = result_dfs['discurrent_df']
        solarcurrent_df = result_dfs['solarcurrent_df']
        batteryvol_df = result_dfs['batteryvol_df']

        working_intervals = find_battery_working_intervals_with_load(
            discurrent_df, solarcurrent_df, discurrent_threshold, solarcurrent_threshold
        )

        id_list, time_range_list, IC_exp_list, IC_theory_list = [], [], [], []
        AH_list, delta_v_list, load_status_list = [], [], []
        start_v_list, end_v_list, duration_min_list = [], [], []
        total_indicators_list, voltage_drops_list = [], []
        j = 0

        for i, interval in enumerate(working_intervals):
            logger.info(f"     <battery_aging_assessment> 正在分析工况 #{i+1}/{len(working_intervals)}")
            interval_data = {
                'discurrent_df': filter_interval_data(discurrent_df, interval),
                'batteryvol_df': filter_interval_data(batteryvol_df, interval),
            }
            ah, delta_v, theory_ah, start_v, end_v = battery_aging_IC(
                interval_data['discurrent_df'], interval_data['batteryvol_df'], csv_path
            )
            if delta_v > 0:
                actual_indicator = round(ah / (delta_v + 1e-10), 3)
                theory_indicator = round(theory_ah / (delta_v + 1e-10), 3)
                j += 1
                id_list.append(j)
                time_range_list.append(
                    f"{interval_data['discurrent_df']['timestamp'].iloc[0]}~{interval_data['discurrent_df']['timestamp'].iloc[-1]}"
                )
                IC_exp_list.append(actual_indicator)
                IC_theory_list.append(theory_indicator)
                AH_list.append(ah)
                delta_v_list.append(delta_v)
                load_status_list.append("是")
                start_v_list.append(start_v)
                end_v_list.append(end_v)
                duration_min_list.append(round(
                    (interval_data['discurrent_df']['timestamp'].iloc[-1] -
                     interval_data['discurrent_df']['timestamp'].iloc[0]).total_seconds() / 60, 1
                ))
                total_indicators_list.append(actual_indicator)
                voltage_drops_list.append(delta_v)

        analysis_results = {
            "id": id_list, "时间范围": time_range_list,
            "容量增量指标_实际": IC_exp_list, "容量增量指标_理论": IC_theory_list,
            "放电容量_Ah": AH_list, "电压降_V": delta_v_list, "载荷状态": load_status_list,
            "起始电压_V": start_v_list, "结束电压_V": end_v_list, "持续时间_min": duration_min_list,
        }
        stats = {
            "工况总数": len(working_intervals),
            "平均容量增量": round(np.mean(total_indicators_list), 3) if total_indicators_list else 0,
            "最大压降": round(max(voltage_drops_list), 3) if voltage_drops_list else 0,
            "最小容量增量": round(min(total_indicators_list), 3) if total_indicators_list else 0,
        }

        if not working_intervals:
            logger.warning("     ⚠️ 未发现任何有效工况时间段")
            return _ret({"警告": "无有效工况数据", "载荷状态": "否", "时间范围": f"{input_time}", "数据时间": data_time})

        logger.info(f"     <battery_aging_assessment> 成功分析 {len(working_intervals)} 个工况时间段")
        return _ret(
            {
                "总体统计": stats,
                "分析时间": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "数据时间": data_time,
            },
            {
                "工况分析结果": analysis_results,
            }
        )
    except Exception as e:
        logger.exception(f"    <battery_aging_assessment>蓄电池状态信息出错: {e}", exc_info=True)
        return _ret({"错误": f"获取蓄电池状态信息时出错: {str(e)}", "数据时间": input_time})
