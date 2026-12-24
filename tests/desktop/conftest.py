"""Desktop tests never use the real cloud brain, the network or the user's API keys."""

from __future__ import annotations

import pytest


def _offline(*args, **kwargs):
    raise OSError("tests are offline")


@pytest.fixture(autouse=True)
def _no_real_api_keys(monkeypatch):
    from openjarvis.desktop.brain import KEY_NAMES

    for name in KEY_NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("openjarvis.desktop.brain.read_secrets", lambda path=None: {})
    # Model discovery (GitHub catalog, OpenRouter list) must not go online.
    monkeypatch.setattr("openjarvis.desktop.brain._get_json", _offline)
    monkeypatch.setattr("openjarvis.desktop.web_search._get", _offline)
