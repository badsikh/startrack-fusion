# import math
# import requests

# def lng_lat_to_tile(longitude, latitude, zoom):
#     n = 2.0 ** zoom
#     x = (longitude + 180.0) / 360.0 * n
#     sin_lat = math.sin(latitude * math.pi / 180.0)
#     y = (0.5 - math.log((1.0 + sin_lat) / (1.0 - sin_lat)) / (4.0 * math.pi)) * n
#     tile_x = int(x % n)
#     tile_y = int(y % n)
#     return (tile_x, tile_y)

# # 获取瓦片并保存
# lon, lat, z = 116.3974, 39.9093, 10
# tile_x, tile_y = lng_lat_to_tile(lon, lat, z)




import math
import requests
from PIL import Image

def lng_lat_to_tile(longitude, latitude, zoom):
    n = 2.0 ** zoom
    x = (longitude + 180.0) / 360.0 * n
    sin_lat = math.sin(latitude * math.pi / 180.0)
    y = (0.5 - math.log((1.0 + sin_lat) / (1.0 - sin_lat)) / (4.0 * math.pi)) * n
    tile_x = int(x % n)
    tile_y = int(y % n)
    return (tile_x, tile_y)

# 参数设置
lon, lat, z = 116.3974, 39.9093, 6
tile_x, tile_y = lng_lat_to_tile(lon, lat, z)
server = 2

# 1. 构建URL
img_url = f"https://webst0{server}.is.autonavi.com/appmaptile?style=6&x={tile_x}&y={tile_y}&z={z}"
label_url = f"https://webst0{server}.is.autonavi.com/appmaptile?x={tile_x}&y={tile_y}&z={z}&lang=zh_cn&size=1&scale=1&style=8"
# url = f"https://webrd02.is.autonavi.com/appmaptile?lang=zh_cn&size=1&scale=1&style=8&x={tile_x}&y={tile_y}&z={z}"
response = requests.get(url)
with open(f"tile_{z}_{tile_x}_{tile_y}.png", "wb") as f:
    f.write(response.content)
    print(f"瓦片已保存: tile_{z}_{tile_x}_{tile_y}.png")

# 2. 下载瓦片
img_data = requests.get(img_url).content
label_data = requests.get(label_url).content
# response = requests.get(url)
# with open(f"tile_{z}_{tile_x}_{tile_y}.png", "wb") as f:
#     f.write(response.content)
#     print(f"瓦片已保存: tile_{z}_{tile_x}_{tile_y}.png")
base_path='utils/map_util/jpg'
# 3. 保存
with open(f"{base_path}/satellite_base_{z}_{tile_x}_{tile_y}.jpg", "wb") as f:
    f.write(img_data)
with open(f"{base_path}/satellite_labels_{z}_{tile_x}_{tile_y}.png", "wb") as f:
    f.write(label_data)
print(f"瓦片已保存: satellite_base_{z}_{tile_x}_{tile_y}.jpg 和 .png")

# 4. (可选) 使用PIL库将两个图层合并为一张带标签的卫星图
base_img = Image.open(f"{base_path}/satellite_base_{z}_{tile_x}_{tile_y}.jpg").convert('RGBA')
label_img = Image.open(f"{base_path}/satellite_labels_{z}_{tile_x}_{tile_y}.png").convert('RGBA')

# 将标注图层叠加到底图上
combined_img = Image.alpha_composite(base_img, label_img)
combined_img.save(f"{base_path}/satellite_combined_{z}_{tile_x}_{tile_y}.png")
print(f"合并后的卫星图已保存: satellite_combined_{z}_{tile_x}_{tile_y}.png")