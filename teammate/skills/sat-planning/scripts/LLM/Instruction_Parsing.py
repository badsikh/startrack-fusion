import os
import json
import requests
from openai import OpenAI  
from datetime import datetime, timedelta,timezone
from typing import  Dict, Tuple #, Optional, Union, Any,List
import logging
import json
import uuid
from typing import Dict, List, Any
from ..utils.update_weather import *
#############################################
#  自然语言指令解析模块
#############################################
    


class Task:
    """ 观测任务类，结构化存储任务信息 """

    def __init__(self, location, lla, task_priority, time_priority, quality_priority,validity_period,
                 cloudrate, observation_mode="continuous", location_type="point", location_diameter=None):
        self.task_id = str(uuid.uuid4())[:8]
        self.location = location
        self.lla = lla
        self.task_priority = task_priority
        self.time_priority = time_priority
        self.quality_priority = quality_priority
        self.validity_period = validity_period
        self.cloudrate = cloudrate  # list of {'datetime': ..., 'value': ...}
        self.observation_mode = observation_mode
        self.location_type = location_type
        self.location_diameter = location_diameter


    def to_dict(self):
        cloud_cover = []
        for entry in self.cloudrate:
            # dt = datetime.strptime(entry['datetime'], "%Y-%m-%d %H:%M:%S")
            # dt_str = dt.isoformat(timespec='milliseconds')  # 保持格式一致
            value = min(int(round(entry['value'] * 10)), 10)
            # cloud_cover.append([dt_str, value])

            cloud_cover.append([entry['datetime'], value])
        task_dict = {
            self.task_id: {
                "location": self.location,
                "LLA": self.lla,
                "task_priority": self.task_priority,
                "time_priority": self.time_priority,
                "quality_priority": self.quality_priority,
                "validity_period":  self.validity_period,
                "cloud_cover": cloud_cover,
                "observation_mode": self.observation_mode,
                "location_type": self.location_type
            }
        }

        if self.location_type == "region":
            task_dict[self.task_id]["location_diameter"] = self.location_diameter

        return task_dict

    def to_json(self) -> str:
        """ 以 JSON 格式返回任务信息 """
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2)

    def __repr__(self):
        return f"Task({self.to_json()})"


class CommParser:
    """ 任务解析类，解析自然语言指令并获取目标信息 """

    def __init__(self, llm_client, amap_key: str, caiyun_api_key: str,logger):
        """
        :param llm_client: LLM API 客户端
        :param amap_key: 高德 API Key
        :param caiyun_api_key: 彩云 API Key
        """
        self.llm = llm_client
        self.amap_key = amap_key
        self.caiyun_api_key = caiyun_api_key

        self.amap_geocode_url = "https://restapi.amap.com/v3/geocode/geo"
        self.weather_api_url = "https://api.caiyunapp.com/v2.6/{API_KEY}/{lon},{lat}/hourly"

        self.satellite_camera_width = 10.0
        self.logger = logger
        self.important_locations = {   #lat.lon
            "杭州西湖": [30.251381,120.154974,  0],
            "之江实验室": [30.267847,119.902168,  0],
            "杭州市区": [30.254933,120.192267,  0]
        }

    def parse_command_1(self, user_input: str) -> Task:
        """解析用户输入，返回新的 Task 对象（结构与 task_plan.json 保持一致）"""
        task_params = self._parse_user_input(user_input)
        coordinates = self._get_geocode(task_params["location"])

        lla=[coordinates["center"][0], coordinates["center"][1], 0]
        plan_time_start = (datetime.now(timezone.utc)+ timedelta(hours=2)).strftime('%Y-%m-%d %H:%M:%S.%f')[:-3] #当前时间往后两小时
        Planning_duration = task_params["validity_period_days"] * 24
        task_params = {
            "location": task_params["location"],
            # "lat": coordinates["center"][0],
            # "lon": coordinates["center"][1],
            "LLA": lla,
            "task_priority": 1,
            "time_priority": 1,
            "quality_priority": 1,
            "observation_mode": task_params.get("observation_mode", "continuous"),
            "location_type": "point",
        }
        tasks = pd.DataFrame([task_params])  
        return tasks,plan_time_start, Planning_duration

            

    def parse_command(self, user_input: str) -> Task:
        """解析用户输入，返回新的 Task 对象（结构与 task_plan.json 保持一致）"""
        task_params = self._parse_user_input(user_input)

        coordinates = self._get_geocode(task_params["location"])
        weather = fetch_weather_caiyun(coordinates["center"][0], coordinates["center"][1],duration=24)
        start_time_str, end_time_str = self._calculate_time_range(task_params["validity_period_days"])


        # 转换为 datetime 对象以进行时间循环
        start_time = datetime.strptime(start_time_str, "%Y-%m-%d %H:%M:%S")
        end_time = datetime.strptime(end_time_str, "%Y-%m-%d %H:%M:%S")

        # 预处理：将 weather 列表转为 {datetime: value} 字典
        cloudrate_list = weather.get("cloudrate", [])
        cloudrate_map = {item["datetime"]: item["value"] for item in cloudrate_list}

        # 向下对齐时间到整点小时
        def align_to_hour(dt: datetime) -> datetime:
            return dt.replace(minute=0, second=0, microsecond=0)

        cloudrate = []
        current_time = align_to_hour(start_time)
        while current_time <= end_time:
            time_str = current_time.strftime("%Y-%m-%d %H:%M:%S")
            rate = cloudrate_map.get(time_str, 0.0)
            cloudrate.append({"datetime": time_str, "value": rate})
            current_time += timedelta(hours=1)

        return Task(
            location=task_params["location"],
            lla=[coordinates["center"][0], coordinates["center"][1], 0],  # LLA: lon, lat, alt
            task_priority=task_params["task_priority"],
            time_priority=task_params["time_priority"],
            quality_priority=task_params["quality_priority"],
            validity_period=task_params["validity_period_days"],
            cloudrate=cloudrate,
            observation_mode=task_params['observation_mode'],
            location_type="region" if task_params["is_area"] else "point",
            location_diameter=task_params.get("area_size")
        )

    def _parse_user_input(self, user_input: str) -> Dict:
        """使用 LLM 解析用户输入"""

        PROMPT_TEMPLATE =  """你是卫星观测任务解析助手，负责解析自然语言指令并转换为卫星系统可理解的格式。
        提取以下信息：
        1. 目标位置名称
        2. 位置类型 (point/area): 点目标捕捉还是区域覆盖
        3. 观测模式 (single/continuous): single表示单次观测，continuous表示连续观测
        4. 任务、时间、质量优先级 (1-5)
        5. 任务有效期 (天数)
        6. 区域半径（如适用）

        规则：
        - 目前卫星的载荷幅宽为 10 km，如果目标范围超过幅宽，则需要使用区域覆盖模式
        - 任务优先级、时间优先级、质量优先级均为 1-5 的整数，数值越大表示优先级越高
        - 任务有效期为指定天数后的当前时间
        - 区域半径为覆盖区域的半径，单位为 km
        - 建筑物、地标一般为 point
        - 城市、大的湖泊、流域等一般为 area
        - 例子：杭州西湖-坐标[120.155,30.25], 位置类型 point （区域半径小于10km 幅宽）， 观测模式 single，任务优先级 5，时间优先级 5，质量优先级 5，任务有效期 2 天内。

        用户指令：
        {user_input}

        请解析指令并以 JSON 格式返回：
        {{
            "location": "目标位置",
            "is_area": true/false,
            "observation_mode": "single/continuous",
            "task_priority": 1-5,
            "time_priority": 1-5,
            "quality_priority": 1-5,
            "validity_period_days": 天数, 一般 2 天内。
            "area_size": 区域半径 (如适用)
        }}
        只返回JSON格式，不要有其他说明。
        """
        prompt = PROMPT_TEMPLATE.format(user_input=user_input)
        response = self.llm.chat.completions.create(model="qwen-max", messages=[{"role": "system", "content": prompt}])
        return json.loads(response.choices[0].message.content)

    def _get_geocode(self, location: str) -> Dict:
        """调用高德 API 获取经纬度"""
        if location in self.important_locations:
            return {"center": self.important_locations[location]}

        params = {"key": self.amap_key, "address": location, "output": "json"}
        try:
            response = requests.get(self.amap_geocode_url, params=params)
            response.raise_for_status()
            data = response.json()
            if data.get("status") == "1" and data.get("count") != "0":
                lng, lat = map(float, data["geocodes"][0]["location"].split(","))
                return {"center": [lat, lng, 0]}
            else:
                self.logger.error(f"获取地理经纬度失败！")
                raise ValueError("Invalid location")

        except requests.RequestException as e:
            self.logger.error(f"获取地理经纬度失败: {e}")
            raise ValueError("Invalid location")

    def _fetch_weather(self, lon: float, lat: float) -> str:
        """调用彩云 API 获取天气"""
        url = self.weather_api_url.format(API_KEY=self.caiyun_api_key, lon=lon, lat=lat)
        try:
            response = requests.get(url, params={"hourlysteps": 48})
            response.raise_for_status()
            data = response.json()
            raw_cloudrate = data.get("result", {}).get("hourly", {}).get("cloudrate", [])
        
            # 格式化时间
            formatted_cloudrate = [
                {
                    "datetime": datetime.fromisoformat(entry["datetime"].replace("Z", "+00:00")).strftime("%Y-%m-%d %H:%M:%S"),
                    "value": entry["value"]
                }
                for entry in raw_cloudrate
            ]
            result: Dict[str, List] = {"cloudrate": formatted_cloudrate}
            return result

        except requests.RequestException as e:
            self.logger.error(f"获取天气失败: {e}")
        result: Dict[str, List] = {"cloudrate": []}
        return result
    
    def _calculate_time_range(self, validity_days: int) -> Tuple[str, str]:
        """计算任务的开始时间和结束时间"""
        now = datetime.now()
        end_time = now + timedelta(days=validity_days)
        return now.strftime('%Y-%m-%d %H:%M:%S'), end_time.strftime('%Y-%m-%d %H:%M:%S')

def create_LLM(logger=None):
    if logger==None:
        logger = logging.getLogger('LLM')
    # 配置 API Keys
    AMAP_KEY = os.getenv("AMAP_KEY", "84ddba1c0526d4d666bfbd707455cbbf")  
    CAIYUN_API_KEY = os.getenv("CAIYUN_API_KEY", "67JCvZ2qyIy9B8Om")

    # 初始化 LLM 客户端
    client = OpenAI(
        api_key=__import__("os").environ.get("STARTRACK_DASHSCOPE_API_KEY", ""),
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1"
    )

    # 初始化 CommParser
    LLM = CommParser(client, AMAP_KEY, CAIYUN_API_KEY,logger)
    return LLM

def Language_input(LLM,user_input,starttime):
        tasks = LLM.parse_command(user_input).to_dict()

        env_tasks={}
        for task_id in tasks:
            task = tasks[task_id]
            if 'Cloud_cover' in task.keys():
                Cloud_cover = np.array(task['Cloud_cover'])
                env_tasks[task_id]={}
                env_tasks[task_id]['time_stamp']=Cloud_cover[:,0]
                env_tasks[task_id]['cloud_cover']=Cloud_cover[:,1].astype(np.float32)

        task_plan_info = {'time_stamp':starttime ,'tasks':tasks,'env_tasks':env_tasks}
        return task_plan_info

if __name__ == "__main__":
    # # 配置日志
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    )
    logger = logging.getLogger("SatelliteControl")

    # 初始化 CommParser
    LLM = create_LLM(logger)

    # user_input = "立即以点目标方式观测杭州奥体中心一次"
    user_input = "观测北京周边30km"

    # 解析任务
    task = LLM.parse_command(user_input)

    # 打印解析后的任务信息
    print("解析后的任务信息：")
    # print(task)
    with open("/home/yuyuan/Project/knowledge_graph/Tre_starlink/output/config.json", "w", encoding="utf-8") as f:
        json.dump(task.to_dict(), f, ensure_ascii=False, indent=4)
