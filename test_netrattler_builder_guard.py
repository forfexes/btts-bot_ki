#!/usr/bin/env python3
"""Deterministic offline regression checks for NETRATTLER builder/quote guard."""
from __future__ import annotations
import os
os.environ.setdefault("NETRATTLER_PROP_PROB_SHRINK", "1")
os.environ.setdefault("NETRATTLER_BUILDER_MIN_GAMES", "0")  # tests cover other guard logic; shrink has its own test

import os
from types import SimpleNamespace

import netrattler_builder_guard as guard


def _row(**overrides):
    row = {
        "player": "Test Player",
        "team": "Portugal",
        "match": "Portugal vs Wales",
        "league": "International",
        "market": "Player Shots Over 1.5",
        "category": "shots",
        "line": 1.5,
        "odds": 2.20,
        "source": "kambi_ub",
    }
    row.update(overrides)
    return row


def test_binary_semantics():
    assert guard._sanitize_row(_row(category="assist", market="To give an assist Over 1", line=1.0)) is None
    clean = guard._sanitize_row(_row(category="assist", market="To give an assist Over 0.5", line=1.0))
    assert clean is not None
    assert clean["line"] == 0.5
    assert clean["market"] == "To Give an Assist"

    assert guard._sanitize_row(_row(category="yellow_cards", market="To Get a Card Over 1", line=1.0)) is None
    clean = guard._sanitize_row(_row(category="yellow_cards", market="To Get a Card 1+", line=1.0))
    assert clean is not None
    assert clean["line"] == 0.5
    assert clean["market"] == "To Get a Card"


def test_bad_semantics_rejected():
    assert guard._sanitize_row(_row(
        player="Cristiano Ronaldo || Rafael Leao Either Player",
        market="Either Player To Score Over 0.5",
        category="score",
        line=0.5,
    )) is None
    assert guard._sanitize_row(_row(
        market="Player’s Shots on Target - 1st Half Over 0.5",
        category="sot",
        line=0.5,
    )) is None
    assert guard._sanitize_row(_row(
        market="To score from a header",
        category="score",
        line=0.5,
    )) is None
    # Kambi sometimes exposes the outcome label as the "participant".  It is
    # a line/selection, not a player and must never reach Telegram.
    assert guard._sanitize_row(_row(
        player="Over 0.5",
        market="To Get a Card",
        category="yellow_cards",
        line=0.5,
    )) is None


def test_exact_models_only():
    assert guard.model_for_exact("shots", 1.5) == "player_shots_over15_model"
    assert guard.model_for_exact("shots", 2.0) is None
    assert guard.model_for_exact("assist", 0.5) == "player_assist_over05_model"
    assert guard.model_for_exact("tackles_received", 0.5) is None
    assert guard.model_for_exact("sot_outside_box", 0.5) is None


def test_pinnacle_american_conversion():
    assert abs(guard._pinnacle_decimal(105) - 2.05) < 1e-9
    assert abs(guard._pinnacle_decimal(398) - 4.98) < 1e-9
    assert abs(guard._pinnacle_decimal(-150) - 1.6667) < 1e-9
    assert abs(guard._pinnacle_decimal(-125) - 1.8) < 1e-9
    assert guard._pinnacle_decimal(2.15) == 2.15


class _FakeResponse:
    def __init__(self, payload, ok=True):
        self._payload = payload
        self.ok = ok
    def json(self):
        return self._payload


class _FakeRequests:
    def get(self, url, **kwargs):
        if url.endswith("/markets/related/straight"):
            return _FakeResponse([
                {"matchupId": 123, "type": "moneyline", "period": 0, "prices": [
                    {"designation": "home", "price": 398},
                    {"designation": "draw", "price": 220},
                    {"designation": "away", "price": -150},
                ]},
                {"matchupId": 123, "type": "total", "period": 0, "prices": [
                    {"designation": "over", "points": 2.5, "price": 105},
                    {"designation": "under", "points": 2.5, "price": -125},
                ]},
            ])
        if url.endswith("/related"):
            return _FakeResponse([])
        return _FakeResponse([], ok=False)


def test_installed_pinnacle_guard_and_single_cap():
    cache = {}
    fake = SimpleNamespace(
        _PIN_ODDS_CACHE=cache,
        _cache_get=lambda c, k: c.get(k),
        _cache_set=lambda c, k, v: c.__setitem__(k, v),
        requests=_FakeRequests(),
        PINNACLE_BASE="https://pinnacle.test",
        PINNACLE_HEADERS={},
        filter_tips_legacy_safe=lambda tips, market="btts", odds_data=None: list(tips),
    )
    guard._install_pinnacle_guard(fake)
    odds = fake.fetch_pinnacle_match_odds(123)
    assert odds is not None
    assert abs(odds["home_win"] - 4.98) < 1e-9
    assert abs(odds["away_win"] - 1.6667) < 1e-9
    assert abs(odds["over_25"] - 2.05) < 1e-9
    assert abs(odds["under_25"] - 1.8) < 1e-9

    old_cap = os.environ.get("NETRATTLER_MAX_SINGLE_ODDS")
    try:
        os.environ["NETRATTLER_MAX_SINGLE_ODDS"] = "3.0"
        kept = fake.filter_tips_legacy_safe(
            [{"odds": 4.98}, {"odds": 2.09}], market="1x2"
        )
        assert kept == [{"odds": 2.09}]
    finally:
        os.environ.pop("NETRATTLER_BUILDER_ALLOW_UNMODELLED", None)
        if old_cap is None:
            os.environ.pop("NETRATTLER_MAX_SINGLE_ODDS", None)
        else:
            os.environ["NETRATTLER_MAX_SINGLE_ODDS"] = old_cap


def test_real_odds_only_and_edge_sanity():
    old_min = os.environ.get("NETRATTLER_PROP_BUILDER_MIN_EDGE")
    old_max = os.environ.get("NETRATTLER_PROP_BUILDER_MAX_ABS_EDGE")
    old_ratio = os.environ.get("NETRATTLER_PROP_BUILDER_MAX_MODEL_MARKET_RATIO")
    try:
        os.environ["NETRATTLER_PROP_BUILDER_MIN_EDGE"] = "0.02"
        os.environ["NETRATTLER_PROP_BUILDER_MAX_ABS_EDGE"] = "0.30"
        os.environ["NETRATTLER_PROP_BUILDER_MAX_MODEL_MARKET_RATIO"] = "4.0"

        assert guard.normalize_prop_safe(_row(odds=0, fair_odds=2.0, model_prob=0.60)) is None
        assert guard.normalize_prop_safe(_row(estimated_odds=True, model_prob=0.60)) is None
        assert guard.normalize_prop_safe(_row(odds=1.80, model_prob=0.55)) is None
        assert guard.normalize_prop_safe(_row(odds=4.00, model_prob=0.95)) is None

        leg = guard.normalize_prop_safe(_row(odds=2.20, model_prob=0.58))
        assert leg is not None
        expected = (0.58 - 1 / 2.20) * 100
        assert abs(leg.edge - expected) < 0.02

        # Ungeratene Spieler-Legs (ohne Modell/Historie) sind in Produktion gesperrt.
        assert guard.normalize_prop_safe(_row(odds=2.20)) is None
        os.environ["NETRATTLER_BUILDER_ALLOW_UNMODELLED"] = "1"  # nur Legacy-Pfad
        leg = guard.normalize_prop_safe(_row(odds=2.20))
        assert leg is not None
        assert leg.edge == 0.0

        # Pinnacle/Kambi sometimes expose a probability derived from the same
        # bookmaker quote. That is not independent model evidence and must not
        # be rejected as negative edge; REAL_ODDS_ONLY compatibility keeps it
        # with edge=0 until player ML/history enriches the row.
        leg = guard.normalize_prop_safe(_row(
            odds=2.20, probability=43.0, source="pinnacle"
        ))
        assert leg is not None
        assert leg.edge == 0.0

        # Explicit player-history/model provenance remains subject to the
        # positive-edge guard.
        leg = guard.normalize_prop_safe(_row(
            odds=2.20, probability=0.58, probability_source="player_history"
        ))
        assert leg is not None
        expected = (0.58 - 1 / 2.20) * 100
        assert abs(leg.edge - expected) < 0.02
    finally:
        os.environ.pop("NETRATTLER_BUILDER_ALLOW_UNMODELLED", None)
        if old_min is None:
            os.environ.pop("NETRATTLER_PROP_BUILDER_MIN_EDGE", None)
        else:
            os.environ["NETRATTLER_PROP_BUILDER_MIN_EDGE"] = old_min
        if old_max is None:
            os.environ.pop("NETRATTLER_PROP_BUILDER_MAX_ABS_EDGE", None)
        else:
            os.environ["NETRATTLER_PROP_BUILDER_MAX_ABS_EDGE"] = old_max
        if old_ratio is None:
            os.environ.pop("NETRATTLER_PROP_BUILDER_MAX_MODEL_MARKET_RATIO", None)
        else:
            os.environ["NETRATTLER_PROP_BUILDER_MAX_MODEL_MARKET_RATIO"] = old_ratio



def test_binary_first_occurrence_keeps_sgo_native_price_and_receipt():
    import netrattler_sgo_props as sgo
    pid = "TEST_PLAYER_MLS"
    def parsed(hcap, bt="ou", side="over"):
        event = {
            "eventID": "synthetic",
            "teams": {"home": {"teamID":"H","names":{"long":"Home FC"}},
                      "away": {"teamID":"A","names":{"long":"Away FC"}}},
            "status":{"startsAt":"2099-12-21T20:00:00Z"},
            "players":{pid:{"name":"Test Player","teamID":"H"}},
            "odds":{"native-assist-"+str(hcap):{"statID":"assists","playerID":pid,
                     "periodID":"game","betTypeID":bt,"sideID":side,
                     "byBookmaker":{"approved":{"odds":"+140" if hcap=="0.5" else "+1400",
                                               "overUnder":hcap,"available":True}}}},
        }
        (row,) = sgo.parse_event(event,"MLS",observed_at="2099-12-20T10:00:00Z")
        return row
    one = parsed("0.5")
    assert one["line"] == 1.0 and one["odds"] == 2.4
    clean = guard._sanitize_row(one)
    assert clean == dict(one,line=0.5,market="To Give an Assist")
    two = parsed("1.5")
    assert two["line"] == 2.0 and two["odds"] == 15.0 and two["quote_id"]
    assert guard._sanitize_row(two) is None
    yes = parsed(None,"yn","yes")
    assert guard._sanitize_row(yes) == dict(yes,line=0.5,market="To Give an Assist")


def test_binary_wrong_thresholds_and_negative_outcomes_reject():
    for line in (2.0,1.5,0,-1,True,False,float("inf"),float("nan"),"nan","unknown",[],{}):
        assert guard._sanitize_row(_row(category="assist",market="To Give an Assist",line=line)) is None
    for text in ("2+ assists","Over 1","Over 1.0 assists","Over 1,0 assists","Over 1.5 assists","Over 1,5 assists","2 or more assists",
                 "at least 2 assists","2 assists","1 assist","two assists","Exactly 1 assist",
                 "Player Assists 2","Unknown market number 2 with Over 0.5","Assists number 7",
                 "No assist","Not to give an assist","Under0.5 assists","Under 0.5 assists"):
        for line in (None,"",0.5,1.0):
            assert guard._sanitize_row(_row(category="assist",market=text,line=line)) is None
    for field in ("side","selection","outcome"):
        for label in ("No","Not to give an assist","Under 0.5","Under0.5","2+","Over 1","Over 1.5"):
            assert guard._sanitize_row(_row(category="assist",market="To Give an Assist",
                           line=0.5,**{field:label})) is None
    for line in (None,"","   ",1.0):
        assert guard._sanitize_row(_row(category="assist",market="Unspecified player assists",line=line)) is None


def test_binary_first_threshold_and_player_names_survive():
    for category,market in guard._CLEAN_BINARY_MARKET.items():
        for line in (0.5,1.0,"0.5","1","0,5",None,""):
            clean=guard._sanitize_row(_row(category=category,market=market,line=line))
            if category in {"first_scorer","last_scorer"}:
                assert clean is None  # existing specialty gate remains unchanged
            else:
                assert clean is not None and clean["line"]==0.5
    for market in ("Over 0.5 assists","1+ assists","at least 1 assist"):
        clean=guard._sanitize_row(_row(category="assist",market=market,line=0.5))
        assert clean is not None and clean["line"]==0.5
    clean=guard._sanitize_row(_row(player="No Under",selection="No Under",
                     category="assist",market="No Under To Give an Assist",line=0.5))
    assert clean is not None and clean["player"]=="No Under"
    assert guard._sanitize_row(_row(player="No Under",category="assist",
                     market="No Under To Give an Assist - No",line=0.5)) is None
    # Numeric player-prop categories not forced to first occurrence.
    assert guard._sanitize_row(_row(category="shots",market="Shots over 2.5",line=2.5))["line"]==2.5


def main():
    test_binary_semantics()
    test_bad_semantics_rejected()
    test_binary_first_occurrence_keeps_sgo_native_price_and_receipt()
    test_binary_wrong_thresholds_and_negative_outcomes_reject()
    test_binary_first_threshold_and_player_names_survive()
    test_exact_models_only()
    test_pinnacle_american_conversion()
    test_installed_pinnacle_guard_and_single_cap()
    test_real_odds_only_and_edge_sanity()
    print("OK: NETRATTLER builder/quote guard regression passed")


if __name__ == "__main__":
    main()


class _BttsRequests:
    """Related-market list with plain BTTS plus bogus mixed markets (real prices differ hugely)."""
    SUBS = {
        1: "Both Teams To Score",
        2: "Both Teams To Score & Home Win",
        3: "Both Teams To Score & Over 2.5 Goals",
        4: "Both Teams To Score 1st Half",
        5: "Both Teams To Score & Over 3.5 Goals",
    }
    PRICES = {1: -120, 2: 450, 3: 130, 4: 300, 5: 600}

    def get(self, url, **kwargs):
        if url.endswith("/markets/related/straight"):
            return _FakeResponse([{"matchupId":77,"type":"total","period":0,"prices":[{"designation":"over","points":2.5,"price":-110}]}])
        if url.endswith("/related"):
            return _FakeResponse([{"id": i, "parentId":77, "special": {"description": d},
                "participants":[{"id":i*10+1,"name":"Yes"},{"id":i*10+2,"name":"No"}]} for i, d in self.SUBS.items()])
        for i in self.SUBS:
            if url.endswith("/" + str(i)) or ("/" + str(i) + "/") in url:
                return _FakeResponse([{"matchupId":i,"type":"moneyline","period": 1 if i == 4 else 0, "prices": [
                    {"designation": "yes", "participantId":i*10+1,"price": self.PRICES[i]},
                    {"designation": "no", "participantId":i*10+2,"price": -150}]}])
        return _FakeResponse([], ok=False)


def test_pinnacle_btts_only_plain_market():
    assert guard._pin_btts_kind("Both Teams To Score") == "plain"
    assert guard._pin_btts_kind("Both Teams To Score & Home Win") is None
    assert guard._pin_btts_kind("Both Teams To Score & Over 3.5 Goals") is None
    assert guard._pin_btts_kind("Both Teams To Score & Over 2.5 Goals") == "combo"
    cache = {}
    fake = SimpleNamespace(
        _PIN_ODDS_CACHE=cache,
        _cache_get=lambda c, k: c.get(k),
        _cache_set=lambda c, k, v: c.__setitem__(k, v),
        requests=_BttsRequests(),
        PINNACLE_BASE="https://pinnacle.test",
        PINNACLE_HEADERS={},
        filter_tips_legacy_safe=lambda tips, market="btts", odds_data=None: list(tips),
    )
    guard._install_pinnacle_guard(fake)
    odds = fake.fetch_pinnacle_match_odds(77) or {}
    assert abs(odds["btts_yes"] - 1.8333) < 1e-3
    assert odds["btts_yes_ht"] == 4.0
    assert odds["btts_over25_yes"] == 2.3


class _PinParticipantRequests:
    """Synthetic native envelope, observed convention: null designation + participantId."""
    def get(self, url, **kwargs):
        if url.endswith("/markets/related/straight"):
            return _FakeResponse([{"matchupId":55,"type":"total","period":0,"prices":[{"designation":"over","points":2.5,"price":-110}]}])
        if url.endswith("/related"):
            return _FakeResponse([
                {"id": 11, "parentId":55, "special": {"description": "Both Teams To Score?"},
                 "participants": [{"id": 101, "name": "Yes"}, {"id": 102, "name": "No"}]},
                {"id": 12, "parentId":55,"special": {"description": "Both Teams To Score and Total Goals"},
                 "participants": [{"id": 201, "name": "Yes & Over 2.5"}, {"id": 202, "name": "Yes & Under 2.5"},
                                  {"id": 203, "name": "No & Over 2.5"}, {"id": 204, "name": "No & Under 2.5"}]},
                {"id": 13, "parentId":55,"special": {"description": "Both Teams To Score and Moneyline"},
                 "participants": [{"id": 301, "name": "Yes & Brighton"}]},
            ])
        if "/11/" in url:
            return _FakeResponse([{"matchupId":11,"type":"moneyline","period": 0, "prices": [{"designation": None, "participantId": 101, "price": -136},
                                                           {"designation": None, "participantId": 102, "price": 119}]}])
        if "/12/" in url:
            return _FakeResponse([{"matchupId":12,"type":"moneyline","period": 0, "prices": [{"designation": None, "participantId": 201, "price": 150},
                                                           {"designation": None, "participantId": 202, "price": 900},
                                                           {"designation": None, "participantId": 203, "price": 300}]}])
        if "/13/" in url:
            return _FakeResponse([{"matchupId":13,"type":"moneyline","period": 0, "prices": [{"designation": None, "participantId": 301, "price": 500}]}])
        return _FakeResponse([], ok=False)


def test_pinnacle_participant_prices_and_real_combo():
    assert guard._pin_btts_kind("Both Teams To Score and Total Goals") == "combo_total"
    assert guard._pin_btts_kind("Both Teams To Score and Moneyline") is None
    fake = SimpleNamespace(
        _PIN_ODDS_CACHE={}, _cache_get=lambda c, k: c.get(k), _cache_set=lambda c, k, v: c.__setitem__(k, v),
        requests=_PinParticipantRequests(), PINNACLE_BASE="https://pinnacle.test", PINNACLE_HEADERS={},
        filter_tips_legacy_safe=lambda tips, market="btts", odds_data=None: list(tips),
    )
    guard._install_pinnacle_guard(fake)
    odds = fake.fetch_pinnacle_match_odds(55) or {}
    assert abs(odds.get("btts_yes", 0) - 1.7353) < 1e-3, odds
    assert abs(odds.get("btts_over25_yes", 0) - 2.5) < 1e-9, odds   # observed "Yes & Over 2.5", never multiplied


def test_probability_shrinks_toward_market():
    old = os.environ.get("NETRATTLER_PROP_PROB_SHRINK")
    try:
        os.environ["NETRATTLER_PROP_PROB_SHRINK"] = "0.4"
        os.environ["NETRATTLER_PROP_BUILDER_MIN_EDGE"] = "0.0"
        leg = guard.normalize_prop_safe(_row(odds=2.0, model_prob=0.65))
        assert leg is not None
        assert abs(leg.probability - (0.5 + 0.4 * 0.15)) < 0.01
    finally:
        if old is None:
            os.environ.pop("NETRATTLER_PROP_PROB_SHRINK", None)
        else:
            os.environ["NETRATTLER_PROP_PROB_SHRINK"] = old


def test_min_edge_funnel_diagnostic_keeps_existing_gate(monkeypatch):
    monkeypatch.setenv("NETRATTLER_PROP_PROB_SHRINK", "0.4")
    monkeypatch.setenv("NETRATTLER_PROP_BUILDER_MIN_EDGE", "0.02")
    monkeypatch.setenv("NETRATTLER_BUILDER_STRICT_EDGE", "true")
    monkeypatch.setenv("NETRATTLER_BUILDER_MIN_LEG_EDGE", "2.0")
    monkeypatch.setenv("NETRATTLER_BUILDER_MAX_LEG_EDGE", "35.0")
    row = _row(category="sot", market="Player Shots on Target Over 0.5", line=0.5,
               odds=1.80, model_prob=0.60, games=15,
               fixture_id="123", home_id="12", away_id="13", player_id="99",
               player_team_id="12", quote_id="q123",
               quote_observed_at="2026-12-26T10:00:00Z", odds_observed=True)
    # Engine raw EV is +8%; the independent guard compares post-shrink pp.
    raw = guard._orig_normalize_prop(row)
    assert raw is not None and abs(raw.edge - 8.0) < 1e-6
    assert guard.normalize_prop_safe(row) is None
    assert guard.builder._LAST_REJECT[0] == "g_min_edge"
    assert guard.builder._LAST_MIN_EDGE_BUCKETS[0] == ("sot", "2_to_lt5", "0_to_lt2")
    monkeypatch.setattr(guard.builder, "normalize_prop", guard.normalize_prop_safe)
    monkeypatch.setattr(guard.builder, "builder_pool_quote_counts",
                        lambda rows: {"receipt_fields_present": len(rows)})
    previous = ("shots", "negative", "negative")
    monkeypatch.setattr(guard.builder, "_LAST_MIN_EDGE_BUCKETS", [previous])
    monkeypatch.setattr(guard.builder, "_LAST_REJECT", ["previous"])
    logs = []
    guard.builder._log_complete_receipt_funnel([row], [], logs.append)
    assert "normalize_g_min_edge=1" in logs[0]
    assert "min_edge_raw_pp_sot_2_to_lt5=1" in logs[0]
    assert "min_edge_shrunk_pp_sot_0_to_lt2=1" in logs[0]
    assert "Test Player" not in logs[0] and "q123" not in logs[0]
    assert guard.builder._LAST_REJECT == ["previous"]
    assert guard.builder._LAST_MIN_EDGE_BUCKETS == [previous]
    monkeypatch.setenv("NETRATTLER_PROP_BUILDER_MIN_EDGE", "0.0")
    assert guard.normalize_prop_safe(row) is not None
    assert guard.builder._LAST_MIN_EDGE_BUCKETS == [None]
