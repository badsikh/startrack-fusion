# Author: Huangyk
"""
卫星系统状态信息获取工具模块

该模块提供了从CSV格式遥测数据中获取系统状态信息的工具函数，
包括当前状态、历史状态和历史时段状态的查询功能。

主要功能:
- get_current_system_status: 获取当前时刻系统状态信息(Q01)
- get_previous_system_status: 获取历史时刻系统状态信息(Q02)
- get_previous_system_status_time_range: 获取历史时间段内系统状态信息(Q03)
- get_system_error: 获取系统错误信息
"""

from collections import defaultdict
from copy import deepcopy
import re
import sys
from pathlib import Path

from matplotlib import pyplot as plt
import pandas as pd
BASE_DIR = Path(__file__).resolve().parent.parent
import numpy as np

sys.path.append(str(BASE_DIR))

from utils.text_utils import load_data, safe_get, recursive_get
from utils.read_utils import  find_closes_row_in_df, parse_telecode_to_cn, get_df_data,get_apid_in_query, get_module_in_query
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Union, Tuple 
from utils.extra_models import power_state_statistics, translation_judge
import psutil
import logging
import re
import json
import os
from collections import OrderedDict
logger = logging.getLogger(__name__)


def get_current_system_status(log_dir: Union[str, Path], input_time: Dict[str, Any], **kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """
    Q01 获取当前时刻系统状态信息
    
    该函数用于查询指定时间点的卫星系统状态信息，从遥测数据中提取当前时刻的各项系统参数值。
    
    参数:
        log_dir (Union[str, Path]): 遥测日志文件所在的目录路径
        input_time (Dict[str, Any]): 包含目标时间信息的字典，格式为 {"target_time": "YYYY-MM-DDTHH:MM:SS"}
        **kwargs (Any): 其他关键字参数
        
    返回:
        Dict[str, Any]: 包含当前系统状态信息的字典，格式为:
            {
                "当前时刻系统参数数值": {
                    "参数中文名称1": 参数值1,
                    "参数中文名称2": 参数值2,
                    ...
                },
                "timestamp": "YYYY-MM-DDTHH:MM:SS"
            }
            
    异常:
        FileNotFoundError: 当找不到接近目标时间的遥测文件时抛出
        
    示例:
        >>> input_time = {"target_time": "2025-10-09T12:00:00"}
        >>> result = get_current_system_status(log_dir, input_time, ic_configs=ic_configs)
    """
    try:
        logger.info("    <get_current_system_status>进行当前系统数据查询")
        log_dir = Path(log_dir)  # str变为Path
        # 读取配置文件中的智算机参数信息
        # ic_configs = kwargs.get('ic_configs', {})
        # ic_module : List[str] = ic_configs.get("ic_module", [])

        tele_code_mapping = {}
        for apid, apid_data in kwargs.get("apid_info", {}).items():
            for chinese_name, tele_code in apid_data.items():
                if tele_code in tele_code_mapping:
                    logger.warning(f"    <get_current_system_status>发现重复的tele_code: {tele_code}，原chinese_name: {tele_code_mapping[tele_code]}，新chinese_name: {chinese_name}")
                tele_code_mapping[tele_code] = chinese_name

        #apid信息
        apid_info = kwargs.get('apid_info', None)
        logger.debug(f"    <get_current_status>读取的能源知识库内容: {apid_info}", exc_info=True)
        log_data = {}
        target_time = input_time.get("target_time")
        if target_time is None:
            logger.warning(f"    <get_previous_temperature_status>input_time中未找到'target_time'键，尝试从字典中提取第一个值")
            target_time = next(iter(input_time.values())) 
        log_dir = Path(log_dir)
        # query中是否有apid信息
        apid = list(apid_info.keys())
        apid = get_apid_in_query(kwargs.get('user_query', None),apid)
        # 能源模块信息
        module_info = kwargs.get('module_info', None)
        if module_info is None:
            logger.error("    <get_previous_temperature_status> 错误: module_info为None")
            return {"错误": "获取历史时间内热控状态信息时出错: module_info为None"}
        logger.debug(f"    <get_previous_status>读取的能源知识库内容: {module_info}", exc_info=True)
        #获取用户需要查询的能源模块名称
        focus_module = get_module_in_query(kwargs.get('user_query', None), module_info, apid_info)
        focus_parameters = []
        for name in focus_module:
            module_values = list(focus_module[name].values())
            focus_parameters.extend(module_values) 
        df = get_df_data(log_dir, input_time, kwargs, focus_parameters,soft = False)
        
        # # 读取CSV文件
        # df_ = read_multiple_csv(filepath, verbose=True)
        if df.empty:
            return {"智算机参数": "数据缺失，未能获取到当前系统参数信息"}
        # # 基于focus_parameters对df_进行列筛选
        # df__ = safe_select_columns(df_,focus_parameters)
        closest_row = find_closes_row_in_df(df, target_time)
        telecode_to_cn = parse_telecode_to_cn(kwargs.get('apid_info', {}))
        mapping_result_df = translation_judge(closest_row.to_frame().T, telecode_to_cn, kwargs.get('translation',{}), kwargs.get('bin_thresholds',{}),kwargs.get('thresholds',{}))
        mapping_result_df = mapping_result_df.rename(columns=tele_code_mapping)
        rs_data = mapping_result_df.to_dict(orient='records')[0]
        # rs_data = {}                           
                
        
        log_data = {"当前时刻系统参数数值": rs_data, "timestamp": closest_row['timestamp']}
        logger.info(f"    <get_current_system_status>当前系统数据：{str(log_data)[:100]}...")
        return log_data
    except Exception as e:
        logger.exception(f"    <get_current_system_status> ❌ 获取当前系统数据失败: {e}", exc_info=True)
        return {"当前时刻系统参数数值": "数据缺失", "timestamp": None}

def get_previous_system_status(log_dir: Union[str, Path], input_time: Dict[str, Any], **kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """
    Q02 获取历史时刻系统状态信息
    
    该函数用于查询指定历史时间点的卫星系统状态信息，从遥测数据中提取历史时刻的各项系统参数值。
    
    参数:
        log_dir (Union[str, Path]): 遥测日志文件所在的目录路径
        input_time (Dict[str, Any]): 包含目标时间信息的字典，格式为 {"target_time": "YYYY-MM-DDTHH:MM:SS"}
        **kwargs (Dict[str, Any]): 其他关键字参数
        
    返回:
        Dict[str, Any]: 包含历史时刻系统状态信息的字典，格式为:
            {
                "历史时刻系统参数数值": {
                    "参数中文名称1": 参数值1,
                    "参数中文名称2": 参数值2,
                    ...
                },
                "timestamp": "YYYY-MM-DDTHH:MM:SS"
            }
            
    异常:
        FileNotFoundError: 当找不到接近目标时间的遥测文件时抛出
        
    示例:
        >>> input_time = {"target_time": "2025-10-09T12:00:00"}
        >>> result = get_previous_system_status(log_dir, input_time, ic_configs=ic_configs)
    """
    try:
        logger.info("    <get_previous_system_status>进行历史系统数据查询")
        log_dir = Path(log_dir)  # str变为Path
        # 读取配置文件中的智算机参数信息
        # ic_configs = kwargs.get('ic_configs', {})
        # ic_module : List[str] = ic_configs.get("ic_module", [])
        log_data = {}
        target_time = input_time.get("target_time", datetime.now().replace(microsecond=0).isoformat())
        
        # apid_info结构为 {apid: {chinese_name: tele_code}}
        tele_code_mapping = {}
        for apid, apid_data in kwargs.get("apid_info", {}).items():
            for chinese_name, tele_code in apid_data.items():
                if tele_code in tele_code_mapping:
                    logger.warning(f"发现重复的tele_code: {tele_code}，原chinese_name: {tele_code_mapping[tele_code]}，新chinese_name: {chinese_name}")
                tele_code_mapping[tele_code] = chinese_name

        #apid信息
        apid_info = kwargs.get('apid_info', None)
        logger.debug(f"    <get_current_status>读取的能源知识库内容: {apid_info}", exc_info=True)
        target_time = input_time.get("target_time")
        log_dir = Path(log_dir)
        
        # 能源模块信息
        module_info = kwargs.get('module_info', None)
        logger.debug(f"    <get_previous_status>读取的能源知识库内容: {module_info}", exc_info=True)
        #获取用户需要查询的能源模块名称
        focus_module = get_module_in_query(kwargs.get('user_query', None), module_info, apid_info)
        # # 基于apid去找csv文件
        focus_parameters = []
        for name in focus_module:
            module_values = list(focus_module[name].values())
            focus_parameters.extend(module_values)         

        df = get_df_data(log_dir, input_time, kwargs, focus_parameters,soft = False)
        # # 读取CSV文件
        # df_ = read_multiple_csv(filepath, verbose=True)
        if df.empty:
            return {"智算机参数": "数据缺失，未能获取到历史系统参数信息"}

        # # 基于focus_parameters对df_进行列筛选
        # df = safe_select_columns(df_,focus_parameters)

        closest_row = find_closes_row_in_df(df, target_time)
        telecode_to_cn = parse_telecode_to_cn(kwargs.get('apid_info', {}))
        mapping_result_df = translation_judge(closest_row.to_frame().T, telecode_to_cn, kwargs.get('translation',{}), kwargs.get('bin_thresholds',{}),kwargs.get('thresholds',{}))
        mapping_result_df = mapping_result_df.rename(columns=tele_code_mapping)
        rs_data = mapping_result_df.to_dict(orient='records')[0]
        log_data = {"历史时刻系统参数数值": rs_data, "timestamp": closest_row['timestamp']}
        logger.info(f"    <get_previous_system_status>历史系统数据：{str(log_data)[:100]}...")
        return log_data
    except Exception as e:
        logger.exception(f"    <get_previous_system_status> ❌ 获取历史系统数据失败: {e}", exc_info=True)
        return {"历史时刻系统参数数值": "数据缺失", "timestamp": None}

def get_system_status(log_dir: Union[str, Path], input_time: Dict[str, Any], regular=False, **kwargs: Dict[str, Any])-> Dict[str, Any]:
    """
    Q00
    获取卫星系统状态信息（支持特定时刻查询、历史时段统计及阈值异常检测）

    该函数整合了 Q01/Q02/Q03 需求，通过解析遥测数据返回系统模块（如cpu、GPU、内存）的状态。
        支持两种模式：
        1. 瞬时模式：根据 target_time 匹配最近的一行数据。
        2. 统计模式：对一段时间内的数据进行信息统计。
    参数：
        log_dir (Union[str, Path]): 遥测日志文件所在的目录路径。
        input_time (Dict[str, Any]): 时间参数字典。
                包含 'target_time' (str): 目标时刻，若存在则执行时刻查询。
            或者包含 'start_time'/'end_time' (str): 若存在则执行时段数据查询。
        **kwargs (Dict[str, Any]): 其他配置参数
    返回:
        Dict[str, Any]: 系统状态统计信息的字典
            - 时刻模式返回: {"该时刻系统参数数值": Dict[name, val], "timestamp": str}
            - 统计模式返回: {
                "异常统计" Dict[str, Any]: 异常信息的统计,
                "异常详情" Dict[str, Any]: 异常详细信息,
                "统计详情" Dict[str, Any]: 所有参数详细的统计信息,
                "时间": Dict[str, Any],
                "数据长度" int: 获取的数据的长度,
                "其他信息" str: 额外信息
            }
            - 错误返回: {"错误": "原因描述"}
    Author: meizhm
    """
    import time
    start_time_total = time.time()
    time_stats = {}

    try:
        logger.info("    <get_system_status>进行系统数据查询")
        # 统计 get_df_data 执行时间
        start_time = time.time()
        focus_parameters = []
        df = get_df_data(log_dir, input_time, kwargs, focus_parameters, soft = False)
        time_stats['get_df_data'] = round(time.time() - start_time, 3)
        # 初始化结果
        diagnosis_results = {
            "异常统计": {},
            "异常详情": {},
            "统计详情": {},
            "数据时间": input_time,
            "数据长度": len(df),
            "其他信息": '没有找到数据'
        }
        if df.empty:
            logger.warning("    <get_system_status>没有找到数据")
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

        time_min = df['timestamp'].min()
        time_max = df['timestamp'].max()
        if time_min == time_max:
            diagnosis_results["数据时间"] = time_min
        else:
            diagnosis_results["数据时间"] = {"开始时间": time_min, "结束时间": time_max}

        #print(f"df所有列的类型为：{df.dtypes}")
        key_word = '野值'
        telecode_to_cn = parse_telecode_to_cn(kwargs.get('apid_info', {}))
        # 统计 translation_judge 执行时间
        start_time = time.time()

        mapping_result_df = translation_judge(df, telecode_to_cn, kwargs.get('translation',{}), kwargs.get('bin_thresholds',{}), kwargs.get('thresholds',{}), key_word)
        time_stats['translation_judge'] = round(time.time() - start_time, 3)

        # 进行状态统计
        # 统计 power_state_statistics 执行时间
        start_time = time.time()
        # statistic_results = power_state_statistics(mapping_result_df, telecode_to_cn, key_word)
        statistic_results = power_state_statistics(mapping_result_df, telecode_to_cn, key_word, kwargs.get('module_info', {}))
        time_stats['power_state_statistics'] = round(time.time() - start_time, 3)

        statistics = statistic_results.get('statistics', {})
        abnormal = statistic_results.get('abnormal', {})
        abnormal_statistics = statistic_results.get('abnormal_statistics', {})
        if abnormal_statistics == {}:
            logger.info("   <get_system_status>未发现异常数据")
            abnormal_statistics = {"异常数据": 0}
            diagnosis_results.update({
            '异常统计': abnormal_statistics,
            '异常详情': abnormal,
            '统计详情': statistics,
            "数据长度": len(mapping_result_df),
            "其他信息": '未发生错误'
        })
        diagnosis_results.update({
            '异常统计': abnormal_statistics,
            '异常详情': abnormal,
            '统计详情': statistics,
            "数据长度": len(mapping_result_df),
            "其他信息": '无'
        })
        # 计算总执行时间
        time_stats['total'] = round(time.time() - start_time_total, 3)
        logger.info(f"    <get_system_status>系统数据处理完成，共处理 {len(mapping_result_df)} 条记录")
        logger.info(f"    <get_system_status>执行时间统计 - get_df_data: {time_stats['get_df_data']}s, "
                   f"translation_judge: {time_stats['translation_judge']}s, "
                   f"power_state_statistics: {time_stats['power_state_statistics']}s, "
                   f"总时间: {time_stats['total']}s")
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
        logger.error(f"    <get_system_status> ❌ 获取历史系统状态失败: {e}", exc_info=True)
        return {
            "key_parameters": {
                "异常统计": {},
                "其他信息": f"工具调用出错，错误信息为{e}"
            },
            "full_data": {}
        }


def get_previous_system_status_time_range(log_dir: Union[str, Path], input_time: Dict[str, Any], regular=False, **kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """
    Q03 获取历史时间段内系统状态信息
    
    该函数用于查询指定历史时间段内的卫星系统状态信息，对时间段内的数据进行统计分析，
    包括各状态出现次数、百分比、最新状态等信息。
    
    参数:
        log_dir (Union[str, Path]): 遥测日志文件所在的目录路径
        input_time (Dict[str, Any]): 包含起止时间信息的字典，格式为 {"start_time": "YYYY-MM-DDTHH:MM:SS", "end_time": "YYYY-MM-DDTHH:MM:SS"}
        **kwargs (Dict[str, Any]): 其他关键字参数
        
    返回:
        Dict[str, Any]: 包含历史时段系统状态统计信息的字典
        
    示例:
        >>> input_time = {"start_time": "2025-10-07T12:00:00", "end_time": "2025-10-08T12:00:00"}
        >>> result = get_previous_system_status_time_range(log_dir, input_time)
    """
    try:
        logger.info("    <get_previous_system_status_time_range>进行历史系统数据查询")
        focus_parameters = []
        df = get_df_data(log_dir, input_time, kwargs, focus_parameters, soft = False)
        # 初始化结果
        diagnosis_results = {
            "异常统计": {},
            "异常详情": {},
            "统计详情": {},
            "start_time": input_time.get("start_time", ""),
            "end_time": input_time.get("end_time", ""),
            "数据长度": len(df),
            "其他信息": '没有找到数据'
        }
        if df.empty:
            logger.warning("    <get_previous_system_status_time_range>没有找到数据")
            return diagnosis_results
        #print(f"df所有列的类型为：{df.dtypes}")
        key_word = '野值'
        telecode_to_cn = parse_telecode_to_cn(kwargs.get('apid_info', {}))
        # 进行状态映射
        # mapping_result_df_ = telecode_mapping_and_multistage_threshold(df, kwargs['translation'], kwargs['bin_thresholds'], key_word)
        mapping_result_df = translation_judge(df, telecode_to_cn, kwargs.get('translation',{}), kwargs.get('bin_thresholds',{}), kwargs.get('thresholds',{}), key_word)
        
        # 进行状态统计
        statistic_results = power_state_statistics(mapping_result_df, telecode_to_cn, key_word)
        statistics = statistic_results.get('statistics', {})
        abnormal = statistic_results.get('abnormal', {})
        abnormal_statistics = statistic_results.get('abnormal_statistics', {})
        # print(f"abnormal:{abnormal}")
        # print(f"statistics:{statistics}")
        if abnormal_statistics == {}:
            logger.info(f"  <get_previous_system_status_time_range>未发现异常数据")
            abnormal_statistics = {"异常数据": 0}
        diagnosis_results.update({
            '异常统计': abnormal_statistics,
            '异常详情': abnormal,
            '统计详情': statistics,
            "数据长度": len(mapping_result_df),
            "其他信息": '未发生错误'
        })
        logger.info(f"    <get_previous_system_status_time_range>历史时段系统数据处理完成，共处理 {len(mapping_result_df)} 条记录")
        return diagnosis_results
    except Exception as e:
        logger.error(f"    <get_previous_system_status_time_range> ❌ 获取历史系统状态失败: {e}", exc_info=True)
        return diagnosis_results.update({"其他信息": f"工具调用出错，错误信息为{e}"})

def get_system_error(log_dir: Union[str, Path], input_time: Dict[str, Any], **kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """
    Q04
    获取系统错误信息
    
    该函数通过分析指定日志目录中的遥测日志和子系统日志文件，提取系统错误信息并返回结构化数据。
    
    参数:
        log_dir (Union[str, Path]): 遥测日志文件所在的目录路径
        input_time (Dict[str, Any]): 包含目标时间信息的字典
        **kwargs (Any): 其他关键字参数
        
    返回:
        包含错误信息的字典，格式为:
        {
            'errors': [
                {
                    'raw_message': 原始错误消息,
                    'subsystem': 子系统名称
                },
                ...
            ]
        }
    """
    try:
        logger.info("    <get_system_error>进行系统故障查询")
        log_dir = Path(log_dir) 
        logger.info(f"    <get_system_error>日志路径：{log_dir}")
        
        result = {}
        return result
    except Exception as e:
        logger.exception(f"    <get_system_error> ❌ 获取系统错误信息失败: {e}", exc_info=True)
        return {"errors": {e}}

if __name__ == '__main__':
    #configs = load_data("/tianhui/Embodied_AI_Sat/src/satellite_autonomy/scripts/configs/dev-santi/configs_q03_system_status_sequence.yaml")
    configs = load_data("/data/meizhm/codes/Embodied_AI_Sat/src/satellite_autonomy/scripts/configs/dev-santi/configs_q03_system_status_sequence.yaml")
    #print(type(configs))
    #log_dir = Path(configs.get("yc_path", "").replace("${ROOT_DIR}", str(BASE_DIR.parent.parent.parent)))
    log_dir = Path(configs.get("yc_path"), "")
    
    
    input_time = {'start_time': '2025-08-18T12:00:00', 'end_time': '2026-01-20T12:00:00'}
    #input_time = {'target_time': datetime.now().replace(microsecond=0).isoformat()}    
    # input_time = {'target_time': "2025-10-09T12:00:00"}
    
    
    ic_configs = {k: v for k, v in configs.items() 
                                if k in {"apid_info",'user_query', "module_info", "translation", "thresholds"}}
    kwargs = {

        "ic_configs": ic_configs
    }
    
    #log_data = get_current_system_status(log_dir, input_time, **kwargs)
    # log_data = get_previous_system_status(log_dir, input_time, **kwargs)
    log_data = get_previous_system_status_time_range(log_dir, input_time, **kwargs)
    print(log_data)