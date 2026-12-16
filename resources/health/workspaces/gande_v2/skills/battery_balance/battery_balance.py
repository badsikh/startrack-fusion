#!/usr/bin/env python3
"""
Q19 蓄电池平衡分析 — 甘德二代诊断 skill

分析卫星充放电状态，计算净电流、电压极值、放电深度(DoD)、能量平衡状态。

依赖：telemetry_core (get_df_data)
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

from utils.read_utils import get_df_data

logger = logging.getLogger("gande_v2.energy_balance")


def energy_balance_analysis(
    log_dir: Union[str, Path],
    input_time: Dict[str, Any],
    regular: bool = False,
    apid_info: Union[Dict, None] = None,
    **kwargs,
) -> Dict[str, Any]:
    """
    Q19 蓄电池平衡分析
    
    使用 TMD017(母线电流)、TMD018(负载电流)、TMD019(蓄电池电压) 进行蓄电池平衡分析。
    
    Args:
        log_dir: 遥测日志目录
        input_time: 时间参数
        regular: 定期任务标记
        **kwargs: 含 energy_balance, battery, soc_csv_path, filter_window
    
    Returns:
        Dict: 能源平衡状态报告
    """
    time_stats: Dict[str, float] = {}
    t_total = time.time()

    def _ret(kp: Dict[str, Any], fd: Dict[str, Any] = None) -> Dict[str, Any]:
        time_stats["total"] = round(time.time() - t_total, 3)
        if fd is None:
            fd = {}
        kp["性能统计"] = time_stats
        return {"key_parameters": kp, "full_data": fd}

    task_kwargs = kwargs.get("Q19", {})
    focus_params = task_kwargs.get("energy_balance", ["TMD017", "TMD018", "TMD019"])
    if len(focus_params) < 3:
        return _ret({"错误": "Q19.energy_balance 参数不足，需 [母线电流, 负载电流, 蓄电池电压]", "数据时间": input_time})

    bus_current_col, load_current_col, voltage_col = focus_params[:3]
    battery_cfg = task_kwargs.get("battery", {})
    capacity_ah = battery_cfg.get('capacity_ah', 65.01)
    soc_csv_path = task_kwargs.get("soc_csv_path")
    window_size = task_kwargs.get("filter_window", 5)

    t0 = time.time()
    df = get_df_data(log_dir, input_time, kwargs, focus_params, soft=False, apid_info=apid_info)
    time_stats["get_df_data"] = round(time.time() - t0, 3)

    try:
        time_min = str(df['timestamp'].min())
        time_max = str(df['timestamp'].max())
        data_time = time_min if time_min == time_max else {"开始时间": time_min, "结束时间": time_max}
    except Exception:
        data_time = input_time

    if df.empty:
        return _ret({"错误": f"缺少遥测参数 {focus_params}，无法进行蓄电池平衡分析。", "数据时间": input_time})

    missing_cols = [col for col in [bus_current_col, load_current_col, voltage_col] if col not in df.columns]
    if missing_cols:
        return _ret({"错误": f"缺少关键字段: {missing_cols}", "数据时间": data_time})

    # 滑动平均滤波
    df["V_filtered"] = df[voltage_col].rolling(window=window_size, center=True).mean().fillna(df[voltage_col])

    # 净电流
    df["I_bat"] = df[bus_current_col] - df[load_current_col]

    # 指标
    max_v = df['V_filtered'].max()
    min_v = df['V_filtered'].min()
    charging_currents = df['I_bat'][df['I_bat'] > 0]
    max_charge_i = charging_currents.max() if not charging_currents.empty else 0.0
    charge_rate = max_charge_i / capacity_ah if capacity_ah > 0 else 0.0

    # 放电深度
    max_dod = "需SoC表支持"
    if soc_csv_path and Path(soc_csv_path).exists():
        try:
            soc_table = pd.read_csv(soc_csv_path)
            if soc_table['SoC'].dtype == 'O':
                soc_table['SoC_val'] = soc_table['SoC'].str.replace('%', '').astype(float) / 100.0
            else:
                soc_table['SoC_val'] = soc_table['SoC']
            soc_table = soc_table.sort_values(by='电压/V')
            current_soc_series = np.interp(df["V_filtered"], soc_table["电压/V"], soc_table["SoC_val"])
            min_soc = np.min(current_soc_series)
            max_dod = 1.0 - min_soc
        except Exception as e:
            max_dod = f"计算异常: {str(e)}"

    # 能量平衡状态
    avg_net_i = df['I_bat'].mean()
    if avg_net_i > 0.1:
        eb_status = "能量盈余 (充大于放)"
    elif avg_net_i < -0.1:
        eb_status = "能量亏欠 (放大于充)"
    else:
        eb_status = "能量平衡"

    # 安全评估
    if min_v < 28.0:
        safety = "警告: 电压偏低"
    elif max_v > 30.5:
        safety = "警告: 电压偏高"
    else:
        safety = "正常"

    return _ret(
        {
            "最高电压 (V)": round(float(max_v), 3),
            "最低电压 (V)": round(float(min_v), 3),
            "最大充电电流 (A)": round(float(max_charge_i), 3),
            "最大充电倍率 (C)": round(float(charge_rate), 4),
            "最大放电深度 (DoD)": round(float(max_dod), 4) if isinstance(max_dod, float) else max_dod,
            "能量平衡状态": eb_status,
            "平均净电流 (A)": round(float(avg_net_i), 3),
            "数据时间": data_time,
        },
        {
            "完整数据": df.to_dict(orient='records'),
        }
    )
