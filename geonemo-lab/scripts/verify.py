"""Validate the actual A2 artifacts and cross-check each B1 ranking independently."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import sys

import numpy as np

from ask import DEFAULT, REQUIRED

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "vendor/GeoNeMo"))
from packs.clay import profile  # noqa: E402

OUTPUT = ROOT / "outputs"
DATA = ROOT / "data/sentinel2"


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def validate_files():
    provenance = json.loads((OUTPUT / "inference.json").read_text())
    meta = json.loads((DATA / "metadata.json").read_text())
    rows = json.loads((OUTPUT / "chips.json").read_text())
    assert provenance["checkpoint_sha256"] == profile.CHECKPOINT_SHA256
    assert provenance["space_id"] == profile.SPACE_ID
    assert provenance["input_sha256"] == meta["sha256"] == sha(DATA / "chips.npy")
    assert provenance["metadata_sha256"] == sha(DATA / "chips.json") == sha(OUTPUT / "chips.json")
    assert provenance["vectors_sha256"] == sha(OUTPUT / "vectors.npy")
    assert meta["bands"] == list(profile.BANDS)
    chips = np.load(DATA / "chips.npy", allow_pickle=False, mmap_mode="r")
    vectors = np.load(OUTPUT / "vectors.npy", allow_pickle=False)
    assert chips.shape == (16, 10, 256, 256) and vectors.shape == (len(rows), 1024) == (16, 1024)
    assert vectors.dtype == np.float32 and np.all(np.isfinite(vectors))
    assert np.all(np.linalg.norm(vectors, axis=1) > 0)
    assert np.unique(vectors, axis=0).shape[0] == len(rows)
    for i, row in enumerate(rows):
        assert hashlib.sha256(chips[i].tobytes()).hexdigest() == row["sha256"]
        assert row["preview"] == "data/sentinel2/previews/" + row["id"] + ".png"
        assert (ROOT / row["preview"]).is_file()
    print(
        "A2 verified:",
        vectors.shape,
        vectors.dtype,
        provenance["device"],
        "SHA-256",
        provenance["vectors_sha256"],
    )
    return rows, vectors.astype(np.float64)


def read(url, question=None):
    req = (
        Request(url)
        if question is None
        else Request(
            url,
            data=json.dumps({"question": question}).encode(),
            headers={"Content-Type": "application/json"},
        )
    )
    with urlopen(req, timeout=30) as response:
        return json.load(response)


def verify_mcp(rows, vectors, port):
    url = f"http://127.0.0.1:{port}"
    status = read(url + "/readyz")
    assert status["chips"] == len(rows) and status["dimension"] == 1024
    assert status["tool_count"] == len(REQUIRED)
    assert read(url + "/demo/chips.json") == rows
    matrix = vectors @ vectors.T
    norms = np.sqrt(np.diag(matrix))
    matrix /= np.outer(norms, norms)
    np.fill_diagonal(matrix, -np.inf)
    for i, row in enumerate(rows):
        exported = read(url + f"/demo/vector/{i + 1}")
        assert exported["id"] == row["id"] and exported["no"] == i + 1
        raw = np.asarray(exported["vector"], dtype="<f4")
        assert raw.shape == (1024,) and np.array_equal(raw, vectors[i])
        assert hashlib.sha256(raw.tobytes()).hexdigest() == exported["sha256_f32le"]
        if i == 5:
            (OUTPUT / "example-vector.json").write_text(json.dumps(exported, indent=2) + "\n")
        query = f"找出和第{i + 1}张最相似的15张图"
        result = read(url + "/demo/ask", query)
        assert result["revision"] == status["index_revision"]
        assert set(result["tools"]) == REQUIRED
        assert result["query"]["id"] == row["id"]
        order = np.argsort(-matrix[i], kind="stable")[: len(rows) - 1]
        assert [r["id"] for r in result["matches"]] == [rows[k]["id"] for k in order]
        for k, r in zip(order, result["matches"], strict=True):
            assert math.isclose(r["score"], matrix[i, k], abs_tol=1e-10)
            assert r["no"] == k + 1 and r["preview"] == rows[k]["preview"]
    for q in ("第17张最像哪张", "找出与第1张最相似的16张影像", "第3张有几艘船？"):
        try:
            read(url + "/demo/ask", q)
        except HTTPError as e:
            assert e.code == 400
        else:
            raise AssertionError(f"Unexpected success: {q}")
    sample = read(url + "/demo/ask", DEFAULT)
    assert len(sample["matches"]) == 3 and sample["query"]["no"] == 6
    (OUTPUT / "example.json").write_text(json.dumps(sample, ensure_ascii=False, indent=2) + "\n")
    print(
        f"B1 verified: {len(rows)} references × {len(rows) - 1} neighbors, {len(REQUIRED)} tools, 3 negative tests."
    )
    print(sample["answer"])


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Do not disable assertions when verifying the lab")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files-only", action="store_true")
    parser.add_argument("--port", default=8201, type=int)
    args = parser.parse_args()
    rows, vectors = validate_files()
    if not args.files_only:
        verify_mcp(rows, vectors, args.port)
