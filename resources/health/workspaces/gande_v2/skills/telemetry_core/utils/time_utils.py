# Author: Huangyk

import logging
import re
from datetime import datetime, timedelta
from typing import Dict, Any, Optional

import json

logger = logging.getLogger(__name__)

# 中文数字映射
CHINESE_NUMBERS = {
    '零': 0, '一': 1, '二': 2, '两': 2, '三': 3, '四': 4, '五': 5, 
    '六': 6, '七': 7, '八': 8, '九': 9, '十': 10, '半': 0.5
}

# 正则表达式匹配规则字典
TIME_REGEX_PATTERNS = {
    "history_point": {
        "轨前": r'([^轨]*)轨前',
        "年前": r'([^年]*)年前',
        "月前": r'([^月]*)月前',
        "周前": r'([^周]*)周前',
        "天前": r'([^天]*)天前',
        "小时前": r'([^小]*)小时前',
        "分钟前": r'([^分]*)分钟前',
        "秒前": r'([^秒]*)秒前'
    },
    "history_range": {
        "轨内": r'([^轨]*)轨内',
        "年内": r'([^年]*)年内',
        "月内": r'([^月]*)月内',
        "周内": r'([^月]*)周内',
        "天内": r'([^天]*)天内',
        "小时内": r'([^小]*)小时内',
        "分钟内": r'([^分]*)分钟内',
        "秒内": r'([^秒]*)秒内'
    }
}

def parse_chinese_number(chinese_str: str) -> float:
    """
    解析中文数字字符串，如"两"、"三十"、"九十九"等
    
    该函数能够解析各种中文数字表达式，包括简单数字、复合数字和带小数的表达式。
    
    参数:
        chinese_str: 中文数字字符串
        
    返回:
        float: 对应的数字值
    """
    try:
        if not chinese_str:
            return 1  # 默认值
        
        # 如果是阿拉伯数字，直接转换
        if chinese_str.isdigit():
            return float(chinese_str)
        
        # 特殊处理"半"
        if chinese_str == "半":
            return 0.5
        
        # 处理包含"半"的复合表达式，如"两个半"
        if "个半" in chinese_str:
            parts = chinese_str.split("个半")
            if len(parts) == 2 and parts[0]:  # "两个半"的情况
                base_number = parse_chinese_number(parts[0])
                return base_number + 0.5
            elif len(parts) == 2 and not parts[0]:  # "个半"的情况
                return 0.5
        
        # 处理"两"和"二"
        if chinese_str in ["两", "二"]:
            return 2
        
        # 处理简单的中文数字
        if chinese_str in CHINESE_NUMBERS and chinese_str != '十':
            return float(CHINESE_NUMBERS[chinese_str])
        
        # 特殊处理"十"
        if chinese_str == "十":
            return 10
        
        # 处理如"十二"、"三十"等
        total = 0
        
        # 检查是否以"十"开头
        if chinese_str.startswith("十"):
            # "十"开头的情况，如"十三"
            total = 10
            if len(chinese_str) > 1:
                # 获取"十"后面的数字
                remainder = chinese_str[1:]
                if remainder in CHINESE_NUMBERS:
                    total += CHINESE_NUMBERS[remainder]
        elif "十" in chinese_str:
            # "十"在中间的情况，如"三十"、"三十五"
            parts = chinese_str.split("十")
            if len(parts) == 2:
                # 十位数
                if parts[0]:
                    if parts[0] in CHINESE_NUMBERS:
                        tens = CHINESE_NUMBERS[parts[0]]
                    else:
                        tens = 0
                else:
                    tens = 1  # "十"前面没有数字表示10
                
                # 个位数
                if parts[1]:
                    if parts[1] in CHINESE_NUMBERS:
                        units = CHINESE_NUMBERS[parts[1]]
                    else:
                        units = 0
                else:
                    units = 0  # "十"后面没有数字表示0
                
                total = tens * 10 + units
        else:
            # 没有"十"的情况，逐个数字相加
            for char in chinese_str:
                if char in CHINESE_NUMBERS:
                    total += CHINESE_NUMBERS[char]
        
        return float(total) if total > 0 else 1.0
    except Exception as e:
        logger.exception(f"    <parse_chinese_number>Error parsing Chinese number: {e}", exc_info=True)
        return 1.0

def _extract_complex_time_expression(time_expr: str, unit: str) -> Dict[str, float]:
    """
    从复杂时间表达式中提取多个时间单位的数值
    
    该函数用于解析包含多个时间单位的复杂时间表达式，如"三个月零十天"。
    
    参数:
        time_expr: 时间表达式
        unit: 主要时间单位（如"前"、"内"等）
        
    返回:
        Dict[str, float]: 包含各个时间单位数值的字典
    """
    try:
        # 查找单位的位置
        unit_pos = time_expr.find(unit)
        if unit_pos == -1:
            return {}
        
        # 提取单位前的部分
        before_unit = time_expr[:unit_pos]
        
        # 支持的时间单位
        time_units = ["年", "月", "周", "天", "小时", "分钟", "秒"]
        
        # 结果字典
        result = {}
        
        # 处理包含"零"的表达式，如"三个月零十天"
        if "零" in before_unit:
            parts = before_unit.split("零")
            for part in parts:
                for time_unit in time_units:
                    if time_unit in part:
                        # 提取数字部分
                        number_str = part.replace(time_unit, "")
                        if number_str:
                            result[time_unit] = parse_chinese_number(number_str)
                        break
        
        # 处理不包含"零"的表达式
        if not result:
            for time_unit in time_units:
                pattern = f'([^\\s{"".join(time_units)}]*){time_unit}'
                match = re.search(pattern, before_unit)
                if match:
                    number_str = match.group(1)
                    if number_str:
                        result[time_unit] = parse_chinese_number(number_str)
        
        return result
    except Exception as e:
        logger.exception(f"    <_extract_complex_time_expression>Error extracting complex time expression: {e}", exc_info=True)
        return {}

def _extract_number_before_unit(time_expr: str, unit: str) -> str:
    """
    从时间表达式中提取单位前的数字
    
    该函数用于从时间表达式中提取指定时间单位前的数字部分。
    
    参数:
        time_expr: 时间表达式
        unit: 时间单位（如"秒前"、"分钟前"等）
        
    返回:
        str: 提取到的数字字符串
    """
    try:
        # 查找单位的位置
        unit_pos = time_expr.find(unit)
        if unit_pos == -1:
            return ""
        
        # 提取单位前的部分
        before_unit = time_expr[:unit_pos]
        
        # 从后往前查找数字或中文数字
        # 先尝试匹配阿拉伯数字
        digit_match = re.search(r'(\d+)$', before_unit)
        if digit_match:
            return digit_match.group(1)
        
        # 检查是否包含"半"的表达式，如"两个半"
        if "个半" in before_unit:
            # 匹配"X个半"模式
            match = re.search(r'([零一二两三四五六七八九十]+)个半$', before_unit)
            if match:
                return match.group(1) + "个半"
        
        # 如果没有阿拉伯数字，尝试匹配中文数字
        # 查找可能的中文数字字符（支持复合数字如"三个"、"二十五"等）
        chinese_match = re.search(r'([零一二两三四五六七八九十][^月天小分秒轨年]*)?([零一二两三四五六七八九十]?十?[零一二两三四五六七八九十]?)$', before_unit)
        if chinese_match:
            # 返回匹配到的完整中文数字部分
            chinese_number = chinese_match.group(2)  # group(2)是主要数字部分
            if chinese_number:  # 确保不为空
                return chinese_number
        
        # 如果上述方法都不行，尝试更宽松的匹配
        chinese_chars = re.findall(r'[零一二两三四五六七八九十半]+', before_unit)
        if chinese_chars:
            return chinese_chars[-1]  # 返回最后一个匹配的中文数字
        
        return ""
    except Exception as e:
        logger.exception(f"    <_extract_number_before_unit>Error extracting number before unit: {e}", exc_info=True)
        return ""


def _parse_time_offset(time_expr: str, pattern_type: str, hours_per_orbit: float = 12.0) -> Dict[str, Any]:
    """
    解析时间偏移量
    
    该函数用于解析时间表达式中的时间偏移量，支持历史点查询和历史范围查询两种模式。
    
    参数:
        time_expr: 时间表达式
        pattern_type: 模式类型 ("history_point" 或 "history_range")
        hours_per_orbit: 每轨对应小时数，默认为12小时
        
    返回:
        Dict[str, Any]: 时间偏移量字典
    """
    try:
        offset = {"years": 0, "months": 0, "days": 0, "hours": 0, "minutes": 0, "seconds": 0}
        
        patterns = TIME_REGEX_PATTERNS.get(pattern_type, {})
        
        # 检查是否为复杂表达式（包含"零"或"半"）
        is_complex = "零" in time_expr
        
        if is_complex:
            # 处理复杂表达式
            for unit in patterns.keys():
                if unit in time_expr:
                    complex_values = _extract_complex_time_expression(time_expr, unit)
                    for time_unit, value in complex_values.items():
                        if time_unit == "年":
                            offset["years"] = value
                        elif time_unit == "月":
                            offset["months"] = value
                        elif time_unit == "周":
                            offset["days"] = value * 7
                        elif time_unit == "天":
                            offset["days"] = value
                        elif "小时" in time_unit:
                            offset["hours"] = value
                        elif "分钟" in time_unit:
                            offset["minutes"] = value
                        elif "秒" in time_unit:
                            offset["seconds"] = value
                    break
        else:
            # 处理简单表达式
            for unit, pattern in patterns.items():
                if unit in time_expr:
                    # 使用专门的函数提取单位前的数字
                    value_str = _extract_number_before_unit(time_expr, unit)
                    value = parse_chinese_number(value_str) if value_str else 1
                    
                    if unit == "轨前" or unit == "轨内":
                        hours = value * hours_per_orbit  # 使用传入的每轨小时数
                        offset["hours"] = hours
                    elif unit == "年前" or unit == "年内":
                        offset["years"] = value
                    elif unit == "月前" or unit == "月内":
                        offset["months"] = value
                    elif unit == "周前" or unit == "周内":
                        offset["days"] = value * 7
                    elif unit == "天前" or unit == "天内":
                        offset["days"] = value
                    elif unit == "小时前" or unit == "小时内":
                        offset["hours"] = value
                    elif unit == "分钟前" or unit == "分钟内":
                        offset["minutes"] = value
                    elif unit == "秒前" or unit == "秒内":
                        offset["seconds"] = value
        
        return offset
    except Exception as e:
        logger.exception(f"    <_parse_time_offset>Error parsing time offset: {e}", exc_info=True)
        return offset


def _analyse_time(user_query: str = None) -> bool:
    """
    分析用户查询中的时间信息格式。
    
    判断用户查询中是否包含标准时间格式（如"2025年10月01日0时0分0秒"、"2025-10-01T00:00:00"等）。
    如果包含标准时间格式则返回True，表示可以直接调用extract_time_info提取时间信息；
    否则返回False，表示需要调用LLM进行时间偏移量的提取后再调用convert_time_info来提取时间信息。
    
    Args:
        user_query (str): 用户查询字符串
        
    Returns:
        bool: 如果包含标准时间格式则返回True，否则返回False
    """
    try:
        # 检查是否包含标准时间格式:
        # 1. 基本日期格式 (YYYY-MM-DD 或 YYYY/MM/DD)
        # 2. ISO时间格式 (YYYY-MM-DDTHH:MM:SS)
        # 3. 中文时间格式 (YYYY年MM月DD日HH时mm分ss秒)
        # 4. 更宽松的ISO时间格式 (支持M/D/H/M/S非零填充，例如 2025-1-1T1:1:1)
        if (re.search(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}", user_query) or
            re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", user_query) or
            re.search(r"\d{4}年\d{1,2}月\d{1,2}日\d{1,2}时\d{1,2}分\d{1,2}秒", user_query) or
            re.search(r"\d{4}-\d{1,2}-\d{1,2}T\d{1,2}:\d{1,2}:\d{1,2}", user_query) or
            "长时序" in user_query or
            "常态化" in user_query or "实时" in user_query or "当前" in user_query or
            "现在" in user_query or "目前" in user_query or "轨" in user_query or
            "能源平衡" in user_query):
            return True
        else:
            return False
    except Exception as e:
        logger.exception(f"Error analyzing time in user query: {e}", exc_info=True)
        return False


def extract_time_info(user_query: str, orbit_duration: float = 12.0, **kwargs) -> Dict[str, Any]:
    """
    解析时间表达式，返回标准化的时间信息
    
    该函数能够解析各种形式的时间表达式，包括自然语言描述、ISO时间格式等，
    并将其转换为标准化的时间信息结构。
    
    参数:
        user_query: 包含时间表达式的用户查询，支持格式：
            - None或空字符串或'请帮我评估当前/现在的XX状态'：当前状态查询
            - '请帮我评估70秒前/两轨前/三个月前/...的XX状态'：历史时刻查询
            - '请帮我评估70秒内/两轨内/三个月内/...的XX状态'：历史时序查询
            - '请帮我对2025-07-24T14:44:10至14:45:10时间段内的xx状态进行评估'：历史时序查询
            - '请进行XX状态常态化评估'：常态化评估
        orbit_duration: 每轨对应小时数，默认为12小时
        
    返回:
        extracted_time_info: Dict[str, Any], 标准化的时间信息
    """
    try:
        # 判断查询类型
        if not user_query or user_query.strip() == "" or any(unit in user_query for unit in ["当前", "现在", "此刻", "目前", "最近", "最新", "平衡预测"]):
            query_type = "current"
        elif "常态化" in user_query:
            query_type = "regular"
        elif "长时序" in user_query:
            query_type = "long_sequence"
        elif any(unit in user_query for unit in ["内", "至", "过去"]) or ("T" in user_query and ":" in user_query and "至" in user_query):
            query_type = "history_range"
        else:
            query_type = "history_point"
        
        logger.info(f"    <extracted_time_info>提取的时间类型为: {query_type}")

        if query_type == "current":
            # 当前状态查询，返回默认偏移
            extracted_time_info = {"target_offset": {"years": 0, "months": 0, "days": 0, "hours": 0, "minutes": 0, "seconds": 0}}

        elif query_type == "history_point":
            # 解析历史时刻
            point_units = ["轨前", "年前", "月前", "周前", "天前", "小时前", "分钟前", "秒前"]
            if any(unit in user_query for unit in point_units):
                offset = _parse_time_offset(user_query, "history_point", orbit_duration)
                extracted_time_info = {"target_offset": offset}
            
            # 处理中文格式时间，如"2025年7月24日14时45分10秒"
            elif "年" in user_query and "月" in user_query and "日" in user_query:
                # 使用正则表达式提取年、月、日、时、分、秒
                pattern = r'(\d+)年(\d+)月(\d+)日(\d+)时(\d+)分(\d+)秒'
                match = re.search(pattern, user_query)
                if match:
                    year, month, day, hour, minute, second = map(int, match.groups())
                    iso_time = f"{year:04d}-{month:02d}-{day:02d}T{hour:02d}:{minute:02d}:{second:02d}"
                    extracted_time_info = {"target_time": iso_time}
            
            elif "T" in user_query and ":" in user_query:  # ISO格式时间
                # 验证时间格式
                try:
                    datetime.fromisoformat(user_query.replace('Z', '+00:00'))
                    extracted_time_info = {"target_time": user_query}
                except ValueError:
                    raise ValueError(f"    <extracted_time_info>无效的ISO时间格式: {user_query}")
                
        elif query_type == "history_range":
            # 解析时间范围
            if "内" in user_query:
                # 处理"xxx内"的表达式
                offset = _parse_time_offset(user_query, "history_range", orbit_duration)
                
                # 特殊处理轨内
                if "轨内" in user_query:
                    # 重新计算轨道时间
                    value_str = _extract_number_before_unit(user_query, "轨内")
                    orbits = parse_chinese_number(value_str) if value_str else 1
                    hours = orbits * orbit_duration  # 使用传入的每轨小时数
                    offset["hours"] = hours
                
                extracted_time_info = {
                    "start_offset": offset,
                    "end_offset": {"years": 0, "months": 0, "days": 0, "hours": 0, "minutes": 0, "seconds": 0}
                }

            # 处理中文时间范围表达式，如"2025年7月24日14时44分10秒至2025年7月24日14时45分10秒"
            elif "至" in user_query and ("年" in user_query and "月" in user_query and "日" in user_query):
                # 修改后的正则：时分秒变为可选 ((\d+)时(\d+)分(\d+)秒)?
                pattern = r'(\d+)年(\d+)月(\d+)日(?:(\d+)时)?(?:(\d+)分)?(?:(\d+)秒)?'
                matches = re.findall(pattern, user_query)
                
                if len(matches) >= 2:
                    time_parts = []
                    for m in matches[:2]:
                        y, m_month, d, h, m_min, s = m
                        # 如果没抓取到时分秒，默认为 00:00:00
                        h = h if h else "00"
                        m_min = m_min if m_min else "00"
                        s = s if s else "00"
                        time_parts.append(f"{int(y):04d}-{int(m_month):02d}-{int(d):02d}T{int(h):02d}:{int(m_min):02d}:{int(s):02d}")
                    
                    extracted_time_info = {
                        "start_time": time_parts[0],
                        "end_time": time_parts[1]
                    }
            
            # 处理时间范围表达式，如"2025-07-24T14:44:10至14:45:10"
            elif "至" in user_query or "-" in user_query:
                # 先尝试提取纯时间表达式部分（去除自然语言描述）
                # 查找类似 "YYYY-MM-DDTHH:MM:SS至YYYY-MM-DDTHH:MM:SS" 的模式
                iso_pattern = r'(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})[至\-](\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}|\d{2}:\d{2}:\d{2})'
                match = re.search(iso_pattern, user_query)
                
                if match:
                    start_time = match.group(1)
                    end_time = match.group(2)
                    
                    # 如果结束时间只有时间部分，则使用开始日期
                    if end_time.count(':') == 2 and 'T' not in end_time:
                        date_part = start_time.split('T')[0]
                        end_time = f"{date_part}T{end_time}"
                    
                    # 验证时间格式
                    try:
                        datetime.fromisoformat(start_time.replace('Z', '+00:00'))
                        datetime.fromisoformat(end_time.replace('Z', '+00:00'))
                        extracted_time_info = {
                            "start_time": start_time,
                            "end_time": end_time
                        }
                    except ValueError:
                        pass  # 如果解析失败，继续尝试其他格式
                
                # 简单处理包含明确时间范围的情况（原逻辑）
                times = re.split(r'[至\-]', user_query)
                if len(times) >= 2:
                    start_time = times[0].strip()
                    end_time = times[1].strip()
                    
                    # 如果开始时间包含非时间文本，尝试提取时间部分
                    if not re.match(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}', start_time):
                        # 尝试从开始时间中提取ISO时间格式
                        start_match = re.search(r'(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})', start_time)
                        if start_match:
                            start_time = start_match.group(1)
                    
                    # 如果结束时间包含非时间文本，尝试提取时间部分
                    if not re.match(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}', end_time):
                        # 尝试从结束时间中提取ISO时间格式
                        end_match = re.search(r'(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})', end_time)
                        if end_match:
                            end_time = end_match.group(1)
                    
                    # 验证时间格式
                    try:
                        datetime.fromisoformat(start_time.replace('Z', '+00:00'))
                        datetime.fromisoformat(end_time.replace('Z', '+00:00'))
                        extracted_time_info = {
                            "start_time": start_time,
                            "end_time": end_time
                        }
                    except ValueError:
                        raise ValueError(f"    <extracted_time_info>无效的时间范围格式: {user_query}")
                    
        elif query_type == "regular" or query_type == "long_sequence":
            if 'period' not in kwargs or not kwargs['period']:
                if query_type == "regular" :
                    period = ["monthly", 1]
                else:
                    period = ["monthly", 12]
                logger.warning(f"       <extract_time_info>评估未指定period，使用默认值: {period}", exc_info=True)
            else:
                period = kwargs['period']
            if period[0] == "monthly":
            # 常态化评估，返回六个月内时间
                extracted_time_info = {"start_offset": {"years": 0, "months": float(period[1]), "days": 0, "hours": 0, "minutes": 0, "seconds": 0},
                                   "end_offset": {"years": 0, "months": 0, "days": 0, "hours": 0, "minutes": 0, "seconds": 0}}
            elif period[0]  == "weekly":
                extracted_time_info = {"start_offset": {"years": 0, "months": 0, "days": 7*float(period[1]), "hours": 0, "minutes": 0, "seconds": 0},
                                   "end_offset": {"years": 0, "months": 0, "days": 0, "hours": 0, "minutes": 0, "seconds": 0}}
            elif period[0]  == "orbit":
                extracted_time_info = {"start_offset": {"years": 0, "months": 0, "days": 0, "hours": float(kwargs.get('orbit_duration', ""))*float(period[1]), "minutes": 0, "seconds": 0},
                                   "end_offset": {"years": 0, "months": 0, "days": 0, "hours": 0, "minutes": 0, "seconds": 0}}
            elif period[0]  == "dayly":
                extracted_time_info = {"start_offset": {"years": 0, "months": 0, "days": 1*float(period[1]), "hours": 0, "minutes": 0, "seconds": 0},
                                   "end_offset": {"years": 0, "months": 0, "days": 0, "hours": 0, "minutes": 0, "seconds": 0}}
            elif period[0]  == "hourly":
                extracted_time_info = {"start_offset": {"years": 0, "months": 0, "days": 0, "hours": 1*float(period[1]), "minutes": 0, "seconds": 0},
                                   "end_offset": {"years": 0, "months": 0, "days": 0, "hours": 0, "minutes": 0, "seconds": 0}}
            elif period[0]  == "minutely":
                extracted_time_info = {"start_offset": {"years": 0, "months": 0, "days": 0, "hours": 0, "minutes": 1*float(period[1]), "seconds": 0},
                                   "end_offset": {"years": 0, "months": 0, "days": 0, "hours": 0, "minutes": 0, "seconds": 0}}
            elif period[0]  == "secondly":
                extracted_time_info = {"start_offset": {"years": 0, "months": 0, "days": 0, "hours": 0, "minutes": 0, "seconds": 1*float(period[1])},
                                   "end_offset": {"years": 0, "months": 0, "days": 0, "hours": 0, "minutes": 0, "seconds": 0}}
                
        else:
            # 如果没有匹配任何条件，返回默认值
            extracted_time_info = {"target_offset": {"years": 0, "months": 0, "days": 0, "hours": 0, "minutes": 0, "seconds": 0}}
        logger.info(f"    <extracted_time_info>提取的时间信息: {extracted_time_info}")

        extracted_time_info = convert_time_info(extracted_time_info)
        return extracted_time_info
    except Exception as e:
        logger.exception(f"    <extracted_time_info>时间解析错误，无法解析时间表达式: {user_query}，返回当前时间及最近一轨时间段。\n{e}", exc_info=True)
        return {"target_time": datetime.now().isoformat(), "start_time": (datetime.now() - timedelta(hours=orbit_duration)).isoformat(), "end_time": datetime.now().isoformat()}


# 以下为将时间偏移量转换为具体时间点或时间段的函数

def calculate_time_points(params, base_time=None):
    """
    根据时间偏移参数计算目标时间点或时间段 
    
    该函数使用dateutil库根据时间偏移参数计算具体的时间点或时间段。
    
    参数：
    params : dict - 时间偏移参数（来自大模型提取结果）
    base_time : datetime - 可选的基础时间点 
    
    返回：
    dict - 包含格式化后的时间点或时间段（强制包含秒位）
    """
    # 设置基础时间为当前系统时间
    if not base_time:
        base_time = datetime.now().replace(microsecond=0)
    now = base_time ## datetime.now()  base_time
    
    try:
        from dateutil.relativedelta import relativedelta
        # 时间点计算 
        if "target_offset" in params:
            offset = params["target_offset"]   
            
            # 取绝对值，防止agent生成负数偏移
            offset = {k: abs(float(v)) for k, v in offset.items()}

            # 处理带小数的时间转换
            processed_offset = _process_fractional_time(offset)
            delta = relativedelta(
                years=processed_offset.get("years", 0),
                months=processed_offset.get("months", 0),
                days=processed_offset.get("days", 0),
                hours=processed_offset.get("hours", 0),
                minutes=processed_offset.get("minutes", 0),
                seconds=processed_offset.get("seconds", 0)
            )
            target_time = now - delta
            # 格式化为强制包含秒的字符串
            # return {"target_time": target_time.strftime("%Y-%m-%d  %H:%M:%S")}
            return {"target_time": target_time.isoformat()}
        
        # 时间段计算
        elif "start_offset" in params and "end_offset" in params:
            
            for key in params["start_offset"].keys():
                if params["start_offset"][key] < 0:
                    params["start_offset"][key] = abs(float(params["start_offset"][key]))
                    logger.warning(f"    <calculate_time_points>时间偏移量异常，已调整为正数，start_offset: {params['start_offset']}, end_offset: {params['end_offset']}", exc_info=True)
                    
                elif params["start_offset"][key] < params["end_offset"][key]:
                    params["start_offset"][key], params["end_offset"][key] = abs(float(params["end_offset"][key])), abs(float(params["start_offset"][key]))
                    logger.warning(f"    <calculate_time_points>时间偏移量异常，已交换start_offset和end_offset，start_offset: {params['start_offset']}, end_offset: {params['end_offset']}", exc_info=True)


            # 计算开始时间 
            start_processed_offset = _process_fractional_time(params["start_offset"])
            start_delta = relativedelta(
                years=start_processed_offset.get("years", 0),
                months=start_processed_offset.get("months", 0),
                days=start_processed_offset.get("days", 0),
                hours=start_processed_offset.get("hours", 0),
                minutes=start_processed_offset.get("minutes", 0),
                seconds=start_processed_offset.get("seconds", 0)
            )
            start_time = now - start_delta
            
            # 计算结束时间 
            end_processed_offset = _process_fractional_time(params["end_offset"])
            end_delta = relativedelta(
                years=end_processed_offset.get("years", 0),
                months=end_processed_offset.get("months", 0),
                days=end_processed_offset.get("days", 0),
                hours=end_processed_offset.get("hours", 0),
                minutes=end_processed_offset.get("minutes", 0),
                seconds=end_processed_offset.get("seconds", 0)
            )
            end_time = now - end_delta
            
            # 格式化为强制包含秒的字符串 
            return {
                "start_time": start_time.isoformat(),
                "end_time": end_time.isoformat(),
                # "time_range": (
                #     start_time.strftime("%Y-%m-%d  %H:%M:%S"),
                #     end_time.strftime("%Y-%m-%d  %H:%M:%S")
                # )
            }
        
        # 异常处理 
        return {"error": "        <calculate_time_points>Invalid time offset parameters"}
    except ImportError as e:
        logger.exception("    <calculate_time_points>Please install the 'python-dateutil' package to use this function.", exc_info=True)
        return {"error": "Please install the 'python-dateutil' package to use this function."}
    except Exception as e:
        logger.exception(f"    <calculate_time_points>Error calculating time points: {e}", exc_info=True)
        return {"error": f"Error calculating time points: {e}"}


def _process_fractional_time(offset):
    """
    处理带小数的时间偏移量，将其转换为整数形式
    
    该函数将带小数的时间偏移量转换为整数形式，通过将小数部分转换为更细粒度的时间单位来实现。
    
    Args:
        offset: 包含可能带小数的时间偏移量字典
        
    Returns:
        Dict: 转换后的时间偏移量字典，只包含整数
    """
    try:
        # 初始化结果字典
        result = {
            "years": 0,
            "months": 0,
            "days": 0,
            "hours": 0,
            "minutes": 0,
            "seconds": 0
        }
        
        # 处理年份（小数部分转为月份）
        years = offset.get("years", 0)
        if isinstance(years, float):
            result["years"] = int(years)
            # 剩余的小数部分转换为月份（1年=12月）
            months_from_years = (years - result["years"]) * 12
            result["months"] += int(months_from_years)
            # 如果月份也有小数，将小数部分继续转换为天数
            if months_from_years != int(months_from_years):
                days_from_months = (months_from_years - int(months_from_years)) * 30  # 近似每月30天
                days_from_months = (months_from_years - int(months_from_years)) * 30  # 近似每月30天
                result["days"] += int(days_from_months)
        else:
            result["years"] = years
        
        # 处理月份（小数部分转为天数）
        months = offset.get("months", 0) + result["months"]  # 加上从年份转换来的月份
        if isinstance(months, float):
            result["months"] = int(months)
            # 剩余的小数部分转换为天数（1月=30天，近似）
            days_from_months = (months - result["months"]) * 30
            result["days"] += int(days_from_months)
            # 如果天数也有小数，将小数部分继续转换为小时
            if days_from_months != int(days_from_months):
                hours_from_days = (days_from_months - int(days_from_months)) * 24  # 1天=24小时
                result["hours"] += int(hours_from_days)
        else:
            result["months"] = months
        
        # 处理天数（小数部分转为小时）
        days = offset.get("days", 0) + result["days"]  # 加上从月份转换来的天数
        if isinstance(days, float):
            result["days"] = int(days)
            # 剩余的小数部分转换为小时（1天=24小时）
            hours_from_days = (days - result["days"]) * 24
            result["hours"] += int(hours_from_days)
            # 如果小时也有小数，将小数部分继续转换为分钟
            if hours_from_days != int(hours_from_days):
                minutes_from_hours = (hours_from_days - int(hours_from_days)) * 60  # 1小时=60分钟
                result["minutes"] += int(minutes_from_hours)
        else:
            result["days"] = days
        
        # 处理小时（小数部分转为分钟）
        hours = offset.get("hours", 0) + result["hours"]  # 加上从天数转换来的小时
        if isinstance(hours, float):
            result["hours"] = int(hours)
            # 剩余的小数部分转换为分钟（1小时=60分钟）
            minutes_from_hours = (hours - result["hours"]) * 60
            result["minutes"] += int(minutes_from_hours)
            # 如果分钟也有小数，将小数部分继续转换为秒
            if minutes_from_hours != int(minutes_from_hours):
                seconds_from_minutes = (minutes_from_hours - int(minutes_from_hours)) * 60  # 1分钟=60秒
                result["seconds"] += int(seconds_from_minutes)
        else:
            result["hours"] = hours
        
        # 处理分钟（小数部分转为秒）
        minutes = offset.get("minutes", 0) + result["minutes"]  # 加上从小时转换来的分钟
        if isinstance(minutes, float):
            result["minutes"] = int(minutes)
            # 剩余的小数部分转换为秒（1分钟=60秒）
            seconds_from_minutes = (minutes - result["minutes"]) * 60
            result["seconds"] += int(seconds_from_minutes)
        else:
            result["minutes"] = minutes
        
        # 处理秒
        seconds = offset.get("seconds", 0) + result["seconds"]  # 加上从分钟转换来的秒
        result["seconds"] = int(seconds)  # 秒的小数部分被舍弃
        
        return result
    except Exception as e:
        logger.exception(f"    <_process_fractional_time>Error processing fractional time: {e}", exc_info=True)
        return {"error": f"Error processing fractional time: {e}"}

def convert_time_info(extracted_time_info) -> Dict[str, Any]:
    """
    解析并处理时间信息，将其转换为标准格式
    
    该函数将提取的时间信息转换为标准格式，便于后续处理和使用。
    
    Args:
        extracted_time_info: 提取的时间信息，可以是字符串或字典格式
        
    Returns:
        input_time: Dict[str, Any]: 标准化的时间信息字典，包含start_time、end_time或target_time等字段
    """
    if 'start_time' in extracted_time_info or 'target_time' in extracted_time_info:
        input_time = extracted_time_info  # 条件满足时赋值
    else:
        # 尝试从大模型输出中解析JSON
        try:
            if isinstance(extracted_time_info, str):
                # 提取第一个JSON对象 
                json_match = re.search(r'\{.*\}',  extracted_time_info, re.DOTALL)
                if json_match:
                    offsets = json.loads(json_match.group(0)) 
                else:
                    raise ValueError("    <convert_time_info>未找到JSON响应")
            elif isinstance(extracted_time_info, dict):
                offsets = extracted_time_info
            else:
                raise TypeError("    <convert_time_info>响应不是字符串或字典")
            
            # 健壮性处理：确保偏移对象完整 
            required_keys = ["months", "days", "hours", "minutes", "seconds"]
            
            # 处理时间段结构 
            if "start_offset" in offsets and "end_offset" in offsets:
                for offset_type in ["start_offset", "end_offset"]:
                    for key in required_keys:
                        offsets[offset_type].setdefault(key, 0)
            
            # 处理时间点结构 
            elif "target_offset" in offsets:
                for key in required_keys:
                    offsets["target_offset"].setdefault(key, 0)
            
            # 无效结构处理 
            else:
                logging.error(f"    <convert_time_info>无效的JSON结构: {offsets}")
                offsets = {"target_offset": {k:0 for k in required_keys}}  # 默认返回当前时间点 
        
        except Exception as e:
            logging.error(f"    <convert_time_info>解析失败: {e}, 原始输出: {extracted_time_info}")
            # 返回全0的默认结构 
            default_offset = {k:0 for k in required_keys}
            offsets = {"target_offset": default_offset}

        # 最终返回offsets到result_content
        base_time = datetime.now().replace(microsecond=0)
        input_time = calculate_time_points(offsets, base_time)
        logger.info(f"    <convert_time_info>计算的时间信息: {input_time}")
    return input_time

"""
时间工具模块 - 统一支持 UTC 时间管理
用于确保系统在容器中修改系统时间时保持时间逻辑的正确性

使用场景：
- 在 Docker 容器中修改系统时间进行测试
- 需要跨时区的时间追踪
- 确保分布式系统的时间一致性

best practice:
1. 所有时间操作使用本模块的函数
2. 所有时间字符串使用 ISO 8601 格式（带 Z 后缀表示 UTC）
3. 在时间比较和计算时使用 UTC datetime 对象
"""

from datetime import datetime, timezone, timedelta
from typing import Optional


def get_utc_now() -> datetime:
    """
    获取当前 UTC 时间（带时区信息）
    
    Returns:
        datetime: UTC 时间对象，包含 timezone.utc 信息
        
    Example:
        >>> now = get_utc_now()
        >>> print(now)
        2024-01-01 12:00:00+00:00
    """
    return datetime.now(timezone.utc)


def get_utc_timestamp(milliseconds: bool = True) -> str:
    """
    获取当前 UTC 时间戳字符串（UTC 标准格式，不带 Z 后缀）
    
    Args:
        milliseconds: 是否包含毫秒部分（默认 True）
        
    Returns:
        str: UTC 时间字符串（ISO 8601 格式但无 Z 后缀）
        
    Example:
        >>> ts = get_utc_timestamp()
        >>> print(ts)
        2024-01-01T12:00:00.000
        
        >>> ts_no_ms = get_utc_timestamp(milliseconds=False)
        >>> print(ts_no_ms)
        2024-01-01T12:00:00
    """
    now = datetime.now(timezone.utc)
    if milliseconds:
        return now.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3]
    else:
        return now.strftime("%Y-%m-%dT%H:%M:%S")


def get_utc_timestamp_no_t(milliseconds: bool = True) -> str:
    """
    获取当前 UTC 时间戳字符串（不含 T 分隔符，用空格代替）
    适用于 CSV 等不支持完整 ISO 格式的场景
    
    Args:
        milliseconds: 是否包含毫秒部分（默认 True）
        
    Returns:
        str: UTC 时间字符串（YYYY-MM-DD HH:MM:SS.mmm 格式）
        
    Example:
        >>> ts = get_utc_timestamp_no_t()
        >>> print(ts)
        2024-01-01 12:00:00.000
        
        >>> ts_no_ms = get_utc_timestamp_no_t(milliseconds=False)
        >>> print(ts_no_ms)
        2024-01-01 12:00:00
    """
    now = datetime.now(timezone.utc)
    if milliseconds:
        return now.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    else:
        return now.strftime("%Y-%m-%d %H:%M:%S")


def get_utc_date() -> str:
    """
    获取当前 UTC 日期字符串
    
    Returns:
        str: YYYY-MM-DD 格式的日期
        
    Example:
        >>> date_str = get_utc_date()
        >>> print(date_str)
        2024-01-01
    """
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def parse_iso_time(time_str: str) -> datetime:
    """
    解析 ISO 8601 格式的时间字符串（可能包含 Z 或时区）
    
    Args:
        time_str: ISO 8601 格式的时间字符串
                 示例: "2024-01-01T12:00:00Z"
                      "2024-01-01T12:00:00+00:00"
                      "2024-01-01T12:00:00.000Z"
        
    Returns:
        datetime: 解析后的 UTC datetime 对象（必须包含时区信息）
        
    Raises:
        ValueError: 时间字符串格式不符合 ISO 8601
        
    Example:
        >>> dt = parse_iso_time("2024-01-01T12:00:00Z")
        >>> print(dt)
        2024-01-01 12:00:00+00:00
        
        >>> dt2 = parse_iso_time("2024-01-01T12:00:00.000Z")
        >>> print(dt2)
        2024-01-01 12:00:00.000000+00:00
    """
    # 处理 Z 后缀（表示 UTC）
    if time_str.endswith('Z'):
        time_str = time_str[:-1] + '+00:00'
    
    try:
        dt = datetime.fromisoformat(time_str)
        # ✓ 确保返回 aware datetime（带时区信息）
        # 如果解析后是 naive datetime（没有时区），则默认为 UTC
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception as e:
        raise ValueError(f"无法解析时间字符串: {time_str}") from e


def parse_local_time(time_str: str, fmt: str = "%Y-%m-%d %H:%M:%S.%f") -> datetime:
    """
    解析本地时间格式字符串，并转换为 UTC datetime 对象
    
    注意：这个函数假设输入是 UTC 时间，而不是真正的本地时间！
    如果需要处理真正的本地时间，请使用 datetime.strptime()
    
    Args:
        time_str: 时间字符串
        fmt: strptime 格式字符串（默认: "%Y-%m-%d %H:%M:%S.%f"）
        
    Returns:
        datetime: 转换为 UTC 的 datetime 对象
        
    Example:
        >>> dt = parse_local_time("2024-01-01 12:00:00.000")
        >>> print(dt)
        2024-01-01 12:00:00+00:00
        >>> dt.tzinfo
        datetime.timezone.utc
    """
    dt = datetime.strptime(time_str, fmt)
    # 假设输入是 UTC 时间
    return dt.replace(tzinfo=timezone.utc)


def datetime_to_iso(dt: datetime) -> str:
    """
    将 datetime 对象转换为 UTC 时间字符串（不带 Z 后缀）
    
    Args:
        dt: datetime 对象（可以有或没有时区信息）
        
    Returns:
        str: UTC 时间字符串（ISO 8601 格式但无 Z 后缀）
        
    Example:
        >>> from datetime import datetime, timezone
        >>> dt = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        >>> iso_str = datetime_to_iso(dt)
        >>> print(iso_str)
        2024-01-01T12:00:00.000
    """
    if dt.tzinfo is None:
        # 假设没有时区信息的 datetime 是 UTC
        dt = dt.replace(tzinfo=timezone.utc)
    
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3]


def datetime_to_date_str(dt: datetime) -> str:
    """
    将 datetime 对象转换为日期字符串
    
    Args:
        dt: datetime 对象
        
    Returns:
        str: YYYY-MM-DD 格式的日期字符串
        
    Example:
        >>> from datetime import datetime, timezone
        >>> dt = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        >>> date_str = datetime_to_date_str(dt)
        >>> print(date_str)
        2024-01-01
    """
    return dt.strftime("%Y-%m-%d")


def time_diff_seconds(start: datetime, end: datetime) -> float:
    """
    计算两个 datetime 之间的秒数差
    
    Args:
        start: 开始时间
        end: 结束时间
        
    Returns:
        float: 秒数差（end - start）
        
    Example:
        >>> from datetime import datetime, timezone, timedelta
        >>> start = datetime.now(timezone.utc)
        >>> end = start + timedelta(seconds=5)
        >>> diff = time_diff_seconds(start, end)
        >>> print(diff)
        5.0
    """
    delta = end - start
    return delta.total_seconds()


def time_exceeds(start: datetime, duration_seconds: float) -> bool:
    """
    检查从 start 到现在是否已经超过指定的持续时间
    
    Args:
        start: 开始时间（datetime 对象）
        duration_seconds: 持续时间（秒数）
        
    Returns:
        bool: 如果已超过返回 True，否则返回 False
        
    Example:
        >>> from datetime import datetime, timezone
        >>> start = datetime.now(timezone.utc)
        >>> import time
        >>> time.sleep(2)
        >>> result = time_exceeds(start, 1)
        >>> print(result)
        True
    """
    now = datetime.now(timezone.utc)
    elapsed = (now - start).total_seconds()
    return elapsed > duration_seconds


def is_within_cooldown(last_trigger: datetime, cooldown_seconds: float) -> bool:
    """
    检查是否在冷却时间内
    
    Args:
        last_trigger: 上次触发的时间（datetime 对象）
        cooldown_seconds: 冷却时间（秒数）
        
    Returns:
        bool: 如果在冷却时间内返回 True，否则返回 False
        
    Example:
        >>> from datetime import datetime, timezone
        >>> last = datetime.now(timezone.utc)
        >>> in_cooldown = is_within_cooldown(last, 60)
        >>> print(in_cooldown)
        True
    """
    return (datetime.utcnow() - last_trigger).total_seconds() < cooldown_seconds


def add_minutes(dt: datetime, minutes: int) -> datetime:
    """
    为 datetime 对象添加分钟数
    
    Args:
        dt: datetime 对象
        minutes: 要添加的分钟数（可以是负数表示减去）
        
    Returns:
        datetime: 计算后的 datetime 对象
        
    Example:
        >>> from datetime import datetime, timezone
        >>> dt = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        >>> dt_new = add_minutes(dt, 30)
        >>> print(dt_new)
        2024-01-01 12:30:00+00:00
    """
    return dt + timedelta(minutes=minutes)


def add_seconds(dt: datetime, seconds: int) -> datetime:
    """
    为 datetime 对象添加秒数
    
    Args:
        dt: datetime 对象
        seconds: 要添加的秒数（可以是负数表示减去）
        
    Returns:
        datetime: 计算后的 datetime 对象
        
    Example:
        >>> from datetime import datetime, timezone
        >>> dt = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        >>> dt_new = add_seconds(dt, 30)
        >>> print(dt_new)
        2024-01-01 12:00:30+00:00
    """
    return dt + timedelta(seconds=seconds)


# ==================== 快速参考 ====================
"""
使用示例汇总：

1. 获取当前 UTC 时间
   now = get_utc_now()

2. 获取 UTC 时间戳字符串（ISO 8601 含T）
   ts = get_utc_timestamp()  # "2024-01-01T12:00:00.000"

2b. 获取 UTC 时间戳字符串（无T，用于CSV）
    ts_no_t = get_utc_timestamp_no_t()  # "2024-01-01 12:00:00.000"

3. 获取当前日期
   date = get_utc_date()  # "2024-01-01"

4. 解析 ISO 8601 格式的时间
   dt = parse_iso_time("2024-01-01T12:00:00Z")

5. 检查冷却时间
   if is_within_cooldown(last_trigger, 300):  # 5分钟
       print("仍在冷却中")

6. 检查是否超过持续时间
   if time_exceeds(start_time, 600):  # 10分钟
       print("已超过10分钟")

7. 时间差计算
   elapsed = time_diff_seconds(start, end)  # 返回秒数

8. 添加时间
   new_time = add_minutes(now, 30)  # 30分钟后
   new_time = add_seconds(now, 5)   # 5秒后

时间戳格式汇总：
  - get_utc_timestamp()：ISO 8601 含T，用于调试日志、Redis消息
    格式：2024-01-01T12:00:00.000
  - get_utc_timestamp_no_t()：无T格式，用于CSV数据、系统无法解析完整ISO的场景
    格式：2024-01-01 12:00:00.000
  - parse_iso_time()：可解析两种格式（含/不含T）

✅ 所有函数都使用 UTC 时间，不受系统时间修改影响！
"""



def main(id):
# 测试代码
    if id == 1:
        # 配置参数
        # ORIGINAL_CONFIG = f"{BASE_DIR}/configs/configs_q01_system_status_current.yaml" 
        
        # 定义要测试的查询列表
        TEST_QUERIES = [
            "请帮我对当前系统状态进行评估",
            "请帮我对现在系统状态进行评估"
        ]
        query_type = "current"
    elif id == 2:
        # 配置参数
        # ORIGINAL_CONFIG = f"{BASE_DIR}/configs/configs_q02_system_status_past.yaml" 
        
        # 定义要测试的查询列表
        TEST_QUERIES = [
            "请帮我对70秒前的系统状态进行评估",
            "请帮我对1小时前的系统状态进行评估",
            "请帮我对12分钟前的系统状态进行评估",
            "请帮我对3天前的系统状态进行评估",
            "请帮我对一个月前的系统状态进行评估",
            "请帮我对一轨前的系统状态进行评估",
            "请帮我对三轨前的系统状态进行评估",
            "请帮我对2025年7月24日14时45分10秒的系统状态进行评估"
            
        ]
        query_type = "history_point"
    elif id == 3:
        # 配置参数
        # ORIGINAL_CONFIG = f"{BASE_DIR}/configs/configs_q03_system_status_sequence.yaml" 
        
        # 定义要测试的查询列表
        TEST_QUERIES = [
            "请帮我对过去一小时内的系统状态进行评估",
            "请帮我对过去三天内的系统状态进行评估",
            "请帮我对过去100秒内的系统状态进行评估",
            "请帮我对过去20分钟内的系统状态进行评估",
            "请帮我对过去两轨内的系统状态进行评估",
            "请帮我对过去两个半月内的系统状态进行评估",
            "请帮我对2025年7月24日14时44分10秒至2025年7月24日14时45分10秒的系统状态进行评估",

        ]
        query_type = "history_range"
    elif id == 4:
        # 配置参数
        # ORIGINAL_CONFIG = f"{BASE_DIR}/configs/configs_q04_errors.yaml" 
        
        # 定义要测试的查询列表
        TEST_QUERIES = [
            "请帮我对最近一次发生的系统故障进行诊断"]
        query_type = "history_point"
    elif id == 5:
        # ORIGINAL_CONFIG = "{BASE_DIR}/configs/configs_q05_power_status_current.yaml"
        # 定义要测试的查询列表
        TEST_QUERIES = [
            "请评估当前能源的状态",
            "请评估现在能源的状态"
        ]
        query_type = "current"
    elif id == 6:
        # ORIGINAL_CONFIG = "{BASE_DIR}/configs/configs_q06_power_status_past.yaml"
        # 定义要测试的查询列表
        TEST_QUERIES = [
            "请评估半个月前的能源的状态",
            "请评估六个月零五天前的能源的状态",
            "请评估五个小时前的能源的状态",
            "请评估70秒前能源的状态",
            "请评估三天前能源的状态",
            "请评估1小时前能源的状态",
            "请评估12分钟前能源的状态",
            "请评估一个月前能源的状态",
            "请评估一轨前能源的状态",
            "请评估2025年7月24日14时45分10秒的能源状态",
            "请帮我对70秒前的能源状态进行评估",
            "请帮我对1小时前的能源状态进行评估",
            "请帮我对12分钟前的能源状态进行评估",
            "请帮我对三天前的能源状态进行评估",
            "请帮我对一个月前的能源状态进行评估",
            "请帮我对一轨前的能源状态进行评估",
            "请帮我对2025年7月24日14时45分10秒的能源状态进行评估"
        ]
        query_type = "history_point"
    elif id == 7:
        # ORIGINAL_CONFIG = "{BASE_DIR}/configs/configs_q07_power_status_sequence.yaml"
        # 定义要测试的查询列表
        TEST_QUERIES = [
            
            "请评估过去一小时内能源的状态",
            "请评估过去三天内能源的状态",
            "请评估6个月内的能源的状态",
            "请评估过去四个月内能源的状态",
            "请评估过去100秒内能源的状态",
            "请评估过去20分钟内能源的状态",
            "请评估过去两轨内能源的状态",
            "请评估2025年7月24日14时44分10秒至2025年7月24日14时45分10秒能源的状态",
            "请帮我对过去一小时内的能源状态进行评估",
            "请帮我对过去三天内的能源状态进行评估",
            "请帮我对过去100秒内的能源状态进行评估",
            "请帮我对过去20分钟内的能源状态进行评估",
            "请帮我对过去两轨内的能源状态进行评估",
            "请帮我对2025年7月24日14时44分10秒至2025年7月24日14时45分10秒的能源状态进行评估"
        ] 
        
        query_type = "history_range"
        
    for time_expr in TEST_QUERIES:
        time_info = extract_time_info(time_expr if query_type != "current" else None)
        # output_time = parse_time_info(time_info)
        print(f"查询: {time_expr}\n => 解析结果: {time_info}")
    print("测试结束")
    
if __name__ == "__main__":
    id = 7
    main(id)