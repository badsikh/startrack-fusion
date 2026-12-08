# import open3d as o3d
import numpy as np
from .util import *

def display_3d_points_1(satellite_points,task_points):
    # 创建一个 Open3D 可视化窗口
    vis = o3d.visualization.Visualizer()
    vis.create_window()
    #显示任务点
    task_points_pcd = o3d.geometry.PointCloud()
    task_points_pcd.points = o3d.utility.Vector3dVector(task_points)
    # coordinate_frame = o3d.geometry.TriangleMesh.create_coordinate_frame(size=100.0, origin=[0, 0, 0])
    vis.add_geometry(task_points_pcd)
    # vis.add_geometry(coordinate_frame)

    # 创建一个半径为 100 的球体
    sphere = o3d.geometry.TriangleMesh.create_sphere(radius=6370)
    # 计算球体的顶点法线，使球体在渲染时更平滑
    sphere.compute_vertex_normals()
    # 设置球体的颜色（这里设置为蓝色）
    sphere.paint_uniform_color([1, 1, 1])
    vis.add_geometry(sphere)

    # 定义12种颜色
    # colors = [
    #     [1, 0, 0],   # 红色1
    #     [0, 1, 0],   # 绿色2
    #     [0, 0, 1],   # 蓝色3
    #     [0, 1, 1],   # 青色4
    #     [1, 0, 1],   # 洋红色5
    #     [1, 1, 0],   # 黄色6
    #     [0, 0, 0],   # 黑色7
    #     [1, 0.5, 0], # 橙色8
    #     [0.5, 0, 0.5], # 紫色9
    #     [0.65, 0.16, 0.16], # 棕色10
    #     [1, 0.75, 0.8], # 粉色11
    #     [0.5, 0.5, 0.5]  # 灰色12
    # ]    
    # #task,
    # satellite_point = np.concatenate(satellite_points,axis=0)
    # # 根据satellite id 分组
    # unique_values = np.unique(satellite_point[:, 0])  # 获取唯一值（如 [1, 2, 3, 4, 5]）
    # for val in unique_values:
    #     point_set = satellite_point[satellite_point[:, 0] == val, 2:5] 
    #     pcd = o3d.geometry.PointCloud()
    #     pcd.points = o3d.utility.Vector3dVector(point_set)
    #     pcd.paint_uniform_color(colors[int(val-1) % len(colors)])
    #     vis.add_geometry(pcd)
    # 运行可视化
    vis.run()
    vis.destroy_window()
    # o3d.visualization.draw_geometries([pcd,coordinate_frame,sphere,task_points_pcd])

def display_3d_points(satellites_poses):
    """
    使用 Open3D 显示三维点云
    :param points: 一个形状为 (12, 100, 3) 的 numpy 数组，表示 12 组点集，每组包含 100 个三维点
    """


    # 创建一个 Open3D 可视化窗口
    vis = o3d.visualization.Visualizer()
    vis.create_window()

    # 定义12种颜色
    colors = [
        [1, 0, 0],   # 红色1
        [0, 1, 0],   # 绿色2
        [0, 0, 1],   # 蓝色3
        [0, 1, 1],   # 青色4
        [1, 0, 1],   # 洋红色5
        [1, 1, 0],   # 黄色6
        [0, 0, 0],   # 黑色7
        [1, 0.5, 0], # 橙色8
        [0.5, 0, 0.5], # 紫色9
        [0.65, 0.16, 0.16], # 棕色10
        [1, 0.75, 0.8], # 粉色11
        [0.5, 0.5, 0.5]  # 灰色12
    ]

    for id in satellites_poses:
        point_set = satellites_poses[id][:,1:4]
        pcd = o3d.geometry.PointCloud()
        pcd.points = o3d.utility.Vector3dVector(point_set)
        i = name2id(id)
        pcd.paint_uniform_color(colors[i % len(colors)])
        vis.add_geometry(pcd)

    # 运行可视化
    vis.run()
    vis.destroy_window()