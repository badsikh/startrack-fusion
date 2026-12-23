# StarTrack Fusion · 卫星地面工作台

[工作台在线演示](https://startrack-fusion-demo-badsikh.gratefulox3.chatgpt.site/?v=workbench-2) · [遥感影像检索实验](geonemo-lab/) · [第 6 张切片的检索结果](geonemo-lab/examples/example.json)

## [打开新版工作台演示](https://startrack-fusion-demo-badsikh.gratefulox3.chatgpt.site/?v=workbench-2)

手机和电脑均可直接打开，无需登录。首页可以拖动地球、跟踪六颗仿真卫星。电脑上的「工作台」在地球右侧，手机上向下滑动即可看到。

[![卫星地面工作台首页，左侧是三维地球和卫星参数，右侧可选择仿真指令、成像排程和蓄电池分析](docs/workbench-preview.jpg)](https://startrack-fusion-demo-badsikh.gratefulox3.chatgpt.site/?v=workbench-2)

### 试一试

在「工作台」的新会话里点任一示例。要切换示例，点工作台顶部的「＋」新建对话。

| 示例 | 操作和结果 |
| --- | --- |
| 调整天枢一号高度至 620 公里 | 核对草案，选择「模拟成功」，勾选确认框并点「确认仿真上注」。返回首页看天枢一号的轨道高度和运行周期。 |
| 查看三城成像排程 | 查看南京、苏州、上海的 16 个候选窗口和 3 项入选安排。点选表格中的一行，查看对应时段的轨道回放。 |
| 分析蓄电池平衡 | 查看 SCS-01-01 的模拟遥测曲线和异常判据，在「诊断与建议」下载 `report.pdf`。 |

公开演示在浏览器里执行仿真指令、保存会话和回执。三城排程和蓄电池报告使用项目算法预先算好的示例。演示操作仅影响本地沙盘。

[下载离线演示文件](demo/index.html)（在 GitHub 文件页点 **Download raw file**，下载后用浏览器打开） · [仿真卫星操作步骤](docs/SERVER-FUSION.md#仿真卫星操作演示)

## 遥感影像检索 · Clay v1.5 与 GeoNeMo MCP

[独立实验目录](geonemo-lab/) 使用洛杉矶港和长滩港附近的 16 张 Sentinel-2B 影像切片。Clay v1.5 从每张切片的 10 个波段提取 1,024 维向量。选择参考图后，客户端通过 7 个只读 MCP 工具查目录、检索并返回相似影像。

[![遥感检索实测画面，左侧选中第 6 张切片，右侧为第 9、10、7 张相似影像](geonemo-lab/examples/preview.jpg)](geonemo-lab/)

例如，输入「找出和第 6 张切片最相似的 3 张影像」，实测依次返回第 9、10、7 张。可以点开结果并排比较、下载向量，或展开 MCP 调用记录。相似度只表示图像特征接近程度，不能据此确认船舶数量。

无需安装就能查看 [检索过程和得分](geonemo-lab/examples/example.json)、[第 6 张的向量](geonemo-lab/examples/example-vector.json) 和 [推理记录](geonemo-lab/examples/inference.json)。影像包含经处理的 2021 年 Copernicus Sentinel 数据。

遥感服务使用独立的 Python 环境和端口 `8201`，无需工作台账号或 API 密钥。上方的公开工作台演示未连接实验服务器。交互操作请按 [安装与远程演示说明](geonemo-lab/README.md) 启动或转发服务。

## 运行完整工作台

完整服务支持模型对话、自定义成像规划、14 类健康与遥测分析以及 CSV / Excel 导入。团队开发使用 [feat/unified-satellite-workbench](https://github.com/badsikh/startrack-fusion/tree/feat/unified-satellite-workbench) 分支。

在 Ubuntu 或 Linux 上准备 Python 3.12、Node.js 18.20+ 和 npm。

```bash
git clone --branch feat/unified-satellite-workbench https://github.com/badsikh/startrack-fusion.git
cd startrack-fusion
cp .env.example .env
# 编辑 .env，填写 DEEPSEEK_API_KEY
./bin/setup-workbench.sh
./bin/start-workbench.sh
```

打开 **http://127.0.0.1:8088/fusion.html**。登录账户自动初始化，信息保存在 `.runtime/login.json`；无需复制原服务器账户、手动恢复原包或修改源码路径。

安装包内置轨道归档、健康算法、型号参数、报告模板和模拟遥测。实时遥测和真实卫星上注需要另行接入。安装、端口转发和数据配置见[源码部署交接](docs/SOURCE-HANDOFF.md)。

## 代码位置

| 路径 | 用途 |
| --- | --- |
| [geonemo-lab/](geonemo-lab/) | 独立遥感实验，含 Sentinel-2 数据准备、Clay 编码、MCP 检索和演示页面 |
| [source/console/src/fusion/](source/console/src/fusion/) | 工作台主界面、右侧对话、任务档案和结果面板 |
| [source/console/src/pages/GroundStation/](source/console/src/pages/GroundStation/) | 三维地球、轨道和卫星交互 |
| [teammate/startrack/](teammate/startrack/) | 对话调度、规划、排程和仿真接口 |
| [teammate/skills/](teammate/skills/) | 卫星技能、地名数据、轨道归档和星历 |
| [integration/](integration/) | 遥测分析、健康算法与报告生成 |
| [bin/](bin/) | 安装、启动与工作区配置 |
| [demo/index.html](demo/index.html) | 与在线演示对应的独立网页 |
| [docs/SERVER-FUSION.md](docs/SERVER-FUSION.md) | 服务器部署记录和演示步骤 |

## 前端开发

启动完整服务后，在仓库根目录另开一个终端运行

```sh
cd source/console
npm run dev
```

打开 `http://localhost:5173/fusion.html`。开发服务器默认将 `/api` 请求转发到 `http://localhost:8088`。

在 `source/console/` 下运行 `npx vite build --config vite.fusion.config.ts` 可重新构建统一工作台，输出目录为 `dist-fusion/`。

<details>
<summary>旧版后端部署与配置</summary>

本仓库收录融合版前端、后端适配层、队友算法、技能和轨道数据。Python 基础运行环境通过依赖安装：

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

`qwenpaw==2.0.1` 提供智能体服务、登录及基础接口。首次安装需要自行初始化 QwenPaw 工作区和账户，再配置要使用的模型服务。已有账户、对话、模型密钥和运行工作区不在仓库中。复杂自然语言请求需要自行配置模型；归档窗口计算可以在不调用模型的情况下运行。

`bin/start.sh` 优先使用本仓库的 `.venv` 和 `teammate/`。它会设置后端环境并监听 `run/web.sock`。`bin/ensure-running.sh` 通过 tmux 启动或检查服务；它们面向 Linux 服务器，需要 `tmux`、`flock` 和 `curl`。运行配置放在未纳入 Git 的 `state/` 和 `private/` 中。

旧部署也可使用相邻 `startrack/venv` 中的 Python，或通过 `STARTRACK_PYTHON` 指定解释器。若需复用已有的 `guihua-server`，设置 `STARTRACK_TEAM_ROOT`；如技能目录不同，再设置 `STARTRACK_SKILLS_DIR`。

队友原始工具中硬编码的服务凭据已在提交副本中清除。可选服务的环境变量名称见 `.env.example`；使用时复制为本地 `.env` 并按需导出。YAML 中的服务密钥应在各自本地填写。离线归档规划不需要这些外部服务凭据。

仓库中的七份 `.npz` 归档和 DE421 文件用于复现原规划结果。运行日志、历史任务输出及已安装的依赖目录不纳入源码。完整服务仍需本地配置；会议演示可直接点击本文顶部的在线演示链接访问。

</details>

## 一起开发

从 `main` 拉取最新代码，为每个任务新建分支，再通过 Pull Request 合并。建议按功能拆分任务，例如界面交互、规划算法适配、数据接入。具体操作见 [CONTRIBUTING.md](CONTRIBUTING.md)。

公开仓库中的读者可查看代码并提交 Pull Request；直接推送到本仓库需要仓库所有者在 GitHub 中授予协作者权限。

## 来源与许可

前端及基础智能体服务基于 QwenPaw，原有许可保留在 [licenses/LICENSE-QwenPaw.txt](licenses/LICENSE-QwenPaw.txt)。融合版适配层位于 `backend/`，队友算法整理在 `teammate/` 中，工具目录内提供的许可文件也一并保留。本次未为整个项目另行选择统一开源许可证。
