# StarTrack 遥感影像检索实验

从一张港区卫星图出发，在同一景 Sentinel-2B 影像中找出最相似的切片。实验使用现成的 Clay v1.5 权重做推理（A2），再由独立 MCP 客户端查目录、检索并生成中文回答（B1）。服务只监听 `127.0.0.1:8201`，不依赖卫星工作台、API 密钥或 Docker。

![选择港区参考图后，右侧显示最相似的三张切片](examples/preview.jpg)

在 GitHub 上可以直接核对 [第 6 张的 1,024 维向量](examples/example-vector.json)、[查询结果与调用顺序](examples/example.json) 和 [推理参数与文件校验值](examples/inference.json)。交互演示需要连接已经启动的服务，直接双击 `ui/index.html` 无法执行查询。

## 首次安装

使用 Linux x86_64、Python 3.12 和 venv、curl、aria2（提供 `aria2c`）以及 tmux。脚本会下载两份固定版本的源码、Python 依赖、约 5.16 GB 的权重和公开的多波段影像，随后编码、启动服务并验证。只运行这个实验无需安装工作台或 Node.js。

```bash
git clone https://github.com/badsikh/startrack-fusion.git
cd startrack-fusion/geonemo-lab
./setup.sh
```

已克隆仓库的用户可以从仓库根目录执行 `cd geonemo-lab`，再运行 `./setup.sh`。在同一台机器上打开 [本机检索页](http://127.0.0.1:8201/demo/)。如果服务装在远程服务器上，请按下文转发端口。

## 从 Mac 连接已部署的 A100

服务已运行时可以跳过安装。以下命令假定你有服务器的 SSH 访问权限，且在 Mac 上配置了名为 `A100` 的 SSH 别名。其他环境请替换为自己的主机名或 SSH 别名。在 Mac 系统终端运行以下命令，保留窗口。

```bash
ssh -N -o ExitOnForwardFailure=yes -L 28201:127.0.0.1:8201 A100
```

打开 [遥感影像检索](http://127.0.0.1:28201/demo/)。也可以在 VS Code 的远程端口面板转发 8201，在分配的本机地址后加 `/demo/`。只共享浏览器窗口即可。

## 怎么演示

1. 点第 6 张港区切片。参考图下方的「下载 1,024 维向量」可以保存这张影像的 Clay 输出，JSON 文件内含时间、坐标、向量和校验值。
2. 输入「找出和第 6 张切片最相似的 3 张影像」。本次实测依次返回第 9、10、7 张。结果按余弦相似度降序排列，排除了参考图。点一张结果可并排对比，也能以结果为参考重新检索。
3. 换成「找出和第 15 张切片最相似的 5 张影像」，实测依次返回第 14、13、16、11、12 张。展开「MCP 调用记录」查看真实调用顺序。

可问的范围是 1 到 16 号参考图，返回 1 至 15 个近邻。客户端在本地解析中文编号和数量，按实际检索结果生成回答，不调用对话大模型。单景影像仅支持同景以图搜图，不提供文字语义搜图、目标类别判定、船舶计数或跨期变化结论。相似度不能当作分类置信度。

## 服务器终端操作

在已安装的 `geonemo-lab` 目录执行。若服务未运行，先执行 `./lab.sh start`。

```bash
./lab.sh status
./lab.sh ask '找出和第 6 张最相似的 3 张图'
./lab.sh ask --json '与第 15 张最相似的 5 张是什么'
./lab.sh verify
```

`start` 在独立的 tmux 会话 `startrack-geonemo-8201` 里启动服务，重复调用会检查状态。关闭 Mac 终端只会断开转发。A100 重启后执行 `./lab.sh start` 即可恢复。手动停服用 `./lab.sh stop`。日志见 `logs/server.log`。该端口只提供公开样例和只读工具，没有登录保护，请留在本机回环地址。

## 模型如何接入

- **A2** 使用 [NVIDIA GeoNeMo Clay 编码器](https://github.com/NVIDIA/GeoNeMo/blob/d7d7f93cc6d8f9fb28ed6e3d832c229bd32e9d81/packs/clay/encoder.py) 及其[固定预处理配置](https://github.com/NVIDIA/GeoNeMo/blob/d7d7f93cc6d8f9fb28ed6e3d832c229bd32e9d81/packs/clay/profile.py)。按配置从 10 个波段和成像时空信息生成原始 CLS 特征。每片 256 × 256 像素，10 米网格，20 米的波段按最近邻重采样。输入为地表反射率乘 10000。输出是 16 × 1024 的 float32 矩阵。当前 A100 服务器的独立环境用 CPU 版 PyTorch，离线生成向量。查询复用已有向量。
- **B1** 使用 NVIDIA 的 `geonemo-mcp` 0.2.0、`geonemo-client` 0.3.0 和 MCP SDK 2.2.0。自写的 [中文查询客户端](scripts/ask.py) 通过 HTTP 访问 [本机 MCP](http://127.0.0.1:8201/mcp)。[服务端](scripts/server.py) 通过官方的 `client_factory` 接口访问本地目录和 NumPy 精确余弦索引。本机没有启用完整 Compose、PostgreSQL、Milvus、NeMo Platform 或 agent-service。只开放 7 个工具，查询期间不会写入知识库或调度其他作业。
- **实际调用** 先用 `catalog_list_collections`、`catalog_search`、`catalog_get_record` 确认参考图，再用 `retrieval_list_corpora`、`retrieval_list_artifacts`、`retrieval_contracts` 确认语料库、影像 ID 和特征空间，最后用 `retrieval_search` 检索。页面取每个匹配的原始余弦分数，不用融合排名分数。
- **可核对的文件** 包括 `outputs/inference.json`、`outputs/vectors.npy`、`outputs/chips.json`。执行 `./lab.sh verify` 会检查数据摘要、16 个单片导出、16 × 15 个匹配的完整排序与分数，以及越界和不支持的问题，另存 `outputs/example.json` 和 `outputs/example-vector.json`。

## 数据与复现

原图为 [Sentinel-2B L2A 公开影像](https://earth-search.aws.element84.com/v1/collections/sentinel-2-l2a/items/S2B_11SLT_20210826_0_L2A)，拍摄于 2021-08-26，覆盖美国洛杉矶港和长滩港附近的 10.24 × 10.24 公里区域。16 张切片按从上到下、每行从左到右编号。预览图只用 RGB 三个波段显示。模型使用原始的十波段数据。每片有云影和单波段零值比例记录，见 `data/sentinel2/chips.json`。

Contains modified Copernicus Sentinel data 2021. [使用条款](https://dataspace.copernicus.eu/terms-and-conditions)。

当前目录已安装时可离线运行 `./lab.sh embed` 重新生成向量。服务的索引在启动时读入，重新生成后应停止本实验服务再启动，并执行 `./lab.sh verify`。

脚本默认从 [ModelScope 的 Clay 副本](https://www.modelscope.cn/models/VoyagerX/Clay) 获取完整文件，也可用 `./setup.sh --source huggingface` 改用[原始发布地址](https://huggingface.co/made-with-clay/Clay)。两种途径均校验 NVIDIA 固定的 SHA-256，严格加载编码器参数，校验失败就停止。仓库不包含权重、虚拟环境、上游源码副本和运行日志。

| 组件 | 固定版本或校验值 |
| --- | --- |
| GeoNeMo | `d7d7f93cc6d8f9fb28ed6e3d832c229bd32e9d81` |
| Clay 源码 | `f14e698f3c237cabf8d28dec669a362d66625381` |
| Clay v1.5 权重 | `21432069250b9b3f9a65ffd0071c5ad56b793247285ab0604edf7f531d4798d0` |
| 输入数据摘要 | 见 `data/sentinel2/metadata.json` |
| 本次环境 | 见 `requirements-a100.txt` |

## 仓库阅读索引

[工具清单](https://github.com/NVIDIA/GeoNeMo/blob/d7d7f93cc6d8f9fb28ed6e3d832c229bd32e9d81/contracts/mcp/tools-v1.json) 有 32 项。可以对照[影像发现技能](https://github.com/NVIDIA/GeoNeMo/blob/d7d7f93cc6d8f9fb28ed6e3d832c229bd32e9d81/skills/skills/geonemo-imagery-discovery/SKILL.md)查看目录和精确记录的职责，再看[变化分析技能](https://github.com/NVIDIA/GeoNeMo/blob/d7d7f93cc6d8f9fb28ed6e3d832c229bd32e9d81/skills/skills/geonemo-change-analysis/SKILL.md)为什么要求两次同一区域的观测。[Clay 示例智能体定义](https://github.com/NVIDIA/GeoNeMo/blob/d7d7f93cc6d8f9fb28ed6e3d832c229bd32e9d81/reference/orchestration/templates/examples/clay-embedding-demo/agent.yaml) 展示了如何限定工具和特征空间。本实验只取只读部分。

本实验只使用 Clay 提取影像特征。GeoNeMo 的其他选项包括 Nemotron-VL 文图检索、local-fixture 合成向量演示、Sentinel-1 雷达影像船检、Sentinel-2 光学影像船检及报告角色的视觉模型，这些功能未启用。
