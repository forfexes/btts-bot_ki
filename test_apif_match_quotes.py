from datetime import datetime, timedelta, timezone

import netrattler_apif_corner_quotes as apif
from netrattler_apif_match_quotes import attach_receipt
from netrattler_candidate_dispatch import combo_leg_has_source_proof

NOW = datetime(2026, 12, 19, 10, 0, tzinfo=timezone.utc)


def _setup(monkeypatch):
    fx = {"fixture": {"id": 7, "date": "2026-12-19T15:00:00+00:00", "status": {"short": "NS"}},
          "teams": {"home": {"id": 1, "name": "Arsenal"}, "away": {"id": 2, "name": "Chelsea"}}}
    bets = [{"id": 8, "name": "Both Teams Score", "values": [{"value": "Yes", "odd": "1.80"}]},
            {"id": 5, "name": "Goals Over/Under", "values": [{"value": "Over 2.5", "odd": "1.95"}]},
            {"id": 1, "name": "Match Winner", "values": [{"value": "Away", "odd": "3.40"}]}]
    item = {"fixture": {"id": 7}, "update": (NOW - timedelta(hours=2)).isoformat(),
            "bookmakers": [{"id": 8, "name": "Bet365", "bets": bets}]}
    monkeypatch.setattr(apif, "_FX_CACHE", {"2026-12-19": [fx]})
    monkeypatch.setattr(apif, "_ODDS_CACHE", {7: [item]})


def test_match_legs_get_original_receipt(monkeypatch):
    _setup(monkeypatch)
    for market, tip, odds in (("btts", "YES", 1.8), ("over25", "", 1.95), ("1x2", "2", 3.4)):
        row = attach_receipt({"match": "Arsenal vs Chelsea", "market": market, "tip": tip,
                              "odds": 9.9, "date": "2026-12-19"}, now=NOW)
        assert row["odds"] == odds and row["fixture_id"] == "7" and row["home_id"] == "1"
        assert combo_leg_has_source_proof(row, now=NOW)


def test_unknown_match_or_direction_is_left_untouched(monkeypatch):
    _setup(monkeypatch)
    for leg in ({"match": "Leeds vs Fulham", "market": "btts", "tip": "YES"},
                {"match": "Arsenal vs Chelsea", "market": "btts", "tip": "NO"}):
        row = {**leg, "odds": 2.0, "date": "2026-12-19"}
        assert attach_receipt(row, now=NOW) is row
