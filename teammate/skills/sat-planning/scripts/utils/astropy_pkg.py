import astropy.units as u
from astropy.coordinates import EarthLocation, get_sun, AltAz,CartesianRepresentation,ITRS,GCRS
from astropy.time import Time

def LLA2ECEF(longitude,latitude,height):
    # 创建 EarthLocation 对象
    location = EarthLocation.from_geodetic(lon=longitude, lat=latitude, height=height)

    # 获取 ECEF 坐标
    l = location.to_geocentric()
    return [l[0].value,l[1].value,l[2].value]

def LLA2ECEF_batch(positions_LLA):
    # 创建 EarthLocation 对象
    positions_ECEF=[]
    for position in positions_LLA:
        location = EarthLocation.from_geodetic(lon=position[0], lat=position[1], height=position[2])
        # 获取 ECEF 坐标
        l = location.to_geocentric()
        location_ECEF = [l[0].value,l[1].value,l[2].value]
        positions_ECEF.append(location_ECEF)
    positions_ECEF = np.array(positions_ECEF).astype('float32')/1000     #单位km
    return positions_ECEF

def calculate_solar_angles(timestamp,points):
    """
    计算多个观测点的太阳高度角和方位角
    
    参数:
    points (numpy.ndarray): 形状为 (n,4) 的数组，每行格式为 [纬度, 经度, 海拔(m), 时间字符串]
    
    返回:
    tuple: (高度角数组, 方位角数组)，单位为度
    """
    # 分解输入数组
    lons = points[0] * u.deg
    lats = points[1] * u.deg
    heights = points[2]/1000 * u.km
    times = Time(timestamp, format='unix')  # 支持批量时间解析
    
    # 创建观测位置集合
    locations = EarthLocation.from_geodetic(lat=lats, lon=lons, height=heights)     #需要Latitude angle(s) must be within -90 deg <= angle <= 90 deg


    # 向量化计算太阳位置
    sun_positions = get_sun(times)
    
    # 转换到每个位置的地平坐标系
    altaz = sun_positions.transform_to(AltAz(obstime=times, location=locations))
    
    # 提取结果
    elevations = altaz.alt.degree    #高度角
    azimuths = altaz.az.degree    #方位角
    
    return elevations

# def convert_eci_to_ecef(eci_points):
#     # 地球自转角（格林尼治恒星时）
#     time = Time(eci_points[:,0], format='unix', scale='utc')
#     gmst = time.sidereal_time('mean', 'greenwich').radian

#     # 将卫星的 ECI 坐标转换为地固坐标系 (ECEF)
#     x = eci_points[:,1]
#     y = eci_points[:,2]
#     z = eci_points[:,3]
#     x_ECEF = x * np.cos(gmst) - y * np.sin(gmst)
#     y_ECEF = x * np.sin(gmst) + y * np.cos(gmst)
#     z_ECEF = z
    
#     # 提取转换后的 ECEF 坐标
#     ecef_points = np.column_stack([
#         eci_points[:,0],
#         x_ECEF,
#         y_ECEF,
#         z_ECEF
#     ])
#     return ecef_points

# 额外考虑极移、岁差和章动
def convert_eci_to_ecef(eci_points):
    eci_points = np.array(eci_points)
    time = Time(eci_points[:,0], format='unix')

    cart_rep = CartesianRepresentation(
        x=eci_points[:, 1],
        y=eci_points[:, 2],
        z=eci_points[:, 3]
    )

    # 创建 ECI 坐标对象，这里使用 GCRS（近似 ECI）
    eci_coords = GCRS(cart_rep, obstime=time)

    # 进行坐标转换到 ECEF（用 ITRS 表示 ECEF）
    ecef_coords = eci_coords.transform_to(ITRS(obstime=time))

    # 提取转换后的 ECEF 坐标
    ecef_points = np.column_stack([
        eci_points[:,0],
        ecef_coords.cartesian.x.value,
        ecef_coords.cartesian.y.value,
        ecef_coords.cartesian.z.value
    ])

    return ecef_points

# def convertRV2ecef(satellite_RVs):
#     positions = satellite_RVs[:,:4]
#     velocities = satellite_RVs[:,[0,4,5,6]]
#     RVS=[positions,velocities]

#     with Pool() as pool:
#         RVs_ECEF = pool.map(convert_eci_to_ecef, RVS)
    
#     positions_ECEF = RVs_ECEF[0][:,1:]   #(12*86401,3)
#     velocitys_ECEF = -RVs_ECEF[1][:,1:]  #(12*86401,3)
#     RVs = np.hstack((positions_ECEF,velocitys_ECEF))
#     return RVs

# 位置,速度 转 位姿
# 坐标系转ECEF
# 里面不能设置断点
def RV2ECEF(satellites_RVs):
    time0=time.time()
    id = satellites_RVs[0]
    RVs = np.array(satellites_RVs[1])
    current_times = RVs[:,0]
    positions = RVs[:,1:4]
    velocities = RVs[:,4:]

    # ECI转ECEF
    positions = np.hstack((current_times.reshape(-1, 1),positions))
    velocities = np.hstack((current_times.reshape(-1, 1),velocities))
    positions_ECEF = convert_eci_to_ecef(positions)[:,1:]
    velocitys_ECEF = -convert_eci_to_ecef(velocities)[:,1:]
    RVs = np.hstack((current_times[:,np.newaxis],positions_ECEF,velocitys_ECEF))
    print('RV2ECEF: ',time.time()-time0)
    return (id,RVs)