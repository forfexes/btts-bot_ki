"""Builders must be combined only from legs that pass the card requirements."""
import importlib.util
import sys

import netrattler_visual_gate as gate


def _fresh_engine():
    """Private copy: other tests monkeypatch build_builder_picks on the shared module."""
    spec = importlib.util.spec_from_file_location("_ntr_engine_gate_copy", "netrattler_builder_engine.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class Leg:
    def __init__(self, **kw):
        self.__dict__.update(dict(player="A", team="Home", match="Home vs Away", odds=1.8,
                                  source="kambi", estimated=False, kickoff="", category="fouls"), **kw)


def _patch(monkeypatch, series_len=15, kickoff="2026-12-14T19:00:00+00:00", photo=True):
    import netrattler_neon_design as neon
    import netrattler_stats_match_cards as cards
    calls = []
    monkeypatch.setenv("NETRATTLER_STRICT_VISUAL_CARDS", "1")
    monkeypatch.setattr(gate, "kickoff_for_match", lambda *a, **k: kickoff)
    monkeypatch.setattr(neon, "_stat_series", lambda *a, **k: [1] * series_len)
    monkeypatch.setattr(cards, "_player_photo", lambda *a: calls.append("photo") or b"x")
    monkeypatch.setattr(cards, "_badge_bytes", lambda *a: b"x")
    monkeypatch.setattr(gate, "_real_player_photo", lambda p: photo)
    monkeypatch.setattr(gate, "_picture_ok", lambda p: True)
    return calls


def test_complete_leg_passes(monkeypatch):
    _patch(monkeypatch)
    stats = {}
    assert gate.builder_leg_filter("2026-12-14", stats)(Leg()) is True
    assert stats == {"ok": 1}


def test_short_history_is_rejected_without_image_lookup(monkeypatch):
    calls = _patch(monkeypatch, series_len=10)
    stats = {}
    assert gate.builder_leg_filter("2026-12-14", stats)(Leg()) is False
    assert stats == {"missing_measured_l15": 1} and calls == []


def test_no_kickoff_on_day_and_no_photo_are_rejected(monkeypatch):
    _patch(monkeypatch, kickoff="")
    assert gate.builder_leg_filter("2026-12-14")(Leg()) is False
    _patch(monkeypatch, photo=False)
    assert gate.builder_leg_filter("2026-12-14")(Leg()) is False


def test_disabled_strict_mode_has_no_filter(monkeypatch):
    monkeypatch.setenv("NETRATTLER_STRICT_VISUAL_CARDS", "0")
    assert gate.builder_leg_filter("2026-12-14") is None


def test_engine_applies_filter_before_combining():
    engine = _fresh_engine()
    rows = [{"player": f"P{i}", "match": "Home vs Away", "market": f"P{i} fouls", "category": "fouls",
             "line": 0.5, "odds": 1.6, "source": "kambi_ub", "model_prob": 80, "games": 15} for i in range(4)]
    engine.build_builder_picks(rows, [], "2026-12-14", leg_filter=lambda p: False)
    assert engine.FUNNEL["after_card_gate"] == 0 and engine.FUNNEL["unique"] == 0
    seen = []
    engine.build_builder_picks(rows, [], "2026-12-14", leg_filter=lambda p: seen.append(p.player) or True)
    assert seen and engine.FUNNEL["after_card_gate"] == engine.FUNNEL["after_edge_ge0"]
