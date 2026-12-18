"""Field search: which moving solar-system objects are in a cone, when.

This is the inverse of an ephemeris query and is backed by IMCCE's SkyBoT,
which covers comets as well as asteroids.
"""

from __future__ import annotations

from datetime import datetime

import astropy.units as u
import numpy as np
import pandas as pd
from astropy.coordinates import SkyCoord
from astropy.time import Time
import requests
from astroquery.imcce import Skybot

# astroquery 0.4.9 still sends SkyBoT queries to vo.imcce.fr, which returns
# 403 since IMCCE moved the service, and its config only accepts the old URLs.
# The new endpoint takes the same parameters and returns the same text, so we
# build the payload and parse the reply with astroquery but send it ourselves.
SKYBOT_URL = "https://ssp.imcce.fr/webservices/skybot/api/conesearch.php"
TIMEOUT_S = 60

MAX_RADIUS_ARCMIN = 60.0

COLUMNS = [
    "name",
    "number",
    "ra_deg",
    "dec_deg",
    "dyn_class",
    "is_comet",
    "mag",
    "posunc_arcsec",
    "centerdist_arcsec",
    "ra_rate",
    "dec_rate",
    "geodist_au",
    "heliodist_au",
]


def cone_search(
    ra_deg: float,
    dec_deg: float,
    radius_arcmin: float,
    when: datetime,
    obs_code: str = "500",
) -> pd.DataFrame:
    """Objects within `radius_arcmin` of (ra, dec) as seen from `obs_code`.

    Returns an empty frame when the field is empty, which SkyBoT signals with
    an exception rather than a zero-row result.
    """
    if not -90.0 <= dec_deg <= 90.0:
        raise ValueError(f"dec must be within [-90, 90]; got {dec_deg}")
    if not 0.0 <= ra_deg < 360.0:
        raise ValueError(f"ra must be within [0, 360); got {ra_deg}")
    if not 0.0 < radius_arcmin <= MAX_RADIUS_ARCMIN:
        raise ValueError(
            f"radius must be within (0, {MAX_RADIUS_ARCMIN}] arcmin; got {radius_arcmin}"
        )

    try:
        table = _skybot(
            SkyCoord(ra_deg * u.deg, dec_deg * u.deg),
            radius_arcmin * u.arcmin,
            Time(when),
            obs_code,
        )
    except RuntimeError as exc:
        if "No solar system object was found" in str(exc):
            return pd.DataFrame(columns=COLUMNS)
        raise

    return normalize(table.to_pandas())


def _skybot(coord: SkyCoord, radius, epoch: Time, obs_code: str):
    client = Skybot()
    payload = client.cone_search_async(
        coord, radius, epoch, location=obs_code, get_query_payload=True
    )
    response = requests.get(SKYBOT_URL, params=payload, timeout=TIMEOUT_S)
    response.raise_for_status()
    # The new endpoint answers an empty field with an empty body rather than
    # the old "No solar system object was found" message.
    if not response.text.strip() or "# Num" not in response.text:
        raise RuntimeError("No solar system object was found in the requested FOV")
    client._get_raw_response = False
    return client._parse_result(response)


def normalize(raw: pd.DataFrame) -> pd.DataFrame:
    """Reduce a SkyBoT table to the columns the viewer needs.

    SkyBoT reports dynamical class in `Type` ("Comet", "NEA>Apollo",
    "MB>Outer", ...), which is what makes comets filterable in the UI.
    """
    dyn_class = raw["Type"].astype("string").fillna("")
    is_comet = dyn_class.str.strip().str.casefold().str.startswith("comet").fillna(False).astype(bool)
    return pd.DataFrame(
        {
            "name": raw["Name"].astype("string").str.strip(),
            "number": raw["Number"],
            "ra_deg": raw["RA"],
            "dec_deg": raw["DEC"],
            "dyn_class": dyn_class,
            "is_comet": is_comet,
            # SkyBoT reports 0.0 for comets, meaning "no magnitude available".
            "mag": raw["V"].where(~(is_comet & (raw["V"] == 0)), np.nan),
            "posunc_arcsec": raw["posunc"],
            "centerdist_arcsec": raw["centerdist"],
            "ra_rate": raw["RA_rate"],
            "dec_rate": raw["DEC_rate"],
            "geodist_au": raw["geodist"],
            "heliodist_au": raw["heliodist"],
        }
    )
