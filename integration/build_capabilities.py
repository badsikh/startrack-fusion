from pathlib import Path
import json
root=Path(__file__).resolve().parents[1];state=root.parent/'guihua-server/state';rows=[]
# Each original skill gets an explicit runtime binding or a concrete missing dependency.
bindings={
'sat-fetch':('已接入','轨道目录、星座成员、归档与公共 TLE 查询','规划对话 → 星座 / 数据覆盖'),
'sat-orbit':('已接入','原轨道计算、位置、轨迹、可见窗口、地面站链路','任务规划 → 轨道回放'),
'sat-planning':('已接入','原任务约束、GA 与现有 MILP、排程、指令格式','规划对话 → 任务 JSON → 确认模拟上注'),
'energy_predict':('已接入','原能源预测函数、SoC 查表与任务配置','遥测分析 → 在轨能源平衡预测'),
'energy_crisis':('已接入','原能源危机检测函数','遥测分析 → 能源危机'),
'battery_balance':('已接入','原能量收支计算与滤波','遥测分析 → 蓄电池平衡'),
'solar_degradation':('已接入','采用同包 gande 后续修正版，校验归一化太阳矢量和证据数量','遥测分析 → 太阳阵衰降'),
'battery_aging':('已接入','采用同包 gande 后续修正版，区分候选与有效工况','遥测分析 → 电池工况与寿命'),
'anomaly_detection':('已接入','原鲁棒方法和 PyMC 贝叶斯检测','遥测分析 → 传感器异常'),
'system_status':('已接入','原整组遥测逐项状态检查','遥测分析 → 系统状态'),
'power_safety':('已接入','原安全模式检测函数','遥测分析 → 能源安全模式'),
'transponder_check':('已接入','原应答机函数；超过 3 秒采样间隔会明确证据不足','遥测分析 → 应答机检查'),
'telemetry_core':('已适配','保留原参数、函数契约；数据读取改为历史 / 模拟 / 上传 CSV','数据与接入 → CSV / Excel 导入'),
'telemetry_cache':('已适配','原 Q01 SQLite 写入器；按输入、配置、代码哈希隔离缓存','系统状态分析 → 完整输出 source.cache'),
'gande_telemetry':('已适配','原参数表、历史解码遥测、算法；旧 ClickHouse 读取有依赖缺口','遥测数据 → 数据来源与趋势'),
'data':('数据目录','原说明明确这不是可执行 skill；原缓存保留，实际输入由本地数据提供器读取','数据与接入 → CSV / Excel 导入 / 参数表'),
'battery_balance_analysis':('已接入','原固定 Markdown / PDF / 图表报告生成器与数据契约','分析结果 → specialist-report.zip'),
'battery_aging_assessment':('已接入','原 Q11 固定报告生成器、模板和来源哈希','分析结果 → specialist-report.zip'),
'solar_degradation_assessment':('已接入','原 Q12 受限态模板；证据充足时保留完整算法报告，不误用不足模板','分析结果 → 专科报告 / 模板适用状态'),
'system_status_diagnosis':('已适配','原状态检查、参数注册表、评价器与已确认判据','健康诊断 → 系统状态 / 整星'),
'subsystem_health_check':('已适配','原热控、测传、路由参数判据和质量门禁；未评价不当作正常','健康诊断 → 分系统'),
' taiyi_diagnosis':('已适配','本地原判据与工具结果，DeepSeek 负责解释','健康诊断 → 六部分报告'),
'specialist_report_framework':('已适配','原专科原子归档、输入契约、来源清单与统一导出','分析结果 → 专科 ZIP / 证据 JSON / 哈希清单'),
'telemetry-trend-chart':('已适配','读取实际时间序列，统一生成趋势图；旧数据库查询不自动启用','健康诊断 → 趋势 / PDF'),
'report_charts':('已适配','实际结果绘图和报告插图，不用预设图冒充新分析','报告 → PDF / Word'),
'docx':('已适配','服务器 Word 导出与图表排版','报告 → report.docx'),
'file_reader':('已适配','受控本地资料读取与用户 CSV 上传','数据 → 原报告 / 参数表 / 原始 CSV'),
'file_server':('已适配','有登录和归属校验的同源下载，替代原临时文件端口','报告与资料下载'),
'report-media-stream':('已适配','统一页面展示分析文本、真实工具进度、趋势与附件','DeepSeek 侧栏 / 分析结果'),
'chat_with_agent':('已适配','同一会话上下文下转交各专业工具；不是多个页面互相嵌入','侧栏 → 专业角色 / 自动分工'),
'multi_agent_collaboration':('已适配','统一调度、共享数据选择、证据与会话持久化','侧栏 → 自动分工'),
'experience-distiller':('已适配','原经验蒸馏规则读取历史工具日志并分类统计；本地只读，不自动改写提示词','数据与接入 → 复盘原包调试经验'),
'cron':('需配置','归档定时任务引用旧服务与目录；未启动后台作业','QwenPaw 管理台 → 定时任务（需重新配置）'),
}
bindings['taiyi_diagnosis']=bindings.pop(' taiyi_diagnosis')
bindings.update({
'pptx':('已适配','按原共享 PPTX 工作流从本次诊断证据生成可编辑汇报页和原生趋势图','诊断报告 → briefing.pptx'),
'xlsx':('已适配','Excel 遥测导入、原参数表兼容读取、分析证据表导出','数据与接入 → CSV / Excel 导入；诊断报告 → telemetry.xlsx'),
'pdf':('已适配','原 PDF 报告本地全文检索、本次诊断 PDF 导出','专业资料库 → 全文检索；诊断报告 → report.pdf'),
'file_reader':('已适配','原 CSV / PDF / Word / Excel 正文读取与检索；原文件保留','数据与接入 → 专业资料库'),
'gande_telemetry':('已适配','原参数、历史解码遥测、本地数据与 ClickHouse 只读快照；实际连接需用户配置','数据与接入 → 遥测数据库接入 / 分析数据集'),
'file_server':('已适配','同源鉴权下载、完整任务包、报告与回执归档','任务工作区 / 任务档案 → 导出任务包'),
})
# Inventory is derived from the original packages, not the mutable runtime pool.
# Runtime QwenPaw upgrades can add/remove generic skills; those are not backup contents.
import hashlib
backups=root.parent/'satellite-backups'
for package in ['guihua','zhizi']:
 for p in sorted((backups/package/'data').rglob('SKILL.md')):
  relative=p.relative_to(backups/package/'data');parts=relative.parts
  agent=parts[1] if parts[0]=='workspaces' else 'shared'
  target=state/relative if package=='guihua' or agent!='shared' else state/'health-skill-pool'/Path(*parts[1:])
  name=p.parent.name
  binding=bindings.get(name,('未接入业务','原包工具已保留；当前卫星对话没有调用入口，不能计为已使用','原工作区 / 通用技能池'))
  rows.append(dict(package=package,agent=agent,skill=name,status=binding[0],implementation=binding[1],entry=binding[2],
    source=str(target.relative_to(state)),originalSource=str(Path(package)/'data'/relative),
    originalSha256=hashlib.sha256(p.read_bytes()).hexdigest(),runtimeExists=target.exists(),
    runtimeSkillUnchanged=target.exists() and target.read_bytes()==p.read_bytes()))
verification_file=root/'integration/acceptance-summary.json'
if verification_file.exists():
 proof=json.loads(verification_file.read_text()).get('skillProof',{})
 for row in rows:
  row['verification']=proof.get(row['skill'],{'summary':'未作为业务功能执行；不计为测试通过'})
(root/'integration/capabilities.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2))
print('Mapped',len(rows),'original skill entries;',len({r['skill'] for r in rows}),'unique names')
