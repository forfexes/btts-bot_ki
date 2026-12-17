"""Verlaufs-Torschuetzen ohne Verein: Verein nur aus belegter Zuordnung."""
import btts_bot as bot
import netrattler_visual_gate as gate

FIXTURE = {"home": "Arsenal", "away": "Chelsea"}
SCORER = {"name": "Test Player", "team": "", "quoted_match_verified": True,
          "quoted_match": "Arsenal vs Chelsea", "goals_total": 8, "appearances": 10}


def _run(monkeypatch, club):
    seen = []
    monkeypatch.setattr(gate, "club_for_player", lambda n, m, d: seen.append((n, m, d)) or club)
    monkeypatch.setattr(bot, "get_supabase_player_avg_stats", lambda name: {})
    diag, scorer = {}, dict(SCORER)
    bot.analyze_scorer_tips(FIXTURE, "PL", [scorer], [], diag=diag, day="2026-12-19")
    assert scorer["team"] == ""  # gemeinsame Liste wird nicht veraendert
    return diag, seen


def test_verified_club_passes_team_check(monkeypatch):
    diag, seen = _run(monkeypatch, "Arsenal")
    assert seen == [("Test Player", "Arsenal vs Chelsea", "2026-12-19")]
    assert diag.get("an_playing") == 1 and "an_drop_unverified_player_team" not in diag


def test_unknown_club_stays_rejected(monkeypatch):
    diag, _ = _run(monkeypatch, "")
    assert diag.get("an_drop_unverified_player_team") == 1 and "an_playing" not in diag
