"""Offline tests for the bright-star conflict check."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from skypath import stars


def track(ra, dec, smaa=0.0):
    n = len(ra)
    return pd.DataFrame(
        {
            "time": [f"2025-Jul-13 03:{i:02d}" for i in range(n)],
            "ra_deg": ra,
            "dec_deg": dec,
            "smaa_arcsec": [smaa] * n,
        }
    )


class TestMaskRadius:
    def test_star_at_limit_gets_base_radius(self):
        assert stars.mask_radius_arcsec(12.0, 12.0, 15.0) == pytest.approx(15.0)

    def test_five_mag_brighter_is_ten_times_larger(self):
        assert stars.mask_radius_arcsec(7.0, 12.0, 15.0) == pytest.approx(150.0)

    def test_capped(self):
        assert stars.mask_radius_arcsec(-1.0, 12.0, 15.0) == pytest.approx(15.0 * stars.MAX_RADIUS_FACTOR)

    def test_fainter_than_limit_not_shrunk(self):
        assert stars.mask_radius_arcsec(14.0, 12.0, 15.0) == pytest.approx(15.0)


class TestFindConflicts:
    def test_flags_only_points_inside_mask(self):
        # Points every 10" in RA along the equator; star (G=12, 15" mask) at 20".
        t = track(ra=np.arange(5) * 10 / 3600, dec=[0.0] * 5)
        s = pd.DataFrame({"ra_deg": [20 / 3600], "dec_deg": [0.0], "mag": [12.0]})
        out = stars.find_conflicts(t, s, 12.0, 15.0)
        # separations 20, 10, 0, 10, 20 -> inside 15" for the middle three
        assert out["conflict"].tolist() == [False, True, True, True, False]
        assert out["star_sep_arcsec"].iloc[0] == pytest.approx(20.0, abs=1e-6)

    def test_uncertainty_widens_the_zone(self):
        t = track(ra=[0.0], dec=[0.0], smaa=10.0)
        s = pd.DataFrame({"ra_deg": [20 / 3600], "dec_deg": [0.0], "mag": [12.0]})
        assert stars.find_conflicts(t, s, 12.0, 15.0)["conflict"].tolist() == [True]
        t0 = track(ra=[0.0], dec=[0.0], smaa=0.0)
        assert stars.find_conflicts(t0, s, 12.0, 15.0)["conflict"].tolist() == [False]

    def test_bright_far_star_beats_faint_near_star(self):
        # A G=7 star at 100" (mask 150") is worse than a G=12 star at 14" (mask 15").
        t = track(ra=[0.0], dec=[0.0])
        s = pd.DataFrame(
            {"ra_deg": [14 / 3600, 100 / 3600], "dec_deg": [0.0, 0.0], "mag": [12.0, 7.0]}
        )
        out = stars.find_conflicts(t, s, 12.0, 15.0)
        assert out["star_mag"].iloc[0] == 7.0

    def test_no_stars(self):
        t = track(ra=[0.0, 0.001], dec=[0.0, 0.0])
        out = stars.find_conflicts(t, pd.DataFrame(columns=stars.STAR_COLUMNS))
        assert not out["conflict"].any()
        assert len(out) == 2


class TestWindows:
    def test_collapses_runs(self):
        c = pd.DataFrame(
            {
                "time": ["a", "b", "c", "d", "e"],
                "conflict": [True, True, False, True, False],
                "star_mag": [10.0, 9.0, np.nan, 11.0, np.nan],
            }
        )
        assert stars.conflict_windows(c) == [
            {"start": "a", "stop": "b", "brightest_mag": 9.0},
            {"start": "d", "stop": "d", "brightest_mag": 11.0},
        ]


class TestTrackBox:
    def test_wraps_ra_through_zero(self):
        t = track(ra=[359.99, 0.01], dec=[0.0, 0.0])
        centre, width, height = stars.track_box(t, margin_arcsec=0.0)
        assert width == pytest.approx(0.02, abs=1e-6)
        assert min(centre.ra.deg, 360 - centre.ra.deg) < 1e-6


def test_parse_vizier_tsv():
    text = """#Table\tI_355_gaiadr3:
#Column\tRA_ICRS
RA_ICRS|DE_ICRS|Gmag
deg|deg|mag
---------------|---------------|---------
265.26328007089|-18.44983096793|10.967679
265.30000000000|-18.40000000000|
"""
    out = stars.parse_vizier_tsv(text)
    assert len(out) == 1
    assert out["mag"].iloc[0] == pytest.approx(10.967679)


class TestSourcesAndCache:
    BOX = (stars.SkyCoord(265.2 * stars.u.deg, -18.46 * stars.u.deg), 0.2, 0.1, 16.0)
    FOUND = pd.DataFrame({"ra_deg": [265.2], "dec_deg": [-18.46], "mag": [12.5]})

    def test_falls_back_to_mirror(self, monkeypatch):
        def esa_down(*_):
            raise RuntimeError("503")

        monkeypatch.setattr(stars, "_query_esa", esa_down)
        monkeypatch.setattr(stars, "_query_cfa", lambda *_: self.FOUND)
        assert len(stars.query_bright_stars(*self.BOX)) == 1

    def test_all_sources_down_raises_unavailable(self, monkeypatch):
        def down(*_):
            raise TimeoutError

        monkeypatch.setattr(stars, "_query_esa", down)
        monkeypatch.setattr(stars, "_query_cfa", down)
        with pytest.raises(stars.StarCatalogUnavailable, match="ESA Gaia archive: TimeoutError; CfA VizieR mirror: TimeoutError"):
            stars.query_bright_stars(*self.BOX)

    def test_second_identical_query_uses_cache(self, monkeypatch):
        calls = []
        monkeypatch.setattr(stars, "_query_esa", lambda *a: calls.append(a) or self.FOUND)
        first = stars.query_bright_stars(*self.BOX)
        second = stars.query_bright_stars(*self.BOX)
        assert len(calls) == 1
        pd.testing.assert_frame_equal(first, second)

    def test_cache_can_be_turned_off(self, monkeypatch):
        monkeypatch.setenv("SKYVIEW_CACHE", "off")
        calls = []
        monkeypatch.setattr(stars, "_query_esa", lambda *a: calls.append(a) or self.FOUND)
        stars.query_bright_stars(*self.BOX)
        stars.query_bright_stars(*self.BOX)
        assert len(calls) == 2
