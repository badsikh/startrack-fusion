"""Loopback-only, read-only GeoNeMo MCP server for the published Clay chip index.

GeoNeMo's own MCP tool handlers and response models are used without a patched
checkout. The client_factory points to an immutable local NumPy backend instead
of the production HTTP, PostgreSQL and Milvus services.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
from pathlib import Path

import numpy as np
import uvicorn
from geonemo.client import catalog as cat
from geonemo.client import retrieval as ret
from geonemo.mcp.catalog import SkillCatalog
from geonemo.mcp.scope import ToolScope
from geonemo.mcp.server import create_server
from mcp.server.mcpserver.exceptions import ToolError
from starlette.responses import JSONResponse
from starlette.routing import Route
from viewer import add_viewer

ROOT = Path(__file__).resolve().parents[1]
CORPUS, SPACE, PROFILE = "s2-clay", "clay-v15-s2", "clay-cosine"
TOOLS = frozenset(
    {
        "catalog_list_collections",
        "catalog_search",
        "catalog_get_record",
        "retrieval_list_corpora",
        "retrieval_list_artifacts",
        "retrieval_contracts",
        "retrieval_search",
    }
)


def _check_corpus(name):
    if name != CORPUS:
        raise ToolError("Unknown or out-of-scope collection/corpus.")


def _page(rows, cursor, limit):
    if not 1 <= limit <= 500 or (cursor is not None and not re.fullmatch(r"[0-9]{1,10}", cursor)):
        raise ToolError("Expected a page size of 1–500 and a cursor from the previous page.")
    start = int(cursor or 0)
    end = start + limit
    return rows[start:end], str(end) if end < len(rows) else None


class ChipIndex:
    def __init__(self, folder: Path):
        raw = (folder / "chips.json").read_bytes()
        chips = json.loads(raw)
        manifest = folder / "inference.json"
        with (folder / "vectors.npy").open("rb") as stream:
            if manifest.is_file():
                # Reject a mixed generation if the producer is still replacing files.
                run = json.loads(manifest.read_bytes())
                if (
                    hashlib.sha256(raw).hexdigest() != run["metadata_sha256"]
                    or hashlib.file_digest(stream, "sha256").hexdigest() != run["vectors_sha256"]
                ):
                    raise ValueError("Metadata and vectors do not match the inference manifest.")
                stream.seek(0)
            vectors = np.load(stream, allow_pickle=False)
        if not isinstance(chips, list) or not chips or vectors.shape != (len(chips), 1024):
            raise ValueError("Expected a nonempty chip list and a matching N × 1024 matrix.")
        vectors = np.ascontiguousarray(vectors, dtype="<f4")
        norms = np.linalg.norm(vectors.astype(np.float64), axis=1, keepdims=True)
        if not np.isfinite(norms).all() or (norms == 0).any():
            raise ValueError("Non-finite or zero vector in the index.")
        self.raw = vectors
        self.raw.flags.writeable = False
        self.unit = vectors / norms
        self.unit.flags.writeable = False
        digest = hashlib.sha256(raw)
        digest.update(vectors)
        self.revision = digest.hexdigest()
        self.records = {}
        self.positions = {}
        self.members = []
        for i, chip in enumerate(chips):
            key = chip["id"]
            if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}", key) or key in self.positions:
                raise ValueError("Each chip needs a unique GeoNeMo-compatible artifact ID.")
            lat, lon = float(chip["lat"]), float(chip["lon"])
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise ValueError("Invalid chip center.")
            preview = Path(chip["preview"])
            if preview.is_absolute() or ".." in preview.parts:
                raise ValueError("Preview must be a relative path within the lab.")
            metadata = dict(
                id=key,
                lat=lat,
                lon=lon,
                datetime=chip["datetime"],
                preview=str(preview),
                sensor="Sentinel-2",
                filename=preview.name,
            )
            for name in ("row", "col", "source", "bbox", "water_fraction", "cloud_shadow_fraction"):
                if name in chip:
                    metadata[name] = chip[name]
            if "source" in chip:
                metadata["scene_id"] = chip["source"]
            record = cat.CatalogRecord(
                id=key,
                collection=CORPUS,
                source_uri=f"catalog://{CORPUS}/{key}",
                text=f"Sentinel-2 {key} {chip['datetime']}",
                metadata=metadata,
                geometry={"type": "Point", "coordinates": [lon, lat]},
                acquired_at=chip["datetime"],
            )
            self.records[key] = record
            self.positions[key] = i
            self.members.append(
                ret.RetrievalArtifactSummary(
                    artifact_id=key,
                    representation_id=key,
                    space_id=SPACE,
                    recipe_id=SPACE,
                    source=ret.RetrievalSource(
                        authority="catalog",
                        source_id=json.dumps([CORPUS, key]),
                        revision=self.revision,
                        media_type="image/tiff",
                    ),
                    locator=dict(
                        metadata, center_lat=lat, center_lon=lon, sensing_time=chip["datetime"]
                    ),
                    vector_digest=hashlib.sha256(vectors[i]).hexdigest(),
                    dtype="float32",
                    dimension=1024,
                    origin="external",
                    producer=ret.ProducerProvenance(
                        producer="Clay",
                        producer_revision="v1.5",
                        dataset_revision=self.revision,
                    ),
                )
            )

    def list_collections(self):
        return [cat.CollectionInfo(name=CORPUS, record_count=len(self.members))]

    def get_record(self, collection, record_id):
        _check_corpus(collection)
        return self.records.get(record_id)

    def search_page(self, request: cat.CatalogSearchRequest):
        _check_corpus(request.collection)
        if any(isinstance(v, (list, dict)) for v in request.filters.values()):
            raise ToolError("This local collection supports only exact scalar filters.")
        rows = []
        for record in self.records.values():
            if any(record.metadata.get(k) != v for k, v in request.filters.items()):
                continue
            if request.exact_filename:
                if record.metadata["filename"] != request.exact_filename:
                    continue
            elif request.text and request.text.casefold() not in record.text.casefold():
                continue
            if request.bbox:
                w, s, e, n = request.bbox
                lon, lat = record.geometry["coordinates"]
                if not (s <= lat <= n and (w <= lon <= e if w <= e else lon >= w or lon <= e)):
                    continue
            if request.when_from and record.acquired_at < request.when_from:
                continue
            if request.when_to and record.acquired_at > request.when_to:
                continue
            rows.append(record)
        page, cursor = _page(rows, request.cursor, request.limit)
        return cat.CatalogSearchPageResponse(
            items=tuple(cat.CatalogHit(**r.model_dump(exclude={"acquired_at"})) for r in page),
            next_cursor=cursor,
            total=len(rows),
        )

    def contracts(self):
        return ret.RetrievalContracts(
            spaces=[
                dict(
                    id=SPACE,
                    dimension=1024,
                    model="Clay v1.5 Sentinel-2",
                    dtype="float32",
                    metric="COSINE",
                    query_types=["artifact"],
                )
            ],
            recipes=[dict(id=SPACE, space_id=SPACE)],
            profiles=[dict(id=PROFILE, spaces=[SPACE], score_kind="similarity")],
            datasets=[CORPUS],
        )

    def corpora(self, *, after=None, limit=50, source_key=None):
        if source_key is not None:
            raise ToolError("Source-key filters are unavailable in the local index.")
        count = len(self.members)
        view = ret.CorpusView(
            id=CORPUS,
            maintained=False,
            automatic=False,
            revision=1,
            manifest_id=self.revision,
            source_watermark=None,
            counts={"vectors": count, "searchable_vectors": count},
        )
        items, cursor = _page([view], after, limit)
        return ret.RetrievalCorpusPage(items=items, next_after=cursor)

    def artifacts(self, corpus_id, *, source_key=None, after=None, limit=50):
        _check_corpus(corpus_id)
        if source_key is not None:
            raise ToolError("Source-key filters are unavailable in the local index.")
        items, cursor = _page(self.members, after, limit)
        return ret.RetrievalArtifactPage(items=items, next_after=cursor)

    def search(self, request: ret.RetrievalSearch):
        _check_corpus(request.corpus_id)
        if request.profile_id != PROFILE or set(request.queries) != {SPACE}:
            raise ToolError("Select the profile and space from retrieval_contracts.")
        if request.filters or request.snapshot_id is not None:
            raise ToolError("This immutable local index does not support filters or snapshots.")
        query = request.queries[SPACE]
        if query.kind != "artifact" or query.artifact_id not in self.positions:
            raise ToolError("Use an existing artifact_id from retrieval_list_artifacts.")
        scores = np.clip(self.unit @ self.unit[self.positions[query.artifact_id]], -1, 1)
        order = np.argsort(-scores, kind="stable")[: request.limit]
        rows = []
        for rank, pos in enumerate(order, start=1):
            artifact = self.members[pos]
            match = ret.RetrievalMatch(
                artifact_id=artifact.artifact_id,
                representation_id=artifact.representation_id,
                source=artifact.source,
                space_id=SPACE,
                locator=artifact.locator,
                rank=rank,
                score=float(scores[pos]),
                origin=artifact.origin,
                producer=artifact.producer,
            )
            # GeoNeMo distinguishes a fused rank score from the raw per-space similarity.
            rows.append(
                ret.RetrievalItem(id=artifact.artifact_id, score=1 / (60 + rank), matches=[match])
            )
        return ret.RetrievalResult(
            items=rows,
            profile_id=PROFILE,
            manifest_id=self.revision,
            snapshot_id=None,
            historical=False,
            membership_revision=1,
            source_watermark=None,
            coverage={"vectors": len(scores), "searchable_vectors": len(scores)},
            partial=False,
            truncated=len(scores) > request.limit,
            fusion="reciprocal_rank_fusion",
        )


class LocalClient:
    def __init__(self, index):
        self.catalog = self.retrieval = index

    def close(self):
        pass  # immutable in-memory index shared by all requests


async def build_app(folder: Path, port=8201):
    index = ChipIndex(folder)
    skills = SkillCatalog.load(ROOT / "vendor/GeoNeMo/skills/skills")
    scope = ToolScope(
        services_endpoint="http://127.0.0.1",
        allowed_collections={CORPUS},
        allowed_datasets={CORPUS},
        allowed_tools=TOOLS,
    )
    server = create_server(scope=scope, catalog=skills, client_factory=lambda: LocalClient(index))
    for tool in await server.list_tools():
        if tool.name not in TOOLS:
            server.remove_tool(tool.name)
    if {t.name for t in await server.list_tools()} != TOOLS:
        raise RuntimeError("The installed GeoNeMo version does not provide all required tools.")
    app = server.streamable_http_app(
        stateless_http=True, json_response=True, max_request_body_size=1024 * 1024
    )

    async def readiness(_request):
        return JSONResponse(
            {
                "status": "ready",
                "tool_count": len(TOOLS),
                "skill_count": len(skills.skills),
                "skills_digest": skills.digest,
                "corpus": CORPUS,
                "chips": len(index.members),
                "dimension": 1024,
                "index_revision": index.revision,
                "backend": "numpy-exact-cosine",
            }
        )

    # The upstream readiness route counts every installed tool, including removed tools.
    app.routes.insert(0, Route("/readyz", readiness, methods=["GET"]))
    add_viewer(app, ROOT, folder, port, index)
    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8201)
    parser.add_argument("--data", type=Path, default=ROOT / "outputs")
    args = parser.parse_args()
    uvicorn.run(
        asyncio.run(build_app(args.data, args.port)),
        host="127.0.0.1",
        port=args.port,
        access_log=False,
    )
