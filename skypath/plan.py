"""One planning run: ephemeris, bright-star check and observability together.

The web service, the command line and the finder chart all call `plan()`, so
they always agree on what is flagged and why.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime

import numpy as np
import pandas as pd

from skypath import horizons, instruments, observability, stars

STAR_CATALOG = "Gaia DR3 (ESA Gaia archive; CfA VizieR mirror fallback)"


@dataclass(frozen=True)
class Pointing:
    """Where a camera is pointed: boresight RA/Dec and rotation (deg)."""

    ra_deg: float
    dec_deg: float
    rot_deg: float = 0.0


@dataclass(frozen=True)
class StarCheck:
    mag_limit: float = stars.DEFAULT_MAG_LIMIT
    radius_arcsec: float = stars.DEFAULT_RADIUS_ARCSEC


@dataclass
class Plan:
    target: str
    obs: str
    start: datetime
    stop: datetime
    step: str
    track: pd.DataFrame
    constraints: observability.Constraints
    star_check: StarCheck | None
    stars: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(columns=stars.STAR_COLUMNS))
    conflicts: pd.DataFrame | None = None
    star_windows: list[dict] = field(default_factory=list)
    star_error: str | None = None
    assessment: pd.DataFrame | None = None
    good_windows: list[dict] = field(default_factory=list)

    @property
    def targetname(self) -> str | None:
        return self.track.attrs.get("targetname")

    def position_at(self, time: str) -> tuple[float, float, str]:
        """Track position at the step nearest a UTC time ("YYYY-MM-DD HH:MM")."""
        when = pd.Timestamp(time)
        times = pd.to_datetime(self.track["time"], format="%Y-%b-%d %H:%M")
        i = int(np.argmin(np.abs((times - when).dt.total_seconds().to_numpy())))
        return float(self.track["ra_deg"].iloc[i]), float(self.track["dec_deg"].iloc[i]), self.track["time"].iloc[i]

    def camera_check(self, camera: instruments.Instrument, pointing: Pointing) -> pd.DataFrame:
        """Which detector each step lands on for one fixed pointing."""
        return instruments.locate(camera, pointing.ra_deg, pointing.dec_deg, pointing.rot_deg,
                                  self.track["ra_deg"].to_numpy(float), self.track["dec_deg"].to_numpy(float))

    def to_dict(self, camera: instruments.Instrument | None = None, pointing: Pointing | None = None) -> dict:
        """JSON-ready summary used by both the web API and `skyview plan --format json`."""
        body = {
            "target": self.target,
            "targetname": self.targetname,
            "obs": self.obs,
            "start": self.start.strftime("%Y-%m-%d %H:%M"),
            "stop": self.stop.strftime("%Y-%m-%d %H:%M"),
            "step": self.step,
            "points": records(self.track),
            "stars": [],
            "conflicts": [],
            "windows": [],
            "star_settings": None,
            "constraints": self.constraints.as_dict(),
            "observability": records(self.assessment) if self.assessment is not None else [],
            "good_windows": [clean_dict(w) for w in self.good_windows],
        }
        if self.star_error:
            body["star_error"] = self.star_error
        if self.conflicts is not None:
            body["stars"] = records(self.stars)
            body["conflicts"] = records(self.conflicts)
            body["windows"] = [clean_dict(w) for w in self.star_windows]
            body["star_settings"] = {
                "catalog": STAR_CATALOG,
                "mag_limit_G": self.star_check.mag_limit,
                "radius_arcsec": self.star_check.radius_arcsec,
            }
        if camera is not None and pointing is not None:
            body["camera"] = {
                "key": camera.key,
                "label": camera.label,
                "note": camera.note,
                "pointing": {"ra_deg": pointing.ra_deg, "dec_deg": pointing.dec_deg, "rot_deg": pointing.rot_deg},
                "detectors": instruments.footprint(camera, pointing.ra_deg, pointing.dec_deg, pointing.rot_deg),
                "per_point": records(self.camera_check(camera, pointing)),
            }
        return body

    def table(self) -> pd.DataFrame:
        """Everything per step in one frame (the CSV download and CLI table)."""
        cols = ["time", "ra_deg", "dec_deg", "ra_rate", "dec_rate", "mag", "mag_kind",
                "smaa_arcsec", "smia_arcsec", "pa_deg", "alt_deg", "az_deg", "airmass",
                "sky", "moon_sep_deg", "moon_illum_pct", "moon_up"]
        out = self.track[[c for c in cols if c in self.track.columns]].copy()
        if self.conflicts is not None:
            out["star_conflict"] = self.conflicts["conflict"].to_numpy()
            out["star_mag"] = self.conflicts["star_mag"].to_numpy()
            out["star_sep_arcsec"] = self.conflicts["star_sep_arcsec"].to_numpy()
            out["star_clearance_arcsec"] = self.conflicts["clearance_arcsec"].to_numpy()
        if self.assessment is not None:
            out["good"] = self.assessment["good"].to_numpy()
            out["why_not"] = self.assessment["reasons"].to_numpy()
        return out


def plan(
    target: str | None,
    obs: str,
    start: datetime,
    stop: datetime,
    step: str = "5m",
    *,
    record: str | None = None,
    star_check: StarCheck | None = StarCheck(),
    constraints: observability.Constraints = observability.Constraints(),
) -> Plan:
    """Run the whole check. Raises horizons.AmbiguousTarget and ValueError as before."""
    if not target and not record:
        raise ValueError("give a target or a record number")
    if record:
        track = horizons.ephemeris_by_record(record, obs, start, stop, step)
    else:
        track = horizons.ephemeris(target, obs, start, stop, step)

    result = Plan(target=target or record, obs=obs, start=start, stop=stop, step=step, track=track,
                  constraints=constraints, star_check=star_check)

    if star_check is not None and len(track):
        margin = float(stars.mask_radius_arcsec(-30.0, star_check.mag_limit, star_check.radius_arcsec)) + float(
            pd.to_numeric(track["smaa_arcsec"], errors="coerce").fillna(0).max()
        )
        try:
            centre, width, height = stars.track_box(track, margin)
            result.stars = stars.query_bright_stars(centre, width, height, star_check.mag_limit)
        except (ValueError, stars.StarCatalogUnavailable) as exc:
            result.star_error = str(exc)
        else:
            result.conflicts = stars.find_conflicts(
                track, result.stars, star_check.mag_limit, star_check.radius_arcsec
            )
            result.star_windows = stars.conflict_windows(result.conflicts)

    result.assessment = observability.assess(track, result.conflicts, constraints)
    result.good_windows = observability.good_windows(result.assessment)
    return result


def clean(value):
    """JSON has no NaN or numpy scalars; send null and plain Python values."""
    if value is None:
        return None
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, float) and math.isnan(value):
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return value


def clean_dict(d: dict) -> dict:
    return {k: clean(v) for k, v in d.items()}


def records(frame: pd.DataFrame | None) -> list[dict]:
    if frame is None:
        return []
    return [clean_dict(row) for row in frame.to_dict("records")]
