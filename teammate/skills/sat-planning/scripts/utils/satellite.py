
import math
import time
import json
import os

import re
import numpy as np
import logging
import faiss
from sklearn.cluster import DBSCAN
import copy
from multiprocessing import Pool
import threading
import pandas as pd

from utils.util import *
from utils.tanslation import *
from utils.skyfield_pkg import *
from utils.update_tle import get_tles
from satellite_plan_GA import GeneticAlgorithm
from utils.task_merge import *
from utils.mongo_data import get_cached_mongo_data
from utils.OrbitDetermination import OrbitDeterminationTrajectory

from utils.load_base_config import *
if config_base['simple_mode']:   # 在轨模式等可以不导入
    from .show import *
    from .message_util import *

logger = logging.getLogger(__name__)

# 云量检测
# import torch
# import torchvision.io as io
# import torchvision.transforms as transforms
# from Cloud_Cover_Estimation.model import UNet
# 卫星实例
class Satellite():
    def __init__(self, id,      #卫星id
                    tle_line1, tle_line2,   #卫星轨道
                    config,
                    lock_photo,       #相机线程锁,单线程渲染
                    start_time,   #仿真开始时间
                    ):
        self.id = id
        self.satellite_trajectory = Satellite_trajectory(
            name=id,
            tle_line1=tle_line1,
            tle_line2=tle_line2
        )
        self.start_time = start_time
        self.current_time = start_time
        self.last_update_time = self.start_time  # 初始化最后更新时间为起始时间

        self.connection_order = config['connection_order']  # 自定义连接顺序
        self.planning_duration = config['planning_duration']
        self.plan_time_unit = config['plan_time_unit']
        self.simulation_acc = config['simulation_acc']  # 仿真加速因子
        self.simulation_time_unit = config['simulation_time_unit']
        self.roll_velocity = config['satellite_roll']['roll_velocity'] #0.2  # 侧摆速度，单位：度/秒
        self.time_unit = config['plan_time_unit'] #1  #规划精度1s
        self.satellite_plan = config['satellite_plan']
        self.cloud_replanning = config['cloud_replanning'] 
        self.opencamera = config['opencamera']  #True,开启相机任务,否则不执行拍照只执行侧摆
        self.WORKSPACE = config['WORKSPACE']
        # 初始姿态设置
        # 相机位于-Z轴,通信位于Y轴
        # Y 轴（翻滚角）平行于轨道，-Z 轴（偏航角）指向地心
        # 太阳能帆板位于X轴
        self.attitude = np.array([[1,0,0,],[0,1,0],[0,0,1]])  # 初始姿态，(rx, ry, rz) 分别为俯仰角、翻滚角、偏航角
        self.current_roll = 0  # 当前翻滚角（绕Y轴）
        self.target_roll = [TT2UNIX(self.start_time), 0]  # 目标姿态定义为绕Y轴的翻滚角，-Z轴相对指向地心时角度为0
        # 太阳能帆板控制
        self.solar_array_attitude = (0, 0, 0)  # 初始姿态，(rx, ry, rz) 分别为俯仰角、翻滚角、偏航角
        self.current_solar_roll = 0  # 当前翻滚角（绕Y轴）
        self.target_solar_roll = [TT2UNIX(self.start_time), 0]  # 目标姿态定义为绕Y轴的翻滚角，-Z轴相对指向地心时角度为0
        #线程锁
        self.lock_photo = lock_photo
        # self.lock = threading.Lock()
        self.task_update_lock = threading.Lock()
        # 模型初始化
        # self.Cloud_Cover_Estimation_init()
        self.execute_list = []
        self.output = []   #update_state的输出

        #环境态势
        self.env_situation = Env_situation(self.cloud_replanning)

        #开启任务管理器
        task_thread = threading.Thread(target=self.task_manager, daemon=True)
        task_thread.start()

        #执行任务
        self.execute_list = []
        #已经执行任务
        self.execute_history=[]
        self.task_update_excute = False
        # 打印调试信息以验证姿态变化
        log_file = self.WORKSPACE + f"/logs/satellite_{self.id}.log"
        handler = logging.FileHandler(log_file)
        handler.setLevel(logging.INFO)
        formatter = logging.Formatter('[%(custom_time)s] [%(levelname)s] %(message)s', datefmt='%Y-%m-%d %H:%M:%S')
        handler.setFormatter(formatter)
        self.logger = logging.getLogger(f"Satellite_{self.id}")
        self.logger.setLevel(logging.INFO)
        self.logger.addHandler(handler)
        # self.logger.info('-------------------------start simulation------------------------------------', extra={'custom_time': TT2ISOT(self.current_time)})

    def get_position_velocity(self,current_time):
        position,velocity = self.satellite_trajectory.get_ECEF_position(current_time)
        return position,velocity

    def get_position_velocity_period(self,start_time,delta,planning_duration):
        """
        计算卫星在24小时内每隔1分钟的位置点。

        功能描述：
        - 使用SGP4模型高效计算卫星位置。
        - 时间范围：24小时，时间间隔：1分钟（60秒）。
        - 输出格式：[(timestamp, (x, y, z)), ...]，其中timestamp为时间戳，(x, y, z)为卫星位置坐标。

        返回:
            list: 包含时间戳和对应位置坐标的列表。
        """
        satellite_PVs,lla = self.satellite_trajectory.generate_time_period_position_velocity( start_time=start_time,delta=delta,duration=planning_duration)
        return satellite_PVs,lla
    
    def get_pose(self,position,velocity,roll):    
       # 更新卫星姿态,将翻滚角转姿态-------------------------------------------------------------------
        # ECI（地心惯性坐标系）下,计算卫星姿态
        # 定义目标方向向量
        velocity_unit = velocity / np.linalg.norm(velocity)  # 归一化速度向量
        earth_center_vector = position / np.linalg.norm(position)  # 指向地心的单位向量

        # 翻滚逻辑：从初始状态 earth_center_vector 开始，沿 velocity_unit 方向旋转到目标角度
        target_z_axis = rotate_vector_around_axis(earth_center_vector, velocity_unit, roll)

        # 初始化旋转矩阵
        R = np.zeros((3, 3))
        R[:, 1] = velocity_unit  # 新Y轴对齐速度向量
        # R[:, 2] = earth_center_vector  # 初始状态：新-Z轴指向地心 (翻滚角为0度)
        # 旋转
        R[:, 2] = target_z_axis
        R[:, 0] = np.cross(R[:, 1], R[:, 2])  # 新X轴由新Y和新Z叉乘得到

        #ECEF坐标系,位置,姿态
        return R
    
    def update_state(self, current_time):
        if self.id == 'SCS-01-03':
            pass
        self.current_time = current_time
        # 以恒定速度更新卫星翻滚角-------------------------------------------------------------------
        target_roll = self.target_roll[1]  # 目标翻滚角
        delta_roll = target_roll - self.current_roll  # 计算最短路径
        max_delta = self.roll_velocity * (current_time - self.last_update_time)*86400  # 基于上次更新时间
        # 确保 max_delta 和 delta_roll 的符号一致
        signed_max_delta = math.copysign(min(abs(max_delta), abs(delta_roll)), delta_roll)
        # 更新当前翻滚角
        self.current_roll = self.current_roll + signed_max_delta

        # # 以恒定速度更新帆板角度----------------------------------------------------------------------
        # target_solar_roll = self.target_solar_roll[1]  # 目标翻滚角
        # delta_roll = (target_solar_roll - self.current_solar_roll + 180) % 360 - 180  # 计算最短路径
        # max_delta = self.solar_roll_velocity * (current_time - self.last_update_time)  # 基于上次更新时间
        # signed_max_delta = math.copysign(min(abs(max_delta), abs(delta_roll)), delta_roll)
        # self.current_solar_roll = (self.current_solar_roll + signed_max_delta) % 360

        #
        position,velocity = self.get_position_velocity(current_time)
        attitude = self.get_pose(position,velocity,self.current_roll)

        # 更新最后更新时间
        self.last_update_time = current_time
        
        # 更新输出
        # self.output = [current_time, self.position, self.attitude,self.current_roll,self.current_solar_roll]
        self.output = [TT2UNIX(current_time), position, attitude,self.current_roll]
        # print(self.output)
        return self.output

    def get_state(self):
        """获取卫星的当前状态，包括位置和姿态"""
        output = copy.copy(self.output)
        satellite_state = {
                'current_time':output[0],
                'position': output[1],
                'attitude': output[2],
                'roll_angle': output[3],
                # 'solar_array_angle':output[4],
                'energy_allow': 0.4,
            }
        return satellite_state
        
    def set_satellite_attitude(self, angle):
        """设置新的目标姿态角度（绕Y轴的翻滚角）"""
        # self.logger.info(f"Satellite {self.id} set target attitude with roll angle {angle}°", extra={'custom_time': TT2ISOT(self.current_time)})
        # with self.lock:
        timestamp = TT2UNIX(self.current_time)
        self.target_roll = [timestamp, angle]

    def set_solar_array_angle(self,angle):
        """设置新的太阳能帆板角度"""
        self.logger.info(f"Satellite {self.id} set solar array with angle {angle}°", extra={'custom_time': TT2ISOT(self.current_time)})
        # with self.lock:
        timestamp = self.current_time
        self.target_solar_roll = [timestamp, angle ]
                
    def get_image(self,params):
        """通过TCP/IP控制指定相机拍照"""
        task_id,task_type,p1x,p1y,p1z,p2x,p2y,p2z = params.split(',')
        # self.logger.info(f"Satellite {self.id} agent get image", extra={'custom_time': TT2ISOT(self.current_time)})
        logger.info(f'satellite {self.id} start taking photo in task {task_id}')
        # 创建TCP/IP连接
        if self.opencamera:
            with self.lock_photo:
                command = f"TAKE_PHOTO {task_id} {task_type} {TT2UNIX(self.current_time)} {p1x} {p1y} {p1z} {p2x} {p2y} {p2z}"
                send_command_via_tcp(command, satellite_id=self.id,env='simulation')
            # 解析返回的数据
        pass

    def task_update(self, task_data):
        """使用新任务更新卫星的任务列表，并通过 TCP/IP 传播给邻居卫星"""
        
        with self.task_update_lock:
            self.task_update_excute = True
            
            self.env_tasks = task_data.get("env_tasks", {})
            execute_cmds = task_data.get("execute_cmd", {})
            self.tasks = task_data.get("tasks", {})

            #更新态势记录
            self.env_situation.create_situation(self.env_tasks)
            execute_cmd = execute_cmds.get("task", {})
            #删除规划过程中已经执行完的指令
            self.execute_list = []
            if self.id in list(execute_cmd.keys()):
                execute_list = execute_cmd[self.id]

                for task in execute_list:
                    # 任务格式匹配,提取参数,避免丢包
                    task_pattern = r'^\s*T:(?P<timestamp>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(?:\.\d+)?)\s+C:(?P<action>\w+)\s+P:(?P<params>.+?)\s*$'
                    match = re.match(task_pattern, task)
                    if not match:
                        self.logger.error("Invalid task format", extra={'custom_time': TT2ISOT(self.current_time)})
                        continue

                    timestamp = match.group('timestamp')
                    action = match.group('action')
                    params = match.group('params')

                    timestamp_unix = ISOT2UNIX(timestamp)

                    execute_state = True
                    #判断是同一个指令
                    for execute_history_ in self.execute_history[-10:]:
                        timestamp_unix_ = ISOT2UNIX(execute_history_[0])
                        if abs(timestamp_unix_-timestamp_unix)<30 and execute_history_[1]==action :
                            execute_state = False
                    
                    if execute_state:
                        self.execute_list.append([timestamp,action,params])
            indent = '                                        '
            self.logger.info(f"Satellite {self.id} updating tasks: \n{indent}%s",f"\n{indent}".join(map(str,self.execute_list)), extra={'custom_time': TT2ISOT(self.current_time)})
            # self.task_update_excute = False

        # 所有卫星任务同步
        satellite_cur = execute_cmds.get("satellite_cur")
        if satellite_cur is not None:
            # 定义传播方向
            try:
                current_index = self.connection_order.index(self.id)
                left_neighbor = self.connection_order[current_index - 1] if current_index > 0 else None
                right_neighbor = self.connection_order[current_index + 1] if current_index < len(self.connection_order) - 1 else None
            except ValueError:
                left_neighbor = None
                right_neighbor = None

            # Log neighbor information for debugging
            self.logger.info(f"Satellite {self.id}: Left Neighbor = {left_neighbor}, Right Neighbor = {right_neighbor}", extra={'custom_time': TT2ISOT(self.current_time)})

            # Determine which neighbor to propagate to
            if self.id == satellite_cur:
                # Start satellite propagates to both neighbors
                neighbors_to_propagate = [left_neighbor, right_neighbor]
            elif self.connection_order.index(self.id) > self.connection_order.index(satellite_cur):
                # Propagate to left neighbor (clockwise direction)
                neighbors_to_propagate = [right_neighbor]
            else:
                # Propagate to right neighbor (counter-clockwise direction)
                neighbors_to_propagate = [left_neighbor]

            # Remove None values from neighbors_to_propagate
            neighbors_to_propagate = [n for n in neighbors_to_propagate if n is not None]

            for neighbor_id in neighbors_to_propagate:
                try:
                    # Call task_update on neighbor satellite via TCP/IP
                    command = f"TASK_UPDATE {json.dumps(task_data)}"
                    send_command_via_tcp(command, satellite_id=neighbor_id)
                    self.logger.info(f"Called task_update on Satellite {neighbor_id}", extra={'custom_time': TT2ISOT(self.current_time)})
                except Exception as e:
                    self.logger.error(f"Failed to call task_update on Satellite {neighbor_id}: {str(e)}", extra={'custom_time': TT2ISOT(self.current_time)})

    def task_manager(self):
        """管理并执行任务列表中的任务"""

        while True:
            # 空任务列表,跳过后续程序
            while len(self.execute_list)==0:
                time.sleep(self.simulation_time_unit)
                

            # 输出第一项任务,按时间排序
            with self.task_update_lock:
                if len(self.execute_list)>0:
                    task = self.execute_list.pop(0)
                else:
                    task = None
            
            if task:
                if self.id == 'SCS-01-03':
                    pass
                timestamp = task[0]
                action = task[1]
                params = task[2]
                timestamp = ISOT2UNIX(timestamp)

                self.task_update_excute = False
                while TT2UNIX(self.current_time) < timestamp:
                    if self.task_update_excute :   #执行task update 会中断当前任务,除了第一次规划的task update
                        break
                    time.sleep(self.simulation_time_unit)

                if not self.task_update_excute:
                    self.execute_history.append(task)
                    self.task_execution(action, params, timestamp)
                
    def task_execution(self, action, params, task_time):     #不能加断点
        """根据动作和参数执行特定任务"""
        self.logger.info(f"Satellite {self.id} executing task: C:{action} P:{params}", extra={'custom_time': TT2ISOT(self.current_time)})
        try:
            if action == "SET_ATTITUDE":
                self.set_satellite_attitude(float(params))
            elif action == "GET_IMAGE":
                self.get_image(params)   #task id

                if self.cloud_replanning:
                    #根据图片推理得到的云层厚度
                    # #获取拍摄的照片
                    # img_path = self.WORKSPACE + f'/dataset/task/{params}/'

                    # #照片云判
                    # Cloud_Cover = self.Cloud_Cover_Estimation(img_path)
                    Cloud_pre = np.random.randint(1, 10, size=1)[0]
                    
                    #环境态势记录的云层厚度
                    task_id = params.split(',')[0]
                    clound_task = self.env_situation.get_cloud_cover([task_time],task_id)[0]   
                    cloud_diff = clound_task - Cloud_pre
                    # cloud_diff = random.random()*3
                    self.logger.info(f"cloud diff: {cloud_diff}", extra={'custom_time': TT2ISOT(self.current_time)})
                    if abs(cloud_diff)>2 and (Cloud_pre-7)*(clound_task-7)<0 : # 云量发生大的变化 且 不可见/不可见切换
                        logger.info(f"task:{task_id} cloud {clound_task} change to {Cloud_pre},founded by satellite:{self.id}")
                        self.logger.info(f"cloud update on Satellite {self.id}", extra={'custom_time': TT2ISOT(self.current_time)})
                        # 更新云量曲线
                        env_tasks = self.env_situation.update_situation(task_id,task_time,cloud_diff)

                        try:
                            # 重规划
                            task_plan_info = {'time_stamp':self.current_time ,'tasks':self.tasks,'env_tasks':env_tasks}
                            command = f"TASK_PLAN {json.dumps(dict2json(task_plan_info))}"
                            send_command_via_tcp(command, satellite_id=self.satellite_plan)   #规划器端口
                            self.logger.info(f"Called TASK_PLAN ", extra={'custom_time': TT2ISOT(self.current_time)})
                        except Exception as e:
                            self.logger.error(f"Failed to call TASK_PLAN: {str(e)}", extra={'custom_time': TT2ISOT(self.current_time)})
            else:
                self.logger.error("Unknown task command", extra={'custom_time': TT2ISOT(self.current_time)})
        except Exception as e:
            self.logger.error(f"Error executing task: {str(e)}", extra={'custom_time': TT2ISOT(self.current_time)})
        
        pass

    # def Cloud_Cover_Estimation_init(self):
    #     weight_path = self.WORKSPACE + '/Cloud_Cover_Estimation/model.pt'
    #     # # model
    #     device = torch.device('cuda:0')
    #     model = UNet(n_channels=1, n_classes=2)
    #     model.load_state_dict(torch.load(weight_path))
    #     model.to(device)
    #     model.float().eval()
    #     self.model_Cloud_Cover_Estimation = model

    # def Cloud_Cover_Estimation(self,img_path):
    #     files = os.listdir(img_path)
    #     image_files = [file for file in files if f'satellite id:{self.id}.png' in file]
    #     image_file = sorted(image_files, key=extract_time)[-1]
    #     image = io.read_image(img_path+image_file).float().unsqueeze(0).cuda()[:,:3] / 255.0

    #     transform = transforms.Compose([
    #         transforms.Grayscale(num_output_channels=1),
    #     ])
    #     image = transform(image)

    #     with torch.no_grad():
    #         logits: torch.Tensor = self.model_Cloud_Cover_Estimation(image)
    #         pred = torch.argmax(logits, dim=1)
    #         Cloud_Cover = torch.sum(pred == 1)/pred.numel()
    #     return float(Cloud_Cover.cpu())*10
                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      
#　仿真层
class SatelliteLinks_simulation(Satellite,Satellite_trajectory):
    def __init__(self, config, start_time, lock_photo):
        self.id = 'SatelliteLinks_simulation'
        self.satellites = []
        self.start_time = start_time  #time.time()
        self.lock_photo=lock_photo

        self.config = config
        self.planning_duration = config['planning_duration']
        self.connection_order = config['connection_order']  # 自定义连接顺序
        self.simulation_acc = config['simulation_acc']  # 仿真加速因子
        self.simulation_time_unit = config['simulation_time_unit']
        self.num_satellites = len(config['connection_order'])
        self.cloud_planning = config['cloud_planning'] 
        self.WORKSPACE = config['WORKSPACE']
        # Read TLE data from file

        self.celestial_trajectory = Celestial_trajectory(self.WORKSPACE)

        self.current_time = self.start_time
        self.env_situation = Env_situation(self.cloud_planning)
        self.tasks = []
        self.Situation = {}

        if self.config['orb_propage']=='V1' or self.config['opensimulation']:
            self.create_satellites()
        
        log_file = self.WORKSPACE + f"/logs/satellite_simulation.log"
        log_dir = os.path.dirname(log_file)
        os.makedirs(log_dir, exist_ok=True)
        handler = logging.FileHandler(log_file)
        handler.setLevel(logging.INFO)
        formatter = logging.Formatter('[%(custom_time)s] [%(levelname)s] %(message)s', datefmt='%Y-%m-%d %H:%M:%S')
        handler.setFormatter(formatter)
        self.logger = logging.getLogger(f"Satellite_simulation")
        self.logger.setLevel(logging.INFO)
        self.logger.addHandler(handler)
        # self.logger.info('-------------------------start simulation------------------------------------', extra={'custom_time': TT2ISOT(self.current_time)})

    def create_satellites(self):
        # 自动匹配tle
        tles = get_tles(self.config)

        # Parse TLE data into satellite objects
        for id in self.connection_order:
            line1 = tles[id][0]
            line2 = tles[id][1]
            satellite = Satellite(id,      #卫星id
                                  line1, line2,   #卫星轨道
                                  self.config,
                                  self.lock_photo,       #相机线程锁,单线程渲染
                                  self.start_time,   #仿真开始时间
                                  )  

            self.satellites.append(satellite)

    def update_states(self,current_time):
        """Update positions of all satellites with acceleration, following connection order"""
        cloud_covers = {}
        satellite_state = {}

        # 更新卫星位姿
        for satellite in self.satellites:
            satellite.update_state(current_time)
            satellite_state[satellite.id] = satellite.get_state()
        
        # 更新任务点环境态势
        for task in self.tasks:
            cloud_cover = self.env_situation.get_cloud_cover([current_time], int(task[0]))
            cloud_covers[task[0]] = cloud_cover[0]  # 不能用 int,否则不能json.dumps

        sun_position = self.get_sun_position(current_time)

        self.Situation['sun_position'] = sun_position
        self.Situation['satellite_state'] = satellite_state
        self.Situation['cloud_covers'] = cloud_covers

    def update_states_loop(self):
        while True:
            with self.lock_photo:
                self.current_time = time_step(start_time = self.current_time,delta=int(self.simulation_time_unit*self.simulation_acc))
            self.update_states(self.current_time)    #计算耗时0.078
            time.sleep(self.simulation_time_unit)   
    
    def start_simulation(self):
        simulation_thread = threading.Thread(target=self.update_states_loop, daemon=True)
        simulation_thread.start()

    def get_sun_position(self,current_time):
        sun_position = self.celestial_trajectory.get_sun_position(current_time)
        return sun_position
    
    def get_all_state(self):
        """Get positions of all satellites, following connection order"""

        return self.Situation
    
    def print_state(self, interval=0.5):
        """Periodically print the state of all satellites and Earth's attitude, following connection order"""
        while True:
            time.sleep(interval)
            states = self.get_all_state()
            # elapsed_time = self.current_time - self.start_time
            logger.info("\n--- logger.infoing Satellite States ---")
            for sat_id in self.connection_order:
                if sat_id in states:
                    state = states[sat_id]
                    logger.info(f"Satellite {sat_id}:")
                    logger.info(f"  Position: {state[sat_id]['position']}")
                    logger.info(f"  Attitude: {state[sat_id]['attitude']}°")
                    logger.info(f"  Target_attitude: {state[sat_id]['target_attitude']}°")

    def save_Situation(self):
        with open(self.WORKSPACE+'/output/Satellite_Situation.json', 'w') as f:
            data = dict2json(self.Situation)
            json.dump(data, f, indent=4)

# 星链规划层
class SatelliteLinks_planning():
    def __init__(self,satelliteLinks_simulation,config,start_time,lock_photo):
        self.id = 'SatelliteLinks_planning'

        self.satelliteLinks_simulation = satelliteLinks_simulation
        self.env_situation = satelliteLinks_simulation.env_situation
        self.current_time = satelliteLinks_simulation.current_time #打印log

        self.start_time = start_time
        self.lock_photo=lock_photo
        self.config = config
        self.connection_order = config['connection_order']  # 自定义连接顺序
        self.planning_duration = config['planning_duration']
        self.simulation_acc = config['simulation_acc']  # 仿真加速因子
        self.swath_width = config['swath_width']
        self.roll_velocity = config['satellite_roll']['roll_velocity'] #0.2  # 侧摆速度，单位：度/秒
        self.max_roll_angle = config['satellite_roll']['max_roll_angle'] #30   #卫星最大翻滚角
        self.time_unit = config['plan_time_unit'] #1  #规划精度1s
        self.num_satellites = len(config['connection_order'])
        self.Observing_satellites_id = config['Observing_satellites']
        self.Observing_satellites_nums = len(config['Observing_satellites'])
        self.Earth_Radius = config['Earth_Radius']
        self.satellite_plan_id = config['satellite_plan_id']
        self.show_point = config['show_3Dpoint']
        self.opensimulation = config['opensimulation']
        self.simulation_platform = config['simulation_platform']                           
        self.orb_propage = config['orb_propage']
        self.task_uuid = config['simulation_platform_taskUuid']
        self.continue_task_plan_file = config['continue_task_plan_file']
        self.orb_repropage = config['orb_repropage']
        self.solar_angle_threshold = config['solar_angle_threshold']
        self.cloud_thickness_threshold = config['cloud_thickness_threshold']
        self.point_duration = config['point_duration']
        self.planning_save_path = config['planning_save_path']
        self.planning_undo_save_path = config['planning_undo_save_path']
        self.show_map = config['show_map']
        self.cloud_planning = config['cloud_planning']
        self.ground_station = config['ground_station']
        self.plan_ground_link = config['plan_ground_link']
        self.orb_Determination = config['orb_Determination']
        self.task_time_Constraint = config['task_time_Constraint']
        self.WORKSPACE = config['WORKSPACE']
        self.eop_path = os.path.join(self.WORKSPACE,config['eop_path'])
        self.ground_link_save_path = config['ground_link_save_path']
        self.output_type = config['output_type']
        # 新增定轨模块配置
        if self.orb_propage == 'V3':
            self.orbit_determination_dir = config['orbit_determination_dir']

        self.satellite_roll_planner = GeneticAlgorithm(config)
        self.celestial_trajectory = Celestial_trajectory(self.WORKSPACE)

        log_file = self.WORKSPACE + f"/logs/satellite_planning.log"
        handler = logging.FileHandler(log_file)
        handler.setLevel(logging.INFO)
        formatter = logging.Formatter('[%(custom_time)s] [%(levelname)s] %(message)s', datefmt='%Y-%m-%d %H:%M:%S')
        handler.setFormatter(formatter)
        self.logger = logging.getLogger(f"Satellite_planning")
        self.logger.setLevel(logging.INFO)
        self.logger.addHandler(handler)
        # self.logger.info('-------------------------start simulation------------------------------------', extra={'custom_time': TT2ISOT(self.current_time)})

    # 卫星轨道外推，获取位置速度
    def get_satellite_RVs_period_v1(self,start_time,delta,planning_duration): #输入规划开始时间，点间隔，规划时长（h）
        self.satellites = self.satelliteLinks_simulation.satellites
        satellites_PVs={}
        satellites_subpoints={}
        for satellite in self.satellites:
            satellite_PVs,lla = satellite.get_position_velocity_period(start_time,delta,planning_duration)
            satellites_PVs[satellite.id] = satellite_PVs
            satellites_subpoints[satellite.id] = lla

        # self._save_orbit_determination_data(satellites_PVs, satellites_subpoints)

        return satellites_PVs,satellites_subpoints

    def get_satellite_RVs_period_v2(self,start_time,delta,planning_duration): 
        time_start = time.time()
        start_time_utc = SKUNIX2datetime(start_time.tt)
        mongo_data = get_cached_mongo_data(start_time_utc,delta,planning_duration)

        satellites_PVs = {}
        satellites_subpoints = {}
        # positions_vector = LLA2ECEF_batch(mongo_data)  #可以，但是速度优化空间很小
        # 使用LLA
        # for satelite_id in self.Observing_satellites_id:
        #     data = mongo_data[satelite_id]
        #     satellites_subpoints[satelite_id] = data[:,1:3]

        #     positions_vector = LLA2ECEF(data[:,1:4])
        #     velocity_vector = positions_vector[1:]-positions_vector[0:-1]
        #     satellites_PVs[satelite_id] = np.hstack((positions_vector[:-1],velocity_vector))

        # 使用j2000坐标系
        time_tt = UTCUNIX2SKUNIX_batch(mongo_data[self.Observing_satellites_id[0]][:,0]/1000)
        for satelite_id in self.Observing_satellites_id:
            data = mongo_data[satelite_id]
            positions_vector = data[:,1:4]
            velocity_vector = data[:,4:7]
            satellites_PV,satellites_subpoint = j20002ECEF_subpoint(time_tt,positions_vector,velocity_vector)
            satellites_subpoints[satelite_id] = satellites_subpoint[:, 1:3]
            satellites_PVs[satelite_id] = satellites_PV

        self._save_orbit_determination_data(satellites_PVs, satellites_subpoints)
        logger.info(f'轨迹转换时间:{time.time()-time_start}')
        return satellites_PVs,satellites_subpoints
    
    def get_satellite_RVs_period_v3(self,start_time,delta,planning_duration):
        """
        使用定轨模块生成卫星轨迹（精确版本）
        """
        satellites_PVs = {}
        satellites_subpoints = {}
        
        logger.info(f"开始使用定轨模块生成 {len(self.Observing_satellites_id)} 颗卫星的轨迹...")
        
        for satellite_id in self.Observing_satellites_id:
            logger.info(f"处理卫星: {satellite_id}")
            orbit_det = OrbitDeterminationTrajectory(
                satellite_id=satellite_id,
                orbit_determination_dir=self.orbit_determination_dir
            )
            if self.orb_Determination:
                # 初始化定轨模块
                # 1. 运行定轨和外推模块（如果需要）
                orbit_det.run_orbit_determination(start_time, planning_duration, delta)

            # 2. 获取外推轨迹
            trajectory, subpoints = orbit_det.generate_trajectory(
                start_time=start_time,
                duration_seconds=planning_duration,
                delta_seconds=delta
            )
            
            if trajectory is not None and subpoints is not None:
                # 存储轨迹数据（保持与现有系统格式一致）
                satellites_PVs[satellite_id] = trajectory
                
                # 现有系统期望格式: [纬度, 经度] 或 [时间, 纬度, 经度]
                satellites_subpoints[satellite_id] = subpoints[:, 1:3]  # 只取纬度和经度
                logger.info(f"卫星 {satellite_id} 定轨轨迹生成完成: {len(trajectory)} 个点")
        
        # 保存到文件
        self._save_orbit_determination_data(satellites_PVs, satellites_subpoints)
        
        return satellites_PVs, satellites_subpoints

    def _save_orbit_determination_data(self, satellites_PVs, satellites_subpoints):
        """保存定轨数据到文件"""
        try:
            # 保存轨迹数据
            satellites_PVs_json = dict2json(satellites_PVs)
            file_path = self.WORKSPACE + '/output/satellites_PVs_orbit_det.json'
            with open(file_path, 'w', encoding='utf-8') as file:
                json.dump(satellites_PVs_json, file, indent=4, ensure_ascii=False)
            # print(f"轨迹数据保存到: {file_path}")
            
            # 保存星下点数据
            satellites_subpoints_json = dict2json(satellites_subpoints)
            file_path = self.WORKSPACE + '/output/satellites_subpoints_orbit_det.json'
            with open(file_path, 'w', encoding='utf-8') as file:
                json.dump(satellites_subpoints_json, file, indent=4, ensure_ascii=False)
            # print(f"星下点数据保存到: {file_path}")
            
        except Exception as e:
            logger.info(f"保存定轨数据时出错: {e}")

    #　计算翻滚后位姿
    def get_satellite_poses_period(self,satellites_RVs,rolls=None):
        if rolls is None:
            rolls = {}
            for id in satellites_RVs:
                RVs = satellites_RVs[id]
                shape = RVs.shape
                rolls[id] = np.zeros((shape[0],1)) # 默认侧摆角为0
        # 位置,速度 转 位姿
        for id in satellites_RVs:
            RVs = satellites_RVs[id]
            satellites_RVs[id] = np.concatenate((RVs,rolls[id]),axis=-1).tolist()

        #12进程将位置R和速度V转pose；沙盒环境不允许创建进程锁时降级为串行计算
        try:
            with Pool(processes=self.num_satellites) as pool:
                satellites_poses = pool.map(Roll2attitude , list(satellites_RVs.items()))
        except PermissionError:
            logger.warning("当前运行环境不允许 multiprocessing.Pool，卫星姿态计算已降级为串行计算")
            satellites_poses = list(map(Roll2attitude , list(satellites_RVs.items())))
        
        return dict(satellites_poses)
    
    # 整合拍摄点信息：观测角,太阳角,云层厚度,有效时段,优先级
    def get_position_infos(self,task_id,photo_positions,point_ECEF,point_LLA):
        #photo_positions卫星ECEF坐标
        #point拍摄点ECEF坐标
        #point_LLA拍摄点经纬度坐标
        photo_positions = np.array(photo_positions)
        timestamp = photo_positions[:,1]
        Satellite_point = photo_positions[:,2:5]

        # 观测角,侧摆角
        ground_point = np.expand_dims(point_ECEF,0)
        
        Observation_angle = calculate_angles_between_point_sets(ground_point-Satellite_point,-Satellite_point)
        # 太阳角
        # Solar_angle1 = calculate_solar_angles(timestamp,point_LLA)
        Solar_angle = self.celestial_trajectory.calculate_sun_angles(timestamp,point_LLA[0],point_LLA[1])

        #云量
        Cloud_thickness = self.env_situation.get_cloud_cover(timestamp,task_id)
        #照片质量
        Observation_angle_Factor = np.clip(-(Observation_angle/3.14*180)**2/(self.max_roll_angle/3.14*180)**2+1,0,None)   ##20度以内有效,90最优
        Solar_angle_Factor = np.clip(-(Solar_angle-90)**2/(90-self.solar_angle_threshold)**2+1,0,None)    #15度以上有效,
        # Solar_angle_Factor = np.clip(((Solar_angle-self.solar_angle_threshold)/(90-self.solar_angle_threshold)),0,None)   ##20度以内有效,90最优
        if self.cloud_planning:
            Cloud_thickness_Factor = np.clip((-Cloud_thickness**2+self.cloud_thickness_threshold**2)/(self.cloud_thickness_threshold**2+0.001),0,None)   #7级以内有效,0最优
        else:
            Cloud_thickness_Factor = np.ones((len(Cloud_thickness)))
        image_quality = Observation_angle_Factor*Solar_angle_Factor*Cloud_thickness_Factor

        Observation_angle = np.expand_dims(Observation_angle,axis=1)
        Solar_angle = np.expand_dims(Solar_angle,axis=1)
        Cloud_thickness = np.expand_dims(Cloud_thickness,axis=1)
        image_quality = np.expand_dims(image_quality,axis=1)
        # １卫星id,２timestamp,３－５卫星位置,6-8观测点位置,９侧摆角,10太阳角，11云层厚度，12成像质量
        positions_info = np.concatenate((photo_positions[:,[0,1,5,6,7]],np.repeat(ground_point, len(Satellite_point), axis=0),Observation_angle,Solar_angle,Cloud_thickness,image_quality),axis=1)
        # positions_info = np.concatenate((photo_positions[:,[0,1]],np.repeat(ground_point, len(Satellite_point), axis=0),Observation_angle,image_quality),axis=1)

        # 删除质量=0的值
        indices = np.where(positions_info[:,-1] != 0)[0]
        positions_info_choice = positions_info[indices]
        if positions_info_choice.size == 0 :
            positions_info_choice = None

        #记录删除原因
        indices = np.where(positions_info[:,-1] == 0)[0]
        positions_info_del = []
        for indice in indices:
            satllite_ids = photo_positions[indice,0]
            time_str = UNIX2ISOT(photo_positions[indice,1])
            
            cloud_val = float(Cloud_thickness[indice][0])
            roll_val = float(Observation_angle[indice][0] / 3.1415 * 180)
            solar_val = float(Solar_angle[indice][0])
            
            reason_Cloud_thickness = f'Cloud_thickness:{cloud_val:.2f}'
            reason_roll_angle = f'roll_angle:{roll_val:.2f}°'
            reason_Solar_angle = f'Solar_angle:{solar_val:.2f}°'
            
            # 修正之前的键名截断 Bug：使用 task_id 或完整名称作为键
            line = [id2name(satllite_ids), time_str, reason_Cloud_thickness, reason_roll_angle, reason_Solar_angle]
            positions_info_del.append(line)
            

            logger.info(f"    ├─ 当前侧摆角: {roll_val:.4f}°  (最大限制: {self.max_roll_angle/3.1415*180:.2f}°)")
            logger.info(f"    ├─ 当前太阳角: {solar_val:.2f}°  (最低限制: {self.solar_angle_threshold}°)")
            logger.info(f"    └─ 当前云量值: {cloud_val:.2f}    (云规划状态: {self.cloud_planning})")
            
        return positions_info_choice, positions_info_del

    #　初始化卫星窗口搜索器，采用聚类搜索
    def get_near_satellite_init(self,tasks,Observing_satellites,start_time):

        time0=time.time()
        # 获取12颗卫星24小时途径点的ECEF坐标(itrs)
        orb_propage = str(self.orb_propage).upper()
        if orb_propage == 'V1':
            satellites_PVs,subpoint = self.get_satellite_RVs_period_v1(start_time,delta=10,planning_duration=self.planning_duration)    #很久
        elif orb_propage == 'V2':
            satellites_PVs,subpoint = self.get_satellite_RVs_period_v2(start_time,delta=10,planning_duration=self.planning_duration)
        elif orb_propage == 'V3':             # 新增：国科定轨模块模式
            satellites_PVs, subpoint = self.get_satellite_RVs_period_v3(start_time, delta=10, planning_duration=self.planning_duration)

        logger.info(f'轨迹生成完成，耗时：{time.time()-time0}s')

        search_range = 0
        for name in satellites_PVs:
            dis = np.linalg.norm(satellites_PVs[name][0][1:4])
            if dis>search_range:
                search_range = dis
        self.search_range = ((search_range-self.Earth_Radius+50)/math.cos(self.max_roll_angle+0.02)+self.swath_width/2)**2  #用斜边长度搜索,比实际范围大0.2，后面会过滤侧摆角
        # self.search_range = ((550)/math.cos(self.max_roll_angle+0.02))**2  #用斜边长度搜索,比实际范围大0.2，后面会过滤侧摆角
        self.search_range_ground = (search_range-self.Earth_Radius)*math.tan(self.max_roll_angle)*2+self.swath_width #显示地面范围

        #显示卫星轨迹
        if self.show_map:
            # display_3d_points(satellites_PVs)
            #过滤留：观测卫星和白天的点
            if self.solar_angle_threshold>0:
                subpoint_show = {key: value[np.where((value[1:,0]-value[:-1,0])<0),:][0] for key, value in subpoint.items() if key in self.Observing_satellites_id}
            else:
                subpoint_show = {key: value for key, value in subpoint.items() if key in self.Observing_satellites_id}
            visualize_clusters(tasks,subpoint_show,self.swath_width,self.search_range_ground,output_file=self.WORKSPACE+"/utils/map_util/html/map_with_clusters.html")

        #过滤非观测卫星
        satellites__PVs = {}
        for name in satellites_PVs:
            if name in self.Observing_satellites_id:
                id = name2id(name)
                shape = satellites_PVs[name].shape
                ids = np.zeros((shape[0],1))+id
                #(id,timestamps,position)
                satellites__PVs[name]= np.hstack((ids,satellites_PVs[name]))

        satellites__PVs = np.array(list(satellites__PVs.values()))
        shape = satellites__PVs.shape
        self.satellites__PVs = np.reshape(satellites__PVs,(shape[0]*shape[1],shape[2]))  #[satellite_id,timestamps(tt),position,velocity]

        # 初始化GPU资源
        # self.res = faiss.StandardGpuResources()
        # 创建索引
        index = faiss.IndexFlatL2(3)  # 使用L2距离的扁平索引
        # index = faiss.IndexFlatIP(3)  # 使用内积的扁平索引
        # 轨道位置转对应地面位置
        # positions_ECEF_ground = satellite_ecef_to_ground_ecef(self.positions_ECEF_qury[:,2:],self.Earth_Radius)
        positions_qury = np.ascontiguousarray(self.satellites__PVs[:,2:5], dtype=None).astype('float32')
        # 添加数据到索引
        index.add(positions_qury)

        return index

    # 获取星地通信链接窗口
    def get_satellite_ground_link_window(self):
        logger.info("🚀 开始计算星地通信窗口")

        satellite_ground_link_window = {}
        satellite_ground_link_window_save = {}

        for key, station_info in self.ground_station.items():
            logger.info(f"📡 处理地面站: {key}")

            # ✅ 数据校验（关键！）
            if 'LLA' not in station_info:
                logger.error(f"❌ station_info 缺少 LLA: {station_info}")
                continue

            try:
                point = LLA2ECEF(np.array([station_info['LLA']]))[0]
            except Exception as e:
                logger.exception(f"❌ LLA 转换失败: {station_info['LLA']}")
                continue

            R = np.linalg.norm(point)

            try:
                geocentric_angle = calculate_geocentric_angle(
                    R, R + 500, station_info['minimum_elevation_angle']
                )
            except Exception as e:
                logger.exception(f"❌ 地心角计算失败: {station_info}")
                continue

            search_range = (R * np.deg2rad(geocentric_angle)) ** 2

            logger.debug(f"🔍 搜索范围: {search_range:.2f}")

            lims, distances, indices = self.index.range_search(
                np.expand_dims(point.astype(np.float32), 0),
                search_range
            )

            logger.info(f"📊 命中候选轨道点数量: {len(indices)}")

            positions_ECEF_inrange = self.satellites__PVs[indices]

            if len(positions_ECEF_inrange) == 0:
                logger.warning(f"⚠️ 地面站 {key} 无可见卫星")
                continue

            distances = np.expand_dims(np.sqrt(distances), axis=1)

            # --- 第一层聚类（按卫星ID）
            dbscan = DBSCAN(eps=0.1, min_samples=1)
            seg_time_id = dbscan.fit_predict(positions_ECEF_inrange[:, 0:1])

            nums_id = seg_time_id.max()
            # logger.info(f"🛰️ 分离出 {nums_id + 1} 颗卫星轨迹")

            # --- 第二层聚类（按时间段）
            dbscan = DBSCAN(eps=0.01, min_samples=1)

            for i in range(nums_id + 1):
                line_id = positions_ECEF_inrange[np.where(seg_time_id == i)]
                seg_time = dbscan.fit_predict(line_id[:, 1:2])
                nums_time = seg_time.max()

                sat_id = id2name(line_id[0, 0])
                logger.debug(f"🔧 处理卫星: {sat_id}, 分段数: {nums_time + 1}")

                for j in range(nums_time + 1):
                    line_time = line_id[np.where(seg_time == j)]

                    start_time = line_time[0, 1]
                    end_time = line_time[-1, 1]

                    if sat_id in satellite_ground_link_window:
                        satellite_ground_link_window[sat_id].append([key, start_time, end_time])
                        satellite_ground_link_window_save[sat_id].append(
                            [key, UNIX2UTC8(start_time), UNIX2UTC8(end_time)]
                        )
                    else:
                        satellite_ground_link_window[sat_id] = [[key, start_time, end_time]]
                        satellite_ground_link_window_save[sat_id] = [[key, UNIX2UTC8(start_time), UNIX2UTC8(end_time)]]

            # logger.info(f"✅ 地面站 {key} 处理完成")

        # --- 保存结果
        save_path = self.WORKSPACE + self.ground_link_save_path
        try:
            with open(save_path, 'w', encoding='utf-8') as f:
                task_save = dict2json(satellite_ground_link_window_save)
                json.dump(task_save, f, indent=4, ensure_ascii=False)

            logger.info(f"💾 星地链路结果已保存: {save_path}")

        except Exception:
            logger.exception(f"❌ 保存星地链路结果失败: {save_path}")

        logger.info("🎯 星地通信窗口计算完成")
        return satellite_ground_link_window

    #　搜索单个任务的卫星拍摄窗口
    def get_near_satellite_and_position_info(self,point,task_id,task):
        if len(self.satellites__PVs) > 0:
            distances_to_all = np.linalg.norm(self.satellites__PVs[:, 2:5] - point, axis=1)
            min_index = np.argmin(distances_to_all)
            min_dist = distances_to_all[min_index]
            closest_time_raw = self.satellites__PVs[min_index, 1]
            
            logger.info(f"[🎯 距离 DEBUG] 卫星轨迹中，距离目标最近的绝对物理距离是: {min_dist:.2f} km")
            logger.info(f"    ├─ 最近点在轨迹数组中的行号: {min_index}")
            logger.info(f"    ├─ 该点的原始时间数据 (jd/unix): {closest_time_raw}")
            
            # 尝试翻译成人类可读的时间 (调用原代码自带的 UNIX2ISOT 函数)
            try:
                readable_time = UNIX2ISOT(closest_time_raw)
                logger.info(f"    └─ 换算为人类可读时间: {readable_time}")
            except Exception as e:
                logger.info(f"    └─ (时间格式解析跳过，原值为 {closest_time_raw})")

            
        logger.info(f"[🚀 Faiss 检索 DEBUG] 目标:{task.get('location')} | ECEF: {point}")
        logger.info(f"    ├─ 设定的检索半径(平方): {self.search_range}")
        
        lims, distances, indices = self.index.range_search(np.expand_dims(point.astype(np.float32),0), self.search_range)
        positions_ECEF_inrange = self.satellites__PVs[indices]
        
        logger.info(f"    ├─ Faiss 初始找到了 {len(positions_ECEF_inrange)} 个点")
        
        if self.task_time_Constraint:
            task_start = task['time_constraints']['task_start']
            task_end = task['time_constraints']['task_end']
            logger.info(f"    ├─ 准备执行时间过滤:")
            logger.info(f"    │  - 任务起点: {task_start} (Type: {type(task_start)})")
            logger.info(f"    │  - 任务终点: {task_end} (Type: {type(task_end)})")
            
            if len(positions_ECEF_inrange) > 0:
                traj_time = positions_ECEF_inrange[0,1]
                logger.info(f"    │  - 轨迹点时间示例: {traj_time} (Type: {type(traj_time)})")
            
            time_constraints_index = np.where(
                (positions_ECEF_inrange[:,1] > task['time_constraints']['task_start']) & 
                (positions_ECEF_inrange[:,1] < task['time_constraints']['task_end'])
            )
            positions_ECEF_inrange = positions_ECEF_inrange[time_constraints_index]
            logger.info(f"    ├─ 时间过滤后剩余 {len(positions_ECEF_inrange)} 个点")

        distances = np.expand_dims(np.sqrt(distances),axis=1)
        point_LLA= task['LLA']

        if len(positions_ECEF_inrange)>0:
            # 根据观测卫星和时段,聚类轨迹
            dbscan = DBSCAN(eps=0.1, min_samples=1) #eps 邻域半径（欧式距离），min_samples　核心点最小点数
            seg_time_id = dbscan.fit_predict(positions_ECEF_inrange[:,0:1]) #卫星id不同分割成不同观测任务
            #计算卫星拍摄位置
            photo_positions=[]
            nums_id=seg_time_id.max()

            dbscan = DBSCAN(eps=0.04, min_samples=1) #eps 邻域半径（欧式距离）0.1天，min_samples　核心点最小点数
            for i in range(nums_id+1):
                line_id = positions_ECEF_inrange[np.where(seg_time_id == i)] #卫星观测时间差距不同分割成不同观测任务
                distance_id = distances[np.where(seg_time_id == i)] 
                seg_time = dbscan.fit_predict(line_id[:,1:2])
                nums_time=seg_time.max()
            # 
                for i in range(nums_time+1):
                    # 轨迹中点作为拍摄位置
                    # photo_position = np.median(positions_ECEF_inrange[np.where(labels == i)],axis=0)
                    line_time = line_id[np.where(seg_time == i)]
                    distance = distance_id[np.where(seg_time == i)]
                    #轨迹上离目标点最近的两个点
                    if len(distance)>1:
                        if len(distance)>2:
                            min_indices = np.argpartition(distance.flatten(), kth=2)[:2]
                            line_point = line_time[min_indices,:]
                        else:
                            line_point = line_time
                    elif len(distance)==1:
                        indice = indices[np.where(seg_time == i)][0]
                        line_point = self.satellites__PVs[[indice-1,indice+1]]
                    #计算精确拍摄位置，点在线上的垂足
                    photo_position = compute_foot_point(point,line_point)
                    photo_positions.append(photo_position)
            
            #计算拍摄质量
            #photo_positions卫星ECEF坐标
            #point拍摄点ECEF坐标
            #point_LLA拍摄点经纬度坐标
            info,info_del = self.get_position_infos(task_id,photo_positions,point,point_LLA)
        else:
            info = None
            info_del = None
        return info,info_del,positions_ECEF_inrange
    
    #　搜索所有任务的卫星拍摄窗口
    def get_near_satellite_and_position_infos(self,tasks,env_tasks):
        # 环境态势建模
        self.env_situation.create_situation(env_tasks)
        
        # 任务点的经纬度LLA转ECEF坐标
        task_LLA = np.array([value['LLA'] for key, value in tasks.items()])
        task_ECEF = LLA2ECEF(task_LLA)
        for i,task_id in enumerate(tasks):
            tasks[task_id]['ECEF']=task_ECEF[i]

        #取点目标
        tasks_point = {key: value for key, value in tasks.items() if value['location_type']=='point'}
        tasks_point_ECEF = np.array([value['ECEF'] for key, value in tasks_point.items()])

        #取区域目标
        tasks_region = {key: value for key, value in tasks.items() if value['location_type']=='region'}

        if self.show_point:
            positions_ECEF_inranges=[]
        tasks_info = {} #卫星拍摄窗口信息
        tasks_info_del = {} #卫星拍摄窗口信息(过境不满足拍摄条件)
        #处理区域目标,逐个任务搜索----------------------------------------------
        for task_id, task in tasks_region.items(): 
            position_qury = np.expand_dims(task['ECEF'],0)

            #搜索目标点卫星
            info,info_del,positions_ECEF_inrange = self.get_near_satellite_and_position_info(task['ECEF'],task_id,task)
            # tasks_info_del[str(task_id)]=[]
            tasks_info_del[task['location']]=info_del
            if info is not None :
                if 'task_point_array' not in tasks[task_id].keys():
                    #速度方向
                    v_vector = np.average(info[:,2:5],axis=0)   #卫星经过目标点的平均速度
                    v_vector_unit = v_vector / np.linalg.norm(v_vector)

                    # #计算条带左右偏移的方向
                    point_vector = np.cross(v_vector, position_qury)
                    point_vector_unit = point_vector / np.linalg.norm(point_vector) 
                    orbit_distance = 9.6 #幅宽
                    #区域半径
                    region_radius = task['location_diameter']/2
                    #条带数=直径/轨道幅宽/2
                    point_num = math.ceil(region_radius/orbit_distance-0.5)  

                    #计算中心条带的起点和终点
                    task_point_start = position_qury - v_vector_unit*region_radius
                    task_point_end = position_qury + v_vector_unit*region_radius

                    task_point_array = np.hstack((np.zeros((1,1)),task_point_start,task_point_end,np.zeros((1,1))))
                    
                    # 计算左右条带的起点和中点
                    for i in range(1,point_num+1):
                        # 计算偏移量
                        offset = i * orbit_distance * point_vector_unit
                        # 计算条带拍摄的中点
                        task_point1 = position_qury + offset  #左侧偏移
                        task_point2 = position_qury - offset   #右侧偏移
                        # 计算条带拍摄的起点和终点

                        offset_s_1 = math.sqrt((region_radius)**2-((i-0.5) * orbit_distance)**2)
                        task_point1_start = task_point1 - v_vector_unit*offset_s_1
                        task_point1_end = task_point1 + v_vector_unit*offset_s_1
                        task_point2_start = task_point2 - v_vector_unit*offset_s_1
                        task_point2_end = task_point2 + v_vector_unit*offset_s_1

                        task_point1 = np.hstack((np.zeros((1,1))+i*2-1,task_point1_start,task_point1_end,np.zeros((1,1))))
                        task_point2 = np.hstack((np.zeros((1,1))+i*2,task_point2_start,task_point2_end,np.zeros((1,1))))
                        task_point_array = np.vstack((task_point_array, task_point1, task_point2))

                    tasks[task_id]['task_point_array'] = task_point_array #条带id,每个条带的起点,终点,是否被观测过

                #卫星路径,显示点云用
                if self.show_point:
                    # positions_ECEF_inranges.append(positions_ECEF_inrange[:,:5])   #卫星轨迹
                    # tasks_point_ECEF = np.vstack((tasks_point_ECEF,task_point_array[:,:3]))  #星下点
                    if len(tasks_point_ECEF)!=0:
                        tasks_point_ECEF = np.vstack((tasks_point_ECEF,task_point_array[:,1:4],task_point_array[:,4:7])) 
                    else:
                        tasks_point_ECEF = np.vstack((task_point_array[:,1:4],task_point_array[:,4:7])) 
                # task_point_array = task_point_array.reshape((task_point_array.shape[0]*2,3))
                tasks_info[task_id]=[]
                #按条带汇总信息
                for task_point in np.array(tasks[task_id]['task_point_array']):
                    if task_point[-1] == 0:
                        info1,info_del1,positions_ECEF_inrange1 = self.get_near_satellite_and_position_info(task_point[1:4],task_id,task)   #条带起点信息
                        info2,info_del2,positions_ECEF_inrange2 = self.get_near_satellite_and_position_info(task_point[4:7],task_id,task)   #条带终点信息
                        # tasks_info_del[task_id].append(info_del1)
                        # tasks_info_del[task_id].append(info_del2)
                        if (info1 is not None) and (info2 is not None):
                            if self.show_point:
                                positions_ECEF_inranges.append(positions_ECEF_inrange1[:,:5])  #星下点
                                # positions_ECEF_inranges.append(positions_ECEF_inrange2[:,:5])
                            #起点和终点对应
                            start_infos=[]
                            end_infos=[]
                            for start_info in info1:
                                for end_info in info2:
                                    if all(np.square(start_info[:2]-end_info[:2])<[1,1/24]):  #判断是同一颗卫星，起点终点时间差小于１hour
                                        start_infos.append(start_info)
                                        end_infos.append(end_info)
                            info1=np.array(start_infos)
                            info2=np.array(end_infos)
                            #satellite id,start time,end time,start position,end position,侧摆角,太阳角,云层厚度,成像质量
                            infos = np.hstack((info1[:,:2],info2[:,1:2],info1[:,5:8],info2[:,5:8],(info1[:,8:]+info2[:,8:])/2)).tolist()
                            infos_dict = []
                            for info in infos:
                                name = id2name(info[0])
                                infos_dict.append({"satellite_id": name,
                                            "info": copy.copy(info[1:])
                                            })
                            #记录任务的可执行卫星和相关拍摄信息
                            tasks_info[task_id].append(infos_dict)  #task id [卫星1观测质量,卫星2观测质量]
                if tasks_info[task_id]==[]:
                    del tasks_info[task_id]


        #处理点目标,逐个任务搜索----------------------------------------------
        for task_id, task in tasks_point.items():
            info,info_del,positions_ECEF_inrange = self.get_near_satellite_and_position_info(task['ECEF'],task_id,task)
            tasks_info_del[task['location']]=info_del
            #satellite id,start time,end time,start position,end position,侧摆角,太阳角,云层厚度,成像质量

            if info is not None:
                infos = np.hstack((info[:,:2],info[:,1:2],info[:,5:8],info[:,5:8],info[:,8:]))
                infos[:,1:3] = infos[:,1:3]+np.array([-self.point_duration/2,self.point_duration/2])/24/3600
                infos = infos.tolist()
                #记录任务的可执行卫星和相关拍摄信息
                infos_dict = []
                for info in infos:
                    name = id2name(info[0])
                    infos_dict.append({"satellite_id": name,
                                    "info": copy.copy(info[1:])
                                    })
                tasks_info[task_id]=infos_dict  #task id [卫星1观测质量,卫星2观测质量]

                if self.show_point:
                    positions_ECEF_inranges.append(positions_ECEF_inrange[:,:5])   #卫星轨迹
        # # #显示任务点和卫星路径点云
        # if self.show_point:
        #     if len(positions_ECEF_inranges)==0:
        #         pass
        #     else:
        #         # display_3d_points_1(positions_ECEF_inranges,tasks_point_ECEF)
        #         pass
        
        # id,timestamp,x,y,z,distance
        # return timestamps,satellites_RVs,satellites_poses,tasks_info



        logger.info("=" * 50)
        logger.info("🚨 [sat_planning ] 被物理约束剔除的窗口汇总:")

        # 生成漂亮的格式化字符串
        formatted_json = json.dumps(dict2json(tasks_info_del), indent=4, ensure_ascii=False)

        # 按行切分，逐行打日志
        for line in formatted_json.split('\n'):
            logger.info(line)
            
        logger.info("=" * 50)

        try:
            with open(self.WORKSPACE+self.planning_undo_save_path, 'w', encoding='utf-8') as f:
                task_save = dict2json(tasks_info_del)
                json.dump(task_save, f, indent=4,ensure_ascii=False)
        except Exception as e:
            logger.info(f"[写入文件失败] {e}")

        return tasks_info
    
    # 任务规划
    def satellite_task_plan(self, tasks,time_stamp,planning_duration, tasks_info, state_info):
        """考虑速度约束下,角度可达
        能源约束(限制和目标优化)
        单次,多次
        任务,时间,质量优先"""
        # 保存tasks_info和state_info到文件

        if self.plan_ground_link:
            with open(self.WORKSPACE+'/output/tasks_info2GA.json', 'w') as f:
                data = {'time_stamp':time_stamp.tt,'planning_duration':planning_duration,'tasks':dict2json(tasks),'tasks_info': dict2json(tasks_info), 'state_info': dict2json(state_info),'satellite_link_window':dict2json(self.satellite_link_window)}
                json.dump(data, f, indent=4)
            #规划输入
            self.satellite_roll_planner.load_tasks(tasks,time_stamp.tt,planning_duration, tasks_info, state_info,self.satellite_link_window)
        else:
            with open(self.WORKSPACE+'/output/tasks_info2GA.json', 'w') as f:
                data = {'time_stamp':time_stamp.tt,'planning_duration':planning_duration,'tasks':dict2json(tasks),'tasks_info': dict2json(tasks_info), 'state_info': dict2json(state_info)}
                json.dump(data, f, indent=4)
            #规划输入
            self.satellite_roll_planner.load_tasks(tasks,time_stamp.tt,planning_duration, tasks_info, state_info)

        #规划
        satellite_tasks = self.satellite_roll_planner.plan()

        #规划结果适配各种输出
        commands_execute = self.satellite_roll_planner.execute_cmd(self.satellite_plan_id)

        #key:satellite_id
        #value:task_id,timestamp,卫星位置,侧摆角
        with open(self.WORKSPACE+'/output/satellite_tasks_plan.json', 'w', encoding='utf-8') as f:
            data = dict2json(satellite_tasks)
            json.dump(data, f, indent=4,ensure_ascii=False)

        return commands_execute

    # 获取卫星当前状态
    def get_current_states(self,time_stamp):

        self.satelliteLinks_simulation.update_states(time_stamp)
        #state_info:sun_position,satellite_state,cloud_covers
        state_info = self.satelliteLinks_simulation.get_all_state()['satellite_state']
        self.satelliteLinks_simulation.save_Situation()
        return state_info
    
    # 运行规划
    def run_plan(self,task_plan_info):
        with self.lock_photo:

            output_dir = self.WORKSPACE+'/output/'
            os.makedirs(output_dir, exist_ok=True)

            with open(self.WORKSPACE+'/output/tasks_info_input.json', 'w') as f:
                data = dict2json(copy.deepcopy(task_plan_info))
                data['time_stamp'] = data['time_stamp'].tt
                json.dump(data, f, indent=4)

            time_stamp = task_plan_info['time_stamp']
            tasks = task_plan_info['tasks']
            env_tasks = task_plan_info['env_tasks']
            planning_duration = task_plan_info['planning_duration']

            time0=time.time()
            if 'state_info' in task_plan_info.keys():
                state_info = task_plan_info['state_info']
            else:
                state_info = self.get_current_states(time_stamp)

            #初始化卫星观测窗口搜索器,根据观测卫星id搜索
            self.index = self.get_near_satellite_init(tasks,self.Observing_satellites_id,time_stamp)

            # 获取上下注时间窗口
            if self.plan_ground_link:
                self.satellite_link_window = self.get_satellite_ground_link_window()

            # 搜索观测点附近卫星和卫星拍摄质量,拍摄的上下注时间窗口
            tasks_info = self.get_near_satellite_and_position_infos(tasks,env_tasks)

            # plan_info = {'tasks_info':tasks_info,'satellite_link_window':satellite_link_window}
            # with open(self.continue_task_plan_file, 'w') as f:
            #     task_save = dict2json(plan_info)
            #     json.dump(task_save, f, indent=4)

            if len(tasks_info)>0:
                #任务规划和执行
                # self.logger.info('start satellite roll plan.', extra={'custom_time': TT2ISOT(self.current_time)})
                logger.info('开始规划...')
                commands_execute = self.satellite_task_plan(tasks,time_stamp,planning_duration,tasks_info,state_info)  #self.Situation
                with open(self.WORKSPACE+self.planning_save_path, 'w', encoding='utf-8') as file:
                    # 解析 JSON 数据为 Python 对象
                    json.dump(commands_execute, file, indent=4,ensure_ascii=False)
                logger.info(f'完成规划，耗时:{time.time()-time0}s')
                self.logger.info('Finish plan.', extra={'custom_time': TT2ISOT(self.current_time)})
                if self.output_type == 'Ground-App':
                    commands_execute_remote = {
                            "code": 200,
                            "success": True,
                            "data": commands_execute,
                            "total": len(commands_execute)
                            }
                    return commands_execute_remote
                elif self.output_type == 'On-orbit':
                    return commands_execute
                elif self.opensimulation and self.output_type == 'blender':
                    # 同步规划结果
                    self.cmd_syn(tasks,env_tasks,state_info,commands_execute)
                    return commands_execute
            else :
                logger.info('搜索不到拍摄卫星.')
                raise ValueError(f"搜索不到拍摄卫星")

            # end_time = time.time()
            # logger.info(f"Execution time : {end_time - start_time:.2f} seconds")


    
    # 信息同步
    def cmd_syn(self,tasks,env_tasks,state_info,execute_cmd):
        data = {'tasks':dict2json(tasks),'env_tasks':dict2json(env_tasks),'state_info': dict2json(state_info), 'execute_cmd': dict2json(execute_cmd)}
        # self.satellites[0].task_update(data)       #调试用   

                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     
        data_json = json.dumps(data)
        data_json = "TASK_UPDATE "+data_json  
        send_command_via_tcp(data_json,satellite_id=self.satellite_plan_id)

    def Situation_Analysis(self,Situation):
        # task 的气象态势(云量)等级------------------------------------------,灾害态势等级(灾情进展,严重程度)
        # 根据卫星观测结果,更新态势
        # 根据地面天气预测,更新态势,更新频次,
        if Situation.type == 'ground' :
            self.Situation_from_ground = Situation
        elif Situation.type == 'satellite' :
            self.Situation_from_satellite = Situation
        
        #综合地面预测和星上观测更新气象态势
        self.Situation = fun(self.Situation_from_ground,self.Situation_from_satellite)

#环境态势
class Env_situation():
    def __init__(self,cloud_planning):
        self.env_tasks = {}
        self.time_stamp_unix = {}
        self.cloud_planning=cloud_planning
        pass

    #根据task构建地面态势场景,云量,事件进展
    def create_situation(self,env_tasks):
        self.env_tasks = env_tasks
        for task_id in env_tasks:
            timestamp = self.env_tasks[task_id]['time_stamp']
            if isinstance(timestamp, list):
                timestamp = np.array(timestamp)
            self.time_stamp_unix[task_id] = ISOT2UNIX(timestamp).astype(np.float64)

    # 获取某时刻-地点的云量
    def get_cloud_cover(self,time,task_id):
        if not self.cloud_planning:
            cloud_cover = np.ones(len(time))
        else:
            if task_id in self.env_tasks.keys():
                cloud_cover = np.interp(time, self.time_stamp_unix[task_id], self.env_tasks[task_id]['cloud_cover'])
            else:
                cloud_cover = np.random.random(len(time))*7
        return cloud_cover
    
    #根据卫星感知的云量更新云量曲线
    def update_situation(self,task_id,time_stamp,cloud_diff):
        time_diffs = np.abs(self.time_stamp_unix[task_id]-time_stamp)/(24*60*60)
        cloud_cover = self.env_tasks[task_id]['cloud_cover']-cloud_diff*np.power((1-time_diffs),3)
        self.env_tasks[task_id]['cloud_cover'] = np.clip(cloud_cover,1,None)
        return self.env_tasks

def loop_simulation(config,satelliteLinks_simulation,satelliteLinks_planning,task_plan_info,workspace,lock_photo):
    # 开启仿真物理层，通信层-------------------------------------------------------
    from utils.Satellite_interaction import Satellite_interaction
    from utils.player_plugin import simulation_control
    #释放TCP/IP端口5001-5012,多次执行端口可能被占用
    release_ports(5000, 5012)
    release_ports(4000, 4012)

    #开启通讯------------------------------------------------------
    #单颗卫星通信
    for satellite in satelliteLinks_simulation.satellites:
        agent = Satellite_interaction(config,satellite,workspace,lock_photo=lock_photo)
        agent.start()
    #仿真层通信
    agent = Satellite_interaction(config,satelliteLinks_simulation,workspace,lock_photo=lock_photo)
    agent.start()
    agent = Satellite_interaction(config,satelliteLinks_planning,workspace,lock_photo=lock_photo)
    agent.start()

    # 获取卫星当前状态
    time_stamp = task_plan_info['time_stamp']
    satelliteLinks_simulation.update_states(time_stamp)
    #state_info:sun_position,satellite_state,cloud_covers
    state_info = satelliteLinks_simulation.get_all_state()['satellite_state']
    satelliteLinks_simulation.save_Situation()

    # state_info_json = dict2json(state_info)
    # file_path = 'dataset/state_info.json'
    # with open(file_path, 'w', encoding='utf-8') as file:
    #     # 解析 JSON 数据为 Python 对象
    #     json.dump(state_info_json, file, indent=4,ensure_ascii=False)
    
    #开启仿真显示器，交互器
    #孪生仿真
    if config['simulation_platform'] == 'V1' :  #V1为孪生平台，V2为blender
        commands_execute_twin = satelliteLinks_planning.run_plan(task_plan_info)
        if commands_execute_twin and config['output_type']=='twin':
            run_simulation(commands_execute_twin,config['simulation_platform_token'],config['simulation_platform_taskUuid'])
    #blender仿真
    else:
        #物理层
        satelliteLinks_simulation.start_simulation()

        #交互控制
        #大模型初始化
        if config['input_type'] != 'blender-LLM':
            satelliteLinks_planning.run_plan(task_plan_info)

        simulation_control_thread = threading.Thread(target=simulation_control, args=(satelliteLinks_simulation,satelliteLinks_planning,time_stamp),daemon=True)
        simulation_control_thread.start()

        #仿真层
        simulation_cmd(config)
    
        # 仿真期间维持程序运行
        time.sleep(config['planning_duration']*86400)
        logger.info('simulation end')
