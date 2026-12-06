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
