from digital_twin_satellite_gym.gymEnv import OrbitPropagationService
import pandas as pd
from skyfield_pkg import Satellite_trajectory,convert_to_skyfield_time
import json
class Hpop_trajectory(Satellite_trajectory):
    def generate_time_period_position_velocity(self, start_time, duration, delta, duration_unit='hours', delta_unit='seconds'):
        task = json.load('digital-satellite-digital-twin-satellite-gym/task.json')
        
        service = OrbitPropagationService(
        jar_rel_path="digital-satellite-digital-twin-satellite-gym/jar/TopoGraph-1.0-SNAPSHOT-jar-with-dependencies.jar",
        satellites_path="log/constellation_20250804_var.json",
        task_path="log/task_20250804_resp.json",
        output_path="digital-satellite-digital-twin-satellite-gym/output.json",
        orekit_path="digital-satellite-digital-twin-satellite-gym/orekit-data"
        )
        service.run()
        df = pd.read_json('digital-satellite-digital-twin-satellite-gym/output.json')

if __name__ == "__main__":
    hpop =   Hpop_trajectory()
    time_str = '2025-03-08 06:30:14.131'
    start_time = convert_to_skyfield_time(time_str)
    hpop.generate_time_period_position_velocity(start_time, duration=24, delta=1)