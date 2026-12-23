"""Encode real Sentinel-2 L2A chips with GeoNeMo's pinned Clay v1.5 encoder."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data/sentinel2"
OUTPUT = ROOT / "outputs"
WEIGHTS = ROOT / "weights/clay-v1.5.ckpt"
sys.path[:0] = [str(ROOT / "vendor/GeoNeMo"), str(ROOT / "vendor/clay")]

from packs.clay import profile  # noqa: E402
from packs.clay.encoder import ClayEncoder  # noqa: E402


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inputs():
    # Copy-on-write mapping keeps the source immutable and gives torch writable views.
    source = json.loads((DATA / "metadata.json").read_bytes())
    if source["bands"] != list(profile.BANDS) or source["sha256"] != digest(DATA / "chips.npy"):
        raise ValueError("Unexpected Sentinel-2 input digest or band order")
    pixels = np.load(DATA / "chips.npy", mmap_mode="c", allow_pickle=False)
    metadata = (DATA / "chips.json").read_bytes()
    rows = json.loads(metadata)
    if not isinstance(rows, list) or not rows:
        raise ValueError("chips.json must be a nonempty list")
    if len({row["id"] for row in rows}) != len(rows):
        raise ValueError("Duplicate chip IDs")
    if pixels.shape != (len(rows), len(profile.BANDS), profile.SIZE, profile.SIZE):
        raise ValueError(
            f"Unexpected chip dimensions or metadata count: {pixels.shape}, {len(rows)}"
        )
    for chip, row in zip(pixels, rows, strict=True):
        if hashlib.sha256(chip.tobytes()).hexdigest() != row["sha256"]:
            raise ValueError("Metadata and pixel order differ")
    times = np.stack([profile.encode_time(datetime.fromisoformat(r["datetime"])) for r in rows])
    locations = np.stack([profile.encode_location(r["lat"], r["lon"]) for r in rows])
    return pixels, times, locations, metadata


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", default="cpu", help="cpu (default), or e.g. cuda:0")
    parser.add_argument("--threads", type=int, default=4, help="PyTorch CPU thread limit")
    parser.add_argument(
        "--batch-size", type=int, choices=range(1, profile.MAX_BATCH + 1), default=2
    )
    args = parser.parse_args()
    if args.threads < 1:
        parser.error("--threads must be positive")
    pixels, times, locations, metadata = inputs()
    if not WEIGHTS.is_file():
        parser.error(f"Missing official Clay checkpoint: {WEIGHTS}")

    import torch

    torch.set_num_threads(args.threads)
    device = torch.device(args.device)
    if device.type not in {"cpu", "cuda"}:
        parser.error("Choose cpu or a CUDA device")
    if device.type == "cuda" and not torch.cuda.is_available():
        parser.error("CUDA is unavailable in the current Python environment")

    start = perf_counter()
    print(f"Checking Clay checkpoint and loading on {device}", flush=True)
    # Upstream verifies the SHA-256 against profile.CHECKPOINT_SHA256 before
    # weights_only / mmap loading, and strictly matches every encoder tensor.
    encoder = ClayEncoder(WEIGHTS, device=str(device))
    loaded = perf_counter()
    vectors = np.empty((len(pixels), profile.DIMENSION), dtype=np.float32)
    for first in range(0, len(pixels), args.batch_size):
        last = min(first + args.batch_size, len(pixels))
        vectors[first:last] = encoder.encode(
            np.ascontiguousarray(pixels[first:last], dtype=np.float32),
            times[first:last],
            locations[first:last],
        )
        print(f"Encoded {last}/{len(pixels)} chips", flush=True)
    finished = perf_counter()
    norms = np.linalg.norm(vectors, axis=1)
    if not np.isfinite(norms).all() or np.any(norms == 0):
        raise RuntimeError("Clay produced invalid or zero vectors")

    OUTPUT.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=OUTPUT) as tmp:
        stage = Path(tmp)
        np.save(stage / "vectors.npy", vectors, allow_pickle=False)
        (stage / "chips.json").write_bytes(metadata)
        result = {
            "created_utc": datetime.now(UTC).isoformat(),
            "geonemo_revision": (ROOT / "vendor/GeoNeMo/.lab-revision").read_text().strip(),
            "profile": profile.PROFILE,
            "space_id": profile.SPACE_ID,
            "checkpoint_sha256": profile.CHECKPOINT_SHA256,
            "checkpoint_bytes": WEIGHTS.stat().st_size,
            "input_sha256": digest(DATA / "chips.npy"),
            "metadata_sha256": hashlib.sha256(metadata).hexdigest(),
            "vectors_sha256": digest(stage / "vectors.npy"),
            "device": str(device),
            "torch_version": torch.__version__,
            "threads": torch.get_num_threads(),
            "batch_size": args.batch_size,
            "load_seconds": round(loaded - start, 3),
            "inference_seconds": round(finished - loaded, 3),
            "shape": list(vectors.shape),
            "dtype": str(vectors.dtype),
            "norm_min": float(norms.min()),
            "norm_max": float(norms.max()),
        }
        (stage / "inference.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        for name in ("vectors.npy", "chips.json", "inference.json"):
            (stage / name).replace(OUTPUT / name)
    print(f"Saved {vectors.shape} raw CLS vectors to {OUTPUT / 'vectors.npy'}")


if __name__ == "__main__":
    main()
