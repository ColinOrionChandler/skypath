"""Finder chart rendering with the image service stubbed out."""

from __future__ import annotations

from datetime import datetime

import numpy as np
import pytest

from skypath import chart, instruments
from skypath import plan as planmod

from helpers import install


@pytest.fixture
def result(monkeypatch):
    install(monkeypatch)
    return planmod.plan("3I", "X05", datetime(2025, 7, 13, 3), datetime(2025, 7, 13, 3, 15), "5m")


def grey_sky(wcs, nx, ny, survey):
    assert survey == "CDS/P/DSS2/color"
    return np.full((ny, nx, 3), 30, dtype=np.uint8)


def test_png_and_pdf(result):
    png = chart.finder_chart(result, fetch_background=grey_sky, width_px=600)
    pdf = chart.finder_chart(result, fmt="pdf", fetch_background=grey_sky, width_px=600)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert pdf[:5] == b"%PDF-"


def test_chart_with_camera(result):
    cam = instruments.get("lsstcam")
    png = chart.finder_chart(result, fetch_background=grey_sky, camera=cam, pointing=(265.015, -18.4, 0.0),
                             field_arcmin=30, width_px=600)
    assert png[:4] == b"\x89PNG"


def test_image_service_down_still_draws(result):
    def down(*_):
        raise ConnectionError("hips2fits unreachable")

    assert chart.finder_chart(result, fetch_background=down, width_px=600)[:4] == b"\x89PNG"


def test_bad_format(result):
    with pytest.raises(ValueError, match="format"):
        chart.finder_chart(result, fmt="gif", fetch_background=grey_sky)
