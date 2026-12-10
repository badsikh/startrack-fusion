#!/usr/bin/env python3
"""
Q13 传感器异常检测 — 甘德二代诊断 skill

对太阳阵电流/电压等遥测参数进行离群点检测，支持时刻点和时序分析。

依赖：telemetry_core (get_df_data, extra_models.sensor_outlier_detection)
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

from utils.read_utils import get_df_data, vectorized_fill_nan
from utils.extra_models import sensor_outlier_detection

logger = logging.getLogger("gande_v2.anomaly_detection")


def series_ave_sensor_outlier_detection(
    log_dir: Union[str, Path],
    input_time: Dict[str, Any],
    regular: bool = False,
    apid_info: Union[Dict, None] = None,
    **kwargs: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Q13: 能源异常检测分析，支持时刻点和时序
    
    Args:
        log_dir: 遥测日志目录
        input_time: 时间信息
        regular: 定期任务标记
        **kwargs: apid_info, user_query, module_info, outlier_info
    
    Returns:
        Dict[str, Any]: 异常点列表和概率分数
    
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
        logger.info("    <series_ave_sensor_outlier_detection>进行历史时段能源数据查询")
        start_time = input_time.get("start_time")
        log_dir = Path(log_dir)

        if apid_info is None:
            apid_info = kwargs.get("apid_info")
        if not apid_info:
            return _ret({"错误": "缺少 apid_info，无法查询遥测数据", "数据时间": input_time})

        task_kwargs = kwargs.get("Q13", {})
        outlier_info = task_kwargs.get("outlier_info", {})
        if not outlier_info:
            return _ret({"错误": "缺少 Q13.outlier_info 配置", "数据时间": input_time})

        user_query = kwargs.get("user_query")
        focus_module: Dict[str, Dict[str, str]] = {}
        for module_name in outlier_info:
            if user_query and module_name in user_query:
                focus_module[module_name] = outlier_info[module_name]
        if not focus_module:
            focus_module = outlier_info

        focus_parameters = []
        for module_name in focus_module:
            focus_parameters.extend(list(focus_module[module_name].values()))

        t0 = time.time()
        df = get_df_data(log_dir, input_time, kwargs, focus_parameters, soft=False, apid_info=apid_info)
        time_stats["get_df_data"] = round(time.time() - t0, 3)
        try:
            time_min = str(df['timestamp'].min())
            time_max = str(df['timestamp'].max())
            data_time = time_min if time_min == time_max else {"开始时间": time_min, "结束时间": time_max}
        except Exception:
            data_time = input_time
        if df.empty:
            return _ret({"错误": "未获取到有效遥测数据", "数据时间": input_time})

        def _change_name(df_src: pd.DataFrame, module_map: Dict[str, Dict[str, str]]) -> Dict[str, Any]:
            combined_data = {"timestamp": df_src["timestamp"].tolist() if "timestamp" in df_src.columns else []}

            param_module_map = {}
            for mod in module_map:
                for cn_name, tm_code in module_map[mod].items():
                    param_module_map[cn_name] = tm_code

            for cn_name, tm_code in param_module_map.items():
                if tm_code in df_src.columns:
                    combined_data[cn_name] = vectorized_fill_nan(df_src[tm_code].tolist())

            return combined_data

        combined_data = _change_name(df, focus_module)
        if "timestamp" not in combined_data or not combined_data["timestamp"]:
            return _ret({"错误": "缺少有效时间戳，无法进行异常检测", "数据时间": data_time})

        t0 = time.time()
        df_combined = pd.DataFrame(combined_data)
        average_values: Dict[str, Dict[str, float]] = {}
        max_values: Dict[str, Dict[str, float]] = {}
        min_values: Dict[str, Dict[str, float]] = {}
        anomaly_result: Dict[str, Dict[str, Any]] = {}

        for module_name, module_mapping in focus_module.items():
            module_cols = [col for col in module_mapping.keys() if col in df_combined.columns]
            if not module_cols:
                continue
            module_df = df_combined[module_cols].apply(pd.to_numeric, errors="coerce")
            average_values[module_name] = module_df.mean().round(2).to_dict()
            max_values[module_name] = module_df.max().round(2).to_dict()
            min_values[module_name] = module_df.min().round(2).to_dict()

            detection = sensor_outlier_detection(
                average_values[module_name],
                timestamp=start_time,
                plot=False,
                save_plots=False,
            )
            anomaly_result[module_name] = {
                "报告": detection.get("report", ""),
                "鲁棒异常索引": detection.get("robust", {}).get("outlier_indices", []),
                "贝叶斯异常索引": detection.get("bayesian", {}).get("outlier_indices", []),
            }
        time_stats["anomaly_calculation"] = round(time.time() - t0, 3)

        if not anomaly_result:
            return _ret({"错误": "未找到可检测的模块参数", "数据时间": data_time})

        return _ret(
            {
                "异常检测结果": anomaly_result,
                "能源参数均值": average_values,
                "start_time": combined_data["timestamp"][0],
                "end_time": combined_data["timestamp"][-1],
                "数据时间": data_time,
            },
            {
                "异常检测结果": anomaly_result,
                "能源参数均值": average_values,
                "最大值": max_values,
                "最小值": min_values,
                "start_time": combined_data["timestamp"][0],
                "end_time": combined_data["timestamp"][-1],
                "数据时间": data_time,
            }
        )

    except Exception as e:
        logger.exception(f"    <series_ave_sensor_outlier_detection>异常检测出错: {e}", exc_info=True)
        return _ret({"错误": f"异常检测过程中出错: {str(e)}", "数据时间": input_time})
