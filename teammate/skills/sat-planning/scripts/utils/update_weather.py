import requests
from datetime import datetime,timedelta
import time 
import pandas as pd
import numpy as np
from typing import Dict, List, Any
#获取当前时刻往后n小时的云层厚度,范围［0-10］,北京时间
def fetch_weather_caiyun(lat: float,lon: float,duration=24) -> str:
    """调用彩云 API 获取天气
    主页：https://platform.caiyunapp.com/login
    lon: 经度
    lat: 维度"""
    weather_api_url = "https://api.caiyunapp.com/v2.6/{API_KEY}/{lon},{lat}/hourly"
    url = weather_api_url.format(API_KEY=__import__("os").environ.get("STARTRACK_API_KEY", ""), lon=lon, lat=lat)
    try:
        response = requests.get(url, params={"hourlysteps": 48})
        response.raise_for_status()
        data = response.json()
        raw_cloudrate = data.get("result", {}).get("hourly", {}).get("cloudrate", [])
    
        # 格式化时间
        # 格式化时间和云量数据
        time_stamps = []
        cloud_covers = []
        
        for entry in raw_cloudrate:
            # 处理时间格式
            iso_time = entry["datetime"].replace("Z", "+00:00")
            formatted_time = (datetime.fromisoformat(iso_time)-timedelta(hours=8)).strftime("%Y-%m-%d %H:%M:%S")
            time_stamps.append(formatted_time)
            
            # 处理云量数据 (转换为百分比)
            cloud_covers.append(entry["value"])  # 0-1之间的小数
            
        formatted_cloudrate = {
            "time_stamp": time_stamps,
            "cloud_cover": cloud_covers  
        }
        time.sleep(1)
        return formatted_cloudrate
    except requests.RequestException as e:
        print(f"获取天气失败: {e}")
        raise ValueError("Invalid weather")


def fetch_weather_hefeng(latitude, longitude, duration=24):
#  主页https://id.qweather.com/#/login
 # 先获取位置ID
    api_key = __import__("os").environ.get("STARTRACK_API_KEY", "")
    location_url = "https://pg2tunvj9p.re.qweatherapi.com/geo/v2/city/lookup"
    location_params = {
        'location': f"{longitude},{latitude}",
        'key': api_key
    }
    
    try:
        # 获取位置ID
        loc_response = requests.get(location_url, params=location_params, timeout=10)
        loc_data = loc_response.json()
        
        if loc_data['code'] != '200':
            print("位置查询失败")
            empty_result: Dict[str, List] = {}
            return empty_result
            
        location_id = loc_data['location'][0]['id']
        # print(f"位置ID: {location_id}")
        
        if duration<=24:
            duration=24
        elif duration<=72:
            duration=72
        else:
            duration=168
        
        # 获取天气预报 - 根据duration参数调整
        weather_url = f"https://pg2tunvj9p.re.qweatherapi.com/v7/weather/{duration}h"
        weather_params = {
            'location': location_id,
            'key': api_key
        }
        
        weather_response = requests.get(weather_url, params=weather_params, timeout=10)
        weather_data = weather_response.json()
        
        if weather_data['code'] != '200':
            print("天气数据获取失败")
            empty_result: Dict[str, List] = {}
            return empty_result
        
        # 解析数据，格式与彩云API保持一致
        time_stamps = []
        cloud_covers = []
        
        for hour in weather_data['hourly']:
            # 处理时间格式，与彩云API保持一致
            fx_time = hour['fxTime']
            # 转换为与彩云API相同的时间格式
            formatted_time = (datetime.fromisoformat(fx_time.replace("Z", "+00:00"))-timedelta(hours=8)).strftime("%Y-%m-%d %H:%M:%S")
            time_stamps.append(formatted_time)
            
            # 处理云量数据
            # 和风天气的cloud字段直接就是百分比数值，不需要转换
            cloud_value = float(hour.get('cloud', 0))/100  #缩放到0-1
            cloud_covers.append(cloud_value)  # 已经是百分比
        
        # 限制返回的数据量，根据duration参数
        if duration < len(time_stamps):
            time_stamps = time_stamps[:duration]
            cloud_covers = cloud_covers[:duration]
        
        formatted_cloudrate = {
            "time_stamp": time_stamps,
            "cloud_cover": cloud_covers
        }
        
        return formatted_cloudrate
        
    except Exception as e:
        print(f"和风天气API请求失败: {e}")
        raise ValueError("Invalid weather")
    
def fetch_weather_meteo(latitude: float, longitude: float, duration: int = 24) -> dict:
    """
    主页：https://open-meteo.com/
    调用 Open-Meteo API 获取天气数据
    输出格式与彩云天气、和风天气API保持一致
    
    Args:
        latitude (float): 纬度
        longitude (float): 经度  
        duration (int): 数据时长（小时数）
    
    Returns:
        dict: 包含时间戳和云量数据的字典，格式：{"time_stamp": [], "cloud_cover": []}
    """
    base_url = "https://api.open-meteo.com/v1/forecast"
    
    # 计算 forecast_days 基于 duration
    if duration<=24:
        forecast_days = 1  
    if duration<=72:
        forecast_days = 3  
    else:
        forecast_days = 7

    params = {
        'latitude': latitude,
        'longitude': longitude,
        'hourly': 'cloud_cover',
        'timezone': 'auto',
        'forecast_days': forecast_days
    }
    
    try:
        response = requests.get(base_url, params=params, timeout=10)
        response.raise_for_status()
        
        data = response.json()
        hourly_data = data.get('hourly', {})
        
        # 解析数据，格式与其他API保持一致
        time_stamps = []
        cloud_covers = []
        
        times = hourly_data.get('time', [])
        cloud_cover_data = hourly_data.get('cloud_cover', [])
        
        for i, (time_str, cloud_value) in enumerate(zip(times, cloud_cover_data)):
            # 限制返回的数据量，根据duration参数
            if duration > 0 and i >= duration:
                break
                
            # 处理时间格式，与其他API保持一致
            formatted_time = (datetime.fromisoformat(time_str.replace("Z", "+00:00"))-timedelta(hours=8)).strftime("%Y-%m-%d %H:%M:%S")
            time_stamps.append(formatted_time)
            
            # 处理云量数据（Open-Meteo的cloud_cover已经是百分比）
            cloud_covers.append(cloud_value/10)
        
        formatted_cloudrate = {
            "time_stamp": time_stamps,
            "cloud_cover": cloud_covers
        }
        
        return formatted_cloudrate
        
    except requests.exceptions.Timeout:
        print("请求超时，请检查网络连接")
        empty_result: Dict[str, List] = {}
        return empty_result
    except requests.exceptions.HTTPError as e:
        print(f"HTTP错误: {e}")
        empty_result: Dict[str, List] = {}
        return empty_result
    except Exception as e:
        print(f"发生错误: {e}")
        empty_result: Dict[str, List] = {}
        return empty_result


if __name__ == "__main__":
    lat,lon=45.754135	,126.707026
    # cloudrate1 = fetch_weather_caiyun(lat,lon,duration=24) #从当前时间往后１小时开始，duration可选值任意
    # print(cloudrate1)

    cloudrate2 = fetch_weather_hefeng(lat,lon,duration=24)   #从当前小时开始，可选值，24，72，168
    print(cloudrate2)

    # cloudrate3 = fetch_weather_meteo(lat,lon,duration=24)  #从当前北京时间０点开始
    # print(cloudrate3)
    # print(np.array(cloudrate1["cloud_cover"][1:])-cloudrate2["cloud_cover"][:-1])
    # print(np.array(cloudrate1["cloud_cover"][:9])-cloudrate3["cloud_cover"][15:])  #接近
    # print(np.array(cloudrate2["cloud_cover"][:10])-cloudrate3["cloud_cover"][14:])