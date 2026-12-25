"""Good/bad verdicts per step (no network)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from skypath import observability as O


def track(**cols):
    n = len(next(iter(cols.values())))
    base = {"time": [f"2025-Jul-13 0{i}:00" for i in range(n)]}
    return pd.DataFrame({**base, **cols})


def test_every_check_can_fail_and_is_named():
    t = track(alt_deg=[60.0, 20.0, 60.0, 60.0], sky=["night", "night", "day", "night"],
              moon_sep_deg=[90.0, 90.0, 90.0, 10.0], moon_up=[True, True, True, True])
    a = O.assess(t)
    assert a["good"].tolist() == [True, False, False, False]
    assert a["reasons"].tolist() == ["", "altitude 20°", "sky: day", "Moon 10° away"]


def test_numpy_bool_columns_still_fail_checks():
    # Regression: with no missing values pandas stores numpy bools, and an
    # `is False` test silently passed every step.
    t = track(alt_deg=[10.0, 10.0], sky=["day", "day"], moon_sep_deg=[5.0, 5.0], moon_up=[True, True])
    assert not O.assess(t)["good"].any()


def test_moon_below_horizon_does_not_count():
    t = track(alt_deg=[60.0], sky=["night"], moon_sep_deg=[5.0], moon_up=[False])
    assert O.assess(t)["good"].tolist() == [True]


@pytest.mark.parametrize("limit, good", [("night", [True, False, False]),
                                         ("astronomical", [True, True, False]),
                                         ("any", [True, True, True])])
def test_sky_limit(limit, good):
    t = track(alt_deg=[60.0] * 3, sky=["night", "astronomical", "day"], moon_sep_deg=[90.0] * 3,
              moon_up=[False] * 3)
    assert O.assess(t, constraints=O.Constraints(sky=limit))["good"].tolist() == good


def test_missing_altitude_is_not_a_failure():
    # Geocentric (500) has no altitude; the check is reported as unknown.
    t = track(alt_deg=[np.nan], sky=[None], moon_sep_deg=[np.nan], moon_up=[None])
    a = O.assess(t)
    assert a["good"].tolist() == [True]
    assert a["alt_ok"].tolist() == [None]


def test_limits_can_be_switched_off():
    t = track(alt_deg=[5.0], sky=["night"], moon_sep_deg=[1.0], moon_up=[True])
    c = O.Constraints(min_alt_deg=None, min_moon_sep_deg=None)
    assert O.assess(t, constraints=c)["good"].tolist() == [True]


def test_star_conflicts_join_the_verdict():
    t = track(alt_deg=[60.0, 60.0], sky=["night"] * 2, moon_sep_deg=[90.0] * 2, moon_up=[True] * 2)
    conflicts = pd.DataFrame({"conflict": [False, True]})
    a = O.assess(t, conflicts)
    assert a["good"].tolist() == [True, False]
    assert a["reasons"][1] == "on a bright star"


def test_good_windows_collapse_runs():
    a = pd.DataFrame({"time": list("abcdef"), "good": [True, True, False, True, False, True]})
    assert O.good_windows(a) == [{"start": "a", "stop": "b", "steps": 2},
                                 {"start": "d", "stop": "d", "steps": 1},
                                 {"start": "f", "stop": "f", "steps": 1}]


def test_unknown_sky_limit_rejected():
    with pytest.raises(ValueError, match="sky must be one of"):
        O.Constraints(sky="dusk")
