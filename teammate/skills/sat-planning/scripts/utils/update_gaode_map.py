import os
import requests
from typing import Dict, List, Optional, Tuple
import logging

class AMapGeocoder:
    """高德地图地理编码/逆地理编码服务类"""
    
    def __init__(self, api_key: str = None, logger: logging.Logger = None):
        """
        初始化高德地图服务
        
        Args:
            api_key: 高德地图Web服务API Key，优先级高于环境变量
            logger: 日志记录器，如果不提供则创建一个
        """
        # 优先使用传入的API Key，其次从环境变量获取，最后使用默认值
        self.amap_key = api_key or os.getenv("AMAP_KEY", "84ddba1c0526d4d666bfbd707455cbbf")
        
        # 高德API接口地址
        self.geocode_url = "https://restapi.amap.com/v3/geocode/geo"  # 地理编码（地名→经纬度）
        self.regeocode_url = "https://restapi.amap.com/v3/geocode/regeo"  # 逆地理编码（经纬度→地名）
        
        # 设置日志
        self.logger = logger or self._setup_logger()
        
        # 预定义重要地点缓存（可选）
        self.important_locations = {
            "天安门": [39.9087, 116.3975],
            "上海外滩": [31.2397, 121.4998],
            "广州塔": [23.1064, 113.3245],
            # 可继续添加其他重要地点...
        }
    
    def _setup_logger(self) -> logging.Logger:
        """设置日志记录器"""
        logger = logging.getLogger(__name__)
        if not logger.handlers:
            handler = logging.StreamHandler()
            formatter = logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s')
            handler.setFormatter(formatter)
            logger.addHandler(handler)
            logger.setLevel(logging.INFO)
        return logger
    
    def get_geocode(self, location: str, city: str = None) -> Dict:
        """
        根据地名获取经纬度（地理编码）
        
        Args:
            location: 地址名称，如"北京市朝阳区阜通东大街6号"
            city: 城市限定（可选），如"北京"，可提高准确性
            
        Returns:
            Dict: 包含经纬度信息的字典
            
        Raises:
            ValueError: 当无法获取有效的地理编码信息时
        """
        # 1. 检查缓存中的重要地点
        if location in self.important_locations:
            self.logger.info(f"从缓存获取 {location} 的坐标")
            lat, lng = self.important_locations[location]
            return {
                "status": "1",
                "count": "1",
                "location": {"lng": lng, "lat": lat},
                "formatted_address": f"缓存位置: {location}",
                "center": [lat, lng, 0]
            }
        
        # 2. 准备API请求参数
        params = {
            "key": self.amap_key,
            "address": location,
            "output": "json"
        }
        
        if city:
            params["city"] = city
        
        try:
            # 3. 发送请求
            self.logger.info(f"请求地理编码: {location}")
            response = requests.get(self.geocode_url, params=params, timeout=10)
            response.raise_for_status()
            
            # 4. 解析响应
            data = response.json()
            
            if data.get("status") == "1" and data.get("count") != "0":
                geocode = data["geocodes"][0]
                lng_str, lat_str = geocode["location"].split(",")
                lng, lat = float(lng_str), float(lat_str)
                
                self.logger.info(f"成功获取 {location} 的坐标: {lng}, {lat}")
                
                return {
                    "status": "1",
                    "count": data.get("count", "0"),
                    "location": {"lng": lng, "lat": lat},
                    "formatted_address": geocode.get("formatted_address", ""),
                    "province": geocode.get("province", ""),
                    "city": geocode.get("city", ""),
                    "district": geocode.get("district", ""),
                    "center": [lat, lng, 0]
                }
            else:
                error_msg = data.get("info", "未知错误")
                self.logger.error(f"获取 {location} 地理编码失败: {error_msg}")
                raise ValueError(f"无法获取地理编码: {error_msg}")
                
        except requests.RequestException as e:
            self.logger.error(f"请求地理编码API失败: {e}")
            raise ValueError(f"API请求失败: {e}")
        except (KeyError, IndexError, ValueError) as e:
            self.logger.error(f"解析地理编码响应失败: {e}")
            raise ValueError(f"响应解析失败: {e}")
    
    def get_regeocode(self, longitude: float, latitude: float, extensions: str = "base") -> Dict:
        """
        根据经纬度获取地名（逆地理编码）
        
        Args:
            longitude: 经度（高德坐标系GCJ-02）
            latitude: 纬度（高德坐标系GCJ-02）
            extensions: 返回结果控制，可选值：
                       - "base": 返回基本地址信息（默认）
                       - "all": 返回基本地址信息和附近POI信息
            
        Returns:
            Dict: 包含地址信息的字典
            
        Raises:
            ValueError: 当无法获取有效的逆地理编码信息时
        """
        # 1. 准备API请求参数
        params = {
            "key": self.amap_key,
            "location": f"{longitude},{latitude}",
            "output": "json",
            "extensions": extensions
        }
        
        try:
            # 2. 发送请求
            self.logger.info(f"请求逆地理编码: {longitude}, {latitude}")
            response = requests.get(self.regeocode_url, params=params, timeout=10)
            response.raise_for_status()
            
            # 3. 解析响应
            data = response.json()
            
            if data.get("status") == "1":
                regeocode = data.get("regeocode", {})
                address_component = regeocode.get("addressComponent", {})
                
                self.logger.info(f"成功获取坐标 ({longitude}, {latitude}) 的地址信息")
                
                result = {
                    "status": "1",
                    "formatted_address": regeocode.get("formatted_address", ""),
                    "address_component": {
                        "province": address_component.get("province", ""),
                        "city": address_component.get("city", ""),
                        "district": address_component.get("district", ""),
                        "township": address_component.get("township", ""),
                        "street": address_component.get("street", ""),
                        "street_number": address_component.get("streetNumber", ""),
                    },
                    "location": {"lng": longitude, "lat": latitude}
                }
                
                # 如果启用了扩展，添加POI信息
                if extensions == "all" and "pois" in regeocode:
                    result["pois"] = regeocode.get("pois", [])
                
                return result
            else:
                error_msg = data.get("info", "未知错误")
                self.logger.error(f"获取逆地理编码失败: {error_msg}")
                raise ValueError(f"无法获取逆地理编码: {error_msg}")
                
        except requests.RequestException as e:
            self.logger.error(f"请求逆地理编码API失败: {e}")
            raise ValueError(f"API请求失败: {e}")
        except (KeyError, ValueError) as e:
            self.logger.error(f"解析逆地理编码响应失败: {e}")
            raise ValueError(f"响应解析失败: {e}")
    
    def batch_process(self, locations: List[str]) -> List[Dict]:
        """
        批量处理多个地址的地理编码
        
        Args:
            locations: 地址字符串列表
            
        Returns:
            List[Dict]: 每个地址的地理编码结果列表
        """
        results = []
        for location in locations:
            try:
                result = self.get_geocode(location)
                results.append({"location": location, "success": True, "data": result})
            except ValueError as e:
                results.append({"location": location, "success": False, "error": str(e)})
        
        return results


# 使用示例
if __name__ == "__main__":
    # 设置你的高德API Key（优先从环境变量获取）
    # export AMAP_KEY="CONFIGURE_VIA_ENV"
    
    # 创建地理编码器实例
    geocoder = AMapGeocoder()
    
    # # 示例1：根据地名获取经纬度
    # try:
    #     # 获取单个地址的坐标
    #     address = "北京市朝阳区阜通东大街6号"
    #     result = geocoder.get_geocode(address)
    #     print(f"地址: {address}")
    #     print(f"经纬度: {result['location']}")
    #     print(f"格式化地址: {result['formatted_address']}")
    #     print(f"行政区划: {result['province']} {result['city']} {result['district']}")
    #     print()
        
    #     # 获取带城市限定的地址坐标
    #     result2 = geocoder.get_geocode("清华大学", city="北京")
    #     print(f"清华大学坐标: {result2['location']}")
    #     print()
        
    # except ValueError as e:
    #     print(f"错误: {e}")
    
    # 示例2：根据经纬度获取地名
    try:
        # 使用坐标获取地址信息  56.469727

        # lat, lng = 44.887069 , 54.159913  # 天安门附近

        lat, lng = 30.261153,119.89585  #之江实验室
        regeocode_result = geocoder.get_regeocode(lng, lat)
        
        print(f"坐标 ({lng}, {lat}) 对应的地址:")
        print(f"格式化地址: {regeocode_result['formatted_address']}")
        addr_comp = regeocode_result['address_component']
        print(f"省: {addr_comp['province']}")
        print(f"市: {addr_comp['city']}")
        print(f"区: {addr_comp['district']}")
        print(f"街道: {addr_comp['street']}")
        print()

        # 获取扩展信息（包含附近POI）
        print("获取扩展信息（包含附近POI）...")
        full_result = geocoder.get_regeocode(lng, lat, extensions="all")
        if "pois" in full_result and len(full_result["pois"]) > 0:
            print(f"附近有 {len(full_result['pois'])} 个POI:")
            for poi in full_result["pois"][:3]:  # 显示前3个
                print(f"  - {poi.get('name')} ({poi.get('type')})")
        
    except ValueError as e:
        print(f"错误: {e}")
    
    # # 示例3：批量处理
    # addresses = ["上海东方明珠", "广州塔", "深圳腾讯大厦"]
    # print(f"\n批量处理地址...")
    # batch_results = geocoder.batch_process(addresses)
    
    # for res in batch_results:
    #     status = "成功" if res["success"] else "失败"
    #     print(f"{res['location']}: {status}")
    #     if res["success"]:
    #         print(f"  坐标: {res['data']['location']}")