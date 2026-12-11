import netrattler_sgo_props as sgo


def test_american_to_decimal():
    assert sgo.american_to_decimal("+1150") == 12.5
    assert sgo.american_to_decimal("-145") == 1.69
    assert sgo.american_to_decimal("x") is None and sgo.american_to_decimal("0") is None


def test_parse_event_best_book_and_line():
    ev = {"teams": {"home": {"teamID": "H", "names": {"long": "Charlotte FC"}}, "away": {"teamID": "A", "names": {"long": "CF Montréal"}}},
          "status": {"startsAt": "2026-10-28T23:30:00.000Z"},
          "players": {"ALEXIS_SANCHEZ_1_MLS": {"name": "Alexis Sanchez", "teamID": "A"}},
          "odds": {
              "shots_onGoal-ALEXIS_SANCHEZ_1_MLS-game-ou-over": {
                  "statID": "shots_onGoal", "playerID": "ALEXIS_SANCHEZ_1_MLS", "periodID": "game", "betTypeID": "ou", "sideID": "over",
                  "byBookmaker": {"betmgm": {"odds": "+150", "overUnder": "1.5", "available": True},
                                  "fanduel": {"odds": "+170", "overUnder": "1.5", "available": True}}},
              "tackles-ALEXIS_SANCHEZ_1_MLS-game-ou-under": {
                  "statID": "tackles", "playerID": "ALEXIS_SANCHEZ_1_MLS", "periodID": "game", "betTypeID": "ou", "sideID": "under",
                  "byBookmaker": {"betmgm": {"odds": "+150", "overUnder": "1.5"}}}}}
    rows = sgo.parse_event(ev, "MLS")
    assert len(rows) == 1
    r = rows[0]
    assert r["category"] == "sot" and r["line"] == 2.0 and r["odds"] == 2.7 and r["source"] == "sgo_fanduel"
    assert r["match"] == "Charlotte FC vs CF Montréal" and r["team"] == "CF Montréal"


def test_sgo_observed_bookmaker_price_survives_real_odds_builder_guard():
    import netrattler_builder_engine as engine
    assert engine.is_bookmaker_source("sgo_fanduel")
    assert engine.is_bookmaker_source("sgo_draftkings")
    assert not engine.is_bookmaker_source("sgo_")
    assert not engine.is_bookmaker_source("model_line_fouls")
    row = {
        "player": "Alexis Sanchez", "team": "CF Montréal",
        "match": "Charlotte FC vs CF Montréal", "league": "MLS",
        "category": "sot", "line": 2.0, "odds": 2.7,
        "source": "sgo_fanduel", "market": "shots_onGoal Over 1.5",
        "model_prob": 0.45,
    }
    leg = engine.normalize_prop(row)
    assert leg is not None and leg.odds == 2.7 and leg.source == "sgo_fanduel"
    assert engine.normalize_prop(dict(row, odds=0)) is None
    assert engine.normalize_prop(dict(row, estimated_odds=True)) is None
    assert engine.normalize_prop(dict(row, source="model_line_fouls")) is None


def test_fetch_rows_preserves_verified_quote_when_unproven_quote_is_higher():
    from unittest.mock import patch
    player = "ALEXIS_SANCHEZ_1_MLS"
    odds_id = "shots_onGoal-ALEXIS_SANCHEZ_1_MLS-game-ou-over"
    books = {"betmgm": {"odds": "+150", "overUnder": "1.5", "available": True},
             "fanduel": {"odds": "+220", "overUnder": "1.5"},
             "draftkings": {"odds": "+250", "overUnder": "1.5", "available": False}}
    market = {"statID": "shots_onGoal", "playerID": player, "periodID": "game",
              "betTypeID": "ou", "sideID": "over"}
    event = {"eventID": "offline-fixture",
             "teams": {"home": {"teamID": "H", "names": {"long": "Charlotte FC"}},
                       "away": {"teamID": "A", "names": {"long": "CF Montréal"}}},
             "status": {"startsAt": "2099-06-04T21:00:00Z"},
             "players": {player: {"name": "Alexis Sanchez", "teamID": "A"}},
             "odds": {odds_id: market}}
    with patch.dict(sgo.os.environ, {"SPORTSGAMEODDS_API_KEY": "offline-only", "NETRATTLER_SGO": "on"}), \
         patch.object(sgo, "LEAGUES", {"MLS": "MLS"}), \
         patch.object(sgo.requests, "get") as get:
        get.return_value.ok = True
        get.return_value.json.return_value = {"data": [event]}
        for order in (books, dict(reversed(tuple(books.items())))):
            market["byBookmaker"] = order
            (row,) = sgo.fetch_rows()
            assert row["quote_observed"] is True and row["price_estimated"] is False
            assert row["quote_observed_at"]
            assert row["source"] == "sgo_betmgm" and row["odds"] == 2.5
            assert row["fixture_id"] == "offline-fixture"
            assert row["player_id"] == player and row["player_team_id"] == "A"
            assert row["quote_id"] == "offline-fixture:" + odds_id + ":betmgm"

        # Inside either evidence class the highest price is still selected.
        books["fanduel"]["available"] = True
        (confirmed,) = sgo.fetch_rows()
        assert confirmed["source"] == "sgo_fanduel" and confirmed["quote_observed"] is True
        del books["betmgm"]["available"], books["fanduel"]["available"]
        (legacy,) = sgo.fetch_rows()
        assert legacy["source"] == "sgo_fanduel" and "quote_observed" not in legacy
