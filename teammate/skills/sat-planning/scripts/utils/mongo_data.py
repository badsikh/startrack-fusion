import json
from pymongo import MongoClient
from datetime import datetime, timedelta,timezone
import time
import numpy as np
import requests
from operator import itemgetter
import os

def query_mongo_data(start_time, interval_seconds, duration_hours, collection_name=None):
    """
    从MongoDB查询数据并以字典格式返回，key为code字段
    
    参数:
    - start_time: 开始时间 (datetime对象)
    - interval_seconds: 取数据间隔 (秒)
    - duration_hours: 取数据时长 (小时)
    - collection_name: 集合名称 (可选)
    
    返回:
    - 字典，key为code字段，value为该code对应的数据列表
    """
    start_query_time = time.time()
    time_now = datetime.now(timezone.utc)
    if start_time>time_now:
        # ==================== MongoDB配置 ====================
        response = requests.post(
            # 'http://10.15.40.231:9010/apis/v1/forecast/getTopology', ## 日常
            'http://10.107.104.53:30348/apis/v1/forecast/getTopology',## 线上
            json={'startTime': 0, 'endTime': 0}, timeout=5
        )
        newest_data = response.json()['data']
    else:
        # # collection_name = 'forecast_satellite_topology_20260104'
        newest_data = "forecast_satellite_topology_"+start_time.strftime("%Y%m%d")

    # MONGODB_CONFIG = {　＃日常
    #     "host": "10.107.104.56",
    #     "port": 30459,
    #     "username": "user",
    #     "password": "CONFIGURE_VIA_ENV",  # 密码中的@会被特殊处理
    #     "auth_source": "app",        # 认证数据库
    #     "database": "app",           # 业务数据库
    #     "collection": collection_name or newest_data  # 目标集合
    # }
    MONGODB_CONFIG = {   #线上
            "host": "10.107.104.53",
            "port": 27017,
            "username": "user",
            "password": __import__("os").environ.get("STARTRACK_PASSWORD", ""),  # 密码中的@会被特殊处理
            "auth_source": "app",        # 认证数据库
            "database": "app",           # 业务数据库
            "collection": collection_name or newest_data  # 目标集合
        }
    # ==================== 构建连接字符串 ====================
    password_encoded = MONGODB_CONFIG['password'].replace('@', '%40')
    connection_string = (
        f"mongodb://{MONGODB_CONFIG['username']}:{password_encoded}"
        f"@{MONGODB_CONFIG['host']}:{MONGODB_CONFIG['port']}"
        f"/?authSource={MONGODB_CONFIG['auth_source']}&directConnection=true"
    )
    
    # ==================== 连接MongoDB ====================

    client = MongoClient(connection_string)
    db = client[MONGODB_CONFIG['database']]
    collection = db[MONGODB_CONFIG['collection']]
    
    print(f"成功连接到MongoDB集合: {newest_data}")
    
    # ==================== 计算时间范围 ====================
    start_time_ms = int(start_time.timestamp() * 1000)
    end_time = start_time + timedelta(hours=duration_hours)
    end_time_ms = int(end_time.timestamp() * 1000)
    
    filter_condition = {
        "time": {
            "$gte": start_time_ms,
            "$lte": end_time_ms
        }
    }
    # cursor = collection.find(filter_condition).batch_size(100)
    print(f"查询时间范围:")
    start_dt = datetime.fromtimestamp(start_time_ms / 1000)
    end_dt = datetime.fromtimestamp(end_time_ms / 1000)
    print(f"  起始时间: {start_time_ms} ({start_dt})")
    print(f"  结束时间: {end_time_ms} ({end_dt})")
    print(f"  时间间隔: {interval_seconds} 秒")
    
    # ==================== 执行查询 ====================
    # 使用聚合管道实现相同code每隔5行取1行的功能
    pipeline = [
        {"$match": filter_condition},
        # 按code分组并根据时间排序生成行号
        {
            "$setWindowFields": {
                "partitionBy": "$code",  # 按code分组
                "sortBy": {"time": 1},
                "output": {
                    "row_num": {
                        "$documentNumber": {}  # 在每个code组内生成行号 1,2,3,...
                    }
                }
            }
        },
        # 筛选每组内满足条件的行（每隔5行取1行）
        {"$match": {"$expr": {"$eq": [{"$mod": ["$row_num", interval_seconds]}, 1]}}},  # 取第1,6,11...行
        # 移除临时添加的行号字段
        {
            "$project": {
                "time": 1,           # 时间戳
                "x": 1,              # X坐标
                "y": 1,              # Y坐标
                "z": 1,              # Z坐标
                "xVelocity": 1,      # X方向速度
                "yVelocity": 1,      # Y方向速度
                "zVelocity": 1,      # Z方向速度
                # "latitude": 1,       # 纬度
                # "longitude": 1,      # 经度
                # "altitude": 1,       # 海拔高度
                "orbitNumber": 1,    # 轨道编号
                "code": 1,           # 卫星编码（分组依据）
            }
        }
    ]
    cursor = collection.aggregate(pipeline, batchSize=500)
    
    # 收集查询结果
    results = []

    row_index = 0
    for document in cursor:
        # 转换文档为可序列化的格式
        doc_data = json.loads(json.dumps(document, default=str))
        results.append(doc_data)
        row_index += 1
        
    print(f"查询完成，共获取 {row_index} 条记录")
    # end_query_time = time.time()
    # query_time = end_query_time - start_query_time
    # print(f"查询耗时: {query_time:.2f}秒")
    
    # 将结果转换为字典，key为code
    # 如果结果为空，返回空字典
    if not results:
        print("轨迹mongo查询结果为空")
        raise ValueError(f"轨迹mongo查询结果为空!")

    # 按code字段分组数据
    code_dict = {}
    for result in results:
        code = result.get('code')
        if code is not None:
            if code not in code_dict:
                code_dict[code] = []
            # 处理文档数据，移除_id字段
            # getter = itemgetter('time','x','y','z','xVelocity','yVelocity','zVelocity','latitude','longitude','altitude','orbitNumber')
            # getter = itemgetter('time','latitude','longitude','altitude','orbitNumber')
            getter = itemgetter('time','x','y','z','xVelocity','yVelocity','zVelocity','orbitNumber')
            # 一次获取多个值
            result = list(getter(result))
            code_dict[code].append(result)
    
    # print(f"数据已转换为字典格式，共包含 {len(code_dict)} 个不同的code")
    code_dict = {id:np.array(code_dict[id]) for id in code_dict.keys()}
    client.close()
    end_query_time = time.time()
    query_time = end_query_time - start_query_time
    print(f"查询总耗时: {query_time:.2f}秒")
    return code_dict
        
# 1. 获取当前脚本 (mongo_data.py) 所在的绝对路径
# 结果: /Users/cassis/Documents/02-code/sat_planning/utils
CURRENT_DIR = os.path.dirname(os.path.abspath(__file__)) 

# 2. 获取项目根目录 (utils 的上一级)
# 结果: /Users/cassis/Documents/02-code/sat_planning
PROJECT_ROOT = os.path.dirname(CURRENT_DIR)

# 3. 精准定位到 dataset/cache 目录
# 结果: /Users/cassis/Documents/02-code/sat_planning/dataset/cache
DEFAULT_CACHE_DIR = os.path.join(PROJECT_ROOT, "dataset", "cache")

def get_cached_mongo_data(start_time, interval_seconds, duration_hours, cache_dir=DEFAULT_CACHE_DIR):
    """
    带有本地缓存机制的数据获取函数（锁定 dataset/cache 目录）
    """
    # 确保缓存目录存在，如果连 dataset 文件夹都没有会自动创建
    os.makedirs(cache_dir, exist_ok=True)
    
    time_str = start_time.strftime("%Y%m%d")
    int_interval = int(interval_seconds)
    int_duration = int(duration_hours)
    
    cache_filename = f"sat_data_{time_str}_int{int_interval}s_dur{int_duration}h.npz"
    cache_filepath = os.path.join(cache_dir, cache_filename)
    
    # 1. 检查缓存是否存在
    if os.path.exists(cache_filepath):
        print(f"命中本地缓存，正在加载: {cache_filepath}")
        start_load_time = time.time()
        
        # 从本地 npz 文件加载数据
        with np.load(cache_filepath, allow_pickle=True) as data:
            code_dict = {key: data[key] for key in data.files}
            
        load_time = time.time() - start_load_time
        print(f"缓存加载完成，耗时: {load_time:.2f}秒，共包含 {len(code_dict)} 个code的数据")
        return code_dict

    # 2. 缓存未命中，调用原始的 MongoDB 查询
    print(f"未命中缓存（本地无 {time_str} 的数据），正在从 MongoDB 获取数据...")
    # 确保 query_mongo_data 在当前作用域或已被导入
    code_dict = query_mongo_data(start_time, interval_seconds, duration_hours)
    
    # 3. 将结果保存到本地缓存
    print(f"正在将数据序列化并保存到本地缓存...")
    start_save_time = time.time()
    # 使用压缩格式保存
    np.savez_compressed(cache_filepath, **code_dict)
    save_time = time.time() - start_save_time
    print(f"缓存写入完成，耗时: {save_time:.2f}秒，已保存至: {cache_filepath}")
    
    return code_dict
def test_mongo_select():
    """
    测试MongoDB查询功能
    对应Java的testMongoSelect方法
    """
    # 示例：使用封装函数查询数据
    # start_time = datetime(2026, 1, 4, 10, 0, 0)  # 2025-12-16 10:00:00
    start_time = datetime(2026, 7, 8, 0, 0, 0,tzinfo=timezone.utc)  # 2025-12-16 10:00:00
    interval_seconds = 10   # 每10秒取一次数据，转换为秒
    duration_hours = 48     # 查询2小时的数据
    
    # 调用封装后的函数
    data_array = get_cached_mongo_data(start_time, interval_seconds, duration_hours)
    print(data_array['SCS-01-03'][0])
    pass
    


# ==================== 主程序入口 ====================
if __name__ == "__main__":
    # 执行测试函数
    test_mongo_select()