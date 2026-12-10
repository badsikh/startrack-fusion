from __future__ import annotations
import sys
from pathlib import Path
import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from matplotlib.ticker import MaxNLocator

# ===== 1. 全局样式优化 =====
# 使用更现代的样式

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.append(str(BASE_DIR))


"""
中文字体修复参考：https://zhuanlan.zhihu.com/p/566430362
"""
plt.rcParams.update({
    'font.sans-serif': ['SimHei'],  # 仅使用系统要求的SimHei字体
    'axes.unicode_minus': False,    # 正常显示负号
    'font.size': 10,
    'axes.titleweight': 'bold',
    'axes.labelweight': 'bold',
    'lines.markersize': 5,
    'grid.linestyle': '--',
    'grid.alpha': 0.6,
    'figure.dpi': 120
})

def get_fault_range_distribution(fault_list, freq='H'):
    """
    针对带有开始和结束时间的故障列表进行频次统计
    
    参数:
    - fault_list: list of dict, 包含 '开始时间' 和 '结束时间'
    - freq: 统计粒度, 如 'H'(小时), 'T'(分钟), 'D'(天)
    """
    if not fault_list:
        return pd.Series(dtype=int)

    all_intervals = []
    
    for item in fault_list:
        start = pd.to_datetime(item['开始时间'].replace('T', ' '))
        end = pd.to_datetime(item['结束时间'].replace('T', ' '))
        
        # 生成该故障覆盖的所有时间点
        # 例如 08:18 到 08:19，按 'H' 统计会归在 08:00
        # 如果是 08:18 到 10:19，按 'H' 统计会覆盖 08:00, 09:00, 10:00
        duration_range = pd.date_range(
            start=start.floor(freq), 
            end=end.floor(freq), 
            freq=freq
        )
        all_intervals.extend(duration_range)

    # 转化为 Series 并计数
    dist = pd.Series(all_intervals).value_counts().sort_index()
    
    # 补齐中间缺失的时间点（可选）
    if not dist.empty:
        full_range = pd.date_range(start=dist.index.min(), end=dist.index.max(), freq=freq)
        dist = dist.reindex(full_range, fill_value=0)
        
    return dist

"""
热控（Q010）异常统计工具

目标：对“历史时段热控状态评估”场景的时序数据做阈值异常统计，输出：
- 这段时间发生了多少次异常（按“参数-时间点”计数）
- 哪些时间发生了异常
- 异常时对应的数值（以及对应阈值上下限、越界方向）

设计要点：
- 输入为包含 timestamp 列的 pandas.DataFrame，其他列为各热控参数（列名通常为中文参数名）
- thresholds 为参数阈值映射：{参数名: [min, max]} 或 {参数名: {"min": x, "max": y}}
- 默认对输出做数量上限保护，避免长时序导致 JSON 过大
"""
from typing import Any, Dict, List, Optional, Tuple

import logging
import numpy as np  
import pandas as pd  

logger = logging.getLogger(__name__)


def _parse_threshold(th: Any) -> Optional[Tuple[float, float]]:
    """解析阈值定义为 (min, max)。不合法则返回 None。"""
    if th is None:
        return None
    try:
        if isinstance(th, (list, tuple)) and len(th) >= 2:
            return float(th[0]), float(th[1])
        if isinstance(th, dict):
            if "min" in th and "max" in th:
                return float(th["min"]), float(th["max"])
        return None
    except Exception:
        return None


def compute_threshold_anomaly_stats(
    df: pd.DataFrame,
    thresholds: Dict[str, Any],
    *,
    timestamp_col: str = "timestamp",
    max_events_per_param: int = 500,
    max_total_events: int = 5000,
    max_timestamps: int = 2000,
) -> Dict[str, Any]:
    """
    基于阈值对时序数据做异常统计。

    计数口径：
    - “异常总次数” = 所有参数在所有时间点的越界次数之和（参数-时间点粒度）
    - “异常时间点数” = 发生过任意参数异常的唯一时间戳数量
    """
    if df is None or df.empty:
        return {
            "统计区间": {"start_time": None, "end_time": None, "sample_count": 0},
            "异常总次数": 0,
            "异常时间点数": 0,
            "异常详情": [],
            "按参数统计": {},
            "是否截断": False,
        }

    if not isinstance(thresholds, dict) or not thresholds:
        return {
            "统计区间": {
                "start_time": str(df[timestamp_col].iloc[0]) if timestamp_col in df.columns else None,
                "end_time": str(df[timestamp_col].iloc[-1]) if timestamp_col in df.columns else None,
                "sample_count": int(len(df)),
            },
            "异常总次数": 0,
            "异常时间点数": 0,
            "异常详情": [],
            "按参数统计": {},
            "是否截断": False,
            "warning": "未提供有效参数阈值，跳过异常统计",
        }

    if timestamp_col not in df.columns:
        raise ValueError(f"DataFrame 缺少时间列 '{timestamp_col}'")

    ts_series = df[timestamp_col].astype(str)

    # 仅统计有阈值的列（并且列存在于 df 中）
    params = [p for p in thresholds.keys() if p in df.columns and p != timestamp_col]
    per_param: Dict[str, Any] = {}

    total_events = 0
    truncated = False
    truncated_reasons: List[str] = []

    # timestamp 聚合：{timestamp: {param: {...}}}
    by_ts: Dict[str, Dict[str, Any]] = {}

    for param in params:
        th = _parse_threshold(thresholds.get(param))
        if th is None:
            continue
        min_v, max_v = th

        # 强制数值化，非数值一律视为缺失
        s = pd.to_numeric(df[param], errors="coerce")
        valid = s.notna()
        low_mask = valid & (s < min_v)
        high_mask = valid & (s > max_v)

        idx_low = s.index[low_mask].tolist()
        idx_high = s.index[high_mask].tolist()

        # 事件构造（按时间点）
        events: List[Dict[str, Any]] = []

        def _append_events(idxs: List[int], direction: str) -> None:
            nonlocal total_events, truncated
            if not idxs:
                return
            # 先做全局/每参截断保护
            remaining_global = max_total_events - total_events
            remaining_param = max_events_per_param - len(events)
            remaining = min(remaining_global, remaining_param)
            if remaining <= 0:
                truncated = True
                return

            idxs = idxs[:remaining]
            ts_list = ts_series.iloc[idxs].tolist()
            val_list = s.iloc[idxs].astype(float).tolist()

            for ts, val in zip(ts_list, val_list):
                events.append(
                    {
                        "timestamp": ts,
                        "value": float(val),
                        "min": float(min_v),
                        "max": float(max_v),
                        "direction": direction,  # "low" or "high"
                    }
                )
                # 聚合到 timestamp 维度
                by_ts.setdefault(ts, {})
                by_ts[ts][param] = {
                    "value": float(val),
                    "min": float(min_v),
                    "max": float(max_v),
                    "direction": direction,
                }
                total_events += 1
                if total_events >= max_total_events:
                    truncated = True
                    return

        _append_events(idx_low, "low")
        _append_events(idx_high, "high")

        if len(idx_low) + len(idx_high) > len(events):
            truncated = True
            truncated_reasons.append(f"{param} 异常点过多，已截断到 {len(events)} 条")

        per_param[param] = {
            "异常次数": int(len(idx_low) + len(idx_high)),
            "已记录异常次数": int(len(events)),
            "异常点": events,
        }

        if total_events >= max_total_events:
            truncated = True
            truncated_reasons.append(f"总异常点超过上限 {max_total_events}，已截断")
            break

    # timestamp 维度的异常详情（再做一次时间点数量截断）
    ts_keys = sorted(by_ts.keys())
    ts_truncated = False
    if len(ts_keys) > max_timestamps:
        ts_truncated = True
        ts_keys = ts_keys[:max_timestamps]

    ts_details = [{"timestamp": ts, "anomalies": by_ts[ts]} for ts in ts_keys]

    if ts_truncated:
        truncated = True
        truncated_reasons.append(f"异常时间点超过上限 {max_timestamps}，已截断")

    # 统计区间信息
    start_time = str(ts_series.iloc[0]) if len(ts_series) else None
    end_time = str(ts_series.iloc[-1]) if len(ts_series) else None

    return {
        "统计区间": {
            "start_time": start_time,
            "end_time": end_time,
            "sample_count": int(len(df)),
            "param_count": int(len(params)),
        },
        "异常总次数": int(sum(v.get("异常次数", 0) for v in per_param.values())),
        "异常时间点数": int(len(by_ts)),
        "异常详情": ts_details,
        "按参数统计": per_param,
        "是否截断": bool(truncated),
        "截断原因": truncated_reasons,
    }
if __name__ == "__main__":
    # --- 测试数据 ---
    from utils.text_utils import load_data, safe_get
    # fault_data = [
    #     {"状态": "【故障】", "开始时间": "2025-09-12 08:18:39", "结束时间": "2025-09-12 08:19:41"},
    #     {"状态": "【故障】", "开始时间": "2025-09-12 09:00:00", "结束时间": "2025-09-12 11:30:00"}, # 跨3个小时
    #     {"状态": "【故障】", "开始时间": "2025-09-12 10:15:00", "结束时间": "2025-09-12 10:45:00"}
    # ]
    json_data = load_data(Path(f"/output/satellite_autonomy/Q15.json"))
    fault_data = safe_get(json_data, "pool", "0", "cooperator", "content", "tool_outputs", default=[])[0].get("result", {}).get("能源危机记录", {}).get("detail",[])

    print(fault_data)
    # 执行统计
    # freq = 'D'  # 可调整为 'H', 'T', 'D' 等
    for freq in ['H', 'D']:
        result = get_fault_range_distribution(fault_data, freq=freq)
        print("统计结果:")
        print(result)

        # ===== 2. 专业级绘图配置 (仅使用SimHei) =====
        fig, ax = plt.subplots(figsize=(12, 7), facecolor='#f8f9fa')  # 柔和背景色
        
        # 创建专业配色方案
        line_color = '#e63946'  # 现代红
        marker_color = '#1d3557'  # 深蓝标记点
        highlight_color = '#ff9e6d'  # 高亮色
        
        # 绘制主线条
        ax.plot(result.index, result.values, 
                color=line_color, 
                linewidth=1.5, 
                marker='o', 
                markersize=3,
                markerfacecolor='white',
                markeredgecolor=marker_color,
                markeredgewidth=2.5,
                label='故障并发数',
                zorder=3)
        
        # ===== 3. 智能数据标签 (使用SimHei) =====
        max_val = result.max()
        for i, (date, count) in enumerate(result.items()):
            if count > 0:  # 只标注有故障的点
                offset = 0.08 * max_val if count < max_val*0.8 else -0.12 * max_val
                ax.annotate(f'{int(count)}', 
                        (mdates.date2num(date), count),
                        xytext=(0, offset),
                        textcoords='offset points',
                        ha='center', 
                        va='center',
                        fontsize=9,
                        bbox=dict(boxstyle="round,pad=0.3", 
                                    fc=highlight_color if count == max_val else "white",
                                    ec="gray", 
                                    alpha=0.8),
                        zorder=4)
        
        # ===== 4. 专业坐标轴处理 =====
        # X轴日期格式优化
        ax.xaxis.set_major_formatter(mdates.DateFormatter('%m-%d'))
        ax.xaxis.set_major_locator(mdates.AutoDateLocator(maxticks=10))
        
        # Y轴刻度优化
        ax.yaxis.set_major_locator(MaxNLocator(integer=True, min_n_ticks=5))
        
        # 旋转X轴标签 (避免SimHei字符重叠)
        plt.setp(ax.get_xticklabels(), rotation=35, ha='right')
        
        # ===== 5. 精致标题与标签 (仅SimHei) =====
        freq_dict = {'T': '分钟级','H': '小时级', 'D': '天级'}
        # ax.set_title(f'故障发生频次分布趋势({freq_dict.get(freq, freq)})', 
        ax.set_title(f'危机发生频次分布趋势({freq_dict.get(freq, freq)})', 
                    fontsize=18, 
                    pad=20,
                    fontweight='bold',
                    color='#2b2d42')
        
        ax.set_xlabel('日期', fontsize=14, labelpad=10)
        # ax.set_ylabel('故障并发数量', fontsize=14, labelpad=10)
        ax.set_ylabel('危机并发数量', fontsize=14, labelpad=10)
        
        # ===== 6. 专业参考线 =====
        if max_val > 0:
            ax.axhline(y=max_val, color='#8d99ae', linestyle='--', alpha=0.7, linewidth=1.5)
            ax.text(0.02, max_val*1.02, f'峰值: {int(max_val)}', 
                    transform=ax.get_yaxis_transform(),
                    backgroundcolor='white',
                    fontsize=10,
                    bbox=dict(facecolor='white', alpha=0.8, edgecolor='none'))
        
        # ===== 7. 边界优化 =====
        ax.set_facecolor('#fcfdfe')  # 画布背景色
        for spine in ax.spines.values():
            spine.set_color('#e0e1e6')
            spine.set_linewidth(1.2)
        
        # 设置Y轴从0开始
        ax.set_ylim(bottom=0)
        
        # ===== 8. 布局与导出 =====
        plt.tight_layout(pad=2.5)  # 增加内边距
        
        # 保存高分辨率图片
        output_path = BASE_DIR / f"fault_distribution_{freq}.png"
        plt.savefig(output_path, 
                    dpi=300, 
                    bbox_inches='tight',
                    facecolor=fig.get_facecolor())
        print(f"\n美化后的图表已保存至: {output_path}")