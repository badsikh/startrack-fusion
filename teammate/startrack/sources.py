"""Validate and index public elements. Keep each snapshot used by a conversation."""

import asyncio
import hashlib
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from sgp4.io import verify_checksum

ZONE = timezone(timedelta(hours=8))
URL = "https://celestrak.org/NORAD/elements/gp.php?INTDES=2025-100&FORMAT=TLE"
IDS = set(map(str, range(63982, 63994)))
refresh_lock = asyncio.Lock()


def read_tle(text):
    lines = [s.rstrip() for s in text.splitlines() if s.startswith(("1 ", "2 "))]
    pairs = {}
    epochs = []
    for first, second in zip(lines[::2], lines[1::2], strict=True):
        if not (
            first.startswith("1 ")
            and second.startswith("2 ")
            and first[2:7] == second[2:7]
            and len(first) == len(second) == 69
        ):
            raise ValueError("星历格式不完整")
        verify_checksum(first, second)
        ident = first[2:7]
        if ident not in IDS:
            continue
        if ident in pairs or first[9:14] != "25100":
            raise ValueError("卫星编号与发射批次不一致")
        year = 2000 + int(first[18:20])
        epoch = datetime(year, 1, 1, tzinfo=timezone.utc) + timedelta(
            days=float(first[20:32]) - 1
        )
        epochs.append(epoch.astimezone(ZONE))
        pairs[ident] = (first, second)
    if pairs.keys() != IDS:
        raise ValueError("轨道数据缺少星座成员")
    return pairs, min(epochs), max(epochs)


def snapshot(folder, text):
    _, earliest, latest = read_tle(text)
    now = datetime.now(ZONE)
    if earliest < now - timedelta(days=3) or latest > now + timedelta(hours=6):
        raise ValueError("轨道根数历元超出有效期")
    name = hashlib.sha256(text.encode()).hexdigest()[:16] + ".tle"
    filename = folder / name
    if not filename.exists():
        tmp = filename.with_suffix(".tmp")
        tmp.write_text(text)
        tmp.replace(filename)
    pointer = folder / "current.tmp"
    pointer.write_text(name)
    pointer.replace(folder / "current")


async def public_source(folder):
    async with refresh_lock:
        current, attempt = folder / "current", folder / "attempt"
        age = lambda f: time.time() - f.stat().st_mtime if f.exists() else float("inf")
        if age(current) > 12 * 3600 and age(attempt) > 3600:
            attempt.touch()
            try:
                async with httpx.AsyncClient(timeout=12) as client:
                    r = await client.get(URL)
                    r.raise_for_status()
                    snapshot(folder, r.text)
            except (ValueError, httpx.HTTPError):
                pass
        if not current.exists():
            return {"days": [], "note": "暂未取得完整的公开轨道数据。"}
        name = current.read_text()
        _, first, last = read_tle((folder / name).read_text())
        # Only include complete Beijing days within 72 h of every satellite's epoch.
        begin = (last - timedelta(days=3)).date() + timedelta(days=1)
        end = (first + timedelta(days=3)).date()
        days = [
            (begin + timedelta(days=i)).isoformat() for i in range((end - begin).days)
        ]
        return {
            "file": name,
            "days": days,
            "first": first.isoformat(),
            "last": last.isoformat(),
            "updated": datetime.fromtimestamp(
                current.stat().st_mtime, ZONE
            ).isoformat(),
            "note": (
                "最近更新失败，使用已校验的缓存。" if age(current) > 12 * 3600 else ""
            ),
        }
