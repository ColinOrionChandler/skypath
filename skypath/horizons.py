"""JPL Horizons ephemeris queries with correct comet target resolution."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta

import pandas as pd
from astroquery.jplhorizons import Horizons

# 1 RA/Dec, 3 rates, 4 az/el, 8 airmass, 9 magnitude, 23 solar elongation,
# 25 Moon distance + illumination, 36/37 positional uncertainty, 41 true anomaly.
QUANTITIES = "1,3,4,8,9,23,25,36,37,41"

# Horizons' solar-presence flag, as a word.
SUN_FLAGS = {"*": "day", "C": "civil", "N": "nautical", "A": "astronomical", " ": "night", "": "night"}

MAX_POINTS = 5000

_AMBIGUOUS_MARKER = "Ambiguous target name"

# 73P, 73P-C, 29P, 1P, 3I (interstellar), and provisional forms like P/2020 MK4
_NUMBERED_COMET = re.compile(r"^\d+[PDI](-[A-Z]+)?$", re.IGNORECASE)
_PROVISIONAL_COMET = re.compile(r"^[PCDXAI]/", re.IGNORECASE)
_FRAGMENT_SUFFIX = re.compile(r"-[A-Z]+$", re.IGNORECASE)

_STEP = re.compile(r"^(\d+)([smhd])$")
_STEP_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


@dataclass(frozen=True)
class Candidate:
    """One row of a Horizons "Ambiguous target name" table."""

    record: str
    epoch_year: int | None
    designation: str
    primary_desig: str | None
    name: str | None


class AmbiguousTarget(Exception):
    """Horizons matched several records and we will not guess between them."""

    def __init__(self, query: str, candidates: tuple[Candidate, ...]):
        self.query = query
        self.candidates = candidates
        super().__init__(
            f"{query!r} matches {len(candidates)} Horizons records; "
            "choose one by record number."
        )


def looks_like_comet(designation: str) -> bool:
    d = designation.strip()
    return bool(_NUMBERED_COMET.match(d) or _PROVISIONAL_COMET.match(d))


def has_fragment_suffix(designation: str) -> bool:
    return bool(_FRAGMENT_SUFFIX.search(designation.strip()))


def parse_ambiguity_table(message: str) -> tuple[Candidate, ...]:
    """Parse the fixed-width candidate table out of a Horizons ambiguity error.

    Column positions are derived from the run of dashes under the header, and
    columns are identified by header text. Both observed layouts are handled:
    the designation search puts ">MATCH DESIG<" third, the name search puts
    ">MATCH NAME<" fourth.
    """
    lines = message.splitlines()

    # The separator is runs of dashes split by spaces, e.g. "  ----  ------".
    dash_idx = next(
        (
            i
            for i, line in enumerate(lines)
            if "-" in line and set(line.strip()) <= {"-", " "}
        ),
        None,
    )
    if dash_idx is None or dash_idx == 0:
        return ()

    spans = [(m.start(), m.end()) for m in re.finditer(r"-+", lines[dash_idx])]
    header = lines[dash_idx - 1]

    def cell(row: str, index: int) -> str:
        start, end = spans[index]
        # The final column holds free-text names that may run past the dashes.
        return (row[start:] if index == len(spans) - 1 else row[start:end]).strip()

    labels = [header[s:e].strip() for s, e in spans]
    by_label = {label.upper(): i for i, label in enumerate(labels)}

    match_idx = next(
        (i for label, i in by_label.items() if label.startswith(">MATCH")), None
    )
    if match_idx is None:
        return ()

    record_idx = by_label.get("RECORD #")
    epoch_idx = by_label.get("EPOCH-YR")
    primary_idx = by_label.get("PRIMARY DESIG")
    name_idx = by_label.get("NAME")

    candidates = []
    for row in lines[dash_idx + 1 :]:
        if not row.strip():
            continue
        record = cell(row, record_idx) if record_idx is not None else ""
        if not record.isdigit():
            continue

        # Asteroid records frequently have no epoch year.
        epoch_raw = cell(row, epoch_idx) if epoch_idx is not None else ""
        epoch_year = int(epoch_raw) if epoch_raw.isdigit() else None

        candidates.append(
            Candidate(
                record=record,
                epoch_year=epoch_year,
                designation=cell(row, match_idx),
                primary_desig=cell(row, primary_idx) if primary_idx is not None else None,
                name=cell(row, name_idx) if name_idx is not None else None,
            )
        )

    return tuple(candidates)


def select_exact(
    candidates: tuple[Candidate, ...], designation: str
) -> tuple[Candidate, ...]:
    """Keep only candidates whose match column equals the designation.

    Horizons prefix-matches, so a query for "73P" also returns fragments
    73P-A..73P-W, and "73P-B" also returns 73P-BA..73P-BY. Ranking the raw
    table by epoch year therefore silently returns a fragment instead of the
    comet that was asked for.
    """
    wanted = designation.strip().upper()
    return tuple(c for c in candidates if c.designation.strip().upper() == wanted)


def rank_by_epoch(
    candidates: tuple[Candidate, ...], when: datetime
) -> tuple[Candidate, ...]:
    """Order candidates by apparition epoch closest to the observation date."""
    target_year = when.year
    return tuple(
        sorted(
            candidates,
            key=lambda c: (
                c.epoch_year is None,
                abs((c.epoch_year or 0) - target_year),
                -(c.epoch_year or 0),
            ),
        )
    )


def count_points(start: datetime, stop: datetime, step: str) -> int:
    """Number of ephemeris rows a start/stop/step would produce."""
    match = _STEP.match(step.strip())
    if not match:
        raise ValueError(f"step must look like '1m', '30s', '2h', '1d'; got {step!r}")
    amount, unit = int(match.group(1)), match.group(2)
    if amount <= 0:
        raise ValueError(f"step must be positive; got {step!r}")
    if stop < start:
        raise ValueError("stop must not precede start")

    span = (stop - start) / timedelta(seconds=amount * _STEP_SECONDS[unit])
    return int(span) + 1


def _comet_kwargs(designation: str) -> dict:
    """Horizons flags that disambiguate comets.

    These only apply to comets; Horizons rejects them for other body types.
    `no_fragments` is what keeps a query for "73P" from returning 73P-BU, and
    is deliberately not sent when the caller asked for a fragment by name.
    """
    if not looks_like_comet(designation):
        return {}
    kwargs = {"closest_apparition": True}
    if not has_fragment_suffix(designation):
        kwargs["no_fragments"] = True
    return kwargs


def repair_marker_columns(text: str) -> str:
    """Restore the comma Horizons drops when it writes a rise/transit/set marker.

    Each CSV row normally carries two one-character flag fields after the JD,
    solar presence and lunar presence (e.g. ", ,m," or ",A, ,"). When the
    target rises, transits or sets, Horizons writes the marker (r, t or s) in
    place of the comma between them (", tm," or ",Ar ,"), so that row is one
    column short and astroquery cannot read the table at all. The repaired
    row keeps both flags and drops the marker.
    """
    start, end = text.find("$$SOE"), text.find("$$EOE")
    if start < 0 or end < 0:
        return text
    header_line = text[:start].rstrip().splitlines()[-2]
    expected = header_line.count(",")

    rows = text[start + len("$$SOE") : end].split("\n")
    fixed = []
    for row in rows:
        fields = row.split(",")
        if (
            row.strip()
            and row.count(",") == expected - 1
            and len(fields) > 2
            and len(fields[2]) == 3
            and fields[2][1] in "rtse"
        ):
            flags = fields[2]
            fields[2:3] = [flags[0], flags[2]]
            row = ",".join(fields)
        fixed.append(row)
    return text[: start + len("$$SOE")] + "\n".join(fixed) + text[end:]


def _query(target: str, location: str, epochs: dict, id_type: str | None, **kwargs):
    client = Horizons(id=target, location=location, epochs=epochs, id_type=id_type)
    response = client.ephemerides_async(quantities=QUANTITIES, **kwargs)
    repaired = repair_marker_columns(response.text)
    if repaired != response.text:
        response._content = repaired.encode(response.encoding or "utf-8")
    return client._parse_result(response)


def ephemeris(
    designation: str,
    obs_code: str,
    start: datetime,
    stop: datetime,
    step: str,
) -> pd.DataFrame:
    """Fetch an ephemeris, resolving comet designations unambiguously.

    Raises AmbiguousTarget when several records match exactly, so the caller
    can present a choice rather than have one guessed for it.
    """
    points = count_points(start, stop, step)
    if points > MAX_POINTS:
        raise ValueError(
            f"request would return {points} points, above the {MAX_POINTS} limit; "
            "use a coarser step or a shorter range"
        )

    epochs = {
        "start": start.strftime("%Y-%m-%d %H:%M"),
        "stop": stop.strftime("%Y-%m-%d %H:%M"),
        "step": step,
    }
    is_comet = looks_like_comet(designation)
    id_type = "designation" if is_comet else None

    try:
        table = _query(
            designation, obs_code, epochs, id_type, **_comet_kwargs(designation)
        )
    except ValueError as exc:
        if _AMBIGUOUS_MARKER not in str(exc):
            raise
        exact = select_exact(parse_ambiguity_table(str(exc)), designation)
        if len(exact) != 1:
            raise AmbiguousTarget(designation, rank_by_epoch(exact, start)) from exc
        # A single exact match is not a guess, so resolve it silently.
        table = _query(exact[0].record, obs_code, epochs, None)

    return normalize(table.to_pandas())


def ephemeris_by_record(
    record: str, obs_code: str, start: datetime, stop: datetime, step: str
) -> pd.DataFrame:
    """Fetch an ephemeris for a Horizons record number chosen from a candidate list."""
    points = count_points(start, stop, step)
    if points > MAX_POINTS:
        raise ValueError(
            f"request would return {points} points, above the {MAX_POINTS} limit"
        )
    epochs = {
        "start": start.strftime("%Y-%m-%d %H:%M"),
        "stop": stop.strftime("%Y-%m-%d %H:%M"),
        "step": step,
    }
    return normalize(_query(record, obs_code, epochs, None).to_pandas())


def normalize(raw: pd.DataFrame) -> pd.DataFrame:
    """Reduce a Horizons table to the columns the viewer needs.

    Magnitude column names depend on body type: asteroids report V, comets
    report Tmag (total) and Nmag (nuclear). The error ellipse comes from
    quantity 37 (SMAA/SMIA/Theta), not from the RA/Dec sigmas of quantity 36,
    which describe an axis-aligned box rather than the real ellipse. Theta is
    not a position angle; use the derived `pa_deg` column for plotting.
    """
    out = pd.DataFrame(
        {
            "time": raw["datetime_str"],
            "ra_deg": raw["RA"],
            "dec_deg": raw["DEC"],
            "ra_rate": raw.get("RA_rate"),
            "dec_rate": raw.get("DEC_rate"),
            "smaa_arcsec": raw["SMAA_3sigma"],
            "smia_arcsec": raw["SMIA_3sigma"],
            "theta_deg": raw["Theta_3sigma"],
            "ra_3sigma": raw.get("RA_3sigma"),
            "dec_3sigma": raw.get("DEC_3sigma"),
        }
    )

    # Horizons measures Theta from the +RA (east) axis toward +Dec (north).
    # Plotting tools, Aladin Lite included, want the astronomical position
    # angle measured from north through east, so convert once here.
    out["pa_deg"] = (90.0 - out["theta_deg"].astype(float)) % 180.0

    if "targetname" in raw.columns and len(raw):
        out.attrs["targetname"] = str(raw["targetname"].iloc[0])

    for column, kind in (("V", "V"), ("Tmag", "T"), ("Nmag", "N")):
        if column in raw.columns and raw[column].notna().any():
            out["mag"] = raw[column]
            out["mag_kind"] = kind
            break
    else:
        out["mag"] = pd.NA
        out["mag_kind"] = None

    if "true_anom" in raw.columns:
        out["true_anom_deg"] = raw["true_anom"]

    # Observability (quantities 4, 8, 23, 25 and the solar/lunar flags). A
    # geocentric or space-based observer has no altitude; those stay NaN.
    def num(column):
        if column not in raw.columns:
            return pd.Series(float("nan"), index=raw.index)
        values = pd.to_numeric(pd.Series(raw[column]).astype("string").str.strip(), errors="coerce")
        return values.astype("float64")  # plain floats, NaN for missing (not pandas' nullable Float64)

    out["alt_deg"] = num("EL")
    out["az_deg"] = num("AZ")
    airmass = num("airmass")
    out["airmass"] = airmass.where(airmass < 99.0)  # Horizons writes 999 below the horizon
    out["sun_elong_deg"] = num("elong")
    out["moon_sep_deg"] = num("lunar_elong")
    out["moon_illum_pct"] = num("lunar_illum")
    if "solar_presence" in raw.columns:
        flags = pd.Series(raw["solar_presence"]).astype("string").fillna("").str.strip()
        out["sky"] = flags.map(lambda f: SUN_FLAGS.get(f, "night")).astype(object)
    else:
        out["sky"] = None
    if "lunar_presence" in raw.columns:
        out["moon_up"] = pd.Series(raw["lunar_presence"]).astype("string").fillna("").str.strip().isin(["m", "M"])
    else:
        out["moon_up"] = None

    return out
