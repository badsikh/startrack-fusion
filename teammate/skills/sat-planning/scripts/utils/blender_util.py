import numpy as np
from scipy.spatial.transform import Rotation as R
import math

def vector2XYZrotation(x_target, y_target, z_target):
    initial_vector = np.array([0, 0, 1])
    target_vector = np.array([x_target, y_target, z_target])
    target_vector = target_vector / np.linalg.norm(target_vector)
    # 计算旋转向量​
    rotation_vector = np.cross(initial_vector, target_vector)
    rotation_angle = np.arccos(np.dot(initial_vector, target_vector))
    # 使用scipy的Rotation构建旋转对象​
    rot = R.from_rotvec(rotation_angle * rotation_vector / np.linalg.norm(rotation_vector))
    # 获取绕XYZ轴的旋转角​
    euler_angles = rot.as_euler('xyz', degrees=False)
    return (euler_angles[0], euler_angles[1], euler_angles[2])

def matrix2XYZrotation(R):
        # 将旋转矩阵转换为XYZ顺序的欧拉角
        sy = math.sqrt(R[0, 0] * R[0, 0] + R[1, 0] * R[1, 0])
        singular = sy < 1e-6  # 判断是否接近奇异点（当sy接近0时，pitch角接近±90度，导致数值不稳定）

        if not singular:  # 如果不是奇异点，使用标准公式计算欧拉角
            x = math.atan2(R[2, 1], R[2, 2])
            y = math.atan2(-R[2, 0], sy)
            z = math.atan2(R[1, 0], R[0, 0])
        else:
            x = math.atan2(-R[1, 2], R[1, 1])
            y = math.atan2(-R[2, 0], sy)
            z = 0

        # 转换为角度并更新卫星姿态（ECEF）
        attitude = (
            math.degrees(x),
            math.degrees(y),
            math.degrees(z)
        )
        return attitude