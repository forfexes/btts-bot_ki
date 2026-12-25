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
                                  fixture_id="1", home_id="2", away_id="3", player_id="4", quote_id="5",
                                  odds_observed=True, quote_observed_at="2026-12-14T10:00:00+00:00",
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


def test_filter_reaches_wrapped_builders_and_is_reset():
    """Style/concept wrappers replace build_builder_picks; the filter must still apply."""
    engine = _fresh_engine()
    rows = [{"player": f"P{i}", "match": "Home vs Away", "market": f"P{i} fouls", "category": "fouls",
             "line": 0.5, "odds": 1.6, "source": "kambi_ub", "model_prob": 80, "games": 15} for i in range(4)]
    assert len(engine.deduplicate_props(rows)) == 4
    engine._LEG_FILTER = lambda leg: leg.player != "P0"
    assert {x.player for x in engine.deduplicate_props(rows)} == {"P1", "P2", "P3"}
    engine._LEG_FILTER = None
    orig = engine.build_builder_picks
    engine.build_builder_picks = lambda *a, **k: engine.deduplicate_props(rows) and []  # wrapper without leg_filter kwarg
    seen = []
    engine.run_builder_engine(rows, lambda m: 1, match_date="2026-12-14", leg_filter=lambda l: seen.append(l.player) or False)
    engine.build_builder_picks = orig
    assert engine._LEG_FILTER is None and len(seen) == 4


def test_budget_stops_slow_checks(monkeypatch):
    _patch(monkeypatch)
    monkeypatch.setenv("NETRATTLER_BUILDER_GATE_BUDGET_S", "0")
    stats = {}
    assert gate.builder_leg_filter("2026-12-14", stats)(Leg()) is False
    assert stats == {"budget_exhausted": 1}


def test_same_leg_is_checked_once(monkeypatch):
    calls = _patch(monkeypatch)
    f = gate.builder_leg_filter("2026-12-14")
    assert f(Leg()) and f(Leg())
    assert calls == ["photo"]


def test_missing_provider_receipt_is_rejected_first(monkeypatch):
    calls = _patch(monkeypatch)
    stats = {}
    assert gate.builder_leg_filter("2026-12-14", stats)(Leg(quote_id="")) is False
    assert gate.builder_leg_filter("2026-12-14", stats)(Leg(odds_observed=None)) is False
    assert stats == {"missing_provider_receipt": 2,
                     "missing_provider_receipt_fields_multi_count": {
                         "quote_id": 1, "odds_observed_not_true": 1}} and calls == []


def test_funnel_keeps_card_gate_count_after_clear():
    engine = _fresh_engine()
    engine.run_builder_engine([], lambda *_: None, match_date="2026-12-14", leg_filter=lambda leg: False)
    assert engine.FUNNEL["after_card_gate"] == 0
    engine._LEG_FILTER = lambda leg: True
    try:
        engine.deduplicate_props = lambda rows: list(rows)
        engine.build_builder_picks([Leg(edge=1.0), Leg(edge=1.0, player="B")], [], "2026-12-14")
    except AttributeError:
        pass  # Stub-Beine reichen fuer die Generatoren nicht; der Zaehler ist vorher gesetzt
    finally:
        engine._LEG_FILTER = None
    assert engine.FUNNEL["after_card_gate"] == 2

def test_anonymous_and_observed_alternative_never_share_gate_verdict(monkeypatch):
    for reverse in (False, True):
        calls = _patch(monkeypatch)
        stats = {}
        allow = gate.builder_leg_filter("2026-12-14", stats)
        anonymous, verified = Leg(), Leg()
        anonymous.line, anonymous.quote_id, anonymous.odds_observed = 0.5, "", None
        verified.line, verified.quote_id = 1.5, "verified-alt"
        legs = [(anonymous, False), (verified, True)]
        for leg, accepted in (reversed(legs) if reverse else legs):
            assert allow(leg) is accepted
        assert allow(legs[1][0]) is True  # exact duplicate is still cached
        assert stats == {"missing_provider_receipt": 1, "ok": 1,
                         "missing_provider_receipt_fields_multi_count": {
                             "quote_id": 1, "odds_observed_not_true": 1}}
        assert calls == ["photo"]


def test_same_leg_is_checked_once_for_missing_receipt_columns(monkeypatch):
    calls = _patch(monkeypatch)
    stats = {}
    allow = gate.builder_leg_filter("2026-12-14", stats)
    absent = Leg(fixture_id="", home_id=None, away_id=" ", player_id="", quote_id="",
                 odds_observed="true", quote_observed_at=None)
    assert allow(absent) is False
    assert allow(absent) is False  # exact same receipt is cached
    assert allow(Leg(away_id="2")) is False
    assert allow(Leg(fixture_id="")) is False
    assert stats == {
        "missing_provider_receipt": 3,
        "missing_provider_receipt_fields_multi_count": {
            "fixture_id": 2, "home_id": 1, "away_id": 1, "player_id": 1,
            "quote_id": 1, "odds_observed_not_true": 1, "quote_observed_at": 1,
            "home_away_id_conflict": 1,
        },
    }
    assert calls == []
    assert allow(Leg()) is True
    assert stats["ok"] == 1
    assert calls == ["photo"]
