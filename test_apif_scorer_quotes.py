from datetime import datetime, timedelta, timezone

import netrattler_apif_corner_quotes as apif
import netrattler_apif_scorer_quotes as sq

NOW = datetime(2026, 12, 19, 10, 0, tzinfo=timezone.utc)


def _setup(monkeypatch, age_min=5, both_sides=False):
    fx = {"fixture": {"id": 7, "date": "2026-12-19T15:00:00+00:00", "status": {"short": "NS"}},
          "teams": {"home": {"id": 1, "name": "Arsenal"}, "away": {"id": 2, "name": "Chelsea"}}}
    bets = [{"id": 231, "name": "Home Anytime Goal Scorer", "values": [{"value": "Ann Home", "odd": "2.60"}]},
            {"id": 232, "name": "Away Anytime Goal Scorer",
             "values": [{"value": "Ann Home" if both_sides else "Bo Away", "odd": "3.10"}]}]
    item = {"fixture": {"id": 7}, "update": (NOW - timedelta(minutes=age_min)).isoformat(),
            "bookmakers": [{"id": 8, "name": "Bet365", "bets": bets}]}
    monkeypatch.setattr(apif, "_FX_CACHE", {"2026-12-19": [fx]})
    monkeypatch.setattr(apif, "_ODDS_CACHE", {7: [item]})


def test_fresh_quotes_carry_original_identity_and_side(monkeypatch):
    _setup(monkeypatch)
    rows = sq.observed_scorer_quotes("Arsenal", "Chelsea", "2026-12-19", now=NOW)
    assert [(r["player"], r["team"], r["odds"]) for r in rows] == [("Ann Home", "Arsenal", 2.6), ("Bo Away", "Chelsea", 3.1)]
    assert rows[0]["fixture_id"] == "7" and rows[0]["home_id"] == "1" and rows[0]["away_id"] == "2"
    assert rows[0]["quote_id"] == "7:8:231:Ann Home" and rows[0]["quote_observed"] is True


def test_stale_or_ambiguous_quotes_are_dropped(monkeypatch):
    _setup(monkeypatch, age_min=721)
    assert sq.observed_scorer_quotes("Arsenal", "Chelsea", "2026-12-19", now=NOW) == []
    _setup(monkeypatch, both_sides=True)
    assert sq.observed_scorer_quotes("Arsenal", "Chelsea", "2026-12-19", now=NOW) == []


def test_scorer_tip_keeps_receipt_and_passes_card_record_checks(monkeypatch):
    import btts_bot as bot
    _setup(monkeypatch)
    rows = sq.observed_scorer_quotes("Arsenal", "Chelsea", "2026-12-19", now=NOW)
    anonymous = {"market": "Anytime Goalscorer (goals)", "player": "Ann Home", "odds": 3.0,
                 "home": "Arsenal", "away": "Chelsea", "_source": "kambi_ub"}
    series = [1, 0, 1, 1, 0, 1, 1, 0, 1, 1, 0, 1, 1, 0, 1]
    monkeypatch.setattr(bot, "get_supabase_player_avg_stats", lambda n: {"goals": {}})
    monkeypatch.setattr("netrattler_player_form.recent_form", lambda s: {
        "games": 15, "series": series, "avg": 0.66, "l15_avg": 0.66, "l10_avg": 0.7, "l5_avg": 0.6, "source": "test"})
    scorer = {"name": "Ann Home", "team": "", "quoted_match_verified": True,
              "quoted_match": "Arsenal vs Chelsea", "appearances": 15, "goals_total": 10}
    diag = {}
    tips = bot.analyze_scorer_tips({"home": "Arsenal", "away": "Chelsea"}, "PL", [scorer],
                                   rows + [anonymous], diag=diag, day="2026-12-19")
    assert tips, diag
    assert tips[0]["team"] == "Arsenal" and tips[0]["odds"] == 2.6 and tips[0]["quote_id"] == "7:8:231:Ann Home"
    from netrattler_strict_delivery import scorer_eligible
    assert scorer_eligible(tips[0])[0], scorer_eligible(tips[0])
