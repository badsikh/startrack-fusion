import re
import sys
from pathlib import Path
import time
import pandas as pd


BASE_DIR = Path(__file__).resolve().parent.parent
import numpy as np
import csv
sys.path.append(str(BASE_DIR))

from utils.text_utils import load_data, save_json
from utils.extra_models import SatelliteEnergyModel, battery_aging_IC,adaptive_noise_filter,sensor_outlier_detection, PCDU_physical_model, solar_array_assessment_physical_model, sail_sun_angle,translation_judge
from utils.read_utils import find_apids_for_parameters, find_closest_csv,read_multiple_csv,trimmed_mean, get_df_data, parse_telecode_to_cn, get_apid_in_query, get_module_in_query,align_multiple_parameters, vectorized_fill_nan, safe_select_columns,find_closes_row_in_df
from utils.ic_utils_csv import get_system_status
from utils.static_utils import compute_threshold_anomaly_stats
from datetime import datetime,timedelta
from collections import defaultdict

from typing import Any, Dict, List,  Union, Tuple
import logging
import re
import json
import os
from matplotlib import pyplot as plt

logger = logging.getLogger(__name__)

def find_battery_working_intervals_with_load(discurrent_df, solarcurrent_df,discurrent_threshold=0, solarcurrent_threshold=1):
    """
    识别电池在负载工作区间的时间段 
    
    该函数通过分析母线电流和太阳阵电流数据，识别出电池在负载工作区间的时间段。
    
    返回结果格式: [(start_time1, end_time1), (start_time2, end_time2), ...]
    
    输入参数格式:
    busline_current_values = {
        'timestamp': pd.Series([时间1, 时间2, ...]), 
        '参数值': pd.Series([值1, 值2, ...])
    }
    total_solar_current_values 结构相同
    参数:
        discurrent_df (DataFrame): 放电电流数据DataFrame
        solarcurrent_df (DataFrame): 太阳阵电流数据DataFrame
        
    返回:
        list: 包含电池工作时间段的元组列表
        
    Author: cc
    """
    try:
        # 清理无效时间数据
        discurrent_df = discurrent_df.dropna(subset=['timestamp']).copy()
        solarcurrent_df = solarcurrent_df.dropna(subset=['timestamp']).copy()
        
        # 向量化二值处理（优化性能）需要根据不同卫星做调整！！！！！！
        discurrent_df['binary'] = np.where(discurrent_df['参数值'] < discurrent_threshold, 0, 1)
        solarcurrent_df['binary'] = np.where(solarcurrent_df['参数值'] < solarcurrent_threshold, -1, 1)# 复旦星不能用之前的逻辑去判断，只要蓄电池放电就是在工作
        
        # 时间索引对齐（解决毫秒级偏差）
        discurrent_df.set_index('timestamp', inplace=True)
        solarcurrent_df.set_index('timestamp', inplace=True)
        
        # # 重采样对齐时间戳（1秒精度）
        # bus_resampled = discurrent_df.resample('1s').nearest() 
        # solar_resampled = solarcurrent_df.resample('1s').nearest() 
        
        # 合并数据（基于时间索引）
        merged_df = discurrent_df[['binary']].join(
            solarcurrent_df[['binary']], 
            how='inner',
            lsuffix='_discurrent', 
            rsuffix='_solar'
        ).sort_index()
        
        # 计算状态乘积 
        merged_df['result'] = merged_df['binary_discurrent'] * merged_df['binary_solar']
        
        # 状态相同但遥测不连续时也必须切段，避免积分跨越长时间数据缺口。
        time_gaps = merged_df.index.to_series().diff().dt.total_seconds()
        positive_gaps = time_gaps[time_gaps > 0]
        median_gap = float(positive_gaps.median()) if not positive_gaps.empty else 0.0
        max_contiguous_gap = max(60.0, 10.0 * median_gap)
        gap_boundary = (
            time_gaps.isna()
            | (time_gaps <= 0)
            | (time_gaps > max_contiguous_gap)
        )
        state_boundary = merged_df['result'] != merged_df['result'].shift(1)
        merged_df['state_change'] = (state_boundary | gap_boundary).astype(int)
        merged_df['group'] = merged_df['state_change'].cumsum()
        logger.info(
            "    <find_battery_working_intervals_with_load>连续性阈值 %.3f 秒，切断 %d 个超长时间缺口",
            max_contiguous_gap,
            int((time_gaps > max_contiguous_gap).sum()),
        )
        
        # 提取电池工作区间 
        battery_intervals = []
        for group_id, group_data in merged_df.groupby('group'): 
            if group_data['result'].iloc[0] == -1:  # 仅处理电池工作状态 
                start_time = group_data.index[0] 
                end_time = group_data.index[-1] 
                if start_time != end_time:  # 排除瞬时状态 
                    battery_intervals.append((start_time,  end_time))
        
        # 按时间排序并返回
        return sorted(battery_intervals, key=lambda x: x[0])
    except Exception as e:
        logger.exception(f"    <find_battery_working_intervals_with_load>发生错误: {e}", exc_info=True)
        return []

def filter_interval_data(df_original, time_interval):
    """
    在指定时间范围内筛选太阳阵总电流数据 
    
    参数:
    df -- DataFrame格式的总电流数据，需包含'time'列
    time_interval -- 时间范围元组 (start_time, end_time)
    
    返回:
    筛选后的DataFrame
    
    Author: cc
    """
    # 确保时间列是Timestamp类型
    df = df_original.copy()
    if not pd.api.types.is_datetime64_any_dtype(df['timestamp']): 
        df['timestamp'] = pd.to_datetime(df['timestamp']) 
    
    # 提取时间范围 
    start_time, end_time = time_interval 
    
    # 筛选时间范围内的数据 
    mask = (df['timestamp'] >= start_time) & (df['timestamp'] <= end_time)
    filtered_df = df.loc[mask].copy() 
    
    # 添加时间差计算列
    filtered_df['time_diff'] = (filtered_df['timestamp'] - start_time).dt.total_seconds() 
    
    return filtered_df

def fill_nan_with_neighbor_mean(data, column=None):
    """
    用前后非NaN值的均值填充NaN值 
    支持处理：列表、numpy数组、Pandas Series和DataFrame 
    
    参数：
        data: 输入数据（列表/Series/DataFrame）
        column: 当输入为DataFrame时指定要处理的列名 
        
    返回：
        填充后的数据（保持原始数据类型）
        
    Author: cc
    """
    def _fill_nan_sequence(values):
        """内部处理函数：实际填充逻辑"""
        filled = values.copy() 
        n = len(filled)
        
        for i in range(n):
            if np.isnan(filled[i]): 
                # 向前查找最近的非NaN值 
                prev_val = np.nan  
                for j in range(i-1, -1, -1):
                    if not np.isnan(filled[j]): 
                        prev_val = filled[j]
                        break 
                
                # 向后查找最近的非NaN值 
                next_val = np.nan  
                for k in range(i+1, n):
                    if not np.isnan(filled[k]): 
                        next_val = filled[k]
                        break 
                
                # 计算填充值 
                if not np.isnan(prev_val)  and not np.isnan(next_val): 
                    filled[i] = (prev_val + next_val) / 2 
                elif not np.isnan(prev_val): 
                    filled[i] = prev_val 
                elif not np.isnan(next_val): 
                    filled[i] = next_val 
                # 如果前后都无有效值，保持NaN 
        
        return filled 
    # 处理DataFrame输入 
    if isinstance(data, pd.DataFrame):
        if column is None:
            raise ValueError("DataFrame输入必须指定column参数")
            
        df = data.copy() 
        values = df[column].values 
        
        # 填充逻辑 
        filled_values = _fill_nan_sequence(values)
        
        # 创建新Series保持索引 
        filled_series = pd.Series(filled_values, index=df.index,  name=column)
        df[column] = filled_series 
        
        return df 
    
    # 处理Series输入 
    elif isinstance(data, pd.Series):
        values = data.values  
        filled_values = _fill_nan_sequence(values)
        return pd.Series(filled_values, index=data.index,  name=data.name) 
    
    # 处理列表/数组输入 
    else:
        # 转换为numpy数组统一处理 
        if not isinstance(data, np.ndarray): 
            values = np.array(data) 
        else:
            values = data.copy() 
            
        return _fill_nan_sequence(values)    

def get_power_status(log_dir: Union[str, Path], input_time: Dict[str, Any], regular = False, **kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """
        获取卫星能源状态信息（支持特定时刻查询、历史时段统计及阈值异常检测）。
        
        该函数整合了 Q05/Q06/Q07 需求，通过解析遥测数据返回能源模块（如电池、太阳帆板）的状态。
        支持两种模式：
        1. 瞬时模式：根据 target_time 匹配最近的一行数据。
        2. 统计模式：对一段时间内的数据进行均值、极值计算，并支持阈值告警判定。

        Args:
            log_dir (Union[str, Path]): 遥测日志文件存放的目录路径。
            input_time (Dict[str, Any]): 时间参数字典。
                包含 'target_time' (str, 可选): 目标时刻，若存在则执行时刻查询。
                包含 'start_time'/'end_time' (str): 用于时段数据读取的范围。
            **kwargs (Any): 其他配置参数
        Returns:
            Dict[str, Any]: 能源状态结果字典。
                - 时刻模式返回: {"该时刻能源参数数值": Dict[name, val], "timestamp": str}
                - 统计模式返回: {
                    "能源参数均值": {"value": Dict, "timestamp": Dict},
                    "能源参数极大值": {"value": Dict, "timestamp": Dict},
                    "能源参数极小值": {"value": Dict, "timestamp": Dict},
                    "detail": Dict[name, Union[List[Dict], str]],  # 仅在 regular=True 时存在
                    "start_time": str,
                    "end_time": str
                }
                - 错误返回: {"错误": "原因描述"}

        Raises:
            Exception: 捕获并记录处理过程中的所有异常，返回包含错误信息的字典。
            cc
        """
    # 向量化提取：只处理在映射表且在 DF 中的列
    try:
        logger.info("   <get_power_status>进行能源状态获取")
        log_dir = Path(log_dir)  # str变为Path
        # 能源apid信息
        apid_info = kwargs.get('apid_info', None)
        logger.info(f"    <get_power_status>读取的能源知识库内容: {apid_info}")
        log_data = {}
        result = {"历史时间段内最近一次工况期间能源参数信息": log_data, "time_range": ""} #初始化结果列表
        logger.info("    <get_power_status>进行能源数据查询")
        apid = list(apid_info.keys())
        #获取用户需要查询的能源apid名称
        focus_apid = get_apid_in_query(kwargs.get('user_query', None), apid) 
        # 能源模块信息
        power_module = kwargs.get('module_info', None)
        logger.info(f"    <get_power_status>读取的能源知识库内容: {power_module}")
        # module = list(power_module.keys())
        #获取用户需要查询的能源模块名称及参数名
        focus_module = get_module_in_query(kwargs.get('user_query', None), power_module, apid_info)
        # 基于focus_module选择需要读取的参数
        focus_parameters = []
        for name in focus_module:
            module_values = list(focus_module[name].values())
            focus_parameters.extend(module_values) 
        df = get_df_data(log_dir, input_time, kwargs, focus_parameters)
        if df.empty:
            return {"错误": "未查询到对应时间段的数据"}
        # ===== 预处理：构建快速映射字典 ===== 
        # 将 {apid: {参数名: 遥测码}} 转换为 {遥测码: 参数名}
        # 使用字典推导式，处理 focus_module 中的映射，确保只翻译用户关心的参数
        param_to_name = {
            tm_code: name 
            for module_dict in focus_module.values() 
            for name, tm_code in module_dict.items()
        }
        
        target_time = input_time.get("target_time", "")
        # telecode_to_cn = parse_telecode_to_cn(kwargs.get("apid_info", {}))
        thresholds = kwargs.get("thresholds", "{}")
        if regular:
            # 2. 向量化构建及填充空值
            if 'timestamp' in df.columns:
                combined_data = {'timestamp': df['timestamp'].tolist()}
            else:
                combined_data = {'timestamp': []} 
            if not combined_data.get('timestamp'):
                return {"错误": "数据缺少有效时间戳，无法进行统计计算", "数据时间": input_time}
            valid_cols = [col for col in df.columns if col in param_to_name]
            for col in valid_cols:
                name = param_to_name[col]
                combined_data[name] = vectorized_fill_nan(df[col].values)
            
            df_combined = pd.DataFrame(combined_data)
            module_cols = [col for col in df_combined.columns if col != 'timestamp']
            
            # 3. 初始化存储结果，增加 detail
            results = {
                "能源参数均值": {"value": {}, "timestamp": {}},
                "能源参数极大值": {"value": {}, "timestamp": {}},
                "能源参数极小值": {"value": {}, "timestamp": {}},
                "detail": {},  # 存储异常明细
                "start_time": df_combined['timestamp'].iloc[0],
                "end_time": df_combined['timestamp'].iloc[-1]
            }
            
            time_range_str = f"{results['start_time']},{results['end_time']}"

            # 4. 循环处理每个参数并进行阈值判断
            for col in module_cols:
                if not np.issubdtype(df_combined[col].dtype, np.number):
                    logger.warning(f"列 {col} 为非数值类型（如字符串），跳过统计计算")
                    continue
                # 统计基本值
                avg_val = np.round(df_combined[col].mean(), 3)
                results["能源参数均值"]["value"][col] = avg_val 
                results["能源参数均值"]["timestamp"][col] = time_range_str
                
                max_idx = df_combined[col].idxmax()
                results["能源参数极大值"]["value"][col] = np.round(df_combined[col].loc[max_idx], 3)
                results["能源参数极大值"]["timestamp"][col] = df_combined['timestamp'].loc[max_idx]
                
                min_idx = df_combined[col].idxmin()
                results["能源参数极小值"]["value"][col] = np.round(df_combined[col].loc[min_idx], 3)
                results["能源参数极小值"]["timestamp"][col] = df_combined['timestamp'].loc[min_idx]

                # 5. 阈值判断 (Threshold Check)
                if col in thresholds:
                    limit = thresholds[col]
                    # 获取超出范围的索引
                    out_of_range = df_combined[(df_combined[col] > limit['max']) | (df_combined[col] < limit['min'])]
                    
                    if not out_of_range.empty:
                        # 记录异常：包含发生时刻和当时的值
                        results["detail"][col] = [
                            {"timestamp": row['timestamp'], "value": np.round(row[col], 3)}
                            for _, row in out_of_range.iterrows()
                        ]
                    else:
                        results["detail"][col] = "正常"

            logger.info(f"<get_power_status> 统计完成，异常参数详情：{list(results['detail'].keys())}")
            return results
        else:
            # 初始化数据结构
            combined_data = {'timestamp': []}
            # 提取时间戳和传感器数据
            """
            将df中"timestamp"列给combined_data['time']
            将df中其他列根据power_module_info给combined_data添加对应的参数列表
            """
                # 1. 处理时间列 - 添加健壮性检查 
            if "timestamp" in df.columns: 
                combined_data['timestamp'] = df["timestamp"].tolist()
            else:
                logger.info(f"    <get_power_status> ⚠️ 警告: 数据中缺少'timestamp'列",exc_info=True)
                combined_data['timestamp'] = []
            
            # ===== 向量化构建combined_data ===== 
            if 'timestamp' in df.columns:
                combined_data = {'timestamp': df['timestamp'].tolist()}  # 初始化时间列
            else:
                combined_data = {'timestamp': []} 
            
            valid_cols = [col for col in df.columns if col in param_to_name]
            for col in valid_cols:
                name = param_to_name[col]
                combined_data[name] = vectorized_fill_nan(df[col].values)
            
            # 将字典转换为DataFrame加速计算
            df_combined = pd.DataFrame(combined_data)
            if not combined_data.get('timestamp'):
                return {"错误": "数据缺少有效时间戳，无法进行统计计算", "数据时间": input_time}
            
            # 筛选当前模块的列（使用向量化操作）
            module_cols = [col for col in df_combined.columns  
                        if col != 'timestamp']
            start_time =  combined_data['timestamp'][0]
            end_time =  combined_data['timestamp'][-1]
            time = f"{start_time},{end_time}"
            # 初始化存储字典 
            results = {
                "能源参数均值": {"value": {}, "timestamp": {}},
                "能源参数极大值": {"value": {}, "timestamp": {}},
                "能源参数极小值": {"value": {}, "timestamp": {}},
                "start_time": combined_data['timestamp'][0],
                "end_time": combined_data['timestamp'][-1]
            }
            
            # 循环处理每个参数列 
            for col in module_cols:
                if not np.issubdtype(df_combined[col].dtype, np.number):
                    logger.warning(f"列 {col} 为非数值类型（如字符串），跳过统计计算")
                    continue
                # 计算平均值
                avg_val = np.round(df_combined[col].mean(),  1)
                results["能源参数均值"]["value"][col] = avg_val 
                results["能源参数均值"]["timestamp"][col] = time
                
                # 处理最大值及对应时间戳
                max_idx = df_combined[col].idxmax()
                max_val = np.round(df_combined[col].loc[max_idx],  1)
                max_ts = df_combined['timestamp'].loc[max_idx]
                
                results["能源参数极大值"]["value"][col] = max_val
                results["能源参数极大值"]["timestamp"][col] = max_ts
                
                # 处理最小值及对应时间戳
                min_idx = df_combined[col].idxmin()
                min_val = np.round(df_combined[col].loc[min_idx],  1)
                min_ts = df_combined['timestamp'].loc[min_idx]
                
                results["能源参数极小值"]["value"][col] = min_val 
                results["能源参数极小值"]["timestamp"][col] = min_ts 
            
            # 日志记录
            logger.info(f"<get_power_status> 统计计算完成！包含{len(module_cols)}个参数")
            logger.info(f"<get_power_status> 历史时段能源数据：{str(results)[:200]}...")
            
            return results            
    except Exception as e:
        logger.exception(f"   <get_power_status>获取能源状态信息时出错: {e}", exc_info=True)
        return {"错误": f"获取能源状态信息时出错: {str(e)}"}

def battery_aging_assessment(log_dir: Union[str, Path], input_time: Dict[str, Any], regular = False, **kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """
    Q11：获取历史时间段内最近一次工况运行期间的蓄电池状态信息
    参数:
        log_dir (Union[str, Path]): 遥测日志文件所在的目录路径
        input_time (Dict[str, Any]): 包含目标时间信息的字典
        regular (bool): 是否为定期查询模式
        **kwargs (Dict[str, Any]): 其他关键字参数
    Returns:
        Dict[str, Any]

    该函数会从指定的日志目录中查找符合时间范围的JSON文件，并提取指定的能源参数信息，返回的结果包含每个参数在指定时间段内的数值列表以及时间戳列表；
    若未找到符合条件的参数名称则返回空字典；该函数主要用于检索历史时段内最近一次工况期间的能源参数信息，以便进行后续的能源状态诊断。
    
    Author: cc
    """
    try:

        # power_info = kwargs.get('apid_info', None)
        # logger.info(f"    <get_previous_status>读取的能源知识库内容: {power_info}")
        log_data = {}
        # time_point = "time_point"
        result = {"历史时间段内最近一次工况期间能源参数信息": log_data, "time_range": ""} #初始化结果列表
        logger.info("    <battery_aging_assessment>进行历史时段工况运行期间能源数据查询")
        # all_parameters = get_para_names_list(power_info)
        # apid = list(power_info.keys())
        # 获取电池评估需要的参数代号
        battery_aging_assessment_args = list(kwargs.get('battery_aging_assessment', None))
        total_solar_current_name = battery_aging_assessment_args[0]
        discharge_current_name = battery_aging_assessment_args[1]
        battery_voltage_name = battery_aging_assessment_args[2]
        discurrent_threshold = battery_aging_assessment_args[3]
        solarcurrent_threshold = battery_aging_assessment_args[4]
        csv_path = battery_aging_assessment_args[5]

        focus_parameters = [total_solar_current_name,discharge_current_name, battery_voltage_name]
        if not (total_solar_current_name and discharge_current_name and battery_voltage_name):
            logger.warning("    <battery_aging_assessment>未找到所需的能源参数名称，请检查配置文件中的能源参数信息。")
            return result
        
        start_time = input_time.get("start_time", "")
        end_time = input_time.get("end_time", "")
        # filepath, time_diff = find_closest_csv(log_dir, apid, start_time=start_time, end_time=end_time)
        # if not filepath:
        #     return  {"能源参数均值": {}}
        # df_ = read_multiple_csv(filepath, verbose=True)
        # df = safe_select_columns(df_, focus_parameters)
        df = get_df_data(log_dir, input_time, kwargs, focus_parameters)
        missing_cols = [col for col in focus_parameters if col not in df.columns]
            
        if df.empty or len(missing_cols) > 0:
            error_msg = f"数据不全，缺失字段: {missing_cols}" if missing_cols else "获取到的数据为空"
            return {"错误": f"获取历史时间段内最近一次工况运行期间的蓄电池状态信息时出错: {error_msg}"}

        # ClickHouse 宽表会保留原始字符串类型；Q11 的三个连续遥测量必须先归一化为数值。
        df = df.copy()
        invalid_numeric_columns = []
        for col_name in focus_parameters:
            original_values = df[col_name]
            numeric_values = pd.to_numeric(original_values, errors='coerce')
            conversion_failures = int((original_values.notna() & numeric_values.isna()).sum())
            if conversion_failures:
                logger.warning(
                    "    <battery_aging_assessment>遥测列 %s 有 %d 个值无法转换为数值，按缺失值处理",
                    col_name,
                    conversion_failures,
                )
            if not numeric_values.notna().any():
                invalid_numeric_columns.append(col_name)
            df[col_name] = numeric_values

        if invalid_numeric_columns:
            error_msg = f"必需遥测列无有效数值: {invalid_numeric_columns}"
            return {
                "key_parameters": {
                    "错误": f"获取历史时间段内最近一次工况运行期间的蓄电池状态信息时出错: {error_msg}"
                },
                "full_data": {}
            }

        # 先填充局部缺失，避免 NaN 使噪声过滤的中位数和分位数失效。
        for col_name in focus_parameters:
            df[col_name] = fill_nan_with_neighbor_mean(df[col_name])

        # battery_aging_IC 需要进行噪声过滤
        
        df_clean = adaptive_noise_filter(df)

        timestamps = pd.to_datetime(df_clean['timestamp'],  utc=True, errors='coerce')

        # 批量处理所有数据列
        data_columns = {
            'discurrent_df': discharge_current_name,
            'solarcurrent_df': total_solar_current_name,
            'batteryvol_df': battery_voltage_name 
        }
        result_dfs = {}
        for df_name, col_name in data_columns.items(): 
            # 向量化处理（速度提升关键）
            values = fill_nan_with_neighbor_mean(df_clean[col_name])
            
            # 构建最终DataFrame 
            result_dfs[df_name] = pd.DataFrame({
                'timestamp': timestamps,
                '参数值': values 
            }, copy=False)  # 禁用复制节省内存
        
        # 解包结果 
        discurrent_df = result_dfs['discurrent_df']
        solarcurrent_df = result_dfs['solarcurrent_df']
        batteryvol_df = result_dfs['batteryvol_df']
        # 寻找工况时间段区间
        working_intervals = find_battery_working_intervals_with_load(discurrent_df, solarcurrent_df,discurrent_threshold, solarcurrent_threshold) 

        # 准备结果存储 
        id_list = []
        time_range_list = []
        IC_exp_list = []
        IC_theory_list = []
        AH_list = []
        delta_v_list = []  # 明确命名为_list 
        load_status_list = []
        start_v_list = []
        end_v_list = []
        duration_min_list = []
        total_indicators_list = []
        voltage_drops_list = []
        j = 0
        # 分析每个工况时间段 
        for i, interval in enumerate(working_intervals):
            logger.info(f"     <battery_aging_assessment> 正在分析工况 #{i+1}/{len(working_intervals)}")
            
            # 提取当前工况数据 
            interval_data = {
                'discurrent_df': filter_interval_data(discurrent_df, interval),
                'batteryvol_df': filter_interval_data(batteryvol_df, interval)
            }
            
            # 计算关键指标 
            ah, delta_v, theory_ah, start_v, end_v = battery_aging_IC(
                interval_data['discurrent_df'], 
                interval_data['batteryvol_df'],csv_path
            )
            if delta_v <= 0:
                logger.info(f"     <battery_aging_assessment> 工况 #{i+1} 电压差小于等于0，不符合有效工况要求，跳过该工况分析。")
            # 仅记录有效工况，电压差大于0的
            if delta_v > 0:
                # 计算容量增量指标 
                actual_indicator = round(ah / (delta_v + 1e-10), 3)
                theory_indicator = round(theory_ah / (delta_v + 1e-10), 3)
                j = j+1
                # 保存当前工况结果 (使用_list后缀避免冲突)
                id_list.append(j)
                time_range_list.append(f"{interval_data['discurrent_df']['timestamp'].iloc[0]}~{interval_data['discurrent_df']['timestamp'].iloc[-1]}") 
                IC_exp_list.append(actual_indicator) 
                IC_theory_list.append(theory_indicator) 
                AH_list.append(ah) 
                delta_v_list.append(delta_v)   # 使用_list集合 
                load_status_list.append(" 是")
                start_v_list.append(start_v) 
                end_v_list.append(end_v) 
                duration_min_list.append(round( 
                    (interval_data['discurrent_df']['timestamp'].iloc[-1] - 
                     interval_data['discurrent_df']['timestamp'].iloc[0]).total_seconds()/60, 
                    1 
                ))
                
                total_indicators_list.append(actual_indicator)  
                voltage_drops_list.append(delta_v)  
        analysis_results = {
            "id": id_list,
            "时间范围": time_range_list,
            "容量增量指标_实际": IC_exp_list,
            "容量增量指标_理论": IC_theory_list,
            "放电容量_Ah": AH_list,
            "电压降_V": delta_v_list,
            "载荷状态": load_status_list,
            "起始电压_V": start_v_list,
            "结束电压_V": end_v_list,
            "持续时间_min": duration_min_list
        }
        # 计算总体统计 
        candidate_count = len(working_intervals)
        valid_count = len(id_list)
        stats = {
            "候选工况总数": candidate_count,
            "有效工况总数": valid_count,
            "工况总数": valid_count,
            "平均容量增量": round(np.mean(total_indicators_list),  3) if total_indicators_list else 0,
            "最大压降": round(max(voltage_drops_list), 3) if voltage_drops_list else 0,
            "最小容量增量": round(min(total_indicators_list), 3) if total_indicators_list else 0 
        }
        
        # 无工况时的处理 
        if not working_intervals:
            logger.warning("     ⚠️ 未发现任何有效工况时间段")
            time_min = df['timestamp'].min()
            time_max = df['timestamp'].max()
            if time_min == time_max:
                data_time = time_min
            else:
                data_time = {"开始时间": time_min, "结束时间": time_max}
            return {
                "key_parameters": {
                    "警告": "无有效工况数据",
                    "载荷状态": "否",
                    "时间范围": f"{start_time}~{end_time}",
                    "数据时间": data_time,
                    "总体统计": {
                        "候选工况总数": 0,
                        "有效工况总数": 0,
                        "工况总数": 0,
                        "平均容量增量": 0,
                        "最大压降": 0,
                        "最小容量增量": 0
                    }
                },
                "full_data": {
                    "工况分析结果": {
                        "id": [],
                        "时间范围": [],
                        "容量增量指标_实际": [],
                        "容量增量指标_理论": [],
                        "放电容量_Ah": [],
                        "电压降_V": [],
                        "载荷状态": [],
                        "起始电压_V": [],
                        "结束电压_V": [],
                        "持续时间_min": []
                    }
                }
            }
        
        time_min = df['timestamp'].min()
        time_max = df['timestamp'].max()
        if time_min == time_max:
            data_time = time_min
        else:
            data_time = {"开始时间": time_min, "结束时间": time_max}
        key_parameters = {
            "总体统计": stats,
            "分析时间": datetime.now().strftime("%Y-%m-%d  %H:%M:%S"),
            "数据时间": data_time
        }
        if valid_count == 0:
            key_parameters["警告"] = "候选工况均未满足有效压降条件"
            logger.warning(
                "     ⚠️ 识别到 %d 个候选工况，但均未满足有效压降条件",
                candidate_count,
            )
        logger.info(
            "     <battery_aging_assessment> 工况分析完成：候选 %d 个，有效 %d 个",
            candidate_count,
            valid_count,
        )
        return {
            "key_parameters": key_parameters,
            "full_data": {
                "工况分析结果": analysis_results
            }
        }
    except Exception as e:
        logger.exception(f"    <battery_aging_assessment>获取历史时间段内最近一次工况运行期间的蓄电池状态信息时出错: {e}", exc_info=True)
        return {"key_parameters": {"错误": f"获取历史时间段内最近一次工况运行期间的蓄电池状态信息时出错: {str(e)}"}, "full_data": {}}

def series_ave_sensor_outlier_detection(log_dir: Union[str, Path], input_time: Dict[str, Any], regular=False, **kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """
    Q13: 能源异常检测分析 支持时刻点和时序
    参数:
        log_dir (Union[str, Path]): 遥测日志文件所在的目录路径
        input_time (Dict[str, Any]): 包含目标时间信息的字典
        regular (bool): 是否为定期查询模式
        **kwargs (Dict[str, Any]): 其他关键字参数
    Returns:
        Dict[str, Any]
        
    Author: cc
    """
    try:
        # **kwargs: apid_info, user_query, module_info
        logger.info("    <series_ave_sensor_outlier_detection>进行历史时段能源数据查询") 
        start_time = input_time.get("start_time")
        end_time = input_time.get("end_time")
        log_dir = Path(log_dir)  # str变为Path
        # 能源apid信息
        apid_info = kwargs.get('apid_info', None)
        logger.info(f"    <series_ave_sensor_outlier_detection>读取的能源知识库内容: {apid_info}")
        focus_module = {}
        outlier_info = kwargs.get('outlier_info', None)
        for module_name in outlier_info:
            if module_name in kwargs.get('user_query', None):
                focus_module[module_name] = outlier_info[module_name]
        if focus_module == {}:
            focus_module = outlier_info
        logger.info(f"    <series_ave_sensor_outlier_detection>异常检测对象: {focus_module}", exc_info=True)
        
        # 基于focus_module选择需要读取的参数
        focus_parameters = []
        for name in focus_module:
            module_values = list(focus_module[name].values())
            focus_parameters.extend(module_values) 
        
        df = get_df_data(log_dir, input_time, kwargs, focus_parameters, soft = False)
        def _change_name(df,focus_module):
            # 初始化数据结构
            combined_data = {'timestamp': []}
            # 提取时间戳和传感器数据
            """
            将df中"timestamp"列给combined_data['time']
            将df中其他列根据power_module_info给combined_data添加对应的参数列表
            """
                # 1. 处理时间列 - 添加健壮性检查 
            if "timestamp" in df.columns: 
                combined_data['timestamp'] = df["timestamp"].tolist()
            else:
                logger.info(f"    <series_ave_sensor_outlier_detection> ⚠️ 警告: 数据中缺少'timestamp'列",exc_info=True)
                combined_data['timestamp'] = []

            # ===== 预处理：构建快速映射字典 ===== 
            param_module_map = {}
            for module in focus_module:
                for name, tm_code in focus_module[module].items():
                    param_module_map[name] = (module, tm_code)  # 映射关系：新列名 → (模块, 遥测码)
            
            # ===== 向量化构建combined_data ===== 
            if 'timestamp' in df.columns:
                combined_data = {'timestamp': df['timestamp'].tolist()}  # 初始化时间列
            else:
                combined_data = {'timestamp': []} 
            
            # 一次性提取所有需要的列（避免循环中的逐列操作）
            all_tm_codes = {tm for _, tm in param_module_map.values()} 
            valid_columns = [col for col in all_tm_codes if col in df.columns] 
            
            # 列名从代号换为参数名
            for tm_code in valid_columns:
                for new_key, (apid_name, code) in param_module_map.items(): 
                    if code == tm_code:
                        combined_data[new_key] = df[tm_code].tolist()
                        break 
            
            # 批量处理所有数值列
            for key in list(combined_data.keys()): 
                if key != 'timestamp':
                    combined_data[key] = vectorized_fill_nan(combined_data[key])
            return combined_data
        combined_data = _change_name(df, focus_module)
        if not combined_data.get('timestamp'):
            return {"错误": "数据缺少有效时间戳，无法进行统计计算", "数据时间": input_time}
        
        # 将字典转换为DataFrame加速计算（速度提升100倍）
        df_combined = pd.DataFrame(combined_data)
        sod = {}
        # 创建结果字典 
        average_values = {}
        max_values = {}
        min_values = {}
        # 分模块计算统计量
        for content in focus_module.items():
            # 筛选当前模块的列（使用向量化操作）
            module_cols = [col for col in list(content[1].keys()) 
                        if col != 'timestamp']
            
            # 无参数列时的容错处理 
            if not module_cols:
                time_min = combined_data['timestamp'][0]
                time_max = combined_data['timestamp'][-1]
                if time_min == time_max:
                    data_time = time_min
                else:
                    data_time = {"开始时间": time_min, "结束时间": time_max}
                return {"key_parameters": {"错误": "    <get_status_sequence>无有效参数列", "数据时间": data_time}, "full_data": {}} 
                
            # 提取模块数据子集
            module_df_ = df_combined[module_cols]
            module_df = module_df_.apply(pd.to_numeric, errors='coerce')
            # 存储结果 
            max_values[content[0]] = module_df.max().apply(lambda  x: np.round(x,  1)).to_dict() 
            min_values[content[0]] = module_df.min().apply(lambda  x: np.round(x,  1)).to_dict() 
            average_values[content[0]] = module_df.mean().apply(lambda  x: np.round(x,  1)).to_dict()     

        for module_name in average_values:
            sod[module_name] = {}
            sod[module_name]["异常检测结果"] = sensor_outlier_detection(average_values[module_name])['report'] #异常检测报告
        # 目前只返回均值，后续按需求返回极值
        time_min = combined_data['timestamp'][0]
        time_max = combined_data['timestamp'][-1]
        if time_min == time_max:
            data_time = time_min
        else:
            data_time = {"开始时间": time_min, "结束时间": time_max}
        result = {
            "key_parameters": {
                "异常检测结果": sod,
                "能源参数均值": average_values,
                "start_time": time_min,
                "end_time": time_max,
                "数据时间": data_time
            },
            "full_data": {
                "异常检测结果": sod,
                "能源参数均值": average_values,
                "最大值": max_values,
                "最小值": min_values,
                "start_time": time_min,
                "end_time": time_max,
                "数据时间": data_time
            }
        }
        # result = {"历史时间段内能源参数均值": average_values, "历史时间段内能源参数最大值": max_values,"历史时间段内能源参数最小值": min_values,"timestamp": f"{start_time}~{end_time}"}
        logger.info(f"    <series_ave_sensor_outlier_detection>异常检测结果：{str(result)[:100]}...")

        return result
    except Exception as e:
        logger.exception(f"    <series_ave_sensor_outlier_detection>能源异常检测分析时出错: {e}", exc_info=True)
        return {"key_parameters": {"错误": f"异常检测分析时出错: {str(e)}"}, "full_data": {}}

def series_sample_sensor_outlier_detection(log_dir: Union[str, Path], input_time: Dict[str, Any], **kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """
    Q132: 能源异常检测分析 
    Args:
    参数:
        log_dir (Union[str, Path]): 遥测日志文件所在的目录路径
        input_time (Dict[str, Any]): 包含目标时间信息的字典
        **kwargs (Dict[str, Any]): 其他关键字参数
    Returns:
        Dict[str, Any]
        
    Author: cc
    """
    try:
        # **kwargs: apid_info, user_query, module_info
        logger.info("    <series_sample_sensor_outlier_detection>进行历史时段能源数据查询") 
        start_time = input_time.get("start_time")
        end_time = input_time.get("end_time")
        log_dir = Path(log_dir)  # str变为Path
        # 能源apid信息
        apid_info = kwargs.get('apid_info', None)
        logger.info(f"    <series_sample_sensor_outlier_detection>读取的能源知识库内容: {apid_info}")  
        apid = list(apid_info.keys())
        # focus_apid = get_apid_in_query(kwargs.get('user_query', None), apid)
        # 能源模块信息
        # power_module = kwargs.get('module_info', None)
        # logger.info(f"    <series_sample_sensor_outlier_detection>读取的能源知识库内容: {power_module}", exc_info=True)
        # # 获取用户需要查询的能源模块名称
        # focus_module = get_module_in_query(kwargs.get('user_query', None), power_module, apid_info)
        focus_module = {}
        outlier_info = kwargs.get('outlier_info', None)
        for module_name in outlier_info:
            if module_name in kwargs.get('user_query', None):
                focus_module[module_name] = outlier_info[module_name]
        if focus_module == {}:
            focus_module = outlier_info
        logger.info(f"    <series_sample_sensor_outlier_detection>异常检测对象: {focus_module}", exc_info=True)

        # 基于apid选择需要读取的csv,获得df_
        filepath, time_diff = find_closest_csv(log_dir,apid, start_time=start_time, end_time=end_time)
        if not filepath:
            return  {"错误": "未找到时间匹配的文件，未能获取到能源参数信息", "数据时间": input_time}
    
        df_ = read_multiple_csv(filepath, verbose=True)
        if df_.empty:
            return {"错误": "能源参数缺失，未能获取到能源参数信息", "数据时间": input_time}
        
        # 基于focus_module选择需要读取的参数
        focus_parameters = []
        for name in focus_module:
            module_values = list(focus_module[name].values())
            focus_parameters.extend(module_values) 
        
        df = safe_select_columns(df_,focus_parameters)
        
        # 初始化数据结构
        combined_data = {'timestamp': []}
        # 提取时间戳和传感器数据
        """
        将df中"timestamp"列给combined_data['time']
        将df中其他列根据power_module_info给combined_data添加对应的参数列表
        """
            # 1. 处理时间列 - 添加健壮性检查 
        if "timestamp" in df.columns: 
            combined_data['timestamp'] = df["timestamp"].tolist()
        else:
            logger.info(f"    <series_sample_sensor_outlier_detection> ⚠️ 警告: 数据中缺少'timestamp'列",exc_info=True)
            combined_data['timestamp'] = []

        
        # ===== 预处理：构建快速映射字典 ===== 
        param_module_map = {}
        for module in focus_module:
            for name, tm_code in focus_module[module].items():
                param_module_map[name] = (module, tm_code)  # 映射关系：新列名 → (模块, 遥测码)
        
        # ===== 向量化构建combined_data ===== 
        if 'timestamp' in df.columns:
            combined_data = {'timestamp': df['timestamp'].tolist()}  # 初始化时间列
        else:
            combined_data = {'timestamp': []}
        
        # 一次性提取所有需要的列（避免循环中的逐列操作）
        all_tm_codes = {tm for _, tm in param_module_map.values()} 
        valid_columns = [col for col in all_tm_codes if col in df.columns] 
        
        # 列名从代号换为参数名
        for tm_code in valid_columns:
            for new_key, (apid_name, code) in param_module_map.items(): 
                if code == tm_code:
                    combined_data[new_key] = df[tm_code].tolist()
                    break 
        
        # 批量处理所有数值列
        for key in list(combined_data.keys()): 
            if key != 'timestamp':
                combined_data[key] = vectorized_fill_nan(combined_data[key])
        if not combined_data.get('timestamp'):
            return {"错误": "数据缺少有效时间戳，无法进行统计计算", "数据时间": input_time}
        
        # 将字典转换为DataFrame加速计算（速度提升100倍）
        df_combined = pd.DataFrame(combined_data)

        # 1. 时间戳处理
        if 'timestamp' in df_combined.columns: 
            df_combined['timestamp'] = pd.to_datetime( 
            df_combined['timestamp'], 
            format='ISO8601',  # 关键修复 
            errors='coerce'  # 无效时间转为NaT
        )
            timestamps = df_combined['timestamp']
            
            # 2. 采样点生成 (等间隔10个点)
            if len(timestamps) > 10:
                step = max(1, len(timestamps) // 10)
                sample_indices = range(0, len(timestamps), step)[:10]
            else:
                sample_indices = range(len(timestamps))
            
            # 3. 构建模块到参数的映射 
            module_parameters = {}
            for module, params in focus_module.items(): 
                module_parameters[module] = list(params.keys()) 
            
            # 4. 初始化结果存储结构 
            sample_results = {i: {} for i in sample_indices}
            
            # 5. 构建参数状态跟踪器（三层嵌套字典：模块->参数->时间索引）
            param_status_tracker = defaultdict(
                lambda: defaultdict(lambda: {'timestamps': [], 'values': [], 'outlier_probs': [],'seq_index':[]})
            )
            
            # 6. 遍历每个采样点进行异常检测
            for seq_idx, data_idx in enumerate(sample_indices):
                sample_time = timestamps.iloc[data_idx] 
                sample_record = {
                    'timestamp': sample_time.strftime('%Y-%m-%d  %H:%M:%S'),
                    'values': {}
                }
                
                sample_data = df_combined.iloc[data_idx].to_dict() 
                
                # 按模块处理采样点数据 
                for module, params in focus_module.items(): 
                    module_data = {
                        param: sample_data.get(param,  np.nan) 
                        for param in module_parameters[module]
                    }
                    
                    # 执行异常检测
                    detection_result = sensor_outlier_detection(module_data)
                    sample_results[data_idx]["timestamp"] = sample_time.strftime('%Y-%m-%d %H:%M:%S')
                    sample_results[data_idx][module] = detection_result.get('report',  {})
                    
                    sample_record['values'][module] = module_data 
                    
                    # 记录每个参数的状态变化 
                    for param in module_parameters[module]:
                        index = module_parameters[module].index(param) 
                        param_status_tracker[module][param]['timestamps'].append(sample_time)
                        param_status_tracker[module][param]['values'].append(module_data[param])
                        param_status_tracker[module][param]['outlier_probs'].append(detection_result.get("bayesian").get("outlier_probs")[index])
                        param_status_tracker[module][param]['seq_index'].append(seq_idx)
            
            # 7. 识别异常概率激增点（核心修改）
            anomaly_surge_points = defaultdict(lambda: defaultdict(list))
            
            # 分析每个模块的每个参数 
            for module, params in param_status_tracker.items(): 
                for param, data in params.items(): 
                    status_sequence = data['outlier_probs']
                    timestamps = data['timestamps']
                    seq_indexes = data['seq_index']
                    values = data['values']
                    
                    # 计算滑动窗口异常概率（窗口大小=3）
                    window_size = 3 
                    anomaly_probs = []
                    
                    for i in range(len(status_sequence)):
                        start = max(0, i - window_size + 1)
                        end = i + 1 
                        window_status = status_sequence[start:end]
                        prob = sum(window_status) / len(window_status)
                        anomaly_probs.append(prob) 
                    
                    # 检测概率激增点（变化率超过阈值）
                    surge_threshold = 20  # 增长超过20%
                    for i in range(1, len(anomaly_probs)):
                        prev_prob = anomaly_probs[i-1]
                        current_prob = anomaly_probs[i]
                        
                        increment = (current_prob - prev_prob) 
                        
                        if increment >= surge_threshold:
                            surge_point = {
                                'previous_timestamp': timestamps[i].strftime('%Y-%m-%d %H:%M:%S'),
                                'previous_prob': prev_prob,
                                'current_timestamp': timestamps[i-1].strftime('%Y-%m-%d %H:%M:%S'),
                                'current_prob': current_prob,
                                'increment': increment,
                                'value': values[i],
                                'seq_index': seq_indexes[i]
                            }
                            anomaly_surge_points[module][param].append(surge_point)
            
            # 8. 构建最终结果
            ts_min = timestamps.min()
            ts_max = timestamps.max()
            if ts_min == ts_max:
                data_time = str(ts_min)
            else:
                data_time = {"开始时间": str(ts_min), "结束时间": str(ts_max)}
            result = {
                "采样点异常检测": sample_results,
                "异常概率激增点": dict(anomaly_surge_points),
                "采样策略": f"共{len(sample_indices)}个采样点(间隔{step if len(timestamps)>10 else 1}个数据点)",
                "参数状态跟踪": param_status_tracker,
                "数据时间": data_time
            }
            
            logger.info(f"     <series_sample_sensor_outlier_detection>异常概率激增分析完成，发现{len(anomaly_surge_points)}个模块存在异常激增点")
            print(result)
            return result 
    
    except Exception as e:
        logger.exception(f"     <modified_detection>异常概率激增分析出错: {e}")
        return {"错误": f"异常概率激增分析失败: {str(e)}"}

def check_PCDU_status(log_dir: Union[str, Path], input_time: Dict[str, Any], **kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """
    Q14
    检查一段时间内PCDU(电源控制和分配单元)的工作状态
    
    该函数通过两种方法计算PCDU的分流功率，并比较两者结果来判断PCDU工作是否正常。
    方法1: 功率守恒法 - 根据输入输出功率差计算分流功率
    方法2: 级数查表法 - 根据分流状态电压查表获得分流系数后计算功率
    
    Args:
        log_dir (Union[str, Path]): 日志文件目录路径
        input_time (Dict[str, Any]): 包含时间范围信息的字典，应包含"start_time"和"end_time"键
        **kwargs (Dict[str, Any]): 其他配置参数，应包含"PCDU_configs"键用于PCDU配置
                        可选参数:
                        - warning_threshold: float, 警告阈值百分比 (默认15%)
                        - error_threshold: float, 错误阈值百分比 (默认20%)
        
    Returns:
        Dict[str, Any]: 包含PCDU状态检查结果的字典
        
    Author: Huangyk
    """
    try:
        # 记录PCDU数据查询日志并初始化参数
        logger.info("    <check_PCDU_status>进行PCDU数据序列查询")
        log_dir = Path(log_dir)  # str变为Path

        
        # 获取阈值设置
        warning_threshold = kwargs.get('warning_threshold', 15.0)  # 警告阈值，默认15%
        error_threshold = kwargs.get('error_threshold', 20.0)      # 错误阈值，默认20%

        target_time = input_time.get("target_time")
        start_time = input_time.get("start_time")
        end_time = input_time.get("end_time")
        
        if start_time and end_time and datetime.fromisoformat(start_time) > datetime.fromisoformat(end_time):
            logger.warning("    <check_PCDU_status> 警告: start_time晚于end_time，无法解析")
            logger.info(f"    <check_PCDU_status> 输入的start_time: {start_time}, end_time: {end_time}")
            return {"key_parameters": {"错误": "时间范围错误！start_time晚于end_time。请检查输入参数！", "数据时间": input_time}, "full_data": {}}
        
        focus_apid = ["0056"]  # PCDU相关的APID

        # 获取PCDU模块信息并筛选出PCDU相关参数
        PCDU_module = kwargs.get('module_info', {})
        logger.info(f"    <check_PCDU_status>读取的PCDU知识库内容: {PCDU_module}")
        #获取用户需要查询的模块名称
        focus_module = {k: v for k, v in PCDU_module.items() if k=="PCDU"}

        # 查找时间范围内的CSV文件
        if target_time and not start_time and not end_time:
            filepath, time_diff = find_closest_csv(log_dir, focus_apid, target_time=target_time)
            start_time = target_time
            end_time = target_time
        else:
            filepath, time_diff = find_closest_csv(log_dir, focus_apid, start_time=start_time, end_time=end_time)
        
        if not filepath:
            logger.warning(f"    <check_PCDU_status> 警告: 未找到在{start_time}到{end_time}时间范围内的遥测文件")
            logger.info(f"    <check_PCDU_status> 输入的start_time: {start_time}, end_time: {end_time}")
            return {"key_parameters": {"错误": f"未找到在{start_time}到{end_time}时间范围内的遥测文件！请检查输入参数！", "数据时间": input_time}, "full_data": {}}

        logger.info(f"    <check_PCDU_status> ✅ 匹配文件: {filepath}")
        logger.info(f"    <check_PCDU_status> 时间差: {time_diff:.2f}秒 ({time_diff/3600:.2f}小时)")
        
        # 读取CSV文件并筛选出所需参数
        df_ = read_multiple_csv(filepath, verbose=True)
        if df_.empty:
            return {"key_parameters": {"错误": "缺少PCDU参数，无法进行状态检查", "数据时间": input_time}, "full_data": {}}
        
        # 基于focus_module选择需要读取的参数
        focus_parameters = []
        for name in focus_module:
            module_values = list(focus_module[name].values())
            focus_parameters.extend(module_values) 

        df = safe_select_columns(df_, focus_parameters)
        logger.info(f"    <check_PCDU_status>读取的遥测数据行数: {len(df)}")
        
        # 如果提供了target_time，则只处理该时刻的数据
        if target_time and not input_time.get("start_time") and not input_time.get("end_time"):
            # 找到最接近target_time的行
            closest_row = find_closes_row_in_df(df, target_time)
            if closest_row.empty:
                return {"key_parameters": {"错误": f"未找到接近{target_time}的遥测数据", "数据时间": input_time}, "full_data": {}}
            df = pd.DataFrame([closest_row])
        
        # 进行噪声过滤
        # df_clean = adaptive_noise_filter(df)
        df_clean = df.copy()
        logger.info(f"    <check_PCDU_status>过滤后的遥测数据行数: {len(df_clean)}")

        # ===== 预处理：构建快速映射字典 ===== 
        # 构建遥测参数映射字典，将遥测码映射到参数名称
        param_module_map = {}
        apid_info = kwargs.get("apid_info", {})
        for apid_name, apid_content in apid_info.items():
            for name, tm_code in apid_content.items():
                param_module_map[tm_code] = name 
                    # 映射关系：新列名 → (模块, 遥测码)
        
        # 提取时间戳
        timestamps = pd.to_datetime(df_clean['timestamp'], utc=True, errors='coerce')
        
        # 构建遥测数据字典
        rs_data = {'timestamp': timestamps}
        for key, value in df_clean.items():
            if key != 'timestamp':
                try:
                    if key in param_module_map:
                        param_name = param_module_map[key]
                        # 使用pandas和numpy进行向量化操作，提高效率
                        try:
                            # 尝试将整个列转换为数值类型
                            rs_data[param_name] = pd.to_numeric(value, errors='coerce')
                        except (TypeError, ValueError):
                            # 如果转换失败，保留原始值
                            rs_data[param_name] = value.values
                    else:
                        logger.warning(f"    <check_PCDU_status> 未找到参数映射: {key}")
                except KeyError:
                    logger.warning(f"    <check_PCDU_status> 未找到参数映射: {key}")

        # 调用PCDU物理模型进行计算
        physical_results = PCDU_physical_model(rs_data, kwargs)
        
        # 转换结果为DataFrame以便处理
        full_results_df = pd.DataFrame(physical_results)
        
        # 提取需要的数据用于后续处理
        error_percent_all = full_results_df["计算误差百分比(%)"].values
        is_normal_all = full_results_df["PCDU工作状态是否正常"].values
        
        # 应用阈值过滤数据
        warning_mask = (error_percent_all >= warning_threshold) & (error_percent_all < error_threshold)
        error_mask = error_percent_all >= error_threshold
        filtered_mask = warning_mask | error_mask
        
        # 只保留超过阈值的数据
        results_df = full_results_df[filtered_mask].copy()
        
        # 添加状态标签列
        status_labels = np.where(
            error_percent_all[filtered_mask] >= error_threshold, 
            '异常', 
            np.where(error_percent_all[filtered_mask] >= warning_threshold, '警告', '正常')
        )
        results_df['状态标签'] = status_labels
        analysis_results = results_df.to_dict('list') if not results_df.empty else {}
        
        # 计算总体统计
        total_count = len(full_results_df)
        normal_count = np.sum(~filtered_mask)  # 正常数据数量
        warning_count = np.sum(warning_mask)   # 警告数据数量
        error_count = np.sum(error_mask)       # 错误数据数量
        
        stats = {
            "总检查次数": int(total_count),
            "正常次数": int(normal_count),
            "警告次数": int(warning_count),
            "异常次数": int(error_count),
            "正常率(%)": round(float(normal_count) / float(total_count) * 100, 2) if total_count > 0 else 0,
            "警告率(%)": round(float(warning_count) / float(total_count) * 100, 2) if total_count > 0 else 0,
            "异常率(%)": round(float(error_count) / float(total_count) * 100, 2) if total_count > 0 else 0,
        }
        
        # 无数据时的处理
        if total_count == 0:
            logger.warning("     <check_PCDU_status>⚠️ 未发现任何有效数据")
            ts_min = timestamps.min()
            ts_max = timestamps.max()
            if ts_min == ts_max:
                data_time = str(ts_min)
            else:
                data_time = {"开始时间": str(ts_min), "结束时间": str(ts_max)}
            return {
                "key_parameters": {
                    "警告": "无有效数据",
                    "工作状态": "否",
                    "时间范围": f"{start_time}~{end_time}",
                    "数据时间": data_time
                },
                "full_data": {}
            }
        
        logger.info(f"     <check_PCDU_status> 成功分析 {total_count} 个数据点，其中 {warning_count} 个警告，{error_count} 个异常")
        
        # 返回完整结果，包括所有分析数据和过滤后的关键数据
        ts_min = timestamps.min()
        ts_max = timestamps.max()
        if ts_min == ts_max:
            data_time = str(ts_min)
        else:
            data_time = {"开始时间": str(ts_min), "结束时间": str(ts_max)}
        return {
            "key_parameters": {
                "总体统计": stats,
                "分析时间": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "数据时间": data_time
            },
            "full_data": {
                "警告或异常数据及结果": analysis_results
            }
        }
    except Exception as e:
        logger.exception(f"    <check_PCDU_status>检查PCDU工作状态时出错: {e}", exc_info=True)
        return {"key_parameters": {"错误": f"检查PCDU工作状态时出错: {str(e)}"}, "full_data": {}}

def energy_crisis_judge(log_dir: Union[str, Path], input_time: Dict[str, Any], **kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """
    Q15 
    根据遥测参数判断卫星是否有能源危机
    参数:
        log_dir (Union[str, Path]): 遥测日志文件所在的目录路径
        input_time (Dict[str, Any]): 包含目标时间信息的字典
        **kwargs (Dict[str, Any]): 其他关键字参数
    Returns:
        Dict[str, Any]
        
    Author: Meizhm
    """
    try:
        from utils.extra_models import energy_judge_tool
        logger.info("   <energy_crisis_judge>进入能源危机评估模块")
        #log_dir = Path(log_dir)
        focus_parameters = kwargs.get('energy_crisis_judge_data', []) #模块需要的遥测代号列表
        config_params = kwargs.get('configuration_parameter', {}) #模块需要的配置参数
        df = get_df_data(log_dir, input_time, kwargs, focus_parameters)
        df_part = df[focus_parameters]
        df_part_time = pd.to_datetime(df['timestamp'], errors='coerce') #时间列转换为Timestamp类型
        #参数顺序 [能源危机标识,放电开关状态,蓄电池组放电电流遥测,蓄电池组电压] 如果没有相关参数就置空列表
        energy_data = {'timestamp': df_part_time}
        energy_data.update({'energy_crisis_sign': df_part[focus_parameters[0]] if focus_parameters[0] else pd.DataFrame({'energy_crisis_sign':[]})})
        energy_data.update({'discharge_switch_status': df_part[focus_parameters[1]] if focus_parameters[1] else pd.DataFrame({'discharge_switch_status':[]})})
        energy_data.update({'battery_pack_discharge_current': df_part[focus_parameters[2]] if focus_parameters[2] else pd.DataFrame({'battery_pack_discharge_current':[]})})
        energy_data.update({'battery_pack_voltage': df_part[focus_parameters[3]] if focus_parameters[3] else pd.DataFrame({'battery_pack_voltage':[]})})
        logger.info(f"  <energy_crisis_judge> 输入参数为: {list(energy_data.keys())}")
        judge_results = energy_judge_tool(energy_data, config_params)
        time_min = df_part_time.min()
        time_max = df_part_time.max()
        if time_min == time_max:
            data_time = str(time_min)
        else:
            data_time = {"开始时间": str(time_min), "结束时间": str(time_max)}
        return {
            'key_parameters': {
                '能源危机记录': judge_results,
                '数据时间': data_time
            },
            'full_data': {
                '能源危机记录': judge_results
            }
        }
    except Exception as e:
        # logger.exception(f"    <energy_crisis_judge>能源危机判断出错: {e}", exc_info=True)
        return {'key_parameters': {'错误': f"能源危机判断出错: {e}"}, 'full_data': {}}

def power_safety_mode_diagnosis(log_dir: Union[str, Path], input_time: Dict[str, Any], regular=False, **kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """
    Q16
    卫星能源安全模式故障诊断
    步骤：
    1、获取一个时刻/一段时间内的一系列遥测参数(kwargs获取)
    2、对于1中的卫星工作模式、能源危机标识、蓄电池组过放电标志的遥测值，通过查表(kwargs获取)进行判断:
        例如：卫星工作模式：55H-正常模式；AAH-安全模式
            能源危机标识：55H-能源正常；AAH-能源异常
            蓄电池组过放电标志：00H-能源正常；11H-一级能源预警；22H-二级能源预警
        表应为字典形式，{遥测代号:{遥测值:状态描述}}
    3、对于1中的母线/综电/姿轨控等遥测值，通过查表或卡阈值(kwargs获取)进行查判断
    4、如果是时刻，则返回2、3后的结果；
       如果是一段时间，则对时间段内数据：
        （1）找出所有连续的安全模式时段，每个时段只取第一个时刻点
        （2）返回内容包括所有安全模式时间段的第一个时刻点和最后一次安全模式时间段的第一个时刻点
    5、返回结果字典还需要包括该时刻/时间段是否进入过安全模式
    
    Args:
        log_dir (Union[str, Path]): 日志文件目录路径
        input_time (Dict[str, Any]): 包含时间范围信息的字典，应包含"target_time"或"start_time"和"end_time"键
        regular (bool): 是否为定期任务调用，默认为False
        **kwargs (Dict[str, Any]): 其他配置，包含apid_info、module_info、user_query、translation等
        
    Returns:
        Dict[str, Any]: 包含能源安全模式诊断结果的字典
        
    Author: Huangyk
    """
    try:
        log_dir = Path(log_dir)
        logger.info("    <power_safety_mode_diagnosis>开始进行卫星能源安全模式故障诊断")
        
        # # 1. 统一加载配置
        # config = {
        #     'power_safety_codes': kwargs.get('power_safety_codes', []),
        #     'power_judge_codes': kwargs.get('power_judge_codes', []),
        #     'telecode_to_cn': parse_telecode_to_cn(kwargs.get("apid_info", {})),
        #     'translation': kwargs.get('translation', {}),
        #     'thresholds': kwargs.get('thresholds', {})
        # }
        
        # 2. 获取数据
        focus_parameters = kwargs['power_safety_codes'] + kwargs['power_judge_codes']
        df_ = get_df_data(log_dir, input_time, kwargs, focus_parameters, soft = False)
        telecode_to_cn = parse_telecode_to_cn(kwargs.get("apid_info", {}))
        # 根据主参数的时刻点进行对齐，取最接近的值进行填充
        df = align_multiple_parameters(df_,kwargs['power_safety_codes'][0],focus_parameters)
        # df__ = get_df_data(log_dir, input_time, kwargs, focus_parameters, soft = True)
        # 3. 初始化结果
        diagnosis_results = {
            "进入过安全模式": False,
            "最近一次安全模式起始点": None,
            "所有安全模式时间段起始点": [],
            "数据行数": len(df),
            "数据时间": input_time,
        }
        
        if df.empty:
            logger.warning("    <power_safety_mode_diagnosis>未获取到有效数据")
            return {
                "key_parameters": {
                    "进入过安全模式": diagnosis_results.get("进入过安全模式"),
                    "最近一次安全模式起始点": diagnosis_results.get("最近一次安全模式起始点"),
                    "数据时间": diagnosis_results.get("数据时间")
                },
                "full_data": {
                    "所有安全模式时间段起始点": diagnosis_results.get("所有安全模式时间段起始点", []),
                    "数据行数": diagnosis_results.get("数据行数", 0)
                }
            }
        
        time_min = df['timestamp'].min()
        time_max = df['timestamp'].max()
        if time_min == time_max:
            diagnosis_results["数据时间"] = time_min
        else:
            diagnosis_results["数据时间"] = {"开始时间": time_min, "结束时间": time_max}
        
        # 4. 判断时间模式
        is_single_time = (
            input_time.get("target_time") is not None and 
            input_time.get("start_time") is None and 
            input_time.get("end_time") is None
        )
        
        def _process_single_time_diagnosis(
            df: pd.DataFrame, 
            telecode_to_cn,
            config: Dict[str, Any], 
            diagnosis_results: Dict[str, Any]
        ) -> Dict[str, Any]:
            """处理单个时刻点诊断"""
            # mapping_result_df = telecode_mapping_and_threshold(
            #     df, telecode_to_cn, config['translation'], config['thresholds']
            # )
            mapping_result_df = translation_judge(
                df, telecode_to_cn, config.get('translation',{}), config.get('bin_thresholds',{}),config.get('thresholds',{})
            )
            
            
            # 向量化检查安全模式
            if _check_enter_safety_mode_vectorized(mapping_result_df, config['power_safety_codes']):
                # 重命名列并获取结果
                mapping_result_df.rename(columns=telecode_to_cn, inplace=True)
                result_dict = _df_row_to_dict(mapping_result_df.iloc[0])
                
                diagnosis_results.update({
                    "进入过安全模式": True,
                    "最近一次安全模式起始点": result_dict,
                    "所有安全模式时间段起始点": [result_dict]
                })
            
            return diagnosis_results


        def _process_time_range_diagnosis(
            df: pd.DataFrame, 
            telecode_to_cn,
            config: Dict[str, Any], 
            diagnosis_results: Dict[str, Any]
        ) -> Dict[str, Any]:
            """处理时间段诊断"""
            # 1. 检查是否进入过安全模式
            enter_safety_mode = _check_enter_safety_mode_vectorized(df, config['power_safety_codes'])
            if not enter_safety_mode:
                return diagnosis_results
            
            diagnosis_results["进入过安全模式"] = True
            
            # 2. 获取安全模式时段起始点
            safety_start_rows = _get_safety_mode_periods_vectorized(df, config['power_safety_codes'][0])
            if safety_start_rows.empty:
                return diagnosis_results
            
            # 3. 批量处理所有起始点
            # mapping_result_df = telecode_mapping_and_threshold(
            #     safety_start_rows, 
            #     telecode_to_cn, 
            #     config['translation'], 
            #     config['thresholds']
            # )
            mapping_result_df = translation_judge(
                safety_start_rows, telecode_to_cn, config.get('translation',{}), config.get('bin_thresholds',{}),config.get('thresholds',{}))

            mapping_result_df.rename(columns=telecode_to_cn, inplace=True)
            
            # 4. 转换为结果格式
            safety_mode_periods = [
                _df_row_to_dict(row) 
                for _, row in mapping_result_df.iterrows()
            ]
            
            diagnosis_results.update({
                "所有安全模式时间段起始点": safety_mode_periods,
                "最近一次安全模式起始点": safety_mode_periods[-1] if safety_mode_periods else None
            })
            
            return diagnosis_results


        def _check_enter_safety_mode_vectorized(df: pd.DataFrame, power_safety_codes: List[str]) -> bool:
            """向量化检查是否进入安全模式"""
            if df.empty or not power_safety_codes:
                return False
            
            # 使用正则表达式一次匹配多个模式
            pattern = "安全模式|能源异常|一级能源预警|二级能源预警"
            
            # 检查存在的列
            for col in power_safety_codes:
                if col in df.columns:
                    # 尝试转换为字符串并检查
                    if df[col].astype(str).str.contains(pattern, na=False).any():
                        return True
            
            return False

        def _get_safety_mode_periods_vectorized(df: pd.DataFrame, safety_mode_col: str) -> pd.DataFrame:
            """
            向量化获取安全模式时段的起始点
            """
            pattern = "安全模式|能源异常|一级能源预警|二级能源预警"
            is_safety_mode = df[safety_mode_col].astype(str).str.contains(pattern, na=False)
            
            if not is_safety_mode.any():
                return pd.DataFrame()
            
            # 找到每个连续段的起始点
            # 当前是安全模式且前一个不是（或当前是第一行）
            safety_mode_shifted = pd.concat([pd.Series([False]), is_safety_mode.iloc[:-1]]).reset_index(drop=True)
            safety_period_starts = is_safety_mode & (~safety_mode_shifted)
            
            return df[safety_period_starts]

        def _df_row_to_dict(row: pd.Series) -> Dict[str, Any]:
            """将单行数据转换为字典格式，并确保时间戳为字符串"""
            result = {}
            
            for col, val in row.items():
                # 处理空值
                if pd.isna(val):
                    result[col] = ["无数据"]
                # 检查是否为时间戳类型
                elif isinstance(val, (pd.Timestamp, datetime)):
                    # 转换为字符串，可以指定格式
                    result[col] = [val.strftime("%Y-%m-%d %H:%M:%S.%f")]  # 完整格式
                    # 或者使用: result[col] = [val.isoformat()]  # ISO格式
                # 检查是否为NumPy datetime64类型
                elif isinstance(val, np.datetime64):
                    # 通过pandas转换
                    ts = pd.Timestamp(val)
                    result[col] = [ts.strftime("%Y-%m-%d %H:%M:%S.%f")]
                else:
                    # 其他类型直接放入列表
                    result[col] = [val]
            
            return result
        
        if is_single_time:
            # 处理单个时刻点
            raw_result = _process_single_time_diagnosis(df,telecode_to_cn, kwargs, diagnosis_results)
        else:
            # 处理时间段
            raw_result = _process_time_range_diagnosis(df,telecode_to_cn, kwargs, diagnosis_results)
        
        return {
            "key_parameters": {
                "进入过安全模式": raw_result.get("进入过安全模式"),
                "最近一次安全模式起始点": raw_result.get("最近一次安全模式起始点"),
                "数据时间": raw_result.get("数据时间")
            },
            "full_data": {
                "所有安全模式时间段起始点": raw_result.get("所有安全模式时间段起始点", []),
                "数据行数": raw_result.get("数据行数", 0)
            }
        }
    except Exception as e:
        logger.exception(f"    <power_safety_mode_diagnosis>能源安全模式故障诊断时出错: {e}")
        return {
            "key_parameters": {
                "错误": f"能源安全模式故障诊断时出错: {str(e)}",
                "进入过安全模式": False
            },
            "full_data": {}
        }

def _q12_timestamp(value: Any, *, naive_timezone: str = "UTC") -> pd.Timestamp:
    timestamp = pd.to_datetime(value, errors="raise")
    if isinstance(timestamp, pd.DatetimeIndex):
        raise ValueError("时间范围必须是单个时间点")
    if timestamp.tzinfo is None:
        timestamp = timestamp.tz_localize(naive_timezone)
    return timestamp.tz_convert("UTC")


def _q12_request_window_utc(
    start_time: Any,
    end_time: Any,
) -> Tuple[pd.Timestamp, pd.Timestamp]:
    start = _q12_timestamp(start_time, naive_timezone="Asia/Shanghai")
    end = _q12_timestamp(end_time, naive_timezone="Asia/Shanghai")
    if start > end:
        raise ValueError("Q12 请求开始时间晚于结束时间")
    return start, end


def _q12_data_time(timestamps: pd.Series) -> Any:
    valid = pd.Series(timestamps).dropna()
    if valid.empty:
        return None
    start = pd.Timestamp(valid.min()).isoformat()
    end = pd.Timestamp(valid.max()).isoformat()
    return start if start == end else {"开始时间": start, "结束时间": end}


def _q12_parameter_apids(apid_info: Dict[str, Any], focus_parameters: List[str]) -> Dict[str, str]:
    reverse_mapping = {}
    for apid, parameters in apid_info.items():
        if not isinstance(parameters, dict):
            continue
        for parameter in parameters.values():
            reverse_mapping[parameter] = apid
    missing = [parameter for parameter in focus_parameters if parameter not in reverse_mapping]
    if missing:
        raise ValueError(f"Q12 配置缺少遥测字段到 APID 的映射: {missing}")
    return {parameter: reverse_mapping[parameter] for parameter in focus_parameters}


def _q12_read_and_align(
    filepaths: List[str],
    focus_parameters: List[str],
    apid_info: Dict[str, Any],
    start_time: Any,
    end_time: Any,
    required_parameters: List[str],
    anchor_parameter: str = "TMK7113",
    tolerance_seconds: float = 12.0,
    max_gap_seconds: float = 60.0,
) -> Tuple[pd.DataFrame, Dict[str, Any], Any]:
    start = _q12_timestamp(start_time)
    end = _q12_timestamp(end_time)
    if start > end:
        raise ValueError("Q12 请求开始时间晚于结束时间")

    parameter_apids = _q12_parameter_apids(apid_info, focus_parameters)
    anchor_apid = parameter_apids.get(anchor_parameter)
    if not anchor_apid:
        raise ValueError(f"Q12 缺少锚点字段 {anchor_parameter} 的 APID 映射")

    frames_by_apid = defaultdict(list)
    raw_rows = 0
    invalid_timestamps = 0
    outside_window = 0
    numeric_failures = defaultdict(int)
    nonfinite_values = defaultdict(int)
    vector_out_of_range = defaultdict(int)

    for filepath in filepaths:
        frame = pd.read_csv(filepath, encoding="utf-8", skipinitialspace=True, on_bad_lines="skip")
        raw_rows += len(frame)
        if "timestamp" not in frame.columns:
            invalid_timestamps += len(frame)
            continue
        present = [parameter for parameter in focus_parameters if parameter in frame.columns]
        if not present:
            continue

        frame = frame[["timestamp", *present]].copy()
        parsed_time = pd.to_datetime(frame["timestamp"], errors="coerce", utc=True)
        invalid_timestamps += int(parsed_time.isna().sum())
        frame["timestamp"] = parsed_time
        in_window = frame["timestamp"].between(start, end, inclusive="both")
        outside_window += int((frame["timestamp"].notna() & ~in_window).sum())
        frame = frame.loc[in_window].copy()

        for parameter in present:
            original = frame[parameter]
            numeric = pd.to_numeric(original, errors="coerce")
            numeric_failures[parameter] += int((original.notna() & numeric.isna()).sum())
            finite = np.isfinite(numeric.to_numpy(dtype=float, na_value=np.nan))
            nonfinite_values[parameter] += int((numeric.notna() & ~finite).sum())
            numeric = numeric.where(finite)
            if parameter in {"TMK7113", "TMK7114", "TMK7115"}:
                invalid_vector = numeric.notna() & ~numeric.between(-1.0, 1.0)
                vector_out_of_range[parameter] += int(invalid_vector.sum())
                numeric = numeric.mask(invalid_vector)
            frame[parameter] = numeric

        for apid in {parameter_apids[parameter] for parameter in present}:
            apid_parameters = [
                parameter for parameter in present if parameter_apids[parameter] == apid
            ]
            apid_frame = frame[["timestamp", *apid_parameters]].dropna(
                subset=apid_parameters, how="all"
            )
            if not apid_frame.empty:
                frames_by_apid[apid].append(apid_frame)

    missing_columns = []
    duplicate_extra_rows = 0
    source_frames = {}
    all_source_times = []
    for apid in sorted(set(parameter_apids.values())):
        apid_parameters = [
            parameter for parameter, mapped_apid in parameter_apids.items() if mapped_apid == apid
        ]
        if not frames_by_apid[apid]:
            missing_columns.extend(apid_parameters)
            continue
        source = pd.concat(frames_by_apid[apid], ignore_index=True, sort=False)
        source = source.sort_values("timestamp")
        duplicate_extra_rows += int(source.duplicated("timestamp").sum())
        for timestamp, group in source.groupby("timestamp", sort=False):
            for parameter in apid_parameters:
                if parameter in group and group[parameter].dropna().nunique() > 1:
                    raise ValueError(
                        f"Q12 APID {apid} 在 {timestamp.isoformat()} 存在冲突重复值: {parameter}"
                    )
        source = source.groupby("timestamp", as_index=False).first()
        for parameter in apid_parameters:
            if parameter not in source or not source[parameter].notna().any():
                missing_columns.append(parameter)
        source_frames[apid] = source.sort_values("timestamp").reset_index(drop=True)
        all_source_times.append(source["timestamp"])

    missing_required = sorted(set(required_parameters) & set(missing_columns))
    if missing_required:
        raise ValueError(f"Q12 必需遥测字段无有效数值: {missing_required}")
    if anchor_apid not in source_frames:
        raise ValueError(f"Q12 锚点 APID {anchor_apid} 无有效数据")

    anchor_parameters = [
        parameter for parameter, apid in parameter_apids.items() if apid == anchor_apid
    ]
    aligned = source_frames[anchor_apid][["timestamp", *anchor_parameters]].copy()
    aligned = aligned.dropna(subset=[p for p in anchor_parameters if p in required_parameters])
    aligned = aligned.sort_values("timestamp").reset_index(drop=True)
    alignment_missing = {}
    reused_source_groups = {}
    max_match_delta_seconds = {}

    for apid in sorted(set(parameter_apids.values()) - set(source_frames)):
        alignment_missing[apid] = int(len(aligned))
        reused_source_groups[apid] = 0
        max_match_delta_seconds[apid] = None

    for apid, source in source_frames.items():
        if apid == anchor_apid:
            continue
        apid_parameters = [
            parameter for parameter, mapped_apid in parameter_apids.items() if mapped_apid == apid
        ]
        source_time = f"_source_time_{apid}"
        source = source[["timestamp", *apid_parameters]].rename(columns={"timestamp": source_time})
        aligned = pd.merge_asof(
            aligned.sort_values("timestamp"),
            source.sort_values(source_time),
            left_on="timestamp",
            right_on=source_time,
            direction="nearest",
            tolerance=pd.Timedelta(seconds=tolerance_seconds),
        )
        matched = aligned[source_time].notna()
        alignment_missing[apid] = int((~matched).sum())
        reused_source_groups[apid] = int(
            (aligned.loc[matched, source_time].value_counts() > 1).sum()
        )
        if matched.any():
            max_match_delta_seconds[apid] = round(
                float(
                    (aligned.loc[matched, "timestamp"] - aligned.loc[matched, source_time])
                    .abs()
                    .dt.total_seconds()
                    .max()
                ),
                6,
            )
        else:
            max_match_delta_seconds[apid] = None

    aligned_count = len(aligned)
    complete = aligned.dropna(subset=required_parameters).copy()
    for parameter in focus_parameters:
        if parameter not in complete:
            complete[parameter] = np.nan
    complete["_segment_id"] = (
        complete["timestamp"].diff().dt.total_seconds().gt(max_gap_seconds)
    ).cumsum()

    combined_times = pd.concat(all_source_times, ignore_index=True) if all_source_times else pd.Series(dtype="datetime64[ns, UTC]")
    quality = {
        "匹配文件数": int(len(filepaths)),
        "原始总行数": int(raw_rows),
        "合并时间点数": int(combined_times.nunique()),
        "对齐后行数": int(aligned_count),
        "完整数值行数": int(len(complete)),
        "工况候选数": 0,
        "有效证据点数": 0,
        "筛除原因计数": {
            "时间戳无法解析": int(invalid_timestamps),
            "请求窗口外": int(outside_window),
            "重复时间戳额外行": int(duplicate_extra_rows),
            "数值转换失败": dict(numeric_failures),
            "非有限值": dict(nonfinite_values),
            "太阳矢量越界": dict(vector_out_of_range),
            "对齐缺失": alignment_missing,
            "必需字段缺失": int(aligned_count - len(complete)),
        },
        "对齐策略摘要": (
            f"anchor={anchor_apid}; direction=nearest; tolerance={tolerance_seconds:g}s; "
            f"source_reuse=bounded; gap>{max_gap_seconds:g}s split; "
            "request_naive_timestamp=Asia/Shanghai; source_naive_timestamp=UTC"
        ),
        "源记录复用组数": reused_source_groups,
        "最大匹配时间差_s": max_match_delta_seconds,
        "温度补偿": "禁用：TMU218/TMU219 为顶板散热面温度，太阳翼温度语义未确认",
    }
    return complete.reset_index(drop=True), quality, _q12_data_time(combined_times)


def solar_array_degradation_assessment(log_dir: Union[str, Path], input_time: Dict[str, Any],regular = False, **kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """
    Q12
    根据遥测参数判断卫星进入阴影区的时刻点,并找到给定时间之后的太阳翼稳定放电时刻点数据，对太阳翼输出电流进行归一化。
    Args:
        log_dir (Union[str, Path]): 日志文件目录路径
        input_time (Dict[str, Any]): 包含时间范围信息的字典，应包含"target_time"或"start_time"和"end_time"键
        regular (bool): 是否为定期任务调用，默认为False
        **kwargs (Dict[str, Any]): 其他配置，包含apid_info、module_info、user_query、translation等
        
    Returns:
        Dict[str, Any]: 包含太阳阵衰降评估结果的字典
        
    Author: Meizhm
    """
    try:
        logger.info("   <solar_array_degradation_assessment>进入太阳阵衰降评估模块")
        log_dir = Path(log_dir)  # str变为Path
        start_time = input_time.get("start_time", '')
        end_time = input_time.get("end_time", '')
        request_start_utc, request_end_utc = _q12_request_window_utc(start_time, end_time)
        request_start_utc_text = request_start_utc.isoformat()
        request_end_utc_text = request_end_utc.isoformat()
        apid_info = kwargs.get('apid_info', {})
        focus_parameters = kwargs.get('solar_array_degradation_assessment_data', []) #模块需要的遥测代号列表
        data_parameters = kwargs.get('solar_array_degradation_assessment_model', [])

        if len(data_parameters) < 5 or not focus_parameters:
            raise ValueError("Q12 遥测字段或模型分组配置为空")
        required_parameters = [
            *data_parameters[0],
            *(data_parameters[2][0] if data_parameters[2] else []),
            *data_parameters[3],
        ]
        focus_apid = sorted(find_apids_for_parameters(apid_info, focus_parameters))
        if not focus_apid:
            raise ValueError("Q12 未找到目标遥测字段对应的 APID")
        config_params = dict(kwargs.get('configuration_parameter', {}))
        config_params["enable_temperature_compensation"] = False
        config_params["max_contiguous_gap_seconds"] = 60.0
        candidate_parameters = {
            "candidate_low_current_threshold": 0.2,
            "candidate_minimum_low_duration_seconds": 60.0,
            "candidate_recovery_current_threshold": 13.5,
            "candidate_stabilization_wait_minutes": 1.0,
        }
        config_params.update(candidate_parameters)
        effective_filter_parameters = {
            "bus_vol_baseline": float(config_params.get("bus_vol_baseline", 15.5)),
            "solar_array_total_electricity_baseline": float(
                config_params.get("solar_array_total_electricity_baseline", 13.5)
            ),
            "saiSunAngle_baseline": float(config_params.get("saiSunAngle_baseline", 0.0)),
            "saiSunAngle_error_range": float(config_params.get("saiSunAngle_error_range", 8.0)),
        }
        logger.info(f"  <solar_array_degradation_assessment>模块需要的参数信息：{focus_parameters}") 
        # {'母线电压(AN)': 'TMN003', '帆板法线与太阳矢量夹角': 'TMX177', '太阳阵电流遥测': 'TMU028', '太阳翼温度1': 'TMN013', '太阳翼温度2': 'TMN014'}
        logger.info(f"  <solar_array_degradation_assessment>读取的太阳翼输出特性衰降遥测参数内容: {focus_parameters}")
        # File names use UTC dates, so discovery and row filtering share one converted window.
        filepath, _ = find_closest_csv(
            log_dir,
            focus_apid,
            start_time=request_start_utc_text,
            end_time=request_end_utc_text,
        )
        if not filepath:
            raise FileNotFoundError(f"<solar_array_degradation_assessment>未找到{start_time}到{end_time}时间区间内的遥测文件")
        logger.info(f"    <solar_array_degradation_assessment>✅ 匹配文件长度: {len(filepath)}") 
        df, data_quality, data_time = _q12_read_and_align(
            filepath,
            focus_parameters,
            apid_info,
            request_start_utc_text,
            request_end_utc_text,
            required_parameters,
        )
        data_quality["候选事件"] = {
            "语义版本": "candidate-evidence-v1",
            "语义": "持续低电流后观测高电流恢复，再等待稳定时间",
            "低电流阈值_A": float(config_params["candidate_low_current_threshold"]),
            "最短低电流持续_s": float(config_params["candidate_minimum_low_duration_seconds"]),
            "恢复高电流阈值_A": float(config_params["candidate_recovery_current_threshold"]),
            "恢复后稳定等待_min": float(config_params["candidate_stabilization_wait_minutes"]),
            "参数来源": "内置候选证据默认值（2026-07-31 用户批准）",
        }
        data_quality["有效证据筛选"] = {
            "母线电压下限_V": effective_filter_parameters["bus_vol_baseline"],
            "母线电压判据": ">",
            "滤波电流下限_A": effective_filter_parameters[
                "solar_array_total_electricity_baseline"
            ],
            "滤波电流判据": ">",
            "帆板太阳夹角基准_deg": effective_filter_parameters["saiSunAngle_baseline"],
            "帆板太阳夹角最大偏差_deg": effective_filter_parameters[
                "saiSunAngle_error_range"
            ],
            "角度判据": "abs(angle - baseline) <= max_error",
            "参数来源": {
                "母线电压": (
                    "configuration_parameter"
                    if "bus_vol_baseline" in kwargs.get("configuration_parameter", {})
                    else "源码默认值（尚未获领域批准）"
                ),
                "滤波电流": (
                    "configuration_parameter"
                    if "solar_array_total_electricity_baseline" in kwargs.get(
                        "configuration_parameter", {}
                    )
                    else "源码默认值（尚未获领域批准）"
                ),
                "帆板太阳夹角": (
                    "configuration_parameter"
                    if any(
                        key in kwargs.get("configuration_parameter", {})
                        for key in ("saiSunAngle_baseline", "saiSunAngle_error_range")
                    )
                    else "源码默认值（尚未获领域批准）"
                ),
            },
        }
        logger.info(
            "  <solar_array_degradation_assessment> Q12 对齐完成：锚点 %d 行，完整 %d 行",
            data_quality["对齐后行数"],
            data_quality["完整数值行数"],
        )
        if df.empty:
            result = {
                "key_parameters": {
                    "相对平均衰降率": None,
                    "数据时间": data_time,
                    "数据质量": data_quality,
                    "警告": "异步对齐后无完整候选行，未调用太阳阵物理模型",
                },
                "full_data": {"太阳阵衰降评估数据": [], "候选事件证据": []},
            }
            json.dumps(result, ensure_ascii=False, allow_nan=False)
            return result

        df_part = df[focus_parameters]
        df_part_time = df['timestamp']
        logger.info(f"  <solar_array_degradation_assessment> 滤波开始，遥测数据行数: {len(df_part)}")
        window_length = int(config_params.get('window_length', 6))
        df_part = (
            df.assign(**{parameter: df[parameter] for parameter in focus_parameters})
            .groupby('_segment_id', group_keys=False)[focus_parameters]
            .rolling(window=window_length, min_periods=1)
            .apply(trimmed_mean, raw=True)
            .reset_index(level=0, drop=True)
            .sort_index()
        )
        logger.info(f"  <solar_array_degradation_assessment> 滤波完成，遥测数据行数: {len(df_part)}")
        #logger.info(f'df_part的列的数据类型为：{df_part.dtypes}')
        #获取滤波之后相应的遥测参数 
        #参数顺序 [[母线电压列表],[分流状态列表],[计算角度四个参数(x,y,z,a)],[太阳阵电流列表],[温度列表]] 如果没有相关参数就置空列表
        #模型参数格式[[TMD016],[],[[TMK7113,TMK7114,TMK7115,TMK4323]],[TMD009],[TMU218,TMU219]]
        swd_data = {'df_part_time': df_part_time}
        if len(data_parameters[3]): #如果太阳阵电流列表的遥测参数存在
            candidate_electricity = np.min(df[data_parameters[3]], axis=1)
            swd_data['candidate_electricity'] = candidate_electricity
            electricity_judge = np.min(df_part[data_parameters[3]], axis=1) #电流判据
            swd_data['electricity_judge'] = electricity_judge
            if len(data_parameters[1]): #如果分流状态列表的遥测参数存在
                shunt_level_vs_voltage_table1 = kwargs.get('shunt_level_vs_voltage_table1', {})
                shunt_level_vs_voltage_table2 = kwargs.get('shunt_level_vs_voltage_table2', {})
                shunt_level_1 = df_part[data_parameters[1][0]].apply(lambda x: next((k for k, v in shunt_level_vs_voltage_table1.items() if v[0] <= x <= v[1]), 0.0)) #分流级数1
                shunt_level_2 = df_part[data_parameters[1][1]].apply(lambda x: next((k for k, v in shunt_level_vs_voltage_table2.items() if v[0] <= x <= v[1]), 0.0)) #分流级数2 
                shunt_ratio = float(config_params.get('shunt_ratio', 1.05))
                solar_electricity_1 = df_part[data_parameters[3][0]] * (12 / (shunt_ratio * shunt_level_1 + 12 - shunt_level_1)) #计算分流级数1归一化的电流
                solar_electricity_2 = df_part[data_parameters[3][1]] * (12 / (shunt_ratio * shunt_level_2 + 12 - shunt_level_2)) #计算分流级数2归一化的电流
                solar_electricity = solar_electricity_1 + solar_electricity_2 #计算归一化总电流
                shunt_state_judge = np.max(df_part[data_parameters[1]], axis=1) 
                swd_data['shunt_state_judge'] = shunt_state_judge
                swd_data['solar_electricity'] = solar_electricity
            else:
                solar_electricity = np.sum(df_part[data_parameters[3]], axis=1)  #如果没有分流状态则计算太阳阵总电流
                swd_data['solar_electricity'] = solar_electricity 
            if len(data_parameters[0]): #如果母线电压的遥测参数存在
                bus_voltage = np.min(df_part[data_parameters[0]], axis=1)
                swd_data['bus_voltage'] = bus_voltage  
            if len(data_parameters[2]): #如果角度计算的参数的列表存在
                df_sail_sun = df_part[data_parameters[2][0]] #计算帆板法线与太阳矢量夹角需要的四个参数
                saiSunAng = sail_sun_angle(df_sail_sun)
                swd_data['saiSunAng'] = saiSunAng
            # TMU218/TMU219 当前配置名称为顶板散热面温度，A1 不作为太阳翼温度使用。
        else:
            logger.info(f"  <solar_array_degradation_assessment> 太阳阵电流的遥测参数为空")
            time_min = df['timestamp'].min()
            time_max = df['timestamp'].max()
            if time_min == time_max:
                data_time = time_min
            else:
                data_time = {"开始时间": time_min, "结束时间": time_max}
            return {
                'key_parameters': {
                    '相对平均衰降率': None,
                    '数据时间': data_time,
                    '数据质量': data_quality,
                    '警告': "太阳阵电流的遥测参数为空，无法进行太阳阵衰降评估"
                },
                'full_data': {'太阳阵衰降评估数据': [], '候选事件证据': []}
            }
        # df_sail_sun = df_part[data_parameters[1][0]] #计算帆板法线与太阳矢量夹角需要的四个参数
        # saiSunAng = sail_sun_angle(df_sail_sun)
        # #print(f'计算角度的部分数值：{saiSunAng[:10]}')
        # solar_electricity = df_part[data_parameters[2][0]]
        # solar_temperature = np.max(df_part[data_parameters[3]], axis=1)
        # bus_voltage = df_part[data_parameters[0][0]]
        # swd_data = {
        #     'solar_electricity': solar_electricity,
        #     'df_part_time': df_part_time,
        #     'saiSunAng': saiSunAng,
        #     'solar_temperature': solar_temperature,
        #     'bus_voltage': bus_voltage
        # }
        logger.info(f"  <solar_array_degradation_assessment> 物理模型输入参数: {swd_data.keys()}")
        normalized_results = solar_array_assessment_physical_model(swd_data, config_params)
        if normalized_results.get("error"):
            raise ValueError(normalized_results["error"])
        #time_list,normalized_electricity_list,solar_array_total_electricity_list, mean_degradation = compute_degragation_factors(df_part_time, saiSunAng, solar_electricity, solar_temperature, bus_voltage, config_params)
        time_list = normalized_results.get('time_list', []) #['time_list']
        normalized_electricity_list = normalized_results.get('normalized_electricity_list',[]) #['normalized_electricity_list']
        solar_array_total_electricity_list = normalized_results.get('solar_array_total_electricity_list',[]) #['solar_array_total_electricity_list']
        mean_degradation = normalized_results.get('mean_degradation')
        data_quality["工况候选数"] = int(normalized_results.get("candidate_count", 0))
        data_quality["有效证据点数"] = int(normalized_results.get("effective_count", 0))
        candidate_details = normalized_results.get("candidate_details", [])
        data_quality["候选拒绝原因计数"] = normalized_results.get(
            "candidate_rejection_counts", {}
        )
        if not isinstance(candidate_details, list) or any(
            not isinstance(detail, dict) for detail in candidate_details
        ):
            raise ValueError("Q12 候选事件证据必须是对象列表")
        if len(candidate_details) != data_quality["工况候选数"]:
            raise ValueError("Q12 候选事件证据数量与工况候选数不一致")
        for detail in candidate_details:
            status = detail.get("筛选结果")
            reasons = detail.get("拒绝原因")
            if status not in {"有效", "拒绝"} or not isinstance(reasons, list):
                raise ValueError("Q12 候选事件筛选状态或拒绝原因结构非法")
            if (status == "拒绝" and not reasons) or (status == "有效" and reasons):
                raise ValueError("Q12 候选事件筛选状态与拒绝原因不一致")
        valid_candidate_count = sum(
            detail.get("筛选结果") == "有效" for detail in candidate_details
        )
        if valid_candidate_count != data_quality["有效证据点数"]:
            raise ValueError("Q12 候选事件有效记录数与有效证据点数不一致")
        if not (
            len(time_list)
            == len(normalized_electricity_list)
            == len(solar_array_total_electricity_list)
            == data_quality["有效证据点数"]
        ):
            raise ValueError("Q12 有效证据数组长度与有效证据点数不一致")
        if data_quality["有效证据点数"] < 2 and mean_degradation is not None:
            raise ValueError("Q12 有效证据点少于 2 时相对指标必须为 null")
        log_data = {'时间':time_list, '归一化太阳阵总电流': [float(x) for x in normalized_electricity_list], '太阳阵总电流':[float(x) for x in solar_array_total_electricity_list],'相对平均衰降率': mean_degradation}
        df_data = [
            {
                '时间': timestamp,
                '太阳阵总电流': current,
                '归一化太阳阵总电流': normalized,
            }
            for timestamp, current, normalized in zip(
                log_data['时间'],
                log_data['太阳阵总电流'],
                log_data['归一化太阳阵总电流'],
            )
        ]
        warning = "温度补偿已禁用；候选事件已按 candidate-evidence-v1 选择；当前相对指标的物理公式尚未获领域批准"
        if data_quality["有效证据点数"] < 2:
            warning += "；有效证据点少于 2，无法计算相对平均衰降率"
        result = {
            "key_parameters": {
                '相对平均衰降率': log_data['相对平均衰降率'],
                '数据时间': data_time,
                '数据质量': data_quality,
                '警告': warning,
            },
            "full_data": {
                '太阳阵衰降评估数据': df_data,
                '候选事件证据': candidate_details,
            }
        }
        json.dumps(result, ensure_ascii=False, allow_nan=False)
        return result
    except Exception as e:
        logger.exception(f"    <solar_array_degradation_assessment>太阳阵衰降评估时出错: {e}", exc_info=True)
        return {
            "key_parameters": {
                '相对平均衰降率': None,
                '错误': f"太阳阵衰降评估时出错: {e}"
            },
            "full_data": {}
        }

def get_status_sequence_regular(log_dir: Union[str, Path], input_time: Dict[str, Any], **kwargs: Dict[str, Any]) -> Dict[str, Any]:
    '''
    Q21
    Args:
        log_dir (Union[str, Path]): 日志文件目录路径
        input_time (Dict[str, Any]): 包含时间范围信息的字典，应包含"target_time"或"start_time"和"end_time"键
        **kwargs (Dict[str, Any]): 其他配置，包含apid_info、module_info、user_query、translation等
        
    Returns:
        Dict[str, Any]: 包含能源安全模式诊断结果的字典
        
    Author: cc
    '''
    try:
        function_map = {
            "Q03": get_system_status,
            "Q07": get_power_status,
            "Q010": get_temperature_status_sequence,
            "Q013": get_system_status,
            "Q016": get_system_status,
            "Q019": get_system_status,
            "Q022": get_system_status,
            "Q025": get_system_status,
            "Q028": get_system_status,
            "Q031": get_system_status,
            "Q034": get_system_status,
            
            "Q11": battery_aging_assessment,
            "Q12": solar_array_degradation_assessment,  
            "Q13": series_ave_sensor_outlier_detection,
            "Q14": check_PCDU_status,  # 占位符，后续添加实际函数
            "Q15": energy_crisis_judge,
            "Q16": power_safety_mode_diagnosis,
            "Q17": transponder_check,

            "Q21": get_status_sequence_regular,
            
            # 扩展更多ID与函数的映射...
        }
        # 定义 ID 与 系统名称的映射关系
        system_mapping = {
            "Q03": "智算机系统",
            "Q07": "能源系统",
            "Q010": "热控系统",
            "Q013": "星载路由系统",
            "Q016": "星间激光系统",
            "Q019": "星间微波系统",
            "Q022": "姿轨控系统",
            "Q025": "测传分系统",
            "Q028": "综合电子系统",
            "Q031": "PCDU系统",
            "Q034": "科学载荷系统"
        }
        combined_dict = defaultdict(dict)
        missions = kwargs.get("mission", [])
        id_str = "_".join([str(m) for m in missions])
        # 初始化时间记录字典
        time_records = {
            "task_execution_times": {},
            "save_json_time": None,
            "total_start_time": datetime.now().isoformat(timespec='milliseconds')
        }
        for id in missions:
            logger.info(f"     ##########<get_status_sequence_regular>进行-{id}-任务##########")
            
    # 使用 try 块包裹单个任务的执行逻辑
            try:
                if id in function_map:
                    # 记录任务开始时间
                    task_start_time = time.time()
                    # 获取函数对象 
                    func = function_map[id]
                    current_kwargs = kwargs.copy()
                    if id in system_mapping:
                        original_query = current_kwargs.get("user_query", "")
                        system_name = system_mapping[id]
                        # 拼接字符串：保持原 query 并加上系统名称
                        current_kwargs["user_query"] = f"{original_query},{system_name}" if original_query else system_name
                    # -------------------------------------------------------

                    # 使用修改后的 current_kwargs 调用函数
                    func_result = func(log_dir, input_time, regular=True, **current_kwargs)
                    # # 带参数调用函数
                    # func_result = func(log_dir, input_time, regular=True, **kwargs)
                     # 记录任务结束时间
                    task_end_time = time.time()
                    task_duration = task_end_time - task_start_time
                    # 存储任务执行时间
                    time_records["task_execution_times"][id] = {
                        "start_time": datetime.fromtimestamp(task_start_time).isoformat(timespec='milliseconds'),
                        "end_time": datetime.fromtimestamp(task_end_time).isoformat(timespec='milliseconds'),
                        "duration_seconds": round(task_duration, 3)
                    }
                    # 验证返回结果类型 
                    if not isinstance(func_result, dict):
                        func_name = func.__name__
                        # 这里抛出的错误会被下面的 except 捕获
                        raise TypeError(f"函数 {func_name} 未返回字典类型，返回了 {type(func_result)}")
                    
                    # 成功获取结果并更新
                    combined_dict[id].update(func_result) 
                else:
                    logger.warning(f"   <get_status_sequence_regular>未注册的ID {id}，跳过该任务")

            except Exception as e:
                # 捕获该任务执行过程中的所有异常（类型错误、计算错误、IO错误等）
                logger.error(f"   [任务失败] ID: {id} 执行时出错: {str(e)}")
                # 记录失败任务的时间信息
                time_records["task_execution_times"][id] = {
                    "status": "failed",
                    "error": str(e),
                    "time": datetime.now().isoformat(timespec='milliseconds')
                }
                # 此处不 return 或 raise，循环会继续处理下一个 id
                continue

        # 2. 写入JSON文件 
        # 生成安全文件名
        if combined_dict == {}:
            logger.info(f"    <get_status_sequence_regular>⚠️  未获取到常态化结果")
            # 记录最终时间并保存
            time_records["total_end_time"] = datetime.now().isoformat(timespec='milliseconds')
            time_records["final_status"] = "no_results"
            
            # 保存时间记录
            SAVE_DIR = Path(kwargs.get("save_path", f"/output/satellite_autonomy"))
            time_record_path = SAVE_DIR / "regular_time_record.json"
            time_records["save_json_time"] = None
            
            save_json(time_record_path,time_records)
            
            return {"运行结果":"未获取到常态化结果"}
        else:
            # 记录保存开始时间
            save_start_time = time.time()
            # combined_dict['start_time'] = datetime.fromisoformat(combined_dict['start_time']).isoformat(timespec='milliseconds')
            # combined_dict['end_time'] = datetime.fromisoformat(combined_dict['end_time']).isoformat(timespec='milliseconds')
            # save_filename = 'regular_mission_' + input_time['start_time'] + '_' + input_time['end_time'] + '.csv'
            if id_str:
                save_filename = f"regular_mission_{id_str}_{input_time['start_time']}_{input_time['end_time']}.json"
            else:
                save_filename = f"regular_mission_{input_time['start_time']}_{input_time['end_time']}.json"
            # save_filename = f"regular_mission_{input_time['start_time']}_{input_time['end_time']}.json"
            # 2. 构建保存路径 
            save_filename = save_filename.replace(":", "-")
            # ROOT_DIR = BASE_DIR.parent.parent.parent  
            SAVE_DIR = Path(kwargs.get("save_path", f"/output/satellite_autonomy"))
            output_path = SAVE_DIR / save_filename
            time_record_path = SAVE_DIR / "regular_time_record.json"
            
            # 3. 保存为CSV 
            # with open(output_path, "w", newline='', encoding="utf-8") as csvfile:
            #     writer = csv.DictWriter(csvfile, fieldnames=combined_dict.keys()) 
            #     writer.writeheader()   # 写入列标题 
            #     writer.writerow(combined_dict)   # 写入数据行 
            # 保存为json
            save_json(output_path,combined_dict)
            # 记录保存结束时间
            save_end_time = time.time()
            save_duration = save_end_time - save_start_time
            # 存储保存JSON的时间
            time_records["save_json_time"] = {
                "start_time": datetime.fromtimestamp(save_start_time).isoformat(timespec='milliseconds'),
                "end_time": datetime.fromtimestamp(save_end_time).isoformat(timespec='milliseconds'),
                "duration_seconds": round(save_duration, 3),
                "file_path": str(output_path)
            }
            
            # 记录总结束时间
            time_records["total_end_time"] = datetime.now().isoformat(timespec='milliseconds')
            
            # 计算总耗时
            if "total_start_time" in time_records:
                total_start = datetime.fromisoformat(time_records["total_start_time"])
                total_end = datetime.fromisoformat(time_records["total_end_time"])
                time_records["total_duration_seconds"] = round((total_end - total_start).total_seconds(), 3)

            # 4. 更新时间记录（保留原功能）
            save_json(time_record_path,time_records)
            
            # 5. 日志记录 
            logger.info(f"     <get_status_sequence_regular>✅ Json保存成功 | 路径: {output_path}")
            # 添加执行时间日志
            logger.info(f"     <get_status_sequence_regular>⏱️ 总执行时间: {time_records.get('total_duration_seconds', 'N/A')}秒")
            for task_id, task_time in time_records["task_execution_times"].items():
                if "duration_seconds" in task_time:
                    logger.info(f"     <get_status_sequence_regular>⏱️ 任务 {task_id} 执行时间: {task_time['duration_seconds']}秒")
            return {"常态化运行结果保存路径": output_path}
    except Exception as e:
        logger.exception(f"    <get_status_sequence_regular>常态化运行结果保存时出错: {e}", exc_info=True)
        return {"错误": f"常态化运行结果保存时出错: {str(e)}"}

def transponder_check(log_dir: Union[str, Path], input_time: Dict[str, Any], regular=False, **kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """
    Q17
    应答机异常检测
    TMC001（A机） 正常工作计数应该不断增加（溢出后清零锯齿波），一旦持续10秒不增加（平），则判断故障（还可以用A机电流电压佐证）
    Args:
        log_dir (Union[str, Path]): 日志文件目录路径
        input_time (Dict[str, Any]): 包含时间范围信息的字典，应包含"target_time"或"start_time"和"end_time"键
        regular (bool): 是否为定期任务调用，默认为False
        **kwargs (Dict[str, Any]): 其他配置，包含apid_info、module_info、user_query、translation等
        
    Returns:
        Dict[str, Any]: 包含应答机状态诊断结果的字典
    Author: cc
    """


    def _diagnose_transponder_status_multi(df, time_threshold_s=10, max_gap_s=3):
        """
        :param time_threshold_s: 判定故障的停滞阈值（秒）
        :param max_gap_s: 判定为“数据断传”的阈值（秒）。如果两帧间隔超过此值，认为数据不连续，不计入停滞。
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
                    event = _generate_event_report(df, zone_start_idx, i-1, stagnant_duration)
                    all_faults.append(event)
                # 无论是否故障，只要断传，重置所有计时
                stagnant_duration = 0
                in_fault_zone = False
                continue # 跳过当前帧的累加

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
        # --- 计算扩展后的索引范围 (前后扩展10点) ---
        ext_start = max(0, start_idx - 10)
        ext_end = min(len(df) - 1, end_idx + 10)
        
        # 提取扩展后的子表
        ext_sub_df = df.iloc[ext_start : ext_end + 1]
        # 提取纯故障区间的子表用于计算均值
        fault_sub_df = df.iloc[start_idx : end_idx + 1]
        clean_counter = ext_sub_df['TMC001'].replace({np.nan: None}).tolist()
        # --- 提取用于绘图的数据 (包含上下文) ---
        plot_data = {
            "timestamps": ext_sub_df['timestamp'].dt.strftime('%H:%M:%S').tolist(),
            "counter_values": clean_counter,
            # "voltage_values": ext_sub_df['TMC020'].tolist(),
            # "current_values": ext_sub_df['TMC021'].tolist(),
            "fault_range": [start_idx - ext_start, end_idx - ext_start] # 标记故障在 plot_data 中的相对位置
        }

        avg_curr = fault_sub_df['TMC021'].mean()
        avg_volt = fault_sub_df['TMC020'].mean()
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
            "绘图数据": plot_data  
        }

    try:

        power_info = kwargs.get('apid_info', None)
        logger.info(f"    <transponder_check>读取的知识库内容: {power_info}")
        log_data = {}
        # time_point = "time_point"
        result = {"历史时间段内最近一次工况期间能源参数信息": log_data, "time_range": ""} #初始化结果列表
        logger.info("    <transponder_check>进行历史时段工况运行期间遥测数据查询")
        # apid = list(power_info.keys())
        # 获取电池评估需要的参数代号
        transponder_check_args = list(kwargs.get('transponder_check', None))
        request_count_code = transponder_check_args[0]
        voltage_code = transponder_check_args[1]
        current_code = transponder_check_args[2]

        focus_parameters = [request_count_code, voltage_code, current_code]
        if not (request_count_code and voltage_code and current_code):
            logger.warning("    <transponder_check>未找到所需的遥测参数名称，请检查配置文件中的遥测参数信息。")
            return result

        df = get_df_data(log_dir, input_time, kwargs, focus_parameters,soft = False)
        if df.empty:
            return {"错误": "缺少遥测参数，无法进行应答机状态诊断。", "数据时间": input_time}
        
        all_faults = _diagnose_transponder_status_multi(df, time_threshold_s=10)

        time_min = df['timestamp'].min()
        time_max = df['timestamp'].max()
        if time_min == time_max:
            data_time = time_min
        else:
            data_time = {"开始时间": time_min, "结束时间": time_max}

        if not all_faults:
                    return {
                        "summary": {"应答机异常次数": 0, "最近一次状态": "正常"},
                        "detail": [],
                        "数据时间": data_time
                    }

        # 3. 提取最近一次故障的上下文数据 (前后扩展10个点)
        latest_event = all_faults[-1]

        last_data_for_plot = latest_event.pop("绘图数据", None)
    # 4. 组装最终报告
        report = {
            "key_parameters": {
                "应答机异常次数": len(all_faults),
                "最长停滞时长s": max([float(f["停滞时长"].split()[0]) for f in all_faults]),
                "最近一次开始时间": latest_event["开始时间"],
                "最近一次结束时间": latest_event["结束时间"],
                "最近一次停滞时长": latest_event["停滞时长"],
                "处置建议": latest_event["处置建议"],
                "数据时间": data_time
            },
            "full_data": all_faults,
            "last_data_for_plot": last_data_for_plot,
        }

        return report
    except Exception as e:
        logger.exception(f"    <transponder_check>获取历史时间段内最近一次工况运行期间的测控应答机状态信息时出错: {e}", exc_info=True)
        return {"错误": f"获取历史时间段内最近一次工况运行期间的测控应答机状态信息时出错: {str(e)}"}

def long_sequence_mission(log_dir: Union[str, Path], 
                          input_time: Dict[str, Any], 
                          **kwargs: Any) -> Dict[str, Any]:
    """处理长时间序列任务，读取指定时间范围内的遥测文件
    Q30
    Args:
        log_dir (Union[str, Path]): 日志文件目录路径
        input_time (Dict[str, Any]): 包含时间范围信息的字典，应包含"target_time"或"start_time"和"end_time"键
        regular (bool): 是否为定期任务调用，默认为False
        **kwargs (Dict[str, Any]): 其他配置，包含apid_info、module_info、user_query、translation等
        
    Returns:
        Dict[str, Any]: 结果的字典
        
    Author: cc
    """
    result = defaultdict(list)  # 使用列表存储多值结果 
    
    try:
        # ======================
        # 1. 目录验证
        # ======================
        log_path = Path(log_dir)
        if not log_path.exists(): 
            raise FileNotFoundError(f"目录不存在: {log_path}")
        if not log_path.is_dir(): 
            raise NotADirectoryError(f"路径不是目录: {log_path}")
        
        # ======================
        # 2. 时间范围处理
        # ======================
        time_fmt = kwargs.get("time_format",  "%Y-%m-%dT%H:%M:%S")
        encoding = kwargs.get("encoding",  "utf-8")
        
        try:
            start_date_str = input_time['start_time'].split('T')[0]  # 提取日期部分
            end_date_str = input_time['end_time'].split('T')[0]
            
            input_start = datetime.strptime(start_date_str,  "%Y-%m-%d")
            input_end = datetime.strptime(end_date_str,  "%Y-%m-%d") + timedelta(days=1)
            
            result["require_time_range"] = [input_start.isoformat(),  input_end.isoformat()] 
        except (KeyError, ValueError) as e:
            raise ValueError(f"时间格式错误: {str(e)}") from e
 
        # ======================
        # 3. 文件匹配处理
        # ======================
        file_pattern = kwargs.get("file_pattern", "regular_mission_*.json")
        missions = kwargs.get("mission", [])
        # 预处理：确保 mission_set 包含 "Q03" 这种格式，并使用 set 提高查找效率
        mission_set = {str(m) if str(m).startswith('Q') else f"Q{m}" for m in missions}
        
        file_contents = {}
        matched_files = []
        time_fmt_ = "%Y-%m-%dT%H-%M-%S"
        mission_data_combined = defaultdict(dict)

        for file in log_path.glob(file_pattern):
            if not file.is_file():
                continue
            # 1. 快速拆分文件名 (stem 去掉 .json)
            name_parts = file.stem.split('_')
            if len(name_parts) < 4:
                continue

            # 2. 任务 ID 筛选逻辑 (交集判断)
            # 提取文件名中所有 Q 开头的段落
            file_q_ids = {p for p in name_parts if p.startswith('Q')}
            
            # 如果 mission_set 不为空，则必须有交集才继续
            if mission_set and not (file_q_ids & mission_set):
                continue

            # 3. 时间提取 (利用倒数两个位置的固定格式)
            # 格式: ..._YYYY-MM-DDTHH-MM-SS_YYYY-MM-DDTHH-MM-SS
            file_end_str = name_parts[-1]
            file_start_str = name_parts[-2]

            # 4. 时间转换与范围重叠检查
            file_start = datetime.strptime(file_start_str, time_fmt_)
            file_end = datetime.strptime(file_end_str, time_fmt_)

            # 逻辑：(文件开始 < 输入结束) 且 (文件结束 > 输入开始) -> 表示有时间重叠
            if (file_start < input_end) and (file_end > input_start):
                try:
                    # 读取文件并解析 JSON
                    content_str = file.read_text(encoding=encoding)
                    full_json = json.loads(content_str)
                    
                    matched_files.append(file.name)

                    # --- 核心修改：按任务 ID 提取，并以时间范围作为子 Key 存储 ---
                    for q_id in file_q_ids:
                        # 只有当这个 Qxx 在本次请求的 mission_set 中，且在该 JSON 中存在时才提取
                        if (not mission_set or q_id in mission_set) and q_id in full_json:
                            # 1. 构造时间范围 key (例如: "2025-08-23T15-37-20_2026-01-23T15-37-20")
                            # 直接复用提取出来的 file_start_str 和 file_end_str
                            time_range_key = f"{file_start_str}_{file_end_str}"
                            
                            # 2. 存储结构：mission_data_combined[Q_ID][时间范围] = 该 ID 的内容
                            # 使用 setdefault 确保外层 dict 存在
                            if q_id not in mission_data_combined:
                                mission_data_combined[q_id] = {}
                                
                            # 注意：这里直接赋值，如果同一个时间段有多个同 ID 文件（极少见），后者会覆盖前者
                            mission_data_combined[q_id][time_range_key] = full_json[q_id]
                    
                    # 记录元数据（保持不变）
                    file_info = {
                        "name": file.name,
                        "size": f"{file.stat().st_size / 1024:.2f} KB",
                        "start": file_start.isoformat(),
                        "end": file_end.isoformat(),
                        "matched_tasks": list(file_q_ids & mission_set) if mission_set else list(file_q_ids)
                    }
                    result["file_metadata"].append(file_info)

                except json.JSONDecodeError:
                    result["warnings"].append(f"JSON 解析失败: {file.name}")
                except Exception as e:
                    result["warnings"].append(f"处理文件内容失败: {file.name} - {str(e)}")

        # ======================
        # 4. 结果整合
        # ======================
        logger.info(f" <long_sequence_mission> 匹配并提取了 {len(matched_files)} 个文件中的任务数据")
        
        result["status"] = "success"
        result["matched_count"] = len(matched_files)
        # 将原来的 file_contents 替换为按任务分类的格式
        result["tasks_data"] = dict(mission_data_combined) 
        # 如果你还是想保留文件名列表
        result["file_list"] = matched_files
    except Exception as e:
        result["status"] = "error"
        result["message"] = f"程序执行中断: {str(e)}"
        logger.error(f"<long_sequence_mission> 发生致命错误: {str(e)}", exc_info=True)

    save_filename = 'long_sequence_mission_' + input_time['start_time'] + '_' + input_time['end_time'] + '.json'
    SAVE_DIR = Path(kwargs.get("save_path", f"/output/satellite_autonomy"))
    output_path = SAVE_DIR / save_filename
    try:
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True,  exist_ok=True)  # 确保目录存在
        
        # 处理 datetime 对象使其可序列化
        def json_serializer(obj):
            """自定义 JSON 序列化器处理特殊类型"""
            if isinstance(obj, datetime):
                return obj.isoformat() 
            if isinstance(obj, Path):
                return str(obj)
            raise TypeError(f"Type {type(obj)} not serializable")
        
        # 写入 JSON 文件 
        with open(output_path, 'w', encoding='utf-8') as f:
            json.dump(result,  f, indent=2, default=json_serializer, ensure_ascii=False)
        
        logger.info(f" <long_sequence_mission> ✅  结果已保存为 JSON 文件: {output_path}")
        logger.info(f" <long_sequence_mission> 📄  文件大小: {output_path.stat().st_size  / 1024:.2f} KB")
        
    except Exception as e:
        logger.exception(f" <long_sequence_mission> 保存 JSON 失败: {str(e)}", exc_info=True)
        return {"长时序任务运行结果保存路径": f"保存 JSON 失败: {str(e)}"}
    logger.info(f"      <long_sequence_mission>:{result}")
    return {"长时序任务运行结果保存路径": output_path}

def dwe_series_ave_sensor_outlier_detection() -> Dict[str, Any]:
    """
    DWE遥测数据异常检测分析
    结合dwe_batterr_aging_test的数据获取方式和series_ave_sensor_outlier_detection的数据处理分析部分
    
    Args:
        log_dir: 日志目录路径
        input_time: 包含start_time和end_time的时间字典
        **kwargs: 其他参数，包括apid_info, outlier_info等
        
    Returns:
        Dict[str, Any]: 异常检测结果
    """
    try:
        logger.info("    <dwe_series_ave_sensor_outlier_detection>进行DWE历史时段遥测数据异常检测分析")
        log_dir = Path("/home/cc/data/RT_data_diwerer/002-sd_csv")
        # 获取异常检测关注的模块信息
        focus_module = {
            "solar_array_current":{
                "solar_array_current_A": "WS008_太阳阵A电流(工程值详情)",
                "solar_array_current_B": "WS009_太阳阵B电流(工程值详情)",
                "solar_array_current_C": "WS010_太阳阵C电流(工程值详情)",
                "solar_array_current_D": "WS011_太阳阵D电流(工程值详情)",
            },
            "solar_array_voltage":{
                "solar_array_voltage_A": "WS001_太阳阵A电压(工程值详情)",
                "solar_array_voltage_B": "WS002_太阳阵B电压(工程值详情)",
                "solar_array_voltage_C": "WS003_太阳阵C电压(工程值详情)",
                "solar_array_voltage_D": "WS004_太阳阵D电压(工程值详情)",
            }
        }

        logger.info(f"    <dwe_series_ave_sensor_outlier_detection>异常检测对象: {focus_module}")

        # DWE数据获取方式 - 遍历目录获取所有CSV文件
        filepath = []
        if log_dir.is_dir():
            for filename in os.listdir(log_dir):
                if filename.endswith(".csv"):
                    full_path = os.path.join(log_dir, filename)
                    filepath.append(full_path)
        else:
            # 如果log_dir不是目录，则直接使用
            filepath = [str(log_dir)]
        
        if not filepath:
            return {"错误": "未找到时间匹配的文件，未能获取到遥测参数信息"}
        
        # 读取CSV文件数据
        df_clean = read_multiple_csv(filepath, verbose=True)
        if df_clean.empty:
            return {"错误": "缺少数据，无法进行异常检测分析"}
        # 数据预处理：时间列处理
        if "星上时(UTC)" in df_clean.columns:
            df_clean["timestamp"] = pd.to_datetime(
                df_clean["星上时(UTC)"],
                format='%Y-%m-%d %H:%M:%S',
                utc=True,
                errors='coerce'
            )
        else:
            logger.info(f"    <dwe_series_ave_sensor_outlier_detection> ⚠️ 警告: 数据中缺少'星上时(UTC)'列")
            return {"遥错误": "缺少数据，无法进行异常检测分析"}
        
        start_time = df_clean["timestamp"].iloc[0]
        end_time = df_clean["timestamp"].iloc[-1]
        
        # 基于focus_module选择需要读取的参数
        focus_parameters = []
        for name in focus_module.values():
            module_values = list(name.values())
            focus_parameters.extend(module_values)
        
        # 选择需要的列
        df = safe_select_columns(df_clean, focus_parameters + ['timestamp'])
        
        # 时间段筛选
        # if start_time and end_time:
        #     start_dt = pd.to_datetime(start_time)
        #     end_dt = pd.to_datetime(end_time)
        #     mask = (df['timestamp'] >= start_dt) & (df['timestamp'] <= end_dt)
        #     df = df.loc[mask]
        
        if df.empty:
            return {"遥测参数均值": "缺少数据，无法进行异常检测分析"}
        
        # 构建快速映射字典
        param_module_map = {}
        for module in focus_module:
            for name, tm_code in focus_module[module].items():
                param_module_map[name] = (module, tm_code)  # 映射关系：新列名 → (模块, 遥测码)
        
        # 构建combined_data
        combined_data = {'timestamp': df_clean['timestamp']}
        
        # 一次性提取所有需要的列
        all_tm_codes = {tm for _, tm in param_module_map.values()}
        valid_columns = [col for col in all_tm_codes if col in df.columns]
        
        # 列名从代号换为参数名
        for tm_code in valid_columns:
            for new_key, (apid_name, code) in param_module_map.items():
                if code == tm_code:
                    column_data = df[tm_code]
                    combined_data[new_key] = column_data
                    break
        
        
        # 向量化单位转换
        conversion_cols = [col for col in combined_data.keys() if col != 'timestamp']
        for col in conversion_cols:
            # 向量化处理所有数值列
            combined_data[col] = combined_data[col].astype(str).str.strip().str.upper() \
                                 .str.replace('A', '', regex=False) \
                                 .str.replace('V', '', regex=False) \
                                 .replace(['', 'NN', 'NAN'], np.nan) \
                                 .astype(float)
        
        # 将字典转换为DataFrame加速计算
        df_combined = pd.DataFrame(combined_data)
        sod = {}
        # 创建结果字典
        average_values = {}
        max_values = {}
        min_values = {}
        
        # 分模块计算统计量，并绘制每一列随timstamp列变化的散点图
        for content in focus_module.items():
            # 筛选当前模块的列
            module_cols = [col for col in list(content[1].keys())
                           if col != 'timestamp']
            
            # 无参数列时的容错处理
            if not module_cols:
                return {"错误": "<get_status_sequence>无有效参数列"}
                
            # 提取模块数据子集
            module_df = df_combined[module_cols]
            # 存储结果
            max_values[content[0]] = module_df.max().round(1).to_dict()
            min_values[content[0]] = module_df.min().round(1).to_dict()
            average_values[content[0]] = module_df.mean().round(1).to_dict()
            
            # 调用plt绘制散点图
            module_name = content[0]
            plot_save_dir = Path(f'/data/llm/Embodied_AI_Sat/data/dwe/{module_name}')
            plot_save_dir.mkdir(parents=True, exist_ok=True)
            
            # 绘制模块中所有参数随时间变化的散点图（一张图中显示所有参数）
            if not module_df.empty:
                timestamp_data = df_combined['timestamp']
                
                # 预先创建所有图形，减少重复调用
                figures = {}
                axes = {}
                
                # 为每个参数单独绘制散点图
                for col in module_cols:
                    if col in module_df.columns:
                        fig, ax = plt.subplots(figsize=(12, 8))
                        figures[col] = fig
                        axes[col] = ax
                        
                        # 绘制散点图，减小点的大小
                        ax.scatter(timestamp_data, module_df[col], s=0.1, alpha=0.7)
                        
                        # # 如果列名包含'current'，则绘制上包络线
                        # if 'current' in col.lower():
                        #     # 使用更高效的上包络线计算方法
                        #     series_data = module_df[col]
                        #     # 使用移动窗口计算上包络线，窗口大小为数据点数量的1%
                        #     window_size = max(1, len(series_data) // 100)
                        #     envelope = series_data.rolling(
                        #         window=window_size, 
                        #         min_periods=1
                        #     ).max()
                        #     ax.plot(timestamp_data, envelope, 'r-', linewidth=1, label=f'{col} 上包络线')
                        #     ax.legend()
                        
                        ax.set_xlabel('Time')
                        ax.set_ylabel('Values')
                        ax.set_title(f'{module_name} - {col} Parameter over Time')
                        plt.setp(ax.xaxis.get_majorticklabels(), rotation=45)
                        fig.tight_layout()
                
                # 保存所有图像
                for col, fig in figures.items():
                    plot_path = plot_save_dir / f'{module_name}_{col}_scatter_plot.png'
                    fig.savefig(plot_path)
                    plt.close(fig)  # 关闭图形以释放内存
        
        # for module_name in average_values:
        #     sod[module_name] = {}
        #     plot_path = Path(f'/data/llm/Embodied_AI_Sat/data/dwe/{module_name}')/f'{module_name}_异常检测结果.png'
        #     sod[module_name]["异常检测结果"] = sensor_outlier_detection(average_values[module_name], plot=True, plot_path=plot_path)['report']
        
        # result = {
        #     "异常检测结果": sod,
        #     "遥测参数均值": average_values,
        #     "start_time": start_time,
        #     "end_time": end_time
        # }
        
        # logger.info(f"    <dwe_series_ave_sensor_outlier_detection>异常检测结果：{str(result)[:100]}...")
        # from utils.text_utils import save_json
        # save_json(f'/data/llm/Embodied_AI_Sat/data/dwe/{module_name}_异常检测结果.json', result)
        # return result
        
    except Exception as e:
        logger.exception(f"    <dwe_series_ave_sensor_outlier_detection>遥测数据异常检测分析时出错: {e}", exc_info=True)
        return {"异常检测结果": f"异常检测分析时出错: {str(e)}"}

def dwe_battery_aging_test():
    ## 电池老化test
    # filepath = "/home/cc/data/RT_data_diwerer/002-sd_csv/history-RT-2024-02-03 12:42:52-2024-03-02 22:25:27.csv"
    # 指定目录路径 
    directory_path = "/home/cc/data/RT_data_diwerer/002-sd_csv"
    
    # 创建存储文件路径的列表
    filepath = []
    
    # 遍历目录获取所有CSV文件 
    for filename in os.listdir(directory_path): 
        if filename.endswith(".csv"):   # 筛选CSV文件 
            # 组合完整文件路径
            full_path = os.path.join(directory_path, filename)
            filepath.append(full_path) 
    df_clean = read_multiple_csv(filepath, verbose=True)
    csv_path = "/home/cc/project/Embodied_AI_Sat/src/satellite_autonomy/scripts/knowledge/volt_capacity_kunlunxing_v0.csv"
    df_clean["星上时(UTC)"] = pd.to_datetime( 
                                df_clean["星上时(UTC)"], 
                                format='%Y-%m-%d %H:%M:%S', 
                                utc=True,
                                errors='coerce')
    start_time = df_clean["星上时(UTC)"].iloc[0]
    end_time = df_clean["星上时(UTC)"].iloc[-1]
    def convert_unit(value):
        try:
            # 处理空值
            if pd.isna(value): 
                return np.nan 
            
            # 转换为字符串并标准化 
            cleaned = str(value).strip().upper()
            
            # 同时移除A和V（不区分大小写）
            cleaned = cleaned.replace('A',  '').replace('V', '')
            
            # 转换为浮点数
            return float(cleaned)
        except (ValueError, TypeError):
            # 记录转换失败的值
            return np.nan 
    df_clean['蓄电池放电'] = df_clean['WS016_负载电流(工程值详情)'].apply(convert_unit)-df_clean['WS015_母线电流(工程值详情)'].apply(convert_unit)
    # 2. 执行转换操作
    # 批量处理所有数据列
    discharge_current_name = '蓄电池放电' # 'WS015_母线电流(工程值详情)'
    total_solar_current_name = 'WS007_太阳阵总电流(工程值详情)'
    battery_voltage_name = 'WS017_蓄电池电压(工程值详情)'
    data_columns = {
        'discurrent_df': discharge_current_name,
        'solarcurrent_df': total_solar_current_name,
        'batteryvol_df': battery_voltage_name 
    }
    result_dfs = {}
    for df_name, col_name in data_columns.items(): 
        # 向量化处理（速度提升关键）
        values = fill_nan_with_neighbor_mean(df_clean[col_name].apply(convert_unit))
        
        # 构建最终DataFrame 
        result_dfs[df_name] = pd.DataFrame({
            'timestamp': df_clean['星上时(UTC)'],
            '参数值': values 
        }, copy=False)  # 禁用复制节省内存
    # 3. 应用转换函数
    batteryvol_df = result_dfs['batteryvol_df']
    discurrent_df = result_dfs["discurrent_df"]
    solarcurrent_df = result_dfs['solarcurrent_df']
    discurrent_threshold = 1
    solarcurrent_threshold = 1
    # 寻找工况时间段区间
    working_intervals = find_battery_working_intervals_with_load(discurrent_df, solarcurrent_df,discurrent_threshold, solarcurrent_threshold) 

    # 准备结果存储 
    id_list = []
    time_range_list = []
    IC_exp_list = []
    IC_theory_list = []
    AH_list = []
    delta_v_list = []  # 明确命名为_list 
    load_status_list = []
    start_v_list = []
    end_v_list = []
    duration_min_list = []
    total_indicators_list = []
    voltage_drops_list = []
    j = 0
    # 分析每个工况时间段 
    for i, interval in enumerate(working_intervals):
        logger.info(f"     <battery_aging_assessment> 正在分析工况 #{i+1}/{len(working_intervals)}")
        
        # 提取当前工况数据 
        interval_data = {
            'discurrent_df': filter_interval_data(discurrent_df, interval),
            'batteryvol_df': filter_interval_data(batteryvol_df, interval)
        }
        
        # 计算关键指标 
        ah, delta_v, theory_ah, start_v, end_v = battery_aging_IC(
            interval_data['discurrent_df'], 
            interval_data['batteryvol_df'],csv_path
        )
        if delta_v <= 0:
            logger.info(f"     <battery_aging_assessment> 工况 #{i+1} 电压差小于等于0，不符合有效工况要求，跳过该工况分析。")
        # 仅记录有效工况，电压差大于0的
        if delta_v > 0:
            # 计算容量增量指标 
            actual_indicator = round(ah / (delta_v + 1e-10), 3)
            theory_indicator = round(theory_ah / (delta_v + 1e-10), 3)
            j = j+1
            # 保存当前工况结果 (使用_list后缀避免冲突)
            id_list.append(j)
            time_range_list.append(f"{interval_data['discurrent_df']['timestamp'].iloc[0]}~{interval_data['discurrent_df']['timestamp'].iloc[-1]}") 
            IC_exp_list.append(actual_indicator) 
            IC_theory_list.append(theory_indicator) 
            AH_list.append(ah) 
            delta_v_list.append(delta_v)   # 使用_list集合 
            load_status_list.append(" 是")
            start_v_list.append(start_v) 
            end_v_list.append(end_v) 
            duration_min_list.append(round( 
                (interval_data['discurrent_df']['timestamp'].iloc[-1] - 
                    interval_data['discurrent_df']['timestamp'].iloc[0]).total_seconds()/60, 
                1 
            ))
            
            total_indicators_list.append(actual_indicator)  
            voltage_drops_list.append(delta_v)  
    analysis_results = {
        "id": id_list,
        "时间范围": time_range_list,
        "容量增量指标_实际": IC_exp_list,
        "容量增量指标_理论": IC_theory_list,
        "放电容量_Ah": AH_list,
        "电压降_V": delta_v_list,
        "载荷状态": load_status_list,
        "起始电压_V": start_v_list,
        "结束电压_V": end_v_list,
        "持续时间_min": duration_min_list
    }
    # 计算总体统计 
    stats = {
        "工况总数": len(working_intervals),
        "平均容量增量": round(np.mean(total_indicators_list),  3) if total_indicators_list else 0,
        "最大压降": round(max(voltage_drops_list), 3) if voltage_drops_list else 0,
        "最小容量增量": round(min(total_indicators_list), 3) if total_indicators_list else 0 
    }
    
    # 无工况时的处理 
    if not working_intervals:
        logger.warning("     ⚠️ 未发现任何有效工况时间段")
        analysis_results =  {
            "警告": "无有效工况数据",
            "载荷状态": "否",
            "时间范围": f"{start_time}~{end_time}"
        }
    aa =  {
        "工况分析结果": analysis_results,
        "总体统计": stats,
        "分析时间": datetime.now().strftime("%Y-%m-%d  %H:%M:%S")
    }   
    
    filename = "battery_aging_assessment.json" 
    full_path = os.path.join(directory_path,  filename)
    
    # 安全保存函数 
    def save_json(data, file_path):
        """安全保存JSON文件，包含错误处理和备份机制"""
        try:
            # 1. 检查目录是否存在 
            if not os.path.exists(os.path.dirname(file_path)): 
                os.makedirs(os.path.dirname(file_path)) 
                print(f"📁 创建目录: {os.path.dirname(file_path)}") 
            
            # 3. 保存新文件 
            with open(file_path, 'w', encoding='utf-8') as f:
                json.dump(data,  f, ensure_ascii=False, indent=4)
            
            # 4. 验证文件完整性 
            file_size = os.path.getsize(file_path) 
            if file_size > 100:  # 确保文件有内容 
                print(f"✅ 文件保存成功: {file_path}")
                print(f"📄 文件大小: {file_size/1024:.2f} KB")
                return True 
            else:
                raise IOError("文件保存异常，大小不足")
        
        except Exception as e:
            print(f"❌ 文件保存失败: {str(e)}")
            return False 
    
    # 执行保存操作 
    save_json(aa, full_path)

def get_current_temperature_status(log_dir: Union[str, Path], input_time: Dict[str, Any], **kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """
    Q08：获取当前时刻热控状态信息
    参数:
        log_dir (Union[str, Path]): 遥测日志文件所在的目录路径
        input_time (Dict[str, Any]): 包含目标时间信息的字典
        **kwargs (Dict[str, Any]): 其他关键字参数
    Returns:
        Dict[str, Any]
        
    """
    try:
        # 先看有没有指定apid，若有则只查指定apid的csv文件，若没有则全部查
        # 再看有没有指定模块，若有则获得指定模块的参数，若没有则全部查
        # 基于时间找到最接近的csv文件，读取后基于参数列表筛选列，再基于时间找到最接近的行
        logger.info("    <get_current_temperature_status>进行当前热控数据查询")
        log_dir = Path(log_dir)  # str变为Path
        #热控apid信息
        apid_info = kwargs.get('apid_info', None)
        if apid_info is None:
            logger.error("    <get_current_temperature_status> 错误: apid_info为None")
            return {"错误": "获取当前时刻热控状态信息时出错: apid_info为None"}
        logger.info(f"    <get_current_temperature_status>读取的热控知识库内容: {apid_info}")
        log_data = {}
        target_time = input_time.get("target_time")
        if target_time is None:
            logger.warning(f"    <get_current_temperature_status>input_time中未找到'target_time'键，尝试从字典中提取第一个值")
            target_time = next(iter(input_time.values())) 
        log_dir = Path(log_dir)
        # query中是否有apid信息
        apid = list(apid_info.keys())
        focus_apid = get_apid_in_query(kwargs.get('user_query', None), apid)
        # 热控模块信息
        module_info = kwargs.get('module_info', None)
        if module_info is None:
            logger.error("    <get_current_temperature_status> 错误: module_info为None")
            return {"错误": "获取当前时刻热控状态信息时出错: module_info为None"}
        logger.info(f"    <get_current_temperature_status>读取的热控模块信息: {module_info}")
        #获取用户需要查询的热控模块名称
        focus_module = get_module_in_query(kwargs.get('user_query', None), module_info, apid_info)
        focus_parameters = []
        for name in focus_module:
            module_values = list(focus_module[name].values())
            focus_parameters.extend(module_values)      

        df = get_df_data(log_dir, input_time, kwargs, focus_parameters)   
        # # 基于apid去找csv文件
        # filepath, time_diff = find_closest_csv(log_dir, focus_apid, target_time=target_time)
        
        # if not filepath:
        #     raise FileNotFoundError(f"<get_current_temperature_status> 未找到接近{target_time}的遥测文件") 
        
        # logger.info(f"    <get_current_temperature_status> ✅ 匹配文件: {filepath}")   
        # logger.info(f"    <get_current_temperature_status> 时间差: {time_diff:.2f}秒 ({time_diff/3600:.2f}小时)")  
        # ===== 预处理：构建快速映射字典 ===== 
        param_module_map = {}
        for apid in apid_info:
            for name, tm_code in apid_info[apid].items():
                param_module_map[tm_code] = name 
        # # 读取CSV文件
        # df_ = read_multiple_csv(filepath, verbose=True)
        if df.empty:
            return {"热控参数均值": "数据缺失，未能获取到当前热控参数信息"}
                 # 映射关系：新列名 → (模块, 遥测码)        
        # 基于focus_parameters对df_进行列筛选
        # df = safe_select_columns(df_, focus_parameters)
        closest_row = find_closes_row_in_df(df, target_time)
        # 添加对closest_row是否为None的检查
        if closest_row is None:
            logger.error("    <get_current_temperature_status> 错误: 未找到接近目标时间的数据行")
            return {"错误": "获取当前时刻热控状态信息时出错: 未找到接近目标时间的数据行"}
        telecode_to_cn = parse_telecode_to_cn(kwargs.get('apid_info', {}))
        mapping_result_df = translation_judge(closest_row.to_frame().T, telecode_to_cn, kwargs.get('translation',{}), kwargs.get('bin_thresholds',{}),kwargs.get('thresholds',{}))
        mapping_result_df = mapping_result_df.rename(columns=param_module_map)
        rs_data = mapping_result_df.to_dict(orient='records')[0]

        # rs_data = {}
        # for key, value in closest_row.items():
        #     if key != 'timestamp' and key != 'time_seconds' and key != 'time_diff':
        #         try:
        #             rs_data[param_module_map[key]] = float(value)
        #         except (TypeError, ValueError):
        #             rs_data[param_module_map[key]] = value  # 保留原值 
        log_data = {"当前时刻热控参数数值": rs_data, "timestamp": closest_row['timestamp']}
        logger.info(f"    <get_current_temperature_status>当前热控数据：{str(log_data)[:100]}...")
        return log_data
    except Exception as e:
        logger.exception(f"    <get_current_temperature_status>获取当前时刻热控状态信息时出错: {e}", exc_info=True)
        return {"错误": f"获取当前时刻热控状态信息时出错: {str(e)}"}

def get_previous_temperature_status(log_dir: Union[str, Path], input_time: Dict[str, Any], **kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """
    Q09：获取历史时间内热控状态信息
    参数:
        log_dir (Union[str, Path]): 遥测日志文件所在的目录路径
        input_time (Dict[str, Any]): 包含目标时间信息的字典
        **kwargs (Dict[str, Any]): 其他关键字参数
    Returns:
        Dict[str, Any]
        
    """
    try:
        logger.info("    <get_previous_temperature_status>进行历史时刻热控数据查询")
        log_dir = Path(log_dir)  # str变为Path
        tele_code_mapping = {}
        for apid, apid_data in kwargs.get("apid_info", {}).items():
            for chinese_name, tele_code in apid_data.items():
                if tele_code in tele_code_mapping:
                    logger.warning(f"    <get_current_system_status>发现重复的tele_code: {tele_code}，原chinese_name: {tele_code_mapping[tele_code]}，新chinese_name: {chinese_name}")
                tele_code_mapping[tele_code] = chinese_name
        #热控apid信息
        apid_info = kwargs.get('apid_info', None)
        if apid_info is None:
            logger.error("    <get_previous_temperature_status> 错误: apid_info为None")
            return {"错误": "获取历史时间内热控状态信息时出错: apid_info为None"}
        logger.info(f"    <get_previous_temperature_status>读取的热控知识库内容: {apid_info}")
        log_data = {}
        
        target_time = input_time.get("target_time")
        if target_time is None:
            logger.warning(f"    <get_previous_temperature_status>input_time中未找到'target_time'键，尝试从字典中提取第一个值")
            target_time = next(iter(input_time.values())) 

        log_dir = Path(log_dir)
        apid = list(apid_info.keys())
        apid = get_apid_in_query(kwargs.get('user_query', None),apid)
        # 热控模块信息
        module_info = kwargs.get('module_info', None)
        if module_info is None:
            logger.error("    <get_previous_temperature_status> 错误: module_info为None")
            return {"错误": "获取历史时间内热控状态信息时出错: module_info为None"}
        logger.info(f"    <get_previous_temperature_status>读取的热控知识库内容: {module_info}")
        #获取用户需要查询的热控模块名称
        focus_module = get_module_in_query(kwargs.get('user_query', None), module_info, apid_info)

        # filepath, time_diff = find_closest_csv(log_dir, focus_apid, target_time=target_time)
        
        # if not filepath:
            # raise FileNotFoundError(f"<get_previous_temperature_status> 未找到接近{target_time}的遥测文件")
        
        # logger.info(f"    <get_previous_temperature_status> ✅ 匹配文件: {filepath}") 
        # logger.info(f"    <get_previous_temperature_status> 时间差: {time_diff:.2f}秒 ({time_diff/3600:.2f}小时)")
        focus_parameters = []
        for name in focus_module:
            module_values = list(focus_module[name].values())
            focus_parameters.extend(module_values) 

        # 读取CSV文件
        df = get_df_data(log_dir, input_time, kwargs, focus_parameters,soft = False)
        
        if df.empty:
            return {"热控参数均值": "数据缺失，未能获取到历史热控参数信息"}

        closest_row = find_closes_row_in_df(df, target_time)
        telecode_to_cn = parse_telecode_to_cn(kwargs.get('apid_info', {}))
        mapping_result_df = translation_judge(closest_row.to_frame().T, telecode_to_cn, kwargs.get('translation',{}), kwargs.get('bin_thresholds',{}),kwargs.get('thresholds',{}))
        mapping_result_df = mapping_result_df.rename(columns=tele_code_mapping)
        rs_data = mapping_result_df.to_dict(orient='records')[0]

        log_data = {"历史时刻热控参数数值": rs_data, "timestamp": closest_row['timestamp']}
        logger.info(f"    <get_previous_temperature_status>历史时刻热控数据：{str(log_data)[:100]}...")
        return log_data
    except Exception as e:
        logger.exception(f"    <get_previous_temperature_status>获取历史时间内热控状态信息时出错: {e}", exc_info=True)
        return {"错误": f"获取历史时间内热控状态信息时出错: {str(e)}"}

def get_temperature_status_sequence(log_dir: Union[str, Path], input_time: Dict[str, Any], regular=False, **kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """
    Q010：获取历史时间段内热控状态信息
    不做数据过滤   需考虑极值
    参数:
        log_dir (Union[str, Path]): 遥测日志文件所在的目录路径
        input_time (Dict[str, Any]): 包含目标时间信息的字典
        **kwargs (Dict[str, Any]): 其他关键字参数
    Returns:
        Dict[str, Any]
        
    """
    try:
        logger.info("    <get_temperature_status_sequence>进行历史时段热控数据查询") 
        start_time = input_time.get("start_time", "")
        end_time = input_time.get("end_time", "")
        log_dir = Path(log_dir)  # str变为Path
        # 热控apid信息
        apid_info = kwargs.get('apid_info', None)
        if apid_info is None:
            logger.error("    <get_temperature_status_sequence> 错误: apid_info为None")
            return {"错误": "获取历史时间段内热控状态信息时出错: apid_info为None"}
        logger.info(f"    <get_temperature_status_sequence>读取的热控知识库内容: {apid_info}")
        log_data = {}
        results = {"历史时间段内热控参数信息": log_data, "time_range": ""} #初始化结果列表
        
        apid = list(apid_info.keys())
        #获取用户需要查询的热控apid名称
        apid = get_apid_in_query(kwargs.get('user_query', None), apid) 
        # 热控模块信息
        module_info = kwargs.get('module_info', None)
        if module_info is None:
            logger.error("    <get_temperature_status_sequence> 错误: module_info为None")
            return {"错误": "获取历史时间段内热控状态信息时出错: module_info为None"}
        logger.info(f"    <get_temperature_status_sequence>读取的热控知识库内容: {module_info}")
        #获取用户需要查询的热控模块名称及参数名
        focus_module = get_module_in_query(kwargs.get('user_query', None), module_info, apid_info)
                # 基于focus_module选择需要读取的参数
        focus_parameters = []
        for name in focus_module:
            module_values = list(focus_module[name].values())
            focus_parameters.extend(module_values) 
        
        # 读取CSV文件
        df = get_df_data(log_dir, input_time, kwargs, focus_parameters,soft = False)
        
        # 初始化数据结构
        combined_data = {'timestamp': []}
        # 提取时间戳和传感器数据
        """
        将df中"timestamp"列给combined_data['time']
        将df中其他列根据power_module_info给combined_data添加对应的参数列表
        """
            # 1. 处理时间列 - 添加健壮性检查 
        if "timestamp" in df.columns: 
            combined_data['timestamp'] = df["timestamp"].tolist()
        else:
            logger.info(f"    <get_temperature_status_sequence> ⚠️ 警告: 数据中缺少'timestamp'列",exc_info=True)
            combined_data['timestamp'] = []

        # ===== 预处理：构建快速映射字典 ===== 
        param_module_map = {}
        for module in focus_module:
            for name, tm_code in focus_module[module].items():
                param_module_map[name] = (module, tm_code)  # 映射关系：新列名 → (模块, 遥测码)
        
        # ===== 向量化构建combined_data ===== 
        if 'timestamp' in df.columns:
            combined_data = {'timestamp': df['timestamp'].tolist()}  # 初始化时间列
        else:
            combined_data = {'timestamp': []}
        
        # 一次性提取所有需要的列（避免循环中的逐列操作）
        all_tm_codes = {tm for _, tm in param_module_map.values()} 
        valid_columns = [col for col in all_tm_codes if col in df.columns] 
        
        # 列名从代号换为参数名
        for tm_code in valid_columns:
            for new_key, (apid, code) in param_module_map.items(): 
                if code == tm_code:
                    combined_data[new_key] = df[tm_code].tolist()
                    break 
    
        # 批量处理所有数值列
        for key in list(combined_data.keys()): 
            if key != 'timestamp':
                combined_data[key] = vectorized_fill_nan(combined_data[key])
        if not combined_data.get('timestamp'):
            return {"错误": "数据缺少有效时间戳，无法进行统计计算", "数据时间": input_time}
        
        # 将字典转换为DataFrame加速计算
        df_combined = pd.DataFrame(combined_data)
        
        # 筛选当前模块的列（使用向量化操作）
        module_cols = [col for col in df_combined.columns  
                    if col != 'timestamp']
        start_time =  combined_data['timestamp'][0]
        end_time =  combined_data['timestamp'][-1]
        time = f"{start_time},{end_time}"
        # 初始化存储字典 
        results = {
            "热控参数均值": {"value": {}, "timestamp": {}},
            "热控参数极大值": {"value": {}, "timestamp": {}},
            "热控参数极小值": {"value": {}, "timestamp": {}},
            "start_time": combined_data['timestamp'][0],
            "end_time": combined_data['timestamp'][-1]
        }
        
        # 循环处理每个参数列 
        for col in module_cols:
            if not np.issubdtype(df_combined[col].dtype, np.number):
                logger.warning(f"列 {col} 为非数值类型（如字符串），跳过统计计算")
                continue
            # 计算平均值
            avg_val = np.round(df_combined[col].mean(),  1)
            results["热控参数均值"]["value"][col] = avg_val 
            results["热控参数均值"]["timestamp"][col] = time
            
            # 处理最大值及对应时间戳
            max_idx = df_combined[col].idxmax()
            max_val = np.round(df_combined[col].loc[max_idx],  1)
            max_ts = df_combined['timestamp'].loc[max_idx]
            
            results["热控参数极大值"]["value"][col] = max_val
            results["热控参数极大值"]["timestamp"][col] = max_ts
            
            # 处理最小值及对应时间戳
            min_idx = df_combined[col].idxmin()
            min_val = np.round(df_combined[col].loc[min_idx],  1)
            min_ts = df_combined['timestamp'].loc[min_idx]
            
            results["热控参数极小值"]["value"][col] = min_val 
            results["热控参数极小值"]["timestamp"][col] = min_ts 

        # ===== 异常统计（按阈值逐点统计）=====
        # 说明：该统计用于满足 Q010 “本时段异常次数/异常时间/异常值”需求。
        # 为避免输出 JSON 过大，统计函数内部默认带截断保护。
        try:
            thresholds = kwargs.get("thresholds", {}) or {}
            results["异常统计"] = compute_threshold_anomaly_stats(
                df_combined,
                thresholds,
                timestamp_col="timestamp",
            )
        except Exception as e:
            logger.exception(f"    <get_temperature_status_sequence>异常统计失败: {e}", exc_info=True)
            results["异常统计"] = {"error": str(e)}
        
        # 日志记录
        logger.info(f"<get_temperature_status_sequence> 统计计算完成！包含{len(module_cols)}个参数")
        logger.info(f"<get_temperature_status_sequence> 历史时段热控数据：{str(results)[:200]}...")
        
        return results
    except Exception as e:
        logger.exception(f"    <get_temperature_status_sequence>获取历史时间段内热控状态信息时出错: {e}", exc_info=True)
        return {"错误": f"获取历史时间段内热控状态信息时出错: {str(e)}"}

def energy_balance_predict(
    log_dir: Union[str, Path], 
    input_time: Dict[str, Any], 
    regular: bool = False, 
    **kwargs
    ) -> Dict[str, Any]:
    """
    Q18 智能体调用的工具包装函数：获取历史遥测并进行能源平衡预测
    """
    # 1. 提取核心配置 (优先从 kwargs 获取，否则使用默认)
    # 建议智能体在调用时传入这些 cfg 字典，或者从全局配置加载
    battery_cfg = kwargs.get('battery_cfg', {
        "capacity_ah": 65.01, 
        "voltage_nominal": 29.2, 
        "safe_soc_threshold": 0.4
    })
    solar_cfg = kwargs.get('solar_cfg', {
        "p_max_static": 768.0, 
        "efficiency_factor": 0.96
    })
    consumption_cfg = kwargs.get('consumption_cfg', {
        "base_load_work": 176.0,
        "load_work": 420.0,
        "laser_work": 231.0,
        "db_laser_work": 286.0,
        "track_ctrl_work": 592.0
    })
    
    # 获取任务计划和轨道信息
    mission_plan = kwargs.get('mission_plan')
    orbit_info = kwargs.get('orbit_info', {"period_min": 92, "eclipse_ratio": 0.38})
    
    if not mission_plan:
        return {"key_parameters": {"错误": "Missing 'mission_plan' in tool arguments."}, "full_data": {}}

    # 2. 获取历史遥测数据
    # 假设 focus_parameters 为估算 SoC 必需的电压/电流项
    focus_params = kwargs.get('energy_balance', ['v_bat'])
    try:
        # 调用您已有的数据读取函数
        df_history = get_df_data(log_dir, input_time, kwargs, focus_params, soft=False)
    except Exception as e:
        return {"key_parameters": {"错误": f"Failed to retrieve telemetry data: {str(e)}"}, "full_data": {}}

    # 3. 实例化精细化模型
    # csv_path 可以通过 kwargs 动态传入
    soc_csv = kwargs.get('soc_csv_path', None)
    model = SatelliteEnergyModel(
        battery_cfg=battery_cfg, 
        solar_cfg=solar_cfg, 
        consumption_cfg=consumption_cfg,
        soc_csv_path=soc_csv
    )

    # 4. 估算当前状态
    # 指定电压列名进行 SoC 估算
    current_soc = model.estimate_current_soc(df_history, voltage_col=focus_params[0])

    # 5. 执行基于轨道时序的预测
    try:
        result = model.predict_energy_balance(
            current_soc=current_soc, 
            mission_plan=mission_plan, 
            orbit_info=orbit_info
        )
        res = model.predict_soc_timeline(current_soc, mission_plan, orbit_info)
        save_path = kwargs.get("save_path", "/output/satellite_autonomy")
        plt.figure(figsize=(10, 5))
        plt.plot(res['times'], [s * 100 for s in res['soc_values']], label='SoC %', color='b')
        plt.axhline(y=battery_cfg['safe_soc_threshold']*100, color='r', linestyle='--', label='Safe Threshold')

        plt.title('Satellite SoC Prediction (Minute-by-Minute)')
        plt.xlabel('Time (minutes)')
        plt.ylabel('SoC (%)')
        plt.grid(True, alpha=0.3)
        plt.legend()
        plt.savefig(f"{save_path}/soc_prediction.png", dpi=300)
    except Exception as e:
        return {"key_parameters": {"错误": f"Energy balance simulation failed: {str(e)}"}, "full_data": {}}

    if 'timestamp' in df_history.columns and not df_history['timestamp'].empty:
        time_min = df_history['timestamp'].min()
        time_max = df_history['timestamp'].max()
        if time_min == time_max:
            data_time_val = time_min
        else:
            data_time_val = {"开始时间": time_min, "结束时间": time_max}
    else:
        data_time_val = input_time

    return {
        "key_parameters": {
            "initial_soc": result.get("initial_soc"),
            "final_soc": result.get("final_soc"),
            "min_soc_during_mission": result.get("min_soc_during_mission"),
            "risk_level": result.get("risk_level"),
            "suggestion": result.get("suggestion"),
            "数据时间": data_time_val
        },
        "full_data": {
            "orbit_details": result.get("orbit_details", []),
            "times": result.get("times", []),
            "soc_values": result.get("soc_values", [])
        }
    }

def energy_balance_analysis(
    log_dir: Union[str, Path], 
    input_time: Dict[str, Any], 
    regular: bool = False, 
    **kwargs
    ) -> Dict[str, Any]:
    '''
    Q19
    '''
    # 1. 配置与参数提取
    focus_params = kwargs.get('energy_balance_analysis_data', kwargs.get('energy_balance', ['TMD017', 'TMD018', 'TMD019']))
    battery_cfg = kwargs.get('battery', {})
    capacity_ah = battery_cfg.get('capacity_ah', 65.01)
    soc_csv_path = kwargs.get('soc_csv_path')
    
    # 滤波窗口大小，默认取 5 个采样点（可根据遥测频率调整）
    window_size = kwargs.get('filter_window', 5)

    df = get_df_data(log_dir, input_time, kwargs, focus_params, soft=False)
    
    if df.empty:
        return {"错误": "缺少遥测参数 TMD017/018/019，无法进行能量平衡分析。", "数据时间": input_time}

    # 1.5 数值类型转换：ClickHouse 可能返回字符串，强制转为数值
    for col in ['TMD017', 'TMD018', 'TMD019']:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors='coerce')

    # 2. 预处理：对蓄电池电压 TMD019 进行滑动平均滤波
    # 使用 center=True 使窗口对齐，fillna 处理边缘缺失值
    df['V_filtered'] = df['TMD019'].rolling(window=window_size, center=True).mean().fillna(df['TMD019'])

    # 3. 计算蓄电池净电流 (I_bat = 母线电流 - 负载电流)
    df['I_bat'] = df['TMD017'] - df['TMD018']
    
    # 4. 指标计算
    max_v = df['V_filtered'].max()
    min_v = df['V_filtered'].min()
    
    # 最大充电电流与倍率
    charging_currents = df['I_bat'][df['I_bat'] > 0]
    max_charge_i = charging_currents.max() if not charging_currents.empty else 0.0
    charge_rate = max_charge_i / capacity_ah if capacity_ah > 0 else 0.0

    # 5. 放电深度 (DoD) 计算
    max_dod = "需SoC表支持"
    if soc_csv_path and Path(soc_csv_path).exists():
        try:
            # 读取并清洗数据
            soc_table = pd.read_csv(soc_csv_path)
            
            # 1. 强力清洗 SoC 列：确保去除可能存在的空格和百分号，并强制转换为 float
            if 'SoC' in soc_table.columns:
                # 统一转为字符串处理，去除空格和 %
                soc_table['SoC_val'] = (
                    soc_table['SoC']
                    .astype(str)
                    .str.replace('%', '', regex=False)
                    .str.strip()
                )
                # 强制转换为浮点数，遇到无法转换的报错（或变为 NaN）
                soc_table['SoC_val'] = pd.to_numeric(soc_table['SoC_val'], errors='coerce') / 100.0
            else:
                raise KeyError("CSV 文件中未找到 'SoC' 列")

            # 确保按电压升序排列（插值函数 np.interp 的要求）
            soc_table = soc_table.sort_values(by='电压/V')

            # 使用滤波后的电压进行线性插值得到 SoC 序列
            current_soc_series = np.interp(
                df['V_filtered'], 
                soc_table['电压/V'], 
                soc_table['SoC_val']
            )
            
            # 计算最大放电深度：DoD = 1 - 最小SoC
            # 治标修复：np.min → np.nanmin，NaN 安全求最小值（若 V_filtered 含 NaN，np.interp 输出 NaN 会导致 DoD=NaN）
            min_soc = np.nanmin(current_soc_series)
            max_dod = 1.0 - min_soc
            
        except Exception as e:
            max_dod = f"计算异常: {str(e)}"

    # 6. 能量平衡状态判定
    # 计算分析时段内的平均净电流
    avg_net_i = df['I_bat'].mean()
    if avg_net_i > 0.1:  # 设置 0.1A 的容差带
        eb_status = "能量盈余 (充大于放)"
    elif avg_net_i < -0.1:
        eb_status = "能量亏欠 (放大于充)"
    else:
        eb_status = "能量平衡"

    # 7. 返回结果
    time_min = df['timestamp'].min()
    time_max = df['timestamp'].max()
    if time_min == time_max:
        data_time = time_min
    else:
        data_time = {"开始时间": time_min, "结束时间": time_max}
    return {
        "key_parameters": {
            "最高电压 (V)": round(max_v, 3),
            "最低电压 (V)": round(min_v, 3),
            "最大充电电流 (A)": round(max_charge_i, 3),
            "最大充电倍率 (C)": round(charge_rate, 4),
            "最大放电深度 (DoD)": round(max_dod, 4) if isinstance(max_dod, float) else max_dod,
            "能量平衡状态": eb_status,
            "平均净电流 (A)": round(avg_net_i, 3),
            "数据时间": data_time
            },
        "full_data": df.to_dict(orient='records')  # 可选：返回完整数据列表
    }
    
def reaction_wheel_degradation_assessment(log_dir: Union[str, Path], input_time: Dict[str, Any], regular=False, **kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """
    Q111
    根据遥测参数对卫星反作用动量轮进行衰降评估。
    
    Args:
        log_dir (Union[str, Path]): 日志文件目录路径
        input_time (Dict[str, Any]): 包含时间范围信息的字典，应包含"target_time"或"start_time"和"end_time"键
        regular (bool): 是否为定期任务调用，默认为False
        **kwargs (Dict[str, Any]): 其他配置，包含apid_info、module_info、user_query、translation等
    
    Returns:
        Dict[str, Any]: 包含动量轮衰降评估结果的字典
        
    Author: zhu
    """
    try:
        logger.info("   <reaction_wheel_degradation_assessment>进入反作用动量轮衰降评估模块")
        log_dir = Path(log_dir)
        
        from utils.reaction_wheel_degradation import main as rw_main
        
        start_time = input_time.get("start_time", '')
        end_time = input_time.get("end_time", '')
        
        config_params = kwargs.get('configuration_parameter', {})
        time_window = config_params.get('time_window', 'D')
        
        # 从配置中获取保存路径
        module_info = kwargs.get('module_info', {})
        save_path = module_info.get('save_path', '/output/satellite_autonomy')
        
        # 创建保存目录
        os.makedirs(save_path, exist_ok=True)
        
        # 调用评估函数，生成图片并保存
        result = rw_main(data_path=str(log_dir), save_path=save_path, time_window=time_window, plot=True)
        
        if result is None:
            logger.warning("  <reaction_wheel_degradation_assessment>动量轮衰降评估结果为空")
            return {'动量轮衰降评估数据': '评估结果为空', '评估结果': {}}
        
        results = result.get('results', {})
        stats = result.get('stats', {})
        medians_df = result.get('medians', None)
        report = result.get('report', '')
        
        # 精简评估数据，只保留关键信息（用于减少LLM输入token）
        simplified_results = {}
        for wheel_name, bins in results.items():
            simplified_results[wheel_name] = {}
            for bin_label, bin_data in bins.items():
                simplified_results[wheel_name][bin_label] = {
                    'trend': bin_data.get('trend', ''),
                    'confidence': bin_data.get('confidence', ''),
                    'slope': bin_data.get('slope', 0),
                    'sample_count': bin_data.get('sample_count', 0)
                }
        
        # 构建输出数据（精简版）
        output_data = {
            '动量轮衰降评估数据': simplified_results,
            '统计信息': {
                '原始数据点数': stats.get('original_count', 0),
                '过滤后数据点数': stats.get('filtered_count', 0),
                '数据保留率': f"{stats.get('retention_rate', 0):.2%}"
            },
            '保存路径': save_path,
            '图片路径': os.path.join(save_path, 'degradation_trend.png'),
            '报告文件路径': os.path.join(save_path, 'degradation_report.txt')
        }
        
        logger.info(f"  <reaction_wheel_degradation_assessment>动量轮衰降评估完成，结果已保存至: {save_path}")
        return output_data
        
    except Exception as e:
        logger.exception(f"    <reaction_wheel_degradation_assessment>动量轮衰降评估时出错: {e}", exc_info=True)
        return {
            '动量轮衰降评估数据': str(e),
            '评估结果': {}
        }


if __name__ == '__main__':

    # input_time = {'start_time': '2025-06-13', 'end_time': '2025-07-24'}
    # log_dir = "/home/cc/project/Embodied_AI_Sat/data/power_zixie/遥测数据_ZW0751_003256_FD_20250425_123018_0_20250911050313.csv"
    # plot_path = "/home/cc/project/Embodied_AI_Sat/outputs/satellite_autonomy"

    # battery_aging_assessment(
    #     log_dir="/home/cc/project/Embodied_AI_Sat/data/power_zixie_santixing/csv_data",
    #     input_time={'start_time': '2025-06-11T09:16:33', 'end_time': '2025-09-11T09:16:33'},
    #     knowledge_path="/home/cc/project/Embodied_AI_Sat/src/satellite_autonomy/scripts/knowledge/santi_power_knowledge.yaml",
    #     user_query= "太阳阵" 
    # )
    ## 异常检测test
    # input_time = {'start_time': '2025-06-13', 'end_time': '2025-12-01'}
    # log_dir = "/home/cc/project/Embodied_AI_Sat/data/power_zixie_santixing/csv_data/realtime"
    # configs = load_data("/home/cc/project/Embodied_AI_Sat/src/satellite_autonomy/scripts/configs/dev-santi/configs_q13_para_sensor_outlier_detection.yaml")
    # kwargs = {
    #     "apid_info": configs.get("apid_info", {}),
    #       "outlier_info":configs.get("outlier_info", {}),
    #        "user_query": configs.get("user_query", "")}
    # series_sample_sensor_outlier_detection(log_dir, input_time, **kwargs)


    start_time = time.time()
    result = dwe_battery_aging_test()
    end_time = time.time()
    
    elapsed_time = end_time - start_time
    print(f"测试耗时: {elapsed_time:.2f} 秒")
    print(f"结果: {result}")


    
    # dwe_batterr_aging_test()
    # dwe_series_ave_sensor_outlier_detection()
    # from utils.text_utils import resolve_config_paths
    # from utils.logger_utils import setup_logging
    # configs = load_data("/data/meizhm/codes/Embodied_AI_Sat/src/satellite_autonomy/scripts/configs/dev-xingyun/configs_q12_solarArray_degradation_assessment.yaml")
    # resolve_config_paths(configs, base_dir=BASE_DIR)
    # setup_logging(verbose_level=1)
    # log_dir = Path(configs.get("yc_path", ""))
    # input_time = {'start_time': '2025-11-05T00:00:00', 'end_time': '2025-11-05T23:59:59'}
    # input_time = {'target_time': datetime.now().replace(microsecond=0).isoformat()}
    # input_time = {'target_time': "2025-10-21T00:00:02"}
    
    
    # kwargs = {
    #     "PCDU_configs": {k:v for k, v in configs.items() 
    #         if k in {"apid_info", "check_PCDU_status", "module_info", "shunt_level_vs_voltage_table1", "shunt_level_vs_voltage_table2", "voltage_setting",
    #                  "warning_threshold", "error_threshold"}}
    # }
    #print(check_PCDU_status(log_dir, input_time, **kwargs))

    configs = load_data("/data/meizhm/codes/Embodied_AI_Sat/src/satellite_autonomy/scripts/configs/dev-cc/configs_q15_power_crisis.yaml")
    resolve_config_paths(configs, base_dir=BASE_DIR)
    setup_logging(verbose_level=1)
    log_dir = Path(configs.get("yc_path", ""))
    input_time = {'start_time': '2025-03-21T00:00:00', 'end_time': '2025-06-25T23:59:59'}
    kwargs = {"energy_crisis_judge_configs": {k: v for k, v in configs.items() if k in {
                                                                                        "energy_crisis_judge_data",
                                                                                        "configuration_parameter"}
                                            },
                                            "apid_info":configs.get("apid_info", {})
                                                                                            
            }
    content_dict = energy_crisis_judge(log_dir, input_time, **kwargs)
    energy_crisis_records = content_dict.get("能源危机记录", {})
    energy_crisis_counts = energy_crisis_records.get("能源危机次数", 0)
    energy_crisis_data = energy_crisis_records.get("能源危机数据", pd.DataFrame())
    #crisis_detail_data = energy_crisis_records.get("能源危机详细数据", [])
    print(f'能源危机出现次数：{energy_crisis_counts}')
    print('能源危机部分数据')
    #print(energy_crisis_data.head())
    #print(len(energy_crisis_data))
    print(energy_crisis_data)
    # print(f'危机详细数据长度为：{len(crisis_detail_data)}, {type(crisis_detail_data)}')
    # print(f'最后一条危机数据的长度为：{len(crisis_detail_data[-1])}')
    # df_show = crisis_detail_data[-1]
    # df_show.to_csv('/data/meizhm/codes/Embodied_AI_Sat/outputs/satellite_autonomy/energy_crisis_data.csv', index=False)
    #print(len(energy_crisis_data[energy_crisis_data['能源危机标识'] != 39321.0]))
    # configs = load_data("/data/meizhm/codes/Embodied_AI_Sat/src/satellite_autonomy/scripts/configs/dev-xingyun/configs_q12_solarArray_degradation_assessment.yaml")
    # resolve_config_paths(configs, base_dir=BASE_DIR)
    # setup_logging(verbose_level=1)
    # log_dir = Path(configs.get("yc_path", ""))
    # input_time = {'start_time': '2025-11-01T00:00:00', 'end_time': '2025-11-18T23:59:59'}
    # kwargs = {"solar_array_degradation_assessment_configs": {k: v for k, v in configs.items() if k in {"apid_info",
    #                                                                                                    "solar_array_degradation_assessment_data",
    #                                                                                                    "solar_array_degradation_assessment_model",
    #                                                                                                    "shunt_level_vs_voltage_table1",
    #                                                                                                    "shunt_level_vs_voltage_table2",
    #                                                                                                    "configuration_parameter"}}}
    # content_dict = solar_array_degradation_assessment(log_dir, input_time, **kwargs)
    
    from text_utils import resolve_config_paths
    from logger_utils import setup_logging
    configs = load_data("/tianhui/Embodied_AI_Sat/src/satellite_autonomy/scripts/configs/dev-santi/configs_q16_power_safety_mode_diagnosis.yaml")
    resolve_config_paths(configs, base_dir=BASE_DIR)
    setup_logging(verbose_level=1)
    log_dir = Path(configs.get("yc_path", ""))
    # input_time = {'start_time': '2025-06-01T00:00:00', 'end_time': '2025-12-25T23:59:59'}
    input_time = {'start_time': '2025-07-31T00:00:00', 'end_time': '2025-07-31T23:59:59'}
    kwargs = {k: v for k, v in configs.items() if k in {"apid_info", "user_query", "module_info",
                                                       "power_safety_codes", "power_judge_codes", "translation", "thresholds"}}
    result = power_safety_mode_diagnosis(log_dir, input_time, **kwargs)
    print(json.dumps(result, indent=2, ensure_ascii=False))
