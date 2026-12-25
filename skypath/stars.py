"""Bright-star conflicts along an ephemeris track.

The question the tool was first built to answer: at which times would the
target sit on top of something bright enough to ruin the measurement? A star
conflicts with an ephemeris point when its separation is smaller than the
star's mask radius plus the target's 3-sigma semi-major axis, so a large
uncertainty widens the zone that has to be clear.
"""

from __future__ import annotations

import astropy.units as u
import numpy as np
import pandas as pd
from astropy.coordinates import SkyCoord
import pyvo
import requests

# CDS's own VizieR endpoints were unreachable in Dec 2026 (404 / TAP timeouts),
# so query ESA's Gaia archive directly and fall back to the CfA VizieR mirror.
ESA_GAIA_TAP = "https://gea.esac.esa.int/tap-server/tap"
CFA_VIZIER_TSV = "https://vizier.cfa.harvard.edu/viz-bin/asu-tsv"
GAIA_DR3_VIZIER = "I/355/gaiadr3"
TIMEOUT_S = 60
CFA_TIMEOUT_S = 120  # the mirror is slow (~35 s for a small box in Dec 2026) but often the only one up

# Gaia DR3 does not change, so star lists are cached on disk by query box.
# Set SKYVIEW_CACHE to move the cache, or to "off" to disable it.
CACHE_ENV = "SKYVIEW_CACHE"

DEFAULT_MAG_LIMIT = 12.0
DEFAULT_RADIUS_ARCSEC = 15.0

# Mask radius grows with brightness as flux**0.5 (a factor of 10 per 5 mag);
# capped so a single very bright star does not swallow the whole field.
MAX_RADIUS_FACTOR = 20.0

# Stay well inside VizieR's limits; a 2-degree box at G<12 near the Galactic
# centre is already tens of thousands of rows.
MAX_BOX_DEG = 2.0

STAR_COLUMNS = ["ra_deg", "dec_deg", "mag"]


def mask_radius_arcsec(
    mag: np.ndarray | float,
    mag_limit: float = DEFAULT_MAG_LIMIT,
    radius_arcsec: float = DEFAULT_RADIUS_ARCSEC,
) -> np.ndarray:
    """Radius around a star inside which the target counts as contaminated.

    A star at exactly `mag_limit` gets `radius_arcsec`; each 5 mag brighter
    multiplies it by 10, up to MAX_RADIUS_FACTOR.
    """
    factor = 10.0 ** (0.2 * (mag_limit - np.asarray(mag, dtype=float)))
    return radius_arcsec * np.clip(factor, 1.0, MAX_RADIUS_FACTOR)


def track_box(track: pd.DataFrame, margin_arcsec: float) -> tuple[SkyCoord, float, float]:
    """Centre, width and height (deg) of a box covering the track plus a margin."""
    ra = np.asarray(track["ra_deg"], dtype=float)
    dec = np.asarray(track["dec_deg"], dtype=float)

    # Unwrap RA around its first value so a track crossing 0h does not span 360 deg.
    ra = ra[0] + ((ra - ra[0] + 180.0) % 360.0 - 180.0)

    dec_mid = 0.5 * (dec.min() + dec.max())
    cos_dec = max(np.cos(np.radians(dec_mid)), 1e-3)
    margin = margin_arcsec / 3600.0

    width = (ra.max() - ra.min()) * cos_dec + 2 * margin
    height = (dec.max() - dec.min()) + 2 * margin
    centre = SkyCoord(
        (0.5 * (ra.min() + ra.max())) % 360.0 * u.deg, dec_mid * u.deg
    )
    return centre, width, height


def query_bright_stars(
    centre: SkyCoord, width_deg: float, height_deg: float, mag_limit: float
) -> pd.DataFrame:
    """Gaia DR3 stars brighter than `mag_limit` (G) in a box.

    Positions are at the Gaia epoch (J2016.0); proper motions of bright field
    stars move them by well under an arcsecond over a decade, far inside any
    sensible mask radius.
    """
    if max(width_deg, height_deg) > MAX_BOX_DEG:
        raise ValueError(
            f"track spans more than {MAX_BOX_DEG} deg; use a shorter time range"
        )
    ra, dec = centre.ra.deg, centre.dec.deg
    cache = _cache_path(ra, dec, width_deg, height_deg, mag_limit)
    if cache is not None and cache.exists():
        return pd.read_csv(cache)
    errors = []
    for label, name in (("ESA Gaia archive", "_query_esa"), ("CfA VizieR mirror", "_query_cfa")):
        try:
            found = globals()[name](ra, dec, width_deg, height_deg, mag_limit)
        except Exception as exc:  # noqa: BLE001 - try the next source
            errors.append(f"{label}: {type(exc).__name__}")
            continue
        if cache is not None:
            try:
                cache.parent.mkdir(parents=True, exist_ok=True)
                tmp = cache.with_suffix(".tmp")
                found.to_csv(tmp, index=False)
                tmp.replace(cache)
            except OSError:
                pass  # a read-only home directory should not break the check
        return found
    raise StarCatalogUnavailable("Gaia DR3 could not be reached (" + "; ".join(errors) + ")")


class StarCatalogUnavailable(RuntimeError):
    """Every Gaia source failed; the caller should carry on without the star check."""


def _cache_path(ra, dec, width, height, mag_limit):
    import hashlib
    import os
    import pathlib

    root = os.environ.get(CACHE_ENV, "")
    if root.lower() == "off":
        return None
    base = pathlib.Path(root) if root else pathlib.Path.home() / ".cache" / "skyview" / "gaia"
    key = f"{ra:.6f},{dec:.6f},{width:.6f},{height:.6f},{float(mag_limit):.2f}"
    return base / (hashlib.sha1(key.encode()).hexdigest()[:20] + ".csv")


def _query_esa(ra, dec, width, height, mag_limit) -> pd.DataFrame:
    adql = (
        "SELECT ra, dec, phot_g_mean_mag FROM gaiadr3.gaia_source "
        f"WHERE phot_g_mean_mag < {float(mag_limit)} AND 1=CONTAINS("
        f"POINT('ICRS', ra, dec), BOX('ICRS', {float(ra)}, {float(dec)}, "
        f"{float(width)}, {float(height)}))"
    )
    table = pyvo.dal.TAPService(ESA_GAIA_TAP).run_sync(adql, maxrec=200000).to_table()
    return pd.DataFrame(
        {
            "ra_deg": np.asarray(table["ra"], dtype=float),
            "dec_deg": np.asarray(table["dec"], dtype=float),
            "mag": np.asarray(table["phot_g_mean_mag"], dtype=float),
        }
    )


def parse_vizier_tsv(text: str) -> pd.DataFrame:
    """Parse VizieR's pipe-separated ASU output (RA_ICRS|DE_ICRS|Gmag)."""
    rows = []
    lines = [l for l in text.splitlines() if l and not l.startswith("#")]
    try:
        start = next(i for i, l in enumerate(lines) if l.startswith("RA_ICRS|")) + 3
    except StopIteration:
        return pd.DataFrame(columns=STAR_COLUMNS)
    for line in lines[start:]:
        parts = [x.strip() for x in line.split("|")]
        if len(parts) < 3 or not parts[2]:
            continue
        try:
            rows.append((float(parts[0]), float(parts[1]), float(parts[2])))
        except ValueError:
            continue
    return pd.DataFrame(rows, columns=STAR_COLUMNS)


def _query_cfa(ra, dec, width, height, mag_limit) -> pd.DataFrame:
    params = {
        "-source": GAIA_DR3_VIZIER,
        "-c": f"{ra} {dec:+}",
        "-c.geom": "b",
        "-c.bd": f"{width}x{height}",
        "-out": "RA_ICRS DE_ICRS Gmag",
        "Gmag": f"<{mag_limit}",
        "-out.max": "unlimited",
        "-out.form": "|",
    }
    response = requests.get(CFA_VIZIER_TSV, params=params, timeout=CFA_TIMEOUT_S)
    response.raise_for_status()
    return parse_vizier_tsv(response.text)


def find_conflicts(
    track: pd.DataFrame,
    stars: pd.DataFrame,
    mag_limit: float = DEFAULT_MAG_LIMIT,
    radius_arcsec: float = DEFAULT_RADIUS_ARCSEC,
) -> pd.DataFrame:
    """For every ephemeris point, the worst nearby star and whether it conflicts.

    Returns one row per track point with the nearest star in units of its
    clearance (separation divided by mask radius + 3-sigma SMAA); a ratio
    below 1 is a conflict.
    """
    out = pd.DataFrame(
        {
            "time": track["time"].to_numpy(),
            "conflict": False,
            "star_mag": np.nan,
            "star_sep_arcsec": np.nan,
            "clearance_arcsec": np.nan,
            "star_ra_deg": np.nan,
            "star_dec_deg": np.nan,
        }
    )
    if len(stars) == 0 or len(track) == 0:
        return out

    target = SkyCoord(
        np.asarray(track["ra_deg"], dtype=float) * u.deg,
        np.asarray(track["dec_deg"], dtype=float) * u.deg,
    )
    catalog = SkyCoord(
        np.asarray(stars["ra_deg"], dtype=float) * u.deg,
        np.asarray(stars["dec_deg"], dtype=float) * u.deg,
    )
    star_radius = mask_radius_arcsec(stars["mag"].to_numpy(), mag_limit, radius_arcsec)
    smaa = np.nan_to_num(np.asarray(track["smaa_arcsec"], dtype=float), nan=0.0)

    for i in range(len(track)):
        sep = target[i].separation(catalog).arcsec
        clearance = star_radius + smaa[i]
        worst = int(np.argmin(sep / clearance))
        out.loc[i, "star_mag"] = stars["mag"].iloc[worst]
        out.loc[i, "star_sep_arcsec"] = sep[worst]
        out.loc[i, "clearance_arcsec"] = clearance[worst]
        out.loc[i, "star_ra_deg"] = stars["ra_deg"].iloc[worst]
        out.loc[i, "star_dec_deg"] = stars["dec_deg"].iloc[worst]
        out.loc[i, "conflict"] = bool(sep[worst] < clearance[worst])

    return out


def conflict_windows(conflicts: pd.DataFrame) -> list[dict]:
    """Collapse consecutive conflicting points into [start, stop] windows."""
    windows: list[dict] = []
    current: dict | None = None
    for row in conflicts.itertuples(index=False):
        if row.conflict:
            if current is None:
                current = {"start": row.time, "stop": row.time, "brightest_mag": row.star_mag}
            else:
                current["stop"] = row.time
                current["brightest_mag"] = min(current["brightest_mag"], row.star_mag)
        elif current is not None:
            windows.append(current)
            current = None
    if current is not None:
        windows.append(current)
    return windows
