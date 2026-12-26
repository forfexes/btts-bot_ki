"""Pytest fixtures for the legacy script-style suites (regression_step1, stability_step2/3).

Those files expose test_*(bot|builder|ml|src) helpers that their own main() feeds with
freshly loaded modules; under pytest the same modules are provided here.
"""
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent


def _load(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def bot():
    return _load("conftest_btts_bot", "btts_bot.py")


@pytest.fixture(scope="module")
def builder():
    return _load("conftest_builder_engine", "netrattler_builder_engine.py")


@pytest.fixture(scope="module")
def ml():
    return _load("netrattler_ml_player", "netrattler_ml_player.py")


@pytest.fixture(scope="module")
def src():
    return _load("conftest_prop_sources", "netrattler_prop_sources.py")


# Entire credential-free targeted-history regression suite. Fail closed at the
# real HTTP adapter, even if mocks on Session.get or requests.get are missing.
_HTTP_OFFLINE_HISTORY_TESTS = {
    "test_netrattler_apif_history.py",
    "test_netrattler_apif_player_blocks.py",
    "test_netrattler_apif_compact_observation.py",
    "test_apifootball_players.py",
    "test_game_log_sync.py",
    "test_corner_history.py",
}


@pytest.fixture(autouse=True)
def _guard_history_test_http(request, monkeypatch):
    if request.node.path.name not in _HTTP_OFFLINE_HISTORY_TESTS:
        return
    import requests
    from urllib.parse import urlsplit

    original_send = requests.adapters.HTTPAdapter.send

    def offline_send(adapter, prepared, *args, **kwargs):
        url = urlsplit(prepared.url)
        # Exactly one synthetic loopback test may exercise real sockets. Other
        # requests must be mocked; never print URLs, secrets or query values.
        if (
            request.node.name != "test_api_history_session_loopback_request_parity_denial_and_closure"
            or url.scheme != "http" or url.hostname != "127.0.0.1"
            or url.path != "/fixtures/players"
            or prepared.method != "GET"
            or prepared.headers.get("x-apisports-key") != "local-test-key"
            or prepared.headers.get("Authorization") is not None
            or prepared.headers.get("Cookie") is not None
            or any((kwargs.get("proxies") or {}).values())
        ):
            raise AssertionError("External or unmocked HTTP blocked by offline history test guard")
        return original_send(adapter, prepared, *args, **kwargs)

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", offline_send)
