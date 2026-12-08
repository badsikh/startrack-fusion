import json
from pymongo import MongoClient
from datetime import datetime, timedelta, timezone
import time
import numpy as np
import requests

def query_mongo_data(start_time, interval_seconds, duration_hours, collection_name=None, chunk_hours=6):
    """
    从MongoDB查询数据并以字典格式返回，key为code字段
    
    参数:
    - start_time: 开始时间 (datetime对象)
    - interval_seconds: 取数据间隔 (秒)
    - duration_hours: 取数据时长 (小时)
    - collection_name: 集合名称 (可选)
    - chunk_hours: 每次查询的时间分段大小（小时），防止内存溢出
    
    返回:
    - 字典，key为code字段，value为该code对应的numpy数组数据
    """
    start_query_time = time.time()
    time_now = datetime.now(timezone.utc)
    
    # 确定表名
    if start_time > time_now:
        # 日常 / 线上 环境 URL
        response = requests.post(
            'http://10.107.104.53:30348/apis/v1/forecast/getTopology', 
            json={'startTime': 0, 'endTime': 0}, timeout=5
        )
        newest_data = response.json()['data']
    else:
        newest_data = "forecast_topology_" + start_time.strftime("%Y%m%d")

    # ==================== MongoDB配置 (线上) ====================
    MONGODB_CONFIG = {   
        "host": "10.107.104.53",
        "port": 27017,
        "username": "user",
        "password": __import__("os").environ.get("STARTRACK_PASSWORD", ""),
        "auth_source": "app",
        "database": "app",
        "collection": collection_name or newest_data
    }
    
    password_encoded = MONGODB_CONFIG['password'].replace('@', '%40')
    connection_string = (
        f"mongodb://{MONGODB_CONFIG['username']}:{password_encoded}"
        f"@{MONGODB_CONFIG['host']}:{MONGODB_CONFIG['port']}"
        f"/?authSource={MONGODB_CONFIG['auth_source']}&directConnection=true"
    )
    
    client = MongoClient(connection_string)
    db = client[MONGODB_CONFIG['database']]
    collection = db[MONGODB_CONFIG['collection']]
    
    print(f"成功连接到MongoDB集合: {MONGODB_CONFIG['collection']}")
    
    # ==================== 时间计算与分段 ====================
    start_time_ms = int(start_time.timestamp() * 1000)
    end_time_ms = start_time_ms + int(duration_hours * 3600 * 1000)
    interval_ms = interval_seconds * 1000
    chunk_ms = int(chunk_hours * 3600 * 1000)

    # 精确计算需要抽取的所有时间戳 (基于一秒一拓扑的特性)
    all_target_times = list(range(start_time_ms, end_time_ms + 1, interval_ms))
    
    print(f"查询时间范围:")
    print(f"  起始时间: {start_time_ms} ({datetime.fromtimestamp(start_time_ms / 1000, timezone.utc)})")
    print(f"  结束时间: {end_time_ms} ({datetime.fromtimestamp(end_time_ms / 1000, timezone.utc)})")
    print(f"  时间间隔: {interval_seconds} 秒")
    print(f"  预计拉取快照总数: {len(all_target_times)} 条")

    # 仅投影需要的字段，极大降低内存占用
    projection = {
        "_id": 0,
        "time": 1,
        "satellite.code": 1,
        "satellite.x": 1,
        "satellite.y": 1,
        "satellite.z": 1,
        "satellite.xVelocity": 1,
        "satellite.yVelocity": 1,
        "satellite.zVelocity": 1,
        "satellite.orbitNumber": 1
    }

    code_dict = {}
    total_docs_fetched = 0

    # ==================== 分段执行查询 ====================
    # 按时间段切片，避免单次 $in 查询数组过大或返回数据过多
    for chunk_start_ms in range(start_time_ms, end_time_ms, chunk_ms):
        chunk_end_ms = min(chunk_start_ms + chunk_ms, end_time_ms)
        
        # 筛选出当前 chunk 内的目标时间戳
        chunk_target_times = [t for t in all_target_times if chunk_start_ms <= t < chunk_end_ms]
        if not chunk_target_times:
            continue
            
        filter_condition = {
            "time": {"$in": chunk_target_times}
        }
        
        cursor = collection.find(filter_condition, projection).batch_size(100)
        
        for doc in cursor:
            total_docs_fetched += 1
            t = doc.get("time")
            
            # 遍历单个拓扑快照内的所有卫星
            for sat in doc.get("satellite", []):
                code = sat.get("code")
                if not code:
                    continue
                    
                if code not in code_dict:
                    code_dict[code] = []
                
                # 按照原先的 itemgetter 顺序进行组织
                # 顺序: time, x, y, z, xVelocity, yVelocity, zVelocity, orbitNumber
                code_dict[code].append([
                    t,
                    sat.get('x'),
                    sat.get('y'),
                    sat.get('z'),
                    sat.get('xVelocity'),
                    sat.get('yVelocity'),
                    sat.get('zVelocity'),
                    sat.get('orbitNumber')
                ])

        print(f"  已完成时间段 {chunk_start_ms} 到 {chunk_end_ms} 的读取...")

    client.close()
    
    if not code_dict:
        print("轨迹mongo查询结果为空")
        raise ValueError(f"轨迹mongo查询结果为空!")

    # ==================== 转换为 Numpy 数组 ====================
    # 确保时间戳升序排序 (因为 MongoDB 返回的文档顺序可能打乱)
    for code in code_dict:
        # 按第一列 (time) 排序
        code_dict[code].sort(key=lambda row: row[0])
        code_dict[code] = np.array(code_dict[code])

    end_query_time = time.time()
    print(f"查询完成，共获取 {total_docs_fetched} 条拓扑记录，包含 {len(code_dict)} 颗卫星。")
    print(f"查询总耗时: {end_query_time - start_query_time:.2f}秒")
    
    return code_dict

def test_mongo_select():
    """
    测试MongoDB查询功能
    """
    # 这里根据你的新表名构造逻辑，确保传入 start_time 能命中正确的表
    start_time = datetime(2026, 7, 5, 1, 0, 0, tzinfo=timezone.utc)
    interval_seconds = 10   # 每10秒取一次数据
    duration_hours = 48      # 查询48小时的数据
    
    # 调用封装后的函数
    data_array = query_mongo_data(start_time, interval_seconds, duration_hours)
    
    # 打印测试
    if 'SCS-01-03' in data_array:
        print("\nSCS-01-03 卫星的第一条记录:")
        print(data_array['SCS-01-03'][0])

if __name__ == "__main__":
    test_mongo_select()