"""Web API tests with upstream services stubbed out."""

from __future__ import annotations

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from skypath import horizons, stars
from skypath.web import app as webapp

client = TestClient(webapp.app)

PARAMS = {"obs": "X05", "start": "2025-07-13 03:00", "stop": "2025-07-13 03:10", "step": "5m"}


def fake_track(*_, **__):
    df = pd.DataFrame(
        {
            "time": ["2025-Jul-13 03:00", "2025-Jul-13 03:05", "2025-Jul-13 03:10"],
            "ra_deg": [265.0, 265.001, 265.002],
            "dec_deg": [-18.4, -18.4, -18.4],
            "smaa_arcsec": [0.3, 0.3, 0.3],
            "smia_arcsec": [0.1, 0.1, 0.1],
            "theta_deg": [80.0, 80.0, 80.0],
            "mag": [17.0, 17.0, float("nan")],
            "mag_kind": ["T", "T", "T"],
        }
    )
    df.attrs["targetname"] = "ATLAS (C/2025 N1)"
    return df


@pytest.fixture
def stub(monkeypatch):
    monkeypatch.setattr(horizons, "ephemeris", fake_track)
    monkeypatch.setattr(horizons, "ephemeris_by_record", fake_track)
    monkeypatch.setattr(
        stars,
        "query_bright_stars",
        lambda *a, **k: pd.DataFrame({"ra_deg": [265.001], "dec_deg": [-18.4], "mag": [11.0]}),
    )


def test_index_served():
    r = client.get("/")
    assert r.status_code == 200 and "SkyView" in r.text


def test_ephemeris_with_conflicts(stub):
    r = client.get("/api/ephemeris", params={**PARAMS, "target": "3I"})
    assert r.status_code == 200
    body = r.json()
    assert body["targetname"] == "ATLAS (C/2025 N1)"
    assert len(body["points"]) == 3
    assert body["points"][2]["mag"] is None  # NaN must not leak into JSON
    assert [c["conflict"] for c in body["conflicts"]] == [True, True, True]
    assert body["windows"][0]["start"] == "2025-Jul-13 03:00"


def test_star_check_can_be_skipped(stub):
    r = client.get("/api/ephemeris", params={**PARAMS, "target": "3I", "check_stars": "false"})
    assert r.status_code == 200


def test_ambiguous_returns_candidates(monkeypatch):
    cands = (horizons.Candidate("90000395", 2022, "29P", "29P", "Schwassmann-Wachmann 1"),
             horizons.Candidate("90000396", 2029, "29P", "29P", "Schwassmann-Wachmann 1"))

    def raise_ambiguous(*_, **__):
        raise horizons.AmbiguousTarget("29P", cands)

    monkeypatch.setattr(horizons, "ephemeris", raise_ambiguous)
    r = client.get("/api/ephemeris", params={**PARAMS, "target": "29P", "check_stars": "false"})
    assert r.status_code == 409
    assert [c["record"] for c in r.json()["candidates"]] == ["90000395", "90000396"]


def test_bad_time_is_422():
    r = client.get("/api/ephemeris", params={**PARAMS, "target": "3I", "start": "July 13"})
    assert r.status_code == 422


def test_too_many_points_is_422():
    r = client.get(
        "/api/ephemeris",
        params={**PARAMS, "target": "3I", "start": "2025-01-01 00:00", "stop": "2025-12-31 00:00", "step": "1m"},
    )
    assert r.status_code == 422


def test_healthz():
    assert client.get("/healthz").json() == {"ok": True}


# ---------- observability, camera, downloads ----------

import numpy as np  # noqa: E402

from helpers import install  # noqa: E402

FULL = {"target": "3I", "obs": "X05", "start": "2025-07-13 03:00", "stop": "2025-07-13 03:15", "step": "5m"}


def test_observability_in_json(monkeypatch):
    install(monkeypatch)
    body = client.get("/api/ephemeris", params=FULL).json()
    assert [o["good"] for o in body["observability"]] == [True, False, True, False]
    assert body["constraints"] == {"min_alt_deg": 30.0, "min_moon_sep_deg": 30.0, "sky": "astronomical"}
    assert len(body["good_windows"]) == 2


def test_blank_limit_means_no_limit(monkeypatch):
    install(monkeypatch)
    body = client.get("/api/ephemeris", params={**FULL, "min_alt": "", "check_stars": "false"}).json()
    assert body["constraints"]["min_alt_deg"] is None
    assert all(o["good"] for o in body["observability"])


def test_bad_sky_or_camera_is_422(monkeypatch):
    install(monkeypatch)
    assert client.get("/api/ephemeris", params={**FULL, "sky": "dusk"}).status_code == 422
    assert client.get("/api/ephemeris", params={**FULL, "camera": "hsc"}).status_code == 422
    assert client.get("/api/ephemeris", params={**FULL, "min_alt": "high"}).status_code == 422


def test_camera_footprint_and_chip_lookup(monkeypatch):
    install(monkeypatch)
    body = client.get("/api/ephemeris", params={**FULL, "camera": "lsstcam", "cam_at": "2025-07-13 03:00"}).json()
    cam = body["camera"]
    assert len(cam["detectors"]) == 189
    assert cam["pointing"]["ra_deg"] == 265.0
    assert cam["per_point"][0]["detector"] == "R22_S11"


def test_star_catalogue_down_still_returns_plan(monkeypatch):
    from skypath import stars as st

    install(monkeypatch, st.StarCatalogUnavailable("Gaia DR3 could not be reached (x)"))
    body = client.get("/api/ephemeris", params=FULL).json()
    assert body["star_error"].startswith("Gaia DR3 could not be reached")
    assert body["conflicts"] == [] and len(body["observability"]) == 4


def test_csv_download(monkeypatch):
    install(monkeypatch)
    r = client.get("/api/ephemeris.csv", params={**FULL, "camera": "rect", "cam_w": "1", "cam_h": "1"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert 'filename="skyview_3I_X05_20250713T0300.csv"' in r.headers["content-disposition"]
    header = r.text.splitlines()[0]
    assert "why_not" in header and "detector" in header


def test_chart_download(monkeypatch):
    from skypath import chart

    install(monkeypatch)
    monkeypatch.setattr(chart, "fetch_hips", lambda wcs, nx, ny, s: np.zeros((ny, nx, 3), np.uint8))
    png = client.get("/api/chart.png", params={**FULL, "survey": "CDS/P/2MASS/color"})
    assert png.status_code == 200 and png.content[:4] == b"\x89PNG"
    pdf = client.get("/api/chart.pdf", params=FULL)
    assert pdf.status_code == 200 and pdf.content[:5] == b"%PDF-"
    assert client.get("/api/chart.gif", params=FULL).status_code == 404


def test_cameras_list():
    keys = [c["key"] for c in client.get("/api/cameras").json()["cameras"]]
    assert keys == ["lsstcam", "rect"]
