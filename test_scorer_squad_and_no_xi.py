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
