from pathlib import Path
import warnings 
import pandas as pd
from datetime import datetime
import re
import os
import gc
import logging
import numpy as np
from astropy.time import Time
from astropy.coordinates import get_sun
from astropy import units as u
from typing import Dict, Union, Tuple, List, Any
import numbers
from functools import reduce
from scipy.ndimage  import uniform_filter1d

logger = logging.getLogger(__name__)
def find_closest_csv(log_dir, apid, target_time=None, start_time=None, end_time=None):
    """
    增强版遥测数据文件查找 - 适配新文件名格式 (2025-XX-XX_xxx.csv)
    (log_dir/xxx.csv) 
    该函数用于在指定目录中查找最接近目标时间的遥测数据文件，支持两种查询模式：
    1. 单点查询：查找最接近指定时间点的文件
    2. 时间段查询：查找指定时间范围内的所有文件
    
    参数:
       log_dir (str or Path): 遥测日志文件所在目录路径
       apid (str or list): APID标识符，用于过滤特定类型的遥测数据文件
       target_time (str or datetime, optional): 目标时间点，用于单点查询模式
       start_time (str or datetime, optional): 起始时间，用于时间段查询模式
       end_time (str or datetime, optional): 结束时间，用于时间段查询模式
       
    返回:
       单点查询模式: (file_path, time_diff_hours) 最近文件路径和时间差(小时)
       时间段查询模式: (file_list, 0) 时间段内涉及的文件路径列表 
       
    异常:
       ValueError: 当参数冲突或缺失时抛出
    """
    try:
        # ===== 1. 参数验证 =====
        if target_time is not None and (start_time or end_time):
            raise ValueError("❌ 参数冲突：不能同时使用target_time和start_time/end_time")
        if (start_time and not end_time) or (end_time and not start_time):
            raise ValueError("❌ 参数缺失：start_time和end_time必须同时提供")
        
        # ===== 3. 文件扫描与解析 =====
        matched_files = []  # 模式2结果集 
        best_match = []  # 模式1最佳匹配
        min_diff = float('inf')  # 最小时间差 
        
        logger.info(f"    <find_closest_csv>🔍 扫描目录: {log_dir} (共{len(os.listdir(log_dir))} 个文件)")
        best_match_date = None  # 最佳匹配的日期字符串
        for filename in os.listdir(log_dir): 
            # 3.1 文件格式过滤 
            if not (filename.endswith('.csv')  and '_' in filename):
                continue 
                
            # 3.2 提取日期部分 (格式: 2025-07-01)
            date_match = re.search(r'(\d{4}-\d{2}-\d{2})',  filename)
            if not date_match:
                continue 
            # 3.3 提取 apid（格式: _xxx.csv）
            apid_match = re.search( r'_([^_]+)\.csv$',  filename)
            if not apid_match:
                logger.info(f"      <find_closest_csv>⚠️ 未找到 apid 字段 {filename}")
                continue
            try:
                file_date_str = date_match.group(1) 
                file_date = datetime.strptime(file_date_str,  "%Y-%m-%d")
                apid_match = apid_match.group(1)
            except ValueError as e:
                logger.exception(f"    <find_closest_csv>⚠️ 日期解析错误 {filename}: {e}", exc_info=True)
                continue 
            
            # ===== 4. 模式处理 =====
            # 4.1 模式1: 单点查询 
            if target_time:
                target_time_ = datetime.strptime(target_time.split('T')[0],  "%Y-%m-%d")
                # 计算日期差值 (忽略时间部分)
                date_diff = abs((target_time_ - file_date).days)
                
                # 找到当天文件直接返回
                if date_diff == 0 and apid_match in apid:
                    logger.info(f"    <find_closest_csv>✅ 找到目标日文件: {filename}")
                    matched_files.append(os.path.join(log_dir,  filename))
                    
                    
                # 更新最佳匹配 (优先选择日期差值最小的)
                if date_diff < min_diff and apid_match in apid:
                    min_diff = date_diff 
                    best_match_date = file_date_str

            
            # 4.2 模式2: 时间段查询
            elif start_time and end_time:
                start_time_ = datetime.strptime(start_time.split('T')[0],  "%Y-%m-%d")
                end_time_ = datetime.strptime(end_time.split('T')[0],  "%Y-%m-%d")
                # 判断文件日期是否在查询范围内 
                if start_time_.date()  <= file_date.date()  <= end_time_.date() and apid_match in apid: 
                    matched_files.append(os.path.join(log_dir,  filename))
        
        # ===== 5. 结果处理 ===== 
        # 5.1 模式1结果
        if target_time:
            if matched_files:
                matched_files.sort()
                logger.info(f"    <find_closest_csv>✅ 找到 {len(matched_files)} 个文件")
                return matched_files, 0 
            if best_match_date:
                for filename in os.listdir(log_dir):
                    # 3.1 文件格式过滤 
                    if not (filename.endswith('.csv')  and '_' in filename):
                        continue  
                    apid_match = re.search(r'_([^_]+)\.csv$',  filename).group(1)
                    if best_match_date in filename and apid_match in apid:
                        best_match.append(os.path.join(log_dir,  filename))

                time_diff_hours = min_diff * 24  # 转换为小时差

                logger.info(f"    <find_closest_csv>⚠️ 未找到当日文件，返回最接近文件: {len(best_match)}个")
                logger.info(f"      <find_closest_csv>日期差: {min_diff} 天 ({time_diff_hours:.1f} 小时)")
                return best_match, time_diff_hours 
            else:
                logger.info(f"    <find_closest_csv>⚠️ 未找到日期差值最小且含关注的apid的csv文件")
            logger.info(f"    <find_closest_csv>❌ 未找到任何遥测数据文件")
            return None, float('inf')
        
        # 5.2 模式2结果
        if start_time and end_time:
            if matched_files:
                matched_files.sort()   # 按文件名排序 (自然按日期排序)
                logger.info(f"    <find_closest_csv>✅ 找到 {len(matched_files)} 个时间段内文件")
                return matched_files, 0 
            else:
                logger.info(f"    <find_closest_csv>❌ 未找到时间段内的遥测数据文件")
                return [], 0 
    except Exception as e:
        logger.exception(f"    <find_closest_csv>🔥 查找遥测数据文件时出错: {e}", exc_info=True)
        return [], 0

def read_multiple_csv(filepaths, verbose=True, soft=False):
    """
    读取多个CSV文件到单个DataFrame
    
    参数:
        filepaths: CSV文件路径列表 (支持str或Path对象)
        verbose: 是否显示加载进度信息 (默认True)
        
    返回:
        合并后的DataFrame (文件不存在时返回空DataFrame)
    """
    try:
        # 函数开始标识 
        if verbose:
            logger.info(f"---📁  <read_multiple_csv> 开始处理 {len(filepaths)} 个文件路径---")
        
        # 参数类型检查
        if not isinstance(filepaths, list):
            if isinstance(filepaths, str):
                if verbose: 
                    logger.info(f"    <read_multiple_csv>输入为字符串，已转换为列表: ['{filepaths}']")
                filepaths = [filepaths]
            else:
                logger.error("    <read_multiple_csv>❌  参数类型错误: filepaths必须是字符串或字符串列表")
                raise TypeError("filepaths必须是字符串或字符串列表")
        
        # 空列表检查 
        if not filepaths:
            if verbose: 
                logger.info("    <read_multiple_csv>📭 文件路径列表为空")
            return pd.DataFrame()
        
        # 文件验证阶段 
        valid_files = []
        if verbose:
            logger.info(f"    <read_multiple_csv>🔍  开始验证 {len(filepaths)} 个文件")
        
        for i, fp in enumerate(filepaths, 1):
            path = Path(fp) if isinstance(fp, str) else fp 
            
            if not path.exists():  
                if verbose:
                    logger.info(f"    <read_multiple_csv>⚠️ [{i}/{len(filepaths)}] 文件不存在: {str(path)}")
                continue 
                
            if path.suffix.lower()  != '.csv':
                if verbose:
                    logger.info(f"    <read_multiple_csv>⛔ 非CSV文件跳过: {str(path)}")
                continue 
                
            valid_files.append(path) 
        
        # 有效文件检查 
        if not valid_files:
            if verbose:
                logger.info(f"    <read_multiple_csv>❌ 无有效CSV文件可读取")
            return pd.DataFrame()
        
        # 文件读取阶段 
        dfs = []
        if verbose:
            logger.info(f"    <read_multiple_csv>📥  开始读取 {len(valid_files)} 个有效CSV文件")
        
        for i, csv_file in enumerate(valid_files, 1):
            try:
                with warnings.catch_warnings():  
                    warnings.simplefilter("ignore",  category=pd.errors.DtypeWarning)  
                    df_part = pd.read_csv(  
                        csv_file,
                        encoding='utf-8',
                        engine='c',
                        memory_map=True,
                        skipinitialspace=True,
                        on_bad_lines='skip'
                    )
                dfs.append(df_part)  
                if verbose:
                    logger.info(f"    <read_multiple_csv>✅ 已加载 ({i}/{len(valid_files)}): {csv_file.name} [行数: {len(df_part):,}]")
            except Exception as e:
                if verbose:
                    logger.exception(f"    <read_multiple_csv>🔥 读取失败 {csv_file.name}:  {str(e)}",exc_info= True)
        
        # 文件合并阶段 
        if not dfs:
            if verbose:
                logger.info(f"    <read_multiple_csv>📭 所有文件读取失败，返回空DataFrame")
            return pd.DataFrame()
        try:
            if verbose:
                total_rows = sum(len(df) for df in dfs)
                logger.info(f"    <read_multiple_csv>🧩 开始合并 {len(dfs)} 个子表 (总行数: {total_rows:,})")
            
            # 1. 一次性合并
            final_df = pd.concat(dfs, axis=0, ignore_index=True)
            # 2. 彻底释放原列表，触发垃圾回收
            del dfs
            gc.collect()
            
            # 2. 内存整理：解决 Fragmented 警告
            final_df = final_df.copy() 

            if 'timestamp' in final_df.columns:
                original_rows = len(final_df)
                if soft:
                    try:
                        
                        # 2. 预处理：统一空值与时间格式
                        final_df = final_df.replace({None: np.nan})
                        final_df['timestamp'] = ensure_datetime(final_df['timestamp'])
                        
                        # 3. 排序 (让不同文件的信号按时间交织)
                        final_df = final_df.sort_values('timestamp')

                        # 5. 处理同一时刻的重复点
                        # 如果 CSV A 和 B 恰好有完全相同的时间戳，合并它们的数据
                        final_df = final_df.groupby('timestamp', as_index=False).first()

                        # 6. 执行填充：用最近一个有效值填补空隙
                        # ffill() 处理“信号产生后”的空缺，bfill() 处理“信号产生前”的起始空缺
                        final_df = final_df.ffill().bfill()
                        logger.info(f"    <read_multiple_csv>强制对齐时间轴，进行软填充。")

                    except Exception as e:
                        logger.exception(f"合并失败: {e}")
                        return pd.DataFrame()
                else:
                    final_df = final_df.sort_values('timestamp').reset_index(drop=True)
                    # 先进行宽表合并，去重
                    final_df = final_df.groupby('timestamp', as_index=False).first()
                    final_df['timestamp'] = ensure_datetime(final_df['timestamp'])
                    
                    
                    # # 4. 核心逻辑：排序 + 去重
                    # # 注意：如果文件 002 是对 001 的补充，我们希望 002 的值覆盖 001，
                    # # 则先按 timestamp 升序，然后 keep='last'。
                    # # 如果是宽表合并（A有, B没有），建议先排序，这样 drop_duplicates 效率最高。
                    # final_df = final_df.sort_values('timestamp', ascending=True)
                    
                    # # 如果不同文件提供的列完全不同（宽表），且你必须合并不同列的值，
                    # # 仍然建议使用 groupby，但为了避免碎片化，我们先进行 copy()。
                    # # 考虑到你之前提到的 A,B,C 和 B,C,D 情况，使用 first/last 是必须的：
                    # final_df = final_df.groupby('timestamp', as_index=False).first()
                    logger.info(f"    <read_multiple_csv>保留原始数据的稀疏性，未强制对齐时间轴。")
                if verbose:
                    # 注意：这里的 :, 后面绝对不能有空格
                    logger.info(f"    <read_multiple_csv>🔄 宽表参数合并完成: "
                                f"原始 {original_rows:,} -> 合并后 {len(final_df):,}")
                # 如果以后想做相关性分析（对比两个不同频率的参数），你可以随时对这两个参数的子集进行 merge_asof（异步对齐）
            return final_df

        except Exception as e:
            if verbose:
                logger.exception(f"    <read_multiple_csv>🔥 合并过程崩溃: {str(e)}")
            return pd.DataFrame()
    except Exception as e:
        logger.exception(f"    <read_multiple_csv>🔥 处理失败: {str(e)}", exc_info=True)
        return pd.DataFrame()

def safe_select_columns(df, focus_parameters):
    """安全选择指定的列，跳过不存在的列"""
    if df.empty: 
        return pd.DataFrame()
    
    # 筛选出df中实际存在的列 
    existing_columns = [col for col in focus_parameters + ['timestamp'] 
                       if col in df.columns] 
    logger.info(f"    <safe_select_columns> df中实际存在的列为{existing_columns}")
    # 如果存在有效列则返回，否则返回空DataFrame
    return df[existing_columns] if existing_columns else pd.DataFrame()    

def find_closes_row_in_df(csv_data: pd.DataFrame, target_time: str) -> pd.Series:
    """
    在卫星遥测数据中查找最接近目标时间的数据行
    
    参数:
        csv_data: 包含遥测数据的DataFrame 
        target_time: 目标时间字符串 (格式: 'YYYY-MM-DDTHH:MM:SS')
    
    返回:
        最接近目标时间的整行数据 (Series对象)
    """
    try:
        # 将目标时间转换为datetime对象
        target_dt = pd.to_datetime(target_time) 
        
        # 确保时间列是datetime类型 
        if not pd.api.types.is_datetime64_any_dtype(csv_data['timestamp']):
            csv_data['timestamp'] = pd.to_datetime(csv_data['timestamp'])
        
        # 计算每行时间与目标时间的绝对差值（秒）
        time_diff = (csv_data['timestamp'] - target_dt).abs().dt.total_seconds() 
        
        # 找到最小差值对应的索引 
        closest_idx = time_diff.idxmin() 
        
        # 获取最接近的数据行
        closest_row = csv_data.loc[closest_idx] 
        
        # 计算实际时间差 
        actual_diff = time_diff[closest_idx]
        
        # 打印调试信息
        logger.info(f"    <find_closes_row_in_df>🔍 目标时间: {target_dt}") 
        logger.info(f"    <find_closes_row_in_df>📅 最接近时间: {closest_row['timestamp']}")
        logger.info(f"    <find_closes_row_in_df>⏱️ 时间差: {actual_diff:.3f} 秒 ({actual_diff/86400:.2f} 天)")
        
        return closest_row
    except Exception as e:
        logger.exception(f"    <find_closes_row_in_df>🔥 处理失败: {str(e)}", exc_info=True)
        return pd.Series()

def trimmed_mean(window, window_length=6):
    """
    coder:mzm
    对指定窗口长度的数据去除最大最小值后取平均
    
    该函数对输入数据窗口进行处理，去除最大值和最小值后计算剩余值的平均值。
    如果数据不足指定窗口长度，则返回窗口的最后一个值。
    
    参数:
        window (array-like): 数据窗口
        window_length (int): 窗口长度，默认为6
        
    返回:
        float: 处理后的均值或最后一个值
    参数：
        window: 数据窗口（列表或数组）
        window_length: 窗口长度，默认6
    返回:
        处理后的平均值
    """
    if len(window) < window_length:
        return window[-1]  # 返回窗口的最后一个值（当前值）
    
    # 去除最大值和最小值，取中间4个值的平均
    sorted_vals = np.sort(window)
    trimmed = sorted_vals[1:-1]  # 去掉第一个(最小)和最后一个(最大)
    return np.mean(trimmed)

def find_closest_index(arr, target):
    """
    coder:mzm
    在有序数组中找到与目标值最接近的元素的索引
    参数：
        arr: 有序数组（Pandas Series）
        target: 目标值
    返回：
        最接近目标值的元素索引
    
    参数:
        arr (array-like): 有序数组
        target (float): 目标值
        
    返回:
        int: 最接近目标值的元素索引
    """
    # if not arr:
    #     return -1
    try:
        left, right = 0, len(arr) - 1
        
        # 如果目标值小于等于第一个元素
        if target <= arr.iloc[0]:
            return 0
        # 如果目标值大于等于最后一个元素
        if target >= arr.iloc[-1]:
            return len(arr) - 1
        
        while left <= right:
            mid = (left + right) // 2
            
            # 如果找到精确匹配
            if arr.iloc[mid] == target:
                return mid
            
            # 如果目标值在左半部分
            elif arr.iloc[mid] > target:
                # 检查前一个元素是否更接近
                # if mid > 0 and arr[mid - 1] <= target:
                #     return mid - 1 if abs(arr[mid - 1] - target) < abs(arr[mid] - target) else mid
                right = mid - 1
            
            # 如果目标值在右半部分
            else:
                # 检查后一个元素是否更接近
                # if mid < len(arr) - 1 and arr[mid + 1] >= target:
                #     return mid if abs(arr[mid] - target) < abs(arr[mid + 1] - target) else mid + 1
                left = mid + 1
        
        return left if abs(arr.iloc[left]-target) < abs(arr.iloc[right]-target) else right
    except Exception as e:
        logger.exception(f"    <find_closest_index>🔥 处理失败: {str(e)}", exc_info=True)
        return -1

def get_target_index_shunt_state(shunt_state_judge, shunt_state_threshold, df_part_time, delta_time_minutes):
    """
    查找最接近进入地影期75分钟之后时间点的行索引
    
    该函数用于在分流状态数据中识别进入地影期的时间点，并查找指定时间后（默认75分钟）
    最接近的数据行索引。
    
    参数:
        shunt_state_judge (Series): 分流状态数据序列
        shunt_state_threshold： 分流状态阈值
        df_part_time (Series): 时间戳序列
        delta_time_minutes (int): 时间偏移量（分钟），默认为75分钟
        
    返回:
        list: 目标索引列表
    参数：
        shunt_state_judge: 分流状态数据（Pandas Series）
        shunt_state_threshold：分流状态阈值（float）
        df_part_time: 对应的时间数据（Pandas Series）
        delta_time_minutes: 进入地影期后时间间隔，默认75分钟
    返回：
        目标索引列表
     Author:meizhm
    """
    try:
        logger.info(f"    <get_target_index_shunt_state>🔍 搜索最接近进入地影期{delta_time_minutes}分钟之后时间点的行索引") 
        assert len(shunt_state_judge) == len(df_part_time)
        previous_value = 10 + shunt_state_threshold
        search_length = (delta_time_minutes + 1) * 60
        total_length = len(shunt_state_judge)
        target_index = []
        for idx, value in shunt_state_judge.items():
            if (previous_value >=shunt_state_threshold ) and (value < shunt_state_threshold):
                temp_time = df_part_time.loc[idx] + pd.Timedelta(minutes=delta_time_minutes)
                if idx + search_length > total_length:
                    target_index.append(find_closest_index(df_part_time[idx:], temp_time) + idx)
                else:
                    target_index.append(find_closest_index(df_part_time[idx:int(idx+search_length)], temp_time) + idx)
            previous_value = value
        #print(f"目标索引长度：{len(target_index)}")
        logger.info(f"    <get_target_index_shunt_state>🔍 搜索最接近进入地影期{delta_time_minutes}分钟之后时间点的索引长度：{len(target_index)}")
        return target_index
    except Exception as e:
        logger.exception(f"    <get_target_index_shunt_state>🔥 处理失败: {str(e)}", exc_info=True)
        return []

def get_target_index(solar_electricity, df_part_time, delta_time_minutes=75):
    """
    coder:mzm
    查找最接近进入地影期75分钟之后时间点的行索引
    
    该函数用于在太阳阵电流数据中识别进入地影期的时间点，并查找指定时间后（默认75分钟）
    最接近的数据行索引。
    
    参数:
        solar_electricity (Series): 太阳阵电流数据序列
        df_part_time (Series): 时间戳序列
        delta_time_minutes (int): 时间偏移量（分钟），默认为75分钟
        
    返回:
        list: 目标索引列表
    参数：
        solar_electricity: 太阳阵电流数据（Pandas Series）
        df_part_time: 对应的时间数据（Pandas Series）
        delta_time_minutes: 进入地影期后时间间隔，默认75分钟
    返回：
        目标索引列表
    """
    try:
        logger.info(f"    <get_target_index>🔍 搜索最接近进入地影期{delta_time_minutes}分钟之后时间点的行索引") 
        assert len(solar_electricity) == len(df_part_time)
        previous_value = 10
        search_length = (delta_time_minutes + 1) * 60
        total_length = len(solar_electricity)
        target_index = []
        for idx, value in solar_electricity.items():
            if (previous_value !=0 ) and (value == 0):
                temp_time = df_part_time.loc[idx] + pd.Timedelta(minutes=delta_time_minutes)
                if idx + search_length > total_length:
                    target_index.append(find_closest_index(df_part_time[idx:], temp_time) + idx)
                else:
                    target_index.append(find_closest_index(df_part_time[idx:int(idx+search_length)], temp_time) + idx)
            previous_value = value
        #print(f"目标索引长度：{len(target_index)}")
        logger.info(f"    <get_target_index>🔍 搜索最接近进入地影期{delta_time_minutes}分钟之后时间点的索引长度：{len(target_index)}")
        return target_index
    except Exception as e:
        logger.exception(f"    <get_target_index>🔥 处理失败: {str(e)}", exc_info=True)
        return []

def calculate_sun_distance_astropy(time_str):
    """
    coder:mzm
    使用Astropy计算日地距离（AU）
    
    该函数使用Astropy库计算指定时间点的日地距离，单位为天文单位(AU)。
    
    参数:
    time_str: 时间字符串，格式如 '2024-03-20T12:00:00'
    
    返回:
    日地距离（天文单位AU）
    """
    try:
        # 创建时间对象
        t = Time(time_str, format='isot', scale='utc')
        
        # 获取太阳在地心坐标系中的位置
        sun = get_sun(t)
        #print(f"type:{type(sun.cartesian.xyz)},value:{sun.cartesian.xyz}")
        
        # 计算距离（转换为AU）
        distance_au = sun.distance.to(u.AU).value
        return distance_au
    except Exception as e:
        logger.exception(f"    <calculate_sun_distance_astropy>🔥 计算日地距离失败: {str(e)}", exc_info=True)
        return 1.0 * u.AU

def judge_parameters_by_threshold(values: Dict[str, float], thresholds: Dict[str, Union[List, Tuple, Dict[str, float]]], log_results: bool = True) -> Dict[str, str]:
    """
    根据阈值判断参数状态，支持嵌套结构和极值时间戳返回
    
    增强功能：
    - 自动识别能源参数极值类型（极大值/极小值）
    - 极值异常时返回对应时间戳
    - 支持多种时间戳格式（字符串、Timestamp对象、嵌套字典）
    - 保留原始数据结构层级关系
    - 增强错误处理和日志跟踪
    
    参数:
        values : 包含参数值的嵌套字典，支持多层结构
        thresholds : 阈值字典，支持列表/元组(min,max)或字典{'min':x, 'max':y}格式
        log_results : 是否记录处理日志（默认True）
        
    返回:
        状态字典：仅包含异常参数和无数据参数的状态信息
        * 极值类异常格式: "异常，值为{value}，时间戳: {timestamp}"
        
    Author: Huangyk (Enhanced)
    """
# --- 新增：入口检查 ---
    # 如果输入的 values 不是字典（例如是 set, list 或 None），直接返回原值
    if not isinstance(values, dict):
        if log_results:
            logger.warning(f"<judge_parameters_by_threshold> 输入的 values 类型为 {type(values)}，非字典格式，直接返回原值")
        return values
    # ----------------------
    results = {}
    try:
        for key, data in values.items(): 
            # 跳过时间相关元数据
            if "time" in key.lower()  or key in ["start_time", "end_time"]:
                results[key] = data
                continue
                
            # 处理极值类别（极大值/极小值）
            if key in ['能源参数均值',"能源参数极大值", "能源参数极小值", "热控参数均值", "热控参数极大值", "热控参数极小值"] and isinstance(data, dict):
                results[key] = _process_extreme_values(data, thresholds, key)
                continue
                
            # 递归处理嵌套字典
            if isinstance(data, dict):
                results[key] = judge_parameters_by_threshold(data, thresholds, log_results=False)
                continue
                
            # 基础类型参数处理
            if "time" in key or key == "timestamp" or "检测结果" in key:
                results[key] = data
            elif isinstance(data, str) and "未找到" in data:
                results[key] = data
            elif data is None or (isinstance(data, (float, int, np.number)) and np.isnan(data)): 
                results[key] = "该时刻无数据"
            elif key in thresholds:
                thresh = thresholds[key]
                min_val = thresh[0] if isinstance(thresh, (list, tuple)) else thresh.get('min',  -np.inf) 
                max_val = thresh[1] if isinstance(thresh, (list, tuple)) else thresh.get('max',  np.inf) 
                
                if data > max_val:
                    results[key] = f"异常偏大，值为{data}"
                if data < min_val:
                    results[key] = f"异常偏小，值为{data}"
            else:
                results[key] = f"{data}"
            # 无阈值定义的参数默认不记录 
            # if results[key]=={}:
            #     results[key]="所有参数正常"

        if log_results:
            logger.info(f"<judge_parameters_by_threshold>✅  参数状态判断完成")
            
        
        return results
 
    except Exception as e:
        if log_results:
            logger.exception(f"<judge_parameters_by_threshold>🔥  处理失败: {str(e)}", exc_info=True)
        return values
 
def _process_extreme_values(
    extreme_data: Dict[str, Any],
    thresholds: Dict[str, Union[List, Tuple, Dict[str, float]]],
    category: str
) -> Dict[str, str]:
    """
    处理极值类型数据的阈值判断和时间戳提取 
    
    参数:
        extreme_data: 极值数据字典，包含'value'和'timestamp'
        thresholds: 阈值字典 
        category: 极值类别（"能源参数极大值"或"能源参数极小值"）
        
    返回:
        异常参数及其状态信息的字典
    """
    extreme_results = {}
    try:
        # 1. 提取参数值和对应的时间戳
        param_values = extreme_data.get('value',  {})
        timestamps = extreme_data.get('timestamp',  {})
        
        # 2. 遍历每个参数进行阈值检查
        for param, value in param_values.items(): 
            # 跳过时间戳字段
            if "time" in param or "timestamp" in param:
                continue 
                
            # 3. 处理无数据情况
            if value is None:
                extreme_results[param] = "该时刻无数据"
                continue
                
            # 4. 处理NaN值（支持多种数值类型）
            if isinstance(value, numbers.Real) and np.isnan(value): 
                extreme_results[param] = "该时刻无数据"
                continue
                
            # 5. 阈值检查核心逻辑
            if param in thresholds:
                thresh = thresholds[param]
                
                # 解析阈值格式（支持列表/元组/字典）
                if isinstance(thresh, (list, tuple)):
                    min_val, max_val = thresh 
                elif isinstance(thresh, dict):
                    min_val = thresh.get('min',  -np.inf) 
                    max_val = thresh.get('max',  np.inf) 
                else:
                    logger.warning(f" 无效阈值格式: {param} - {type(thresh)}")
                    continue 
                
                # 6. 判断是否超出阈值范围 
                if not (min_val <= value <= max_val):
                    # 7. 提取时间戳信息 
                    timestamp = _extract_timestamp(timestamps, param)
                    extreme_results[param] = f"异常，值为{value}，时间戳: {timestamp}"
        
        return extreme_results 
        
    except Exception as e:
        logger.error(f" 处理极值数据失败: {str(e)}")
        return {"处理错误": str(e)}
 
def _extract_timestamp(timestamps: Any, param: str) -> str:
    """
    智能化提取时间戳信息 
    
    支持格式:
    1. 字典格式: {参数名: 时间戳}
    2. 字符串格式: 直接返回 
    3. Timestamp对象: 转换为字符串
    4. 逗号分隔值: 返回第一个时间戳
    """
    try:
        # 1. 字典格式的时间戳
        if isinstance(timestamps, dict):
            ts_val = timestamps.get(param) 
            if ts_val is not None:
                return str(ts_val)
        
        # 2. 直接返回字符串格式 
        if isinstance(timestamps, str):
            return timestamps.split(',')[0]  if ',' in timestamps else timestamps
        
        # 3. 处理Timestamp对象
        if hasattr(timestamps, 'strftime'):
            return timestamps.strftime('%Y-%m-%d  %H:%M:%S.%f')
        
        # 4. 其他格式尝试转换 
        return str(timestamps) if timestamps is not None else "时间戳缺失"
    
    except Exception:
        return "时间戳提取失败"
    
def get_apid_in_query(user_query:str, apid_list:list) -> List:
    """
    获取用户提问中的能源模块信息
    
    该函数分析用户查询语句，提取其中涉及的能源模块信息。
    
    参数:
        user_query (str): 用户原始提问
        apid_list (list): 能源模块APID列表
        
    返回:
        list: 包含用户查询中涉及的能源模块信息的列表
        
    Author: cc
    """
    focus_apid = []
    for apid_name in apid_list:
        if apid_name in user_query:
            focus_apid.append(apid_name)
    # 如果用户提问中没有找到任何能源模块信息，则使用默认的能源模块名称列表
    if not focus_apid:
        logger.warning(f"    <get_apid_in_query>未在用户提问中找到apid模块信息，使用默认apid模块名称列表: ...{str(apid_list)[-200:]}")
        focus_apid = apid_list
    return focus_apid
    #power_module_name_list = ['太阳阵', '母线', '负载', '蓄电池']
    # if "能源" in user_query:
    #     return apid_list
    # else:
    #     for apid_name in apid_list:
    #         if apid_name in user_query:
    #             focus_apid.append(apid_name)
    #     # 如果用户提问中没有找到任何能源模块信息，则使用默认的能源模块名称列表
    #     if not focus_apid:
    #         logger.warning(f"    <get_apid_in_query>未在用户提问中找到能源模块信息，使用默认能源模块名称列表: {apid_list}")
    #         focus_apid = apid_list
    #     return focus_apid

def get_module_in_query(user_query:str, module_dict:dict, apid_info) -> List:
    """
    获取用户提问中的能源模块信息
    
    该函数分析用户查询语句，提取其中涉及的能源模块信息。
    
    参数:
        user_query (str): 用户原始提问
        module_dict (dict): 能源模块字典
        module_info: 模块信息
        
    返回:
        list: 包含用户查询中涉及的能源模块信息的列表
        
    Author: cc
    """
    focus_module = {}
    for module_name in module_dict:
        if module_name in user_query:
            focus_module[module_name] = module_dict[module_name]
            logger.info(f"    <get_module_in_query>在用户提问中找到模块信息: {module_name}")
    # 如果用户提问中没有找到任何能源模块信息，则使用默认的能源模块名称列表
    if not focus_module:
        logger.warning(f"    <get_module_in_query>未在用户提问中找到模块信息，使用默认模块名称列表: ...{str(apid_info)[-200:]}")
        focus_module = apid_info
    return focus_module
    # # 01-03的yaml  只存智算机相关    05-07 只存能源相关
    # if "能源" in user_query:
    #     return apid_info
    # elif "系统" in user_query:
    #     return apid_info
    # else:
    #     for module_name in module_dict:
    #         if module_name in user_query:
    #             focus_module[module_name] = module_dict[module_name]
    #     # 如果用户提问中没有找到任何能源模块信息，则使用默认的能源模块名称列表
    #     if not focus_module:
    #         logger.warning(f"    <get_module_in_query>未在用户提问中找到模块信息，使用默认模块名称列表: {apid_info}")
    #         focus_module = apid_info
    #     return focus_module

def find_apids_for_parameters(apid_info, focus_parameters):
    """
    根据关注的参数列表，在apid_info中查找其所属的APID。
    
    参数:
    - apid_info: 包含APID和参数映射的嵌套字典
    - focus_parameters: 需要查找的参数ID列表 (如 ['TMC001', 'TMC020'])
    
    返回:
    - 一个字典，键为参数ID，值为对应的APID（如果未找到则为None）
    """
    # 为了提高查找效率，先建立一个从 参数ID 到 APID 的反向映射表
    reverse_mapping = {}
    for apid, params in apid_info.items():
        for param_name, param_id in params.items():
            reverse_mapping[param_id] = apid
    
    # 使用集合推导式直接提取不重复的 APID
    unique_apids = {reverse_mapping[p] for p in focus_parameters if p in reverse_mapping}
    
    return list(unique_apids)

def _numeric_to_datetime(val: float) -> pd.Timestamp:
    if val > 1e15:
        unit = 'ns'
    elif val > 1e12:
        unit = 'ms'
    else:
        unit = 's'
    return pd.to_datetime(val, unit=unit)


def ensure_datetime(data: Any) -> Any:
    if data is None or (isinstance(data, float) and np.isnan(data)):
        return pd.NaT

    if isinstance(data, (pd.Timestamp, datetime)):
        return data

    if isinstance(data, (pd.Series, pd.Index)):
        if pd.api.types.is_datetime64_any_dtype(data):
            return data

        numeric_data = pd.to_numeric(data, errors='coerce')
        non_numeric_mask = numeric_data.isna() & data.notna()

        if non_numeric_mask.any() and not numeric_data.isna().all():
            result = pd.Series(pd.NaT, index=data.index, dtype='datetime64[ns]')
            if not numeric_data.isna().all():
                valid_num = numeric_data.dropna()
                max_val = valid_num.max()
                unit = 'ns' if max_val > 1e15 else ('ms' if max_val > 1e12 else 's')
                result[~numeric_data.isna()] = pd.to_datetime(numeric_data[~numeric_data.isna()], unit=unit)
            if non_numeric_mask.any():
                result[non_numeric_mask] = pd.to_datetime(data[non_numeric_mask], errors='coerce', format='mixed')
            return result

        if not numeric_data.isna().all():
            max_val = numeric_data.max()
            unit = 'ns' if max_val > 1e15 else ('ms' if max_val > 1e12 else 's')
            try:
                return pd.to_datetime(numeric_data, unit=unit)
            except Exception:
                pass

        return pd.to_datetime(data, errors='coerce', format='mixed')

    try:
        val = float(data)
        return _numeric_to_datetime(val)
    except (ValueError, TypeError):
        return pd.to_datetime(data, errors='coerce', format='mixed')
    
def _ensure_datetime(data: Any) -> Any:
    # 1. 处理空值
    if data is None or (isinstance(data, float) and np.isnan(data)):
        return pd.NaT

    # 2. 已经是日期类型直接返回
    if isinstance(data, (pd.Timestamp, datetime)):
        return data

    # 3. 处理 Pandas 对象 (Series/Index)
    if isinstance(data, (pd.Series, pd.Index)):
        return pd.to_datetime(data, errors='coerce')

    # 4. 处理单个标量 (字符串或数字)
    try:
        # 尝试先按字符串解析（适用于 ISO 格式）
        return pd.to_datetime(data, errors='raise')
    except (ValueError, TypeError):
        # 如果解析失败，尝试处理时间戳数字
        try:
            numeric_val = float(data)
            # 判断单位：秒、毫秒还是纳秒
            unit = 'ns' if numeric_val > 1e15 else ('ms' if numeric_val > 1e12 else 's')
            return pd.to_datetime(numeric_val, unit=unit)
        except:
            return pd.NaT
        
def _resolve_focus_parameters(
    kwargs: Dict[str, Any],
    focus_parameters: List,
) -> List:
    """解析本次查询需要的遥测参数列表。"""
    apid_info = kwargs.get("apid_info", {})
    apid = list(apid_info.keys())

    if focus_parameters:
        focus_apid = find_apids_for_parameters(apid_info, focus_parameters)
        logger.info(f"  <get_df_data>使用指定的参数代号: {focus_parameters}")
        logger.info(f"  <get_df_data>查询apid为: {focus_apid}")
        return focus_parameters

    focus_apid = get_apid_in_query(kwargs.get("user_query", None), apid)
    module_info = kwargs.get("module_info", {})
    logger.info(f"    <get_df_data>读取的知识库内容: {str(module_info)[-500:]}...")
    focus_module = get_module_in_query(kwargs.get("user_query", None), module_info, apid_info)

    resolved_parameters = []
    for name in focus_module:
        module_values = list(focus_module[name].values())
        resolved_parameters.extend(module_values)
    return resolved_parameters


def _get_df_data_from_csv(
    log_dir: Path,
    input_time: Dict[str, Any],
    kwargs: Dict[str, Any],
    focus_parameters: List,
    soft: bool = False,
):
    """从本地 CSV 目录读取遥测数据（原有逻辑）。"""
    apid_info = kwargs.get("apid_info", {})
    apid = list(apid_info.keys())
    
    logger.info("-" * 50)
    logger.info("  <_get_df_data_from_csv> 📂 CSV 文件读取开始")
    
    if focus_parameters:
        focus_apid = find_apids_for_parameters(apid_info, focus_parameters)
        logger.info("  <_get_df_data_from_csv> ├─ 使用指定参数，关联 APID: %s", focus_apid)
    else:
        focus_apid = get_apid_in_query(kwargs.get("user_query", None), apid)
        logger.info("  <_get_df_data_from_csv> ├─ 从查询推断 APID: %s", focus_apid)
    
    logger.info("  <_get_df_data_from_csv> └─ 数据目录: %s", log_dir)

    start_time_raw = input_time.get("start_time")
    end_time_raw = input_time.get("end_time")
    target_time_raw = input_time.get("target_time")

    start_dt = ensure_datetime(start_time_raw) if start_time_raw else None
    end_dt = ensure_datetime(end_time_raw) if end_time_raw else None
    target_dt = ensure_datetime(target_time_raw) if target_time_raw is not None else None

    # 根据时间类型查找文件
    logger.info("  <_get_df_data_from_csv> 🔍 开始查找遥测文件")
    if target_dt is not None:
        # find_closest_csv 目前可能期望 ISO 字符串，这里转回字符串确保兼容
        t_str = target_dt.isoformat() if hasattr(target_dt, 'isoformat') else str(target_time_raw)
        filepath, _ = find_closest_csv(log_dir, focus_apid, target_time=t_str)
    elif start_dt is not None and end_dt is not None:
        s_str = start_dt.isoformat() if hasattr(start_dt, 'isoformat') else str(start_time_raw)
        e_str = end_dt.isoformat() if hasattr(end_dt, 'isoformat') else str(end_time_raw)
        filepath, _ = find_closest_csv(log_dir, focus_apid, start_time=s_str, end_time=e_str)
    else:
        logger.error("  <_get_df_data_from_csv> ❌ input_time 必须包含 target_time 或 (start_time 和 end_time)")
        raise ValueError("<get_df_data> input_time 必须包含 target_time 或 (start_time 和 end_time)")

    # 检查是否找到文件
    if not filepath:
        logger.warning("  <_get_df_data_from_csv> ❌ 未找到遥测文件")
        logger.info("-" * 50)
        return pd.DataFrame()
    
    logger.info("  <_get_df_data_from_csv> ✅ 找到 %d 个匹配文件", len(filepath))
    if len(filepath) <= 5:
        logger.info("  <_get_df_data_from_csv>    文件列表: %s", filepath)
    else:
        logger.info("  <_get_df_data_from_csv>    文件列表: %s...", filepath[:3])
    
    # 读取多CSV文件
    logger.info("  <_get_df_data_from_csv> 📥 开始读取CSV文件")
    df_ = read_multiple_csv(filepath, verbose=True, soft=soft)
    
    if df_.empty:
        logger.warning("  <_get_df_data_from_csv> ❌ 读取的遥测数据为空")
        logger.info("-" * 50)
        return pd.DataFrame()
    
    logger.info("  <_get_df_data_from_csv> ✅ CSV文件读取完成，行数: %d, 列数: %d", len(df_), len(df_.columns))
    
    # 选择指定列值
    logger.info("  <_get_df_data_from_csv> 📋 开始列筛选")
    df = safe_select_columns(df_, focus_parameters)
    if df.empty:
        logger.warning("  <_get_df_data_from_csv> ❌ 列筛选后数据为空")
        logger.info("-" * 50)
        return pd.DataFrame()
    
    logger.info("  <_get_df_data_from_csv> ✅ 列筛选完成，行数: %d, 列数: %d", len(df), len(df.columns))
    
    # 强制将 timestamp 列转换为 datetime 类型（处理数字/字符串混合）
    if 'timestamp' in df.columns:
        df.loc[:, 'timestamp'] = ensure_datetime(df['timestamp'])
        if df['timestamp'].isna().any():
            invalid_count = df['timestamp'].isna().sum()
            logger.warning("  <_get_df_data_from_csv> ⚠️ 丢弃 %d 行无效时间戳数据", invalid_count)
            df = df.dropna(subset=['timestamp']).reset_index(drop=True)

    # ==================== 时间范围过滤（start_time/end_time模式） ====================
    if start_dt is not None and end_dt is not None:
        logger.info("  <_get_df_data_from_csv> ⏰ 开始时间范围过滤")
        try:
            # 确保 timestamp 列存在
            if 'timestamp' not in df.columns:
                logger.warning("  <_get_df_data_from_csv> ⚠️ DataFrame 中不存在 'timestamp' 列，无法进行时间范围过滤")
            else:
                # 记录过滤前的数据量
                original_count = len(df)
                
                # 执行时间范围过滤 (含边界)
                df = df[(df['timestamp'] >= start_dt) & (df['timestamp'] <= end_dt)].reset_index(drop=True)
                
                # 详细日志记录
                filtered_count = len(df)
                removed_count = original_count - filtered_count
                
                if removed_count > 0:
                    removal_ratio = (removed_count / original_count) * 100
                    logger.info("  <_get_df_data_from_csv>    移除行数: %d (%.1f%%)", removed_count, removal_ratio)
                
                if df.empty:
                    logger.warning("  <_get_df_data_from_csv> ❌ 时间范围过滤后无数据! (%s 至 %s)", start_dt, end_dt)
                    logger.info("-" * 50)
                    return pd.DataFrame()
                
                # 记录过滤后数据的时间跨度
                actual_start = df['timestamp'].min()
                actual_end = df['timestamp'].max()
                time_span = (actual_end - actual_start).total_seconds()
                logger.info("  <_get_df_data_from_csv> ✅ 时间过滤完成，数据时间跨度: %s 至 %s (共 %.1f 秒)", actual_start, actual_end, time_span)
                
        except Exception as e:
            logger.error("  <_get_df_data_from_csv> 🔥 时间范围过滤出错: %s", e, exc_info=True)
            logger.info("-" * 50)
            return pd.DataFrame()
    # ============================================================================
    
    # target_time 模式：返回最接近的单行数据
    if target_dt is not None:
        logger.info("  <_get_df_data_from_csv> 🎯 查找最接近目标时间的数据行")
        closest_row = find_closes_row_in_df(df, target_dt)
        if closest_row is not None and not closest_row.empty:
            df = closest_row.to_frame().T
            logger.info("  <_get_df_data_from_csv> ✅ 找到最接近目标时间的数据行")
        else:
            logger.warning("  <_get_df_data_from_csv> ❌ 未找到接近 %s 的数据行", target_dt)
            logger.info("-" * 50)
            return pd.DataFrame()
    
    logger.info("  <_get_df_data_from_csv> ✅ CSV数据读取完成，最终返回行数: %d", len(df))
    logger.info("-" * 50)
    return df


def get_df_data(log_dir: Union[str, Path], input_time: Dict[str, Any], kwargs: Dict[str, Any], focus_parameters: List = [], soft = False ):
    """
    获取遥测 DataFrame。优先从 ClickHouse 查询，不可用时回退至本地 CSV。

    适用于 Q01-Q03（系统状态）和 Q05-Q07（能源状态）等任务的数据获取。

    参数:
        log_dir (Union[str, Path]): 数据目录路径（CSV 回退时使用）
        input_time (Dict[str, Any]): 输入时间参数，包含 target_time 或 start_time/end_time
        kwargs (Dict[str, Any]): 其他参数，包含 apid_info、module_info、user_query、clickhouse 等
        focus_parameters (List): 指定需要的参数列表，如果为空则从 user_query 中提取

    返回:
        DataFrame: 包含所需参数和时间范围的数据集
    """
    log_dir = Path(log_dir)
    focus_parameters = _resolve_focus_parameters(kwargs, focus_parameters)
    
    # 记录查询参数信息
    target_time = input_time.get("target_time")
    start_time = input_time.get("start_time")
    end_time = input_time.get("end_time")
    
    logger.info("=" * 60)
    logger.info("  <get_df_data> 📊 开始数据获取")
    logger.info("  <get_df_data> ├─ 数据源目录: %s", log_dir)
    logger.info("  <get_df_data> ├─ 关注参数数量: %d", len(focus_parameters))
    logger.info("  <get_df_data> ├─ 关注参数列表: %s", focus_parameters[:10] + ["..."] if len(focus_parameters) > 10 else focus_parameters)
    
    if target_time:
        logger.info("  <get_df_data> └─ 查询模式: 单点查询, 目标时间: %s", target_time)
    elif start_time and end_time:
        logger.info("  <get_df_data> └─ 查询模式: 时间段查询, 起始时间: %s, 结束时间: %s", start_time, end_time)
    else:
        logger.info("  <get_df_data> └─ 查询模式: 未知")

    try:
        from utils.ch_read_utils_wide import should_use_clickhouse, try_get_df_data_from_ch

        if should_use_clickhouse(kwargs):
            logger.info("  <get_df_data> 🔄 优先尝试 ClickHouse 数据源")
            ch_df = try_get_df_data_from_ch(
                log_dir=log_dir,
                input_time=input_time,
                kwargs=kwargs,
                focus_parameters=focus_parameters,
                soft=soft,
            )
            if ch_df is not None and not ch_df.empty:
                logger.info("  <get_df_data> ✅ ClickHouse 查询成功")
                logger.info("  <get_df_data> ├─ 返回数据行数: %d", len(ch_df))
                logger.info("  <get_df_data> └─ 返回列数: %d, 列名: %s", len(ch_df.columns), list(ch_df.columns))
                return ch_df
            logger.warning("  <get_df_data> ⚠️ ClickHouse 无可用数据，回退至本地 CSV")
    except Exception as e:
        logger.warning("  <get_df_data> ❌ ClickHouse 查询失败，回退至本地 CSV: %s", str(e))

    logger.info("  <get_df_data> 🔄 使用本地 CSV 数据源")
    csv_df = _get_df_data_from_csv(
        log_dir=log_dir,
        input_time=input_time,
        kwargs=kwargs,
        focus_parameters=focus_parameters,
        soft=soft,
    )
    
    if csv_df is not None and not csv_df.empty:
        logger.info("  <get_df_data> ✅ CSV 读取成功")
        logger.info("  <get_df_data> ├─ 返回数据行数: %d", len(csv_df))
        logger.info("  <get_df_data> └─ 返回列数: %d, 列名: %s", len(csv_df.columns), list(csv_df.columns))
    else:
        logger.warning("  <get_df_data> ❌ CSV 读取失败或数据为空")
    
    logger.info("=" * 60)
    return csv_df


def align_multiple_parameters(df, master_param, focus_parameters, tolerance=None):
    """
    将多个参数异步对齐到一个基准参数的时间轴上
    
    参数:
    - df: 包含所有原始数据的 DataFrame (由 read_multiple_csv 产生)
    - master_param: 作为基准时间轴的参数名 (str)
    - focus_parameters: 需要对齐的其他参数名列表 (list)
    - tolerance: 容忍时间字典，例如 {'TMC001': pd.Timedelta('5s')}。
                 若传单个 Timedelta 则应用于所有参数。
    """
    # 1. 准备基准序列
    # 提取基准参数，去空，排序。这是我们最终结果的行数基础。
    master_df = df[['timestamp', master_param]].dropna().sort_values('timestamp')
    
    # 2. 准备待对齐的参数字典
    # 每个参数提取出自己的原始采样序列
    other_params_dfs = {}
    for param in focus_parameters:
        if param == master_param:
            continue
        # 提取各参数真实存在的时刻
        other_params_dfs[param] = df[['timestamp', param]].dropna().sort_values('timestamp')
    
    # 3. 迭代执行 merge_asof
    result_df = master_df
    for param, param_df in other_params_dfs.items():
        # 获取当前参数的容忍度
        curr_tol = tolerance[param] if isinstance(tolerance, dict) else tolerance
        
        result_df = pd.merge_asof(
            result_df,
            param_df,
            on='timestamp',
            direction='nearest',
            tolerance=curr_tol
        )
    
    return result_df

def parse_telecode_to_cn(apid_info: Dict[str, Any]) -> Dict[str, str]:
    """
    从apid_info中解析遥测代号到中文名称的映射关系
    参数:
        apid_info (Dict): 包含apid信息的字典
    返回:
        Dict: 遥测代号到中文名称的映射字典
        
    Author: Huangyk
    """
    telecode_to_cn = {}
    for apid, apid_data in apid_info.items():
        for chinese_name, tele_code in apid_data.items():
            if tele_code in telecode_to_cn:
                logger.warning(f"    <parse_telecode_to_cn>发现重复的tele_code: {tele_code}，原chinese_name: {telecode_to_cn[tele_code]}，新chinese_name: {chinese_name}")
            telecode_to_cn[tele_code] = chinese_name
            
    return telecode_to_cn

def vectorized_fill_nan(arr):
    """向量化NaN填充（兼容非数值类型）"""
    try:
        # 尝试转换为浮点数，如果 arr 包含 '正常模式'，此处会抛出 ValueError
        arr_numeric = np.array(arr, dtype=np.float32)
    except (ValueError, TypeError):
        # 针对字符串等非数值类型，直接返回原始数据
        return arr

    # --- 以下为针对数值数据的原填充逻辑 ---
    nan_mask = np.isnan(arr_numeric) 
    if nan_mask.any(): 
        # 获取中位数（增加 nanall 判断防止空列报错）
        valid_median = np.nanmedian(arr_numeric) if not np.all(nan_mask) else 0.0
        
        # 使用快速滤波填充
        filled = uniform_filter1d(
            np.where(nan_mask, valid_median, arr_numeric), 
            size=3, 
            mode='nearest'
        )
        arr_numeric = np.where(nan_mask, filled, arr_numeric)
        
    return arr_numeric

def find_closes_row_in_df(csv_data, target_time):
    """
    在卫星遥测数据中查找最接近目标时间的数据行
    
    参数:
        csv_data: 包含遥测数据的DataFrame 
        target_time: 目标时间字符串或datetime对象
    
    返回:
        最接近目标时间的整行数据 (Series对象)
        
    Author: cc
    """
    try:
        # 鲁棒转换目标时间
        target_dt = ensure_datetime(target_time) 
        
        # 确保时间列是datetime类型 
        if not pd.api.types.is_datetime64_any_dtype(csv_data['timestamp']):
            csv_data['timestamp'] = ensure_datetime(csv_data['timestamp'])
        
        # 计算每行时间与目标时间的绝对差值（秒）
        time_diff = (csv_data['timestamp'] - target_dt).abs().dt.total_seconds() 
        
        # 找到最小差值对应的索引 
        closest_idx = time_diff.idxmin() 
        
        # 获取最接近的数据行
        closest_row = csv_data.loc[closest_idx] 
        
        # 计算实际时间差 
        actual_diff = time_diff[closest_idx]
        
        # 打印调试信息
        logger.info(f"    <find_closes_row_in_df> 🔍 目标时间: {target_dt}")
        logger.info(f"    <find_closes_row_in_df> 📅 最接近时间: {closest_row['timestamp']}")
        logger.info(f"    <find_closes_row_in_df> ⏱️ 时间差: {actual_diff:.3f} 秒 ({actual_diff/86400:.2f} 天)")
        
        return closest_row
    except Exception as e:
        logger.error(f"    <find_closes_row_in_df> 错误: {e}", exc_info=True)
        return None

