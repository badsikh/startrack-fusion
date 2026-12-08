import logging
import threading
from utils.util import *
from utils.skyfield_pkg import *
from utils.message_util import *

# 通信层（仿真层与仿真器）
class Satellite_interaction(threading.Thread):
    def __init__(self, config, satellite, workspace,lock_photo, host='127.0.0.1', base_port=5000):
        super().__init__()
        self.satellite = satellite
        self.daemon = True
        self.host = host

        #定义端口映射
        self.port = satellite_id2port(satellite.id)

        self.server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # 确保端口可重新使用
        self.stop_event = threading.Event()
        self.lock_photo = lock_photo

        # 配置代理日志记录器
        if satellite.id == 'SatelliteLinks_simulation':
            log_file = workspace+f"/logs/satellite_simulation.log"
        elif satellite.id == 'SatelliteLinks_planning':
            log_file = workspace+f"/logs/satellite_planning.log"
        else:
            log_file = workspace+f"/logs/satellite_{satellite.id}.log"

        handler = logging.FileHandler(log_file)
        handler.setLevel(logging.INFO)
        formatter = logging.Formatter('[%(custom_time)s] [%(levelname)s] %(message)s', datefmt='%Y-%m-%d %H:%M:%S')
        handler.setFormatter(formatter)
        self.logger = logging.getLogger(f"Agent_{satellite.id}")
        self.logger.setLevel(logging.INFO)
        self.logger.addHandler(handler)
        

    def run(self):
        try:
            self.server_socket.bind((self.host, self.port))
            self.server_socket.listen(1)
            self.logger.info(f"Satellite {self.satellite.id} agent listening on port {self.port}",extra={'custom_time': TT2ISOT(self.satellite.current_time)} )

            while not self.stop_event.is_set():
                self.server_socket.settimeout(1)
                try:
                    client_socket, addr = self.server_socket.accept()
                    self.logger.info(f"Satellite {self.satellite.id} agent accept cmd", extra={'custom_time': TT2ISOT(self.satellite.current_time)})
                    # 解码消息
                    message = message_recive(client_socket)
                    if message:
                        try:
                            # Handle commands with or without parameters
                            parts = message.strip().split(' ', 1)
                            command = parts[0]
                            parameters = parts[1] if len(parts) > 1 else None
                            self.logger.info(f"Satellite {self.satellite.id} excute {command}", extra={'custom_time': TT2ISOT(self.satellite.current_time)})
                            # self.lock.acquire()
                            # 接收指令---------------------------------------------------------------------
                            if command == "SET_ATTITUDE":
                                try:
                                    # Extract the angle from the command string
                                    angle = float(parameters.strip())
                                    self.satellite.set_satellite_attitude(angle)
                                    response = f"Set satellite {self.satellite.id} target attitude to {angle}°"
                                except ValueError:
                                    response = "Error: Invalid angle format. Use: SET_ATTITUDE <angle>"
                                except Exception as e:
                                    response = f"Error: {str(e)}"
                            elif command == "SET_Solar_Array_Angle":
                                angle = float(parameters.strip())
                                self.satellite.set_solar_array_angle(angle)
                                response = f"Set satellite {self.satellite.id} solar array angle to {angle}°"
                            elif command == "GET_STATE":
                                self.logger.info(f"Satellite {self.satellite.id} agent GET_STATE", extra={'custom_time': TT2ISOT(self.satellite.current_time)})
                                state = self.satellite.get_state()
                                state = dict2json(state)
                                response = json.dumps(state)
                            elif command == "GET_IMAGE":
                                try:
                                    task_id = int(parameters.strip())
                                    self.satellite.get_image(task_id)
                                    response = f"satellite {self.satellite.id} get image°"
                                except Exception as e:
                                    response = f"Error processing GET_IMAGE: {str(e)}"
                            elif command == "GET_ALL_STATES":
                                state = self.satellite.get_all_state()
                                state = dict2json(state)
                                response = json.dumps(state)
                            elif command == "TASK_UPDATE":
                                task_data = json.loads(parameters)
                                self.satellite.task_update(task_data)
                                response = f"Updated tasks for satellite {self.satellite.id}"
                            elif command == "TASK_PLAN":
                                task_data = json.loads(parameters)
                                self.satellite.run_plan(task_data)
                                response = f"TASK PLAN for satellite {self.satellite.id}"
                            else:
                                response = "Unknown command"
                            #发送消息
                            message_send(client_socket,response) #消息回传
                        except ValueError:
                            client_socket.sendall(b"Invalid command format. Use: SET_ATTITUDE <value>")
                        finally:
                            client_socket.close()
                            # self.lock.release()
                except socket.timeout:
                    continue
        except KeyboardInterrupt:
            self.logger.info(f"\nSatellite {self.satellite.id} agent stopped", extra={'custom_time': TT2ISOT(self.satellite.current_time)})
        finally:
            self.server_socket.close()