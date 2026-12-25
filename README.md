# SkyView

When to observe a comet or asteroid, and what's in the way: an
[astfinder](https://asteroid.lowell.edu/astfinder/)-style tool that also
handles comets. It was first built in July 2025 to tell the Rubin summit when
interstellar comet 3I/ATLAS would pass over a bright star.

Give it a designation (`3I`, `73P-C`, `P/2020 MK4`, `433`), an MPC observatory
code and a UTC time range. For every time step it reports:

- **where the target is**: track and 3σ uncertainty ellipses from JPL Horizons;
- **whether it sits on a bright star**: Gaia DR3 stars brighter than a chosen G,
  each with a mask that grows with brightness;
- **whether it is observable**: altitude, airmass, twilight and distance from
  the Moon, from Horizons for that observatory;
- **which chip it lands on**, if you give a camera (Rubin LSSTCam, or any
  rectangle) and a pointing, so you can see when it crosses a chip gap;

and collects the steps that pass everything into a list of **good times**.
Results come as an interactive Aladin Lite sky, a printable **finder chart**
(PNG/PDF over any HiPS survey), a CSV, JSON, or a terminal report.

Comets are the point: Horizons prefix-matches names, so a naive query for
`73P` can return a fragment (73P-BU), and `1P` can return a moon of Pluto.
SkyView resolves these exactly, and asks you to choose when several records
really do match.

## Install

```bash
pip install "git+https://github.com/ColinOrionChandler/skypath"          # command line + Python
pip install "skypath[web] @ git+https://github.com/ColinOrionChandler/skypath"  # plus the web page
```

Python 3.10 or newer. The package is called `skypath`; the command is `skyview`.

## Command line

```bash
# When can Rubin (X05) observe 3I tonight-ish, avoiding G<16 stars?
skyview plan 3I --obs X05 --start "2025-07-12 22:00" --stop +13h --step 10m --stars 16 --mask 5

# The same, as a table for a script or spreadsheet
skyview plan 3I --obs X05 --start "2025-07-12 22:00" --stop +13h --format csv -o 3I.csv

# Put LSSTCam on it, centred on the 03:30 position, and draw a finder chart
skyview plan 3I --obs X05 --start "2025-07-13 01:00" --stop +4h --camera lsstcam \
    --point-at "2025-07-13 03:30" --chart 3I.pdf --survey CDS/P/PanSTARRS/DR1/color-i-r-g

# From now for 6 hours, any rectangle camera, no altitude limit
skyview plan 73P --obs 705 --start now --stop +6h --camera rect --camera-size 20 15 --no-alt

# What known objects are in this field?
skyview field 265.23 -18.45 --time "2025-07-13 03:00" --obs X05 --radius 10

# The web page, locally
skyview serve --port 8050
```

`skyview plan --help` lists every option. Defaults: star check at G<12 with a
15″ mask; altitude ≥ 30°; Moon ≥ 30° away while it is up; sky no brighter
than astronomical twilight (`--sky night|astronomical|nautical|civil|any`).
An ambiguous name prints the matching Horizons records; rerun with
`--record`. If Gaia cannot be reached the report says the star check was
skipped and still gives the other checks.

From Python:

```python
from datetime import datetime
from skypath import plan, chart, instruments

p = plan.plan("3I", "X05", datetime(2025, 7, 12, 22), datetime(2025, 7, 13, 11), "10m",
              star_check=plan.StarCheck(16, 5))
p.good_windows          # [{'start': '2025-Jul-12 23:40', 'stop': '2025-Jul-13 00:20', 'steps': 5}, ...]
p.table()               # one row per step: position, altitude, sky, Moon, nearest star, good, why not
open("3I.png", "wb").write(chart.finder_chart(p, survey="CDS/P/PanSTARRS/DR1/color-i-r-g"))
```

## Layout

- `skypath/` — the Python package (importable, tested, usable offline in a notebook)
  - `horizons.py` — ephemerides, comet target resolution, observability columns
  - `stars.py` — bright-star conflicts along a track (Gaia DR3, cached on disk)
  - `observability.py` — twilight / altitude / Moon / star verdict per step, good windows
  - `instruments.py` — camera footprints (LSSTCam, rectangles) and chip-gap lookups
  - `plan.py` — one planning run tying the above together (used by web, CLI and chart)
  - `chart.py` — printable finder charts (CDS hips2fits background)
  - `cli.py` — the `skyview` command
  - `fieldsearch.py` — SkyBoT cone search
  - `web/` — the SkyView web service (FastAPI + Aladin Lite)
- `SNOOSE.ipynb` — the original notebook
- `tests/` — offline tests against recorded upstream responses

## Running the web page locally

```bash
pip install -e ".[dev]"            # or: pip install -r requirements-dev.txt
python -m pytest -q
skyview serve --port 8050          # then open http://localhost:8050
```

Pages are shareable: the query, limits, camera and background survey live in
the URL, e.g.
`/?target=3I&obs=X05&start=2025-07-13%2001:00&stop=2025-07-13%2005:00&step=5m&camera=lsstcam`.
The JSON API is documented at `/api/docs`. Endpoints:

| Endpoint | Returns |
|---|---|
| `/api/ephemeris` | JSON: track, stars, conflicts, per-step observability, good windows, camera footprint |
| `/api/ephemeris.csv` | the same, one row per step |
| `/api/chart.png`, `/api/chart.pdf` | finder chart (`survey=`, `field=` arcmin) |
| `/api/field` | SkyBoT cone search |
| `/api/cameras` | camera presets |

Limits are query parameters (`min_alt`, `min_moon`, `sky`; blank = no limit),
as is the camera (`camera=lsstcam|rect`, `cam_w`, `cam_h`, `cam_at` or
`cam_ra`/`cam_dec`, `cam_rot`).

**About the LSSTCam outline:** it is built from published dimensions (21
science rafts of 3×3 CCDs, 0.2″ pixels, CCD pitch 42.25 mm, raft pitch
127 mm), not from Rubin's `obs_lsst` geometry, so chip-gap answers are good to
a few arcsec, and the detector names may not match the camera's orientation.

## Public instance without any admin help (Cloudflare quick tunnel)

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
deploy/run_public.sh start     # prints the public https://…trycloudflare.com URL
deploy/run_public.sh status
deploy/run_public.sh stop
```

Needs only the `cloudflared` binary in `~/bin` (no account, no root, no open
port). A supervisor restarts the server or the tunnel if either dies. Caveats:
the URL changes whenever the tunnel restarts (the current one is in
`~/.skyview/public_url`), Cloudflare offers quick tunnels without an uptime
guarantee, and nothing restarts the supervisor if the host container itself
restarts. Good for now; the container below is the long-term home.

## Deploying (container on epyc)

SkyView runs as its own stateless container, built by CI.

1. Merge to `main`; the *Tests* workflow must pass.
2. Tag a release and push the tag:

   ```bash
   git tag v0.1.0
   git push origin v0.1.0
   ```

3. The *Publish container image* workflow builds
   `ghcr.io/<owner>/skyview:v0.1.0` and moves `:latest` to it. Only tags
   publish; ordinary pushes to `main` do not.
4. On epyc: `docker run -d --name skyview -p <port>:8080 ghcr.io/<owner>/skyview:latest`.
   The container listens on 8080, needs no volumes, and reports health at `/healthz`.

**Rolling back:** tag the last good commit with a *new*, higher version and
push it. Never move or re-push an existing tag.

## Data sources

JPL Horizons (quantities 1, 3, 4, 8, 9, 23, 25, 36, 37, 41, plus the solar
and lunar presence flags for twilight and moonrise), Gaia DR3 via the ESA Gaia
archive (CfA VizieR mirror as fallback), IMCCE SkyBoT, and Aladin Lite / HiPS
surveys from CDS.

Two notes for anyone reading the code:

- Horizons' `Theta` is measured from the +RA axis toward +Dec, not from
  north. The derived `pa_deg = 90° − Theta` is the position angle that plotting
  tools (Aladin Lite included) expect.
- On the row where the target rises, transits or sets, Horizons writes the
  marker (r/t/s) in place of the comma between the solar and lunar flags
  (`, tm,`, `,As ,`); `horizons.py` repairs the row, keeping both flags,
  before parsing.

Finder-chart backgrounds come from the CDS hips2fits service. Gaia star lists
are cached under `~/.cache/skyview/gaia` (set `SKYVIEW_CACHE` to move it, or
to `off`), since the catalogue does not change.

## Not done yet

Ideas from the December 2026 planning list that are not built yet:

- **Trailing during an exposure**: given an exposure time, how far the target
  moves and whether a star lies along the streak, not only at each step.
- **Objects Horizons does not know yet**: brand-new discoveries on the MPC's
  NEOCP, which follow-up observers chase most (needs NEOCP ephemerides or a
  Find_Orb fit).
- **Notebook view**: an `ipyaladin` widget for Jupyter and the Rubin Science
  Platform.
- **A permanent address**: a named Cloudflare tunnel or the epyc container, in
  place of the quick tunnel whose URL changes on restart (the RNAAS needs a
  stable URL).
- **Exact LSSTCam geometry** from `obs_lsst`, and presets for other cameras
  (DECam, ZTF, ATLAS, small-telescope CCDs).
- **"Tonight" without typing times**: start and stop from the site's sunset and
  sunrise.
- **Wire `SNOOSE.ipynb` to the package**, so the notebook and the service share
  one code path.
- **Publish to PyPI** (currently installed from GitHub; the name `skypath`
  should be checked first).

