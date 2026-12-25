"""`skyview` on the command line.

    skyview plan 3I --obs X05 --start "2025-07-12 22:00" --stop "2025-07-13 11:00" --step 10m
    skyview plan 3I ... --stars 16 --mask 5 --format csv -o 3I.csv
    skyview plan 3I ... --camera lsstcam --point-at "2025-07-13 03:30" --chart 3I.png
    skyview field 265.23 -18.45 --time "2025-07-13 03:00" --obs X05
    skyview serve --port 8050

Exit status: 0 on success, 2 for bad input or an ambiguous name (the
candidates are printed; rerun with --record), 1 if a service failed.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone

import pandas as pd

from skypath import chart, horizons, instruments, observability, plan as planmod, stars

TIME_FORMATS = ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d")


def parse_time(value: str, *, relative_to: datetime | None = None) -> datetime:
    """UTC time. Also accepts "now" and, for --stop, an offset like "+6h" or "+30m"."""
    v = value.strip()
    if v.lower() == "now":
        return datetime.now(timezone.utc).replace(tzinfo=None, second=0, microsecond=0)
    if v.startswith("+") and relative_to is not None and v[-1] in "mhd" and v[1:-1].replace(".", "", 1).isdigit():
        unit = {"m": "minutes", "h": "hours", "d": "days"}[v[-1]]
        return relative_to + timedelta(**{unit: float(v[1:-1])})
    for fmt in TIME_FORMATS:
        try:
            return datetime.strptime(v, fmt)
        except ValueError:
            continue
    raise argparse.ArgumentTypeError(f"time must look like 'YYYY-MM-DD HH:MM' (UTC), 'now' or '+6h'; got {value!r}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="skyview", description="Finder charts and good/bad-time lists for comets and asteroids.")
    sub = p.add_subparsers(dest="command", required=True)

    pl = sub.add_parser("plan", help="when to observe a target, and what is in the way")
    pl.add_argument("target", nargs="?", help="designation, e.g. 3I, 73P-C, 'P/2020 MK4', 433")
    pl.add_argument("--record", help="Horizons record number (from the list an ambiguous name prints)")
    pl.add_argument("--obs", default="500", help="MPC observatory code (default 500, geocentre)")
    pl.add_argument("--start", default="now", help="UTC start: 'YYYY-MM-DD HH:MM' or 'now' (default)")
    pl.add_argument("--stop", default="+12h", help="UTC stop, or an offset from start like '+6h' (default +12h)")
    pl.add_argument("--step", default="5m", help="ephemeris step, e.g. 1m, 5m, 1h (default 5m)")

    g = pl.add_argument_group("bright stars (Gaia DR3)")
    g.add_argument("--stars", type=float, default=stars.DEFAULT_MAG_LIMIT, metavar="G",
                   help=f"flag stars brighter than this G (default {stars.DEFAULT_MAG_LIMIT:g})")
    g.add_argument("--mask", type=float, default=stars.DEFAULT_RADIUS_ARCSEC, metavar="ARCSEC",
                   help=f"mask radius for a star at the limit (default {stars.DEFAULT_RADIUS_ARCSEC:g})")
    g.add_argument("--no-stars", action="store_true", help="skip the star check")

    o = pl.add_argument_group("observability")
    o.add_argument("--min-alt", type=float, default=observability.DEFAULT_MIN_ALT_DEG, metavar="DEG",
                   help=f"minimum altitude (default {observability.DEFAULT_MIN_ALT_DEG:g})")
    o.add_argument("--min-moon", type=float, default=observability.DEFAULT_MIN_MOON_SEP_DEG, metavar="DEG",
                   help=f"minimum distance from the Moon when it is up (default {observability.DEFAULT_MIN_MOON_SEP_DEG:g})")
    o.add_argument("--sky", default=observability.DEFAULT_SKY, choices=list(observability.SKY_LIMITS),
                   help=f"brightest sky allowed (default {observability.DEFAULT_SKY} twilight)")
    o.add_argument("--no-alt", action="store_true", help="ignore altitude")
    o.add_argument("--no-moon", action="store_true", help="ignore the Moon")

    c = pl.add_argument_group("camera footprint")
    c.add_argument("--camera", choices=[*instruments.PRESETS, "rect"], help="draw a camera and report chip gaps")
    c.add_argument("--camera-size", nargs=2, type=float, metavar=("W", "H"), help="arcmin, for --camera rect")
    c.add_argument("--point-at", metavar="TIME", help="centre the camera on the target at this UTC time")
    c.add_argument("--center", nargs=2, type=float, metavar=("RA", "DEC"), help="or centre it here (deg)")
    c.add_argument("--rot", type=float, default=0.0, metavar="DEG", help="camera rotation, north through east (default 0)")

    out = pl.add_argument_group("output")
    out.add_argument("--format", choices=["text", "csv", "json"], default="text")
    out.add_argument("-o", "--output", help="write the table/JSON here instead of the terminal")
    out.add_argument("--all", action="store_true", help="text format: list every step, not only the summary")
    out.add_argument("--chart", metavar="FILE", help="also write a finder chart (.png or .pdf)")
    out.add_argument("--survey", default=chart.DEFAULT_SURVEY, help=f"chart background HiPS (default {chart.DEFAULT_SURVEY})")
    out.add_argument("--field", type=float, metavar="ARCMIN", help="chart width (default: fit the track)")

    f = sub.add_parser("field", help="known asteroids and comets in a cone (IMCCE SkyBoT)")
    f.add_argument("ra", type=float, help="deg")
    f.add_argument("dec", type=float, help="deg")
    f.add_argument("--time", required=True, help="UTC, 'YYYY-MM-DD HH:MM' or 'now'")
    f.add_argument("--radius", type=float, default=10.0, help="arcmin (default 10)")
    f.add_argument("--obs", default="500")
    f.add_argument("--format", choices=["text", "csv", "json"], default="text")
    f.add_argument("-o", "--output")

    s = sub.add_parser("serve", help="run the SkyView web page locally")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8050)
    return p


def main(argv: list[str] | None = None) -> int:
    import warnings

    # Library deprecation notices mean nothing to someone planning a night.
    warnings.filterwarnings("ignore", category=DeprecationWarning)
    try:
        from astropy.utils.exceptions import AstropyWarning

        warnings.filterwarnings("ignore", category=AstropyWarning)
    except ImportError:
        pass
    args = build_parser().parse_args(argv)
    try:
        if args.command == "plan":
            return _plan(args)
        if args.command == "field":
            return _field(args)
        if args.command == "serve":
            return _serve(args)
    except horizons.AmbiguousTarget as exc:
        _err(str(exc))
        for cand in exc.candidates:
            _err(f"  --record {cand.record:<10} {cand.designation}"
                 f"{'  epoch ' + str(cand.epoch_year) if cand.epoch_year else ''}{'  ' + cand.name if cand.name else ''}")
        return 2
    except (ValueError, argparse.ArgumentTypeError) as exc:
        _err(f"skyview: {exc}")
        return 2
    except Exception as exc:  # noqa: BLE001 - network services fail in many ways
        _err(f"skyview: {type(exc).__name__}: {exc}")
        return 1
    return 2


def _plan(args) -> int:
    if not args.target and not args.record:
        raise ValueError("give a target designation (or --record)")
    start = parse_time(args.start)
    stop = parse_time(args.stop, relative_to=start)
    constraints = observability.Constraints(
        min_alt_deg=None if args.no_alt else args.min_alt,
        min_moon_sep_deg=None if args.no_moon else args.min_moon,
        sky=args.sky,
    )
    star_check = None if args.no_stars else planmod.StarCheck(args.stars, args.mask)
    if args.format == "text" and sys.stderr.isatty():
        _err("Querying JPL Horizons" + ("" if args.no_stars else " and Gaia") + "…")
    result = planmod.plan(args.target, args.obs, start, stop, args.step, record=args.record,
                          star_check=star_check, constraints=constraints)

    camera = pointing = None
    if args.camera:
        camera = instruments.get(args.camera, *(args.camera_size or (None, None)))
        if args.center:
            pointing = planmod.Pointing(args.center[0], args.center[1], args.rot)
        else:
            when = args.point_at or _first_good_time(result)
            ra, dec, _ = result.position_at(when)
            pointing = planmod.Pointing(ra, dec, args.rot)

    if args.chart:
        fmt = "pdf" if args.chart.lower().endswith(".pdf") else "png"
        data = chart.finder_chart(result, survey=args.survey, fmt=fmt, camera=camera,
                                  pointing=None if pointing is None else (pointing.ra_deg, pointing.dec_deg, pointing.rot_deg),
                                  field_arcmin=args.field)
        with open(args.chart, "wb") as fh:
            fh.write(data)

    table = result.table()
    if camera is not None:
        cam = result.camera_check(camera, pointing)
        table["detector"] = cam["detector"].to_numpy()
        table["edge_arcsec"] = cam["edge_arcsec"].round(1).to_numpy()

    if args.format == "json":
        text = json.dumps(result.to_dict(camera, pointing), indent=1)
    elif args.format == "csv":
        text = table.to_csv(index=False)
    else:
        text = _text_report(result, table, camera, pointing, every=args.all)
    _write(text, args.output)
    if args.chart:
        _err(f"Finder chart written to {args.chart}")
    return 0


def _first_good_time(result) -> str:
    if result.good_windows:
        return pd.Timestamp(datetime.strptime(result.good_windows[0]["start"], "%Y-%b-%d %H:%M")).strftime("%Y-%m-%d %H:%M")
    return result.start.strftime("%Y-%m-%d %H:%M")


def _text_report(result, table: pd.DataFrame, camera, pointing, every: bool) -> str:
    tr = result.track
    lines = []
    name = result.targetname or result.target
    lines.append(f"{name} from {result.obs}, {result.start:%Y-%m-%d %H:%M} → {result.stop:%Y-%m-%d %H:%M} UTC, every {result.step}")
    first = tr.iloc[0]
    bits = []
    if pd.notna(first.get("smaa_arcsec")):
        bits.append(f"3σ ellipse ≈ {first['smaa_arcsec']:.2f}″ × {first['smia_arcsec']:.2f}″")
    if pd.notna(first.get("mag")):
        bits.append(f"{first['mag_kind']}-mag {float(first['mag']):.1f}")
    if pd.notna(first.get("moon_illum_pct")):
        bits.append(f"Moon {float(first['moon_illum_pct']):.0f}% lit")
    if bits:
        lines.append(" · ".join(bits))
    c = result.constraints
    cons = [{"night": "dark sky", "any": "any sky"}.get(c.sky, f"sky no brighter than {c.sky} twilight")]
    if c.min_alt_deg is not None:
        cons.append(f"altitude ≥ {c.min_alt_deg:g}°")
    if c.min_moon_sep_deg is not None:
        cons.append(f"Moon ≥ {c.min_moon_sep_deg:g}° away")
    if result.star_check is not None:
        cons.append(f"Gaia G<{result.star_check.mag_limit:g} ({result.star_check.radius_arcsec:g}″ mask)")
    lines.append("Constraints: " + ", ".join(cons))
    if tr["alt_deg"].isna().all():
        lines.append("(No altitude for this observer code; altitude and twilight checks were skipped.)")
    if result.star_error:
        lines.append(f"Star check skipped: {result.star_error}")
    lines.append("")

    n = len(tr)
    n_good = int(result.assessment["good"].sum()) if result.assessment is not None else n
    lines.append(f"GOOD TIMES (UTC) — {n_good} of {n} steps")
    if result.good_windows:
        for w in result.good_windows:
            span = w["start"] if w["start"] == w["stop"] else f"{w['start']} → {w['stop'][-5:]}"
            lines.append(f"  {span}   ({w['steps']} step{'s' if w['steps'] != 1 else ''})")
    else:
        lines.append("  none")
    if result.star_windows:
        lines.append("")
        lines.append("ON A BRIGHT STAR (UTC)")
        for w in result.star_windows:
            span = w["start"] if w["start"] == w["stop"] else f"{w['start']} → {w['stop'][-5:]}"
            lines.append(f"  {span}   brightest G={w['brightest_mag']:.1f}")
    if camera is not None:
        on = table["detector"].notna()
        lines.append("")
        lines.append(f"CAMERA: {camera.label}, centre {pointing.ra_deg:.5f} {pointing.dec_deg:+.5f}, rot {pointing.rot_deg:g}°")
        lines.append(f"  on a detector at {int(on.sum())} of {n} steps; off silicon (gap or outside) at {int((~on).sum())}")
        if camera.note:
            lines.append(f"  note: {camera.note}")

    lines.append("")
    cols = ["time", "ra_deg", "dec_deg", "alt_deg", "airmass", "sky", "moon_sep_deg"]
    if result.conflicts is not None:
        cols += ["star_mag", "star_sep_arcsec"]
    if camera is not None:
        cols += ["detector"]
    cols += ["good", "why_not"]
    view = table[[c for c in cols if c in table.columns]].copy()
    if not every and len(view) > 40:
        k = -(-len(view) // 40)
        view = view.iloc[::k]
        lines.append(f"Every {k}th step shown; --all for every step, --format csv for a file.")
    view = view.rename(columns={"ra_deg": "RA", "dec_deg": "Dec", "alt_deg": "alt", "moon_sep_deg": "moon°",
                                "star_mag": "star G", "star_sep_arcsec": "sep″", "why_not": "why not"})
    digits = {"RA": 5, "Dec": 5, "alt": 1, "airmass": 2, "moon°": 0, "star G": 1, "sep″": 0}
    formatters = {col: (lambda v, d=d: "—" if pd.isna(v) else f"{v:.{d}f}") for col, d in digits.items() if col in view}
    lines.append(view.to_string(index=False, formatters=formatters, na_rep="—"))
    return "\n".join(lines) + "\n"


def _field(args) -> int:
    from skypath import fieldsearch

    when = parse_time(args.time)
    found = fieldsearch.cone_search(args.ra, args.dec, args.radius, when, args.obs)
    if args.format == "json":
        text = json.dumps({"objects": planmod.records(found)}, indent=1)
    elif args.format == "csv":
        text = found.to_csv(index=False)
    else:
        text = (f"{len(found)} known objects within {args.radius:g}′ of {args.ra:.4f} {args.dec:+.4f} at {when:%Y-%m-%d %H:%M} UTC\n"
                + (found.to_string(index=False) if len(found) else "") + "\n")
    _write(text, args.output)
    return 0


def _serve(args) -> int:
    try:
        import uvicorn
    except ImportError:
        _err("skyview serve needs the web extras: pip install 'skypath[web]'")
        return 1
    uvicorn.run("skypath.web.app:app", host=args.host, port=args.port)
    return 0


def _write(text: str, path: str | None) -> None:
    if path:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
    else:
        sys.stdout.write(text)


def _err(msg: str) -> None:
    print(msg, file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
