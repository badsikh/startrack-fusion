import math
import numpy as np
import pyproj
from .coordTransform.coordTransform_utils import gcj02_to_wgs84

def compute_foot_point(P, line):
    """
    计算点 P 在直线 AB 上的垂足
    :param P: 待投影点 (x, y, z)
    :param A: 直线起点 (x1, y1, z1)
    :param B: 直线终点 (x2, y2, z2)
    :return: 垂足 Q (x, y, z)
    """
    A = line[0,2:5]
    B = line[1,2:5]
    P, A, B = np.array(P), np.array(A), np.array(B)
    v = B - A  # 方向向量
    AP = P - A
    
    # 计算投影参数 t
    t = np.dot(AP, v) / np.dot(v, v)
    
    # 计算垂足 Q
    Q = line[0] + t * (line[1]-line[0])
    return Q

def rotate_vector_around_axis(vector, axis, angle):
    """绕指定轴旋转向量"""
    cos_theta = math.cos(angle)
    sin_theta = math.sin(angle)
    axis_unit = axis / np.linalg.norm(axis)
    rotated_vector = (
        vector * cos_theta +
        np.cross(axis_unit, vector) * sin_theta +
        axis_unit * np.dot(axis_unit, vector) * (1 - cos_theta)
    )
    return rotated_vector

def rotate_vectors(vector1, vector2, angle):
    # 计算旋转公式中的各项
    cos_angle = np.cos(angle)
    sin_angle = np.sin(angle)

    # 计算叉积 (k x v)
    cross_product = np.cross(vector2, vector1)

    # 计算点积 (k . v)
    dot_product = np.sum(vector2 * vector1, axis=1, keepdims=True)

    # 应用罗德里格斯旋转公式
    rotated_vectors = (
        vector1 * cos_angle[:, np.newaxis] +
        cross_product * sin_angle[:, np.newaxis] +
        vector2 * dot_product * (1 - cos_angle[:, np.newaxis])
    )

    return np.array(rotated_vectors)

def satellite_ecef_to_ground_ecef(positions,Earth_Radius):
    """
    将多个卫星的 ECEF 坐标转换为地面对应点的 ECEF 坐标
    :param positions: 一个形状为 (n, 3) 的 numpy 数组，表示 n 个卫星的 ECEF 坐标
    :return: 一个形状为 (n, 3) 的 numpy 数组，表示对应地面点的 ECEF 坐标
    """
    # 计算每个卫星到地心的距离
    satellite_distances = np.sqrt(np.sum(np.square(positions), axis=1))

    # 计算每个卫星的缩放比例
    scale_factors = Earth_Radius / satellite_distances

    # 扩展缩放比例以匹配 positions 的形状
    scale_factors = scale_factors[:, np.newaxis]

    # 计算地面点的 ECEF 坐标
    ground_ecef = positions * scale_factors
    return ground_ecef

def calculate_angles_between_point_sets(point_set1, point_set2):
    """
    计算卫星观测侧摆角,往左侧摆为负值
    """
    # 确保输入是 numpy 数组
    point_set1 = np.array(point_set1)
    point_set2 = np.array(point_set2)
    
    # 计算点积
    dot_products = np.sum(point_set1 * point_set2, axis=1)
    
    # 计算向量的模长
    norms1 = np.linalg.norm(point_set1, axis=1)
    norms2 = np.linalg.norm(point_set2, axis=1)
    
    # 计算夹角的余弦值
    cos_angles = dot_products / (norms1 * norms2)
    
    # 计算夹角（弧度制）
    angles = np.arccos(cos_angles)

    # 计算叉积
    cross_product = np.cross(point_set1, point_set2,axis=1)
    # 确定旋转方向
    normal = np.array([0, 0, 1])
    sign = np.sign(np.dot(cross_product, normal))
    # 计算带符号的夹角
    angles = sign * angles
    
    return angles #（弧度制）

def cloud_prediction(time,location):
    n=len(time)
    return np.random.randint(1, 7, size=n)

def Roll2attitude(RVS_roll):
    id = RVS_roll[0]
    RVS_roll = np.array(RVS_roll[1])

    current_times = RVS_roll[:,0]
    positions_ECEF = RVS_roll[:,1:4]
    velocitys_ECEF = RVS_roll[:,4:7]
    rolls = RVS_roll[:,-1]

    # return rolls
    # 更新卫星姿态,将翻滚角转姿态-------------------------------------------------------------------
    velocitys_ECEF_unit = velocitys_ECEF/np.linalg.norm(velocitys_ECEF, axis=1, keepdims=True)  # 归一化速度向量
    positions_ECEF_unit = positions_ECEF/np.linalg.norm(positions_ECEF, axis=1, keepdims=True)  # 归一化,相机向量-Z轴指向地心

    # 
    target_y_axis = velocitys_ECEF_unit  #Y轴指向速度方向
    target_z_axis = rotate_vectors(positions_ECEF_unit, velocitys_ECEF_unit, rolls)  #侧摆: 从初始向量 positions_ECEF，绕轴 velocity_unit 旋转 角度rolls 的向量
    target_x_axis = np.cross(target_y_axis, target_z_axis)   # 新X轴由新Y和新Z叉乘得到

    # 初始化旋转矩阵
    poses = np.zeros((len(current_times),4, 4))
    # 旋转
    poses[:, :3, 0] = target_x_axis  
    poses[:, :3, 1] = target_y_axis  # 新Y轴对齐速度向量
    poses[:, :3, 2] = target_z_axis

    #位移
    poses[:, :3, 3] = positions_ECEF
    poses[:, 3, 3] = 1
    return (id,poses)


def convert_gcj02_to_wgs84(lla_list):
    """
    将GCJ-02坐标列表 [lat, lon, alt] 转换为WGS-84坐标列表。
    高程(alt)保持不变，仅转换经纬度。
    """
    if not isinstance(lla_list, list) or len(lla_list) < 2:
        return lla_list  # 如果数据格式不对，原样返回
    
    gcj_lat, gcj_lon = lla_list[0], lla_list[1]
    
    # 使用 coordtransform 库进行转换
    # 注意：函数参数顺序为 (经度, 纬度)
    wgs_lon, wgs_lat = gcj02_to_wgs84(gcj_lon, gcj_lat)
    
    # 返回新列表，保持高程不变
    return [wgs_lat, wgs_lon, lla_list[2]] if len(lla_list) > 2 else [wgs_lat, wgs_lon]

def itrf_to_wgs84(x, y, z):
    """
    将ITRF坐标（ECEF）转换为WGS84经纬度和高度
    
    参数:
        x: ITRF X坐标（米）
        y: ITRF Y坐标（米）
        z: ITRF Z坐标（米）
        
    返回:
        纬度（度）、经度（度）、高度（米）
    """
    # 定义转换：从ITRF (ECEF) 到 WGS84 (大地坐标)
    ecef = pyproj.Proj(proj='geocent', ellps='WGS84', datum='WGS84')
    lla = pyproj.Proj(proj='latlong', ellps='WGS84', datum='WGS84')
    
    # 进行转换
    lon, lat, alt = pyproj.transform(ecef, lla, x, y, z, radians=False)
    
    return lat, lon, alt

# 更高效的方法（推荐）
def itrf_to_wgs84_batch(position):
    """
    高效批量转换（使用pyproj的向量化功能）
    """
    # 创建转换器
    transformer = pyproj.Transformer.from_crs(
        "EPSG:4978",  # ITRF/ECEF (地心地固坐标系)
        "EPSG:4326",   # WGS84 (经纬度)
        always_xy=True  # 确保输出顺序为 (lon, lat, alt)
    )
    
    # 进行批量转换
    lon, lat, alt = transformer.transform(
        position[:, 0],  # x坐标
        position[:, 1],  # y坐标
        position[:, 2]   # z坐标
    )
    
    # 返回结果，形状为 (n, 3)
    return np.column_stack([lat, lon])

def wgs84_to_itrf_batch(position):
    """
    高效批量转换（使用pyproj的向量化功能）
    """
    # 创建转换器
    transformer = pyproj.Transformer.from_crs(
        "EPSG:4326",   # WGS84 (经纬度)
        "EPSG:4978",  # ITRF/ECEF (地心地固坐标系)
        always_xy=True  # 确保输出顺序为 (lon, lat, alt)
    )
    
    # 进行批量转换
    x, y, z = transformer.transform(
        position[:, 0],  # x坐标
        position[:, 1],  # y坐标
        position[:, 2]   # z坐标
    )
    
    # 返回结果，形状为 (n, 3)
    return np.column_stack([x, y, z])

# 示例使用
if __name__ == "__main__":
    # # 示例ITRF坐标（X, Y, Z，单位：米）
    # position = np.array([
    #     [-2333.24624818,  3919.85850098,  5032.31931097],
    #     [-2333.24624818,  3919.85850098,  5032.31931097]
    # ]) * 1000  # 乘以1000转换为米
    
    # print("输入坐标 (米):")
    # print(position)
    # print("\n方法1 - 循环转换:")
    # lla1 = itrf_to_wgs84_batch(position)
    # print(lla1)
    
    # # 验证单个点转换
    # print("\n单个点验证:")
    # x, y, z = position[0]
    # lat, lon, alt = itrf_to_wgs84(x, y, z)
    # print(f"X: {x:.2f}, Y: {y:.2f}, Z: {z:.2f}")
    # print(f"纬度: {lat:.6f}°, 经度: {lon:.6f}°, 海拔: {alt:.2f}米")

    lla = convert_gcj02_to_wgs84([39.649015,118.204965])
    print(lla[1],lla[0])
    118.19875178379587,39.647745399201824