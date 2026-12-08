import yaml
import os

# 获取当前文件所在目录
current_dir = os.path.dirname(os.path.abspath(__file__))
# 向上到scripts目录
package_dir = os.path.dirname(current_dir)
# 配置文件路径
config_path = os.path.join(package_dir, 'config', 'satellite_config_base.yaml')

with open(config_path, 'r', encoding='utf-8') as file:
    config_base = yaml.full_load(file)
