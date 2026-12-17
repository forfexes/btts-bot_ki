import pytest

import netrattler_candidate_production as prod
import netrattler_scorer_squad as squad
from test_netrattler_five_owner_dynamic_qa import NOW
from test_netrattler_goal_hunter_card import goal

ROW = {"home": "FC Midtjylland", "away": "HNK Hajduk Split", "home_id": "1", "away_id": "2"}


def test_squad_identity_needs_unique_player_in_correct_club(monkeypatch):
    squad._SQUADS.clear()
    monkeypatch.setattr(squad.apif, "_get", lambda path, params: [{"team": {"id": 1}, "players": [
        {"id": 7, "name": "Cho Gue-Sung"}, {"id": 8, "name": "S. Bergwijn"},
        {"id": 9, "name": "A. Silva"}, {"id": 10, "name": "A. Silva"}]}])
    assert squad.squad_identity("Gue-sung Cho", "FC Midtjylland", ROW) == {"player_id": "7", "player_team_id": "1"}
    assert squad.squad_identity("Steven Bergwijn", "FC Midtjylland", ROW)["player_id"] == "8"
    assert squad.squad_identity("Andre Silva", "FC Midtjylland", ROW) == {}
    assert squad.squad_identity("Nobody Here", "FC Midtjylland", ROW) == {}
    assert squad.squad_identity("Gue-sung Cho", "Unrelated FC", ROW) == {}


def test_goal_card_passes_without_confirmed_xi_but_keeps_identity(monkeypatch):
    monkeypatch.setattr(prod, "require_release", lambda family: "offline-test")
    row = goal()
    del row["confirmed_starter"]
    prod.render("goal", row, now=NOW)
    for missing in ("player_id", "player_photo_source", "player_team_id"):
        with pytest.raises(ValueError):
            prod.render("goal", {**row, missing: ""}, now=NOW)


def test_photo_source_is_read_after_the_photo_was_loaded(monkeypatch):
    from datetime import timedelta
    from io import BytesIO
    from types import SimpleNamespace
    from zoneinfo import ZoneInfo

    import netrattler_candidate_dispatch as dispatch
    import netrattler_strict_delivery as strict
    from test_netrattler_five_owner_dynamic_qa import crest

    def png(color):
        buf = BytesIO()
        crest(color).save(buf, "PNG")
        return buf.getvalue()

    loaded = {}

    def photo(name, team):
        loaded[name] = "https://img.example/cutout.png"
        return png((20, 200, 150, 255))

    cards = SimpleNamespace(
        _badge_bytes=lambda t: png((255, 30, 50, 255) if t == "Home FC" else (10, 160, 240, 255)),
        _player_photo=photo, player_photo_source=lambda n, t: loaded.get(n, ""))
    monkeypatch.setattr(dispatch, "require_release", lambda family: "offline-test")
    monkeypatch.setattr(strict, "scorer_eligible", lambda tip: (True, ""))
    kickoff = NOW + timedelta(minutes=30)
    record = dispatch.single_record(cards, {
        "match": "Home FC vs Away FC", "player": "Some Player", "team": "Home FC",
        "player_id": "1", "player_team_id": "10", "fixture_id": "f", "home_id": "10", "away_id": "20",
        "quote_id": "q", "quote_observed": True, "price_estimated": False,
        "quote_observed_at": NOW, "kickoff": kickoff, "odds": 2.5, "bookmaker": "Bet365",
    }, "goal", kickoff.astimezone(ZoneInfo("Europe/Zurich")).date().isoformat(), now=NOW)
    assert record["player_photo_source"] == "https://img.example/cutout.png"
