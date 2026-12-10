import sys
from pathlib import Path
BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.append(str(BASE_DIR))

import numpy as np
import logging
logger = logging.getLogger(__name__)
from scipy.signal  import savgol_filter
from scipy.interpolate  import interp1d 
import matplotlib.pyplot  as plt
plt.rcParams['axes.unicode_minus']  = False  # 解决负号显示问题
import pandas as pd
from scipy import stats 
import time
import csv
import json
import os
from collections import defaultdict
from datetime import datetime
from utils.read_utils import get_target_index, calculate_sun_distance_astropy, get_target_index_shunt_state

from utils.text_utils import load_data, safe_get, recursive_get
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Union, Tuple
from numba import jit, prange 
from scipy.signal  import savgol_filter 
from scipy.stats  import iqr 
pd.set_option('future.no_silent_downcasting', True)
def interp(target_voltage, csv_path):
    """
    电压插值函数
    
    该函数根据给定的目标电压值，在预定义的电压-容量关系表中进行插值计算，
    得到对应的放电电流、容量、放电深度(DOD)和SOC(剩余电量)等参数。
    
    参数:
        target_voltage (float): 目标电压值
        
    返回:
        dict: 包含插值结果的字典，键包括'电压/V'、'放电电流/A'、'容量/Ah'、'放电DOD'和'SOC'
        
    Author: cc
    """
    try:
        # csv_path = './knowledge/volt_capacity_xingyunxing_v0.csv'
        # volt_capacity(csv_path,4,3)
        logger.info(f"    <interp>读入电池数据表: {csv_path}")
        df = pd.read_csv(csv_path)
        # 计算电池容量
        df['放电DOD'] = df['放电DOD'].str.replace('%',  '').astype(float)
        df['SOC'] = 100 - df['放电DOD']
        logger.info(f"    <interp>开始插值")
        # 创建插值函数 
        min_v = df['电压/V'].min()
        max_v = df['电压/V'].max()
        interp_funcs = {}
        for col in ['放电电流/A', '容量/Ah', '放电DOD','SOC']:
            if target_voltage < min_v or target_voltage > max_v:
                # 可以选择截断到[min_v, max_v]范围内，或者返回NaN，或者抛出异常（但我们已经看到异常了）
                # 这里我们选择截断，并记录警告
                logger.warning(f" 电压值{target_voltage}超出插值范围[{min_v}, {max_v}]，将使用边界值进行插值")
                target_voltage = np.clip(target_voltage,  min_v, max_v)
            # 创建线性插值函数（电压作为自变量）
            interp_funcs[col] = interp1d(
                df['电压/V'], 
                df[col]
            )
            
        # 计算插值结果 
        results = {}
        results['电压/V'] = target_voltage 
        for col, func in interp_funcs.items(): 
            results[col] = round(float(func(target_voltage)),3)
        return results    
    except Exception as e:
        logger.exception(f"    <interp>电压插值计算时出错: {e}", exc_info=True)
        return {}

def battery_aging_IC(busline_current_interval, battery_voltage_interval,csv_path):
    """
    电池老化模型v1.5
    
    该函数引入查表法来建立IC值与电池SOC之间的映射关系，用于评估电池老化状态。
    通过计算电池在特定时间段内的总安时数，并与理论容量进行比较，评估电池的健康状态。
    
    参数:
        busline_current_interval (array-like): 母线电流数据，格式为[[timestamp1, current1], [timestamp2, current2], ...]
        battery_voltage_interval (array-like): 电池电压数据，格式为[[timestamp1, voltage1], [timestamp2, voltage2], ...]
        
    返回:
        tuple: 包含总安时数、电压变化量、理论容量、起始电压和结束电压的元组
        
    Author: cc
    """
    try:
        busline_current = np.array(busline_current_interval)
        battery_voltage = np.array(battery_voltage_interval)
        # 提取时间戳和电流
        timestamps = busline_current[:, 0]
        currents = busline_current[:, 1].astype(float)  # Force cast to float
        voltage = battery_voltage[:, 1].astype(float)   # Force cast to float
        # 计算总安时数
        total_ah = 0.0 
        for i in range(len(timestamps) - 1):
            # 计算时间差（秒）
            delta_t = (timestamps[i+1] - timestamps[i]).total_seconds()
            # 计算平均电流
            avg_current = (currents[i] + currents[i+1]) / 2.0 
            # 计算安时增量并累加
            charge_increment = avg_current * delta_t  # 电荷增量（库仑）
            ah_increment = charge_increment / 3600.0  # 转换为安时
            total_ah += ah_increment 
        
        # 格式化输出
        n = len(voltage)
        if n < 2: 
            delta_v =  0.0
        else:
            t = np.arange(n) * 1.0
            slope, intercept = np.polyfit(t, voltage, 1)
            delta_v = -slope * (t[-1] - t[0])
        # delta_v = voltage[0]-voltage[-1]
        try:
            start_info = interp(voltage[0],csv_path)
            end_info = interp(voltage[-1],csv_path)
            theory_ah = abs(start_info['容量/Ah'] - end_info['容量/Ah'])
        except Exception as e:
            logger.exception(f"    <battery_aging_IC>计算理论容量时出错: {e}", exc_info=True)
            theory_ah = 0
            start_info = {}
            end_info = {}
        return round(total_ah,3), round(delta_v,3), theory_ah, voltage[0], voltage[-1]
    except Exception as e:
        logger.exception(f"    <battery_aging_IC>电池老化评估计算时出错，返回(0, 0, 0, 0, 0): {e}", exc_info=True)
        return 0, 0, 0, 0, 0

def battery_aging_IC_(busline_current_interval, battery_voltage_interval):
    """
    电池老化模型v0
    
    基于容量增量分析（ICA）的方法:通过计算单位电压对应的放电量来估计电池的状态，
    该方法对工况的适应性较强，所需数据长度较短。
    
    存在的问题:
    1. ICA方法是平衡态电极电势与单位放电量之间的关系，须使用微小的电流放电数据来获得平衡态开路电压，在轨卫星中很难实施这种工况
    2. IC值是放电量对电压的导数，需要高精度的数据才能得到稳定的计算值，遥测数据采样频率较低，且需要进行噪声处理
    
    需要先建立IC值与电池SOH之间的映射关系。（基于改进的容量增量分析的健康状态评估方法）
    
    参数:
        busline_current_interval (array-like): 母线电流数据，格式为[[timestamp1, current1], [timestamp2, current2], ...]
        battery_voltage_interval (array-like): 电池电压数据，格式为[[timestamp1, voltage1], [timestamp2, voltage2], ...]
        
    返回:
        tuple: 包含总安时数和电压变化量的元组
        
    Author: cc
    """
    busline_current = np.array(busline_current_interval)
    battery_voltage = np.array(battery_voltage_interval)
    # 提取时间戳和电流
    timestamps = busline_current[:, 0]
    currents = busline_current[:, 2]  # 确保电流为浮点数
    voltage = battery_voltage[:, 2]  # 确保电压为浮点数
    # 计算总安时数
    total_ah = 0.0 
    for i in range(len(timestamps) - 1):
        # 计算时间差（秒）
        delta_t = (timestamps[i+1] - timestamps[i]).total_seconds()
        # 计算平均电流
        avg_current = (currents[i] + currents[i+1]) / 2.0 
        # 计算安时增量并累加
        charge_increment = avg_current * delta_t  # 电荷增量（库仑）
        ah_increment = charge_increment / 3600.0  # 转换为安时
        total_ah += ah_increment 
    
    # 格式化输出
    
    delta_v = voltage[0]-voltage[-1]
    
    return total_ah, delta_v

def adaptive_noise_filter(df, filter_window=7, sigma_threshold=2.5, 
                         iqr_factor=1.5, drop_threshold=0.05, spike_threshold=1.8):
    """
    自适应噪声过滤函数
    
    该函数用于对遥测数据进行自适应噪声过滤，识别并处理异常值。
    采用多种统计方法检测噪声点，包括MAD阈值、四分位距等。
    
    参数:
        df (DataFrame): 包含遥测数据的pandas DataFrame
        filter_window (int): 滤波窗口大小，默认为7
        sigma_threshold (float): Sigma阈值，默认为2.5
        iqr_factor (float): 四分位距因子，默认为1.5
        drop_threshold (float): 丢弃阈值，默认为0.05
        spike_threshold (float): 尖峰阈值，默认为1.8
        
    返回:
        tuple: 包含过滤后的DataFrame、噪声索引列表和警报信息的元组
        
    Author: cc
    """
    try:
        logger.info("     <adaptive_noise_filter>进行噪声过滤")
        start_time = time.time() 
        df = df.sort_values(by='timestamp').reset_index(drop=True)   
        original_index = df.index.values.copy()   
        noise_indices = []
        alerts = []
        
        # ===== 1. 修改全局统计量计算 ===== 
        global_stats = {}
        for col in df.columns:   
            if col == 'timestamp': continue 
            vals = df[col].values 
            
            # 新解决方案：使用所有非零值计算统计量 
            non_zero_vals = vals[vals != 0]  # 包含正负值 
            
            # 处理全零列的特殊情况 
            if len(non_zero_vals) == 0:
                global_stats[col] = {'median': 0, 'min_abs': 0}
                continue 
                
            # 关键修改：计算绝对值最小值和带符号中位数 
            global_stats[col] = {
                'median': np.median(non_zero_vals), 
                'min_abs': np.min(np.abs(non_zero_vals))   # 包含正负的绝对值最小值 
            }
     
        # ===== 2. 修改核心检测逻辑 ===== 
        def process_parameter(values, times, global_median, min_abs,  # 参数名修改 
                             filter_window, sigma_threshold, iqr_factor, 
                             drop_threshold, spike_threshold):
            """
            处理单个参数的噪声检测
            
            参数:
                values (array): 参数值数组
                times (array): 时间戳数组
                global_median (float): 全局中位数
                min_abs (float): 最小绝对值
                filter_window (int): 滤波窗口大小
                sigma_threshold (float): Sigma阈值
                iqr_factor (float): 四分位距因子
                drop_threshold (float): 丢弃阈值
                spike_threshold (float): 尖峰阈值
                
            返回:
                tuple: 包含噪声标识数组和尖峰类型列表的元组
                
            Author: cc
            """
            try:
                n = len(values)
                is_noise = np.zeros(n,  dtype=bool) 
                spike_types = [''] * n 
                
                # 计算全局MAD阈值 (包含负值)
                median_val = np.median(values)  
                mad = np.median(np.abs(values  - median_val))
                mad_threshold = sigma_threshold * 1.4826 * mad 
                
                window_size = min(15, max(3, n//3))
                
                for i in range(n):
                    if i < 1 or i >= n-1: continue 
                    
                    start = max(0, i - window_size//2)
                    end = min(n, i + window_size//2 + 1)
                    local_window = values[start:end]
                    
                    current_val = values[i]
                    prev_val = values[i-1]
                    next_val = values[i+1]
                    
                    # ===== 关键修改1：零值跃迁检测支持负值 ===== 
                    is_near_zero = (abs(current_val) < min_abs * 0.3) if min_abs > 0 else False 
                    is_normal_prev = abs(prev_val) > abs(global_median) * 0.7 
                    is_normal_next = abs(next_val) > abs(global_median) * 0.7 
                    is_consistent = abs(prev_val - next_val) < abs(global_median) * 0.3 
                    
                    if is_near_zero and is_normal_prev and is_normal_next and is_consistent:
                        is_noise[i] = True 
                        spike_types[i] = "Zero-Crossing Jump"
                        continue 
                        
                    # ===== 关键修改2：骤升/骤降检测符号处理 ===== 
                    # 骤升检测（使用相对变化率）
                    spike_up = False 
                    spike_down = False 
                    if prev_val != 0:  # 防除零 
                        spike_up = abs((current_val - prev_val)/prev_val) > spike_threshold 
                    if next_val != 0:
                        spike_down = abs((current_val - next_val)/next_val) > spike_threshold 
                        
                    if spike_up and spike_down:
                        is_noise[i] = True 
                        spike_types[i] = "Sudden Spike"
                        continue 
                        
                    # 骤降检测（使用绝对变化量）
                    drop_prev = False 
                    drop_next = False 
                    if prev_val != 0:
                        drop_prev = abs(prev_val - current_val) > drop_threshold * abs(prev_val)
                    if next_val != 0:
                        drop_next = abs(next_val - current_val) > drop_threshold * abs(next_val)
                        
                    drop_magnitude = abs(prev_val - current_val) > abs(global_median) * 0.5 
                    
                    if drop_prev and drop_next and drop_magnitude:
                        is_noise[i] = True 
                        spike_types[i] = "Sudden Drop"
                        continue 
                        
                    # ===== 3. 统计异常检测（已支持负值）=====
                    local_median = np.median(local_window)  
                    local_q1 = np.percentile(local_window,  25)
                    local_q3 = np.percentile(local_window,  75)
                    iqr = max(1e-6, local_q3 - local_q1)
                    iqr_threshold = iqr_factor * iqr 
                    
                    deviation = abs(current_val - local_median)
                    if deviation > max(iqr_threshold, mad_threshold):
                        is_noise[i] = True 
                        spike_types[i] = "Statistical Outlier"
                
                return is_noise, np.array(spike_types) 
            except Exception as e:
                logger.exception(f"    <process_parameter>处理参数噪声检测时出错: {e}", exc_info=True)
                return np.zeros(n, dtype=bool), np.array([''] * n)
     
        # ===== 3. 主处理循环 ===== 
        for param in df.columns:   
            if param == 'timestamp': continue 
            
            param_values = df[param].values.astype(np.float64)   
            n = len(param_values)
            
            if n < filter_window:
                continue 
                
            stats = global_stats[param]
            is_noise, spike_types = process_parameter(
                param_values, 
                df['timestamp'].values,
                stats['median'], 
                stats['min_abs'],  # 使用新参数名 
                filter_window, 
                sigma_threshold,
                iqr_factor, 
                drop_threshold, 
                spike_threshold 
            )
            
            noise_idx = np.where(is_noise)[0]  
            noise_indices.extend(original_index[noise_idx])  
            
            for i in noise_idx:
                alerts.append({   
                    'timestamp': df['timestamp'].iloc[i],
                    '参数名称': param,
                    '参数值': param_values[i],
                    'type': spike_types[i]
                })
        
        # ===== 4. 结果后处理 ===== 
        df_clean = df.drop(noise_indices).reset_index(drop=True)   
        stats = {
            'total_points': len(df),
            'noise_points': len(noise_indices),
            'noise_ratio': f"{len(noise_indices)/len(df)*100:.1f}%"
        }
        end_time = time.time() 
        logger.info(f"     <adaptive_noise_filter>完成噪声过滤，耗时{end_time-start_time:.1f}秒")
     
        return df_clean 
    except Exception as e:
        logger.exception(f"    <adaptive_noise_filter>自适应噪声过滤时出错: {e}", exc_info=True)
        return df
def adaptive_noise_filter_2(df, filter_window=7, sigma_threshold=2.5, 
                         iqr_factor=1.5, drop_threshold=0.05, spike_threshold=1.8):
    """
    瞬态噪声抑制算法 (无加速模块版本)
    修改说明：
      - 移除了所有Numba JIT加速装饰器和GPU支持 
      - 将并行循环改为标准for循环
      - 保持核心检测算法逻辑不变
    
    Author: cc
    """
    # ===== 1. 数据预处理 ===== 
    try:
        logger.info("    <adaptive_noise_filter>进行噪声过滤")
        start_time = time.time()
        df = df.sort_values(by='timestamp').reset_index(drop=True)  
        original_index = df.index.values.copy()  
        noise_indices = []
        alerts = []
        
        # 预计算全局统计量
        global_stats = {}
        for col in df.columns:  
            if col == 'timestamp': continue 
            vals = df[col].values 
            positive_vals = vals[vals >= 0]
            global_stats[col] = {
                'median': np.median(positive_vals)  if len(positive_vals) > 0 else 0,
                'min_positive': np.min(positive_vals)  if len(positive_vals) > 0 else 0 

            }
    
        # ===== 2. 核心处理函数 (纯Python实现) ===== 
        def process_parameter(values, times, global_median, min_positive, 
                            filter_window, sigma_threshold, iqr_factor, 
                            drop_threshold, spike_threshold):
            """核心处理逻辑 (无加速)"""
            try:
                n = len(values)
                is_noise = np.zeros(n,  dtype=bool) 
                spike_types = [''] * n
                
                # 计算全局MAD阈值 
                median_val = np.median(values) 
                mad = np.median(np.abs(values  - median_val))
                mad_threshold = sigma_threshold * 1.4826 * mad
                
                # 确定滑动窗口大小 
                window_size = min(15, max(3, n//3))  # 确保最小窗口为3
                
                for i in range(n):
                    # 跳过边界点 
                    if i < 1 or i >= n-1: continue 
                    
                    # 计算局部窗口 
                    start = max(0, i - window_size//2)
                    end = min(n, i + window_size//2 + 1)
                    local_window = values[start:end]
                    
                    # 1. 零值跃迁检测 
                    current_val = values[i]
                    prev_val = values[i-1]
                    next_val = values[i+1]
                    
                    if (current_val < min_positive * 0.3 and 
                        prev_val > global_median * 0.7 and 
                        next_val > global_median * 0.7 and 
                        abs(prev_val - next_val) < global_median * 0.3):
                        is_noise[i] = True 
                        spike_types[i] = "Zero-Crossing Jump"
                        continue 
                        
                    # 2. 骤升检测
                    spike_up = (current_val - prev_val) > spike_threshold * prev_val
                    spike_down = (current_val - next_val) > spike_threshold * next_val 
                    if spike_up and spike_down:
                        is_noise[i] = True 
                        spike_types[i] = "Sudden Spike"
                        continue 
                        
                    # 3. 骤降检测
                    drop_prev = (prev_val - current_val) > drop_threshold * prev_val
                    drop_next = (next_val - current_val) > drop_threshold * next_val 
                    drop_magnitude = (prev_val - current_val) > global_median * 0.5
                    
                    if drop_prev and drop_next and drop_magnitude:
                        is_noise[i] = True 
                        spike_types[i] = "Sudden Drop"
                        continue 
                        
                    # 4. 统计异常检测
                    local_median = np.median(local_window) 
                    local_q1 = np.percentile(local_window,  25)
                    local_q3 = np.percentile(local_window,  75)
                    iqr = max(1e-6, local_q3 - local_q1)  # 防止除零
                    iqr_threshold = iqr_factor * iqr 
                    
                    deviation = abs(current_val - local_median)
                    if deviation > max(iqr_threshold, mad_threshold):
                        is_noise[i] = True 
                        spike_types[i] = "Statistical Outlier"
                
                return is_noise, np.array(spike_types) 
            except Exception as e:
                logger.exception(f"    <adaptive_noise_filter>处理参数{param}时出错: {e}", exc_info=True)
                return np.zeros(n,  dtype=bool), np.array([''] * n)
    
        # ===== 3. 主处理循环 ===== 
        for param in df.columns:  
            if param == 'timestamp': continue 
            
            param_values = df[param].values.astype(np.float64)  
            n = len(param_values)
            
            if n < filter_window:
                continue 
                
            # 处理当前参数
            stats = global_stats[param]
            is_noise, spike_types = process_parameter(
                param_values, df['timestamp'].values,
                stats['median'], stats['min_positive'],
                filter_window, sigma_threshold,
                iqr_factor, drop_threshold, spike_threshold 
            )
            
            # 收集结果
            noise_idx = np.where(is_noise)[0] 
            noise_indices.extend(original_index[noise_idx]) 
            
            # 构建告警信息 
            for i in noise_idx:
                alerts.append({  
                    'timestamp': df['timestamp'].iloc[i],
                    '参数名称': param,
                    '参数值': param_values[i],
                    'type': spike_types[i]
                })
        
        # ===== 4. 结果后处理 ===== 
        df_clean = df.drop(noise_indices).reset_index(drop=True)  
        stats = {
            'total_points': len(df),
            'noise_points': len(noise_indices),
            'noise_ratio': f"{len(noise_indices)/len(df)*100:.1f}%"
        }
        end_time = time.time()
        logger.info(f"    <adaptive_noise_filter>完成噪声过滤，耗时{start_time-end_time:.1f}秒")

        return df_clean    
    except Exception as e:
        logger.exception(f"    <adaptive_noise_filter>自适应噪声过滤时出错: {e}", exc_info=True)
        return df
def adaptive_noise_filter_0(df, filter_window=7, sigma_threshold=2.5, 
                         iqr_factor=1.5, drop_threshold=0.05, spike_threshold=1.8):
    """
    智能瞬态噪声抑制算法
    智能（Intelligent）
    体现算法的自适应特性（动态阈值调整、上下文感知验证）
    呼应五级检测机制的多维度决策能力
    瞬态（Transient）
    突出核心优化的跳变检测（骤升/骤降/零值跃迁）
    强调对突发噪声的精准捕获能力
    噪声抑制（Noise Suppression）
    区别于基础滤波，体现主动式噪声消除
    包含统计异常检测和模式识别的双重控制
    新增功能：
    1. 独立骤升检测模块（spike detection）
    2. 动态阈值调整机制
    3. 上下文感知异常验证 
 
    参数表：
    参数	        推荐值	作用	                优化点 
    filter_window	7	    平滑度与细节保留	    减小窗口提高瞬态响应
    sigma_threshold	2.2	    放宽对骤降的敏感度	允许更大偏差 
    iqr_factor	    1.8	    增强局部灵敏度	    识别局部突变 
    drop_threshold	0.3	    骤降检测	        新增相对下降率检测
    spike_threshold	1.8	    骤升检测（新增）	专门处理瞬态正向跳变 
    
    Author: cc
    """
    # ========== 数据预处理 ==========
    try:
        df = df.sort_values(by='timestamp').reset_index(drop=True)  
        original_index_map = df.index.tolist()  
        noise_indices = []
        alerts = []
        logger.info(f"【检索智能体】🔧 开始自适应噪声过滤 | 参数: {filter_window}点窗 | {sigma_threshold}σ阈值 | "
            f"{iqr_factor}倍IQR | {drop_threshold}骤降阈值 | {spike_threshold}骤升阈值")
        def weighted_median(values, weights):
            """计算加权中位数"""
            sorted_indices = np.argsort(values) 
            sorted_values = np.array(values)[sorted_indices] 
            sorted_weights = np.array(weights)[sorted_indices] 
            cum_weights = np.cumsum(sorted_weights) 
            mid_weight = cum_weights[-1] / 2 
            for i, w in enumerate(cum_weights):
                if w >= mid_weight:
                    return sorted_values[i]
        # ========== 核心处理逻辑 - 增强跳变检测 ==========
        for param, group in df.groupby('param_name'):  
            param_values = group['param_value'].values 
            times = group['timestamp'].values
            n = len(param_values)
            
            if n < filter_window:
                logger.info(f"    ⚠️ 参数 '{param}' 数据不足({n}<{filter_window})，跳过处理")
                continue 
            # === 预计算全局特征 ===
            median_val = np.median(param_values[param_values  >= 0])  # 非零中位数
            min_positive = np.min(param_values[param_values  >= 0])   # 最小正值 

            # === 1. 双重滤波处理 === 
            smoothed = savgol_filter(param_values, filter_window, 3)
            smoothed2 = savgol_filter(param_values, filter_window//2+1, 2)  # 更小窗口检测瞬态 
            
            # === 2. 计算残差和动态阈值 ===
            residuals = param_values - smoothed
            mad = np.median(np.abs(residuals  - np.median(residuals)))  
            
            # === 3. 五级噪声检测 === 
            for i in range(n):
                is_noise = False 
                spike_type = None
                window_size = min(15, n//3)
                start = max(0, i - window_size//2)
                end = min(n, i + window_size//2 + 1)
                local_residuals = residuals[start:end]
                local_values = param_values[start:end]
                
                # 动态阈值计算 (优化局部灵敏度)
                q1 = np.percentile(local_residuals,  25)
                q3 = np.percentile(local_residuals,  75)
                iqr_threshold = iqr_factor * (q3 - q1)
                mad_threshold = sigma_threshold * 1.4826 * mad 
                
                # === 新增：零值跃迁检测（核心优化）===
                if i > 0 and i < n-1 and min_positive > 0:
                    prev_val = param_values[i-1]
                    next_val = param_values[i+1]
                    current_val = param_values[i]
                    
                    # 零值跃迁条件（特别针对4957类问题）
                    zero_condition = (
                        current_val < min_positive * 0.3 and  # 接近零值 
                        prev_val > median_val * 0.7 and       # 前值在正常范围 
                        next_val > median_val * 0.7 and       # 后值在正常范围 
                        abs(prev_val - next_val) < median_val * 0.3  # 前后值一致 
                    )
                    
                    # 残差验证 
                    if zero_condition and abs(residuals[i]) > 1.2 * mad_threshold:
                        is_noise = True
                        spike_type = "Zero-Crossing Jump"
                # ===== 新增1：连续性零值跃迁检测 (连续跳变0值问题专向优化) ===== 
                if not is_noise and i >= 2 and i <= n-3:
                    # 构建上下文窗口 (排除当前点干扰)
                    context_window = np.concatenate([ 
                        param_values[i-3:i-1],  # 前2点 
                        param_values[i+1:i+3]   # 后2点
                    ])
                    
                    # 上下文一致性校验 (防止误伤真实下降)
                    context_std = np.std(context_window) 
                    baseline_dev = abs(np.median(context_window)  - median_val)
                    
                    # 连续性零值跃迁条件 (三重验证)
                    zero_transition_condition = (
                        param_values[i] < min_positive * 0.1 and           # 绝对零值阈值 
                        all(context_window > median_val * 0.6) and         # 上下文维持高位 
                        context_std < median_val * 0.1 and                 # 上下文波动极小 
                        baseline_dev < median_val * 0.05 and               # 与全局基准一致
                        abs(smoothed[i] - median_val) > median_val * 0.4   # 残差异常阈值 
                    )
                    
                    if zero_transition_condition:
                        is_noise = True 
                        spike_type = "Continuous Zero-Transition"            
                # === 增强骤降检测 === 
                if not is_noise and i > 0 and i < n-1:
                    prev_val = param_values[i-1]
                    next_val = param_values[i+1]
                    current_val = param_values[i]
                    
                    # 增强型骤降条件（提高对零值的敏感度）
                    drop_condition = (
                        # 相对下降率检测 
                        (prev_val - current_val) > drop_threshold * prev_val and 
                        (next_val - current_val) > drop_threshold * next_val and 
                        # 绝对下降量检测（新增）
                        (prev_val - current_val) > median_val * 0.5 and
                        # 残差验证（降低阈值）
                        abs(current_val - smoothed[i]) > 1.2 * mad_threshold 
                    )
                    
                    if drop_condition:
                        is_noise = True
                        spike_type = "Sudden Drop"
                # === 新增：骤升专属检测（核心优化）===
                if i > 0 and i < n-1:
                    prev_val = param_values[i-1]
                    next_val = param_values[i+1]
                    current_val = param_values[i]
                    
                    # 骤升检测（正向跳变） - 专门处理1808类问题
                    spike_condition = (
                        (current_val - prev_val) > spike_threshold * prev_val and
                        (current_val - next_val) > spike_threshold * next_val and 
                        abs(current_val - smoothed[i]) > 3 * mad_threshold 
                    )
                    
                    # 上下文验证：检查跳变点是否与周围趋势隔离 
                    if spike_condition:
                        # 检查前后趋势一致性（排除真实变化点）
                        trend_check = (
                            abs(prev_val - next_val) < 0.3 * current_val and 
                            abs(smoothed2[i] - smoothed[i]) > 2 * mad_threshold 
                        )
                        
                        if trend_check:
                            is_noise = True
                            spike_type = "Sudden Spike"
                
                # === 原始骤降检测 ===
                if not is_noise and i > 0 and i < n-1:
                    # 骤降条件：当前值显著低于前后值
                    drop_condition = (
                        (prev_val - current_val) > drop_threshold * prev_val and
                        (next_val - current_val) > drop_threshold * next_val and 
                        abs(current_val - smoothed[i]) > 2 * mad_threshold 
                    )
                    
                    if drop_condition:
                        is_noise = True
                        spike_type = "Sudden Drop"
                
                # === 统计检测 === 
                if not is_noise and abs(residuals[i]) > max(iqr_threshold, mad_threshold):
                    neighbor_range = range(max(0, i-2), min(n, i+3))
                    neighbor_vals = [param_values[j] for j in neighbor_range if j != i]
                    
                    if neighbor_vals:
                        weights = [0.7 if abs(j-i)==1 else 0.3 for j in neighbor_range if j != i]
                        neighbor_median = weighted_median(neighbor_vals, weights)
                        local_std = np.std(neighbor_vals)  if len(neighbor_vals) > 2 else mad 
                        dynamic_threshold = max(0.2, 0.5 * local_std / (neighbor_median + 1e-9))
                        
                        deviation = abs(param_values[i] - neighbor_median) / (neighbor_median + 1e-9)
                        if deviation > dynamic_threshold:
                            is_noise = True 
                            spike_type = "Statistical Outlier"
                
                # === 异常检测 === 
                if not is_noise and abs(residuals[i]) > 3 * mad_threshold:
                    alerts.append({  
                        'timestamp': times[i],
                        '参数名称': param,
                        '参数值': param_values[i],
                        'expected': round(smoothed[i], 2),
                        'deviation': round(abs(residuals[i])/smoothed[i]*100, 1),
                        'type': 'Persistent Anomaly'
                    })
                
                if is_noise:
                    orig_idx = original_index_map[df.index[i]]
                    noise_indices.append(orig_idx)
                    alerts.append({  
                        'timestamp': times[i],
                        '参数名称': param,
                        '参数值': param_values[i],
                        'expected': round(smoothed[i], 2),
                        'deviation': round(abs(residuals[i])/smoothed[i]*100, 1),
                        'type': spike_type + ' Filtered' if spike_type else 'Noise Filtered'
                    })
    
        # ========== 结果处理与报告 ==========
        df_clean = df.drop(noise_indices)  
        stats = {
            'total_points': len(df),
            'noise_points': len(noise_indices),
            'noise_ratio': f"{len(noise_indices)/len(df)*100:.1f}%",
            'params_processed': df.columns,
            'sudden_drops': sum(1 for a in alerts if 'Drop' in a['type']),
            'sudden_spikes': sum(1 for a in alerts if 'Spike' in a['type'])
        }
        

        logger.info(f"    <adaptive_noise_filter>📊 过滤报告 | 参数总数: {stats['params_processed']}")
        logger.info(f"    <adaptive_noise_filter>- 原始数据点: {stats['total_points']}")
        logger.info(f"    <adaptive_noise_filter>- 识别噪声点: {stats['noise_points']} ({stats['noise_ratio']})")
        logger.info(f"    <adaptive_noise_filter>- 骤降过滤: {stats['sudden_drops']} | 骤升过滤: {stats['sudden_spikes']}")
        logger.info(f"    <adaptive_noise_filter>- 有效数据点: {len(df_clean)}")
        logger.info("    <adaptive_noise_filter>- 噪声过滤完成。")
        
        return df_clean.reset_index(drop=True)
    except Exception as e:
        logger.exception(f"    <adaptive_noise_filter>自适应噪声过滤时出错: {e}", exc_info=True)
        return df
 
def sensor_outlier_detection(data, 
                             timestamp=None,
                             prior_mu_mean=None,
                             prior_lambda_alpha=1,
                             prior_lambda_beta=9,
                             robust_z_threshold=3,
                             outlier_prob_threshold=0.5,
                             mcmc_samples=1000,
                             mcmc_tune=250,
                             mcmc_chains=4,
                             plot = False,
                             save_plots=True,
                             plot_path=None):
    """
    高级传感器数据异常值检测函数（贝叶斯混合模型）
    
    参数:
    data -- 传感器数据列表/数组
    timestamp -- 分析时间戳（默认：当前系统时间）
    prior_mu_mean -- 正常数据中心的先验均值（默认：数据中位数）
    prior_lambda_alpha -- 异常比例Beta先验的alpha参数
    prior_lambda_beta -- 异常比例Beta先验的beta参数 
    robust_z_threshold -- 鲁棒Z分数异常阈值（默认：3）
    outlier_prob_threshold -- 异常概率判定阈值（默认：0.5）
    mcmc_samples -- MCMC采样次数（默认：3000）
    mcmc_tune -- MCMC调谐次数（默认：1000）
    mcmc_chains -- MCMC链数（默认：4）
    save_plots -- 是否保存可视化图表（默认：True）
    
    返回:
    包含完整分析结果的字典
    
    Author: cc
    """
    try:
        # 处理字典类型输入
        if isinstance(data, dict):
            # 检查是否为双层嵌套字典
            if all(isinstance(v, dict) for v in data.values()): 
                # 双层嵌套字典处理（如{'太阳阵电压':{...}}）
                category = list(data.keys())[0]   # 获取第一层键（如"太阳阵电压"）
                inner_dict = data[category]      # 获取内部字典 
                sensor_names = list(inner_dict.keys()) 
                sensor_data = np.array(list(inner_dict.values())) 
                n_points = len(sensor_data)
                multi_sensor_mode = True
            else:
                # 单层字典处理（如{'太阳阵A电压':19.6, ...}）
                sensor_names = list(data.keys()) 
                sensor_data = np.array(list(data.values())) 
                n_points = len(sensor_data)
                multi_sensor_mode = True
        else:
            # 非字典数据（列表/数组）
            sensor_names = None 
            sensor_data = np.array(data) 
            n_points = len(sensor_data)
            multi_sensor_mode = False
            category_name = "数据点"

        
        # ========================================================================
        # 第一阶段：鲁棒统计学分析 
        # ========================================================================
        results = {
            'timestamp': timestamp,
            'input_data': sensor_data.tolist(), 
            'n_points': n_points
        }
        
        # 计算鲁棒统计量
        median = np.median(sensor_data) 
        mad = stats.median_abs_deviation(sensor_data,  scale='normal')
        robust_z = 0.6745 * (sensor_data - median) / mad
        
        # 识别潜在异常值 
        outlier_flags = np.abs(robust_z)  > robust_z_threshold 
        robust_outliers = np.where(outlier_flags)[0].tolist() 
        
        # 存储第一阶段结果
        results['robust'] = {
            'median': float(median),
            'mad': float(mad),
            'robust_z': robust_z.tolist(), 
            'outlier_flags': outlier_flags.tolist(), 
            'outlier_indices': robust_outliers,
            'threshold': robust_z_threshold 
        }
        
        # ========================================================================
        # 第二阶段：贝叶斯建模 
        # 1.基于np.median(sensor_data) 和np.min(sensor_data)  异常比例 构建三个先验分布
        # 2.基于先验分布，使用pymc进行MCMC采样，获得4000采样结果
        # 3.基于采样分布获得各trace后验分布结果计算每个点的正常概率密度函数和异常概率密度函数，一个trace会对应一个概率密度值
        # 4.求平均获得最终的异常概率
        # ========================================================================
        # 设置先验分布参数 
        mu_prior = prior_mu_mean if prior_mu_mean else median 
        try:
            import arviz as az
            import pymc as pm
        except ImportError as e:
            report = f"传感器异常检测报告    🔬 鲁棒分析结果:    识别异常点: {[i+1 for i in robust_outliers] or '无'}    🤖 贝叶斯分析结果: 未执行（缺少 pymc/arviz）"
            results['report'] = report
            results['bayesian_skipped'] = str(e)
            logger.warning("    <sensor_outlier_detection>贝叶斯建模依赖不可用，仅返回鲁棒分析结果: %s", e)
            return results
        
        with pm.Model() as bayesian_model:
            # 正常数据分布参数 
            μ = pm.Normal('μ', mu=mu_prior, sigma=1)  # 正常数据中心 
            σ = pm.HalfNormal('σ', sigma=1)  # 正常数据离散度 
            
            # 异常数据分布参数 
            μ_out = pm.Normal('μ_out', mu=np.min(sensor_data),  sigma=5)
            σ_out = pm.HalfNormal('σ_out', sigma=5)
            
            # 异常值比例
            λ = pm.Beta('λ', alpha=prior_lambda_alpha, beta=prior_lambda_beta)
            
            # MCMC采样  [μ, σ, μ_out, σ_out, λ]
            trace = pm.sample( 
                mcmc_samples, 
                tune=mcmc_tune, 
                chains=mcmc_chains,
                target_accept=0.95,
                return_inferencedata=True
            )
            # 提取后验分布结果 
            μ_post = np.mean(trace.posterior['μ'].values) 
            λ_post = np.mean(trace.posterior['λ'].values) 
            μ_hdi = az.hdi(trace.posterior['μ'].values, prob=0.95)

            # 获取混合模型的分量概率 
            trace_post = az.extract(trace, group="posterior")
            λ_values = trace_post['λ'].values
            # 计算每个点的异常概率
            # 计算每个点属于异常分量的概率
            pointwise_outlier_prob = []
            for i in range(n_points):
                # 计算正态分布密度比 
                normal_prob = stats.norm.pdf(sensor_data[i],  
                                            trace_post['μ'].values, 
                                            trace_post['σ'].values)
                #概率密度函数（PDF）计算
    #             sensor_data[i]: 计算概率密度的点（一个数值）。
    #             trace_post['μ'].values: 数组，包含多个正态分布的均值参数（可能是来自后验分布的样本）。
    #             trace_post['σ'].values: 数组，包含多个正态分布的标准差参数（同样来自后验分布）。
                outlier_prob = stats.norm.pdf(sensor_data[i],  
                                            trace_post['μ_out'].values, 
                                            trace_post['σ_out'].values)
                
                # 使用贝叶斯公式计算异常概率
                denominator = (λ_values * outlier_prob + (1-λ_values) * normal_prob + 1e-10)
                prob = (λ_values * outlier_prob) / denominator
                prob = np.nan_to_num(prob,  nan=0.0, posinf=1.0, neginf=0.0)
                pointwise_outlier_prob.append(np.clip(np.mean(prob),  0, 1))
        

        
        # 存储贝叶斯结果 
        results['bayesian'] = {
            'model': 'NormalMixture',
            'trace': trace,
            'outlier_probs': pointwise_outlier_prob,
            'normal_center': float(μ_post),
            'normal_center_hdi': μ_hdi.tolist(), 
            'outlier_ratio': float(λ_post),
            'outlier_indices': [i for i, p in enumerate(pointwise_outlier_prob) 
                                if p > outlier_prob_threshold]
        }
        
        # 模型收敛诊断 
        rhat = float(np.max([v.values.max()  for v in az.rhat(trace).values()])) 
        results['bayesian']['convergence'] = rhat 
        
        # ====================================================================
        # 可视化输出 
        # ====================================================================

        if plot:
            plt.rcParams["font.sans-serif"] = ["SimHei"]  # 设置字体
            plt.rcParams["axes.unicode_minus"] = False  # 正常显示负号
            fig, axs = plt.subplots(2,  2, figsize=(16, 12))
            fig.suptitle(f'Sensor  Data Anomaly Detection Analysis', fontsize=16)  # 修改为英文标题 

            solar_panel_labels = list(data.keys())   # 获取所有太阳阵名称
            
            # labels_cn_to_en = {
            #     "太阳阵电流": "Solar Panel Current",
            #     "太阳阵A电流遥测": "Solar Panel A Current Telemetry",
            #     "太阳阵B电流遥测": "Solar Panel B Current Telemetry",
            #     "太阳阵C电流遥测": "Solar Panel C Current Telemetry",
            #     "太阳阵D电流遥测": "Solar Panel D Current Telemetry",
            #     "太阳阵E电流遥测": "Solar Panel E Current Telemetry",
            #     "太阳阵F电流遥测": "Solar Panel F Current Telemetry",
            #     "太阳阵电压": "Solar Panel Voltage",
            #     '太阳阵A电压遥测': 'Solar Panel A Voltage',
            #     '太阳阵B电压遥测': 'Solar Panel B Voltage',
            #     '太阳阵C电压遥测': 'Solar Panel C Voltage',
            #     '太阳阵D电压遥测': 'Solar Panel D Voltage',
            #     '太阳阵E电压遥测': 'Solar Panel E Voltage',
            #     '太阳阵F电压遥测': 'Solar Panel F Voltage',
            # }
            # solar_panel_labels = [labels_cn_to_en.get(label, label) for label in solar_panel_labels]

            # 1. Data Distribution and Outlier Identification 
            axs[0, 0].plot(sensor_data, 'bo-', markersize=8, label='Raw Data')
            axs[0, 0].axhline(median, color='r', linestyle='--', label=f'Median = {median:.2f}')
            
            # Mark robust outliers 
            for i in robust_outliers:
                axs[0, 0].plot(i, sensor_data[i], 'ro', markersize=10, 
                            markerfacecolor='none', markeredgewidth=2, 
                            label='Robust Outlier' if i == robust_outliers[0] else "")
            
            # Mark Bayesian outliers 
            bayesian_outliers = results['bayesian']['outlier_indices']
            for i in bayesian_outliers:
                if i not in robust_outliers:
                    axs[0, 0].plot(i, sensor_data[i], 'ms', markersize=10, 
                                markerfacecolor='none', markeredgewidth=2,
                                label='Bayesian Outlier' if i == bayesian_outliers[0] else "")
            
            axs[0, 0].set_title('Data Distribution and Outlier Detection')
            axs[0, 0].set_xlabel('Parameter Name')
            axs[0, 0].set_ylabel('Sensor Reading')
            axs[0, 0].set_xticks(range(len(solar_panel_labels)))  # 设置刻度位置 
            axs[0, 0].set_xticklabels(solar_panel_labels, rotation=45, ha='right')  # 使用字典键作为标签
            axs[0, 0].legend()
            axs[0, 0].grid(alpha=0.2)
            
            # 2. Robust Z-Score Analysis 
            colors = ['red' if flag else 'blue' for flag in outlier_flags]
            axs[0, 1].bar(range(n_points), robust_z, color=colors)
            axs[0, 1].axhline(robust_z_threshold, color='r', linestyle=':', 
                            label=f'Threshold ({robust_z_threshold})')
            axs[0, 1].axhline(-robust_z_threshold, color='r', linestyle=':')
            axs[0, 1].set_title('Robust Z-Score Analysis')
            axs[0, 1].set_ylabel('Robust Z-Score')
            axs[0, 1].set_xlabel('Parameter Name')
            axs[0, 1].set_xticks(range(len(solar_panel_labels)))
            axs[0, 1].set_xticklabels(solar_panel_labels, rotation=45, ha='right')  # 使用字典键作为标签
            axs[0, 1].legend()
            axs[0, 1].grid(alpha=0.2)
            
            # 3. Anomaly Probability Analysis 
            bayes_colors = ['red' if p > outlier_prob_threshold else 'blue' 
                            for p in pointwise_outlier_prob]
            axs[1, 0].bar(range(n_points), pointwise_outlier_prob, color=bayes_colors)
            axs[1, 0].axhline(outlier_prob_threshold, color='r', linestyle='--', 
                            label=f'Threshold ({outlier_prob_threshold})')
            
            # Add probability labels 
            for i, p in enumerate(pointwise_outlier_prob):
                axs[1, 0].text(i, p + 0.03, f'{p:.2f}', ha='center', fontsize=9)
            
            axs[1, 0].set_ylim(0, 1.1)
            axs[1, 0].set_title('Bayesian Anomaly Probability Analysis')
            axs[1, 0].set_xlabel('Parameter Name')
            axs[1, 0].set_ylabel('Anomaly Probability')
            axs[1, 0].set_xticks(range(len(solar_panel_labels)))
            axs[1, 0].set_xticklabels(solar_panel_labels, rotation=45, ha='right')
            axs[1, 0].legend()
            axs[1, 0].grid(alpha=0.2)
            
            # 4. Posterior Distribution Analysis 
            # 获取后验样本
            mu_samples = trace.posterior['μ'].values.flatten() 
            lambda_samples = trace.posterior['λ'].values.flatten() 
            
            # 绘制两个参数的直方图
            axs[1, 1].hist(mu_samples, bins=50, alpha=0.7, label='μ', color='skyblue')
            axs[1, 1].hist(lambda_samples, bins=50, alpha=0.7, label='λ', color='salmon')
            
            # 添加统计信息
            mu_mean = np.mean(mu_samples) 
            lambda_mean = np.mean(lambda_samples) 
            axs[1, 1].axvline(mu_mean, color='blue', linestyle='--', linewidth=2, 
                            label=f'μ mean = {mu_mean:.2f}')
            axs[1, 1].axvline(lambda_mean, color='red', linestyle='--', linewidth=2, 
                            label=f'λ mean = {lambda_mean:.2f}')
            
            axs[1, 1].set_xlabel('Parameter Values')
            axs[1, 1].set_ylabel('Frequency')
            axs[1, 1].set_title('Parameter Posterior Distribution')
            axs[1, 1].legend()
            
            plt.tight_layout(rect=[0,  0, 1, 0.96])
            
            if save_plots:
                if not plot_path:
                    filename = f"sensor_analysis.png" 
                    plot_path = Path("/output/satellite_autonomy")/filename
                plot_path.parent.mkdir(parents=True, exist_ok=True)
                plt.savefig(plot_path,  dpi=300)
                logger.info(f"    sensor_outlier_detection📊 Analysis chart saved to: {plot_path}")  # 修改为英文提示 
            else:
                plt.show()  
        
            # Store figure object 
            results['figure'] = fig 
        
        
        # ========================================================================
        # 生成文本报告
        # ========================================================================
        report = f"传感器异常检测报告  "
        # # report += f"分析时间: {current_time}\n"
        # report += f"数据点数: {n_points}\n\n"
        
        # report += "📈 数据概览:\n"
        # for name, value in zip(sensor_names, sensor_data):
        #     report += f"  {name}: {value:.4f}\n"
        
        if 'bayesian' in results:
            # 鲁棒分析总结 
            report += "  🔬 鲁棒分析结果:  "
            # report += f"  中位数: {median:.4f}\n"
            # report += f"  MAD: {mad:.4f}\n"
            report += f"  识别异常点: {[i+1 for i in robust_outliers] or '无'}  "
            
            # # 贝叶斯分析总结 
            report += "  🤖 贝叶斯分析结果:  "
            # report += f"  正常数据中心: {results['bayesian']['normal_center']:.4f}\n"
            # report += f"  正常数据95%置信区间: [{results['bayesian']['normal_center_hdi'][0]:.4f}, {results['bayesian']['normal_center_hdi'][1]:.4f}]\n"
            # report += f"  异常比例估计: {results['bayesian']['outlier_ratio']:.2%}\n"
            report += f"  识别异常点: {[i+1 for i in results['bayesian']['outlier_indices']] or '无'}  "
            # report += f"  模型收敛性 (R-hat): {results['bayesian']['convergence']:.4f}\n"
            
            # 异常点详情 
            if results['bayesian']['outlier_indices']:
                report += "  📌 异常点详情:  "
                for i in results['bayesian']['outlier_indices']:
                    report += (f"  {sensor_names[i]}:  {sensor_data[i]:.4f}, "
                              f"鲁棒Z分数 = {robust_z[i]:.2f}, "
                              f"异常概率 = {pointwise_outlier_prob[i]:.2%}  ")
            
        #     # 工程建议
        #     report += "\n💡 工程建议:\n"
        #     if results['bayesian']['outlier_indices']:
        #         report += "  1. 异常点建议排除或重新测量\n"
        #         report += f"  2. 建议使用 {results['bayesian']['normal_center']:.4f} 作为正常基准值\n"
        #         report += "  3. 检查传感器硬件或测量环境\n"
        #     else:
        #         report += "  所有数据点正常，无需特别处理\n"
        #     report += f"  4. 建议设置鲁棒Z分数阈值 > {robust_z_threshold} 为预警线\n"
        #     report += f"  5. 建议设置异常概率阈值 > {outlier_prob_threshold} 为判定标准\n"
        # else:
        #     report += "\n⚠️ 分析异常: 贝叶斯建模失败\n"
        
        results['report'] = report 
        logger.info(f"    {report}")
        
        return results 
    except Exception as e:
        logger.exception(f"    <sensor_outlier_detection>传感器异常检测时出错: {e}", exc_info=True)
        return {}

def _solar_array_target_indices_by_time(
    solar_electricity: pd.Series,
    timestamps: pd.Series,
    low_current_threshold: float,
    minimum_low_duration_seconds: float,
    recovery_current_threshold: float,
    stabilization_wait_minutes: float,
    max_contiguous_gap_seconds: float,
) -> list:
    """Select post-recovery evidence points within continuous telemetry segments."""
    if len(solar_electricity) != len(timestamps) or len(timestamps) == 0:
        return []
    frame = pd.DataFrame(
        {
            "electricity": pd.to_numeric(solar_electricity, errors="coerce"),
            "timestamp": pd.to_datetime(timestamps, errors="coerce", utc=True),
        },
        index=solar_electricity.index,
    ).dropna()
    if frame.empty:
        return []
    frame = frame.sort_values("timestamp")
    frame["segment"] = (
        frame["timestamp"].diff().dt.total_seconds().gt(max_contiguous_gap_seconds)
    ).cumsum()
    target_indices = []
    seen_indices = set()
    for _, segment in frame.groupby("segment", sort=False):
        is_low = segment["electricity"].le(low_current_threshold)
        state_groups = is_low.ne(is_low.shift()).cumsum()
        for _, low_group in segment[is_low].groupby(state_groups[is_low], sort=False):
            low_duration = (
                low_group["timestamp"].max() - low_group["timestamp"].min()
            ).total_seconds()
            if low_duration < minimum_low_duration_seconds:
                continue
            after_low = segment[segment["timestamp"] > low_group["timestamp"].max()]
            recovery = after_low[
                after_low["electricity"].gt(recovery_current_threshold)
            ]
            if recovery.empty:
                continue
            target_time = recovery["timestamp"].iloc[0] + pd.Timedelta(
                minutes=stabilization_wait_minutes
            )
            eligible = segment[segment["timestamp"] >= target_time]
            if eligible.empty:
                continue
            target_index = eligible.index[0]
            if target_index not in seen_indices:
                target_indices.append(target_index)
                seen_indices.add(target_index)
    return target_indices


def solar_array_assessment_physical_model(swd_data: Dict[str, Any], config_params: Dict[str, Any]) -> Dict[str, Any]:
    """
    太阳阵性能评估物理模型：计算并归一化太阳阵输出电流以评估其衰降情况
    
    本函数从遥测数据中提取关键参数（如电流、电压、帆板角度、温度等），筛选出稳定工况下的有效数据点，
    并应用物理公式对太阳阵总电流进行多维度归一化处理。归一化过程包括：
    1. 温度归一化：补偿不同工作温度对光伏电池输出的影响
    2. 日地距离归一化：消除地球公转轨道变化导致的太阳辐照强度差异
    3. 入射角归一化：根据太阳光与帆板法线的夹角余弦值校正入射能量
    
    最终，函数计算归一化电流的平均值，并估算相对于初始状态的功率衰降比例。
    
    Args:
        swd_data (Dict[str, Any]): 包含太阳阵相关遥测数据的字典，必须包含以下键：
            - 'solar_electricity': 太阳阵总电流序列 (pandas.Series)
            - 'candidate_electricity': 未滤波的候选事件判据电流序列 (pandas.Series)
            - 'df_part_time': 对应的时间戳序列 (pandas.Series)
            - 'bus_voltage': 母线电压序列 (pandas.Series)
            - 'saiSunAng': 帆板与太阳光线夹角序列 (pandas.Series)
            - 'solar_temperature': 可选太阳翼温度序列；当前 Q12 禁用温度补偿
        config_params (Dict[str, Any]): 配置参数字典，用于定义正常工作范围和物理常数，必须包含以下键：
            - 'bus_vol_baseline': 母线电压基准值 (float)
            - 'busl_vol_error_range': 母线电压允许误差范围 (float)
            - 'candidate_low_current_threshold': 低电流阈值(A) (float)
            - 'candidate_minimum_low_duration_seconds': 最短低电流持续时间(s) (float)
            - 'candidate_recovery_current_threshold': 高电流恢复阈值(A) (float)
            - 'candidate_stabilization_wait_minutes': 恢复后稳定等待时间(min) (float)
            - 'base_temperature': 电流归一化的参考标准温度 (float)
            - 'temperature_coefficient': 光伏电流的温度系数 (float)
            - 'base_time': 参考标准时间（用于计算日地距离因子）(str, format: 'YYYY-MM-DD')
            
    Returns:
        Dict[str, Any]: 包含太阳阵电流归一化结果的字典，包含以下键：
        -'time_list': 时间戳列表[字符串格式],
        -'normalized_electricity_list': 归一化电流列表[浮点数格式],
        -'solar_array_total_electricity_list': 太阳阵总电流列表[浮点数格式],
        -'mean_degradation': 平均衰降比例[浮点数格式，范围0-1或'无效']
        
    Author: Meizhm
    """
    try:
        logger.info("<solar_array_assessment_physical_model> 太阳阵归一化电流计算开始")
        solar_electricity = swd_data.get('solar_electricity', pd.DataFrame({'solar_electricity':[]}))
        df_part_time = swd_data.get('df_part_time', pd.DataFrame({'df_part_time':[]}))
        bus_voltage = swd_data.get('bus_voltage', pd.DataFrame({'bus_voltage':[]}))
        saiSunAng = swd_data.get('saiSunAng', pd.DataFrame({'saiSunAng':[]}))
        solar_temperature = swd_data.get('solar_temperature', pd.DataFrame({'solar_temperature':[]}))
        electricity_judge = swd_data.get('electricity_judge', pd.DataFrame({'electricity_judge':[]}))
        candidate_electricity = swd_data.get('candidate_electricity', solar_electricity)

        normalized_electricity_list = []
        solar_array_total_electricity_list = []
        time_list = []
        candidate_details = []
        candidate_rejection_counts = defaultdict(int)
        bus_vol_baseline = float(config_params.get('bus_vol_baseline', 15.5)) # 母线电压的稳定值
        busl_vol_error_range = float(config_params.get('busl_vol_error_range', 10)) #母线电压允许的误差范围 
        solar_array_total_electricity_baseline = float(config_params.get('solar_array_total_electricity_baseline', 13.5)) #太阳阵总电流的稳定值
        solar_array_total_electricity_error_range = float(config_params.get('solar_array_total_electricity_error_range', 20)) #太阳阵总电流允许的误差范围 
        saiSunAngle_baseline = float(config_params.get('saiSunAngle_baseline', 0.0)) # 帆板与法线夹角稳定值
        saiSunAngle_error_range = float(config_params.get('saiSunAngle_error_range', 8))#帆板与法线夹角允许的误差范围 
        solar_array_temperature_baseline = float(config_params.get('solar_array_temperature_baseline', 70.08)) #太阳翼温度的稳定值
        solar_array_temperature_error_range = float(config_params.get('solar_array_temperature_error_range', 30)) #太阳翼温度允许的误差范围
        delta_time_minutes = float(config_params.get('delta_time_mimutes', 75.0)) #仅兼容分流状态分支
        candidate_low_current_threshold = float(config_params.get('candidate_low_current_threshold', 0.2))
        candidate_minimum_low_duration_seconds = float(config_params.get('candidate_minimum_low_duration_seconds', 60.0))
        candidate_recovery_current_threshold = float(config_params.get('candidate_recovery_current_threshold', 13.5))
        candidate_stabilization_wait_minutes = float(config_params.get('candidate_stabilization_wait_minutes', 1.0))
        base_temperature = float(config_params.get('base_temperature',80)) #参考标准温度
        temperature_coefficient = float(config_params.get('temperature_coefficient', 0.065)) #电流温度系数
        base_time = config_params.get('base_time', '2025-09-21T12:00:00') #参考标准时间
        temperature_compensation_enabled = bool(config_params.get('enable_temperature_compensation', True))
        max_contiguous_gap_seconds = float(config_params.get('max_contiguous_gap_seconds', 60.0))
        if 'candidate_electricity' in swd_data:
            target_index = _solar_array_target_indices_by_time(
                candidate_electricity,
                df_part_time,
                candidate_low_current_threshold,
                candidate_minimum_low_duration_seconds,
                candidate_recovery_current_threshold,
                candidate_stabilization_wait_minutes,
                max_contiguous_gap_seconds,
            )
        elif 'shunt_state_judge' in swd_data.keys(): #兼容未提供候选事件电流的旧调用
            shunt_state_threshold = float(config_params.get('shunt_state_threshold', 4.21)) #分流状态阈值
            shunt_state_judge = swd_data.get('shunt_state_judge', pd.DataFrame({'shunt_state_judge':[]}))
            target_index = get_target_index_shunt_state(shunt_state_judge, shunt_state_threshold, df_part_time, delta_time_minutes)
        else:
            target_index = _solar_array_target_indices_by_time(
                solar_electricity,
                df_part_time,
                candidate_low_current_threshold,
                candidate_minimum_low_duration_seconds,
                candidate_recovery_current_threshold,
                candidate_stabilization_wait_minutes,
                max_contiguous_gap_seconds,
            )

        #target_index = get_target_index(solar_electricity, df_part_time, delta_time_mimutes) #获取进入地影区一段时间后的数据行索引
        logger.info(f"<solar_array_assessment_physical_model> 获取目标索引完成")

        def finite_value(series: pd.Series, index: Any) -> Any:
            try:
                value = float(series.loc[index])
            except (AttributeError, KeyError, TypeError, ValueError):
                return None
            return value if np.isfinite(value) else None

        for idx in target_index:
            detail = {
                '时间': None,
                '原始候选判据电流_A': finite_value(candidate_electricity, idx),
                '滤波电流判据_A': finite_value(electricity_judge, idx),
                '母线电压_V': finite_value(bus_voltage, idx),
                '帆板太阳夹角_deg': finite_value(saiSunAng, idx),
                '筛选结果': '拒绝',
                '拒绝原因': [],
            }
            try:
                time = df_part_time.loc[idx]
                if pd.isna(time):
                    detail['拒绝原因'].append('候选时间缺失')
                else:
                    detail['时间'] = pd.Timestamp(time).isoformat()

                solar_array_total_electricity = finite_value(solar_electricity, idx)
                if solar_array_total_electricity is None:
                    detail['拒绝原因'].append('太阳阵总电流缺失或非有限')

                bus_vol = detail['母线电压_V']
                if bus_vol is None:
                    detail['拒绝原因'].append('母线电压缺失或非有限')
                elif bus_vol <= bus_vol_baseline:
                    detail['拒绝原因'].append(f'母线电压不大于{bus_vol_baseline:g} V')

                electricity_judge_value = detail['滤波电流判据_A']
                if electricity_judge_value is None:
                    detail['拒绝原因'].append('滤波电流判据缺失或非有限')
                elif electricity_judge_value <= solar_array_total_electricity_baseline:
                    detail['拒绝原因'].append(
                        f'滤波电流不大于{solar_array_total_electricity_baseline:g} A'
                    )

                saiSunAngle = detail['帆板太阳夹角_deg']
                if saiSunAngle is None:
                    detail['拒绝原因'].append('帆板太阳夹角缺失或非有限')
                elif abs(saiSunAngle-saiSunAngle_baseline) > saiSunAngle_error_range:
                    detail['拒绝原因'].append(
                        f'帆板太阳夹角偏离{saiSunAngle_baseline:g}°超过{saiSunAngle_error_range:g}°'
                    )

                if detail['拒绝原因']:
                    for reason in detail['拒绝原因']:
                        candidate_rejection_counts[reason] += 1
                    candidate_details.append(detail)
                    continue

                solar_array_electricity_normalized = solar_array_total_electricity

                if temperature_compensation_enabled and not solar_temperature.empty: #太阳阵温度是否为空
                    solar_array_temperature = finite_value(solar_temperature, idx)
                    if solar_array_temperature is None:
                        detail['拒绝原因'].append('太阳翼温度缺失或非有限')
                    elif (abs(solar_array_temperature - solar_array_temperature_baseline) > solar_array_temperature_error_range):
                        detail['拒绝原因'].append('太阳翼温度超出允许范围')
                    if detail['拒绝原因']:
                        for reason in detail['拒绝原因']:
                            candidate_rejection_counts[reason] += 1
                        candidate_details.append(detail)
                        continue
                     #计算归一化温度之后的电流
                    solar_array_electricity_normalized = solar_array_total_electricity + temperature_coefficient * (base_temperature - solar_array_temperature)
                
                if not df_part_time.empty:
                    #获取遥测参数中的星上时间，并计算日地距离因子，以9月21日（可配置参数）的日地距离为为标准
                    #print(f"time:{time},type:{type(time)}")
                    time_str = time.strftime('%Y-%m-%dT%H:%M:%S.%f')
                    #print(f"time_str:{time_str}")
                    distance = calculate_sun_distance_astropy(time_str)
                    distance_std = calculate_sun_distance_astropy(base_time)
                    distance_factor = distance / distance_std
                    #计算归一化温度和日地距离之后的电流
                    if np.isfinite(distance_factor) and distance_factor != 0:
                        solar_array_electricity_normalized = solar_array_electricity_normalized / distance_factor
                    else:
                        detail['拒绝原因'].append('日地距离归一化因子无效')
                if not saiSunAng.empty: #帆板法线与太阳矢量夹角是否为空 
                    #计算太阳帆板法线与太阳光的夹角余弦,角度变为弧度
                    radian = np.deg2rad(saiSunAngle)
                    cos_angle = np.cos(radian) 
                     ##计算归一化温度和日地距离以及夹角之后的电流
                    if np.isfinite(cos_angle) and cos_angle != 0:
                        solar_array_electricity_normalized = solar_array_electricity_normalized / cos_angle
                    else:
                        detail['拒绝原因'].append('入射角余弦因子无效')

                if not np.isfinite(solar_array_electricity_normalized):
                    detail['拒绝原因'].append('归一化太阳阵总电流非有限')
                if detail['拒绝原因']:
                    for reason in detail['拒绝原因']:
                        candidate_rejection_counts[reason] += 1
                    candidate_details.append(detail)
                    continue

                #记录结果列表
                if not df_part_time.empty:
                    time_list.append(time_str)
                normalized_electricity_list.append(float(solar_array_electricity_normalized))
                solar_array_total_electricity_list.append(float(solar_array_total_electricity))
                detail['筛选结果'] = '有效'
                candidate_details.append(detail)
            except Exception as e:
                logger.exception(f"    <solar_array_assessment_physical_model>处理第{idx}行数据时出错: {str(e)}", exc_info=True)
                detail['拒绝原因'].append('候选点物理处理异常')
                candidate_rejection_counts['候选点物理处理异常'] += 1
                candidate_details.append(detail)
                continue
        normalized_electricity_array = np.array(normalized_electricity_list)
        if len(normalized_electricity_array) > 1:
            degragation_factor =  normalized_electricity_array / normalized_electricity_array[0]
            mean_degradation = float(1- np.mean(degragation_factor))
            if not np.isfinite(mean_degradation):
                mean_degradation = None
            if mean_degradation is None:
                logger.warning("    <solar_array_assessment_physical_model> 相对平均衰减率为非有限值")
            elif mean_degradation < 0:
                logger.info(f"    <solar_array_assessment_physical_model> 相对平均衰减率为负数")
            else:
                logger.info(f"    <solar_array_assessment_physical_model> 太阳阵归一化电流计算完成，相对平均衰减率为: {mean_degradation}")
        else:
            mean_degradation = None
            logger.info(f"    <solar_array_assessment_physical_model> 目标数据不足，无法计算相对平均衰减率") 
        normallized_result = {
            'time_list': time_list,
            'normalized_electricity_list': normalized_electricity_list,
            'solar_array_total_electricity_list': solar_array_total_electricity_list,
            'mean_degradation': mean_degradation,
            'candidate_count': len(target_index),
            'effective_count': len(normalized_electricity_list),
            'candidate_details': candidate_details,
            'candidate_rejection_counts': dict(candidate_rejection_counts),
        }
        return normallized_result
    except Exception as e:
        logger.exception(f"    <solar_array_assessment_physical_model> 太阳阵性能评估出错: {e}", exc_info=True)
        return {
            'time_list': [],
            'normalized_electricity_list': [],
            'solar_array_total_electricity_list': [],
            'mean_degradation': None,
            'candidate_count': 0,
            'effective_count': 0,
            'candidate_details': [],
            'candidate_rejection_counts': {},
            'error': f"太阳阵性能评估出错: {e}",
        }

def energy_judge_tool(energy_data: Dict[str, Any], config_params: Dict[str, Any]) -> Dict[str, Any]:
    """
    能源危机评估工具：通过遥测参数判断是否存在能源危机
    参数:
     Args:
        energy_data (Dict[str, Any]): 包含能源相关遥测数据的字典，必须包含以下键：
            - 'energy_crisis_sign': 能源危机标识 (pandas.Series)
            - 'timestamp': 时间戳序列 (pandas.Series)
            - 'discharge_switch_status': 放电开关状态 (pandas.Series)
            - 'battery_pack_discharge_current': 蓄电池组放电电流遥测 (pandas.Series)
            - 'battery_pack_voltage': 蓄电池组电压 (pandas.Series)
        config_params (Dict[str, Any]): 配置参数字典，用于定义正常工作范围和物理常数，必须包含以下键：
            - 'battery_pack_voltage_threshold': 蓄电池组电压阈值 (float)
            - 'battery_pack_discharge_current_threshold': 蓄电池组放电电流阈值 (float)
            - 'delta_time_seconds': 持续时间(秒) (int/float)
    return:
      Dict[str, Any]: 包含能源危机评估结果的字典，包含以下键：
        - 'energy_crisis_list': 能源危机时间列表 (list)
        - 'energy_crisis_count': 能源危机数量 (int)
    """
    logger.info("<energy_judge_tool> 能源危机评估开始")
    # energy_crisis_sign = energy_data.get('energy_crisis_sign', pd.DataFrame({'energy_crisis_sign':[]}))
    # timestamp = energy_data.get('timestamp', pd.DataFrame({'timestamp':[]}))
    # discharge_switch_status = energy_data.get('discharge_switch_status', pd.DataFrame({'discharge_switch_status':[]}))
    # battery_pack_discharge_current = energy_data.get('battery_pack_discharge_current', pd.DataFrame({'battery_pack_discharge_current':[]}))
    # battery_pack_voltage = energy_data.get('battery_pack_voltage', pd.DataFrame({'battery_pack_voltage':[]}))
    battery_pack_voltage_threshold = float(config_params.get('battery_pack_voltage_threshold', 12.28)) # 蓄电池组电压阈值
    battery_pack_discharge_current_threshold = float(config_params.get('battery_pack_discharge_current_threshold', 0.5)) #蓄电池组放电电流阈值
    delta_time_seconds = float(config_params.get('delta_time_seconds', 10))
    energy_df = pd.DataFrame(energy_data)
    condition = (energy_df['battery_pack_voltage'] <= battery_pack_voltage_threshold) & (energy_df['battery_pack_discharge_current'] > battery_pack_discharge_current_threshold)
    group_id = (condition != condition.shift()).cumsum()
    final_intervals = []
    detail = []
    #crisis_detail_data = []
    for _, group in energy_df[condition].groupby(group_id[condition]):
        start_time = group['timestamp'].min()
        end_time = group['timestamp'].max()
        
        # 计算时间差 (Timedelta)
        duration = (end_time - start_time).total_seconds()
        
        if duration > delta_time_seconds:
            final_intervals.append({
                '起始索引': group.index[0],
                '结束索引': group.index[-1],
                '开始时间': start_time,
                '结束时间': end_time,
                '持续秒数': duration,
                '能源危机标识':group['energy_crisis_sign'].iloc[0],
                '放电开关状态':group['discharge_switch_status'].iloc[0],
                '蓄电池组电压最小值':group['battery_pack_voltage'].min(),
                '蓄电池组电压最大值':group['battery_pack_voltage'].max(),
                '蓄电池组电压均值':group['battery_pack_voltage'].mean(),
                '蓄电池组放电电流最小值':group['battery_pack_discharge_current'].min(),
                '蓄电池组放电电流最大值':group['battery_pack_discharge_current'].max(),
                '蓄电池组放电电流均值':group['battery_pack_discharge_current'].mean()
            })
            
            detail.append({
                "状态": "【危机】",
                "开始时间": start_time,
                "结束时间": end_time,
            })
            #crisis_detail_data.append(energy_df[['timestamp', 'battery_pack_voltage', 'battery_pack_discharge_current']][(group.index[0]-20):(group.index[-1]+20)])
    energy_crisis_data=pd.DataFrame(final_intervals)
    energy_crisis_result = {
        '能源危机次数': len(energy_crisis_data),
        '能源危机数据': energy_crisis_data,
        'detail': detail
    }
    # '能源危机详细数据':crisis_detail_data
    return energy_crisis_result

def PCDU_physical_model(rs_data: Dict[str, Any], configs: Dict[str, Any]) -> Dict[str, Any]:
    """
    PCDU (电源控制分配单元) 物理模型：通过双路径验证评估PCDU分流模块的工作状态
    本函数实现了对卫星PCDU健康状态的双重验证机制。它利用遥测数据，采用两种独立的方法计算分流功率：
    
    **方法一：功率守恒法 (基于能量守恒定律)**
    计算原理：分流功率 = (太阳阵输入功率) - (负载消耗功率) + (蓄电池充放电功率)
    此方法直接反映了系统内所有功率的动态平衡，是评估分流功率的最直接方式。
    
    **方法二：级数查表法 (基于硬件特性)**
    计算原理：首先根据"分流状态电压"确定当前的分流级数，然后使用预设的查表映射关系获取分流效率或系数，
    最终结合母线电压和电流计算出分流功率。此方法依赖于硬件固有的非线性特性。
    
    通过比较这两种方法得出的结果，可以交叉验证PCDU数据的准确性，并诊断潜在故障。
    
    1. 判断太阳阵是否工作
    2. 支持两种修正机制：
    2.1 太阳阵工作时，若误差>20%且QV解锁，则修正误差
    2.2 蓄电池供电时，若误差>20%，查找I_bat正跳变并修正误差值
    Args:
        rs_data (Dict[str, Any]): 包含PCDU相关遥测数据的字典，必须包含以下键：
            - 'timestamp': 时间戳列表
            - '母线电压遥测1', '母线电压遥测2': 两个母线的电压测量值
            - '蓄电池组电压': 蓄电池的端电压
            - '太阳电池阵输出电流遥测1', '太阳电池阵输出电流遥测2': 两个太阳阵列的输出电流
            - '蓄电池充放电电流': 蓄电池的充电(+)或放电(-)电流
            - '分流状态1', '分流状态2': 分流模块的状态电压信号
            - '分流模块1母线电流遥测', '分流模块2母线电流遥测': 分流模块的输出电流
            - 其他负载电流：如天线、路由基带、电推进、姿控组件等分区供电电流
        configs (Dict[str, Any]): PCDU配置参数字典，可能包含分流电压到级数的映射表等信息。
            
    Returns:
        Dict[str, Any]: 包含PCDU状态检查中间结果的字典。目前主要返回通过功率守恒法计算出的分流功率数组。
                        未来可扩展以包含级数查表法的结果及两者的对比分析。
                        
    Author: Huangyk        
    
    """
    try:
        # 提取时间戳
        timestamps = rs_data['timestamp']
        n = len(timestamps)
        
        # 获取遥测数据
        V_bus1_all = rs_data.get("母线电压遥测1", np.zeros(n))
        V_bus2_all = rs_data.get("母线电压遥测2", np.zeros(n))
        V_bat_all = rs_data.get("蓄电池组电压", np.zeros(n))
        I_array1_all = rs_data.get("太阳电池阵输出电流遥测1", np.zeros(n))
        I_array2_all = rs_data.get("太阳电池阵输出电流遥测2", np.zeros(n))
        I_bat_all = rs_data.get("蓄电池充放电电流", np.zeros(n))
        V_shunt1_all = rs_data.get("分流状态1", np.zeros(n))
        V_shunt2_all = rs_data.get("分流状态2", np.zeros(n))
        I_bus1_all = rs_data.get("分流模块1母线电流遥测", np.zeros(n))
        I_bus2_all = rs_data.get("分流模块2母线电流遥测", np.zeros(n))
        
        # 新增：获取QV解锁供电状态
        QV_unlock_status_all = rs_data.get("QV解锁供电状态", np.zeros(n))
        
        # 获取负载电流
        I_antenna_all = rs_data.get("天线分区供电电流", np.zeros(n))
        I_router_all = rs_data.get("路由基带及星间分区供电电流", np.zeros(n))
        I_thruster_all = rs_data.get("电推进供电电流", np.zeros(n))
        I_attitude_all = rs_data.get("姿控42V组件供电电流", np.zeros(n))
        I_platform_all = rs_data.get("平台部分供电电流", np.zeros(n))
        I_heater_all = rs_data.get("加热回路总电流", np.zeros(n))
        
        # 母线电压
        V_array1_all = V_bus1_all
        V_array2_all = V_bus2_all
        
        # 计算负载电流（IF逻辑）
        sum_other_loads = (
            I_antenna_all + 
            I_router_all + 
            I_thruster_all + 
            I_attitude_all + 
            I_platform_all + 
            I_heater_all
        )
        
        I_load_all = np.where(
            np.logical_or(
                (I_bus1_all + I_bus2_all) < 1,
                (I_bus1_all + I_bus2_all) < sum_other_loads
            ),
            sum_other_loads,
            I_bus1_all + I_bus2_all + I_bat_all
        )

        # 1. 功率守恒法计算分流功率
        P_array1_all = V_array1_all * np.where(I_array1_all < 1, 0, I_array1_all)
        P_array2_all = V_array2_all * np.where(I_array2_all < 1, 0, I_array2_all)
        P_load_all = (V_bus1_all + V_bus2_all) / 2 * I_load_all
        
        # 蓄电池功率
        P_bat_all = np.where(
            np.logical_and.reduce([
                I_bat_all < 2,
                I_bat_all > 0,
                V_bat_all > 0,
                V_bat_all < V_bus1_all,
                V_bat_all < V_bus2_all
            ]),
            0,
            I_bat_all * V_bat_all
        )
        
        # 功率守恒法：P_shunt = P_array1 + P_array2 - P_load + P_bat
        P_shunt_power_method_all = P_array1_all + P_array2_all - P_load_all + P_bat_all

        # 2. 级数查表法计算分流功率
        def get_shunt_level_vectorized(current_array, voltage_array, shunt_table):
            levels = np.where(current_array < 1, 12, 0)
            if not shunt_table:
                return levels
            
            voltage_levels = sorted(shunt_table.keys())
            voltage_min = np.array([shunt_table[level][0] for level in voltage_levels])
            
            for i in range(len(current_array)):
                if current_array[i] >= 1 and i < len(voltage_array):
                    v = voltage_array[i]
                    idx = np.searchsorted(voltage_min, v, side='right') - 1
                    if idx >= 0:
                        levels[i] = voltage_levels[idx]
            return levels

        level1_all = get_shunt_level_vectorized(I_array1_all, V_shunt1_all, configs.get("shunt_level_vs_voltage_table1"))
        level2_all = get_shunt_level_vectorized(I_array2_all, V_shunt2_all, configs.get("shunt_level_vs_voltage_table2"))

        lambda1_all = (12.0 - level1_all) / 12.0
        lambda2_all = (12.0 - level2_all) / 12.0

        P_shunt_state_method_all = lambda1_all * P_array1_all + lambda2_all * P_array2_all

        # 3. 计算误差和误差百分比
        error_all = np.where(
            P_shunt_state_method_all == 0,
            np.abs(P_shunt_power_method_all),
            np.abs(P_shunt_power_method_all - P_shunt_state_method_all)
        )

        # 误差百分比：基于非零参考值
        denominator = np.where(P_shunt_state_method_all == 0, P_bat_all, P_shunt_power_method_all)
        denominator = np.where(denominator == 0, 1, denominator)
        error_percent_all = (error_all / denominator) * 100

        # --------------------------
        # ✅ 修正逻辑开始
        # --------------------------

        # 1. 判断太阳阵是否工作
        is_solar_working = (
            (I_array1_all > 1) & 
            (I_array2_all > 1) & 
            (I_bat_all < 2)
        )

        # 2. 修正情况1：太阳阵工作 + 误差 > 20% + QV解锁供电
        unlock_condition = QV_unlock_status_all > 1  # QV解锁供电状态
        mask_solar_high_error = is_solar_working & (error_percent_all > 20)
        mask_solar_high_error_unlock = mask_solar_high_error & unlock_condition

        # 如果满足条件，将误差百分比强制设为20%（即修正后误差小于阈值）
        error_percent_all = np.where(mask_solar_high_error_unlock, 5.0, error_percent_all)

        # 3. 修正情况2：蓄电池供电时的动态基础电流跟踪
        is_battery_only = ~is_solar_working  # 蓄电池供电
        mask_battery_high_error = is_battery_only & (error_percent_all > 20)
        
        # 初始化动态基础电流和解锁状态
        base_current = np.zeros(n)  # 基础电流
        is_unlock_state = np.zeros(n, dtype=bool)  # 是否处于解锁状态
        I_unlock_val = np.zeros(n)  # 解锁电流值
        
        # 初始化第一个有效时刻
        if n > 0:
            # 找到第一个非NaN且I_bat有效的值
            valid_indices = np.where(~np.isnan(I_bat_all))[0]
            if len(valid_indices) > 0:
                first_idx = valid_indices[0]
                base_current[first_idx] = I_bat_all[first_idx]
                # 初始化后续值
                for i in range(first_idx + 1, n):
                    # 如果是太阳阵工作状态，不更新解锁状态
                    if is_solar_working[i]:
                        base_current[i] = base_current[i-1]
                        continue
                    
                    # 计算电流跳变
                    current_diff = I_bat_all[i] - base_current[i-1]
                    
                    # 检查是否从非解锁状态跳变到解锁状态
                    if not is_unlock_state[i-1] and current_diff > 3:
                        # 新的解锁事件
                        is_unlock_state[i] = True
                        I_unlock_val[i] = current_diff
                        base_current[i] = base_current[i-1]  # 保持基础电流不变
                    # 检查是否维持在解锁状态
                    elif is_unlock_state[i-1] and current_diff > 3:
                        is_unlock_state[i] = True
                        I_unlock_val[i] = current_diff
                        base_current[i] = base_current[i-1]  # 保持基础电流不变
                    # 从解锁状态回到正常
                    elif is_unlock_state[i-1] and current_diff <= 3:
                        is_unlock_state[i] = False
                        I_unlock_val[i] = 0
                        base_current[i] = I_bat_all[i]  # 更新基础电流
                    # 正常状态
                    else:
                        is_unlock_state[i] = False
                        I_unlock_val[i] = 0
                        base_current[i] = I_bat_all[i]  # 更新基础电流

        # 应用修正2：蓄电池供电 + 误差 > 20% + 处于解锁状态
        mask_battery_high_error_unlock = mask_battery_high_error & is_unlock_state
        corrected_error_all = error_all.copy()
        corrected_error_percent_all = error_percent_all.copy()
        
        # 修正误差
        for i in range(n):
            if mask_battery_high_error_unlock[i]:
                # 修正误差值：减去 V_bat * I_unlock
                correction = V_bat_all[i] * I_unlock_val[i]
                corrected_error_all[i] -= correction
                # 重新计算误差百分比
                new_denom = np.where(P_shunt_state_method_all[i] == 0, P_bat_all[i], P_shunt_power_method_all[i])
                new_denom = np.where(new_denom == 0, 1, new_denom)
                corrected_error_percent_all[i] = (corrected_error_all[i] / new_denom) * 100

        # 更新最终误差值和百分比
        error_all = corrected_error_all
        error_percent_all = corrected_error_percent_all

        # 计算均值和标准差
        mean_error_percent_all = np.mean(error_percent_all)
        std_error_percent_all = np.std(error_percent_all)

        # 判断是否正常（阈值默认20%）
        tolerance = safe_get(configs, "error_threshold", default=20)
        is_normal_all = error_percent_all <= tolerance

        # 创建结果DataFrame
        full_results_df = pd.DataFrame({
            "timestamp": timestamps,
            "PCDU工作状态是否正常": is_normal_all,
            "太阳阵1功率(W)": np.round(P_array1_all, 3),
            "太阳阵2功率(W)": np.round(P_array2_all, 3),
            "负载功率(W)": np.round(P_load_all, 3),
            "蓄电池充放电功率(W)": np.round(P_bat_all, 3),
            "PCDU功率计算结果1(功率守恒法，W)": np.round(P_shunt_power_method_all, 3),
            "PCDU功率计算结果2(级数查表法，W)": np.round(P_shunt_state_method_all, 3),
            "计算误差值(W)": np.round(error_all, 3),
            "计算误差百分比(%)": np.round(error_percent_all, 3),
            "计算误差百分比均值(%)": np.round(mean_error_percent_all, 3),
            "计算误差百分比标准差(%)": np.round(std_error_percent_all, 3),
            "S3R模块1系数": np.round(lambda1_all, 3),
            "S3R模块2系数": np.round(lambda2_all, 3),
            "S3R模块1分流级数": level1_all,
            "S3R模块2分流级数": level2_all,
            "V_bus1": np.round(V_bus1_all, 3),
            "V_bus2": np.round(V_bus2_all, 3),
            "V_bat": np.round(V_bat_all, 3),
            "I_array1": np.round(I_array1_all, 3),
            "I_array2": np.round(I_array2_all, 3),
            "I_bus1": np.round(I_bus1_all, 3),
            "I_bus2": np.round(I_bus2_all, 3),
            "I_bat": np.round(I_bat_all, 3),
            "V_shunt1": np.round(V_shunt1_all, 3),
            "V_shunt2": np.round(V_shunt2_all, 3),
            "I_load": np.round(I_load_all, 3),
            "I_antenna": np.round(I_antenna_all, 3),
            "I_router": np.round(I_router_all, 3),
            "I_thruster": np.round(I_thruster_all, 3),
            "I_attitude": np.round(I_attitude_all, 3),
            "I_platform": np.round(I_platform_all, 3),
            "I_heater": np.round(I_heater_all, 3),
            "QV解锁供电状态": np.round(QV_unlock_status_all, 3),
        })

        return full_results_df.to_dict('list')

    except Exception as e:
        logger.exception(f"    <PCDU_physical_model>PCDU物理模型计算时出错: {e}", exc_info=True)
        return {}

def calculate_solar_panel_angle(
    x: Union[float, np.ndarray],
    y: Union[float, np.ndarray], 
    z: Union[float, np.ndarray],
    a: Union[float, np.ndarray],
    degrees: bool = True
) -> Union[float, np.ndarray]:
    """
    计算太阳帆板法线与太阳光线夹角（0-90度）
    
    📐 坐标系定义：
    - 卫星本体坐标系：X(前进方向), Y(轨道面法线), Z(地心方向)
    - 帆板法线：绕Y轴旋转角度a（度），在XZ平面内 
    
    ⚙️ 物理模型：
    法线向量：n = [cos(a), 0, -sin(a)]
    太阳矢量：s = [x, y, z]
    实际夹角：θ = arccos(|n·s| / (|n||s|))，限制在0-90°
    
    Args:
        x: 太阳矢量的X分量
        y: 太阳矢量的Y分量  
        z: 太阳矢量的Z分量
        a: 帆板法线角度（度）
        degrees: 是否返回角度值，False则返回弧度值
        
    Returns:
        实际夹角（度或弧度），范围0-90°
        
    Author: Meizhm
    """
    try:
        if any(np.isnan([x,  y, z, a])):
            # raise ValueError("输入包含NaN值，请检查传感器数据")
            logger.warning("    <calculate_solar_panel_angle>输入包含NaN值，请检查传感器数据")
            return 0.0
        
        # 转换为numpy数组以支持向量化计算
        x = np.asarray(x, dtype=float)
        y = np.asarray(y, dtype=float)
        z = np.asarray(z, dtype=float)
        a = np.asarray(a, dtype=float)
        
        # 将角度转换为弧度
        a_rad = np.radians(a)
        
        # 计算帆板法线向量 n = [cos(a), 0, -sin(a)]
        n_x = np.cos(a_rad)
        n_y = np.zeros_like(a_rad)  # Y分量为0
        n_z = -np.sin(a_rad)       # 注意负号
        
        # 太阳矢量 s = [x, y, z]
        s_x, s_y, s_z = x, y, z
        
        # 计算点积 n·s
        dot_product = n_x * s_x + n_y * s_y + n_z * s_z
        
        # 计算模长
        magnitude_n = np.sqrt(n_x**2 + n_y**2 + n_z**2)  # 应该为1，但保留计算确保数值稳定性
        magnitude_s = np.sqrt(s_x**2 + s_y**2 + s_z**2)
        
        # 处理零向量情况
        if np.isscalar(magnitude_s):
            if magnitude_s == 0:
                return 0.0 if degrees else 0.0
        else:
            magnitude_s = np.where(magnitude_s == 0, 1.0, magnitude_s)  # 避免除零
        
        # 计算余弦值并限制在有效范围内
        cos_theta = dot_product / (magnitude_n * magnitude_s)
        cos_theta = np.clip(cos_theta, -1.0, 1.0)
        
        # 计算夹角（弧度）
        angle_rad = np.arccos(np.abs(cos_theta))  # 使用绝对值确保0-90度
        
        # 根据需求返回角度或弧度
        if degrees:
            return np.degrees(angle_rad)
        else:
            return angle_rad
    except Exception as e:
        logger.exception(f"    <calculate_solar_panel_angle>计算帆板法线与太阳矢量夹角时出错: {e}", exc_info=True)
        return 0.0
    
def sail_sun_angle(df_sail_sun: pd.DataFrame):
    """
    计算帆板法线与太阳矢量夹角
    Args:
        df_sail_sun: 二维数组，列为本体系太阳矢量坐标(x,y,z)与帆板驱动角(度)
    Returns:
        帆板法线与太阳矢量夹角
    Author: Meizhm
    """
    #print(f'测试一致性：{df_sail_sun.apply(lambda x: solar_angle_calculation(x.iloc[0], x.iloc[1], x.iloc[2], x.iloc[3]), axis=1)[:10]}')
    return df_sail_sun.apply(lambda x: calculate_solar_panel_angle(x.iloc[0], x.iloc[1], x.iloc[2], x.iloc[3]), axis=1)

def power_state_statistics(mapping_result_df: pd.DataFrame, telecode_to_cn: Dict[str, str], target_key: str = '野值', module_info: Dict[str, Any] = {}) -> Dict[str, Any]:
    results = {
        'statistics': {},
        'abnormal': {},
        'abnormal_statistics': {}
    }
    
    # 构建 cn_name → system_name 的反向映射
    cn_to_system: Dict[str, str] = {}
    if module_info:
        for system_name, params in module_info.items():
            if isinstance(params, dict):
                for cn_name in params:
                    cn_to_system[cn_name] = system_name
    
    def _ensure_system_key(target_dict: dict, cn_name: str) -> str:
        """确保 target_dict 中存在对应系统名的 key，返回系统名"""
        system = cn_to_system.get(cn_name, '未归类')
        if system not in target_dict:
            target_dict[system] = {}
        return system

    # 构建 cn_name → telecode 的反向映射，便于在结果中补充遥测代号
    cn_to_telecode: Dict[str, str] = {}
    for telecode, cn_name in telecode_to_cn.items():
        if cn_name not in cn_to_telecode:
            cn_to_telecode[cn_name] = telecode
    
    try:
        # 复制一份用于统计的 df
        stats_df = mapping_result_df.copy()

        for col in stats_df.columns:
            if col == 'timestamp':
                continue
            
            # --- 修复 1：将该列转为 object/string，防止 Future_Warning ---
            # 这是为了让原本是数字的列能够存入 "高于阈值" 等字符串
            stats_df[col] = stats_df[col].astype(object)
            
            # 获取字符串视图，统一用于判断
            current_col_str = stats_df[col].astype(str)
            
            # --- 2. 归一化处理 ---
            # 注意：此处必须写回 stats_df[col]，因为类型已经是 object，不会报错
            stats_df.loc[current_col_str.str.contains("高于阈值", na=False), col] = "高于阈值"
            stats_df.loc[current_col_str.str.contains("低于阈值", na=False), col] = "低于阈值"
            stats_df.loc[current_col_str.str.contains("野值", na=False), col] = "野值"
            
            # --- 3. 排除"无数据"单元格 ---
            # 重新获取转换后的字符串视图进行过滤
            final_col_str = stats_df[col].astype(str)
            valid_mask = (final_col_str != '无数据') & (final_col_str != 'nan') & (stats_df[col].notna())
            valid_data = stats_df.loc[valid_mask, col]
            
            if valid_data.empty:
                continue

            # 1. 计算合并后的数量和占比
            counts = valid_data.value_counts()
            percentages = (valid_data.value_counts(normalize=True) * 100).round(2)
            
            # 索引转字符串确保匹配一致性
            counts.index = counts.index.astype(str)
            percentages.index = percentages.index.astype(str)

            # 2. 构造基础统计字典 (排除"正常")
            counts_filtered = counts[counts.index != '正常']
            percentages_filtered = percentages[percentages.index != '正常']
            
            cn_name = telecode_to_cn.get(col, col)

            if not counts_filtered.empty:
                statistic_df_dict = pd.DataFrame({
                    '数量': counts_filtered, 
                    '占比(%)': percentages_filtered
                }).to_dict(orient='index')
                statistic_df_dict['遥测代号'] = cn_to_telecode.get(cn_name, col)
                system = _ensure_system_key(results['statistics'], cn_name)
                results['statistics'][system][cn_name] = statistic_df_dict

            # 3. 构造异常详细情况
            abnormal_detail = {}
            abnormal_stats = {}
            wild_value_sum = 0

            # 遍历统计结果（包含所有状态）
            for label, value in counts.items():
                label_str = str(label)
                # 判定逻辑：是否属于异常
                is_threshold = any(k in label_str for k in ["高于阈值", "低于阈值", "野值", "严重"])
                is_abnormal = target_key in label_str or '异常' in label_str or is_threshold or '故障' in label_str

                if is_abnormal and label_str != '正常':
                    # 在【原始映射结果】中查找时间戳
                    orig_col_str = mapping_result_df[col].astype(str)
                    
                    if is_threshold:
                        # 包含匹配（解决"高于阈值,值为XX"的情况）
                        mask = orig_col_str.str.contains(label_str, na=False)
                    else:
                        # 精确匹配
                        mask = orig_col_str == label_str
                    
                    matched_times = mapping_result_df.loc[mask, 'timestamp']
                    # 容错处理：确保时间戳列是 datetime 类型
                    if pd.api.types.is_datetime64_any_dtype(matched_times):
                        timestamps = matched_times.dt.strftime('%Y-%m-%d %H:%M:%S.%f').tolist()
                    else:
                        timestamps = matched_times.astype(str).tolist()
                    
                    abnormal_detail[label_str] = {
                        '数量': int(value), # 确保是原生 int，方便 JSON 序列化
                        '时间戳': timestamps
                    }

                    # 汇总统计
                    if target_key in label_str:
                        wild_value_sum += value
                    else:
                        abnormal_stats[label_str] = f"出现{value}次"

            if wild_value_sum > 0:
                abnormal_stats[target_key] = f"出现{wild_value_sum}次"

            if abnormal_detail:
                abnormal_detail['遥测代号'] = cn_to_telecode.get(cn_name, col)
                system = _ensure_system_key(results['abnormal'], cn_name)
                results['abnormal'][system][cn_name] = abnormal_detail
            if abnormal_stats:
                abnormal_stats['遥测代号'] = cn_to_telecode.get(cn_name, col)
                system = _ensure_system_key(results['abnormal_statistics'], cn_name)
                results['abnormal_statistics'][system][cn_name] = abnormal_stats

        return results
    except Exception as e:
        print(f"统计异常: {str(e)}") 
        return results

def translation_judge(
    data_frame: pd.DataFrame, 
    telecode_to_cn,
    translation: Dict[str, Any], 
    bin_thresholds: Dict[str, Any], 
    thresholds: Dict[str, Any], 
    target_key: str = '野值'
) -> pd.DataFrame:
    """
    完善后的遥测参数状态映射与多级阈值判断函数。
    支持：
    1. 状态映射 (Translation)
    2. 多级分箱 (Bin Thresholds)
    3. 简单上下限 (Thresholds)
    4. 异常值/野值捕获
    """
    logger.info(f"    <translation_judge>进行状态和阈值映射")
    def _safe_state_map(val, mapping):
        """
        更鲁棒的状态映射函数：
        1. 处理空值
        2. 正常匹配 (数字/字符串 key)
        3. 反向匹配 (如果 val 已经是映射后的中文 value，直接返回)
        4. 兜底处理 (判定为野值)
        """
        # 1. 预处理空值
        if pd.isna(val) or str(val).strip() == "":
            return "无数据"

        # 2. 预先检查：如果 val 已经存在于 mapping 的 values 中（即已经是中文状态）
        # 或者 val 就是我们要找的某个 key
        # 将 mapping 的所有值转为 set 提高查找效率（实际应用中 mapping 通常很小）
        # 过滤掉不可 hash 的值（如 dict），避免 set() 报 TypeError
        dict_values = [v for v in mapping.values() if isinstance(v, dict)]
        if dict_values:
            logger.warning(f"    <_safe_state_map>翻译映射中存在 dict 类型的 value，已被过滤: {dict_values}")
        possible_values = set(v for v in mapping.values() if not isinstance(v, dict))
        if val in possible_values:
            return val

        # 3. 生成多种可能的键格式进行匹配
        search_keys = [val]
        try:
            # 处理 170.0 -> 170 -> "170" 的逻辑
            numeric_val = int(float(val))
            search_keys.append(numeric_val)
            search_keys.append(str(numeric_val))
        except (ValueError, TypeError):
            # 无法转数字，尝试字符串化
            search_keys.append(str(val))

        # 4. 按优先级尝试匹配 Key
        for key in search_keys:
            if key in mapping:
                return mapping[key]

        # 5. 特殊兼容：如果 val 是字符串且在 search_keys 没匹配到，
        # 但它看起来不像数字（比如已经是中文），直接返回它本身
        # 避免将 "正常"、"关" 这种已经处理过的值判为野值
        if isinstance(val, str) and not any(char.isdigit() for char in val):
            return val

        # 6. 最终判定为野值
        return f"{target_key}, 值为{val}"
    # 如果有重复列名，to_numeric 会崩溃。这里临时重命名重复列
    if data_frame.columns.duplicated().any():
        logger.warning("输入 DataFrame 存在重复列名，已自动处理")
        # 记录原始列名，以便后续对照
        original_columns = data_frame.columns.tolist()
        # 转化为唯一列名：['A', 'A'] -> ['A', 'A.1']
        data_frame.columns = pd.io.common.dedup_names(data_frame.columns.tolist(), is_unique=False)    
    try:
        # 1. 深度拷贝原数据，避免修改原始 DataFrame
        result_df = data_frame.copy()
        
        # 预先确保输入是字典，防止传入 None 导致 keys() 报错
        translation = translation or {}
        bin_thresholds = bin_thresholds or {}
        thresholds = thresholds or {}

        for col in data_frame.columns:
            # 尝试预转数值，用于后续的阈值判断
            # errors='coerce' 会将无法转换的标记为 NaN
            temp_series = pd.to_numeric(data_frame[col], errors='coerce')
            is_numeric = temp_series.notna()

            # --- A. 状态类映射 ---
            if col in translation:
                result_df[col] = data_frame[col].apply(lambda x: _safe_state_map(x, translation[col]))

            # --- B. 多级阈值分箱 (优、良、中、差) ---
            elif col in bin_thresholds:
                bins = bin_thresholds[col].get('bins', [])
                labels = bin_thresholds[col].get('labels', [])
                
                if not bins or not labels:
                    continue
                
                # 使用 pd.cut 实现高性能分箱
                # include_lowest=True 保证包含最小值
                scored = pd.cut(temp_series, bins=bins, labels=labels, include_lowest=True)
                
                # 逻辑合并：
                # 1. 在范围内的显示 labels
                # 2. 是数字但不在范围内的显示“野值”
                # 3. 非数字保持原样
                new_col = scored.astype(object)
                
                # 处理野值：数值类型且 pd.cut 结果为 NaN
                outlier_mask = is_numeric & scored.isna()
                new_col[outlier_mask] = temp_series[outlier_mask].apply(lambda x: f"{target_key}, 值为{float(x):.2f}")
                
                # 处理非数值：保持原样（如原始字符串）
                new_col[~is_numeric] = data_frame.loc[~is_numeric, col]
                result_df[col] = new_col

            else:
                cn_name = telecode_to_cn.get(col, "")
                if cn_name in thresholds:
                    # --- 修改点：从字典中正确提取数值 ---
                    thresh_config = thresholds[cn_name]
                    min_val = thresh_config.get('min')
                    max_val = thresh_config.get('max')
                    
                    # 阈值判断必须转为数值
                    numeric_series = pd.to_numeric(data_frame[col], errors='coerce')
                    val_str = numeric_series.astype(str)

                    result_df[col] = np.where(
                    numeric_series.isna(), "无数据",
                    np.where(numeric_series < min_val, "低于阈值,值为" + val_str,
                    np.where(numeric_series > max_val, "高于阈值,值为" + val_str, "正常"))
                )
                    continue                

                result_df[col] = data_frame[col]
        # 3. 最终统一清理：将各种空值形态替换为 "无数据"
        # 注意：这里只针对最终生成的 status 结果进行替换
        null_mask = ['nan', 'None', '', ' ', None]
        result_df = result_df.replace(null_mask, np.nan).infer_objects(copy=False).fillna('无数据')
        # result_df = result_df.replace(null_mask, np.nan).fillna('无数据')
        
        return result_df

    except Exception as e:
        # 建议在实际环境中使用 logger
        logger.exception(f"Error in translation_judge: {e}")
        return data_frame
        
def telecode_mapping_and_multistage_threshold(data_frame: pd.DataFrame, translation: Dict[str, Any], thresholds: Dict[str, Any], target_key: str = '野值') -> pd.DataFrame:
    """
    对单个时刻/一段时间遥测参数的值进行状态映射或阈值判断
    如果该列telecode存在于translation中，则进行状态映射；如果该列telecode存在于thresholds中，则进行阈值判断
    Args:
        data_frame (pd.DataFrame): 包含遥测参数的DataFrame
        telecode_to_cn (Dict[str, str]): 遥测参数telecode到中文名映射字典
        translation (Dict[str, Any]): 遥测参数值到状态映射字典：
            - 键为遥测参数telecode (str)
            - 值为映射字典 (Dict[int, str])，键为遥测参数值，值为对应状态描述
        thresholds (Dict[str, Any]): 遥测参数阈值判断字典：
            - 键为遥测参数telecode (str)
            - 值为映射字典 (Dict[str, List[str, float]])，键为区间和标签, 值为区间数值列表和状态描述列表
    Returns:
        pd.DataFrame: 包含状态映射和阈值判断结果的DataFrame，列名仍为telecode

    Author: meizhm
    """
    def _safe_state_map(val, mapping):
        if pd.isna(val):
            return "无数据"
        elif isinstance(val, (int, float, np.number)):
            return mapping.get(int(val), f"{target_key}, 值为{val}")
        elif isinstance(val, str):
            if val.isnumeric():
                return mapping.get(int(val), f"{target_key}, 值为{val}")
            else:
                return val
        else:
            return val
    try:
        # 创建结果DataFrame，初始化为"无数据"
        result_df = pd.DataFrame("无数据", index=data_frame.index, columns=data_frame.columns)
        # 判断每一列的遥测参数是否需要映射
        for col in data_frame.columns:
            # 状态类遥测参数映射
            if col in translation.keys():
                temp_series = pd.to_numeric(data_frame[col], errors='coerce')
                is_numeric = temp_series.notna()
                result_df[col] = data_frame[col].apply(lambda x: _safe_state_map(x, translation[col]))
            elif col in thresholds.keys():
                temp_series = pd.to_numeric(data_frame[col], errors='coerce')
                is_numeric = temp_series.notna()
                bins = thresholds[col].get('bins', [])
                labels = thresholds[col].get('labels', [])
                conditions = []
                for i, bin in enumerate(bins[:-1]):
                    if i == 0:
                        conditions.append((temp_series >= bin) & (temp_series <= bins[i+1]))
                    else:
                        conditions.append((temp_series > bin) & (temp_series <= bins[i+1]))
                #print(f"conditions: {conditions}")
                result_df[col] = np.select(conditions, labels, default='CHECK')
                # 不在阈值区间的数值，标记为野值
                outlier_mask = (result_df[col] == 'CHECK') & (is_numeric) 
                result_df.loc[outlier_mask, col] = temp_series.loc[outlier_mask].apply(lambda x: f"{target_key}, 值为{float(x):.2f}")
                # 非数值保留原值
                result_df.loc[~is_numeric, col] = data_frame.loc[~is_numeric, col]
            else:
                #logger.warning(f"    <telecode_mapping_and_multistage_threshold> 未找到列{col}的映射关系，将直接返回该列数据")
                result_df[col] = data_frame[col]

        #将空或无效数据替换为无数据
        result_df = result_df.replace(['nan', 'None', '', ' ', None], np.nan).fillna('无数据')
        return result_df
    
    except Exception as e:
        logger.exception(f"    <telecode_mapping_and_threshold> 遥测参数状态映射和阈值判断时出错，返回原值: {e}", exc_info=True)
        return data_frame

def telecode_mapping_and_threshold(data_frame: pd.DataFrame, telecode_to_cn: Dict[str, str], translation: Dict[str, Any], thresholds: Dict[str, Any]) -> pd.DataFrame:
    try:
        # 1. 初始化结果 DataFrame
        result_df = pd.DataFrame("无数据", index=data_frame.index, columns=data_frame.columns)
        
        for col in data_frame.columns:
            col_data = data_frame[col]
            
            # 2. 状态映射逻辑 (Translation)
            if col in translation:
                mapping = translation[col]
                
                # --- 核心修改点 ---
                # 第一步：直接用原始数据 mapping（解决 "可用" -> "可用" 的问题）
                mapped_series = col_data.replace(mapping)
                
                # 第二步：尝试将未成功映射的值转为数值再映射一次（解决 "170" -> 170 -> "安全模式" 的问题）
                # 找出那些在 mapping 之后依然没变、且是数字外观的值
                numeric_attempt = pd.to_numeric(mapped_series, errors='coerce')
                # 只有转换成功的部分，再次应用 mapping
                final_series = numeric_attempt.replace(mapping)
                
                # 第三步：合并结果。如果 final_series 有值（数值映射成功），用它的；
                # 否则用 mapped_series 的（原始字符串映射成功）；如果都失败，填“无数据”
                result_df[col] = final_series.fillna(mapped_series).fillna("无数据")
                continue 

            # 3. 阈值判断 (Thresholds)
            cn_name = telecode_to_cn.get(col, "")
            if cn_name in thresholds:
                # --- 修改点：从字典中正确提取数值 ---
                thresh_config = thresholds[cn_name]
                min_val = thresh_config.get('min')
                max_val = thresh_config.get('max')
                
                # 阈值判断必须转为数值
                numeric_series = pd.to_numeric(col_data, errors='coerce')
                
                result_df[col] = np.where(
                    numeric_series.isna(), "无数据",
                    np.where(numeric_series < min_val, "低于阈值",
                    np.where(numeric_series > max_val, "高于阈值", "正常"))
                )
                continue

            # 4. 默认保留原样
            result_df[col] = col_data

        return result_df

    except Exception as e:
        logger.exception(f"遥测参数状态映射和阈值判断时出错: {e}")
        return data_frame

class SatelliteEnergyModel:
    def __init__(self, battery_cfg: Dict, solar_cfg: Dict, consumption_cfg: Dict, soc_csv_path: Optional[str] = None):
        """
        初始化卫星能源模型
        """
        # 1. 电池参数
        self.C_NOM = battery_cfg.get('capacity_ah', 65.01)
        self.V_NOM = battery_cfg.get('voltage_nominal', 29.2)
        self.SAFE_SOC_THRESHOLD = battery_cfg.get('safe_soc_threshold', 0.4)
        self.CHARGE_EFFICIENCY = 0.95
        
        # 2. 太阳阵参数
        self.P_MAX_SA = solar_cfg.get('p_max_static', 600.0)
        self.SA_EFFICIENCY = solar_cfg.get('efficiency_factor', 0.96)
        
        # 3. 功耗参数 (包含各种 work 类型的功率值)
        self.BASE_LOAD = consumption_cfg.get('base_load_work', 176.0)
        self.TASK_POWER_MAP = consumption_cfg
        
        # 4. 初始化 SoC 电压查表
        self._init_soc_lookup_table(soc_csv_path)

    def _init_soc_lookup_table(self, csv_path: Optional[str]):
        # [保持不变] 包含内建数据和CSV读取逻辑
        self.volt_array = np.array([22.82, 23.9, 24.49, 25.01, 25.65, 26.32, 26.9, 27.6, 28.23, 29.31])
        self.soc_array = np.array([0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0])

    def estimate_current_soc(self, df_history: pd.DataFrame, voltage_col: str = 'v_bat') -> float:
        # [保持不变] 基于插值的 SoC 估算
        if df_history.empty or voltage_col not in df_history.columns:
            return 0.8
        latest_voltage = df_history[voltage_col].dropna().iloc[-1]
        return float(np.interp(latest_voltage, self.volt_array, self.soc_array))

    def predict_energy_balance(self, 
                               current_soc: float, 
                               mission_plan: Dict[Union[int, str], Dict], 
                               orbit_info: Dict) -> Dict[str, Any]:
        """
        按照 mission_plan 中 time_lasting 定义的区域顺序执行逐分钟仿真
        time_lasting: [zone_duration, ...]  负值=日食区, 正值=光照区
        每区任务并行执行，逐分钟迭代确保 min_soc 捕获任一时刻的最低点
        """
        battery_total_wh = self.C_NOM * self.V_NOM
        iter_soc = current_soc
        min_soc_reached = current_soc
        
        # 逐分钟时间线
        soc_timeline = [current_soc]
        time_labels = [0]
        current_rel_min = 0
        
        orbit_history = []
        
        sorted_orbits = sorted(mission_plan.keys(), key=lambda x: int(x))
        for orb_id in sorted_orbits:
            orbit_data = mission_plan[orb_id]
            time_lasting = orbit_data.get('time_lasting', [])
            
            orbit_event_log = {}
            for zone_duration in time_lasting:
                zone_key = str(zone_duration)
                tasks = orbit_data.get(zone_key, {})
                zone_time = abs(zone_duration)
                is_sunlight = zone_duration > 0
                
                # 逐分钟仿真 (每分更新 SoC，捕获真正的低点)
                for m in range(int(zone_time)):
                    p_in = 0.0
                    if is_sunlight:
                        p_in = self.P_MAX_SA * self.SA_EFFICIENCY * self.CHARGE_EFFICIENCY
                    
                    p_out = self.BASE_LOAD
                    for t_type, t_duration in tasks.items():
                        if m < t_duration:
                            p_out += self.TASK_POWER_MAP.get(t_type, 0)
                    
                    net_energy_min = (p_in - p_out) / 60.0  # Wh per minute
                    iter_soc += net_energy_min / battery_total_wh
                    iter_soc = min(1.0, max(0.0, iter_soc))
                    
                    min_soc_reached = min(min_soc_reached, iter_soc)
                    
                    soc_timeline.append(round(iter_soc, 6))
                    current_rel_min += 1
                    time_labels.append(current_rel_min)
                
                # 记录每个区域结束时的 SoC
                orbit_event_log[zone_key] = round(iter_soc, 4)
            
            orbit_history.append({
                "orbit": orb_id,
                "event_log": orbit_event_log,
                "final_soc": round(iter_soc, 4)
            })

        return {
            "initial_soc": round(current_soc, 4),
            "final_soc": round(iter_soc, 4),
            "min_soc_during_mission": round(min_soc_reached, 4),
            "risk_level": "正常" if min_soc_reached >= self.SAFE_SOC_THRESHOLD else "危险",
            "orbit_details": orbit_history,
            "suggestion": self._generate_suggestion(min_soc_reached >= self.SAFE_SOC_THRESHOLD, iter_soc, current_soc, min_soc_reached),
            # 附加逐分钟时间线 (供 predict_soc_timeline 及直接绘图使用)
            "times": time_labels,
            "soc_values": soc_timeline,
        }

    def _calc_phase_metrics(self, tasks: Dict[str, float], zone_duration: float):
        """计算某一区域的总能耗(Wh)，任务在该区内并行执行
        
        Args:
            tasks: 该区内执行的任务字典 {task_type: duration_minutes}
            zone_duration: 该区域的持续时长(分钟)
        """
        energy_wh = 0.0
        for t_type, duration in tasks.items():
            power = self.TASK_POWER_MAP.get(t_type, self.BASE_LOAD)
            actual_duration = min(duration, zone_duration)
            energy_wh += power * (actual_duration / 60.0)
        return energy_wh

    def _generate_suggestion(self, is_safe, final, initial, minimum) -> str:
        if not is_safe:
            return f"能源告警：预测到最低 SoC ({minimum:.1%}) 将跌破安全阈值 ({self.SAFE_SOC_THRESHOLD:.1%})。请减少阴影期大功耗任务。"
        if final < initial:
            return f"警告：仿真结束电量 ({final:.1%}) 低于初始电量，存在能源长期亏空趋势。"
        return "能源状态良好，任务计划安全。"
    def predict_soc_timeline(self, 
                             current_soc: float, 
                             mission_plan: Dict[Union[int, str], Dict], 
                             orbit_info: Dict) -> Dict[str, Any]:
        """便捷包装器：复用 predict_energy_balance 的逐分钟仿真结果，返回精简的时间线数据"""
        result = self.predict_energy_balance(current_soc, mission_plan, orbit_info)
        return {
            "times": result["times"],
            "soc_values": result["soc_values"],
            "final_soc": result["final_soc"],
            "min_soc": result["min_soc_during_mission"]
        }
if __name__ == '__main__':
    print("")
    # configs = load_data("/data/llm/Embodied_AI_Sat/src/satellite_autonomy/scripts/configs/dev/configs_q11_PCDU_status_current.yaml")
    # log_dir = Path(configs.get("yc_path", ""))
    # # input_time = {'start_time': '2025-06-13', 'end_time': '2025-07-24'}
    # input_time = {'target_time': datetime.now().replace(microsecond=0).isoformat()}
    
    
    # knowledge = {k: v for k, v in configs.items() if k in {"apid_info", "ic_module", "module_info", "translation"}}
    # kwargs = {
    #     "configs": configs,
    #     "knowledge": knowledge
    # }
    
    # # log_data = get_current_system_status(log_dir, input_time, **kwargs)
    # log_data = check_PCDU_status(log_dir, input_time, **kwargs)
    
    # print(log_data)
    # test_solar_array_assessment()
    

#     from utils.text_utils import resolve_config_paths
#     from utils.logger_utils import setup_logging
#     configs = load_data("/data/llm/Embodied_AI_Sat/src/satellite_autonomy/scripts/configs/dev/configs_q11_PCDU_status_sequence.yaml")
#     resolve_config_paths(configs, base_dir=BASE_DIR)
#     setup_logging(verbose_level=1)
#     log_dir = Path(configs.get("yc_path", ""))
#     input_time = {'start_time': '2025-11-05T00:00:00', 'end_time': '2025-11-05T23:59:59'}
#     # input_time = {'target_time': datetime.now().replace(microsecond=0).isoformat()}
#     # input_time = {'target_time': "2025-10-21T00:00:02"}
    
    
#     kwargs = {
#         "PCDU_configs": {k:v for k, v in configs.items() 
#             if k in {"apid_info", "check_PCDU_status", "module_info", "shunt_level_vs_voltage_table1", "shunt_level_vs_voltage_table2", "voltage_setting",
#                      "warning_threshold", "error_threshold"}}
#     }
#     return log_data
# 配置数据字典

    # 修改后的 mission_plan：按轨道和光照阶段划分
    mission_plan = {
        1: {
            "time_lasting": [-20,57,-15],
            "-20": {
                "load_work": 20,   # 第1轨阴影期执行 load_work 20分钟
                "laser_work": 20
            },
            "57": {
                "load_work": 10,   # 第1轨阴影期执行 load_work 20分钟
                "laser_work": 10
            },
            "-15": {
                "laser_work": 15,
                "load_work": 15 # 第1轨光照期执行 laser_work 45分钟
            },
        },
        2: {
            "time_lasting": [-20,57,-15],
            "-20": {},
            "57": {
                "track_ctrl_work": 15,
                "load_work": 20 # 第2轨阴影期执行轨道控制
            },   # 第2轨光照期仅基础负载充电
            "-15": {},

        }
    }
    orbit_info = {"period_min": 92, "eclipse_ratio": 0.38}
    battery_cfg = {
        "capacity_ah": 65.01,
        "voltage_nominal": 29.2,
        "charge_full_voltage": 29.2,
        "min_charge_current": 0.2,
        "safe_soc_threshold": 0.4
    }
    solar_cfg = {"p_max_static": 768.0, "efficiency_factor": 0.96}
    consumption_cfg = {
        "base_load_work": 176.0,
        "load_work": 420.0,
        "laser_work": 231.0,
        "db_laser_work": 286.0,
        "track_ctrl_work": 592.0
    }

    # 1. 实例化模型
    # 实际部署时可以将 csv_path 设置为 "${ROOT_DIR}/src/satellite_autonomy/scripts/knowledge/volt_capacity_santi_v0.csv"
    model = SatelliteEnergyModel(battery_cfg, solar_cfg, consumption_cfg, soc_csv_path=None)

    # 2. 模拟从 get_df_data 获取的遥测数据
    # 假设此时智能体查询到当前端电压为 26.5V
    mock_telemetry_df = pd.DataFrame({"v_bat": [26.0, 26.3, 26.0]})
    
    # 3. 估算当前 SoC
    curr_soc = model.estimate_current_soc(mock_telemetry_df, voltage_col='v_bat')
    print(f"查表估算的当前 SoC: {curr_soc:.2%}")

    # 4. 预测未来 1 轨的能源平衡
    result = model.predict_energy_balance(curr_soc, mission_plan, orbit_info)
    print("分析结果:", result)

        # 假设已经定义了 model, mission_plan, orbit_info
    res = model.predict_soc_timeline(curr_soc, mission_plan, orbit_info)

    plt.figure(figsize=(10, 5))
    plt.plot(res['times'], [s * 100 for s in res['soc_values']], label='SoC %', color='b')
    plt.axhline(y=battery_cfg['safe_soc_threshold']*100, color='r', linestyle='--', label='Safe Threshold')

    plt.title('Satellite SoC Prediction (Minute-by-Minute)')
    plt.xlabel('Time (minutes)')
    plt.ylabel('SoC (%)')
    plt.grid(True, alpha=0.3)
    plt.legend()
    plt.savefig("soc_prediction.png", dpi=300)
    plt.show()
