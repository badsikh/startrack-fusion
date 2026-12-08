import os
import requests
from typing import Dict, List, Optional, Tuple, Any
import logging
from datetime import datetime, timedelta
import time


class GeoStarClient:
    """星图地球数据云服务类 - 提供海拔查询、天气查询、逆地理编码等功能"""
    
    def __init__(self, token: str = None, logger: logging.Logger = None):
        """
        初始化星图地球数据云服务
        
        Args:
            token: 星图地球API Token，优先级高于环境变量
            logger: 日志记录器，如果不提供则创建一个
        """
        # 优先使用传入的Token，其次从环境变量获取，最后使用默认值
        self.token = token or os.getenv("GEOSTAR_TOKEN", "b13db7f0c7f0fb8230ce7712bdf50a1f")
        
        # 星图地球API基础地址
        self.elevation_base_url = "https://api.open.geovisearth.com/pj/elevation/v1"
        self.weather_base_url = "https://api.open.geovisearth.com/v2/precision_grid/forecast/hour"
        self.regeocode_base_url = "https://api.open.geovisearth.com/pj/geo/v2/geocode/regeo"
        
        # 设置日志
        self.logger = logger or self._setup_logger()
        
        # 缓存配置
        self.cache = {}
        self.cache_enabled = True
    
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
    
    def _make_request(self, url: str, params: Dict = None, method: str = "GET", 
                     max_retries: int = 3, timeout: int = 10) -> Optional[Dict]:
        """
        发送HTTP请求的通用方法
        
        Args:
            url: 请求URL
            params: 请求参数
            method: 请求方法（GET/POST）
            max_retries: 最大重试次数
            timeout: 超时时间（秒）
            
        Returns:
            Optional[Dict]: 响应数据，失败返回None
        """
        retry_count = 0
        
        while retry_count < max_retries:
            try:
                self.logger.debug(f"发送请求: {url}, 参数: {params}")
                
                if method.upper() == "GET":
                    response = requests.get(url, params=params, timeout=timeout)
                else:
                    response = requests.post(url, json=params, timeout=timeout)
                
                response.raise_for_status()
                data = response.json()
                
                return data
                
            except requests.exceptions.Timeout as e:
                self.logger.warning(f"请求超时 (尝试 {retry_count + 1}/{max_retries}): {e}")
            except requests.exceptions.HTTPError as e:
                self.logger.warning(f"HTTP错误 (尝试 {retry_count + 1}/{max_retries}): {e}")
            except requests.exceptions.ConnectionError as e:
                self.logger.warning(f"连接错误 (尝试 {retry_count + 1}/{max_retries}): {e}")
            except Exception as e:
                self.logger.error(f"请求发生未知错误: {e}")
                return None
            
            retry_count += 1
            if retry_count < max_retries:
                wait_time = 2 ** retry_count  # 指数退避：2, 4, 8秒...
                self.logger.info(f"将在{wait_time}秒后进行第{retry_count+1}次重试")
                time.sleep(wait_time)
        
        self.logger.error(f"达到最大重试次数（{max_retries}次），请求失败")
        return None
    
    def get_elevation(self, longitude: float, latitude: float, use_cache: bool = True) -> Optional[float]:
        """
        获取海拔高度（星图地球API）
        
        Args:
            longitude: 经度 (WGS84)
            latitude: 纬度 (WGS84)
            use_cache: 是否使用缓存
            
        Returns:
            Optional[float]: 海拔高度（米），失败返回None
        """
        # 缓存键
        cache_key = f"elevation_{longitude}_{latitude}"
        
        # 检查缓存
        if use_cache and self.cache_enabled and cache_key in self.cache:
            self.logger.info(f"从缓存获取海拔: ({longitude}, {latitude})")
            return self.cache[cache_key]
        
        # 构建URL - 使用f-string动态生成
        url = f"{self.elevation_base_url}/{longitude}/{latitude}?token={self.token}"
        
        self.logger.info(f"请求海拔数据: ({longitude}, {latitude})")
        
        # 发送请求
        data = self._make_request(url)
        
        if data and 'data' in data:
            elevation = data['data']
            
            # 存入缓存
            if use_cache and self.cache_enabled:
                self.cache[cache_key] = elevation
            
            self.logger.info(f"成功获取海拔: {elevation}米")
            return elevation
        else:
            self.logger.error(f"获取海拔失败: {data}")
            return None
    
    def get_weather(self, latitude: float, longitude: float, duration: int = 24,
                   mete_codes: str = "ws,wd,vis,tem,rhu,pre", use_cache: bool = True) -> Dict:
        """
        获取天气预报数据（星图地球API）
        
        Args:
            latitude: 纬度
            longitude: 经度
            duration: 预测时长（小时）
            mete_codes: 气象代码，多个用逗号分隔，可选值：
                icon	天气现象ID
                tmp	温度（℃）
                tp	1h降水量（mm）
                tp_type	降水类型（0-非降水；1-降水；2-雪；3-雨夹雪）
                vis	能见度（m）
                rh	相对湿度(%)
                tcdc	总云量（%）
                pres	地面气压（hPa）
                ws	风速（m/s）
                wd	风向（°）
            use_cache: 是否使用缓存
            
        Returns:
            Dict: 包含气象数据的字典
        """
        # 计算起止时间
        start_time = datetime.now().strftime("%Y%m%d%H00")
        end_time = (datetime.now() + timedelta(hours=duration)).strftime("%Y%m%d%H00")
        
        # 缓存键
        cache_key = f"weather_{longitude}_{latitude}_{start_time}_{duration}_{mete_codes}"
        
        # 检查缓存
        if use_cache and self.cache_enabled and cache_key in self.cache:
            self.logger.info(f"从缓存获取天气数据: ({longitude}, {latitude})")
            return self.cache[cache_key]
        
        # 构建URL - 使用f-string动态生成
        url = (f"{self.weather_base_url}?location={longitude},{latitude}"
               f"&start={start_time}&end={end_time}&meteCodes={mete_codes}&token={self.token}")
        
        self.logger.info(f"请求天气数据: ({longitude}, {latitude}), 时长: {duration}小时, 气象代码: {mete_codes}")
        
        # 发送请求
        data = self._make_request(url)
        
        if data:
            # 处理返回数据，格式化为标准格式
            formatted_data = self._format_weather_data(data, mete_codes)
            
            # 存入缓存
            if use_cache and self.cache_enabled:
                self.cache[cache_key] = formatted_data
            
            self.logger.info(f"成功获取天气数据")
            return formatted_data
        else:
            self.logger.error("星图地球天气API请求失败")
            return {"error": "Failed to fetch weather data", "time_stamp": []}
    
    def _format_weather_data(self, raw_data: Dict, mete_codes: str) -> Dict:
        """
        格式化原始天气数据
        
        Args:
            raw_data: 原始API返回数据
            mete_codes: 请求的气象代码
            
        Returns:
            Dict: 格式化后的天气数据
        """
        # 初始化结果字典
        formatted = {
            "time_stamp": [],
        }
        
        # 根据请求的mete_codes初始化对应的字段
        code_list = mete_codes.split(',')
        code_mapping = {
            'ws': 'wind_speed',
            'wd': 'wind_direction', 
            'vis': 'visibility',
            'tem': 'temperature',
            'rhu': 'humidity',
            'pre': 'precipitation'
        }
        
        for code in code_list:
            if code in code_mapping:
                formatted[code_mapping[code]] = []
        
        # TODO: 根据星图地球的实际返回格式解析数据
        # 需要根据API文档完善以下解析逻辑
        if raw_data:
            # 示例解析逻辑（需要根据实际API返回结构调整）
            if 'data' in raw_data:
                data_list = raw_data['data'].get('list', [])
                for item in data_list:
                    formatted["time_stamp"].append(item.get('time', ''))
                    
                    for code in code_list:
                        if code in code_mapping and code in item:
                            formatted[code_mapping[code]].append(item.get(code))
        
        return formatted
    
    def get_regeocode(self, longitude: float, latitude: float, radius: int = 1000,
                     page_size: int = 10, current_page: int = 1, use_cache: bool = True) -> Dict:
        """
        https://open.geovisearth.com/support/document?docId=1000341&sid=183&source=%E5%9C%B0%E5%9B%BE%E6%9C%8D%E5%8A%A1
        根据经纬度获取地名（逆地理编码）- 星图地球API
        
        Args:
            longitude: 经度
            latitude: 纬度
            radius: 搜索半径（米）
            page_size: 每页数量
            current_page: 当前页码
            use_cache: 是否使用缓存
            
        Returns:
            Dict: 包含地址信息的字典
        """
        # 缓存键
        cache_key = f"regeocode_{longitude}_{latitude}_{radius}_{page_size}_{current_page}"
        
        # 检查缓存
        if use_cache and self.cache_enabled and cache_key in self.cache:
            self.logger.info(f"从缓存获取逆地理编码: ({longitude}, {latitude})")
            return self.cache[cache_key]
        
        # 构建URL和参数
        # 注意：根据星图地球API文档，这里可能需要使用不同的参数格式
        url = f"{self.regeocode_base_url}"
        params = {
            "location": f"{longitude},{latitude}",
            "radius": radius,
            "pageSize": page_size,
            "currentPage": current_page,
            "token": self.token
        }
        
        self.logger.info(f"请求逆地理编码: ({longitude}, {latitude})")
        
        # 发送请求
        data = self._make_request(url, params=params)
        
        result = {
            "status": "0",
            "location": {"lng": longitude, "lat": latitude},
            "formatted_address": "",
            "address_component": {},
            "pois": []
        }
        
        if data:
            result["status"] = "1"
            result["raw_data"] = data
            
            # TODO: 根据星图地球的实际返回格式解析地址信息
            # 需要根据API文档完善以下解析逻辑
            if 'regeocode' in data:
                result["formatted_address"] = data['regeocode'].get('formatted_address', '')
                if 'addressComponent' in data['regeocode']:
                    result["address_component"] = data['regeocode']['addressComponent']
                if 'pois' in data['regeocode']:
                    result["pois"] = data['regeocode']['pois']
            elif 'data' in data:
                # 另一种可能的返回格式
                result["formatted_address"] = data['data'].get('formatted_address', '')
            
            self.logger.info(f"成功获取逆地理编码信息")
            
            # 存入缓存
            if use_cache and self.cache_enabled:
                self.cache[cache_key] = result
        else:
            self.logger.error("获取逆地理编码失败")
        
        return result
    
    def batch_get_elevation(self, coordinates: List[Tuple[float, float]]) -> List[Dict]:
        """
        批量获取多个点的海拔
        
        Args:
            coordinates: 坐标列表，每个元素为 (经度, 纬度)
            
        Returns:
            List[Dict]: 每个坐标的海拔结果列表
        """
        results = []
        for lng, lat in coordinates:
            try:
                elevation = self.get_elevation(lng, lat)
                results.append({
                    "longitude": lng,
                    "latitude": lat,
                    "success": elevation is not None,
                    "elevation": elevation,
                    "error": None if elevation is not None else "获取失败"
                })
            except Exception as e:
                results.append({
                    "longitude": lng,
                    "latitude": lat,
                    "success": False,
                    "elevation": None,
                    "error": str(e)
                })
        
        return results
    
    def clear_cache(self):
        """清空缓存"""
        self.cache.clear()
        self.logger.info("缓存已清空")


# 使用示例
if __name__ == "__main__":
    # 创建星图地球客户端实例
    client = GeoStarClient()
    
    # 示例1：获取海拔
    print("=" * 50)
    print("示例1：获取海拔（星图地球）")
    # lng, lat = 116.4, 40.0
    lat, lng = 30.261153,119.89585  #之江实验室
    elevation = client.get_elevation(lng, lat)
    if elevation is not None:
        print(f"坐标 ({lng}, {lat}) 的海拔: {elevation}米")
    else:
        print(f"获取海拔失败")

    # # 示例3：批量获取海拔
    # print("\n" + "=" * 50)
    # print("示例3：批量获取海拔")
    # coordinates = [
    #     (116.4, 40.0),
    #     (121.5, 31.2),
    #     (114.5, 30.5)
    # ]
    # batch_results = client.batch_get_elevation(coordinates)
    # for result in batch_results:
    #     status = "成功" if result["success"] else "失败"
    #     print(f"({result['longitude']}, {result['latitude']}): {status} - {result['elevation']}米")
    
    # # 示例2：获取天气-----------没权限
    # print("\n" + "=" * 50)
    # print("示例2：获取天气（星图地球）")
    # weather_data = client.get_weather(lat, lng, duration=12, mete_codes="tcdc")
    # print(f"天气数据: {weather_data}")
    
    # 示例4：获取逆地理编码----------不好用，地名不准
    print("\n" + "=" * 50)
    print("示例4：获取逆地理编码（星图地球）")
    regeo_result = client.get_regeocode(lng, lat, radius=500)
    print(f"逆地理编码状态: {regeo_result['status']}")
    if regeo_result['status'] == '1':
        print(f"格式化地址: {regeo_result['formatted_address']}")
        print(f"原始数据: {regeo_result.get('raw_data', {})}")