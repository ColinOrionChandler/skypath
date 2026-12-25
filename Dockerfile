# SkyView web service: finder charts and bad-time lists for comets and asteroids.
#
# Built and published by .github/workflows/docker-publish.yml whenever a
# vX.Y.Z tag is pushed; see "Deploying" in README.md. Needs no volumes: the
# only state is a Gaia star-list cache under $HOME/.cache/skyview, which is
# safe to lose on restart.
FROM python:3.13-slim

LABEL org.opencontainers.image.title="skyview" \
      org.opencontainers.image.description="SkyView: comet-capable finder charts (JPL Horizons + Gaia DR3 + SkyBoT + Aladin Lite)"

RUN groupadd --gid 1100 skyview \
    && useradd --uid 1100 --gid 1100 --create-home --shell /usr/sbin/nologin skyview

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY skypath/ skypath/

# astroquery and astropy write caches under $HOME; give them a writable one.
ENV HOME=/home/skyview PYTHONUNBUFFERED=1 SKYVIEW_PORT=8080
EXPOSE 8080

USER skyview

HEALTHCHECK --interval=60s --timeout=10s --start-period=30s \
  CMD python3 -c "import urllib.request,sys; \
      sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=8).status==200 else 1)"

# Two workers: a slow Horizons or Gaia query should not block other users.
CMD ["sh", "-c", "exec uvicorn skypath.web.app:app --host 0.0.0.0 --port ${SKYVIEW_PORT} --workers 2 --proxy-headers --forwarded-allow-ips='*'"]
