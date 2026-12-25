"""FastAPI app serving the finder-chart page and a small JSON API.

Run locally with:  skyview serve   (or: uvicorn skypath.web.app:app --port 8050)
"""

from __future__ import annotations

import pathlib
from datetime import datetime

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from skypath import chart, fieldsearch, horizons, instruments, observability, stars
from skypath import plan as planmod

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


def _optional_float(value: str | None, label: str) -> float | None:
    if value is None or not value.strip():
        return None
    try:
        return float(value)
    except ValueError:
        raise ValueError(f"{label} must be a number or blank; got {value!r}") from None


class PlanQuery:
    """The query parameters shared by the JSON, CSV and chart endpoints."""

    def __init__(
        self,
        target: str | None = Query(None, description="Designation, e.g. 3I, 73P-C, P/2020 MK4, 433"),
        record: str | None = Query(None, description="Horizons record number from a candidate list"),
        obs: str = Query("500", description="MPC observatory code"),
        start: str = Query(..., description="UTC, YYYY-MM-DD HH:MM"),
        stop: str = Query(..., description="UTC, YYYY-MM-DD HH:MM"),
        step: str = Query("5m"),
        check_stars: bool = Query(True, description="Look up bright Gaia stars along the track"),
        star_mag: float = Query(stars.DEFAULT_MAG_LIMIT, description="Flag Gaia stars brighter than this G"),
        star_radius: float = Query(stars.DEFAULT_RADIUS_ARCSEC, description="Mask radius (arcsec) for a star at the limit"),
        min_alt: str = Query(str(observability.DEFAULT_MIN_ALT_DEG), description="Minimum altitude (deg); blank for no limit"),
        min_moon: str = Query(str(observability.DEFAULT_MIN_MOON_SEP_DEG), description="Minimum Moon distance (deg) while it is up; blank for no limit"),
        sky: str = Query(observability.DEFAULT_SKY, description="Brightest sky allowed: " + ", ".join(observability.SKY_LIMITS)),
        camera: str | None = Query(None, description="Camera outline: " + ", ".join([*instruments.PRESETS, "rect"])),
        cam_w: float | None = Query(None, description="Rectangle camera width (arcmin)"),
        cam_h: float | None = Query(None, description="Rectangle camera height (arcmin)"),
        cam_at: str | None = Query(None, description="Centre the camera on the target at this UTC time"),
        cam_ra: float | None = Query(None, description="Or centre it at this RA (deg)"),
        cam_dec: float | None = Query(None, description="... and Dec (deg)"),
        cam_rot: float = Query(0.0, description="Camera rotation, north through east (deg)"),
    ):
        if not target and not record:
            raise HTTPException(422, "give a target or a record number")
        self.target, self.record, self.obs, self.step = target, record, obs, step
        self.start, self.stop = _parse_time(start, "start"), _parse_time(stop, "stop")
        self.star_check = planmod.StarCheck(star_mag, star_radius) if check_stars else None
        try:
            self.constraints = observability.Constraints(_optional_float(min_alt, "min_alt"),
                                                         _optional_float(min_moon, "min_moon"), sky)
            self.camera = instruments.get(camera, cam_w, cam_h) if camera else None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        self.cam_at, self.cam_ra, self.cam_dec, self.cam_rot = cam_at, cam_ra, cam_dec, cam_rot

    def run(self):
        """(plan, camera, pointing), or a 409 JSONResponse for an ambiguous name."""
        try:
            result = planmod.plan(self.target, self.obs, self.start, self.stop, self.step, record=self.record,
                                  star_check=self.star_check, constraints=self.constraints)
        except horizons.AmbiguousTarget as exc:
            return JSONResponse(status_code=409, content={
                "error": "ambiguous",
                "message": str(exc),
                "candidates": [
                    {"record": c.record, "epoch_year": c.epoch_year, "designation": c.designation,
                     "primary_desig": c.primary_desig, "name": c.name}
                    for c in exc.candidates
                ],
            })
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

        pointing = None
        if self.camera is not None and len(result.track):
            if self.cam_ra is not None and self.cam_dec is not None:
                pointing = planmod.Pointing(self.cam_ra, self.cam_dec, self.cam_rot)
            else:
                when = self.cam_at or (
                    datetime.strptime(result.good_windows[0]["start"], "%Y-%b-%d %H:%M").strftime("%Y-%m-%d %H:%M")
                    if result.good_windows else self.start.strftime("%Y-%m-%d %H:%M"))
                try:
                    ra, dec, _ = result.position_at(when)
                except ValueError as exc:
                    raise HTTPException(422, f"cam_at: {exc}") from exc
                pointing = planmod.Pointing(ra, dec, self.cam_rot)
        return result, pointing


@app.get("/healthz", include_in_schema=False)
def healthz():
    """Liveness only: does not call Horizons, Gaia or SkyBoT."""
    return {"ok": True}


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/ephemeris")
def ephemeris(q: PlanQuery = Depends()):
    """Track, bright-star conflicts, observability and (optionally) a camera footprint."""
    out = q.run()
    if isinstance(out, JSONResponse):
        return out
    result, pointing = out
    return result.to_dict(q.camera, pointing)


@app.get("/api/ephemeris.csv")
def ephemeris_csv(q: PlanQuery = Depends()):
    """The same run as one CSV row per step."""
    out = q.run()
    if isinstance(out, JSONResponse):
        return out
    result, pointing = out
    table = result.table()
    if q.camera is not None and pointing is not None:
        cam = result.camera_check(q.camera, pointing)
        table["detector"] = cam["detector"].to_numpy()
        table["edge_arcsec"] = cam["edge_arcsec"].round(1).to_numpy()
    name = _filename(result, "csv")
    return Response(table.to_csv(index=False), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/chart.{fmt}")
def finder_chart(
    fmt: str,
    q: PlanQuery = Depends(),
    survey: str = Query(chart.DEFAULT_SURVEY, description="HiPS ID for the background"),
    field: float | None = Query(None, description="Chart width (arcmin); default fits the track"),
):
    """Printable finder chart (png or pdf)."""
    if fmt not in chart.FORMATS:
        raise HTTPException(404, "chart format must be png or pdf")
    out = q.run()
    if isinstance(out, JSONResponse):
        return out
    result, pointing = out
    try:
        data = chart.finder_chart(result, survey=survey, fmt=fmt, camera=q.camera, field_arcmin=field,
                                  pointing=None if pointing is None else (pointing.ra_deg, pointing.dec_deg, pointing.rot_deg))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return Response(data, media_type=chart.FORMATS[fmt],
                    headers={"Content-Disposition": f'inline; filename="{_filename(result, fmt)}"'})


@app.get("/api/cameras")
def cameras():
    """Camera presets the page and API know about."""
    return {"cameras": [{"key": k, "label": c.label, "note": c.note, "extent_arcmin": round(c.extent_arcmin, 2)}
                        for k, c in instruments.PRESETS.items()]
            + [{"key": "rect", "label": "Rectangle (give cam_w, cam_h in arcmin)", "note": "", "extent_arcmin": None}]}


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
    return {"objects": planmod.records(found)}


def _filename(result, ext: str) -> str:
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in str(result.target))
    return f"skyview_{safe}_{result.obs}_{result.start:%Y%m%dT%H%M}.{ext}"
