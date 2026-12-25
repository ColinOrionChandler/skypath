import pytest


@pytest.fixture(autouse=True)
def _isolated_star_cache(tmp_path, monkeypatch):
    """Keep tests out of the user's ~/.cache/skyview and independent of each other."""
    monkeypatch.setenv("SKYVIEW_CACHE", str(tmp_path / "gaia-cache"))
