"""Camera footprints on the sky, and whether a target lands on a detector.

A footprint is a set of rectangular detectors in the focal plane, in arcmin.
With rotation 0 the camera's +y axis points north and +x east; `rot_deg`
turns the camera's +y axis from north through east (a position angle).

LSSTCam here is an APPROXIMATE layout from published numbers, not from the
camera's own geometry package (obs_lsst): 21 science rafts of 3x3 CCDs, CCD
pitch 42.25 mm, raft pitch 127 mm, 4072x4000 active 10-micron pixels at
0.2 arcsec per pixel (20 arcsec/mm). The corner wavefront and guider rafts
are left out. Treat chip-gap answers as a guide, accurate to a few arcsec.
The detector names (R<row><col>_S<row><col>, R22 at the centre) follow the
camera's naming pattern but not necessarily its orientation.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class Detector:
    name: str
    x0: float  # centre, arcmin, camera frame
    y0: float
    width: float  # arcmin along camera x
    height: float  # arcmin along camera y

    def contains(self, x, y):
        return (np.abs(x - self.x0) <= self.width / 2) & (np.abs(y - self.y0) <= self.height / 2)

    def edge_distance(self, x, y):
        """Arcmin from (x, y) to the nearest edge; positive inside."""
        return np.minimum(self.width / 2 - np.abs(x - self.x0), self.height / 2 - np.abs(y - self.y0))


@dataclass(frozen=True)
class Instrument:
    key: str
    label: str
    detectors: tuple[Detector, ...]
    note: str = ""

    @property
    def extent_arcmin(self) -> float:
        """Largest distance from the boresight to a detector corner."""
        return max(np.hypot(abs(d.x0) + d.width / 2, abs(d.y0) + d.height / 2) for d in self.detectors)


def _lsstcam() -> Instrument:
    mm = 20.0 / 60.0  # arcmin per mm
    raft, ccd = 127.0 * mm, 42.25 * mm
    w, h = 4072 * 0.2 / 60.0, 4000 * 0.2 / 60.0
    dets = []
    for rr in range(5):
        for rc in range(5):
            if rr in (0, 4) and rc in (0, 4):
                continue  # corner rafts: wavefront sensors and guiders
            for sr in range(3):
                for sc in range(3):
                    dets.append(Detector(
                        name=f"R{rr}{rc}_S{sr}{sc}",
                        x0=(rc - 2) * raft + (sc - 1) * ccd,
                        y0=(rr - 2) * raft + (sr - 1) * ccd,
                        width=w, height=h,
                    ))
    return Instrument("lsstcam", "Rubin LSSTCam (approximate)", tuple(dets),
                      note="Approximate layout from published dimensions; not obs_lsst.")


def rectangle(width_arcmin: float, height_arcmin: float) -> Instrument:
    if not (width_arcmin > 0 and height_arcmin > 0):
        raise ValueError("camera width and height must be positive (arcmin)")
    if max(width_arcmin, height_arcmin) > 600:
        raise ValueError("camera field larger than 10 degrees is not supported")
    return Instrument("rect", f"{width_arcmin:g}′ × {height_arcmin:g}′ field",
                      (Detector("field", 0.0, 0.0, width_arcmin, height_arcmin),))


PRESETS = {"lsstcam": _lsstcam()}


def get(key: str, width_arcmin: float | None = None, height_arcmin: float | None = None) -> Instrument:
    key = (key or "").strip().lower()
    if key in PRESETS:
        return PRESETS[key]
    if key == "rect":
        if width_arcmin is None or height_arcmin is None:
            raise ValueError("a rectangular camera needs a width and a height (arcmin)")
        return rectangle(width_arcmin, height_arcmin)
    raise ValueError(f"unknown camera {key!r}; choose one of {', '.join([*PRESETS, 'rect'])}")


# ---------- sky <-> camera frame ----------

def _to_plane(ra, dec, ra0, dec0):
    """Gnomonic projection about (ra0, dec0): (east, north) offsets in arcmin."""
    ra, dec = np.radians(np.asarray(ra, float)), np.radians(np.asarray(dec, float))
    a0, d0 = np.radians(ra0), np.radians(dec0)
    cosc = np.sin(d0) * np.sin(dec) + np.cos(d0) * np.cos(dec) * np.cos(ra - a0)
    xi = np.cos(dec) * np.sin(ra - a0) / cosc
    eta = (np.cos(d0) * np.sin(dec) - np.sin(d0) * np.cos(dec) * np.cos(ra - a0)) / cosc
    behind = cosc <= 0
    xi, eta = np.degrees(xi) * 60.0, np.degrees(eta) * 60.0
    return np.where(behind, np.nan, xi), np.where(behind, np.nan, eta)


def _from_plane(xi, eta, ra0, dec0):
    xi, eta = np.radians(np.asarray(xi, float) / 60.0), np.radians(np.asarray(eta, float) / 60.0)
    a0, d0 = np.radians(ra0), np.radians(dec0)
    rho = np.hypot(xi, eta)
    c = np.arctan(rho)
    with np.errstate(invalid="ignore", divide="ignore"):
        dec = np.arcsin(np.cos(c) * np.sin(d0) + np.where(rho > 0, eta * np.sin(c) * np.cos(d0) / rho, 0.0))
        ra = a0 + np.arctan2(xi * np.sin(c), rho * np.cos(d0) * np.cos(c) - eta * np.sin(d0) * np.sin(c))
    return np.degrees(ra) % 360.0, np.degrees(dec)


def _sky_to_camera(xi, eta, rot_deg):
    r = np.radians(rot_deg)
    return xi * np.cos(r) - eta * np.sin(r), xi * np.sin(r) + eta * np.cos(r)


def _camera_to_sky(x, y, rot_deg):
    r = np.radians(rot_deg)
    return x * np.cos(r) + y * np.sin(r), -x * np.sin(r) + y * np.cos(r)


def footprint(inst: Instrument, ra0: float, dec0: float, rot_deg: float = 0.0) -> list[dict]:
    """Each detector as {"name", "corners": [[ra, dec] x 4]}."""
    out = []
    for d in inst.detectors:
        x = d.x0 + np.array([-1, 1, 1, -1]) * d.width / 2
        y = d.y0 + np.array([-1, -1, 1, 1]) * d.height / 2
        ra, dec = _from_plane(*_camera_to_sky(x, y, rot_deg), ra0, dec0)
        out.append({"name": d.name, "corners": [[float(a), float(b)] for a, b in zip(ra, dec)]})
    return out


def locate(inst: Instrument, ra0: float, dec0: float, rot_deg: float, ra, dec) -> pd.DataFrame:
    """For each position: the detector it lands on (None in a gap or outside) and
    how far inside that detector's nearest edge it is, in arcsec."""
    x, y = _sky_to_camera(*_to_plane(ra, dec, ra0, dec0), rot_deg)
    x, y = np.atleast_1d(x), np.atleast_1d(y)
    names = np.full(x.shape, None, dtype=object)
    edge = np.full(x.shape, np.nan)
    for d in inst.detectors:
        hit = d.contains(x, y) & np.isnan(edge)
        names[hit] = d.name
        edge[hit] = d.edge_distance(x[hit], y[hit]) * 60.0
    return pd.DataFrame({"detector": names, "on_detector": [n is not None for n in names],
                         "edge_arcsec": edge})
