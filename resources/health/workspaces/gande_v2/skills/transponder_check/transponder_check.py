#!/usr/bin/env python3
"""
Q17 应答机异常诊断 — 甘德二代诊断 skill

诊断逻辑：
  TMC001（A机）正常工作计数应不断增加（溢出后清零呈锯齿波）。
  一旦持续10秒不增加（平），判定为故障（辅以A机电流电压佐证）。

依赖：
  telemetry_core: get_df_data, 时间解析, 配置加载

用法：
  from transponder_check import transponder_check
  result = transponder_check(log_dir, input_time, **kwargs)
"""

import sys
import logging
import time
from pathlib import Path
from typing import Any, Dict, Union, List

import numpy as np
import pandas as pd

# ── 核心层路径 ──
_CORE_PATH = Path(__file__).resolve().parent.parent / "telemetry_core"
if str(_CORE_PATH) not in sys.path:
    sys.path.insert(0, str(_CORE_PATH))

from utils.read_utils import get_df_data

logger = logging.getLogger("gande_v2.transponder")


def transponder_check(
    log_dir: Union[str, Path],
    input_time: Dict[str, Any],
    regular: bool = False,
    apid_info: Union[Dict, None] = None,
    **kwargs: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Q17 应答机异常诊断

    TMC001（A机）正常工作计数应该不断增加（溢出后清零锯齿波），
    一旦持续10秒不增加（平），则判断故障（还可以用A机电流电压佐证）。

    Args:
        log_dir: 日志文件目录路径
        input_time: 包含时间范围信息的字典，应包含"target_time"或"start_time"和"end_time"键
        regular: 是否为定期任务调用，默认为False
        **kwargs: 其他配置，包含apid_info、module_info、user_query、translation等

    Returns:
        Dict[str, Any]: 包含应答机状态诊断结果的字典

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

    def _diagnose_transponder_status_multi(df, time_threshold_s=10, max_gap_s=3):
        """
        :param time_threshold_s: 判定故障的停滞阈值（秒）
        :param max_gap_s: 判定为「数据断传」的阈值（秒）。两帧间隔超此值认为不连续，不计入停滞。
        """
        df = df.sort_values('timestamp').reset_index(drop=True)
        df['timestamp'] = pd.to_datetime(df['timestamp'])

        # 计算相邻帧的时间差和计数器差
        df['time_diff'] = df['timestamp'].diff().dt.total_seconds().fillna(0)
        df['counter_diff'] = df[request_count_code].diff().fillna(0)

        all_faults = []
        stagnant_duration = 0
        in_fault_zone = False
        zone_start_idx = None

        for i in range(1, len(df)):
            t_diff = df.loc[i, 'time_diff']
            c_diff = df.loc[i, 'counter_diff']

            # 情况 A: 数据断传 (Gap Detection)
            if t_diff > max_gap_s:
                # 如果断传前正在故障，先结算掉
                if in_fault_zone:
                    event = _generate_event_report(df, zone_start_idx, i - 1, stagnant_duration)
                    all_faults.append(event)
                # 无论是否故障，只要断传，重置所有计时
                stagnant_duration = 0
                in_fault_zone = False
                continue

            # 情况 B: 正常的采样点，且计数器没跳变
            if c_diff == 0:
                stagnant_duration += t_diff
                if stagnant_duration >= time_threshold_s and not in_fault_zone:
                    in_fault_zone = True
                    zone_start_idx = i - 1

            # 情况 C: 正常的采样点，但计数器跳变了（恢复正常）
            else:
                if in_fault_zone:
                    event = _generate_event_report(df, zone_start_idx, i, stagnant_duration)
                    all_faults.append(event)
                stagnant_duration = 0
                in_fault_zone = False

        if in_fault_zone:
            last_idx = len(df) - 1
            event = _generate_event_report(df, zone_start_idx, last_idx, stagnant_duration, is_ongoing=True)
            event['_indices'] = (zone_start_idx, last_idx)
            all_faults.append(event)

        return all_faults

    def _generate_event_report(df, start_idx, end_idx, duration, is_ongoing=False):
        """
        内部辅助函数：针对特定区间生成详细诊断报告，并包含前后扩展10个点的绘图数据
        """
        # 计算扩展后的索引范围（前后扩展10点）
        ext_start = max(0, start_idx - 10)
        ext_end = min(len(df) - 1, end_idx + 10)

        ext_sub_df = df.iloc[ext_start : ext_end + 1]
        fault_sub_df = df.iloc[start_idx : end_idx + 1]
        clean_counter = ext_sub_df[request_count_code].replace({np.nan: None}).tolist()

        plot_data = {
            "timestamps": ext_sub_df['timestamp'].dt.strftime('%H:%M:%S').tolist(),
            "counter_values": clean_counter,
            "fault_range": [start_idx - ext_start, end_idx - ext_start],
        }

        avg_curr = fault_sub_df[current_code].mean()
        avg_volt = fault_sub_df[voltage_code].mean()
        start_t = df.loc[start_idx, 'timestamp']
        end_t = df.loc[end_idx, 'timestamp']

        # 电性能佐证逻辑
        evidence = []
        if avg_curr < 0.05:
            evidence.append(f"电流极低({avg_curr:.3f}A)，疑已断电")
        elif avg_curr > 1.2:
            evidence.append(f"电流偏高({avg_curr:.3f}A)，疑发生锁定")
        else:
            evidence.append(f"电性能正常(均值:{avg_curr:.3f}A / {avg_volt:.2f}V)")

        return {
            "状态": "【故障】",
            "开始时间": start_t.strftime('%Y-%m-%d %H:%M:%S'),
            "结束时间": end_t.strftime('%Y-%m-%d %H:%M:%S') if not is_ongoing else "持续中",
            "停滞时长": f"{duration:.1f} 秒",
            "电性能佐证": "；".join(evidence),
            "处置建议": "若处于A机工作期，请立即切换B机并对A机下电",
            "绘图数据": plot_data,
        }

    try:
        if apid_info is None:
            apid_info = kwargs.get("apid_info")
        if not apid_info:
            return _ret({"错误": "缺少 apid_info，无法进行应答机状态诊断"})
        power_info = apid_info
        logger.info(f"    <transponder_check>读取的知识库内容: {power_info}")
        log_data = {}
        result = {
            "历史时间段内最近一次工况期间能源参数信息": log_data,
            "time_range": "",
        }
        logger.info("    <transponder_check>进行历史时段工况运行期间遥测数据查询")

        # 获取应答机检查需要的参数代号（来自 kwargs.Q17.transponder_check）
        task_kwargs = kwargs.get("Q17", {})
        transponder_check_args = task_kwargs.get("transponder_check", [])
        if len(transponder_check_args) < 3:
            return _ret({"错误": "Q17.transponder_check 参数不足，需 [请求计数, 电压, 电流]", "数据时间": input_time})
        transponder_check_args = list(transponder_check_args)
        request_count_code = transponder_check_args[0]   # TMC001 — A机 CAN 遥测请求计数
        voltage_code = transponder_check_args[1]          # TMC020 — A机电压
        current_code = transponder_check_args[2]          # TMC021 — A机电流

        focus_parameters = [request_count_code, voltage_code, current_code]
        if not (request_count_code and voltage_code and current_code):
            logger.warning("    <transponder_check>未找到所需的遥测参数名称，请检查配置文件中的遥测参数信息。")
            result["数据时间"] = input_time
            return _ret(result)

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
            return _ret({"错误": "缺少遥测参数，无法进行应答机状态诊断。", "数据时间": input_time})

        missing_cols = [c for c in focus_parameters if c not in df.columns]
        if missing_cols:
            return _ret({"错误": f"缺少遥测字段: {missing_cols}", "数据时间": data_time})

        t0 = time.time()
        all_faults = _diagnose_transponder_status_multi(df, time_threshold_s=10)
        time_stats["fault_detection"] = round(time.time() - t0, 3)

        if not all_faults:
            return _ret(
                {"应答机异常次数": 0, "最近一次状态": "正常", "数据时间": data_time},
                {}
            )

        # 提取最近一次故障的上下文数据（前后扩展10个点）
        latest_event = all_faults[-1]
        last_data_for_plot = latest_event.pop("绘图数据", None)

        return {
            "key_parameters": {
                "应答机异常次数": len(all_faults),
                "最长停滞时长s": max([float(f["停滞时长"].split()[0]) for f in all_faults]),
                "最近一次开始时间": latest_event["开始时间"],
                "最近一次结束时间": latest_event["结束时间"],
                "最近一次停滞时长": latest_event["停滞时长"],
                "处置建议": latest_event["处置建议"],
                "数据时间": data_time,
                "性能统计": {"total": round(time.time() - t_total, 3)} if time_stats else {},
            },
            "full_data": all_faults,
        }

    except Exception as e:
        logger.exception(
            f"    <transponder_check>获取历史时间段内最近一次工况运行期间的测控应答机状态信息时出错: {e}",
            exc_info=True,
        )
        return _ret({
            "错误": f"获取历史时间段内最近一次工况运行期间的测控应答机状态信息时出错: {str(e)}",
            "数据时间": input_time
        })
