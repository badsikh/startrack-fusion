from geopy.geocoders import Nominatim
from geopy.exc import GeocoderTimedOut, GeocoderUnavailable
import time
import os

# 设置代理
proxy = 'http://127.0.0.1:7890'  # Clash默认代理地址
os.environ['http_proxy'] = proxy
os.environ['https_proxy'] = proxy

def get_location_with_retry(locator, query, max_retries=3, delay=2):
    """带重试机制的地理编码"""
    for i in range(max_retries):
        try:
            location = locator.geocode(query, timeout=10)
            if location:
                return location
        except (GeocoderTimedOut, GeocoderUnavailable) as e:
            print(f"地理编码请求失败，重试 {i+1}/{max_retries}")
            time.sleep(delay)
    return None

locator = Nominatim(user_agent='satellite_graph')
query = '之将实验室'

# 尝试网络请求
location = get_location_with_retry(locator, query)
if location:
    print(f'{query}的经纬度: ({location.latitude}, {location.longitude})')
else:
    print(f'无法获取{query}的坐标，请检查代理设置')