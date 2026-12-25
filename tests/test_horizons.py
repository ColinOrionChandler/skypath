"""Offline tests against recorded Horizons responses."""

from __future__ import annotations

import pathlib
from datetime import datetime

import pandas as pd
import pytest
from astropy.table import Table

from skypath.horizons import (
    count_points,
    has_fragment_suffix,
    looks_like_comet,
    normalize,
    parse_ambiguity_table,
    rank_by_epoch,
    select_exact,
)

FIXTURES = pathlib.Path(__file__).parent / "fixtures"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text()


class TestParseAmbiguityTable:
    def test_parses_designation_layout(self):
        candidates = parse_ambiguity_table(fixture("ambiguous_29P.txt"))
        assert len(candidates) == 7
        first = candidates[0]
        assert first.record == "90000390"
        assert first.epoch_year == 1908
        assert first.designation == "29P"
        assert first.name == "Schwassmann-Wachmann 1"

    def test_parses_name_layout_with_match_column_in_other_position(self):
        # The name search puts ">MATCH NAME<" fourth rather than third, so
        # positional parsing would read the wrong column here.
        candidates = parse_ambiguity_table(fixture("ambiguous_name_Smith.txt"))
        assert [c.designation for c in candidates] == ["Smith", "Smith"]
        assert [c.primary_desig for c in candidates] == ["1980 RN1", "C/2019 K7"]

    def test_tolerates_missing_epoch_year(self):
        candidates = parse_ambiguity_table(fixture("ambiguous_name_Smith.txt"))
        assert candidates[0].record == "3351"
        assert candidates[0].epoch_year is None
        assert candidates[1].epoch_year == 2021

    def test_returns_empty_for_unrelated_message(self):
        assert parse_ambiguity_table("Horizons Error: no ephemeris") == ()


class TestSelectExact:
    def test_73P_excludes_fragments(self):
        """The bug this package exists to fix.

        Horizons prefix-matches, so "73P" returns 77 fragment records
        alongside the 7 for the comet itself. Ranking the unfiltered table by
        epoch proximity picks 73P-BU (epoch 2022) over the parent (2020).
        """
        candidates = parse_ambiguity_table(fixture("ambiguous_73P.txt"))
        assert len(candidates) == 84

        exact = select_exact(candidates, "73P")
        assert len(exact) == 7
        assert {c.designation for c in exact} == {"73P"}
        assert "73P-BU" not in {c.designation for c in candidates if c in exact}

    def test_73P_ranked_choice_is_the_parent_comet(self):
        candidates = parse_ambiguity_table(fixture("ambiguous_73P.txt"))
        best = rank_by_epoch(select_exact(candidates, "73P"), datetime(2026, 11, 13))[0]
        assert best.designation == "73P"
        assert best.record == "90000740"
        assert best.epoch_year == 2020

    def test_unfiltered_ranking_would_pick_the_wrong_object(self):
        """Guards against reintroducing the original behaviour."""
        candidates = parse_ambiguity_table(fixture("ambiguous_73P.txt"))
        wrong = rank_by_epoch(candidates, datetime(2026, 11, 13))[0]
        assert wrong.designation == "73P-BU"

    def test_73P_B_excludes_its_own_sub_fragments(self):
        candidates = parse_ambiguity_table(fixture("ambiguous_73P-B.txt"))
        assert len(candidates) == 28
        exact = select_exact(candidates, "73P-B")
        assert {c.designation for c in exact} == {"73P-B"}
        assert len(exact) == 3

    def test_match_is_case_insensitive(self):
        candidates = parse_ambiguity_table(fixture("ambiguous_73P.txt"))
        assert len(select_exact(candidates, "73p")) == 7


class TestRankByEpoch:
    def test_anchors_to_requested_date_not_today(self):
        candidates = parse_ambiguity_table(fixture("ambiguous_29P.txt"))
        # Apparitions on record: 1908 1925 1941 1957 1974 2007 2022
        best_1950 = rank_by_epoch(candidates, datetime(1950, 1, 1))[0]
        best_2026 = rank_by_epoch(candidates, datetime(2026, 1, 1))[0]
        assert best_1950.epoch_year == 1957
        assert best_2026.epoch_year == 2022

    def test_candidates_without_epoch_sort_last(self):
        candidates = parse_ambiguity_table(fixture("ambiguous_name_Smith.txt"))
        ranked = rank_by_epoch(candidates, datetime(2026, 1, 1))
        assert ranked[-1].epoch_year is None


class TestDesignationHeuristics:
    @pytest.mark.parametrize(
        "designation",
        ["73P", "73P-C", "29P", "1P", "3I", "P/2020 MK4", "C/2019 K7", "D/1993 F2"],
    )
    def test_recognises_comets(self, designation):
        assert looks_like_comet(designation)

    @pytest.mark.parametrize("designation", ["433", "2001 RB85", "Eros", "Ceres"])
    def test_rejects_non_comets(self, designation):
        assert not looks_like_comet(designation)

    def test_detects_fragment_suffix(self):
        assert has_fragment_suffix("73P-C")
        assert has_fragment_suffix("73P-BU")
        assert not has_fragment_suffix("73P")


class TestCountPoints:
    def test_counts_inclusive_endpoints(self):
        assert count_points(datetime(2026, 1, 1, 0, 0), datetime(2026, 1, 1, 0, 10), "1m") == 11

    @pytest.mark.parametrize("step", ["1x", "m", "", "-1m", "0m"])
    def test_rejects_malformed_step(self, step):
        with pytest.raises(ValueError):
            count_points(datetime(2026, 1, 1), datetime(2026, 1, 2), step)

    def test_rejects_reversed_range(self):
        with pytest.raises(ValueError):
            count_points(datetime(2026, 1, 2), datetime(2026, 1, 1), "1m")

    def test_large_range_is_counted_not_truncated(self):
        assert count_points(datetime(2026, 1, 1), datetime(2027, 1, 1), "1m") > 500_000


class TestNormalize:
    def test_comet_uses_total_magnitude(self):
        raw = Table.read(FIXTURES / "eph_comet_90000395.ecsv").to_pandas()
        out = normalize(raw)
        assert out["mag_kind"].iloc[0] == "T"
        assert out["mag"].notna().all()

    def test_asteroid_uses_v_magnitude(self):
        raw = Table.read(FIXTURES / "eph_asteroid_433.ecsv").to_pandas()
        out = normalize(raw)
        assert out["mag_kind"].iloc[0] == "V"
        assert out["mag"].notna().all()

    def test_ellipse_comes_from_quantity_37_not_ra_dec_sigmas(self):
        raw = Table.read(FIXTURES / "eph_comet_90000395.ecsv").to_pandas()
        out = normalize(raw)
        assert out["smaa_arcsec"].iloc[0] == pytest.approx(0.123, abs=1e-3)
        assert out["smia_arcsec"].iloc[0] == pytest.approx(0.022, abs=1e-3)
        assert out["theta_deg"].iloc[0] == pytest.approx(-27.428, abs=1e-3)
        # The axis-aligned box the old code drew is a different, rounder shape.
        assert out["ra_3sigma"].iloc[0] != out["smaa_arcsec"].iloc[0]

    def test_carries_targetname(self):
        raw = Table.read(FIXTURES / "eph_comet_90000395.ecsv").to_pandas()
        assert "Schwassmann-Wachmann" in normalize(raw).attrs["targetname"]


class TestTransitRow:
    """Horizons drops a comma on the row where the target transits."""

    def test_repaired_text_parses(self):
        from astroquery.jplhorizons import Horizons

        from skypath.horizons import repair_marker_columns

        raw = fixture("raw_3I_transit.txt")
        assert ", tm," in raw  # the recorded response really has the defect
        fixed = repair_marker_columns(raw)
        assert ", tm," not in fixed

        class Response:
            text = fixed

            def raise_for_status(self):
                pass

        client = Horizons(id="3I", location="X05")
        client.query_type = "ephemerides"
        table = client._parse_result(Response())
        assert len(table) == 7
        transit = table[table["datetime_str"] == "2025-Jul-13 03:05"]
        assert len(transit) == 1
        assert transit["RA"][0] == pytest.approx(265.20768)
        assert transit["lunar_presence"][0] == "m"

    def test_untouched_when_no_defect(self):
        from skypath.horizons import repair_marker_columns

        raw = fixture("raw_3I_transit.txt")
        clean = raw.replace(", tm,", ", ,m,")
        assert repair_marker_columns(clean) == clean


class TestEllipseOrientation:
    """Theta is measured from the RA axis, not from north.

    The RA and Dec 3-sigma extents Horizons reports separately (quantity 36)
    are the projections of the 37 ellipse, so they pin down the orientation:
    sigma_RA^2 = a^2 sin^2(PA) + b^2 cos^2(PA) for PA measured from north.
    """

    def test_pa_reproduces_ra_dec_sigmas(self):
        import numpy as np

        table = Table.read(FIXTURES / "eph_comet_90000395.ecsv", format="ascii.ecsv")
        out = normalize(table.to_pandas())
        pa = np.radians(out["pa_deg"].astype(float))
        a, b = out["smaa_arcsec"].astype(float), out["smia_arcsec"].astype(float)
        sig_ra = np.sqrt((a * np.sin(pa)) ** 2 + (b * np.cos(pa)) ** 2)
        sig_dec = np.sqrt((a * np.cos(pa)) ** 2 + (b * np.sin(pa)) ** 2)
        # Horizons rounds to 0.001", so allow a few thousandths.
        assert np.allclose(sig_ra, out["ra_3sigma"].astype(float), atol=0.005)
        assert np.allclose(sig_dec, out["dec_3sigma"].astype(float), atol=0.005)

    def test_pa_range(self):
        table = Table.read(FIXTURES / "eph_comet_90000395.ecsv", format="ascii.ecsv")
        out = normalize(table.to_pandas())
        assert ((out["pa_deg"] >= 0) & (out["pa_deg"] < 180)).all()


def _parse_fixture(name: str):
    """Run a recorded Horizons response through the same path as a live query."""
    from astroquery.jplhorizons import Horizons

    from skypath.horizons import normalize, repair_marker_columns

    class Response:
        text = repair_marker_columns(fixture(name))

        def raise_for_status(self):
            pass

    client = Horizons(id="3I", location="X05")
    client.query_type = "ephemerides"
    return normalize(client._parse_result(Response()).to_pandas())


class TestObservabilityColumns:
    """3I from X05, 2025-07-12 22:00 to 07-13 11:00 UT every 20 min (recorded 2026-12-25)."""

    def test_whole_night_parses_including_transit_and_set_rows(self):
        raw = fixture("raw_3I_night.txt")
        assert ", tm," in raw and ", sm," in raw  # the recorded response has both markers
        track = _parse_fixture("raw_3I_night.txt")
        assert len(track) == 40

    def test_twilight_sequence_from_solar_flag(self):
        track = _parse_fixture("raw_3I_night.txt").set_index("time")
        assert track.loc["2025-Jul-12 22:00", "sky"] == "day"
        assert track.loc["2025-Jul-12 22:20", "sky"] == "civil"
        assert track.loc["2025-Jul-12 22:40", "sky"] == "nautical"
        assert track.loc["2025-Jul-12 23:00", "sky"] == "astronomical"
        assert track.loc["2025-Jul-13 03:20", "sky"] == "night"  # the transit row keeps its flag
        assert track.loc["2025-Jul-13 11:00", "sky"] == "nautical"

    def test_altitude_airmass_and_moon(self):
        track = _parse_fixture("raw_3I_night.txt").set_index("time")
        assert track.loc["2025-Jul-13 03:00", "alt_deg"] == pytest.approx(78.226296)
        assert track.loc["2025-Jul-13 03:00", "airmass"] == pytest.approx(1.021)
        assert pd.isna(track.loc["2025-Jul-13 10:00", "airmass"])  # 999 below the horizon
        assert track.loc["2025-Jul-13 03:00", "moon_sep_deg"] == pytest.approx(53.9)
        assert track.loc["2025-Jul-13 03:00", "moon_illum_pct"] > 90
        assert not track.loc["2025-Jul-12 23:00", "moon_up"]
        assert track.loc["2025-Jul-13 00:00", "moon_up"]


class TestMarkerRepair:
    HEADER = (" Date__(UT)__HR:MN, Date_________JDUT, , , R.A._(ICRF), DEC_(ICRF),\n"
              "*****\n$$SOE\n{row}\n$$EOE\n")

    @pytest.mark.parametrize(
        "row, sun, moon",
        [
            (" 2025-Jul-13 03:05, 2460869.628472222, tm,   265.20768,  -18.45,", " ", "m"),
            (" 2025-Jul-13 10:00, 2460869.916666667,As ,   265.03289,  -18.43,", "A", " "),
            (" 2025-Jul-12 23:00, 2460869.458333333,*rm,   265.31083,  -18.46,", "*", "m"),
        ],
    )
    def test_marker_in_twilight_or_daylight_keeps_both_flags(self, row, sun, moon):
        from skypath.horizons import repair_marker_columns

        fixed = repair_marker_columns(self.HEADER.format(row=row))
        fields = fixed.split("$$SOE\n")[1].split("\n")[0].split(",")
        assert fields[2] == sun and fields[3] == moon
        assert fixed.count(",") == self.HEADER.format(row=row).count(",") + 1
