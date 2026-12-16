#!/usr/bin/env python3
"""
cache_lookup.py — 缓存查询 CLI

用法:
  # 检查缓存覆盖率
  python3 cache/cache_lookup.py --task-id Q01 --satellite SCS-01-01 \\
      --start 2026-06-01 --end 2026-06-10 --check-only

  # 聚合并输出虚拟 raw_result (命中时)
  python3 cache/cache_lookup.py --task-id Q01 --satellite SCS-01-01 \\
      --start 2026-06-01 --end 2026-06-10

  # 同时写入文件
  python3 cache/cache_lookup.py --task-id Q01 --satellite SCS-01-01 \\
      --start 2026-06-01 --end 2026-06-10 --output /path/to/result.json

退出码:
  0 — 完全命中 (覆盖率 ≥ 95%)，已输出聚合结果
  1 — 部分命中 (覆盖率 ≥ 80%)，输出覆盖率信息
  2 — 未命中 (覆盖率 < 80%)
  3 — 参数错误
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

# Ensure gande_v2 is on sys.path for cache imports
_GANDE_V2 = Path(__file__).resolve().parent.parent
if str(_GANDE_V2) not in sys.path:
    sys.path.insert(0, str(_GANDE_V2))

from cache import init_db, aggregate_snapshots, check_cache_coverage


def main():
    parser = argparse.ArgumentParser(description="卫星健康缓存查询")
    parser.add_argument("--task-id", required=True, help="诊断任务ID (Q01~Q19)")
    parser.add_argument("--satellite", required=True, help="卫星ID (SCS-01-01)")
    parser.add_argument("--start", required=True, help="开始日期 YYYY-MM-DD")
    parser.add_argument("--end", required=True, help="结束日期 YYYY-MM-DD")
    parser.add_argument("--check-only", action="store_true", help="仅检查覆盖率，不聚合")
    parser.add_argument("--output", "-o", help="输出文件路径（默认 stdout）")
    args = parser.parse_args()

    # Validate dates
    try:
        datetime.strptime(args.start, "%Y-%m-%d")
        datetime.strptime(args.end, "%Y-%m-%d")
    except ValueError:
        print(json.dumps({"error": "日期格式错误，需为 YYYY-MM-DD"}, ensure_ascii=False))
        sys.exit(3)

    # Init DB
    init_db()

    # Check coverage
    coverage = check_cache_coverage(
        args.task_id, args.satellite, args.start, args.end
    )

    if args.check_only:
        print(json.dumps(coverage, ensure_ascii=False, indent=2))
        if coverage["fully_cached"]:
            sys.exit(0)
        elif coverage["partially_cached"]:
            sys.exit(1)
        else:
            sys.exit(2)

    # Aggregate
    result = aggregate_snapshots(
        args.task_id, args.satellite, args.start, args.end
    )

    if result is None:
        print(json.dumps({
            "status": "miss",
            "message": f"日期范围 {args.start}~{args.end} 无缓存",
            **coverage,
        }, ensure_ascii=False))
        sys.exit(2)

    # Add coverage info to result
    result["meta"]["cache_info"]["coverage"] = coverage

    output_json = json.dumps(result, ensure_ascii=False, indent=2)

    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(output_json, encoding="utf-8")
        print(f"[cache] ✅ 缓存命中 → {args.output}")
        print(f"[cache]    覆盖率: {coverage['hit_rate']:.0%} "
              f"({coverage['hit_days']}/{coverage['expected_days']} 天)")
    else:
        print(output_json)

    if coverage["fully_cached"]:
        sys.exit(0)
    else:
        sys.exit(1)


if __name__ == "__main__":
    main()
