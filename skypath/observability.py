"""When can the target actually be observed?

Combines, for every ephemeris step, the sky darkness (Horizons' solar-presence
flag), the target's altitude, its distance from the Moon and, when a star
check was run, the bright-star conflicts, into one verdict per step and a list
of good windows. Everything here works on columns the ephemeris already has,
so it makes no network calls.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict

import numpy as np
import pandas as pd

# Darkest-to-brightest order of Horizons' solar-presence flag.
SKY_ORDER = ["night", "astronomical", "nautical", "civil", "day"]

# What the user can ask for, and the sky states each one accepts.
SKY_LIMITS = {
    "night": {"night"},
    "astronomical": {"night", "astronomical"},
    "nautical": {"night", "astronomical", "nautical"},
    "civil": {"night", "astronomical", "nautical", "civil"},
    "any": set(SKY_ORDER),
}

DEFAULT_MIN_ALT_DEG = 30.0
DEFAULT_MIN_MOON_SEP_DEG = 30.0
DEFAULT_SKY = "astronomical"


@dataclass(frozen=True)
class Constraints:
    min_alt_deg: float | None = DEFAULT_MIN_ALT_DEG
    min_moon_sep_deg: float | None = DEFAULT_MIN_MOON_SEP_DEG
    sky: str = DEFAULT_SKY

    def __post_init__(self):
        if self.sky not in SKY_LIMITS:
            raise ValueError(f"sky must be one of {', '.join(SKY_LIMITS)}; got {self.sky!r}")

    def as_dict(self) -> dict:
        return asdict(self)


def assess(
    track: pd.DataFrame,
    conflicts: pd.DataFrame | None = None,
    constraints: Constraints = Constraints(),
) -> pd.DataFrame:
    """One row per ephemeris step: each check, and whether the step is good.

    A check whose input is missing (no altitude for a geocentric observer, no
    star check requested) is reported as None and does not block the step.
    The `reasons` column lists, in words, every check that failed.
    """
    n = len(track)
    alt = _col(track, "alt_deg", n)
    moon = _col(track, "moon_sep_deg", n)
    moon_up = track["moon_up"] if "moon_up" in track.columns else pd.Series([None] * n)
    sky = track["sky"] if "sky" in track.columns else pd.Series([None] * n)

    out = pd.DataFrame({"time": track["time"].to_numpy()})

    if constraints.min_alt_deg is None:
        out["alt_ok"] = None
    else:
        out["alt_ok"] = [None if np.isnan(a) else bool(a >= constraints.min_alt_deg) for a in alt]

    if constraints.min_moon_sep_deg is None:
        out["moon_ok"] = None
    else:
        # A Moon below the horizon does not light the sky near the target.
        out["moon_ok"] = [
            None if np.isnan(m) else bool(m >= constraints.min_moon_sep_deg or up is False)
            for m, up in zip(moon, moon_up)
        ]

    allowed = SKY_LIMITS[constraints.sky]
    out["sky_ok"] = [None if s is None or (isinstance(s, float) and np.isnan(s)) else s in allowed for s in sky]

    if conflicts is not None and len(conflicts) == n:
        out["stars_ok"] = [not bool(c) for c in conflicts["conflict"]]
    else:
        out["stars_ok"] = None

    def failed(column, i):
        # Columns are object dtype only when they hold a None; otherwise numpy bools.
        value = out.at[i, column]
        return value is not None and not pd.isna(value) and not bool(value)

    reasons = []
    for i in range(n):
        r = []
        if failed("sky_ok", i):
            r.append(f"sky: {sky.iloc[i]}")
        if failed("alt_ok", i):
            r.append(f"altitude {alt[i]:.0f}°")
        if failed("moon_ok", i):
            r.append(f"Moon {moon[i]:.0f}° away")
        if failed("stars_ok", i):
            r.append("on a bright star")
        reasons.append(r)
    for column in ("alt_ok", "moon_ok", "sky_ok", "stars_ok"):
        out[column] = pd.Series([None if v is None or pd.isna(v) else bool(v) for v in out[column]],
                                dtype=object)
    out["reasons"] = ["; ".join(r) for r in reasons]
    out["good"] = [not r for r in reasons]
    return out


def good_windows(assessment: pd.DataFrame) -> list[dict]:
    """Consecutive good steps as [start, stop] windows (inclusive, step times)."""
    windows: list[dict] = []
    current: dict | None = None
    for t, good in zip(assessment["time"], assessment["good"]):
        if good:
            if current is None:
                current = {"start": t, "stop": t, "steps": 1}
            else:
                current["stop"] = t
                current["steps"] += 1
        elif current is not None:
            windows.append(current)
            current = None
    if current is not None:
        windows.append(current)
    return windows


def _col(frame: pd.DataFrame, name: str, n: int) -> np.ndarray:
    if name not in frame.columns:
        return np.full(n, np.nan)
    return pd.to_numeric(frame[name], errors="coerce").to_numpy(float)
