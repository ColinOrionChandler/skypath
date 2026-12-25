"""The `skyview` command, with upstream services stubbed out."""

from __future__ import annotations

import json
from datetime import datetime

import numpy as np
import pytest

from skypath import chart, cli, horizons

from helpers import install

ARGS = ["plan", "3I", "--obs", "X05", "--start", "2025-07-13 03:00", "--stop", "+15m", "--step", "5m"]


def test_text_report(monkeypatch, capsys):
    install(monkeypatch)
    assert cli.main(ARGS) == 0
    out = capsys.readouterr().out
    assert "ATLAS (C/2025 N1) from X05" in out
    assert "GOOD TIMES (UTC) — 2 of 4 steps" in out
    assert "2025-Jul-13 03:00   (1 step)" in out and "2025-Jul-13 03:10   (1 step)" in out
    assert "ON A BRIGHT STAR" in out
    assert "altitude 20°" in out


def test_csv_and_json(monkeypatch, capsys, tmp_path):
    install(monkeypatch)
    assert cli.main(ARGS + ["--format", "csv", "-o", str(tmp_path / "t.csv")]) == 0
    lines = (tmp_path / "t.csv").read_text().splitlines()
    assert lines[0].startswith("time,ra_deg,dec_deg") and "good" in lines[0] and len(lines) == 5
    assert cli.main(ARGS + ["--format", "json"]) == 0
    body = json.loads(capsys.readouterr().out)
    assert [o["good"] for o in body["observability"]] == [True, False, True, False]
    assert [o["reasons"] for o in body["observability"]] == ["", "on a bright star", "", "altitude 20°"]
    assert body["good_windows"][0] == {"start": "2025-Jul-13 03:00", "stop": "2025-Jul-13 03:00", "steps": 1}


def test_camera_and_chart(monkeypatch, capsys, tmp_path):
    install(monkeypatch)
    monkeypatch.setattr(chart, "fetch_hips", lambda wcs, nx, ny, s: np.zeros((ny, nx, 3), np.uint8))
    out_png = tmp_path / "c.png"
    assert cli.main(ARGS + ["--camera", "rect", "--camera-size", "1", "1", "--point-at", "2025-07-13 03:00",
                            "--chart", str(out_png)]) == 0
    text = capsys.readouterr().out
    assert "CAMERA: 1′ × 1′ field" in text
    assert "on a detector at" in text
    assert out_png.read_bytes()[:4] == b"\x89PNG"


def test_star_catalogue_down_is_not_fatal(monkeypatch, capsys):
    from skypath import stars

    install(monkeypatch, stars.StarCatalogUnavailable("Gaia DR3 could not be reached (x)"))
    assert cli.main(ARGS) == 0
    assert "Star check skipped: Gaia DR3 could not be reached" in capsys.readouterr().out


def test_ambiguous_name_lists_records(monkeypatch, capsys):
    cands = (horizons.Candidate("90000395", 2022, "29P", "29P", "Schwassmann-Wachmann 1"),)

    def ambiguous(*_, **__):
        raise horizons.AmbiguousTarget("29P", cands)

    monkeypatch.setattr(horizons, "ephemeris", ambiguous)
    assert cli.main(["plan", "29P", "--start", "2025-07-13 03:00", "--no-stars"]) == 2
    assert "--record 90000395" in capsys.readouterr().err


def test_bad_time_is_exit_2(capsys):
    assert cli.main(["plan", "3I", "--start", "July 13"]) == 2
    assert "YYYY-MM-DD HH:MM" in capsys.readouterr().err


def test_relative_stop():
    start = datetime(2025, 7, 13, 3, 0)
    assert cli.parse_time("+90m", relative_to=start) == datetime(2025, 7, 13, 4, 30)
    assert cli.parse_time("+1.5h", relative_to=start) == datetime(2025, 7, 13, 4, 30)
    with pytest.raises(Exception):
        cli.parse_time("tomorrow")
