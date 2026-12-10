# Authors: cc, Huangyk
# utils/text_utils.py
import os
from pathlib import Path
import string
import re
import json
import yaml
from typing import Union, Any, Dict, List
import logging
from datetime import datetime 
import pathlib
logger = logging.getLogger(__name__)
import numpy as np 
import tempfile
RUAMEL_AVAILABLE = False
try:
    from ruamel.yaml import YAML
    ryaml = YAML()
    ryaml.preserve_quotes = True
    ryaml.indent(mapping=2, sequence=4, offset=2)
    RUAMEL_AVAILABLE = True

except ImportError:
    logger.warning("Ruamel is not available. Using YAML instead.")

def normalize_text(text: str) -> str:
    """
    标准化文本处理函数
    
    该函数对输入文本进行标准化处理，包括去除首尾空格、移除标点符号和转换为小写
    
    参数:
        text (str): 需要标准化处理的文本字符串
        
    返回:
        str: 标准化后的文本字符串，如果输入不是字符串则返回空字符串
    """
    try:
        if not isinstance(text, str):
            return "" # 或者根据需要的严格程度抛出错误
        return text.strip().translate(str.maketrans('', '', string.punctuation)).lower()
    except Exception as e:
        logger.exception(f"Error normalizing text: {e}", exc_info=True)
        return ""


def format_llm_for_log(text: str) -> str:
    """
    格式化大语言模型输出用于日志记录
    
    该函数专门用于清理大语言模型输出中的空思考块，如果一个思考块只包含空白字符，
    则将其压缩为一个空的思考块。同时移除该空思考块后面紧跟的换行符，其他内容保持不变，
    但会去除整体的首尾空白字符。
    
    参数:
        text (str): 需要格式化的原始文本字符串
        
    返回:
        str: 格式化后的文本字符串，如果输入不是字符串则返回空字符串
    """
    try:
        if not isinstance(text, str):
            return ""

        # 将只包含空白字符的思考块压缩为空思考块
        cleaned_text = re.sub(r"<think>\s*</think>", "<think></think>", text, flags=re.DOTALL)

        # 移除空思考块后面紧跟的换行符
        formatted_text = re.sub(r"(<think></think>)\s*\n\s*", r"\1 ", cleaned_text, flags=re.DOTALL)

        return formatted_text.strip()

    except Exception as e:
        logger.exception(f"Error formatting LLM output for log: {e}", exc_info=True)
        return ""


def clean_parameter_name(param_name: str) -> str:
    """
    清理单个参数名称字符串
    
    该函数用于清理参数名，去除首尾空白字符以及任何前导或尾随的单引号或双引号。
    在处理从配置文件、用户输入或其他来源获取的参数名时非常有用，
    确保参数名格式的一致性，避免因引号或空格导致的匹配错误。
    
    参数:
        param_name (str): 需要清理的原始参数名字符串
        
    返回:
        str: 清理后的参数名字符串
             - 如果输入不是字符串，则返回其字符串表示形式
             - 移除所有前导/尾随空白字符
             - 移除成对出现的前导和尾随引号（单引号或双引号）
             
    示例:
        '"SystemParameters.Value"' -> 'SystemParameters.Value'
        'SystemParameters.Value"' -> 'SystemParameters.Value'
        "'SystemParameters.Value" -> 'SystemParameters.Value'
        '  SystemParameters.Value  ' -> 'SystemParameters.Value'
    """
    if not isinstance(param_name, str):
        return str(param_name)
    
    cleaned = param_name.strip()
    # Remove leading/trailing quotes if present
    if cleaned.startswith('"') and cleaned.endswith('"'):
        cleaned = cleaned[1:-1]
    elif cleaned.startswith("'") and cleaned.endswith("'"):
        cleaned = cleaned[1:-1]
    
    return cleaned.strip() # Strip again in case quotes had internal whitespace


def strip_think_tags(text: str) -> str:
    """
    移除文本中的<think>...<think>标签块
    
    该函数专门用于清理大语言模型（LLM）的输出结果。许多LLM在生成最终答案前会输出内部的
    思考过程（Chain-of-Thought），这些思考内容通常被包裹在<think>和</think>标签之间。
    此函数通过正则表达式移除所有此类标签及其包含的内容，仅保留最终的结论或响应部分。
    
    参数:
        text (str): 包含可能存在的<think>...</think>标签的原始文本字符串
            
    返回:
        str: 移除了所有<think>...</think>标签块后的纯净文本字符串
             如果输入不是字符串，则返回空字符串
             结果字符串已去除首尾空白字符
             
    注意:
        使用非贪婪模式匹配（.*?）以确保正确处理多个连续的思考块
        re.DOTALL标志允许点号(.)匹配换行符，从而能正确处理跨行的思考块
    """
    if not isinstance(text, str):
        return ""
    # Use a non-greedy regex to find and replace all instances of think blocks
    return re.sub(r"<think>.*?</think>",  "", text, flags=re.DOTALL).strip()


def extract_json_block(text: str) -> Union[dict, list, str]:
    """
    从文本中提取有效的JSON数据块
    
    该函数旨在从一段可能包含非JSON内容的混合文本中，智能地提取出第一个语法正确的JSON对象或数组。
    它首先尝试将整个文本解析为JSON，如果失败，则使用括号平衡算法扫描文本，寻找成对匹配的花括号({})或方括号([])，
    并尝试解析每个候选的JSON片段，直到成功为止。
    
    此功能对于处理LLM输出特别有用，因为LLM有时会在JSON数据周围添加额外的解释性文本。
    
    参数:
        text (str): 可能包含JSON块的原始文本字符串
            
    返回:
        Union[dict, list, str]: 
            - 成功时返回解析后的字典或列表对象
            - 如果完全无法解析，则返回空字符串
            
    处理流程:
        1. 首先调用strip_think_tags()移除可能干扰解析的思考标签
        2. 尝试直接解析整个清理后的文本
        3. 若直接解析失败，则逐字符扫描，利用栈结构追踪括号的嵌套层级
        4. 当发现一对完全平衡的顶层括号（{}或[]）时，提取其中的内容并尝试解析
        5. 返回第一个成功解析的JSON对象
    """
    if not isinstance(text, str):
        return ""

    # Clean text first
    cleaned_text = strip_think_tags(text)

    # Try parsing entire text first
    try:
        cleaned_json_output = json.loads(cleaned_text)
        return cleaned_json_output
    except json.JSONDecodeError:
        # logger.error(f"Exception in {__file__} extract_json_block: json.loads(cleaned_text)", exc_info=True)
        pass

    # Find balanced brackets (both for dicts {} and lists [])
    stack = []
    start_index = -1
    opening_chars = {'{': '}', '[': ']'}
    closing_chars = set(opening_chars.values())
 
    for i, char in enumerate(cleaned_text):
        if char in opening_chars:
            if not stack:
                start_index = i  # Mark start of potential JSON
            stack.append(char)
        elif char in closing_chars and stack:
            last_open = stack.pop()
            if opening_chars[last_open] == char and not stack:  # Found balanced brackets
                candidate = cleaned_text[start_index:i+1]
                try:
                    return json.loads(candidate)
                except json.JSONDecodeError:
                    # Try to fix trailing commas in objects and arrays
                    fixed_candidate = re.sub(r",(\s*[}\]])", r"\1", candidate)
                    try:
                        return json.loads(fixed_candidate)
                    except json.JSONDecodeError:
                        continue  # Keep searching
    return ""


def load_data(data: Union[str, Path, dict, list]) -> Any:
    """
    统一的数据加载函数，提供灵活的数据源处理能力
    
    该函数是一个多功能入口点，能够处理多种类型的数据输入，并将其统一转换为Python原生数据结构。
    它极大地简化了数据加载逻辑，使调用者无需关心数据的具体来源或格式。
    
    支持的输入类型:
        1. 文件路径 (str 或 Path): 自动根据文件扩展名(.json, .yaml, .yml)识别格式并读取
        2. JSON/YAML 格式的字符串: 直接解析字符串内容
        3. 已解析的字典(dict)或列表(list): 直接透传返回，不做任何修改
    
    对于无扩展名的文件或无法确定类型的字符串，函数会按JSON -> YAML的顺序进行试探性解析，
    并作为最后手段尝试从文本中提取JSON块（通过extract_json_block）。
    
    参数:
        data: 输入数据，可以是以下任意一种类型:
              - str: 文件路径或格式化的JSON/YAML字符串
              - Path: 文件系统的路径对象
              - dict: 已经存在的字典对象
              - list: 已经存在的列表对象
        
    返回:
        Any: 解析成功后返回对应的Python字典或列表对象
             - 如果输入已经是dict/list，则原样返回
             - 如果输入是有效文件或字符串，则返回解析后的数据结构
             
    异常:
        TypeError: 当输入data的类型既不是str, Path, dict, 也不是list时抛出
        ValueError: 当字符串内容无法被解析为有效的JSON或YAML时抛出
        FileNotFoundError: 当提供的文件路径不存在时抛出（由Path.read_text引发）
        
    注意:
        函数内部使用utf-8编码读取文件，并会自动处理BOM等特殊情况。
        错误处理具有降级策略：文件读取失败时会尝试将输入视为字符串处理。
    """
    # 已经是字典或列表，直接返回 
    if isinstance(data, (dict, list)):
        return data 
        
    # 处理字符串或Path类型输入 
    if isinstance(data, (str, Path)):
        # 先尝试判断是否为有效文件路径 
        try:
            path = Path(data)
            if path.exists(): 
                content = path.read_text(encoding='utf-8').strip() 
                if not content:
                    return {}
                    
                # 根据扩展名解析
                suffix = path.suffix.lower() 
                if suffix == '.json':
                    return json.loads(content) 
                elif suffix in ('.yaml', '.yml'):
                    return yaml.safe_load(content)
                else:
                    # 无扩展名时尝试自动检测 
                    try:
                        return json.loads(content) 
                    except json.JSONDecodeError:
                        return yaml.safe_load(content)
        except (OSError, UnicodeDecodeError):
            # 不是有效文件路径，继续按字符串内容处理
            pass 
        
        # 按字符串内容处理（JSON/YAML） 
        content = str(data).strip()
        try:
            # 先尝试JSON解析
            return json.loads(content) 
        except Exception:
            try:
                # 再尝试YAML解析 
                return yaml.safe_load(content)
            except Exception:
                # 最后尝试提取JSON块
                result = extract_json_block(content)
                if result is not None:
                    return result 
                raise ValueError("无法解析字符串内容（非标准JSON/YAML格式）") from None 
    
    raise TypeError(f"不支持的输入类型: {type(data)}")

# 使用示例
if __name__ == "__main__":
    # 示例1：加载JSON文件
    json_data = load_data("data.json") 
    
    # 示例2：加载YAML文件
    yaml_data = load_data("config.yaml") 
    
    # 示例3：解析JSON字符串
    string_data = load_data('{"name": "John"}')
    
    # 示例4：直接返回字典
    dict_data = load_data({"key": "value"})

# 自定义序列化器 
def custom_serializer(obj):
    """强大的JSON序列化器，支持NumPy类型和其他常见数据类型"""
    # 处理NumPy数值类型
    if isinstance(obj, np.integer): 
        return int(obj)
    elif isinstance(obj, np.floating): 
        return float(obj)
    elif isinstance(obj, np.ndarray): 
        return obj.tolist() 
    elif isinstance(obj, np.bool_): 
        return bool(obj)
    
    # 处理日期时间类型 
    if isinstance(obj, datetime) or hasattr(obj, 'timestamp'):
        return obj.isoformat() 
    
    # 处理pandas Period类型
    if hasattr(obj, '__class__') and obj.__class__.__name__ == 'Period':
        return obj.strftime('%Y-%m-%d %H:%M:%S')
    
    # 处理支持字典转换的对象 
    if hasattr(obj, 'to_dict'):
        return obj.to_dict() 
    
    # 处理路径对象
    if isinstance(obj, pathlib.Path):
        return str(obj)
    
    # 处理集合类型
    if isinstance(obj, set):
        return list(obj)
    
    # 处理其他不可序列化类型
    raise TypeError(f"Type {type(obj)} not serializable - value: {obj}")

#原子化保存文件
def atomic_write(file_path, data, mode='w'):
    dir_name = os.path.dirname(os.path.abspath(file_path))
    temp_name = None
    try:
        # 创建临时文件
        with tempfile.NamedTemporaryFile(mode, dir=dir_name, delete=False, encoding='utf-8') as tf:
            temp_name = tf.name
            tf.write(data)
            tf.flush()
            os.fsync(tf.fileno())
        
        # 此时文件已安全关闭，开始替换
        os.replace(temp_name, file_path)
        temp_name = None  # 替换成功后，不需要再执行删除逻辑
        
    except Exception as e:
        # 如果 temp_name 存在且文件还躺在硬盘里，则清理
        if temp_name and os.path.exists(temp_name):
            try:
                os.remove(temp_name)
            except OSError as clean_error:
                logging.error(f"清理临时文件失败: {clean_error}")
        logging.error(f"保存文件失败: {e}")
def save_json(save_path, jdict):
    """
    安全地将字典数据保存为JSON文件
    
    该函数将一个Python字典（或列表）对象序列化为JSON格式并写入指定路径。
    它具备创建目录、处理复杂对象和日志记录等功能，确保保存过程的健壮性。
    
    主要特性:
        - 自动创建目标目录（如果不存在）
        - 使用自定义序列化器处理datetime、Path等特殊对象
        - 输出格式化（缩进4个空格）且支持UTF-8中文字符
        - 保存完成后输出日志信息
    
    参数:
        save_path (str): 目标JSON文件的完整保存路径
        jdict (dict or list): 需要保存的Python字典或列表对象
        
    行为:
        1. 解析save_path的父目录路径
        2. 使用os.makedirs递归创建所有必要的父目录
        3. 以UTF-8编码打开文件进行写入
        4. 使用json.dump序列化对象，启用格式化输出和非ASCII字符保留
        5. 利用default参数指定custom_serializer处理特殊类型
        6. 操作成功后记录INFO级别日志
    """
    save_dir = os.path.dirname(save_path)
    os.makedirs(save_dir, exist_ok=True)

    # 原子化保存
    # with open(save_path, 'w', encoding='utf-8') as fw:
    #     json.dump(jdict, fw, indent=4, ensure_ascii=False, default=custom_serializer)
    data = json.dumps(jdict,indent=4, ensure_ascii=False, default=custom_serializer)
    atomic_write(save_path, data, mode='w')
    logger.info(f'    <save_json>saved json to {save_path}')


def safe_get(data, *keys, default="N/A"):
    """
    安全地获取嵌套字典中的值
    
    该函数提供了一种便捷的方式来访问多层嵌套字典结构中的深层值，而无需担心
    因中间键不存在或类型错误而导致的KeyError、TypeError或IndexError异常。
    
    参数:
        data: 起始数据对象，通常是一个字典
        *keys: 可变数量的关键字参数，代表依次访问的键名序列
               例如: safe_get(data, 'a', 'b', 'c') 等价于 data['a']['b']['c']
        default: 当任何一级访问失败时返回的默认值，默认为"N/A"
        
    返回:
        找到则返回对应键的最终值；任一环节出错则立即返回default值
        
    优点:
        - 避免编写冗长的try-except块或多重if检查
        - 提高代码的健壮性和可读性
        - 支持任意深度的嵌套访问
    """
    for key in keys:
        try:
            if isinstance(data, dict):
                data = data[key]
            else:
                return default
        except (KeyError, TypeError, IndexError):
            return default
    return data


def recursive_get(data, key, default=None):
    """
    递归地在嵌套字典结构中查找指定键
    
    该函数深度优先遍历整个数据结构，在任意层级搜索目标键名，一旦找到即返回其值。
    与safe_get不同，它不依赖于预知键的访问路径，而是主动在整个树状结构中“搜索”。
    
    参数:
        data: 要搜索的数据结构，可以是字典、列表或其他可迭代对象
        key (str): 需要查找的目标键名
        default: 当遍历完整个结构都未找到目标键时返回的默认值，默认为None
        
    返回:
        找到则返回目标键对应的第一个值（深度优先）；未找到则返回default
        
    应用场景:
        - 解析未知结构的API响应
        - 从复杂的配置中提取特定字段
        - 数据挖掘和信息抽取
        
    注意:
        函数只返回第一个匹配的结果，如果有多个同名键，请考虑使用生成器版本。
        递归深度受Python默认限制，对极深结构可能引发RecursionError。
    """
    # 如果当前对象是字典类型，则进行搜索
    if isinstance(data, dict):
        # 如果目标键在当前字典中，直接返回其值
        if key in data:
            return data[key]
        # 否则，遍历字典的所有值进行递归搜索
        for value in data.values(): 
            # 递归搜索值（可能是字典）
            result = recursive_get(value, key)
            # 如果返回值不为None，说明找到了，直接返回结果
            if result is not None:
                return result
    # 如果当前对象不是字典，或者遍历完所有值都没找到，返回None
    return None

def resolve_config_paths(object: Union[str, Dict, List], base_dir: Union[Path, str]=None, sa_dir: Union[Path, str]=None, root_dir: Union[Path, str]=None, inplace: bool = True):
    """
    解析并替换配置对象中的路径占位符
    
    该函数用于解决项目中配置文件路径的可移植性问题。通过使用环境无关的占位符，
    可以让同一份配置在不同机器或目录结构下正常工作。函数会递归遍历传入的复杂对象，
    将预定义的占位符动态替换为当前运行环境下的真实绝对路径。
    
    支持的路径占位符:
        - ${BASE_DIR}: 替换为脚本所在目录的绝对路径
        - ${SA_DIR}:   替换为项目主目录(Satellite Autonomy)的绝对路径
        - ${ROOT_DIR}: 替换为整个代码仓库根目录的绝对路径
    
    参数:
        object (str/dict/list): 待处理的配置对象，可以是单个路径字符串、包含路径的字典或列表
        base_dir (Path/str, optional): BASE_DIR的实际路径，若未指定则自动推断
        sa_dir (Path/str, optional): SA_DIR的实际路径，若未指定则自动推断
        root_dir (Path/str, optional): ROOT_DIR的实际路径，若未指定则自动推断
        inplace (bool): 修改模式开关
            - True:  原地修改模式。对dict和list类型直接修改原对象，返回None
            - False: 安全复制模式。总是创建新对象进行修改并返回，保护原始数据
    
    返回:
        - inplace=True: 无返回值(None)，操作直接影响原对象
        - inplace=False: 返回处理后的新对象副本，原始对象保持不变
        
    典型用途:
        在加载完配置文件后，调用此函数将其中的${SA_DIR}/configs/app.json
        替换为真实的 /home/user/satellite_autonomy/configs/app.json
    """
    # 定义路径映射
    if base_dir is None:
        base_dir = Path(__file__).resolve().parent.parent
    if sa_dir is None:
        sa_dir = base_dir.parent
    if root_dir is None:
        root_dir = base_dir.parent.parent.parent
    path_mapping = {
        "${BASE_DIR}": str(base_dir),
        "${SA_DIR}": str(sa_dir),
        "${ROOT_DIR}": str(root_dir),
    }
    
    def replace_paths(obj):
        """递归替换对象中的路径标记"""
        if isinstance(obj, str):
            # 只对看起来像路径的字符串进行替换
            if any(placeholder in obj for placeholder in path_mapping.keys()):
                for placeholder, real_path in path_mapping.items():
                    obj = obj.replace(placeholder, real_path)
            return obj
        elif isinstance(obj, dict):
            # 根据inplace参数决定是否创建新字典
            if not inplace:
                obj = obj.copy()
            for key, value in obj.items():
                obj[key] = replace_paths(value)
            return obj
        elif isinstance(obj, list):
            # 根据inplace参数决定是否创建新列表
            if not inplace:
                obj = obj.copy()
            for i, item in enumerate(obj):
                obj[i] = replace_paths(item)
            return obj
        else:
            return obj
    
    # 根据inplace参数决定处理方式
    if inplace:
        # 原地修改
        replace_paths(object)
        return None
    else:
        # 创建并返回新对象
        return replace_paths(object)

def load_yaml(yaml_path: Union[str, Path]):
    yaml_path = Path(yaml_path)
    try:
        if not RUAMEL_AVAILABLE:
            with open(yaml_path, 'r') as file:
                ydict = yaml.safe_load(file)
        else:
            with open(yaml_path, 'r') as file:
                ydict = ryaml.load(file)
        logger.info(f'    <load_yaml>loaded yaml from {yaml_path}')
        return ydict
    except Exception as e:
        logger.exception(f'    <load_yaml>Failed to load yaml from {yaml_path}: {e}', exc_info=True)
        return {}

def save_yaml(save_path, ydict):
    # 写回文件，指定格式参数
    try:
        if not RUAMEL_AVAILABLE:
            with open(save_path, 'w') as file:
                yaml.dump(ydict, file, 
                        sort_keys=False,  # 不对键排序
                        default_flow_style=False,  # 使用块格式而非行内格式
                        indent=2,  # 缩进空格数
                        allow_unicode=True)  # 允许Unicode字符
        else:
            with open(save_path, 'w') as file:
                ryaml.dump(ydict, file)
        logger.info(f'    <save_yaml>saved yaml to {save_path}')
    except Exception as e:
        logger.exception(f'    <save_yaml>Failed to save yaml to {save_path}: {e}', exc_info=True)