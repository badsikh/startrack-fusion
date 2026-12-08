from skyfield.framelib import itrs
from skyfield.api import load, EarthSatellite, wgs84, utc
import numpy as np
from datetime import datetime, timedelta,timezone
from skyfield.api import load
from skyfield.positionlib import Geocentric, ICRF
import os
# from skyfield.data import iers
# from skyfield.timelib import Timescale
# from skyfield.curvelib import Splines

def SKUNIX2datetime(unix):
    ts = load.timescale()  
    tt = ts.tt_jd(unix)
    utc_time = tt.utc
    year, month, day, hour, minute, second = utc_time[:6]

    # 将 UTC 时间转为 datetime 对象
    utc_datetime = datetime(
        int(year), int(month), int(day),
        int(hour), int(minute), int(second),
        tzinfo=utc
    )
    return utc_datetime

def SKUNIX2UTCUNIX(unix):
    # 将 UTC 时间转为 datetime 对象
    utc_datetime = SKUNIX2datetime(unix)

    # 转换为 Unix 时间戳（秒）
    unix_timestamp = utc_datetime.timestamp()
    return unix_timestamp

def UTCUNIX2SKUNIX_batch(unix_timestamp):
    ts = load.timescale()
    dt = unix_timestamp.astype(np.float64).astype('datetime64[s]')
    dt_utc = [ts.item().replace(tzinfo=timezone.utc) for ts in dt]
    t_utc = ts.from_datetimes(dt_utc)
    return t_utc.tt

# 该unix(单位：s) 基于地球时ＴＴ，非utc Unix，单位：儒略日jd，无闰秒
def UNIX2ISOT(unix):  
    ts = load.timescale()  #计算机系统时转Skyfield 时间
    tt = ts.tt_jd(unix)
    return TT2ISOT(tt)

def UNIX2UTC8(unix):
    ts = load.timescale()  #计算机系统时转Skyfield 时间
    tt = ts.tt_jd(unix)
    tt_beijing = tt + timedelta(hours=8)
    return TT2ISOT(tt_beijing)
def ISOT2UNIX(isot):
    t = convert_to_skyfield_time(isot)
    unix = TT2UNIX(t)
    return unix

def TT2ISOT(tt):
    return tt.utc_strftime("%Y-%m-%d %H:%M:%S.%f")[:23]

#skyfield_time 转　时间戳
def TT2UNIX(t):   
    if isinstance(t, np.ndarray):
        v_parse = np.vectorize(TT2UNIX)
        unix = v_parse(t)
    else:
        unix = t.tt
    return unix

# def UNIX2TT(unix):
#     PASS

def convert_to_skyfield_time(time_obj):
    """将多种时间格式转换为Skyfield时间对象"""
    ts = load.timescale()  #计算机系统时转Skyfield 时间
    if isinstance(time_obj, str):
        try:
            dt = datetime.strptime(time_obj, '%Y-%m-%d %H:%M:%S.%f')
        except ValueError:
            dt = datetime.strptime(time_obj, '%Y-%m-%d %H:%M:%S')
        return ts.utc(dt.replace(tzinfo=utc))
    
    elif isinstance(time_obj, datetime):
        if time_obj.tzinfo is None:
            time_obj = time_obj.replace(tzinfo=utc)  #datetime2UTC
        return ts.utc(time_obj)
    
    elif hasattr(time_obj, 'tt'):
        return time_obj
    
    elif isinstance(time_obj, np.ndarray):
        v_parse = np.vectorize(convert_to_skyfield_time, otypes=[object])  # otypes 指定输出类型为 object（datetime 对象）
        dt = v_parse(time_obj)
        return dt
    
    else:
        raise ValueError(f"不支持的时间格式: {type(time_obj)}")



def time_step(start_time,delta,delta_unit='seconds'):
    ts = load.timescale()
    unit_to_seconds = {
        'seconds': 1,
        'minutes': 60,
        'hours': 3600,
        'days': 86400,
        'weeks': 604800
    }
    delta_seconds = delta * unit_to_seconds[delta_unit]

    end_tt = start_time.tt + delta_seconds/ (24 * 60 * 60)
    end_time = ts.tt_jd(end_tt)
    return end_time

# 与astropy偏差大,支持batch输入
def LLA2ECEF(positions_LLA):
    """
    将LLA坐标（纬度、经度、高度）转换为ECEF坐标
    
    参数:
        latitude: 纬度 (度)
        longitude: 经度 (度)
        altitude: 高度 (米，相对于WGS84椭球体)
        time: 可选，Skyfield时间对象（默认为J2000）
    
    返回:
        ECEF坐标 [X, Y, Z] (千米)
    """
    latitude, longitude,altitude = positions_LLA[:,0],positions_LLA[:,1],positions_LLA[:,2]
    # 创建WGS84位置
    position = wgs84.latlon(latitude, longitude, elevation_m=altitude).itrs_xyz.km.T    #itrs 坐标系
    return position

# 多个satellite 的LLA转ECEF
def LLA2ECEF_batch(positions_LLA):
    LLA_array = np.array(list(positions_LLA.values()))[:,:,1:4]
    vectorized_convert = np.vectorize(
        LLA2ECEF, 
        signature='(n,3)->(n,3)'  # 输入为3个标量，输出为3元素数组
    )
    ECEF_array = vectorized_convert(LLA_array)
    ECEF_dict = {key: value for key, value in zip(positions_LLA.keys(), ECEF_array)}
    return ECEF_dict

def date_array2skyfield_time(pd):
    ts = load.timescale()
    years = pd[:, 0].astype(int)
    months = pd[:, 1].astype(int)
    days = pd[:, 2].astype(int)
    hours = pd[:, 3].astype(int)
    minutes = pd[:, 4].astype(int)
    seconds = pd[:, 5].astype(int)
    tt = ts.utc(years, months, days,hours, minutes, seconds).tt
    return tt    

def j20002ECEF_subpoint(tt,position_j2000_m,velocity_j2000_m_s):
    ts = load.timescale()

    time_obj = ts.tt_jd(tt)
    km_per_au = 149597870.7  # 1 AU = 149,597,870.7 km
    m_per_au = km_per_au * 1000  # 1 AU = 149,597,870,700 m
    
    # 将米转换为AU（Skyfield使用AU为单位）
    position_au = position_j2000_m / m_per_au
    velocity_au_per_day = velocity_j2000_m_s * 86400 / m_per_au
    
    # 创建Geocentric对象（J2000坐标系）
    # from skyfield.positionlib import Geocentric
    gc_j2000 = Geocentric(position_au.T, velocity_au_per_day.T, time_obj) 
    
    # 方法1：使用Skyfield的frame_xyz_and_velocity进行转换（推荐）
    # 这会考虑岁差、章动、极移等所有效应
    pos_ecef, vel_ecef = gc_j2000.frame_xyz_and_velocity(itrs)
    
    # 转换为米和米/秒
    pos_ecef_km = pos_ecef.km.T  # km
    vel_ecef_km_s = vel_ecef.km_per_s.T  # km/秒
    trajectory_array = np.hstack([tt[:,np.newaxis],pos_ecef_km,vel_ecef_km_s])
    
    # 同时计算星下点
    subpoint = wgs84.subpoint(gc_j2000)
    lat = subpoint.latitude.degrees
    lon = subpoint.longitude.degrees
    alt = subpoint.elevation.km  # km
    subpoint_lla = np.vstack([tt,lat,lon,alt]).T
    
    return trajectory_array,subpoint_lla

#查看指定日期eop
def get_eop_for_date(ts, target_date):
    """
    获取指定日期的 EOP 相关值
    
    Args:
        ts: Timescale 对象
        target_date: 目标日期 (如 '2024-01-01')
    """
    # 转换目标日期为 Skyfield 时间
    t = ts.utc(2024, 1, 1)  # 示例：2024-01-01
    
    # 获取 ΔT (TT - UT1)
    delta_t = t.delta_t
    print(f"日期: {t.utc_strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"ΔT (TT - UT1): {delta_t:.6f} 秒")
    
    # 获取 UT1 - UTC
    if hasattr(ts, 'delta_t_recent'):
        # 需要根据 t 插值计算具体的 DUT1
        daily_tt, daily_delta_t = ts.delta_t_recent
        # 这里需要插值逻辑，简化起见直接打印范围
        print(f"DUT1 数据范围: {daily_delta_t.min():.6f} - {daily_delta_t.max():.6f} 秒")
    
    # 检查是否为闰秒日
    if hasattr(ts, 'leap_dates'):
        leap_seconds = ts.leap_dates
        # 将儒略日转换为日期
        for leap_mjd in leap_seconds:
            leap_t = ts.tt_jd(leap_mjd)
            if abs(leap_mjd - t.tt) < 1:  # 近似判断
                print(f"警告: 目标日期接近闰秒日 {leap_t.utc_strftime()}")

class Celestial_trajectory():
    def __init__(self, WORKSPACE): 
        self.planets = load(os.path.join(WORKSPACE,'dataset/de421.bsp'))  #nasa 发布星历表，覆盖1900 至 2050　年
        self.sun = self.planets['sun']
        self.earth = self.planets['earth']
        self.ts = load.timescale()

    def get_sun_position(self,t):
        # 计算太阳相对于地球的位置（ICRF/J2000坐标系）
        sun_position = self.sun.at(t)
        earth_position = self.earth.at(t)
        sun_relative_to_earth = sun_position - earth_position
        
        # 转换到ECEF坐标系
        pos_ecef, _ = sun_relative_to_earth.frame_xyz_and_velocity(itrs)
        
        return pos_ecef.km
    
    def calculate_sun_angles(self, tt_jd, latitude, longitude):
        """
        根据TT时间和经纬度计算当地太阳角度
        
        参数:
            tt_jd: TT儒略日
            latitude: 纬度 (度)
            longitude: 经度 (度)
        
        返回:
            azimuth: 太阳方位角 (度，从正北顺时针计算)
            elevation: 太阳高度角 (度，地平线以上为正)
        """
        # 将TT儒略日转换为Skyfield时间对象
        t = self.ts.tt_jd(tt_jd)
        
        # 创建观测点
        observer = wgs84.latlon(latitude, longitude)
        
        # 计算太阳相对于观测点的位置
        astrometric = (self.earth + observer).at(t).observe(self.sun)
        apparent = astrometric.apparent()  # 考虑光行差和引力偏折

        # 计算高度角（alt）和方位角（az）
        alt, az, _ = apparent.altaz()  # 返回AltAzFrame对象
        
        #太阳高度角
        return alt.degrees

class Satellite_trajectory():
    def __init__(self,name, tle_line1, tle_line2):
        # self.ts = load.timescale(builtin=False) #该步骤更新了eop
        self.ts = load.timescale() 
        self.satellite = EarthSatellite(tle_line1, tle_line2, name, ts=self.ts)
        
    def get_ECEF_position(self, time):
        """获取卫星在指定时间的ECEF位置和速度"""
        self.pos_gcrs = self.satellite.at(time) #ECI,GCRS:地心天球参考系，与 ICRF 对准，但包含极移、岁差、章动等改正
        # pos_icrf = ICRF(self.pos_gcrs.position.au, self.pos_gcrs.velocity.au_per_d, time, self.pos_gcrs.center) #ECI,j2000 坐标：平赤道坐标系，固定在 J2000.0 历元
        pos_itrs, velocity_itrs = self.pos_gcrs.frame_xyz_and_velocity(itrs)    # ECEF坐标系,与astropy偏差大
        # velocity_eci = self.pos_gcrs.velocity.km_per_s
        return pos_itrs.km, velocity_itrs.km_per_s      
    
    def get_subpoint(self,):
        subpoint_ll = wgs84.subpoint(self.pos_gcrs)
        lat = subpoint_ll.latitude.degrees# 纬度（度）
        lon = subpoint_ll.longitude.degrees  # 经度（度）
        # alt = subpoint_ll.elevation.km 
        lla = np.vstack((lat,lon)).T
        return lla
    
    def generate_time_points(self, start_time, duration, delta, duration_unit='hours', delta_unit='seconds'):
        """
        生成均匀分布的时间点数组
        
        参数:
            start_time: 起始时间 (str, datetime或Skyfield时间对象)
            duration: 持续时间数值
            duration_unit: 持续时间单位 ('seconds', 'minutes', 'hours', 'days', 'weeks')
            delta: 时间增量数值
            delta_unit: 时间增量单位 ('seconds', 'minutes', 'hours', 'days', 'weeks')
        
        返回:
            numpy数组: 包含生成的时间点
        """        
        # 定义时间单位到秒的转换因子
        unit_to_seconds = {
            'seconds': 1,
            'minutes': 60,
            'hours': 3600,
            'days': 86400,
            'weeks': 604800
        }
        
        # 验证单位有效性
        if duration_unit not in unit_to_seconds:
            raise ValueError(f"不支持的持续时间单位: {duration_unit}")
        if delta_unit not in unit_to_seconds:
            raise ValueError(f"不支持的时间增量单位: {delta_unit}")
        
        # 计算持续时间和时间增量（以秒为单位）
        duration_seconds = duration * unit_to_seconds[duration_unit]
        delta_seconds = delta * unit_to_seconds[delta_unit]
        
        # 计算结束时间（转换为TT儒略日）
        end_time = start_time.tt + duration_seconds / (24 * 60 * 60)  # 秒转天
        
        # 计算时间点数量
        num_points = int(duration_seconds / delta_seconds) + 1
        
        # 生成均匀分布的TT时间值
        tt_values = np.linspace(start_time.tt, end_time, num_points)
        
        # 创建Skyfield时间数组
        skyfield_times = self.ts.tt_jd(tt_values)
        
        # 否则返回Skyfield时间数组
        return skyfield_times

    def generate_time_period_position_velocity(self, start_time, duration, delta, duration_unit='hours', delta_unit='seconds'):
        """
        生成卫星在一段时间内的位置和速度
        
        参数:
            start_time: 起始时间 (str, datetime或Skyfield时间对象)
            duration: 持续时间数值
            delta: 时间增量数值
            duration_unit: 持续时间单位 ('seconds', 'minutes', 'hours', 'days', 'weeks')
            delta_unit: 时间增量单位 ('seconds', 'minutes', 'hours', 'days', 'weeks')
        
        返回:
            times: 时间点列表
            positions: 位置列表 [x, y, z] (km)
            velocities: 速度列表 [vx, vy, vz] (km/s)
        """
        # 生成时间点
        times = self.generate_time_points(start_time, duration, delta, duration_unit, delta_unit)
                
        # 向量化计算所有位置和速度
        positions_batch, velocities_batch = self.get_ECEF_position(times)  
        subpoint_batch = self.get_subpoint()
        self.satellite_PVs = np.hstack((times.tt[:,np.newaxis], positions_batch.T, velocities_batch.T))    
        # satellite_subpoints = np.hstack((times.tt[:,np.newaxis], subpoint_batch.T)) 
        return self.satellite_PVs,subpoint_batch #,satellite_subpoints
    


if __name__ == "__main__":
    satellite = Satellite_trajectory(
        name="卫星名称",
        tle_line1="1 25544U 98067A   25088.28144703  .00000972  00000-0  28033-4 0  9996",
        tle_line2="2 25544  51.6408 161.4384 0003571  64.2156 295.9401 15.49180105481214"
    )

    # # 使用datetime对象作为起始时间
    time_str = '2025-03-08 06:30:14.131'
    start_time = convert_to_skyfield_time(time_str)
    unix = ISOT2UNIX(time_str)


    start_time = datetime.strptime(time_str, '%Y-%m-%d %H:%M:%S.%f').replace(tzinfo = utc)
    start_time = convert_to_skyfield_time(start_time)
    start_time = time_step(start_time,1)
    print(UNIX2ISOT(start_time.tt))          
    satellite.get_ECEF_position(start_time)

    # 生成未来24小时内每15分钟一个点的时间数组
    time_array = satellite.generate_time_points(
        start_time=start_time,
        duration=24,
        delta=1,
        duration_unit='hours',
        delta_unit='seconds',)
    
    # print(f"生成的时间数组类型: {type(time_array)}")
    # print(f"数组长度: {len(time_array)}")
    # print(f"第一个时间点: {time_array[0]}")
    # print(f"最后一个时间点: {time_array[-1]}")

    satellite.generate_time_period_position_velocity(
        start_time=start_time,
        duration=24,
        delta=1,
        duration_unit='hours',
        delta_unit='seconds',)
    
    # satellite.get_ECEF_position_from_batch(time)

    # celestial_trajectory=Celestial_trajectory()
    # sun_position = celestial_trajectory.get_sun_position(start_time)
    # print(sun_position)
    # sun_angle = celestial_trajectory.calculate_sun_angles(start_time.tt,10,10)
    # print(sun_angle)

    # position1 = LLAtoECEF(39.711184, 116.488022,0.007)
    # print(position1)
    # position2 = LLAtoECEF(39.510277, 116.410860,0.007)
    # print(position2)
    # print(np.linalg.norm(position2-position1))


    # position = [-2816.083584095275, 4626.242907898572, 4252.3578155623145]
    # ECEF2LLA(position)


    # ts = load.timescale()
    # start_time = ts.utc(2025, 3, 8, 6, 30, 14.131)
    # position_j2000_m = np.array([4100607.48, 3079841.62, 4567594.63])
    # velocity_j2000_m_s = np.array([-3194.84, -4063.34,  5601.02])
    # j20002ECEF_subpoint(start_time, position_j2000_m, velocity_j2000_m_s)