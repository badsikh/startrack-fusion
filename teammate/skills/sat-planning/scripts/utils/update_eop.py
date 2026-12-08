import os
import requests
from datetime import datetime, timedelta
from orekit.pyhelpers import download_orekit_data_curdir
import orekit

# 初始化Orekit
orekit.initVM()
from orekit.pyhelpers import setup_orekit_curdir
setup_orekit_curdir('digital_twin_satellite_gym_util/orekit-data')

# EOP数据文件的URL和本地路径
EOP_URL = "https://hpiers.obspm.fr/iers/eop/eopc04_IAU2000.62-now"
EOP_FILENAME = "eopc04_IAU2000.62-now"

def is_eop_file_outdated(file_path, max_age_days=7):
    """检查EOP文件是否过期"""
    if not os.path.exists(file_path):
        return True  # 文件不存在，视为过期
    
    file_mod_time = datetime.fromtimestamp(os.path.getmtime(file_path))
    current_time = datetime.now()
    
    # 如果文件超过max_age_days天没有更新，则视为过期
    return (current_time - file_mod_time) > timedelta(days=max_age_days)

def download_eop_file(url, save_path):
    """下载EOP文件"""
    try:
        print(f"正在下载最新的EOP文件: {url}")
        response = requests.get(url, timeout=30)
        response.raise_for_status()  # 检查请求是否成功
        
        with open(save_path, 'wb') as f:
            f.write(response.content)
        
        print(f"EOP文件已成功下载并保存到: {save_path}")
        return True
    except Exception as e:
        print(f"下载EOP文件时出错: {str(e)}")
        return False

def update_eop_if_needed(max_age_days=7):
    """如果需要，更新EOP文件"""
    # 获取当前工作目录中的EOP文件路径
    eop_file_path = os.path.join(os.getcwd(), EOP_FILENAME)
    
    # 检查文件是否过期
    if is_eop_file_outdated(eop_file_path, max_age_days):
        print(f"EOP文件已过期或不存在，需要更新...")
        return download_eop_file(EOP_URL, eop_file_path)
    else:
        print(f"EOP文件是最新的，无需更新。")
        return True

def setup_orekit_eop():
    """设置Orekit所需的EOP数据"""
    # 确保Orekit数据已下载
    download_orekit_data_curdir()
    
    # 检查并更新EOP文件
    update_eop_if_needed()
    
    # 验证EOP文件是否存在
    eop_file_path = os.path.join(os.getcwd(), EOP_FILENAME)
    if os.path.exists(eop_file_path):
        print(f"Orekit EOP数据已准备就绪: {eop_file_path}")
        return eop_file_path
    else:
        print("EOP文件设置失败")
        return None

if __name__ == "__main__":
    # 执行EOP文件更新检查和设置
    setup_orekit_eop()
