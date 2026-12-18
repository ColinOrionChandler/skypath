"""FastAPI app serving the finder-chart page and a small JSON API.

Run locally with:  uvicorn skypath.web.app:app --port 8050
"""

from __future__ import annotations

import math
import pathlib
from datetime import datetime

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from skypath import fieldsearch, horizons, stars

STATIC = pathlib.Path(__file__).parent / "static"

app = FastAPI(title="SkyView", docs_url="/api/docs")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


def _parse_time(value: str, label: str) -> datetime:
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(value.strip(), fmt)
        except ValueError:
            continue
    raise HTTPException(422, f"{label} must look like 'YYYY-MM-DD HH:MM' (UTC); got {value!r}")


def _clean(value):
    """JSON has no NaN; send null instead."""
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if hasattr(value, "item"):
        return _clean(value.item())
    try:
        import pandas as pd

        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return value


def _records(frame) -> list[dict]:
    return [{k: _clean(v) for k, v in row.items()} for row in frame.to_dict("records")]


@app.get("/healthz", include_in_schema=False)
def healthz():
    """Liveness only: does not call Horizons, Gaia or SkyBoT."""
    return {"ok": True}


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/ephemeris")
def ephemeris(
    target: str | None = Query(None, description="Designation, e.g. 3I, 73P-C, P/2020 MK4, 433"),
    record: str | None = Query(None, description="Horizons record number from a candidate list"),
    obs: str = Query("500", description="MPC observatory code"),
    start: str = Query(..., description="UTC, YYYY-MM-DD HH:MM"),
    stop: str = Query(..., description="UTC, YYYY-MM-DD HH:MM"),
    step: str = Query("5m"),
    check_stars: bool = Query(True, description="Look up bright Gaia stars along the track"),
    star_mag: float = Query(stars.DEFAULT_MAG_LIMIT, description="Flag Gaia stars brighter than this G"),
    star_radius: float = Query(stars.DEFAULT_RADIUS_ARCSEC, description="Mask radius (arcsec) for a star at the limit"),
):
    if not target and not record:
        raise HTTPException(422, "give a target or a record number")
    t0, t1 = _parse_time(start, "start"), _parse_time(stop, "stop")

    try:
        if record:
            track = horizons.ephemeris_by_record(record, obs, t0, t1, step)
        else:
            track = horizons.ephemeris(target, obs, t0, t1, step)
    except horizons.AmbiguousTarget as exc:
        return JSONResponse(
            status_code=409,
            content={
                "error": "ambiguous",
                "message": str(exc),
                "candidates": [
                    {
                        "record": c.record,
                        "epoch_year": c.epoch_year,
                        "designation": c.designation,
                        "primary_desig": c.primary_desig,
                        "name": c.name,
                    }
                    for c in exc.candidates
                ],
            },
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    body = {
        "target": target or record,
        "targetname": track.attrs.get("targetname"),
        "obs": obs,
        "points": _records(track),
        "stars": [],
        "conflicts": [],
        "windows": [],
        "star_settings": None,
    }

    if check_stars and len(track):
        margin = stars.mask_radius_arcsec(-30.0, star_mag, star_radius).item() + float(
            track["smaa_arcsec"].fillna(0).max()
        )
        try:
            centre, width, height = stars.track_box(track, margin)
            bright = stars.query_bright_stars(centre, width, height, star_mag)
        except ValueError as exc:
            body["star_error"] = str(exc)
        else:
            conflicts = stars.find_conflicts(track, bright, star_mag, star_radius)
            body["stars"] = _records(bright)
            body["conflicts"] = _records(conflicts)
            body["windows"] = [
                {k: _clean(v) for k, v in w.items()} for w in stars.conflict_windows(conflicts)
            ]
            body["star_settings"] = {
                "catalog": "Gaia DR3 (ESA Gaia archive; CfA VizieR mirror fallback)",
                "mag_limit_G": star_mag,
                "radius_arcsec": star_radius,
            }

    return body


@app.get("/api/field")
def field(
    ra: float = Query(..., description="deg"),
    dec: float = Query(..., description="deg"),
    radius: float = Query(10.0, description="arcmin"),
    time: str = Query(..., description="UTC, YYYY-MM-DD HH:MM"),
    obs: str = Query("500"),
):
    when = _parse_time(time, "time")
    try:
        found = fieldsearch.cone_search(ra, dec, radius, when, obs)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"objects": _records(found)}
