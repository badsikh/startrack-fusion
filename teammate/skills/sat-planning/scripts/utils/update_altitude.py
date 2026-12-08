import requests
from requests.exceptions import SSLError
from functools import wraps
import time

def get_elevation_v1(latitude,longitude,max_retries=3):
    """
    通过Open Topo Data API获取指定经纬度的海拔高度
    
    参数:
        latitude (float): 纬度
        longitude (float): 经度
        
    返回:
        float: 海拔高度(米)，若请求失败则返回None
    """
    # API基础URL
    base_url = "https://api.opentopodata.org/v1/srtm30m"
    
    # 构建请求参数
    params = {
        "locations": f"{latitude},{longitude}"
    }
    
    # 记录当前重试次数
    retry_count = 0
    
    while retry_count < max_retries:
        try:
            response = requests.get(base_url, params=params)
            response.raise_for_status()  # 检查请求是否成功
            
            data = response.json()
            if data.get("results"):
                return data["results"][0]["elevation"]
            else:
                print("未找到海拔数据")
                return None
                
        except requests.exceptions.HTTPError as e:
            retry_count += 1
            # print(f"HTTP错误: {e}")
            
            # 如果还没到最大重试次数，等待后重试
            if retry_count < max_retries:
                wait_time = 2 ** retry_count  # 指数退避：2, 4, 8秒...
                # print(f"将在{wait_time}秒后进行第{retry_count+1}次重试（共{max_retries}次）")
                time.sleep(wait_time)
            else:
                print(f"已达到最大重试次数（{max_retries}次），请求失败")
                return None
                
        except requests.exceptions.ConnectionError:
            # print("连接错误，请检查网络连接")
            return None
        except requests.exceptions.Timeout:
            # print("请求超时")
            return None
        except Exception as e:
            # print(f"发生错误: {e}")
            return None
def get_elevation(latitude, longitude,max_retries=3):
    """
    使用星图地球数据云API查询海拔
    https://open.geovisearth.com/product/map
    参数:
        longitude: 经度 (WGS84)
        latitude: 纬度 (WGS84)
        token: 你的API密钥（例如 c3b75b33294652fe6a90a622f2740aec）
    返回:
        elevation: 海拔高度（米），失败则返回None
    """
    # 构建URL
    url = f"https://api.open.geovisearth.com/pj/elevation/v1/{longitude}/{latitude}?token=b13db7f0c7f0fb8230ce7712bdf50a1f"
    retry_count = 0
    
    while retry_count < max_retries:
        try:
            response = requests.get(url, timeout=5)
            response.raise_for_status()  # 检查HTTP错误
            data = response.json()
            
            # 根据星图地球的返回结构解析数据（以下是示例，需按实际调整）
            # 假设返回为JSON格式，包含"elevation"字段
            if 'data' in data:
                return data['data']
            else:
                print("未找到海拔数据")
                return None
                
        except requests.exceptions.HTTPError as e:
            retry_count += 1
            # print(f"HTTP错误: {e}")
            
            # 如果还没到最大重试次数，等待后重试
            if retry_count < max_retries:
                wait_time = 2 ** retry_count  # 指数退避：2, 4, 8秒...
                # print(f"将在{wait_time}秒后进行第{retry_count+1}次重试（共{max_retries}次）")
                time.sleep(wait_time)
            else:
                print(f"已达到最大重试次数（{max_retries}次），请求失败")
                return None
                
        except requests.exceptions.ConnectionError:
            # print("连接错误，请检查网络连接")
            return None
        except requests.exceptions.Timeout:
            # print("请求超时")
            return None
        except Exception as e:
            # print(f"发生错误: {e}")
            return None
        



if __name__ == "__main__":
    lat, lon = 39.65116117,	118.1982111
    elevation = get_elevation_v1(lat,lon)
    print(elevation)
    elevation = get_elevation(lat,lon)
    print(elevation)



