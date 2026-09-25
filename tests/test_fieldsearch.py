"""Offline tests against a recorded SkyBoT cone search."""

from __future__ import annotations

import pathlib
from datetime import datetime

import pytest
from astropy.table import Table

from skypath.fieldsearch import COLUMNS, cone_search, normalize

FIXTURES = pathlib.Path(__file__).parent / "fixtures"


@pytest.fixture
def cone():
    return normalize(Table.read(FIXTURES / "skybot_cone.ecsv").to_pandas())


class TestNormalize:
    def test_has_expected_columns(self, cone):
        assert list(cone.columns) == COLUMNS

    def test_finds_the_comet_in_the_field(self, cone):
        comets = cone[cone["is_comet"]]
        assert len(comets) == 1
        assert comets["name"].iloc[0] == "29P"

    def test_classifies_asteroids_as_non_comets(self, cone):
        assert not cone[cone["dyn_class"].str.startswith("MB>")]["is_comet"].any()

    def test_dynamical_classes_are_preserved_for_filtering(self, cone):
        classes = set(cone["dyn_class"])
        assert "Comet" in classes
        assert any(c.startswith("NEA>") for c in classes)

    def test_carries_uncertainty_and_rates(self, cone):
        row = cone[cone["name"] == "29P"].iloc[0]
        assert row["posunc_arcsec"] == pytest.approx(0.87, abs=1e-2)
        assert row["mag"] == pytest.approx(13.1, abs=1e-2)


class TestValidation:
    @pytest.mark.parametrize("radius", [0, -5, 61, 1000])
    def test_rejects_out_of_range_radius(self, radius):
        with pytest.raises(ValueError, match="radius"):
            cone_search(188.0, -10.8, radius, datetime(2026, 11, 13))

    @pytest.mark.parametrize("dec", [-91, 91])
    def test_rejects_out_of_range_dec(self, dec):
        with pytest.raises(ValueError, match="dec"):
            cone_search(188.0, dec, 10, datetime(2026, 11, 13))

    @pytest.mark.parametrize("ra", [-1, 360, 400])
    def test_rejects_out_of_range_ra(self, ra):
        with pytest.raises(ValueError, match="ra"):
            cone_search(ra, -10.8, 10, datetime(2026, 11, 13))
