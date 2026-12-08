
import numpy as np
import yaml
import threading
from utils.satellite import *
import logging

def setup_logger():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s:%(lineno)d | %(message)s"
    )

setup_logger()

def main(work_path,task_path,config_path,orbit_determination_dir):
    np.random.seed(42)

    with open(os.path.join(work_path,'config/satellite_config_base.yaml')) as file:
        config = yaml.full_load(file)

    with open(config_path) as file:
        config_new = yaml.full_load(file)

    config.update(config_new)
    config['orb_propage'] = str(config.get('orb_propage', 'V2')).upper()
    config['WORKSPACE'] = work_path
    config['orbit_determination_dir'] = orbit_determination_dir
    # 规划---------------------------------------------------------
    # 加载观测任务,云量更新
    try:

        task_plan_info = task_plan_load(task_path,config)
        # 随机生成50个任务
        # tasks,env_tasks = task_plan_simulation(20 ,starttime)

        global WORKSPACE
        WORKSPACE = config['WORKSPACE']

        # 仿真器-------------------------------------------------------
        time_now = datetime.now(timezone.utc)
        time_now = convert_to_skyfield_time(time_now)
        # if config['plan_ground_link']:
        #     if task_plan_info['time_stamp']<time_now:
        #         print('规划起始时间早于当前时间,请重新规划')
        #         return Commands_execute_remote_error

        #定义线程锁,提高拍摄精度
        lock_photo = threading.Lock()

        satelliteLinks_simulation = SatelliteLinks_simulation(config,start_time=task_plan_info['time_stamp'],lock_photo=lock_photo)
        satelliteLinks_planning = SatelliteLinks_planning(satelliteLinks_simulation,config,start_time=task_plan_info['time_stamp'],lock_photo=lock_photo)

        if config['opensimulation']:
            loop_simulation(config,satelliteLinks_simulation,satelliteLinks_planning,task_plan_info,WORKSPACE,lock_photo)
        else:
            commands_execute = satelliteLinks_planning.run_plan(task_plan_info)
        
        commands_execute_output = {
                        "code": 200,
                        "success": True,
                        "data": commands_execute,
                        "total": 0
                        }
        return commands_execute_output
    except ValueError as e:
        Commands_execute_remote_error = {
                        "code": 200,
                        "success": False,
                        "data": [],
                        "total": 0
                        }
        return Commands_execute_remote_error



if __name__ == "__main__":
    # 大模型输入
    # task_path = 'dataset/task/task_LLM.txt'
    # config_path = "config/satellite_config_大模型_x86_64.yaml"

    # 国星对比验证
    # task_path = 'dataset/task/任务验证.xlsx'
    # config_path = "config/satellite_config_国星验证.yaml"

    # # blender仿真
    # task_path = 'dataset/task/task_plan_hangzhouzhan.json'
    # config_path = "config/satellite_config_simulation.yaml"

    # 机场拍摄
    # task_path = "dataset/task/任务描述.xlsx"
    # config_path = "config/satellite_config_airport.yaml"

    # # 六星组网
    # task_path = "dataset/task/6星组网.xlsx"
    # config_path = "config/satellite_config_6星组网.yaml"

    #　地面平台，多星多任务
    # task_path = 'dataset/task/remote成像规划任务描述.json'
    # config_path = "config/satellite_config_地面平台_x86_64.yaml"

    # 地卫二，单星多任务
    # task_path = 'dataset/task/task_plan_hangzhouzhan.json'
    # config_path = "config/satellite_config_地卫二_x86_64.yaml"    #台式机
    # config_path = "config/satellite_config_地卫二_aarch64.yaml"   #orin

    # # ３Ｄ打印星
    # # task_path = 'dataset/task/3D打印星.json'
    # task_path = 'dataset/task/uplink_20260323T092314.json'
    # config_path = 'config/satellite_config_3D打印星.yaml'

    # # # # 星地链接验证
    # # task_path = 'dataset/task/星地链接验证.json'
    # # config_path = "config/satellite_config_星地链接验证.yaml"    #台式机

    # main(task_path,config_path)

    # time.sleep(1000)


    work_path = '/Users/cassis/Documents/02-code/sat_planning'
    task_path = 'dataset/task/uplink_20260323T092314.json'
    config_path = 'config/satellite_config_base.yaml'
    orbit_determination_dir = '/tianhui/OneSat/satellite_control/scripts/utils/sat_planning/dataset'
    # # # 星地链接验证
    # task_path = 'dataset/task/星地链接验证.json'
    # config_path = "config/satellite_config_星地链接验证.yaml"    #台式机

    task_path = os.path.join(work_path,task_path)
    config_path = os.path.join(work_path,config_path)
    commands_execute_output = main(work_path,task_path,config_path,orbit_determination_dir)
    print(commands_execute_output)
