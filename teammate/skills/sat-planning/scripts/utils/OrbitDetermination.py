from .skyfield_pkg import *
import time
from skyfield.data import iers
import numpy as np
import logging
logger = logging.getLogger(__name__)

class OrbitDeterminationTrajectory():
    """定轨模块轨道预报类"""
    
    def __init__(self, satellite_id, orbit_determination_dir):
        """
        初始化定轨模块
        Args:
            satellite_id: 卫星ID
            config: 配置文件
        """
        self.satellite_id = satellite_id
        self.orbit_determination_dir = orbit_determination_dir
        self.output_file = f'{self.orbit_determination_dir}/data/OutputEphemeris.txt'
        
        # Skyfield核心对象

        self.ts = load.timescale()

        # load.directory = eop_path　　＃定义eop文件路径
        # self.ts = load.timescale(builtin=False) 　＃更新eop,优先使用eop本地路径，否则下载

    
    def run_orbit_determination(self, start_time, duration_seconds, delta_seconds):
        """
        运行定轨模块并生成轨道数据
        Args:
            start_time: Skyfield时间对象
            duration_seconds: 持续时间（秒）
            delta_seconds: 时间间隔（秒）
        Returns:
            是否成功
        """
        try:
            # 将Skyfield时间转换为datetime
            utc_time = start_time.utc_datetime()
            
            # 构造定轨模块的输入参数
            # 这里需要根据你的定轨模块实际接口调整
            # 假设定轨模块接受：起始时间、持续时间、时间间隔
            import subprocess
            import os
            
            # 切换到定轨模块目录
            original_dir = os.getcwd()
            os.chdir(self.orbit_determination_dir)
            
            # 运行定轨模块（根据实际接口调整参数）
            # 假设命令格式：./main  <duration> <delta>
            cmd = [
                './main',
                "0",
                str(delta_seconds)
            ]
            
            result = subprocess.run(cmd, capture_output=True, text=True)
            
            # 切换回原目录
            os.chdir(original_dir)
            
            if result.returncode != 0:
                logger.error(f"定轨模块运行失败: {result.stderr}")
                return False
                
            return True
            
        except Exception as e:
            logger.error(f"运行定轨模块时出错: {e}")
            return False
    
    def generate_trajectory(self, start_time, duration_seconds, delta_seconds):
        """
        生成定轨模块的轨迹数据
        Returns:
            trajectory_array: [时间TT, 位置X, 位置Y, 位置Z, 速度Vx, 速度Vy, 速度Vz] (km, km/s)
            subpoint_array: [时间TT, 纬度, 经度, 高度] (度, 度, km)
        """
        logger.info(f"开始生成定轨轨迹: 卫星{self.satellite_id}")
        start_time_conv = time.time()
        
        # 2. 读取定轨输出数据（J2000坐标系）
        data = np.loadtxt(self.output_file)
        if data is None:
            logger.error("读取定轨数据失败")
            return None, None
        
        # 3. 批量转换为ECEF坐标系并计算星下点
        logger.info("开始坐标转换...")
        tt = date_array2skyfield_time(data)
        position_j2000_m = data[:,6:9]
        velocity_j2000_m_s = data[:,9:]
        trajectory_array,subpoint_array = j20002ECEF_subpoint(tt,position_j2000_m,velocity_j2000_m_s)

        logger.info(f"轨迹生成完成: {len(trajectory_array)} 个点，耗时: {time.time() - start_time_conv:.2f}秒")
        return trajectory_array, subpoint_array

if __name__ == "__main__":
    from skyfield.api import load

    # 1. 首先加载时间尺度（只需一次）
    load.directory = '/home/yuyuan/Project/knowledge_graph/Tre_starlink/dataset'

    ts = load.timescale()
    get_eop_for_date(ts, '2024-01-01')
    # 2. 创建当前时间（UTC）
    start_time = ts.now()

    orbit_det = OrbitDeterminationTrajectory(
        satellite_id='SCS-01-01',
        eop_path = '/home/yuyuan/Project/knowledge_graph/Tre_starlink/dataset/finals2000A.all',
        # orbit_determination_dir='/tianhui/Embodied_AI_Sat/src/satellite_control/scripts/utils/orbit_run'
        orbit_determination_dir='/home/yuyuan/Project/knowledge_graph/Tre_starlink/output'
    )

    # 生成轨迹
    trajectory, subpoints = orbit_det.generate_trajectory(
        start_time=start_time,
        duration_seconds=0,
        delta_seconds=10
    )