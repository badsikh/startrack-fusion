# 拉取、配置密钥、安装、启动

本分支提供独立安装入口，不再要求先恢复服务器工作区或下载两份私有备份。已提供统一前端、规划数据与工具、健康算法、型号判据、查表数据、专科模板和公开角色说明。

## 环境

当前验证目标为 Ubuntu 24.04 / Linux x86_64，Python 3.12、Node.js 18.20 或更新版本、npm、`apt-get` / `dpkg-deb`。安装脚本把依赖和字体装在项目目录，不要求 sudo。安装需要网络；macOS 原生运行尚未验证。

## 四步启动

```bash
git clone --branch feat/unified-satellite-workbench https://github.com/badsikh/startrack-fusion.git
cd startrack-fusion
cp .env.example .env
```

编辑 `.env`，只需填写 `DEEPSEEK_API_KEY`。使用其他兼容地址或模型时再调整 `DEEPSEEK_BASE_URL`、`DEEPSEEK_MODEL`。

```bash
./bin/setup-workbench.sh
./bin/start-workbench.sh
```

浏览器打开 `http://127.0.0.1:8088/fusion.html`。首次安装自动创建登录账户：默认用户名 `admin`，随机密码保存在 `.runtime/login.json`，也可在首次安装前通过 `.env` 的 `WORKBENCH_PASSWORD` 指定。不要把 `.env` 或 `.runtime` 上传到 GitHub。重复安装不会清除已有对话或重建账户。

安装会建立两个 Python 环境、安装报告字体、构建前端并初始化 QwenPaw、专业工作区、模型设置、鉴权、资料索引和资源清单。`Ctrl+C` 停止前台服务；以后直接执行启动脚本即可。

如服务器的 8088 端口已占用，在 `.env` 中设置其他 `WORKBENCH_PORT`。远程展示可使用 SSH 隧道：

```bash
ssh -N -L 28088:127.0.0.1:8088 YOUR_SERVER
```

然后在本机访问 `http://127.0.0.1:28088/fusion.html`。

## 默认即可使用的能力

- 12 星 SCS-01 成员、归档位置与轨迹、成像窗口、单次推荐、多地 MILP / 遗传算法排程。
- 14 类健康分析：热控、测传、路由、整星、遥测趋势及 9 类专业算法。
- 基准与异常注入的可复现模拟遥测；CSV / Excel 导入。
- 资料检索、图表、Word / PDF / Excel / PPTX、专科 ZIP、完整任务包。
- 自然语言草案、人工确认、本机仿真回执、持久化对话。

初始账户没有旧对话。私有历史遥测和原包提示词不随仓库发布；新安装使用明确模拟数据和项目公开角色说明。算法不是固定演示答案，实际计算所选模拟或导入数据；模拟结果不能代表真实卫星状态。原服务器恢复模式仍支持原有私有历史与已授权角色文件。

真实遥测数据库、实时载荷状态和真实卫星上注需要独立接入，不属于填 DeepSeek 密钥即可获得的服务。

## 验证和目录

```bash
.venv/bin/python bin/workbench.py doctor
python3 -m unittest discover -s integration/tests -v
```

`resources/health/` 是运行所需的专业资源子集，`resources/roles/` 是公开角色说明，`resources/reference/` 是本地检索资料。`.runtime/` 存放账户、模型配置、工作区、对话、报告和索引；`.venv/` 与 `.health-venv/` 是安装环境。所有运行文件均被 Git 忽略。

以前服务器部署的说明在 [SERVER-FUSION.md](SERVER-FUSION.md)，属于已有部署迁移路径；新用户使用本页入口即可。
