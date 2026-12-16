# StarTrack Fusion · 卫星地面工作台

## 拉取后即可配置运行

本分支提供统一的卫星地面工作台。首页可交互跟踪六颗仿真卫星，右侧「工作台」支持用对话发起 SCS-01 成像规划和遥测健康分析，查看计算结果、图表、报告和仿真回执。

[仿真卫星操作演示](docs/SERVER-FUSION.md#仿真卫星操作演示)介绍如何在工作台用对话调整轨道高度、切换载荷模式，并在首页核对结果和回执。

在 Ubuntu / Linux 上准备 Python 3.12、Node.js 18.20+ 和 npm，然后：

```bash
git clone --branch feat/unified-satellite-workbench https://github.com/badsikh/startrack-fusion.git
cd startrack-fusion
cp .env.example .env
# 编辑 .env，填写 DEEPSEEK_API_KEY
./bin/setup-workbench.sh
./bin/start-workbench.sh
```

打开 **http://127.0.0.1:8088/fusion.html**。登录账户自动初始化，信息保存在 `.runtime/login.json`；无需复制原服务器账户、手动恢复原包或修改源码路径。

内置轨道归档、健康算法、型号参数、报告模板和明确模拟遥测，支持导入自己的 CSV / Excel。私有历史遥测、旧对话、密钥和原始私有角色提示词不公开上传。真实遥测和真实卫星上注链路仍需单独接入。

完整步骤、环境要求和数据边界见 [源码部署交接](docs/SOURCE-HANDOFF.md)。旧服务器部署与本机验收记录见 [服务器交付说明](docs/SERVER-FUSION.md)。以下公开演示仍是旧静态版，与此分支的可安装后端不同。

## 原公开在线演示

### [点击打开卫星地面工作台](https://startrack-fusion-demo-badsikh.gratefulox3.chatgpt.site)

手机或电脑浏览器均可打开，无需下载代码、安装环境或连接 SSH。会议演示版可展示三维地球、六颗模拟卫星、轨道与遥测、仿真指令、专业智能体角色和任务记录。

演示页使用浏览器本地仿真，真实 AI 对话与融合版归档规划后端尚未接入该公开演示页。完整后端与算法源码保留在本仓库。

备用文件：[独立演示网页](demo/index.html)，下载后用浏览器打开。

面向实验室展示的中文卫星地面工作台，将三维地球首页与「星轨」成像规划融合在同一个界面。包含任务总览、成像规划、专业智能体和任务记录。

## 当前功能

- 三维地球、模拟卫星轨道、遥测和指令演示。
- 基于归档轨道数据的成像窗口查询与多目标排程。
- 将候选成像窗口放到三维地球上回放。
- 自然语言观测需求解析、任务 JSON 下载和模拟任务回执。

回执与指令演示用于模拟，不连接真实卫星指令链路。

## 代码位置

| 路径 | 用途 |
| --- | --- |
| `source/console/` | React、TypeScript、Vite 前端 |
| `source/console/src/pages/GroundStation/` | 地面工作台、地球与成像规划界面 |
| `backend/` | 融合版规划接口及队友算法适配层 |
| `teammate/startrack/` | 队友的规划、排程、自然语言解析与任务模块 |
| `teammate/skills/` | 卫星技能源码、地名数据、七份轨道归档与 DE421 星历 |
| `source/share-demo/` | 原工作台的独立共享演示源码 |
| `bin/` | 当前服务器的启动与工作区配置脚本 |
| `requirements.txt` | QwenPaw 与规划后端的安装依赖 |
| `requirements-planning.txt` | 规划适配层所需的 Python 依赖 |
| `docs/PROJECT-STATUS.md` | 已验证的功能与后续接入点 |
| `CONTRIBUTING.md` | 分支、提交与协作约定 |
| `licenses/` | 保留的上游许可文件 |

## 前端开发

```sh
git clone https://github.com/badsikh/startrack-fusion.git
cd startrack-fusion/source/console
npm ci
npm run dev
```

Vite 开发页默认使用 `http://localhost:5173`，将 `/api` 请求转发到 `http://localhost:8088`。前端开发需要一个可访问的融合版后端；只启动 Vite 不会启动 Python 服务。

```sh
npm run build:prod
```

构建结果位于 `source/console/dist/`。部署时将构建结果同步到服务使用的 `web/` 目录。不要把构建目录或 `node_modules/` 提交到仓库。

## 原版后端部署（高级 / 旧入口）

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

## 一起开发

从 `main` 拉取最新代码，为每个任务新建分支，再通过 Pull Request 合并。建议按功能拆分任务，例如界面交互、规划算法适配、数据接入。具体操作见 [CONTRIBUTING.md](CONTRIBUTING.md)。

公开仓库中的读者可查看代码并提交 Pull Request；直接推送到本仓库需要仓库所有者在 GitHub 中授予协作者权限。

## 来源与许可

前端及基础智能体服务基于 QwenPaw，原有许可保留在 [licenses/LICENSE-QwenPaw.txt](licenses/LICENSE-QwenPaw.txt)。融合版适配层位于 `backend/`，队友算法整理在 `teammate/` 中，工具目录内提供的许可文件也一并保留。本次未为整个项目另行选择统一开源许可证。
