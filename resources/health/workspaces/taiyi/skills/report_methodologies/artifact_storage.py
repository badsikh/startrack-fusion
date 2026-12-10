"""Shared immutable storage contract for Taiyi diagnostic report bundles."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping


MANIFEST_SCHEMA = "taiyi_artifact_manifest_v1"
SOURCE_REF_SCHEMA = "taiyi_source_ref_v1"
DEFAULT_ARCHIVE_ROOT = Path.home() / ".qwenpaw" / "satellite_output" / "diagnosis"
RUN_ID_RE = re.compile(r"\d{8}_\d{6}")
BUSINESS_ID_RE = re.compile(r"[a-z][a-z0-9_]{1,63}")

BUSINESS_NAMES = {
    "thermal_subsystem_status": "热控系统",
    "measurement_subsystem_status": "测传系统",
    "system_status_evaluate": "整星状态评估",
    "battery_balance_analysis": "蓄电池平衡分析",
}


class ArtifactStorageError(RuntimeError):
    """A report bundle cannot be safely staged or published."""


def resolve_business_name(business_id: str, business_name: str | None = None) -> str:
    """Resolve a registered business or validate an explicit specialist identity."""

    if not BUSINESS_ID_RE.fullmatch(business_id):
        raise ArtifactStorageError(f"非法业务 ID: {business_id}")
    registered_name = BUSINESS_NAMES.get(business_id)
    if registered_name is not None:
        if business_name is not None and business_name.strip() != registered_name:
            raise ArtifactStorageError(f"业务名称与已注册业务 ID 不一致: {business_id}")
        return registered_name
    if business_name is None or not business_name.strip():
        raise ArtifactStorageError(f"未知业务 ID，必须显式提供业务名称: {business_id}")
    return business_name.strip()


def new_run_id(now: datetime | None = None) -> str:
    return (now or datetime.now()).strftime("%Y%m%d_%H%M%S")


def validate_run_id(run_id: str) -> str:
    if not RUN_ID_RE.fullmatch(run_id):
        raise ArtifactStorageError("run_id 必须使用 YYYYMMDD_HHMMSS")
    return run_id


def run_date(run_id: str) -> str:
    validate_run_id(run_id)
    return f"{run_id[0:4]}-{run_id[4:6]}-{run_id[6:8]}"


def bundle_paths(
    archive_root: str | Path,
    business_id: str,
    run_id: str,
    *,
    business_name: str | None = None,
) -> tuple[Path, Path]:
    resolve_business_name(business_id, business_name)
    date_root = Path(archive_root).resolve() / business_id / run_date(run_id)
    return date_root / f".{run_id}.staging", date_root / run_id


def create_staging_bundle(
    archive_root: str | Path,
    business_id: str,
    run_id: str,
    *,
    business_name: str | None = None,
) -> tuple[Path, Path]:
    staging, final = bundle_paths(
        archive_root, business_id, run_id, business_name=business_name
    )
    if final.exists():
        raise ArtifactStorageError(f"正式运行包已存在，拒绝覆盖: {final}")
    if staging.exists():
        raise ArtifactStorageError(f"暂存运行包已存在，拒绝覆盖: {staging}")
    staging.parent.mkdir(parents=True, exist_ok=True)
    staging.mkdir()
    return staging, final


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_source_ref(raw_path: str | Path, destination: str | Path) -> Path:
    raw = Path(raw_path).resolve()
    if not raw.is_file():
        raise ArtifactStorageError(f"raw JSON 不存在: {raw}")
    target = Path(destination)
    if target.exists():
        raise ArtifactStorageError(f"来源引用已存在，拒绝覆盖: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": SOURCE_REF_SCHEMA,
        "raw_path": str(raw),
        "raw_size_bytes": raw.stat().st_size,
        "raw_sha256": sha256_file(raw),
    }
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return target


def _relative_file(bundle: Path, path: str | Path) -> tuple[Path, Path]:
    source = Path(path).resolve()
    root = bundle.resolve()
    try:
        relative = source.relative_to(root)
    except ValueError as exc:
        raise ArtifactStorageError(f"产物位于运行包之外: {source}") from exc
    if not source.is_file() or source.stat().st_size == 0:
        raise ArtifactStorageError(f"产物缺失或为空: {source}")
    return source, relative


def artifact_record(bundle: str | Path, path: str | Path, role: str) -> dict[str, Any]:
    source, relative = _relative_file(Path(bundle), path)
    return {
        "role": role,
        "path": relative.as_posix(),
        "size_bytes": source.stat().st_size,
        "sha256": sha256_file(source),
    }


def write_manifest(
    bundle: str | Path,
    *,
    business_id: str,
    run_id: str,
    artifacts: Iterable[tuple[str, str | Path]],
    template: dict[str, str],
    generator: dict[str, str],
    created_at: datetime | None = None,
    metadata: dict[str, Any] | None = None,
    report_contract: Mapping[str, Any] | None = None,
    business_name: str | None = None,
    required_roles: Iterable[str] | None = None,
) -> Path:
    root = Path(bundle).resolve()
    resolved_business_name = resolve_business_name(business_id, business_name)
    manifest_path = root / "manifest.json"
    if manifest_path.exists():
        raise ArtifactStorageError(f"manifest 已存在，拒绝覆盖: {manifest_path}")
    records = [artifact_record(root, path, role) for role, path in artifacts]
    roles = {record["role"] for record in records}
    required = (
        {"source_ref", "report_markdown", "report_pdf"}
        if required_roles is None
        else {str(role).strip() for role in required_roles}
    )
    if not required or "" in required:
        raise ArtifactStorageError("运行包必需产物角色不能为空")
    missing = sorted(required - roles)
    if missing:
        raise ArtifactStorageError("运行包缺少必需产物角色: " + "、".join(missing))
    payload: dict[str, Any] = {
        "schema_version": MANIFEST_SCHEMA,
        "business_id": business_id,
        "business_name": resolved_business_name,
        "run_id": validate_run_id(run_id),
        "status": "completed",
        "created_at": _as_local_time(created_at).isoformat(timespec="seconds"),
        "source_ref": "source_ref.json",
        "template": template,
        "generator": generator,
        "artifacts": records,
    }
    if metadata:
        payload["metadata"] = metadata
    if report_contract is not None:
        payload["report_contract"] = dict(report_contract)
    manifest_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest_path


def publish_staging_bundle(staging: str | Path, final: str | Path) -> Path:
    source = Path(staging)
    destination = Path(final)
    if not source.is_dir():
        raise ArtifactStorageError(f"暂存运行包不存在: {source}")
    if destination.exists():
        raise ArtifactStorageError(f"正式运行包已存在，拒绝覆盖: {destination}")
    manifest = source / "manifest.json"
    if not manifest.is_file() or manifest.stat().st_size == 0:
        raise ArtifactStorageError("暂存运行包缺少 manifest.json")
    source.rename(destination)
    return destination


def discard_staging_bundle(staging: str | Path) -> None:
    path = Path(staging)
    shutil.rmtree(path, ignore_errors=True)
    # A failed run must not leave a visible business/date shell that looks
    # like a published run.  Only the two directories created for this
    # staging layout are considered, and rmdir refuses non-empty paths.
    for parent in (path.parent, path.parent.parent):
        try:
            parent.rmdir()
        except OSError:
            break


def _as_local_time(value: datetime | None) -> datetime:
    timestamp = value or datetime.now().astimezone()
    if timestamp.tzinfo is None:
        return timestamp.astimezone()
    return timestamp
