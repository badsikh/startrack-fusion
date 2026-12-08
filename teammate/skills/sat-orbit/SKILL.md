---
name: sat-orbit
description: 卫星轨道分析：基于 MongoDB 中的轨道星历数据查询任意时刻卫星位置与星下点、生成轨迹文件、预报目标过境窗口（含最大侧摆角约束）、在候选目标池中推荐可见目标。回答“卫星在哪/何时过境某地/未来能看到哪里”类问题。
---

# sat-orbit 卫星轨道分析

```bash
python3 skills/sat-orbit/scripts/orbit.py <子命令> [参数]
```

轨道数据来自 MongoDB，不再使用 TLE 下载或 SGP4 外推。依赖见 `scripts/requirements.txt`：`skyfield`、`numpy`、`pymongo`、`requests`。

## 数据源

MongoDB 中每条轨道记录按卫星 `code` 区分，脚本读取字段：

```text
time, code, x, y, z, xVelocity, yVelocity, zVelocity, orbitNumber
```

其中 `time` 为 UTC 毫秒时间戳；`x/y/z` 为 J2000 位置，单位米；`xVelocity/yVelocity/zVelocity` 为 J2000 速度，单位米/秒。脚本内部统一使用 UTC `datetime`，查询 MongoDB 时转毫秒时间戳，坐标转换时临时使用 Skyfield。

集合名由时间自动推导：

- 未来时刻：调用拓扑接口获取最新 forecast collection。
- 当前或历史时刻：使用 `forecast_satellite_topology_YYYYMMDD`。

不要再要求用户提供 TLE、`sat-fetch` 输出、`--line1/--line2`、`--tle-file`、`--context` 或 collection 参数。

MongoDB 连接可通过环境变量覆盖：

```text
SAT_ORBIT_MONGO_HOST
SAT_ORBIT_MONGO_PORT
SAT_ORBIT_MONGO_USERNAME
SAT_ORBIT_MONGO_PASSWORD
SAT_ORBIT_MONGO_AUTH_SOURCE
SAT_ORBIT_MONGO_DATABASE
SAT_ORBIT_TOPOLOGY_URL
```

## 卫星编号映射

参数 `--sat-id` 可传卫星名（如 `SCS-01-03`）、两位编号（如 `03`）或 NORAD ID。脚本会统一映射为 MongoDB 的卫星 `code`。

| **卫星代号** | **NORAD ID** | **卫星代号** | **NORAD ID** |
| ------------ | ------------ | ------------ | ------------ |
| **01**       | 63984        | **07**       | 63983        |
| **02**       | 63982        | **08**       | 63987        |
| **03**       | 63986        | **09**       | 63990        |
| **04**       | 63988        | **10**       | 63993        |
| **05**       | 63992        | **11**       | 63989        |
| **06**       | 63991        | **12**       | 63985        |

`--sat-id` 为空时默认使用 `SCS-01-03`。`SCS-01-01`、`SCS-01-02` 是计算星，无成像载荷。

## 子命令

| 子命令 | 用途 | 示例 |
|---|---|---|
| `position` | 查询任意时刻位置、速度、星下点 | `position --sat-id 63986 --time "2026-07-29 08:00:00"` |
| `track` | 生成 MongoDB 轨道数据星历文件 + 每小时星下点摘要 | `track --sat-id SCS-01-03 --start "2026-07-29 00:00:00" --hours 24 --step 60` |
| `passes` | 单目标过境窗口（输出最佳时刻、最大仰角、所需侧摆角） | `passes --sat-id 03 --lat 30.25 --lon 120.14 --hours 72 --max-roll-deg 10` |
| `recommend` | 候选目标池可见性推荐 | `recommend --sat-id SCS-01-03 --scope domestic --hours 48 --max-candidates 10` |
| `constellation` | 全星座 12 星实时位置一览 | `constellation --time now` |

时间参数：`--time/--start` 默认按 UTC 解释，加 `--cst` 时按北京时间解释；`now` 表示当前时刻。输出统一同时给 UTC 和 CST。

## 关键约定

- **数据缺失**：不做 TLE 回退或外推。MongoDB 查询不到数据时，脚本会直接抛出错误；如用户问原因，重点检查目标时间、自动推导的 collection、卫星 `code` 和数据库记录是否存在。
- **坐标输出**：`position` 输出 J2000 位置/速度（`position_eci_km`、`velocity_eci_km_s`）以及 ECEF 位置/速度（`position_ecef_km`、`velocity_ecef_km_s`）和星下点。
- **track 文件格式**：`ephemeris.txt` 为 `Y m d H M S x_m y_m z_m vx_ms vy_ms vz_ms (MongoDB J2000)`。
- **过境扫描**：`passes` 和 `recommend` 基于 MongoDB 轨迹离散扫描，`--scan-step` 默认 1 秒。更大的步长速度更快，但窗口边界和最佳时刻会更粗。
- **侧摆角约束**：`--max-roll-deg`（默认 10°）会换算成等效最小观测仰角做窗口过滤；每个窗口给出 `required_roll_deg`。10° 约束较严，72h 无窗口是可能的，可用 20-30° 做对比分析。
- **推荐目标池**：目标池在 `scripts/data/targets.json`，`--scope domestic|global` 选择内置池，`--targets-file` 可换自定义 `{名称: [lat, lon]}`。
- **性能注意**：`recommend` 会复用同一段轨道数据扫描多个目标；`constellation` 会批量查询 12 星状态。

产物落盘 `sat_data/tmp/`，自动清理（默认 7 天）。数据目录可用 `SAT_DATA_DIR` 覆盖。
