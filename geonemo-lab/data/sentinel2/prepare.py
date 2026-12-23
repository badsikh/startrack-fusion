"""Fetch a small, real 10-band Sentinel-2 L2A window for the Clay demonstration.

Run with Python 3.12, numpy, rasterio and Pillow. No AWS credentials required.
Contains modified Copernicus Sentinel data 2021. See metadata.json for provenance.
"""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import time
from urllib.request import urlopen

import numpy as np
from PIL import Image
import rasterio
from rasterio.enums import Resampling
from rasterio.transform import Affine
from rasterio.warp import transform, transform_bounds
from rasterio.windows import Window, bounds

ROOT = Path(__file__).resolve().parent
ITEM = "S2B_11SLT_20210826_0_L2A"
STAC = f"https://earth-search.aws.element84.com/v1/collections/sentinel-2-l2a/items/{ITEM}"
BANDS = ["B02", "B03", "B04", "B05", "B06", "B07", "B08", "B8A", "B11", "B12"]
ASSETS = [
    "blue",
    "green",
    "red",
    "rededge1",
    "rededge2",
    "rededge3",
    "nir",
    "nir08",
    "swir16",
    "swir22",
]
ROW, COL, SIDE, SIZE = 6144, 8192, 1024, 256
EPSG = 32611
GRID = Affine(10, 0, 300000, 0, -10, 3800040)


def save_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def fetch_band(asset):
    """Read just the intersecting TIFF blocks, preserving the original L2A DNs."""
    pixel = int(asset["raster:bands"][0]["spatial_resolution"])
    scale = pixel // 10
    url = asset["href"]
    if not url.startswith("https://sentinel-cogs.s3.us-west-2.amazonaws.com/"):
        raise ValueError(f"Unexpected COG source: {url}")
    if pixel not in (10, 20):
        raise ValueError(f"Unexpected resolution: {pixel} m")
    window = Window(COL // scale, ROW // scale, SIDE // scale, SIDE // scale)
    for attempt in range(3):
        try:
            with (
                rasterio.Env(
                    GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
                    CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif",
                    GDAL_HTTP_CONNECTTIMEOUT="12",
                    GDAL_HTTP_TIMEOUT="45",
                    GDAL_HTTP_MAX_RETRY="2",
                    GDAL_HTTP_RETRY_DELAY="1",
                    GDAL_HTTP_MULTIRANGE="SERIAL",
                ),
                rasterio.open(url) as src,
            ):
                if src.crs.to_epsg() != EPSG or src.transform != GRID * Affine.scale(scale):
                    raise ValueError(f"Incompatible grid: {src.transform}")
                array = src.read(
                    1, window=window, out_shape=(SIDE, SIDE), resampling=Resampling.nearest
                )
                print(f"{Path(url).name} {pixel}m [{array.min()}, {array.max()}]", flush=True)
                if array.shape != (SIDE, SIDE) or not array.any():
                    raise ValueError(f"Incomplete {url}")
                return array
        except rasterio.errors.RasterioError:
            if attempt == 2:
                raise
            time.sleep(2**attempt)


def main():
    path = ROOT / "source.json"
    if not path.exists() or json.loads(path.read_text()).get("id") != ITEM:
        with urlopen(STAC, timeout=30) as f:
            save_json(path, json.load(f))
    item = json.loads(path.read_text())
    props = item["properties"]
    assets = item["assets"]
    if item["id"] != ITEM or props["s2:processing_baseline"] != "03.01":
        raise ValueError("This example is pinned to the original pre-offset L2A product")
    for band, key in zip(BANDS, ASSETS, strict=True):
        a = assets[key]
        info = a["raster:bands"][0]
        if (
            not a["href"].endswith("/" + band + ".tif")
            or info.get("offset", 0) != 0
            or info["scale"] != 0.0001
        ):
            raise ValueError(f"Unexpected source or reflectance scale: {key}")
    with ThreadPoolExecutor(6) as pool:
        *channels, scl = pool.map(fetch_band, [assets[k] for k in ASSETS + ["scl"]])
    scene = np.stack(channels)
    if np.any(scl == 0) or np.any(np.all(scene == 0, axis=0)):
        raise ValueError("Uncovered pixels in the selected area")
    if scene.dtype != np.uint16:
        raise ValueError("Expected original uint16 BOA × 10000")
    previews = ROOT / "previews"
    previews.mkdir(exist_ok=True)
    records, chips = [], []
    overview = Image.new("RGB", (SIDE, SIDE))
    for y in range(0, SIDE, SIZE):
        for x in range(0, SIDE, SIZE):
            r, c = y + ROW, x + COL
            chip_id = f"{ITEM}_r{r}_c{c}"
            window = Window(c, r, SIZE, SIZE)
            dutm = bounds(window, GRID)
            bbox = transform_bounds(EPSG, 4326, *dutm)
            east, north = GRID * (c + SIZE / 2, r + SIZE / 2)
            lon, lat = transform(EPSG, 4326, [east], [north])
            chip = scene[:, y : y + SIZE, x : x + SIZE]
            chips.append(chip)
            mask = scl[y : y + SIZE, x : x + SIZE]
            rgb = np.moveaxis(chip[[2, 1, 0]], 0, -1).astype(np.float32)
            preview = previews / f"{chip_id}.png"
            visual = Image.fromarray((255 * np.clip(rgb / 2800, 0, 1) ** 0.70).astype("uint8"))
            visual.save(preview)
            overview.paste(visual, (x, y))
            records.append(
                dict(
                    id=chip_id,
                    lat=lat[0],
                    lon=lon[0],
                    datetime=props["datetime"],
                    row=r,
                    col=c,
                    epsg=EPSG,
                    bbox=list(bbox),
                    bbox_utm=list(dutm),
                    source=ITEM,
                    preview=f"data/sentinel2/previews/{preview.name}",
                    zero_dn_pixel_fraction=float(np.any(chip == 0, axis=0).mean()),
                    cloud_shadow_fraction=float(np.isin(mask, [3, 8, 9, 10]).mean()),
                    water_fraction=float((mask == 6).mean()),
                    sha256=hashlib.sha256(chip.tobytes()).hexdigest(),
                )
            )
    if len(set(r["sha256"] for r in records)) != len(records):
        raise ValueError("Duplicate image chip")
    output = np.stack(chips)
    overview.save(ROOT / "overview.png")
    np.save(ROOT / "chips.npy", output, allow_pickle=False)
    save_json(ROOT / "chips.json", records)
    save_json(
        ROOT / "metadata.json",
        dict(
            credit="Contains modified Copernicus Sentinel data 2021",
            terms="https://dataspace.copernicus.eu/terms-and-conditions",
            stac=STAC,
            source=ITEM,
            product_uri=props["s2:product_uri"],
            processing_baseline=props["s2:processing_baseline"],
            datetime=props["datetime"],
            scene_cloud_cover_percent=props["eo:cloud_cover"],
            location="Ports of Los Angeles and Long Beach, CA",
            bands=BANDS,
            raster="chips.npy",
            shape=list(output.shape),
            dtype=str(output.dtype),
            scale=0.0001,
            description="Sentinel-2 L2A surface reflectance multiplied by 10000. No offset. Native 20m bands upsampled by nearest neighbor to a 10m grid. SCL is for QA, not model input. Isolated bands with zero DN are preserved and counted in zero_dn_pixel_fraction. No pixels with SCL zero or all model bands zero.",
            bbox_order="WGS84 [west,south,east,north] in degrees; bbox_utm is EPSG:32611 in metres",
            center="WGS84 degrees, pixel-grid center of chip",
            gsd_metres=10,
            preview="RGB = B04,B03,B02, clipped at 2800 and raised to 0.70",
            sha256=hashlib.sha256((ROOT / "chips.npy").read_bytes()).hexdigest(),
        ),
    )
    print(
        "Saved",
        output.shape,
        output.dtype,
        "max cloud/shadow fraction",
        max(r["cloud_shadow_fraction"] for r in records),
    )


if __name__ == "__main__":
    main()
