import requests
import json
from datetime import datetime, timedelta,timezone
from pathlib import Path
import yaml
import numpy as np
import os
def fetch_tle_from_spacetrack(tle_url):
    """
    从Space-Track.org获取指定NORAD卫星的TLE数据
    
    参数:
        norad_id: 卫星NORAD编号
        username: Space-Track账号用户名
        password: Space-Track账号密码
        
    返回:
        TLE数据列表，每个元素包含TLE_LINE1, TLE_LINE2和历元时间
    """
    # 登录获取认证Cookie
    login_url = "https://www.space-track.org/ajaxauth/login"
    login_data = {
        "identity": 'yuyuan@zhejianglab.org',
        "password": __import__("os").environ.get("STARTRACK_PASSWORD", "")
    }
    
    # 创建会话保持登录状态
    session = requests.Session()
    response = session.post(login_url, data=login_data)
    
    if response.status_code != 200:
        raise Exception(f"登录失败: {response.text}")
    
    # 获取TLE数据
    response = session.get(tle_url)
    
    if response.status_code != 200:
        raise Exception(f"获取TLE失败: {response.text}")
    
    # 解析TLE数据
    tle_data = []
    lines = response.text.strip().split('\n')
    
    # TLE数据按两行一组存储
    for i in range(0, len(lines), 2):
        if i + 1 < len(lines):
            line1 = lines[i].strip()
            line2 = lines[i+1].strip()
            # 从第一行提取历元时间 (格式: YYDDD.FFFFFFFF)
            epoch = line1[18:32]
    time = tle_epoch_to_utc(epoch)
    return line1,line2,time

def tle_epoch_to_utc(epoch_str):
    """
    将TLE中的历元时间字符串转换为UTC datetime对象
    
    参数:
        epoch_str: TLE第一行中的历元时间字符串（格式: YYDDD.FFFFFFFF）
        
    返回:
        UTC时间的datetime对象
    """
    # 提取年份和年积日部分
    year_str = epoch_str[0:2]
    day_fraction_str = epoch_str[2:]
    
    # 转换为完整年份（假设2000年后）
    year = 2000 + int(year_str)
    
    # 转换年积日和小数部分
    day_fraction = float(day_fraction_str)
    day = int(day_fraction)
    fraction = day_fraction - day
    
    # 计算UTC时间
    # 从年初开始计算（1月1日为1）
    start_of_year = datetime(year, 1, 1)
    utc_time = start_of_year + timedelta(days=day - 1 + fraction)
    
    return utc_time.strftime('%Y-%m-%d %H:%M:%S')

def update_tle(savepath,utc_now,tle_download_path):

    # 配置信息 - 替换为你的Space-Track账号
    NORAD_IDs = ['SCS-01-01', 'SCS-01-02','SCS-01-03',  'SCS-01-04', 'SCS-01-05', 'SCS-01-06', 'SCS-01-07', 'SCS-01-08','SCS-01-09', 'SCS-01-10', 'SCS-01-11', 'SCS-01-12']  # 目标卫星NORAD编号
    
    with open(tle_download_path, 'r') as file:
        tle_download = [line.strip() for line in file if line.strip()]
    
    try:
        # 获取TLE数据
            # 构建TLE查询URL
        tle_list=[]

        save_file = ''
        tles = {}
        for i in range(12):
            tle_url = tle_download[i]
            line1,line2,epoch = fetch_tle_from_spacetrack(tle_url)
            if save_file == '':
                save_file = os.path.join(savepath,utc_now+'.txt')
            tles[NORAD_IDs[i]]=[line1,line2]
            with open(save_file, "a+", encoding="utf-8") as f:
                f.write(NORAD_IDs[i] + "\n")
                f.write(line1 + "\n")
                f.write(line2 + "\n")
                f.write(epoch+"\n")
                print(NORAD_IDs[i]+'saved!')
        return tles,save_file
    except Exception as e:
        print(f"错误: {str(e)}")
        if os.path.exists(save_file):
            os.remove(save_file)
        return False,False


def get_tles_from_file(tle_file_path,connection_order):
    with open(tle_file_path, 'r') as file:
        lines = file.readlines()

    # Parse TLE data into satellite objects
    tles = {}
    for id in connection_order:
        i = int(id.split('-')[-1])-1
        line1 = lines[i * 4 + 1].strip()
        line2 = lines[i * 4 + 2].strip()
        tles[id] = [line1,line2]
    return tles

def get_saved_tle(folder_path):
    """获取指定文件夹下的所有文件名"""
    # 创建Path对象
    directory = Path(folder_path)
    
    # 检查路径是否存在且是文件夹
    if not directory.exists() or not directory.is_dir():
        print(f"错误：{folder_path} 不是有效的文件夹路径")
        return []
    
    # 获取所有文件的名称（不包含子文件夹）
    file_names = []
    for file in directory.iterdir() :
        if file.is_file():
            file_time = datetime.strptime(file.name[:-4], '%Y-%m-%d %H:%M:%S').replace(tzinfo = timezone.utc) 
            file_names.append([file.name,file_time.timestamp()])
    file_names = sorted(file_names, key=lambda x: x[-1])
    return file_names

def get_latest_tle(config,saved_tle,planning_time):
    time_diff_min = 1000000000000
    get_tle = False
    for tle in saved_tle:
        time_diff = tle[1] - planning_time
        if time_diff<0 and abs(time_diff)<time_diff_min:
            time_diff_min = abs(time_diff)
            tle_file = tle[0]
            get_tle = True
    if not get_tle:
        print('无法匹配tle,使用指定tle')
        tles = get_tles_from_file(config['tle_path'],config['connection_order'])
    else:
        print('匹配tle：',tle_file)
        load_path = os.path.join(config['WORKSPACE'],config['tle_saved_path'],tle_file)
        tles = get_tles_from_file(load_path,config['connection_order'])
    return tles

def get_tles(config):
    #当规划时间超过当前时间，使用最新的tle
    if config['auto_matching_tle']:
        utc_now = datetime.now(timezone.utc)
        utc_now_str = utc_now.strftime('%Y-%m-%d %H:%M:%S')
        planning_time_str = (datetime.strptime(config['plan_time_start'], '%Y-%m-%d %H:%M:%S.%f')+timedelta(hours=config['planning_duration'])/2).replace(tzinfo = timezone.utc)
        planning_time = planning_time_str.timestamp()

        utc_now = utc_now.timestamp()
        saved_tle = get_saved_tle(os.path.join(config['WORKSPACE'],config['tle_saved_path']))
        if planning_time - utc_now > 0 :  #规划将来
            if (utc_now-saved_tle[-1][1])/3600<6 :
                # 使用保存的最新的tle
                print('匹配tle：',saved_tle[-1][0])
                load_path = os.path.join(config['WORKSPACE'], config['tle_saved_path'], saved_tle[-1][0])
                tles = get_tles_from_file(load_path,config['connection_order'])
            else:
                #上网更新最新的tle
                tle_download_path = os.path.join(config['WORKSPACE'], 'dataset/tle/tle下载.txt')
                tles,save_file = update_tle(os.path.join(config['WORKSPACE'],config['tle_saved_path']),utc_now_str,tle_download_path)
                if not tles:
                    print('在线更新tle失败')
                    # 使用最新的tle
                    load_path = os.path.join(config['WORKSPACE'],config['tle_saved_path'],saved_tle[-1][0])
                    tles = get_tles_from_file(load_path,config['connection_order'])
                    save_file = load_path
                print('使用tle：',save_file)
        # 使用离规划时间最近的tle
        else :
            tles = get_latest_tle(config,saved_tle,planning_time)
    else:
        tles = get_tles_from_file(config['tle_path'],config['connection_order'])

    return tles

if __name__ == "__main__":
    # print(tle_epoch_to_utc('24330.93462963'))
    # savepath = f"config/tle_update"
    # update_tle(savepath)

    # 规划时长24h
    config_path = "Remote_Sensing_Planning/config/satellite_config_6星组网.yaml"
    # config_path = "./config/satellite_config.yaml"
    with open(config_path) as file:
        config = yaml.full_load(file)
    config['WORKSPACE']='/home/yuyuan/Project/Tre_starlink_test/Remote_Sensing_Planning'
    get_tles(config)