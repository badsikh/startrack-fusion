import numpy as np
from deap import algorithms, base, creator, tools
import multiprocessing
import json
import time
import yaml
import random
import copy
from sklearn.cluster import DBSCAN
import math
import logging
logger = logging.getLogger(__name__)
from utils.util import *
from utils.message_util import *
from utils.skyfield_pkg import UNIX2ISOT,UNIX2UTC8,convert_to_skyfield_time
from utils.tanslation import itrf_to_wgs84_batch
class GeneticAlgorithm:
    def __init__(self, config):
        # 定义遗传算法框架
        creator.create("FitnessMax", base.Fitness, weights=(1.0,))
        creator.create("Individual", list, fitness=creator.FitnessMax)

        # self.planning_duration = config['planning_duration']
        self.roll_velocity = config['satellite_roll']['roll_velocity'] #0.2  # 侧摆速度，单位：度/秒
        self.satellite_nums = len(config['connection_order'])
        self.Observing_satellites = config['Observing_satellites']
        self.plan_ground_link = config['plan_ground_link']
        self.input_type = config['input_type']
        self.photo_time_bias = config['photo_time_bias']
        self.roll_angle_bias = config['roll_angle_bias']
        self.output_type = config['output_type']
        self.roll_limit_mode = config['roll_limit_mode']
        self.onboard_processing = config['onboard_processing']
        # starttime = datetime.strptime(config['plan_time_start'], '%Y-%m-%d %H:%M:%S.%f').replace(tzinfo = timezone.utc) 
        # self.start_time = convert_to_skyfield_time(starttime).tt

    def point_gain(self,task_gene,task):
        if task['location_type']=='point' :
            image_qulity = task_gene['info'][11]*task['quality_priority']/5
            time_gain = (self.planning_duration/24-(task_gene['info'][0] - self.start_time))/(self.planning_duration/24)*task['time_priority']/5
            gain = image_qulity + time_gain
            task_gene['info'][-1]=gain
        elif task['location_type']=='region':
            for gene in task_gene:
                image_qulity = gene[0]['info'][11]*task['quality_priority']/5
                time_gain = (self.planning_duration/24-(gene[0]['info'][0] - self.start_time))/(self.planning_duration/24)*task['time_priority']/5
                gain = image_qulity + time_gain
                gene[0]['info'][-1]=gain

    
    def load_tasks_from_file(self,path):
        # 重新加载tasks_info和state_info
        with open(path, 'r') as f:
            data = json.load(f)
            tasks = data['tasks']
            tasks_info = data['tasks_info'] #satellite id,start time,end time,start position,end position,侧摆角,太阳角,云层厚度,成像质量
            state_info = data['state_info']
            planning_duration = data['planning_duration']
            start_time = data['time_stamp']
            if self.plan_ground_link:
                satellite_link_window = data['satellite_link_window']
                self.load_tasks(tasks,start_time,planning_duration, tasks_info, state_info,satellite_link_window)
            else:
                self.load_tasks(tasks,start_time,planning_duration, tasks_info, state_info)
        return self.tasks
    
    def load_tasks(self,tasks_input,start_time,planning_duration, tasks_info, state_info,satellite_link_window=None):
        # 初始化任务数据（示例）
        tasks = {}
        self.planning_duration = planning_duration
        self.start_time = start_time
        for task_id in tasks_info.keys():
            task = tasks_info[task_id]
            task_input = tasks_input[task_id]
            
            if type(task) == list:
                observation_strips = task
            else:
                observation_strips = task.tolist()
            
            task_id = str(task_id)
            tasks[task_id]= task_input.copy()
            tasks[task_id]['selected_satellite'] = {}
            # {
            #     'location': task_input['location'],
            #     'location_type': task_input['location_type'],
            #     'observation_mode': task_input['observation_mode'],      #连续观测还是单次
            #     'selected_satellite': {},   #任务的可执行卫星观测参数
            #     'task_priority': task_input['task_priority'],
            #     'time_priority': task_input['time_priority'],
            #     'quality_priority': task_input['quality_priority']
            # }
            tasks[task_id]['selected_satellite']['task_info'] = observation_strips
            strips_nums = len(observation_strips)
            if task_input['location_type']=='region':
                satellite_ids = []
                satellite_tasks = [] #任务对应的卫星id
                # selected_satellite_times = []
                for strip_id,observation_strip in enumerate(observation_strips):
                    # satellite_task=[]
                    for observation_id,satellite in enumerate(observation_strip):
                        satellite_tasks.append([strip_id,observation_id,satellite['info'][0]])

                satellite_tasks = np.array(satellite_tasks)
                dbscan = DBSCAN(eps=1, min_samples=1) #eps 邻域半径（欧式距离），min_samples　核心点最小点数
                labels = dbscan.fit_predict(satellite_tasks[:,2:3]*24) #轨迹点相差１小时，分割成不同观测任务
                satellite_tasks = np.hstack((satellite_tasks,labels[:,np.newaxis]))
                phase_nums = max(labels)+1
                task_info_phase = [[[] for i in range(strips_nums)] for i in range(phase_nums)]  
                strip_satellite = [[[] for i in range(strips_nums)] for i in range(phase_nums)]  #每圈，每个条带，该任务点的卫星
                strips_satellite = [[] for i in range(phase_nums)]                         #每圈，所有条带，该任务点的卫星
                for satellite_task in satellite_tasks:
                    strip_id = int(satellite_task[0])
                    observation_id = int(satellite_task[1])
                    phase_id = int(satellite_task[3])
                    task_info_phase[phase_id][strip_id].append(observation_strips[strip_id][observation_id])

                    satellite_id = observation_strips[strip_id][observation_id]['satellite_id']
                    if satellite_id not in strips_satellite[phase_id]:
                        strips_satellite[phase_id].append(satellite_id)
                    if satellite_id not in strip_satellite[phase_id][strip_id]:
                        strip_satellite[phase_id][strip_id].append(satellite_id)
                
                tasks[task_id]['selected_satellite']['task_info'] = task_info_phase
                tasks[task_id]['selected_satellite']['phase_nums']= phase_nums
                tasks[task_id]['selected_satellite']['strip_nums']= strips_nums
                tasks[task_id]['selected_satellite']['strips_satellite'] = strips_satellite
                tasks[task_id]['selected_satellite']['strip_satellite'] = strip_satellite   

        self.tasks = tasks
        self.init_state = state_info
        self.task_nums = len(tasks)

        #成像质量和时间叠加权重
        for task_id,task in self.tasks.items():
            task_infos=task['selected_satellite']['task_info']
            for task_info in task_infos:
                self.point_gain(task_info,task)

        if self.plan_ground_link:
            self.satellite_link_window = satellite_link_window

        # 搜索上下传时间
        # self.satellite_link_plan(self.tasks)

        # self.starttime = state_info[1]['current_time']
        # return tasks

    def satellite_link_plan(self,satellite_tasks):  #假设侧摆时间＝最大侧摆角估计侧摆开始时间，否则只能生成基因组后计算准确窗口时间，地面站跟踪哪颗卫星的规划
        for sat_id,satellite_task in satellite_tasks.items():
            if sat_id not in self.satellite_link_window:
                continue
            link_window = self.satellite_link_window[sat_id]
            link_window_time = np.array(link_window)[:,1:].astype(float)
            link_window_time[:] = link_window_time[:]+[30/86400,-30/86400] #预留30秒上传和下载时间

            if len(satellite_task) !=0:
                satellite_task_np = np.array(satellite_task)
                tasks_id = satellite_task_np[1:,0:1]
                rolls = satellite_task_np[:,[1,2,9]].astype(np.float64)   #删除位置列,剩时间+侧摆角,位置在规划算法无用，但是仿真显示要用
                photo_time_start= rolls[1:, 0:1]
                photo_time_ends = rolls[1:, 1:2]
                roll_angle_diff = rolls[1:, 2:3] - rolls[:-1, 2:3]
                roll_time = np.abs(roll_angle_diff) / self.roll_velocity
                roll_execute_times = photo_time_start- (roll_time + 30)/86400  # 30秒准备时间(侧摆稳定),float32会溢出

                for idx_task,value in enumerate(np.hstack((tasks_id,roll_execute_times,photo_time_ends))):
                    task_id,roll_execute_time,photo_time_end = value
                    roll_execute_time = float(roll_execute_time)
                    photo_time_end = float(photo_time_end)
                    index_link_up=[]
                    index_link_down=[]
                    # 搜索最近上传窗口
                    for idx_link, value in enumerate((roll_execute_time -  link_window_time[:,0])):
                        if value >0:
                            index_link_up.append(idx_link)
                    # 搜索最近下载窗口
                    if self.onboard_processing and self.tasks[task_id]['onboard_processing']['enable']:
                        delay = self.tasks[task_id]['onboard_processing']['delay']/60/24  #在轨计算需要20min
                    else:
                        delay = 0
                    for idx_link, value in enumerate((photo_time_end -  link_window_time[:,1]-delay)):
                        if value <0:
                            index_link_down.append(idx_link)
                    # 任务匹配窗口
                    if len(index_link_up)==0 or len(index_link_down)==0: #无匹配窗口,删除任务
                        return False
                        # del satellite_task[idx_task+1]
                    else:
                        satellite_task[idx_task+1]=satellite_task[idx_task+1]+link_window[min(index_link_up)]+link_window[max(index_link_down)]
                #
                satellite_task[0] = satellite_task[0]+[0,0,0,0,0,0]
                
        return satellite_tasks

    # 产生随机基因组
    # 基因编码规则：
    # 类型1任务：0-4表示选择的子任务
    # 类型2任务：5位二进制码表示子任务选择（如10101表示选择0,2,4号任务）
    def create_gene(self,task_id):
        task = self.tasks[task_id]
        task_gene={}
        if task['location_type'] == 'point':
            task_info = task['selected_satellite']['task_info']
            nums = len(task_info)
            if task['observation_mode'] == 'single':
                task_gene[task_id]=random.sample(task_info,1)
                return task_gene       #0=不看--------------------------------------------------------------------------------
            else:
                task_gene[task_id]=random.sample(task_info,random.randint(0, nums))
                return task_gene
        else:
            #单次区域观测
            task_info = task['selected_satellite']['task_info']
            strip_satellite = task['selected_satellite']['strip_satellite']
            strips_satellite = copy.deepcopy(task['selected_satellite']['strips_satellite'])
            for row in strips_satellite:
                random.shuffle(row)
            phase_nums = task['selected_satellite']['phase_nums']
            strips_nums = task['selected_satellite']['strip_nums']

            satellite_nums = 0
            for i in range(phase_nums):
                # observation_strip = observation_strips[i]
                # satellite_id = satellite_ids[i]
                satellite_nums = satellite_nums+len(strips_satellite[i])

            observation_strip_id = random.sample(range(strips_nums), min(satellite_nums,strips_nums))  #条带采样

            #每个条带对应的执行卫星,按顺序依次取条带
            gene=[0]*strips_nums  #0=不看

            for i in observation_strip_id:
                phases = random.sample(range(phase_nums),phase_nums)
                for phase in phases:
                    intersection = [x for x in strips_satellite[phase] if x in strip_satellite[phase][i]]  # 取交集
                    if intersection!=[]:
                        break
                if intersection!=[]:
                    satellite_id = random.sample(intersection,1)[0] #产生执行卫星
                    gene[i] = [task for task in task_info[phase][i] if task['satellite_id']== satellite_id][0]  
                    strips_satellite[phase].remove(satellite_id)
                    random.shuffle(strips_satellite[phase])
            task_gene[task_id]=gene          
            return task_gene

    #变异操作定义
    def mutation(self,ind):
        # 随机选择变异点
        mut_idx = np.random.randint(len(ind))
        task_id = list(self.tasks.keys())[mut_idx]
        ind[mut_idx] = self.create_gene(task_id)
        return ind,

    # 遗传操作定义
    def crossover(self,ind1, ind2):
        # 两点交叉
        size = min(len(ind1), len(ind2))
        cx1, cx2 = sorted(np.random.choice(range(size), 2, replace=True))
        
        for i in (cx1, cx2):
            if isinstance(ind1[i], list):  # 类型2任务需要特殊处理
                ind1[i], ind2[i] = ind2[i].copy(), ind1[i].copy()
            else:
                ind1[i], ind2[i] = ind2[i], ind1[i]
        return ind1, ind2
    
    #ind基因组转卫星任务                                             
    def get_satellite_task(self,individuals):
        # tasks_id = list(self.tasks.keys())

        # 初始化卫星任务
        satellite_tasks={} #[[] for i in range(self.satellite_nums)]
        for satellite_id in self.Observing_satellites:
            satellite_tasks[satellite_id]=[]
    
        for individual in individuals:
            task_id = list(individual.keys())[0]
            task_genes = list(individual.values())[0]
            task = self.tasks[task_id]
            for task_gene in task_genes:
                if task_gene:
                    satellite_tasks[task_gene['satellite_id']].append([task_id]+task_gene['info']+[self.tasks[task_id]['location_type']])

        for satellite_id,satellite_task in satellite_tasks.items():
            #卫星任务按时间排序
            # print(satellite_task.shape)
            if len(satellite_task) != 0:
                satellite_task = sorted(satellite_task, key=lambda x: x[1])
                #接入卫星初始状态
                keys = ['current_time','roll_angle']
                values = {k: self.init_state[satellite_id][k] for k in keys}
                # values['roll_angle'] = values['roll_angle']  #用角度描述
                init_state = dict2list(values.values())
                init_state = ['init state']+[init_state[0]]*2+[0,0,0,0,0,0]+[init_state[1]]+[0,0,0]+['None']
                satellite_task = [init_state]+satellite_task
                satellite_tasks[satellite_id] = satellite_task
            else:
                satellite_tasks[satellite_id] = satellite_task

        if self.plan_ground_link:
            satellite_tasks = self.satellite_link_plan(satellite_tasks)

        #key:satellite_id
        #value:task_id,timestamp,卫星位置,侧摆角
        return satellite_tasks

    def task_gain(self,individuals):
        # 考虑任务,时间,质量权重
        gains = 0
        for individual in individuals:
            task_id = list(individual.keys())[0]
            task_genes = list(individual.values())[0]
            task = self.tasks[task_id]
            if task['location_type']=='point' and task['observation_mode']=='single':
                for task_gene in task_genes:
                    if task_gene:
                        gain = task_gene['info'][11]
                        gains +=  gain/2*task['task_priority']
            elif task['location_type']=='point' and task['observation_mode']=='continuous':
                stripe_num = len(task_genes)
                for task_gene in task_genes:
                    if task_gene:
                        gain = task_gene['info'][11]
                        gains +=  gain/2*task['task_priority']/stripe_num*(1+math.log(stripe_num)/10)
            elif task['location_type']=='region' and task['observation_mode']=='single':
                stripe_num = len(task_genes)
                for task_gene in task_genes:
                    if task_gene:
                        gain = task_gene['info'][11]
                        gains +=  gain/2*task['task_priority']/stripe_num
        return gains
    
    # 适应度计算
    def calculate_fitness(self,individual,is_debug=False):
        satellite_tasks = self.get_satellite_task(individual)

        if not satellite_tasks:
            return -100,
        else:
            total = 0

        satellites_energy = []
        energy_scale = 0.1

        # 第一步：计算各任务自身增益:拍摄完成时间\质量
        total += self.task_gain(individual)

        # 第二步：计算能耗，可达，能耗限制
        for satellite_id, satellite_task in satellite_tasks.items():
            if len(satellite_task) !=0:
                #考虑负载均衡和拍摄能耗效率
                satellite_task = np.array(satellite_task)
                rolls = satellite_task[:,[1,2,9]].astype(np.float64)   #删除位置列,剩时间+侧摆角

                #计算任务的侧摆角和侧摆速度
                roll_angle = np.abs(rolls[:,2][1:]-rolls[:,2][:-1])
                roll_time = (rolls[1:,1]-rolls[:-1,0])*86400
                roll_time_need = roll_angle/self.roll_velocity 

                #计算卫星侧摆耗能
                roll_energy = np.sum(roll_angle)  #转1度耗能0.01
                # #根据拍照次数统计拍照奖励
                # photo = len(rolls)*2*energy_scale   #拍照片奖励
                # total +=  photo-roll_energy

                #侧摆速度超过卫星最大侧摆速度,规划失败
                if max(roll_time_need - roll_time + 5) > 0:   #5秒的稳定时间(侧摆5秒后才能拍照)
                    total = total-len(individual)
                    if is_debug:
                        logger.warning(f"⚠️ 校验未通过: satellite:{satellite_id} 侧摆速度超过限制")
                    # break

                #24小时总能耗超过能耗限制
                if roll_energy > 300:
                    total = total-len(individual)
                    if is_debug:
                        logger.warning(f"⚠️ 校验未通过: satellite:{satellite_id} 总能耗超过能耗限制")
                    # break

                satellites_energy.append(roll_energy)

        #计算能耗均衡增益
        # if total != 0:
        #     total = total - sum(satellites_energy)*energy_scale    #能量损耗
        #     total = total - np.std(satellites_energy)*energy_scale #能量均衡损耗      
        return total,      #','逗号不能删！！！！！

    def plan(self):
        logger.info("========================= 🚀 启动遗传算法 (GA) 任务规划 =========================")
        
        toolbox = base.Toolbox()
        # 初始化种群
        toolbox.register("individual", tools.initIterate, creator.Individual,lambda: [self.create_gene(task) for task in self.tasks])
        toolbox.register("population", tools.initRepeat, list, toolbox.individual)
        toolbox.register("evaluate", self.calculate_fitness)
        toolbox.register("mate", self.crossover)
        toolbox.register("mutate", self.mutation)
        toolbox.register("select", tools.selTournament, tournsize=3)

        # 运行优化参数
        POPULATION_SIZE = min(1000, max(50, self.task_nums * 20)) # 种群大小 len(self.tasks)*5
        MAX_GENERATION = min(200, max(15, int(self.task_nums * 1.5)))  # 迭代次数
        CXPB = 0.7           # 交叉概率
        MUTPB = 0.2          # 变异概率
        
        logger.info(f"🔍 [GA Setup] 待规划任务数: {self.task_nums}")
        logger.info(f"🔍 [GA Setup] 种群大小: {POPULATION_SIZE} | 迭代代数: {MAX_GENERATION} | 交叉概率: {CXPB} | 变异概率: {MUTPB}")

        pool = None
        try:
            logger.info("⚙️ 正在启动多进程计算池 (processes=12) ...")
            # 设置并行池
            pool = multiprocessing.Pool(processes=12)
            # 注册并行映射函数
            toolbox.register("map", pool.map)
        except PermissionError:
            logger.warning("⚠️ 当前运行环境不允许 multiprocessing.Pool，已降级为串行计算")
            toolbox.register("map", map)

        population = toolbox.population(n=POPULATION_SIZE)
        stats = tools.Statistics(lambda ind: ind.fitness.values)
        stats.register("max", np.max)
        # stats.register("avg", np.mean) # 如果你想看平均值可以把这行打开

        logger.info(f"⏳ 开始进化迭代计算 (总计将进行约 {POPULATION_SIZE * MAX_GENERATION} 次评估，请耐心等待)...")
        start_time = time.perf_counter()

        try:
            # result 存放最终种群，logbook 存放每一代的统计数据
            result, logbook = algorithms.eaSimple(
                population,
                toolbox,
                cxpb=CXPB,
                mutpb=MUTPB,
                ngen=MAX_GENERATION,
                stats=stats,
                verbose=False    # 保持False，否则会在控制台疯狂刷屏破坏格式
            )
        finally:
            # 关闭并行池
            if pool is not None:
                pool.close()
                pool.join()

        end_time = time.perf_counter()
        logger.info(f"✅ 进化迭代计算完成！算法核心耗时: {end_time - start_time:.2f} 秒")

        # 输出结果
        best_ind = tools.selBest(result, k=1)[0]
        logger.info(f"🏆 规划寻优结束！找到的最优总增益 (Fitness): {best_ind.fitness.values[0]:.4f}")

        # 结果验证 (将传入的变量名从 logger 改为 is_debug，避免与全局 logger 冲突)
        logger.info("🔍 正在对最优个体进行物理约束的最终校验...")
        self.calculate_fitness(best_ind, is_debug=True)

        # 输出
        self.satellite_tasks = self.get_satellite_task(best_ind)
        logger.info("========================= 🏁 GA 任务规划已完成 =========================")

        return self.satellite_tasks

    # 将规划结果转为执行命令，适配不同输出要求
    def execute_cmd(self,satellite_plan_id):
        satellite_tasks = self.satellite_tasks
        # state_info = self.init_state

        # 计算侧摆动作时间
        commands_execute_blender = {
            "satellite_cur": satellite_plan_id,
            "task": {}
        }
        commands_execute_twin=[]
        commands_execute_online = {}
        commands_execute_remote = []
        for satellite_id, satellite_task in satellite_tasks.items():
            if len(satellite_task) !=0:
                satellite_task = np.array(satellite_task)
                task_ids = satellite_task[1:, 0:1]

                task_position = satellite_task[1:,3:9]
                rolls = satellite_task[:,[1,2,9]].astype(np.float64)   #删除位置列,剩时间+侧摆角,位置在规划算法无用，但是仿真显示要用

                photo_time_start= rolls[1:, 0:1]
                photo_time_ends = rolls[1:, 1:2]
                target_angel = rolls[1:, 2:3]     #/3.1415*180         #角度
                Solar_angle = satellite_task[1:,10:11]
                Cloud_thickness = satellite_task[1:,11:12]
                score = satellite_task[1:,12:13]
                task_types = satellite_task[1:, 13:14]     #区域，点
                roll_angle_diff = rolls[1:, 2:3] - rolls[:-1, 2:3]
                roll_time = np.abs(roll_angle_diff) / self.roll_velocity

                roll_execute_time = rolls[1:, 0:1] - (roll_time + 5)/86400  # 5秒准备时间,float32会溢出
                link_window_start = satellite_task[1:,14:17]
                link_window_end = satellite_task[1:,17:20]
                
                if self.output_type == 'blender':
                    #blender
                    commands_sim = np.hstack((task_ids, task_types, photo_time_start, task_position, roll_execute_time, target_angel))
                    command_execute = []
                    for command in commands_sim:
                        task_id = command[0]
                        task_type = command[1]
                        photo_time = UNIX2ISOT(float(command[2]))
                        roll_time = UNIX2ISOT(float(command[9]))
                        command_execute.append("T:%s C:SET_ATTITUDE P:%s" % (roll_time, command[10]))
                        #command[3],command[4],command[5],command[6],command[7],command[8]为task_position的p1x,p1y,p1z,p2x,p2y,p2z
                        command_execute.append("T:%s C:GET_IMAGE P:%s,%s,%s,%s,%s,%s,%s,%s" % (photo_time,task_id,task_type,command[3],command[4],command[5],command[6],command[7],command[8]))
                    commands_execute_blender["task"][satellite_id] = command_execute
                elif self.output_type == 'On-orbit' or 'twin':
                    #online-国星
                    positions_start = itrf_to_wgs84_batch(task_position[:,0:3].astype(float)*1000)
                    positions_end = itrf_to_wgs84_batch(task_position[:,3:6].astype(float)*1000)
                    commands_real = np.hstack((task_ids, task_types, photo_time_start, photo_time_ends,positions_start,positions_end,roll_execute_time, target_angel,Solar_angle,Cloud_thickness,link_window_end))
                    for command in commands_real:
                        task_id = command[0]
                        task_type = command[1]
                        # photo_time = SKUNIX2UTCUNIX(float(command[2]))
                        # photo_time_end = SKUNIX2UTCUNIX(float(command[3]))
                        # roll_time = SKUNIX2UTCUNIX(float(command[4]))

                        photo_time = UNIX2ISOT(float(command[2])+self.photo_time_bias/86400)
                        photo_time_end = UNIX2ISOT(float(command[3])+self.photo_time_bias/86400)
                        roll_time = UNIX2ISOT(float(command[8]))
                        if self.roll_limit_mode:
                            roll_angle = 0
                        else:
                            roll_angle = float(command[9])/3.1415*180+self.roll_angle_bias

                        positions_start = command[4:6].astype(float)
                        positions_end = command[6:8].astype(float)
                        positions = (positions_start+positions_end)/2
                        pre_action1 = {
                            "action": "attitude-adjust",
                            "sat_id": satellite_id,
                            "triggerTime": roll_time,
                            "targetYaw": 0,
                            "targetPitch": 0,
                            "targetRoll": roll_angle,
                            "lat": positions[0],
                            "lon": positions[1],
                        }
                        pre_action2 = {
                            "action": "camera-power-on",
                            "sat_id": satellite_id,
                            "triggerTime": photo_time,
                            "lat": positions_start[0],      #区域规划时是条带起点，点规划时是点中心
                            "lon": positions_start[1],
                            "photo_name":task_id
                        }
                        pre_action3 = {
                            "action": "camera-power-off",
                            "sat_id": satellite_id,
                            "lat": positions_end[0],
                            "lon": positions_end[1],
                            "triggerTime": photo_time_end,
                            "photo_name":task_id
                        }
                        image_info = {
                            'Solar_angle' : command[10],
                            'Cloud_thickness' : f'{float(command[11])*100:.2f}%'
                        }
                        if self.plan_ground_link:
                            linkwindow_end = command[12:15]
                            down_windows = {
                                "station":linkwindow_end[0],
                                "window_start":UNIX2UTC8(float(linkwindow_end[1])),
                                "window_end":UNIX2UTC8(float(linkwindow_end[2]))
                            }
                        commands_execute_twin = commands_execute_twin+[pre_action1,pre_action2,pre_action3]
                        # task_id = int(task_id)
                        location = self.tasks[task_id]['location']
                        if self.plan_ground_link:
                            comand_new = [pre_action1,pre_action2,pre_action3,image_info,down_windows]
                        else:
                            comand_new = [pre_action1,pre_action2,pre_action3,image_info]

                        if location in commands_execute_online:
                            commands_execute_online[location] = commands_execute_online[location] + comand_new
                        else:
                            commands_execute_online[location] = comand_new #第一行

                elif self.output_type == 'Ground-App':
                    # 地面应用
                    commands_remote = np.hstack((task_ids, photo_time_start, photo_time_ends, target_angel,Solar_angle,Cloud_thickness,score,link_window_start,link_window_end))
                    for command in commands_remote:
                        link_window_start=command[7:10]
                        link_window_end=command[10:13]
                        if self.plan_ground_link:
                            commands_execute_remote.append(
                                {
                                "satelliteId ":  satellite_id,
                                "startTime":  UNIX2UTC8(float(command[1])),
                                "endTime":  UNIX2UTC8(float(command[2])),
                                "offNadirDeg":  f'{float(command[3])/3.1415*180:.3f}',
                                "solarAngle": f'{float(command[4]):.2f}' ,
                                "cloudThickness":  f'{float(command[5])*100:.2f}%',
                                "score": f'{float(command[6])*10:.2f}',
                                "up_windows":
                                    {
                                        "station":link_window_start[0],
                                        "window_start":UNIX2UTC8(float(link_window_start[1])),
                                        "window_end":UNIX2UTC8(float(link_window_start[2]))
                                    },
                                "down_windows":
                                    {
                                        "station":link_window_end[0],
                                        "window_start":UNIX2UTC8(float(link_window_end[1])),
                                        "window_end":UNIX2UTC8(float(link_window_end[2]))
                                    }
                                })
                        else:
                            commands_execute_remote.append(
                                {
                                "satelliteId ":  satellite_id,
                                "startTime":  UNIX2UTC8(float(command[1])),
                                "endTime":  UNIX2UTC8(float(command[2])),
                                "offNadirDeg":  f'{float(command[3])/3.1415*180:.3f}',
                                "solarAngle": f'{float(command[4]):.2f}' ,
                                "cloudThickness":  f'{float(command[5])*100:.2f}%',
                                "score": f'{float(command[6])*10:.2f}',
                                })
        # print(commands_execute_remote)
        if self.output_type == 'blender':
            return commands_execute_blender
        elif self.output_type == 'twin':
            return commands_execute_twin
        elif self.output_type == 'On-orbit':
            return commands_execute_online
        elif self.output_type == 'Ground-App':
            return commands_execute_remote



if __name__ == "__main__":
    # starttime = Time('2025-03-08T06:00:14.131', format='isot', scale='utc').unix   #准确
    path = 'output/tasks_info2GA.json'
    # config_path = "./config/satellite_config.yaml"
    # config_path = "config/satellite_config_Verify.yaml"

    # config_path = "config/satellite_config_地卫二_x86_64.yaml"

    # 国星对比验证
    task_path = 'dataset/task/任务验证.xlsx'
    config_path = "config/satellite_config_Verify.yaml"

    # task_path = 'dataset/task/uplink_20260323T092314.json'
    # config_path = "config/satellite_config_3D打印星.yaml"
    # task_path = 'dataset/task/3D打印星.json'

    # task_path = 'dataset/task/星地链接验证.json'
    # config_path = "config/satellite_config_星地链接验证.yaml"    #台式机

    with open('config/satellite_config_base.yaml') as file:
        config = yaml.full_load(file)

    with open(config_path) as file:
        config_new = yaml.full_load(file)

    config.update(config_new)
    task_plan_load(task_path,config)
    time1 = time.time()
    roll_velocity = 0.2
    GA = GeneticAlgorithm(config)
    GA.load_tasks_from_file(path)
    satellite_task = GA.plan()
    GA.execute_cmd(config['satellite_plan_id'])
    time2 = time.time()
    print("规划耗时:",time2-time1)


# 种群数=500,迭代次数 = 300,最优总增益=13.055,time=88.515
# 种群数=1000,迭代次数 = 180,最优总增益=42.574,time=121
# 种群数=2000,迭代次数 = 160,最优总增益=40.1478,time=221
