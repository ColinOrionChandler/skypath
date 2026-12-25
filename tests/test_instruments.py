"""Camera footprints and chip-gap lookups (no network)."""

from __future__ import annotations

import numpy as np
import pytest

from skypath import instruments as I

LSST = I.get("lsstcam")


def east(ra0, dec0, arcmin):
    """RA that is `arcmin` east of (ra0, dec0) along the parallel (small offsets)."""
    return ra0 + arcmin / 60.0 / np.cos(np.radians(dec0))


def test_lsstcam_has_189_science_ccds_and_about_9_6_square_degrees():
    assert len(LSST.detectors) == 189
    area = sum(d.width * d.height for d in LSST.detectors) / 3600.0
    assert area == pytest.approx(9.6, abs=0.2)
    middle_row = [d for d in LSST.detectors if abs(d.y0) < 1]
    across = (max(d.x0 + d.width / 2 for d in middle_row) - min(d.x0 - d.width / 2 for d in middle_row)) / 60
    assert across == pytest.approx(3.5, abs=0.1)  # 5 rafts across


def test_boresight_is_on_the_centre_ccd():
    hit = I.locate(LSST, 265.2, -18.46, 0.0, [265.2], [-18.46])
    assert hit.detector[0] == "R22_S11"
    assert hit.edge_arcsec[0] == pytest.approx(400.0, abs=1)  # half of 4000 px x 0.2"


def test_point_between_ccds_is_in_a_gap():
    # CCD half-width 6.79', neighbour starts at 14.08' - 6.79' = 7.29'.
    hit = I.locate(LSST, 265.2, -18.46, 0.0, [east(265.2, -18.46, 7.04)], [-18.46])
    assert hit.detector[0] is None and not hit.on_detector[0]


def test_rotation_is_a_position_angle():
    # rot = 90: the camera's +y axis points east, so its -x axis points north.
    # A point 9' north at rot 90 therefore lands where a point 9' west lands
    # at rot 0 (camera x = -9'), on the next CCD over.
    ra0, dec0 = 265.2, -18.46
    north = I.locate(LSST, ra0, dec0, 90.0, [ra0], [dec0 + 9 / 60]).detector[0]
    west = I.locate(LSST, ra0, dec0, 0.0, [east(ra0, dec0, -9.0)], [dec0]).detector[0]
    assert north == west == "R22_S10"


def test_footprint_corners_round_trip_inside_their_detector():
    for det in I.footprint(LSST, 10.0, -30.0, 30.0)[:20]:
        corners = np.array(det["corners"])
        centre_ra = np.degrees(np.angle(np.exp(1j * np.radians(corners[:, 0])).mean())) % 360
        centre_dec = corners[:, 1].mean()
        assert I.locate(LSST, 10.0, -30.0, 30.0, [centre_ra], [centre_dec]).detector[0] == det["name"]


def test_footprint_across_ra_zero():
    poly = I.footprint(I.rectangle(20, 10), 0.01, 5.0)[0]["corners"]
    ras = [c[0] for c in poly]
    assert min(ras) < 1 and max(ras) > 359  # wraps, no corner at RA ~ 180
    assert I.locate(I.rectangle(20, 10), 0.01, 5.0, 0.0, [359.95], [5.0]).on_detector[0]


def test_rectangle_and_errors():
    cam = I.get("rect", 10, 5)
    assert I.locate(cam, 100, 20, 0, [east(100, 20, 4.9)], [20]).on_detector[0]
    assert not I.locate(cam, 100, 20, 0, [100], [20 + 2.6 / 60]).on_detector[0]
    assert I.locate(cam, 100, 20, 90, [100], [20 + 4.9 / 60]).on_detector[0]  # rotated 90 deg
    with pytest.raises(ValueError, match="width and a height"):
        I.get("rect")
    with pytest.raises(ValueError, match="unknown camera"):
        I.get("hsc")
