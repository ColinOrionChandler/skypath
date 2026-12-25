"""Printable finder chart: survey image, track, flagged steps, camera outline.

The image comes from CDS hips2fits, resampled onto a WCS we build here
(north up, east left), so the overlay is exact. If the image service cannot
be reached the chart is still drawn, on black with the Gaia stars as dots.
"""

from __future__ import annotations

import io
import json
import math

import matplotlib

matplotlib.use("Agg")
import matplotlib.patheffects as pe  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import requests  # noqa: E402
from astropy.wcs import WCS  # noqa: E402
from matplotlib.patches import Circle, Polygon  # noqa: E402

from skypath import instruments, stars  # noqa: E402

HIPS2FITS = "https://alasky.cds.unistra.fr/hips-image-services/hips2fits"
DEFAULT_SURVEY = "CDS/P/DSS2/color"
TIMEOUT_S = 90

# Dataviz reference palette, dark-mode steps (validated on a dark surface).
GOOD, STAR = "#3987e5", "#d95926"
NOT_OBSERVABLE = "#9a9a9a"
CAMERA = "#e8c547"

MIN_FIELD_ARCMIN = 4.0
MAX_FIELD_ARCMIN = 600.0
FORMATS = {"png": "image/png", "pdf": "application/pdf"}


def finder_chart(
    plan,
    *,
    survey: str = DEFAULT_SURVEY,
    fmt: str = "png",
    camera: instruments.Instrument | None = None,
    pointing: tuple[float, float, float] | None = None,
    field_arcmin: float | None = None,
    width_px: int = 1800,
    fetch_background=None,
) -> bytes:
    """Draw the chart for a skypath.plan.Plan and return the file bytes.

    `pointing` is (ra_deg, dec_deg, rot_deg) for the camera outline.
    `fetch_background(wcs, nx, ny, survey)` can be swapped out (tests, caching).
    """
    if fmt not in FORMATS:
        raise ValueError(f"format must be one of {', '.join(FORMATS)}")
    track = plan.track
    if not len(track):
        raise ValueError("no ephemeris points to draw")

    ra = track["ra_deg"].to_numpy(float)
    dec = track["dec_deg"].to_numpy(float)
    ra_c = float(ra[0] + np.mean((ra - ra[0] + 180.0) % 360.0 - 180.0)) % 360.0
    dec_c = float(np.mean(dec))
    xi, eta = instruments._to_plane(ra, dec, ra_c, dec_c)

    # Field: the track plus a margin, at least MIN_FIELD_ARCMIN, aspect ~2:1.
    span_x = float(np.nanmax(xi) - np.nanmin(xi))
    span_y = float(np.nanmax(eta) - np.nanmin(eta))
    width_am = field_arcmin or max(MIN_FIELD_ARCMIN, span_x / 0.84, span_y / 0.6 * 1.6)
    width_am = min(width_am, MAX_FIELD_ARCMIN)
    height_am = max(width_am / 1.6, min(span_y + 0.25 * width_am, width_am))
    nx = int(width_px)
    ny = int(round(nx * height_am / width_am))
    scale = width_am / 60.0 / nx  # deg per pixel

    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [ra_c, dec_c]
    wcs.wcs.crpix = [nx / 2 + 0.5, ny / 2 + 0.5]
    wcs.wcs.cdelt = [-scale, scale]

    fetch = fetch_background or fetch_hips
    try:
        img = fetch(wcs, nx, ny, survey)
        background_note = f"{survey} (CDS hips2fits)"
    except Exception as exc:  # noqa: BLE001 - any failure falls back to a plain chart
        background_note = f"survey image unavailable ({type(exc).__name__}); Gaia stars shown"
        img = None

    fig = plt.figure(figsize=(7.0, 7.0 * ny / nx))
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_facecolor("black")
    if img is not None:
        ax.imshow(img, origin="lower", interpolation="lanczos")
    ax.set_xlim(-0.5, nx - 0.5)
    ax.set_ylim(-0.5, ny - 0.5)
    ax.set_axis_off()
    halo = [pe.withStroke(linewidth=2.2, foreground="black")]
    px, py = wcs.world_to_pixel_values(ra, dec)

    if img is None and len(plan.stars):
        sx, sy = wcs.world_to_pixel_values(plan.stars["ra_deg"].to_numpy(float), plan.stars["dec_deg"].to_numpy(float))
        mags = plan.stars["mag"].to_numpy(float)
        ax.scatter(sx, sy, s=np.clip(2 + 4 * (np.nanmax(mags) - mags), 2, 60), c="white", lw=0)

    # Camera outline.
    if camera is not None and pointing is not None:
        for det in instruments.footprint(camera, *pointing):
            cx, cy = wcs.world_to_pixel_values(*np.array(det["corners"]).T)
            ax.add_patch(Polygon(np.c_[cx, cy], closed=True, fill=False, ec=CAMERA, lw=0.8, alpha=0.9, zorder=2))
        bx, by = wcs.world_to_pixel_values(pointing[0], pointing[1])
        ax.plot([bx], [by], marker="+", ms=10, mew=1.2, color=CAMERA, zorder=2)

    # Per-step state: on a star beats not observable beats good.
    conflict = (plan.conflicts["conflict"].to_numpy(bool) if plan.conflicts is not None
                else np.zeros(len(track), bool))
    if plan.assessment is not None:
        good = plan.assessment["good"].to_numpy(bool)
    else:
        good = ~conflict
    unobs = ~good & ~conflict

    if plan.conflicts is not None and conflict.any():
        culprits = plan.conflicts.loc[conflict, ["star_ra_deg", "star_dec_deg", "star_mag"]].drop_duplicates()
        for _, st in culprits.iterrows():
            cx, cy = wcs.world_to_pixel_values(st["star_ra_deg"], st["star_dec_deg"])
            r_px = float(stars.mask_radius_arcsec(st["star_mag"], plan.star_check.mag_limit,
                                                  plan.star_check.radius_arcsec)) / 3600.0 / scale
            ax.add_patch(Circle((cx, cy), r_px, fill=False, lw=0.7, ec=STAR, zorder=3))

    dot = max(6.0, min(18.0, 2400.0 / max(len(track), 1)))
    ax.plot(px, py, color="white", lw=0.6, alpha=0.45, zorder=4)
    handles = []
    if good.any():
        handles.append(ax.scatter(px[good], py[good], s=dot, c=GOOD, ec="white", lw=0.5, zorder=5,
                                  label="good: " + _constraint_text(plan)))
    if unobs.any():
        handles.append(ax.scatter(px[unobs], py[unobs], s=dot * 0.6, c=NOT_OBSERVABLE, ec="black", lw=0.3,
                                  zorder=5, label="not observable (sky, altitude or Moon)"))
    if conflict.any():
        handles.append(ax.scatter(px[conflict], py[conflict], s=dot * 1.5, c=STAR, marker="X", ec="white",
                                  lw=0.4, zorder=6, label=f"on a Gaia DR3 star's mask (G<{plan.star_check.mag_limit:g}, circled)"))
    if camera is not None and pointing is not None:
        handles.append(plt.Line2D([], [], color=CAMERA, lw=0.8, label=camera.label))

    # Time labels: greedily keep labels at least ~11% of the width apart, always
    # including the first and last point. Dates only when the run spans >1 day.
    times = pd.to_datetime(track["time"], format="%Y-%b-%d %H:%M", errors="coerce")
    long_run = (plan.stop - plan.start).total_seconds() > 86400
    min_gap = 0.11 * nx
    keep, last = [], None
    for i in range(len(track)):
        if last is None or np.hypot(px[i] - px[last], py[i] - py[last]) >= min_gap:
            keep.append(i)
            last = i
    end = len(track) - 1
    if keep[-1] != end:
        if len(keep) > 1 and np.hypot(px[end] - px[keep[-1]], py[end] - py[keep[-1]]) < min_gap:
            keep[-1] = end
        else:
            keep.append(end)
    for i in keep:
        t = times.iloc[i]
        label = t.strftime("%m-%d %H:%M" if long_run else "%H:%M") if pd.notna(t) else str(track["time"].iloc[i])
        ax.annotate(label, (px[i], py[i]), xytext=(0, 8), textcoords="offset points", ha="center",
                    va="bottom", fontsize=6.5, color="white", path_effects=halo, zorder=7)

    # Compass and scale bar.
    cx0, cy0, L = nx * 0.965, ny * 0.08, ny * 0.12
    for dx, dy, lab in ((0, L, "N"), (-L, 0, "E")):
        ax.annotate("", (cx0 + dx, cy0 + dy), (cx0, cy0),
                    arrowprops=dict(arrowstyle="-|>", color="white", lw=0.9, mutation_scale=7))
        ax.text(cx0 + dx * 1.3, cy0 + dy * 1.3, lab, color="white", fontsize=7, ha="center", va="center",
                path_effects=halo)
    bar_am = _nice_scale(width_am / 5)
    bar = bar_am / 60.0 / scale
    sx0, sy0 = nx * 0.03, ny * 0.06
    ax.plot([sx0, sx0 + bar], [sy0, sy0], color="white", lw=1.4, path_effects=halo, solid_capstyle="butt")
    ax.text(sx0 + bar / 2, sy0 + ny * 0.02, _arcmin_label(bar_am), color="white", fontsize=7, ha="center",
            va="bottom", path_effects=halo)

    stop_fmt = "%H:%M" if plan.stop.date() == plan.start.date() else "%Y-%m-%d %H:%M"
    title = (f"{plan.targetname or plan.target} from {plan.obs}, "
             f"UT {plan.start:%Y-%m-%d %H:%M} to {plan.stop.strftime(stop_fmt)}, every {plan.step}")
    leg = ax.legend(handles=handles, loc="upper left", fontsize=6.5, frameon=True, framealpha=0.75,
                    facecolor="black", edgecolor="none", labelcolor="white", title=title, title_fontsize=7,
                    handletextpad=0.3, borderpad=0.5)
    leg.get_title().set_color("white")

    windows = ", ".join(w["start"][-5:] if w["start"] == w["stop"] else f"{w['start'][-5:]}–{w['stop'][-5:]}"
                        for w in plan.good_windows) or "none"
    ax.text(nx * 0.5, ny * 0.015, f"Good times (UT): {windows}", color="white", fontsize=6.5,
            ha="center", va="bottom", path_effects=halo)
    ax.text(nx * 0.995, ny * 0.985, background_note + "  ·  SkyView", color="white", alpha=0.85,
            fontsize=5.5, ha="right", va="top", path_effects=halo)

    buf = io.BytesIO()
    fig.savefig(buf, format=fmt, dpi=300 if fmt == "png" else None, facecolor="black")
    plt.close(fig)
    return buf.getvalue()


def fetch_hips(wcs: WCS, nx: int, ny: int, survey: str) -> np.ndarray:
    """The survey resampled onto `wcs`, as an RGB array with row 0 at the bottom."""
    from PIL import Image

    hdr = dict(wcs.to_header())
    hdr.update({"NAXIS": 2, "NAXIS1": nx, "NAXIS2": ny})
    r = requests.get(HIPS2FITS, params={"hips": survey, "wcs": json.dumps(hdr), "format": "png"},
                     timeout=TIMEOUT_S)
    r.raise_for_status()
    img = np.asarray(Image.open(io.BytesIO(r.content)).convert("RGB"))
    if img.shape[:2] != (ny, nx):
        raise ValueError(f"hips2fits returned {img.shape[:2]}, expected {(ny, nx)}")
    return np.flipud(img)


def _constraint_text(plan) -> str:
    c = plan.constraints
    parts = []
    parts.append({"night": "dark", "any": "any sky"}.get(c.sky, f"sky ≤ {c.sky} twilight"))
    if c.min_alt_deg is not None:
        parts.append(f"alt ≥ {c.min_alt_deg:g}°")
    if c.min_moon_sep_deg is not None:
        parts.append(f"Moon ≥ {c.min_moon_sep_deg:g}°")
    if plan.star_check is not None:
        parts.append("clear of stars")
    return ", ".join(parts)


def _nice_scale(target_arcmin: float) -> float:
    for v in (0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300):
        if v >= target_arcmin * 0.6:
            return float(v)
    return 300.0


def _arcmin_label(v: float) -> str:
    if v >= 60:
        return f"{v / 60:g}°"
    if v < 1:
        return f"{v * 60:g}″"
    return f"{v:g}′"
