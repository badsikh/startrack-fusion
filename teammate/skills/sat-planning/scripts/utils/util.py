import random
import json
import numpy as np
from datetime import datetime,timezone,timedelta
import subprocess
import threading
import re
import os
from pathlib import Path
from shapely import wkt
import math


from .update_altitude import get_elevation
from .update_weather import *
from .skyfield_pkg import *
from .task_merge import *
from .tanslation import convert_gcj02_to_wgs84

from .load_base_config import *
# if not config_base['simple_mode']:   # 在轨模式等可以不导入
#     from ..LLM.Instruction_Parsing import *

def polygon_center_shapely(wkt_string):
    """使用shapely库计算多边形中心"""
    polygon = wkt.loads(wkt_string)
    center = polygon.centroid  # 质心
    return center.x, center.y

def task_plan_load(filename,config):
    # 重规划
    if config['continue_task_plan']:
         with open(config['continue_task_plan_file'], 'r', encoding='utf-8') as f:
            # 使用 json.load() 从文件中加载 JSON 数据并转换为 Python 对象
            tasks = json.load(f)
    # 规划
    else:
        #数据解析－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－
        starttime = datetime.strptime(config['plan_time_start'], '%Y-%m-%d %H:%M:%S.%f').replace(tzinfo = utc) 
        starttime = convert_to_skyfield_time(starttime)
        planning_duration = config['planning_duration']

        if config['input_type'] =='LLM':
            #大模型输入
            LLM = create_LLM()
            with open(filename, 'r', encoding='utf-8') as file:
                user_input = file.read()  # 整个文件内容

            tasks,plan_time_start, planning_duration = LLM.parse_command_1(user_input)
            # tasks,plan_time_start, planning_duration = LLM.parse_command_1(user_input)
            config['plan_time_start']=plan_time_start
            config['planning_duration']=planning_duration
            starttime = convert_to_skyfield_time(plan_time_start)
        elif config['input_type'] =='remote_json':
            #json输入
            with open(filename, 'r', encoding='utf-8') as f:
                # 使用 json.load() 从文件中加载 JSON 数据并转换为 Python 对象
                tasks = json.load(f)

            if 'uplink_packet' in tasks:
                data = tasks['uplink_packet']['data']
                task_list = data.get('task_list', [])
                config_replace = data.get('satellite_config', {})
                if config_replace:
                    config.update(config_replace)
                if 'current_state' in data:
                    current_state = data['current_state']
                if not task_list:
                    raise ValueError('remote_json 中没有 task_list')
                tasks = pd.DataFrame(task_list)
                if 'time_constraints' in tasks.columns:
                    plan_time_start = tasks['time_constraints'].iloc[0]['task_start']
                    plan_time_end = tasks['time_constraints'].iloc[0]['task_end']
                    planning_duration = (datetime.strptime(plan_time_end, '%Y-%m-%d %H:%M:%S.%f') - datetime.strptime(plan_time_start, '%Y-%m-%d %H:%M:%S.%f')).total_seconds() / 3600
                    starttime = convert_to_skyfield_time(plan_time_start)
                    config['plan_time_start'] = plan_time_start
                    config['planning_duration'] = planning_duration
            else:
                area_wkt = tasks.get('areaPrompt') or tasks.get('area_prompt') or tasks.get('area')
                if area_wkt:
                    center_lon, center_lat = polygon_center_shapely(area_wkt)
                else:
                    center_lon = center_lat = None
                plan_time_start = datetime.strptime(tasks['expectedStartTime'], '%Y/%m/%d')
                plan_time_end = datetime.strptime(tasks['expectedEndTime'], '%Y/%m/%d')
                
                planning_duration = (plan_time_end-plan_time_start).total_seconds() / 3600
                plan_time_start = plan_time_start.strftime('%Y-%m-%d %H:%M:%S.%f')[:-3] 
                starttime = convert_to_skyfield_time(plan_time_start)
                task_params = {
                    "location": tasks['text'],
                    "LLA": [center_lat, center_lon] if center_lat is not None else tasks.get('LLA', [0, 0, 0]),
                    "task_priority": 1,
                    "time_priority": 1,
                    "quality_priority": 1,
                    "observation_mode": tasks.get("observation_mode", "continuous"),
                    "location_type": "point",
                }
                tasks = pd.DataFrame([task_params])  
                config['plan_time_start']=plan_time_start
                config['planning_duration']=planning_duration
        elif config['input_type'] =='On-orbit':
            with open(filename, 'r', encoding='utf-8') as f:
                # 使用 json.load() 从文件中加载 JSON 数据并转换为 Python 对象
                tasks_info = json.load(f)
            tasks= pd.DataFrame(tasks_info["uplink_packet"]["data"]["task_list"])
            config_replace = tasks_info["uplink_packet"]["data"]["satellite_config"]
            config.update(config_replace)
            starttime = datetime.strptime(config['plan_time_start'], '%Y-%m-%d %H:%M:%S.%f').replace(tzinfo = utc) 
            starttime = convert_to_skyfield_time(starttime)
            planning_duration = config['planning_duration']
            if config['task_time_Constraint']:
                for time_constraints in tasks["time_constraints"]:
                    time_constraints['task_start'] = convert_to_skyfield_time(time_constraints['task_start']).tt
                    time_constraints['task_end'] = convert_to_skyfield_time(time_constraints['task_end']).tt

            state_info = {}
            current_state = tasks_info["uplink_packet"]["data"]["current_state"]
            compute_satellites = {'SCS-01-01', 'SCS-01-02'}
            state_satellites = config.get('Observing_satellites') or config.get('connection_order', [])
            current_time_tt = convert_to_skyfield_time(current_state['current_time']).tt
            for satellite_id in dict.fromkeys(state_satellites):
                if satellite_id in compute_satellites:
                    continue
                state_info[satellite_id] = {}
                state_info[satellite_id]['current_time'] = current_time_tt
                state_info[satellite_id]['roll_angle'] = current_state['roll_angle']
            
        elif config['input_type'] =='local_json':
            #json输入
            with open(filename, 'r', encoding='utf-8') as f:
                # 使用 json.load() 从文件中加载 JSON 数据并转换为 Python 对象
                tasks = json.load(f)

            tasks = pd.DataFrame(tasks).T

        #excel输入
        elif config['input_type'] =='excel' or Path(filename).suffix.lower() != ".xlsx":
            tasks = read_excel(filename)

        if config["input_type"] != "On-orbit" :
            with open(os.path.join(config['WORKSPACE'],config['state_info_path']), 'r', encoding='utf-8') as file:
                #卫星侧摆角和能量
                state_info = json.load(file)
                for satellite_id in state_info:
                    state_info[satellite_id]['current_time'] = starttime.tt

        if 'LLA' not in tasks.columns:
            if 'lla' in tasks.columns:
                tasks = tasks.rename(columns={'lla': 'LLA'})
            elif {'lat', 'lon'}.issubset(tasks.columns):
                tasks['LLA'] = tasks.apply(lambda row: [row['lat'], row['lon']] + ([row['alt']] if 'alt' in tasks.columns and not pd.isna(row.get('alt')) else []), axis=1)
            else:
                raise KeyError(f"任务数据缺少 LLA 列，当前列: {list(tasks.columns)}")

        #坐标转换－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－
        if config['LLA_coord']=='GCJ-02':
            tasks = tasks.assign(LLA=tasks['LLA'].apply(convert_gcj02_to_wgs84))
            # tasks['LLA'] = tasks['LLA'].apply(convert_gcj02_to_wgs84)


        #更新海拔
        for index, task in tasks.iterrows():
            LLA = task['LLA'] #lat,lon
            location = task['location']

            if len(LLA)==3:
                pass
            else:
                #读取经纬度-海拔数据库--------------------------------------------------------
                LLA_dataset = read_excel(os.path.join(config['WORKSPACE'],config['LLA_dataset']))
                if LLA_dataset['location'].isin([location]).any() :
                    LLA_new = LLA_dataset[LLA_dataset['location']==location].loc[:,['lat','lon','alt']].values[0]
                    if np.linalg.norm(LLA_new[:2]-LLA[:2])<0.001:
                        LLA=LLA_new
            
                if len(LLA)==2:
                    alt = get_elevation(LLA[0],LLA[1]) 
                    if alt is not None:
                        LLA=LLA[:2]+[alt]  #根据经纬度补充海拔信息
                        new_row = {'location':location,'lat':LLA[0],'lon':LLA[1],'alt':LLA[2]}
                        LLA_dataset = LLA_dataset._append(new_row, ignore_index=True)
                        print(f'{location}获取海拔数据成功．')
                    else:
                        print(f'{location}获取海拔数据失败．')
                        LLA = LLA + [0]
                        # raise Exception(f'{location}获取海拔数据失败．')

                LLA_dataset.to_excel(
                    os.path.join(config['WORKSPACE'],config['LLA_dataset']),  # 文件名（可包含路径，如 './data/result.xlsx'）
                    sheet_name='Sheet1',  # 工作表名称（默认是 'Sheet1'）
                    index=False,          # 不保存行索引
                    engine='openpyxl'     # 指定引擎为openpyxl（处理.xlsx格式必需）
                )
            tasks.at[index, 'LLA'] = LLA

        #任务聚类－－－－－－－－－－－－－－
        if config['task_cluster']:
            tasks = cluster_by_distance(tasks, max_distance_km=10)
        else:
            tasks = tasks[['location', 'LLA', 'task_priority', 'time_priority',
            'quality_priority', 'observation_mode', 'location_type',
            'weather_forecast','time_constraints','onboard_processing']].copy()
            tasks['sub_LLA'] = tasks['LLA'].apply(lambda x: np.array(x)[np.newaxis,:])

    #云量更新------------------------------------------------------------------------
    env_tasks={}
    if config['cloud_planning']:
        for task_id, task in tasks.iterrows():
            #　星上，不更新云量，当存在云量数据直接读取
            if (not config['update_cloud']) and 'weather_forecast' in task.keys():
                Cloud_cover = task['weather_forecast']
                env_tasks[task_id]={}
                env_tasks[task_id]['time_stamp'] = np.array(Cloud_cover['time_stamp'])
                env_tasks[task_id]['cloud_cover'] = np.array(Cloud_cover['cloud_cover']).astype(np.float32)
            # 地面，每次都更新云量
            elif config['update_cloud']:
                LLA = task['LLA']
                info = ','.join(task['location'])
                duration = config['planning_duration']
                if config['cloud_api']==1:
                    env_tasks[task_id] = fetch_weather_caiyun(LLA[0],LLA[1],duration)
                else:
                    env_tasks[task_id] = fetch_weather_hefeng(LLA[0],LLA[1],duration)
                print(f'{info}云量更新.')

    tasks = tasks.to_dict('index')

    # 规划开始时间（tt时间）,任务,云量态势
    task_plan_info = {'time_stamp':starttime,'planning_duration':planning_duration,"state_info": state_info,'tasks':tasks,'env_tasks':env_tasks}
    return task_plan_info


def task_plan_simulation(nums,timestart):
    np.random.seed(1)
    task_id = np.arange(nums)
    tasks={}
    for i in range(nums):
        tasks[str(i)]={}
        tasks[str(i)]["LLA"] = np.random.random(3)*[360,160,360]-[180,80,0]
        tasks[str(i)]["task_priority"] = np.random.randint(1, 6)
        tasks[str(i)]["time_priority"] = np.random.randint(1, 6)
        tasks[str(i)]["Quality_priority"] = np.random.randint(1, 6)
        # tasks[str(i)]["Validity_period"] = 
        tasks[str(i)]["Observation_mode"] = random.sample(['single','continuous'],1)[0]
        tasks[str(i)]["location_type"] = random.sample(['point','region'],1)[0]
        tasks[str(i)]["location_diameter"] = np.random.randint(1, 100)
    env_tasks = {}
    """ 输出依次是:
    task_id,
    time_start,time_end,
    Longitude,latitude,altitude,
    task_priority,  等级1-5, 各项任务的重要性,5代表重要性很高
    time_priority,  等级1-5 ,5代表时间优先级很高
    Quality_priority, 等级1-5 ,5代表拍摄质量优先级很高
    Observation_mode  观测模式1=单次,2=持续
    """
    return tasks,env_tasks

def extract_time(filename):
    time_str = filename.split(' ')[0] + ' ' + filename.split(' ')[1]
    return datetime.strptime(time_str, '%Y-%m-%d %H:%M:%S.%f')


def dict2json(obj):
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    elif isinstance(obj, np.float32):
        return float(obj)
    elif isinstance(obj, list):
        return [dict2json(item) for item in obj]
    elif isinstance(obj, dict):
        return {key: dict2json(value) for key, value in obj.items()}
    else:
        return obj

def dict2list(data):
    flattened = []
    for item in data:
        if isinstance(item, (tuple, list, np.ndarray)):
            flattened.extend(dict2list(item))
        else:
            flattened.append(item)
    return flattened

def simulation_cmd(config):
    blender_path = config['blender_path']
    script_path = os.path.join(config['WORKSPACE'],'blender_sim.py')
    working_dir = config['WORKSPACE']

    # 执行命令
    if config['opensimulation']:
        command = [blender_path,"--python", script_path]  
    else:
        command = [blender_path,"-b","--python", script_path] #-b 后台显示

    subprocess.run(
        command,     
        cwd=working_dir,  # 关键：设置工作目录
        check=True,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )

def simulation_cmd_execute():
    # 创建线程
    thread = threading.Thread(target=simulation_cmd)
    # 启动线程
    thread.start()

#kill进程,释放端口
def release_ports(start_port, end_port):
    for port in range(start_port, end_port + 1):
        try:
            # 查找占用端口的进程
            result = subprocess.run(['lsof', '-i', f':{port}'], capture_output=True, text=True)
            output = result.stdout
            if output:
                # 使用正则表达式提取 PID
                match = re.search(r'(\d+)', output)
                if match:
                    pid = match.group(1)
                    # 终止进程
                    subprocess.run(['kill', '-9', pid], check=True)
                    print(f"已释放端口 {port}，终止进程 ID 为 {pid} 的进程。")
                else:
                    print(f"无法找到占用端口 {port} 的进程的 PID。")
            else:
                # print(f"端口 {port} 未被占用。")
                pass
        except subprocess.CalledProcessError as e:
            print(f"在释放端口 {port} 时出错: {e}")
        except Exception as e:
            print(f"发生未知错误: {e}")

def id2name(id):
    id = str(int(id))
    if len(id)==1:
        name = 'SCS-01-0'+id
    else:
        name = 'SCS-01-'+id
    return name

def name2id(name):
    # print(name)
    id = int(name.split('-')[-1])
    return id

# 计算星地链接最小仰角对应的地心角
def calculate_geocentric_angle(R, r, theta_deg):
    """
    根据公式计算地心角 x
    
    参数:
        R: 地球半径 (km)
        r: 卫星地心距 (km) = R + 轨道高度
        theta_deg: 仰角 (度)
    
    返回:
        地心角 x (度)
    """
    # 转换为弧度
    theta_rad = math.radians(theta_deg)
    
    # 计算中间量
    tan_theta = math.tan(theta_rad)
    cos_theta = math.cos(theta_rad)
    
    # 计算平方根内的表达式
    # 注意：r^2 / cos^2(θ) - R^2 必须非负才有实数解
    sqrt_arg = (r**2) / (cos_theta**2) - R**2
    
    if sqrt_arg < 0:
        raise ValueError(f"无实数解：√({sqrt_arg:.6f}) 为负数。仰角 {theta_deg}° 可能过大。")
    
    sqrt_val = math.sqrt(sqrt_arg)
    
    # 计算分子
    numerator = r * tan_theta - sqrt_val
    
    # 计算分母
    denominator = R + r
    
    # 计算 atan 的参数
    atan_arg = numerator / denominator
    
    # 计算地心角（弧度）
    x_rad = -2 * math.atan(atan_arg)
    
    # 转换为度
    x_deg = math.degrees(x_rad)
    
    return x_deg

if __name__ == "__main__":
    import yaml
    # latitude = 30.2484 * u.deg  # 纬度
    # longitude = 120.1533 * u.deg  # 经度
    # height = 7 * u.km  # 海拔高度
    # l=LLA2ECEF(latitude,longitude,height)
    # print(l)

    # config_path = "./config/satellite_config.yaml"
    # with open(config_path) as file:
    #     config = yaml.full_load(file)
    # # task_path = 'dataset/task/task_plan_hangzhouzhan.json'
    # # task_path = "dataset/task/蚂蚁森林.xlsx"
    # task_path = 'dataset/task/task_plan_hangzhou.json'
    # point_tasks = task_plan_load(task_path,config)

    # point_tasks = task_plan_simulation(10,1)
    # print (point_tasks)

    # simulation_cmd_execute()

    task_path = 'dataset/task/3D打印星.json'
    config_path = 'config/satellite_config_3D打印星.yaml'
    with open(config_path) as file:
        config = yaml.full_load(file)
    task_plan_load(task_path,config)
