#!/usr/bin/env python3
"""
Q16 安全模式故障诊断 — 甘德二代诊断 skill

检测卫星是否进入安全模式，分析安全模式时段及起始点。

依赖：telemetry_core (get_df_data, extra_models.translation_judge, read_utils)
"""

import sys
import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Union
from datetime import datetime

import numpy as np
import pandas as pd

_CORE_PATH = Path(__file__).resolve().parent.parent / "telemetry_core"
if str(_CORE_PATH) not in sys.path:
    sys.path.insert(0, str(_CORE_PATH))

from utils.read_utils import get_df_data, parse_telecode_to_cn, align_multiple_parameters
from utils.extra_models import translation_judge

logger = logging.getLogger("gande_v2.power_safety")


def power_safety_mode_diagnosis(
    log_dir: Union[str, Path],
    input_time: Dict[str, Any],
    regular: bool = False,
    apid_info: Union[Dict, None] = None,
    **kwargs: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Q16 安全模式故障诊断

    Author: Huangyk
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
        log_dir = Path(log_dir)
        logger.info("    <power_safety_mode_diagnosis>开始进行安全模式故障诊断")

        # 从 kwargs.Q16 提取任务专属参数，合并到本地副本供内部 helper 使用
        task_kwargs = kwargs.get('Q16', {})
        local_kwargs = dict(kwargs)
        local_kwargs.update(task_kwargs)

        focus_parameters = local_kwargs.get('power_safety_codes', []) + local_kwargs.get('power_judge_codes', [])
        if not focus_parameters:
            return _ret({"错误": "缺少 Q16.power_safety_codes / power_judge_codes 配置", "数据时间": input_time})
        t0 = time.time()
        df_ = get_df_data(log_dir, input_time, local_kwargs, focus_parameters, soft=False, apid_info=apid_info)
        time_stats["get_df_data"] = round(time.time() - t0, 3)
        try:
            time_min = str(df_['timestamp'].min())
            time_max = str(df_['timestamp'].max())
            data_time = time_min if time_min == time_max else {"开始时间": time_min, "结束时间": time_max}
        except Exception:
            data_time = input_time
        if apid_info is None:
            apid_info = local_kwargs.get("apid_info", {})
        telecode_to_cn = parse_telecode_to_cn(apid_info)
        df = align_multiple_parameters(df_, local_kwargs.get('power_safety_codes', [''])[0], focus_parameters)

        diagnosis_results = {
            "进入过安全模式": False,
            "最近一次安全模式起始点": None,
            "所有安全模式时间段起始点": [],
            "数据行数": len(df),
        }

        if df.empty:
            logger.warning("    <power_safety_mode_diagnosis>未获取到有效数据")
            diagnosis_results["数据时间"] = input_time
            return _ret(diagnosis_results)

        is_single_time = (
            input_time.get("target_time") is not None
            and input_time.get("start_time") is None
            and input_time.get("end_time") is None
        )

        def _check_enter_safety_mode_vectorized(df, power_safety_codes):
            if df.empty or not power_safety_codes:
                return False
            pattern = "安全模式|能源异常|一级能源预警|二级能源预警"
            for col in power_safety_codes:
                if col in df.columns:
                    if df[col].astype(str).str.contains(pattern, na=False).any():
                        return True
            return False

        def _get_safety_mode_periods_vectorized(df, safety_mode_col):
            pattern = "安全模式|能源异常|一级能源预警|二级能源预警"
            is_safety_mode = df[safety_mode_col].astype(str).str.contains(pattern, na=False)
            if not is_safety_mode.any():
                return pd.DataFrame()
            safety_mode_shifted = pd.concat(
                [pd.Series([False]), is_safety_mode.iloc[:-1]]
            ).reset_index(drop=True)
            safety_period_starts = is_safety_mode & (~safety_mode_shifted)
            return df[safety_period_starts]

        def _df_row_to_dict(row):
            result = {}
            for col, val in row.items():
                if pd.isna(val):
                    result[col] = ["无数据"]
                elif isinstance(val, (pd.Timestamp, datetime)):
                    result[col] = [val.strftime("%Y-%m-%d %H:%M:%S.%f")]
                elif isinstance(val, np.datetime64):
                    ts = pd.Timestamp(val)
                    result[col] = [ts.strftime("%Y-%m-%d %H:%M:%S.%f")]
                else:
                    result[col] = [val]
            return result

        def _process_single_time_diagnosis(df, telecode_to_cn, config, diagnosis_results):
            power_safety_codes = config.get('power_safety_codes', [])
            mapping_result_df = translation_judge(
                df, telecode_to_cn,
                config.get('translation', {}),
                config.get('bin_thresholds', {}),
                config.get('thresholds', {}),
            )
            if _check_enter_safety_mode_vectorized(mapping_result_df, power_safety_codes):
                mapping_result_df.rename(columns=telecode_to_cn, inplace=True)
                result_dict = _df_row_to_dict(mapping_result_df.iloc[0])
                diagnosis_results.update({
                    "进入过安全模式": True,
                    "最近一次安全模式起始点": result_dict,
                    "所有安全模式时间段起始点": [result_dict],
                })
            return diagnosis_results

        def _process_time_range_diagnosis(df, telecode_to_cn, config, diagnosis_results):
            power_safety_codes = config.get('power_safety_codes', [])
            if not _check_enter_safety_mode_vectorized(df, power_safety_codes):
                return diagnosis_results
            diagnosis_results["进入过安全模式"] = True
            safety_start_rows = _get_safety_mode_periods_vectorized(df, power_safety_codes[0] if power_safety_codes else '')
            if safety_start_rows.empty:
                return diagnosis_results
            mapping_result_df = translation_judge(
                safety_start_rows, telecode_to_cn,
                config.get('translation', {}),
                config.get('bin_thresholds', {}),
                config.get('thresholds', {}),
            )
            mapping_result_df.rename(columns=telecode_to_cn, inplace=True)
            safety_mode_periods = [_df_row_to_dict(row) for _, row in mapping_result_df.iterrows()]
            diagnosis_results.update({
                "所有安全模式时间段起始点": safety_mode_periods,
                "最近一次安全模式起始点": safety_mode_periods[-1] if safety_mode_periods else None,
            })
            return diagnosis_results

        if is_single_time:
            diagnosis_results["数据时间"] = data_time
            res = _process_single_time_diagnosis(df, telecode_to_cn, local_kwargs, diagnosis_results)
            return _ret(
                {"进入过安全模式": res.get("进入过安全模式"), "最近一次安全模式起始点": res.get("最近一次安全模式起始点"), "数据时间": res.get("数据时间")},
                {"所有安全模式时间段起始点": res.get("所有安全模式时间段起始点", []), "数据行数": res.get("数据行数")}
            )
        else:
            diagnosis_results["数据时间"] = data_time
            res = _process_time_range_diagnosis(df, telecode_to_cn, local_kwargs, diagnosis_results)
            return _ret(
                {"进入过安全模式": res.get("进入过安全模式"), "最近一次安全模式起始点": res.get("最近一次安全模式起始点"), "数据时间": res.get("数据时间")},
                {"所有安全模式时间段起始点": res.get("所有安全模式时间段起始点", []), "数据行数": res.get("数据行数")}
            )

    except Exception as e:
        logger.exception(f"    <power_safety_mode_diagnosis>安全模式故障诊断时出错: {e}")
        return _ret({"错误": f"安全模式故障诊断时出错: {str(e)}", "进入过安全模式": False, "数据时间": input_time})
