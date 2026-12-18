# SkyView

Finder charts and "times to avoid" lists for comets and asteroids: an
[astfinder](https://asteroid.lowell.edu/astfinder/)-style tool that also
handles comets. It was first built in July 2025 to tell the Rubin summit when
interstellar comet 3I/ATLAS would pass over a bright star.

Give it a designation (`3I`, `73P-C`, `P/2020 MK4`, `433`), an MPC observatory
code and a UTC time range. It plots the predicted track and the 3σ uncertainty
ellipses on an Aladin Lite sky, and flags the times when the target sits on a
Gaia DR3 star brighter than a chosen limit. A field-search mode lists every
known asteroid and comet in a cone (IMCCE SkyBoT).

Comets are the point: Horizons prefix-matches names, so a naive query for
`73P` can return a fragment (73P-BU), and `1P` can return a moon of Pluto.
SkyView resolves these exactly, and asks you to choose when several records
really do match.

## Layout

- `skypath/` — the Python package (importable, tested, usable offline in a notebook)
  - `horizons.py` — ephemerides and comet target resolution
  - `stars.py` — bright-star conflicts along a track
  - `fieldsearch.py` — SkyBoT cone search
  - `web/` — the SkyView web service (FastAPI + Aladin Lite)
- `SNOOSE.ipynb` — the original notebook
- `tests/` — offline tests against recorded upstream responses

## Running locally

```bash
pip install -r requirements-dev.txt
python -m pytest -q
uvicorn skypath.web.app:app --port 8050     # then open http://localhost:8050
```

Pages are shareable: the query lives in the URL, e.g.
`/?target=3I&obs=X05&start=2025-07-13%2001:00&stop=2025-07-13%2005:00&step=5m`.
The JSON API is documented at `/api/docs`.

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

JPL Horizons (quantities 1, 3, 9, 36, 37, 41), Gaia DR3 via the ESA Gaia
archive (CfA VizieR mirror as fallback), IMCCE SkyBoT, and Aladin Lite / HiPS
surveys from CDS.

Two notes for anyone reading the code:

- Horizons' `Theta` is measured from the +RA axis toward +Dec, not from
  north. The derived `pa_deg = 90° − Theta` is the position angle that plotting
  tools (Aladin Lite included) expect.
- Horizons drops a comma on the row where the target transits; `horizons.py`
  repairs it before parsing.
