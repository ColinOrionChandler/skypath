"""Stub ephemeris and star catalogue shared by the chart, CLI and web tests."""

from __future__ import annotations

import pandas as pd

from skypath import horizons, stars


def fake_track(*_, **__):
    times = [f"2025-Jul-13 03:{m:02d}" for m in (0, 5, 10, 15)]
    df = pd.DataFrame(
        {
            "time": times,
            "ra_deg": [265.0, 265.01, 265.02, 265.03],  # ~34" apart
            "dec_deg": [-18.4] * 4,
            "smaa_arcsec": [0.3] * 4,
            "smia_arcsec": [0.1] * 4,
            "theta_deg": [80.0] * 4,
            "pa_deg": [10.0] * 4,
            "mag": [17.0, 17.0, 17.0, float("nan")],
            "mag_kind": ["T"] * 4,
            "alt_deg": [60.0, 60.0, 60.0, 20.0],
            "airmass": [1.15, 1.15, 1.15, 2.9],
            "sky": ["night"] * 4,
            "moon_sep_deg": [50.0] * 4,
            "moon_illum_pct": [94.0] * 4,
            "moon_up": [True] * 4,
        }
    )
    df.attrs["targetname"] = "ATLAS (C/2025 N1)"
    return df


# One G=11 star on the second point; its mask (15" x 10**0.2 = 24") misses the others.
STAR = pd.DataFrame({"ra_deg": [265.01], "dec_deg": [-18.4], "mag": [11.0]})


def install(monkeypatch, star_frame=STAR):
    monkeypatch.setattr(horizons, "ephemeris", fake_track)
    monkeypatch.setattr(horizons, "ephemeris_by_record", fake_track)
    if isinstance(star_frame, Exception):
        def down(*_, **__):
            raise star_frame
        monkeypatch.setattr(stars, "query_bright_stars", down)
    else:
        monkeypatch.setattr(stars, "query_bright_stars", lambda *a, **k: star_frame)
