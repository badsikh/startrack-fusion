import os
import numpy as np
from sklearn.cluster import DBSCAN, KMeans
from sklearn.neighbors import BallTree
import pandas as pd
from .map_util.show import *

# ---------------------- 1. 高效空间距离计算（向量优化） ----------------------
def haversine_km_vectorized(lat_lon1, lat_lon2):
    """
    向量化计算多对点的距离（单位：公里），比循环单条计算快10-100倍
    lat_lon1: 形状为(n, 2)的数组，每行为(纬度, 经度)
    lat_lon2: 形状为(m, 2)的数组，每行为(纬度, 经度)
    返回: (n, m)的距离矩阵
    """
    R = 6371.0  # 地球半径（公里）
    lat1, lon1 = lat_lon1[:, 0], lat_lon1[:, 1]
    lat2, lon2 = lat_lon2[:, 0], lat_lon2[:, 1]
    
    # 转换为弧度（向量运算）
    lat1_rad = np.radians(lat1)
    lon1_rad = np.radians(lon1)
    lat2_rad = np.radians(lat2)
    lon2_rad = np.radians(lon2)
    
    # 向量化计算Haversine公式
    delta_lat = lat2_rad[:, np.newaxis] - lat1_rad
    delta_lon = lon2_rad[:, np.newaxis] - lon1_rad
    
    a = np.sin(delta_lat / 2)**2 + np.cos(lat1_rad) * np.cos(lat2_rad[:, np.newaxis]) * np.sin(delta_lon / 2)** 2
    c = 2 * np.arctan2(np.sqrt(a), np.sqrt(1 - a))
    return R * c  # 距离矩阵（公里）

def validate_cluster_max_distance(cluster_points, max_allowed_km=10):
    """优化版：用向量计算快速验证簇内最大距离"""
    n = len(cluster_points)
    if n <= 1:
        return True, 0.0
    
    # 仅计算前50个点的最大距离（大规模点集的近似优化，平衡速度与精度）
    sample_size = min(n, 50)
    sample_indices = np.random.choice(n, sample_size, replace=False)
    sample_points = cluster_points[sample_indices]
    
    # 向量化计算距离矩阵
    dist_matrix = haversine_km_vectorized(sample_points, cluster_points)
    max_dist = np.max(dist_matrix)
    
    return max_dist <= max_allowed_km, round(max_dist, 2)


# ---------------------- 2. 快速读取数据（批量处理） ----------------------
def read_excel(txt_file_path):
    """批量读取经纬度，减少文件IO次数"""
    if not os.path.exists(txt_file_path):
        raise FileNotFoundError(f"未找到文件：{txt_file_path}")
    
    # 一次性读取所有行并处理
    df = pd.read_excel(txt_file_path, sheet_name='Sheet1', engine='openpyxl')
    if 'LLA' not in df.columns:
        df['LLA'] = df.apply(lambda row: [row['lat'], row['lon']], axis=1) 
        # df = df.drop(['lat','lon','alt'],axis=1)
    return df


# ---------------------- 3. 主聚类逻辑（减少冗余计算） ----------------------
def cluster_by_distance(tasks, max_distance_km=10, min_samples=1):
    tasks_point = tasks[tasks['location_type']=='point']
    tasks_point.index = range(0, len(tasks_point))
    tasks_region = tasks[tasks['location_type']=='region']

    id = 0
    tasks_info={}
    """优化的聚类流程：减少重复计算，限制极端拆分"""
    if len(tasks_point) != 0:
        coords_np = np.array(tasks_point['LLA'].to_list())
        # DBSCAN初始聚类（参数不变，但输入预处理优化）
        coords_rad = np.radians(coords_np[:,:2])
        dbscan = DBSCAN(
            eps=max_distance_km / 6371.0,
            min_samples=min_samples,
            metric='haversine',
            algorithm='ball_tree',
            leaf_size=50  # 增大leaf_size提升BallTree速度（轻微牺牲精度）
        )
        cluster_labels = dbscan.fit_predict(coords_rad)
        unique_labels = set(cluster_labels) - {-1}  # 排除噪声点
        
        valid_clusters = []
        invalid_clusters = []
        
        # 批量处理初始聚类结果
        for cluster_id in unique_labels:
            mask = (cluster_labels == cluster_id)
            cluster_points = coords_np[mask]
            is_valid, max_dist = validate_cluster_max_distance(cluster_points[:,:2], max_distance_km)

            cluster_data = {
                "id": cluster_id,
                "points": cluster_points,
                "point_indices": np.where(mask)[0],
                "max_distance_km": max_dist,
                "center": np.mean(cluster_points, axis=0)
            }
            
            if is_valid:
                valid_clusters.append(cluster_data)
            else:
                invalid_clusters.append(cluster_data)
        
        # 优化拆分逻辑：限制最大拆分次数（避免无限循环）
        new_cluster_id = max(unique_labels) + 1 if unique_labels else 0
        max_split_attempts = 10  # 最大尝试拆分次数
        
        for invalid in invalid_clusters:
            current_points = invalid['points']
            current_indices = invalid['point_indices']
            current_k = 2
            attempts = 0
            
            while attempts < max_split_attempts:
                # 用KMeans拆分（增加n_init但减少max_iter提升速度）
                kmeans = KMeans(
                    n_clusters=current_k,
                    random_state=42,
                    n_init=5,  # 减少初始化次数（默认10）
                    max_iter=100  # 减少迭代次数（默认300）
                )
                sub_labels = kmeans.fit_predict(np.radians(current_points[:,:2]))
                
                # 验证子簇
                sub_clusters = []
                all_valid = True
                for sub_id in range(current_k):
                    sub_mask = (sub_labels == sub_id)
                    sub_points = current_points[sub_mask]
                    sub_valid, sub_max = validate_cluster_max_distance(sub_points, max_distance_km)
                    if not sub_valid:
                        all_valid = False
                        break
                    sub_clusters.append((sub_points, sub_mask))
                
                if all_valid:
                    for sub_points, sub_mask in sub_clusters:
                        valid_clusters.append({
                            "id": new_cluster_id,
                            "points": sub_points,
                            "point_indices": current_indices[sub_mask],
                            "max_distance_km": validate_cluster_max_distance(sub_points)[1],
                            "center": np.mean(sub_points, axis=0)
                        })
                        new_cluster_id += 1
                    break
                
                current_k += 1
                attempts += 1
                if current_k > min(8, len(current_points)):  # 限制最大K值
                    # 极端情况：按空间密度拆分
                    tree = BallTree(np.radians(current_points), metric='haversine')
                    _, closest = tree.query(np.radians([current_points[0]]), k=len(current_points))
                    split_idx = len(current_points) // 2
                    for i in [0, 1]:
                        start = i * split_idx
                        end = None if i == 1 else split_idx
                        sub_points = current_points[closest[0][start:end]]
                        valid_clusters.append({
                            "id": new_cluster_id,
                            "points": sub_points,
                            "point_indices": current_indices[closest[0][start:end]],
                            "max_distance_km": validate_cluster_max_distance(sub_points)[1],
                            "center": np.mean(sub_points, axis=0)
                        })
                        new_cluster_id += 1
                    break
        
        for valid_cluster in valid_clusters:
            id = valid_cluster['id']
            location = tasks_point['location'][valid_cluster['point_indices']]
            sub_LLA = valid_cluster["points"]
            LLA = valid_cluster['center']
            task_priority = sum(tasks_point['task_priority'][valid_cluster['point_indices']])
            time_priority = max(tasks_point['time_priority'][valid_cluster['point_indices']])
            quality_priority = max(tasks_point['quality_priority'][valid_cluster['point_indices']])
            # weather_forecast = tasks_point['weather_forecast'][valid_cluster['point_indices'][0]]    #----------------------简单处理，应该拼接
            if 'continuous' in tasks_point['observation_mode'][valid_cluster['point_indices']].tolist():
                observation_mode = 'continuous' 
            else:
                observation_mode = 'single'
            location_type = 'point'
            tasks_info[id] = {
                'location' :','.join(location.tolist()),
                'sub_LLA' :sub_LLA.tolist(),
                'LLA' :LLA.tolist(),
                'task_priority' :task_priority,
                'time_priority' :time_priority,
                'quality_priority' :quality_priority,
                'observation_mode' :observation_mode,
                'location_type' :location_type,
                # 'weather_forecast' :weather_forecast
                }

    if len(tasks_region) != 0:
        for index, task in tasks_region.iterrows():
            tasks_info[id+1] = {
                'location' : task['location'],
                'LLA' : task['LLA'],
                'task_priority' : task['task_priority'],
                'time_priority' : task['time_priority'],
                'quality_priority' : task['quality_priority'],
                'observation_mode' : task['observation_mode'],
                'location_type' : task['location_type'],
                'location_diameter' : task['location_diameter'],
                # 'weather_forecast' : task['weather_forecast']
            }
            id = id + 1
    return pd.DataFrame(tasks_info).T




# ---------------------- 主程序（流程优化） ----------------------
if __name__ == "__main__":
    # 1. 快速读取数据
    txt_path = "dataset/task/任务描述.xlsx"
    tasks = read_excel(txt_path)
    print(f"成功加载 {len(tasks)} 个经纬度点")
    
    if len(tasks) == 0:
        print("无有效数据，程序退出")
        exit()
    
    # 2. 高效聚类（限制最大处理时间）
    import time
    start_time = time.time()
    tasks_info = cluster_by_distance(tasks, max_distance_km=10)
    print(f"聚类完成，耗时 {time.time() - start_time:.2f} 秒，共{len(tasks_info)}个聚类")
    
    # 3. 快速可视化
    visualize_clusters(tasks_info,subpoint=None,search_range=100, output_file="utils/map_util/html/map_with_clusters.html")


