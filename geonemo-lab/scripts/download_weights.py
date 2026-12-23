"""Download the complete Clay archive. Validate it before any deserialization."""

import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "vendor/GeoNeMo"))
from packs.clay.profile import CHECKPOINT_SHA256  # noqa: E402

WEIGHTS = ROOT / "weights"
OUT = WEIGHTS / "clay-v1.5.ckpt"
SOURCES = {
    "modelscope": "https://www.modelscope.cn/models/VoyagerX/Clay/resolve/master/v1.5/clay-v1.5.ckpt",
    "huggingface": "https://huggingface.co/made-with-clay/Clay/resolve/70200ebcccdf67bf2a0cb9984c77ddee26c10ed2/v1.5/clay-v1.5.ckpt",
}


def verify(path):
    if path.stat().st_size != 5158764629:
        raise ValueError("Clay archive is incomplete")
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != CHECKPOINT_SHA256:
            raise ValueError("Clay archive does not match the NVIDIA SHA-256")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=SOURCES, default="modelscope")
    args = parser.parse_args()
    os.umask(0o077)
    WEIGHTS.mkdir(exist_ok=True)
    if OUT.exists():
        verify(OUT)
        print("Verified local Clay v1.5 archive")
        return
    part = WEIGHTS / f"clay-{args.source}.ckpt"
    subprocess.run(
        [
            "aria2c",
            "--file-allocation=none",
            "--auto-file-renaming=false",
            "--continue=true",
            "-d",
            str(WEIGHTS),
            "-o",
            part.name,
            "--checksum=sha-256=" + CHECKPOINT_SHA256,
            "--max-tries=10",
            "--retry-wait=4",
            "--connect-timeout=14",
            "--timeout=35",
            "-s",
            "12",
            "-x",
            "12",
            "-k",
            "4M",
            "--summary-interval=15",
            SOURCES[args.source],
        ],
        check=True,
    )
    verify(part)
    part.replace(OUT)
    print("Verified Clay v1.5", CHECKPOINT_SHA256)


if __name__ == "__main__":
    main()
