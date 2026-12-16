#!/usr/bin/env python3
"""
Q01 系统状态评估 — 甘德二代诊断 skill

获取卫星系统状态（CPU/GPU/内存/各分系统），支持瞬时查询和时序统计。

依赖：telemetry_core (get_df_data, extra_models.translation_judge, power_state_statistics, read_utils.parse_telecode_to_cn)
"""

import sys
import logging
from pathlib import Path
from typing import Any, Dict, Union

_CORE_PATH = Path(__file__).resolve().parent.parent / "telemetry_core"
if str(_CORE_PATH) not in sys.path:
    sys.path.insert(0, str(_CORE_PATH))

from utils.read_utils import get_df_data, parse_telecode_to_cn
from utils.extra_models import translation_judge, power_state_statistics

logger = logging.getLogger("gande_v2.system_status")


def get_system_status(
    log_dir: Union[str, Path],
    input_time: Dict[str, Any],
    regular: bool = False,
    apid_info: Union[Dict, None] = None,
    module_info: Union[Dict, None] = None,
    **kwargs: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Q01 获取卫星系统状态信息（支持特定时刻查询、历史时段统计及阈值异常检测）

    整合 Q01/Q02/Q03 需求，通过解析遥测数据返回系统模块状态。

    Args:
        log_dir: 遥测日志目录
        input_time: 含 target_time 或 start_time/end_time
        regular: 定期任务标记
        apid_info: APID映射信息（公共基础设施，从config顶层获取）
        module_info: 分系统模块映射信息（公共基础设施，从config顶层获取）🔧 D1-001
        **kwargs: translation, thresholds, bin_thresholds

    Returns:
        Dict: 系统状态统计信息
    
    Author: meizhm
    """
    import time
    start_time_total = time.time()
    time_stats = {}

    try:
        logger.info("    <get_system_status>进行系统数据查询")
        start_time = time.time()
        focus_parameters = []
        df = get_df_data(log_dir, input_time, kwargs, focus_parameters, soft=False, apid_info=apid_info)
        time_stats['get_df_data'] = round(time.time() - start_time, 3)

        try:
            time_min = str(df['timestamp'].min())
            time_max = str(df['timestamp'].max())
            data_time = time_min if time_min == time_max else {"开始时间": time_min, "结束时间": time_max}
        except Exception:
            data_time = input_time

        diagnosis_results = {
            "异常统计": {},
            "异常详情": {},
            "统计详情": {},
            "时间": input_time,
            "数据长度": len(df),
            "其他信息": '没有找到数据',
            "数据时间": data_time,
        }
        if df.empty:
            logger.warning("    <get_system_status>没有找到数据")
            diagnosis_results["数据时间"] = input_time
            time_stats['total'] = round(time.time() - start_time_total, 3)
            return {
                "key_parameters": {
                    "异常统计": diagnosis_results.get("异常统计", {}),
                    "数据时间": diagnosis_results.get("数据时间"),
                    "数据长度": diagnosis_results.get("数据长度", 0),
                    "其他信息": diagnosis_results.get("其他信息", '没有找到数据')
                },
                "full_data": {
                    "异常详情": diagnosis_results.get("异常详情", {}),
                    "统计详情": diagnosis_results.get("统计详情", {})
                }
            }

        key_word = '野值'
        if apid_info is None:
            apid_info = kwargs.get('apid_info', {})
        telecode_to_cn = parse_telecode_to_cn(apid_info)

        start_time = time.time()
        mapping_result_df = translation_judge(
            df, telecode_to_cn,
            kwargs.get('translation', {}),
            kwargs.get('bin_thresholds', {}),
            kwargs.get('thresholds', {}),
            key_word,
        )
        time_stats['translation_judge'] = round(time.time() - start_time, 3)

        start_time = time.time()
        stats_result = power_state_statistics(mapping_result_df, telecode_to_cn, module_info=module_info or {})
        time_stats['power_state_statistics'] = round(time.time() - start_time, 3)

        diagnosis_results["异常统计"] = stats_result.get("abnormal_statistics", {})
        diagnosis_results["异常详情"] = stats_result.get("abnormal", {})
        diagnosis_results["统计详情"] = stats_result.get("statistics", {})

        if 'timestamp' in df.columns:
            diagnosis_results["时间"] = {
                "开始时间": str(df['timestamp'].iloc[0]),
                "结束时间": str(df['timestamp'].iloc[-1]),
            }

        diagnosis_results["其他信息"] = ''
        diagnosis_results["性能统计"] = time_stats

        return {
            "key_parameters": {
                "异常统计": diagnosis_results.get("异常统计", {}),
                "数据时间": diagnosis_results.get("数据时间"),
                "数据长度": diagnosis_results.get("数据长度", 0),
                "其他信息": diagnosis_results.get("其他信息", '')
            },
            "full_data": {
                "异常详情": diagnosis_results.get("异常详情", {}),
                "统计详情": diagnosis_results.get("统计详情", {})
            }
        }

    except Exception as e:
        logger.exception(f"    <get_system_status>系统状态查询出错: {e}", exc_info=True)
        return {
            "key_parameters": {
                "异常统计": {},
                "其他信息": f"系统状态查询出错: {str(e)}"
            },
            "full_data": {}
        }
