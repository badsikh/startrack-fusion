import tkinter as tk
from tkinter import ttk
import threading
from utils.skyfield_pkg import time_step,TT2ISOT,convert_to_skyfield_time
import numpy as np
from utils.load_base_config import *
if config_base['simple_mode']:   # 在轨模式等可以不导入
    from LLM.Instruction_Parsing import create_LLM
import time
class PlayerPlugin:
    def __init__(self, master,simulation,satelliteLinks_planning,starttime):
        self.master = master
        master.title("三体规划器")

        # 初始化播放状态和速度
        self.is_playing = True
        self.simulation = simulation
        self.satelliteLinks_planning = satelliteLinks_planning
        self.starttime = starttime
        self.simulation_acc = self.simulation.simulation_acc
        self.lock = threading.Lock()
        # self.LLM = create_LLM()
        # 设置样式
        style = ttk.Style()
        style.configure("TButton", padding=6, relief="flat", background="#e0e0e0")
        style.configure("TLabel", padding=4, font=("Arial", 12))
        style.configure("Horizontal.TScale", thickness=20)

        # 文本交互区域------------------------------------------------------------------------
        self.text_input_area = tk.Frame(master)
        self.text_input_area.pack(pady=10, fill=tk.X)

        # 文本输入框
        self.text_input = ttk.Entry(self.text_input_area, width=50, font=("SimHei", 12))
        self.text_input.pack(side=tk.LEFT, padx=(10, 5))

        # 提交按钮
        self.submit_button = ttk.Button(self.text_input_area, text="Submit", command=self.submit_text)
        self.submit_button.pack(side=tk.RIGHT, padx=(5, 10))

        # # 创建控件------------------------------------------------------------
        # self.play_pause_button = ttk.Button(master, text="Pause", command=self.toggle_play_pause)
        # self.play_pause_button.pack(pady=5)

        # 加速控制条－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－
        # 创建一个 Frame 来容纳 Scale 和 Label
        self.progress_frame = tk.Frame(master)
        self.progress_frame.pack(pady=5)

        # 使用 StringVar 动态更新 Label
        self.speed_var = tk.StringVar()
        self.speed_var.set(f"Speed: {self.simulation.simulation_acc:.1f}x")

        # 绑定 StringVar 到 Label
        self.speed_label = ttk.Label(self.progress_frame, textvariable=self.speed_var, width=30, style="TLabel")
        self.speed_label.pack(side=tk.RIGHT, padx=(2, 20))

        # 进度条
        self.progress_speed = ttk.Scale(self.progress_frame, from_=100, to=2000.0, orient="horizontal", length=300, command=self.update_speed)
        self.progress_speed.set(self.simulation.simulation_acc)
        self.progress_speed.pack(side=tk.LEFT, padx=(10, 10))

        # 进度控制条－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－－
        # 创建一个 Frame 来容纳 Scale 和 Label
        self.progress_frame1 = tk.Frame(master)
        self.progress_frame1.pack(pady=5)

        # 使用 StringVar 动态更新 Label
        self.position_var = tk.StringVar()
        time = TT2ISOT(self.simulation.current_time)
        self.position_var.set(f"Time: {time}")

        # 绑定 StringVar 到 Label
        self.position_label = ttk.Label(self.progress_frame1, textvariable=self.position_var, width=30, style="TLabel")
        self.position_label.pack(side=tk.RIGHT, padx=(2, 20))

        # 进度条
        self.progress_position = ttk.Scale(self.progress_frame1, from_=0.0, to=1.0, orient="horizontal", length=300, command=self.update_playback_position)
        # self.progress_position.bind("<ButtonRelease-1>", self.update_playback_position)
        self.progress_position.set(0)
        self.progress_position.pack(side=tk.LEFT, padx=(10, 10))

        #　开启线程
        auto_update_position_thread = threading.Thread(target=self.auto_update_position, daemon=True)
        auto_update_position_thread.start()


    def submit_text(self):
        """处理文本提交"""
        user_input = self.text_input.get()
        print(f"User input: {user_input}")
        tasks = self.LLM.parse_command(user_input).to_dict()

        env_tasks={}
        for task_id in tasks:
            task = tasks[task_id]
            if 'Cloud_cover' in task.keys():
                Cloud_cover = np.array(task['Cloud_cover'])
                env_tasks[task_id]={}
                env_tasks[task_id]['time_stamp']=Cloud_cover[:,0]
                env_tasks[task_id]['cloud_cover']=Cloud_cover[:,1].astype(np.float32)

        task_plan_info = {'time_stamp':self.starttime ,'Planning_duration': 24,'tasks':tasks,'env_tasks':env_tasks}
        self.satelliteLinks_planning.run_plan(task_plan_info)
        print(f"完成规划")
        # 这里可以添加更多处理逻辑
        self.text_input.delete(0, tk.END)  # 清空输入框
    
    def update_speed(self, value):
        self.simulation.simulation_acc = float(value)
        self.speed_var.set(f"Speed: {self.simulation.simulation_acc:.1f}x")  # 自动更新 Label

    # position　set 触发
    def update_playback_position(self, value):
        # 更新播放位置逻辑
        with self.lock:
            if not hasattr(self, "_internal_update"):
                # value = self.progress_position.get()
                step = self.simulation.Planning_duration*float(value)
                self.simulation.current_time = time_step(self.simulation.start_time,step,'hours')
                time = TT2ISOT(self.simulation.current_time)
                self.position_var.set(f"Time : {time} ")  # 自动更新 Label
            
    def auto_update_position(self):
        while 1:
            time.sleep(0.1)
            with self.lock:
                position = (self.simulation.current_time-self.simulation.start_time)*24/self.simulation.Planning_duration
            time_str = TT2ISOT(self.simulation.current_time)
            self._internal_update = True
            self.progress_position.set(position)
            del self._internal_update
            self.position_var.set(f"Time : {time_str} ")  # 自动更新 Label

    # def toggle_play_pause(self):
    #     if self.is_playing:
    #         self.play_pause_button.config(text="Play")
    #         self.simulation_acc = self.simulation.simulation_acc
    #         self.simulation.simulation_acc = 0
    #         self.is_playing = False
    #     else:
    #         self.play_pause_button.config(text="Pause")
    #         self.simulation.simulation_acc = self.simulation_acc
    #         self.is_playing = True

def simulation_control(simulation,satelliteLinks_planning,starttime):
    root = tk.Tk()
    app = PlayerPlugin(root,simulation,satelliteLinks_planning,starttime)
    root.mainloop()

if __name__ == "__main__":
    from LLM.Instruction_Parsing import *
    class Simulation():
        def __init__(self, ):
            self.simulation_acc = 1.0
            time_str = '2025-03-08 06:30:14.131'
            start_time = convert_to_skyfield_time(time_str)
            self.current_time = start_time
            self.Planning_duration = 72
            self.start_time = start_time
    
    class SatelliteLinks_planning():
        def __init__(self, ):
            pass
        def run_plan(self,info):
            pass

    satelliteLinks_simulation = Simulation()
    satelliteLinks_planning = SatelliteLinks_planning()

    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    )
    logger = logging.getLogger("SatelliteControl")

    # 初始化 CommParser
    LLM = create_LLM(logger)

    starttime = convert_to_skyfield_time('2025-03-08 06:30:14.131')
    simulation_control_thread = threading.Thread(target=simulation_control, args=(satelliteLinks_simulation,satelliteLinks_planning,LLM,starttime),daemon=True)
    simulation_control_thread.start()

    def s():
        while 1:
            # print(satelliteLinks_simulation.current_time)
            time.sleep(1)
    simulation_thread = threading.Thread(target=s, daemon=True)
    simulation_thread.start()

    time.sleep(100)
