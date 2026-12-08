---
name: sat-fetch
description: 卫星地面信息获取：地名→经纬度（高德+离线库降级）、彩云天气云量预报（all 默认 48h）、海拔查询，可一键并发拉取地面环境数据。供轨道分析与成像规划前置使用，也可单独回答天气/坐标/海拔类查询。
---
# sat-fetch 卫星地面信息获取

```bash
python3 skills/sat-fetch/scripts/fetch.py <子命令> [参数]
```

依赖 `requests`（见 `scripts/requirements.txt`）。本机如默认 python3 缺依赖，用 `/usr/bin/python3`。

## 子命令

| 子命令       | 用途                                                                                          | 示例                                               |
| ------------ | --------------------------------------------------------------------------------------------- | -------------------------------------------------- |
| `all`      | 并发拉全套（geocode+weather+altitude），默认拉 48h 天气（`--hours` 可调），成像规划前置首选 | `all "宁波港口" --region "浙江省,宁波市,北仑区"` |
| `geocode`  | 地名→经纬度；文本里直接含经纬度时原样解析                                                    | `geocode "杭州西湖" --region "浙江省,杭州市"`    |
| `weather`  | 逐小时云量预报（UTC 时间戳，0~1 云量）                                                        | `weather --lat 30.25 --lon 120.15 --hours 48`    |
| `altitude` | 海拔                                                                                          | `altitude --lat 30.25 --lon 120.15`              |
| `sats`     | 列出 SCS-01 星座（12 颗，名↔NORAD）                                                          | `sats`                                           |

## 星座清单

`sats` 子命令用于查看 SCS-01 星座成员、NORAD ID 和角色：

| **卫星名** | **NORAD ID** | **角色**       |
| ---------------- | ------------------ | -------------------- |
| `SCS-01-01`    | 63984              | 计算星（无成像载荷） |
| `SCS-01-02`    | 63982              | 计算星（无成像载荷） |
| `SCS-01-03`    | 63986              | 成像星               |
| `SCS-01-04`    | 63988              | 成像星               |
| `SCS-01-05`    | 63992              | 成像星               |
| `SCS-01-06`    | 63991              | 成像星               |
| `SCS-01-07`    | 63983              | 成像星               |
| `SCS-01-08`    | 63987              | 成像星               |
| `SCS-01-09`    | 63990              | 成像星               |
| `SCS-01-10`    | 63993              | 成像星               |
| `SCS-01-11`    | 63989              | 成像星               |
| `SCS-01-12`    | 63985              | 成像星               |

### 关键变更说明

`fetch.py` 已移除 TLE 下载/查询能力，也不再提供 `tle` 子命令。`all` 仅负责地理编码、天气云量和海拔查询，不再接收 `--sat-id` 或 `--cache-dir`，输出也不包含 `tle`、`tle_source`、`satellite_id`、`satellite_name` 字段。

所有子命令输出 JSON 到 stdout，同时落盘到 `sat_data/tmp/<UTC时间戳>_fetch-*/`（自动清理，默认保留 7 天）。`saved_to` 字段是落盘路径，传给下游 skill 用。

## 关键约定

- **数据目录**：默认 `<工作区>/sat_data/`，可用环境变量 `SAT_DATA_DIR` 覆盖；`tmp/` 中间产物自动清理。
- **geocode 降级链**：用户直输坐标 → 高德 → 离线 CSV（`scripts/data/ok_geo_lite.csv`，按行政区划匹配）。提供 `--region` 能显著提高离线兜底命中率。
- **天气窗口**：`all` 和 `weather` 默认请求 48h 云量预报，可用 `--hours` 调整；输出时间戳为 UTC，云量值范围为 0~1。
- **凭据**：环境变量 `AMAP_KEY/CAIYUN_TOKEN` 优先，其次读 `sat_data/credentials.json`（已 gitignore，新环境部署时需手动创建）。代码中不含密钥。

## 与其它 skill 的衔接

`all` 的输出 JSON 含 `coords/lla/weather`，可作为 `sat-planning` 的地面环境上下文输入，直接传 `saved_to` 路径即可。轨道数据需要由 `sat-orbit` 等其它 skill 单独提供。
