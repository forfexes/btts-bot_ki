import netrattler_espn_corners as m

EV = {"id": "700123", "date": "2026-12-12T15:30Z", "status": {"type": {"completed": True}}}


def summ(hc="7", ac="3", hs="2", as_="1", same=False):
    return {"header": {"competitions": [{"competitors": [
        {"homeAway": "home", "score": hs, "team": {"id": "1", "displayName": "Bayer Leverkusen"}},
        {"homeAway": "away", "score": as_, "team": {"id": "1" if same else "2", "displayName": "VfB Stuttgart"}}]}]},
        "boxscore": {"teams": [
            {"team": {"id": "2"}, "statistics": [{"name": "wonCorners", "value": ac}]},
            {"team": {"id": "1"}, "statistics": [{"name": "wonCorners", "value": hc}]}]}}


def test_row_maps_home_away_by_team_id_not_by_list_order():
    r = m.corner_row(summ(), EV, "ger.1")
    assert r["home_corners"] == 7 and r["away_corners"] == 3 and r["home_goals"] == 2 and r["away_goals"] == 1
    assert r["fixture_id"] == 9_000_000_000 + 700123 and r["league_id"] == 78 and r["match_date"] == "2026-12-12"


def test_missing_or_impossible_values_give_no_row():
    assert m.corner_row(summ(hc=None), EV, "ger.1") is None
    assert m.corner_row(summ(ac="31"), EV, "ger.1") is None
    assert m.corner_row(summ(hs=None), EV, "ger.1") is None
    assert m.corner_row(summ(same=True), EV, "ger.1") is None
    assert m.corner_row(summ(), EV, "xxx.1") is None
    assert m.corner_row(summ(), {**EV, "status": {"type": {"completed": False}}}, "ger.1") is None


def test_same_match_from_two_sources_is_counted_once(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock
    import netrattler_api_corner_store as st
    monkeypatch.setenv("SUPABASE_URL", "https://offline.invalid")
    monkeypatch.setenv("SUPABASE_KEY", "offline")
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    base = dict(match_date="2026-12-01", home_corners=4, away_corners=5, home_goals=1, away_goals=2)
    rows = [dict(base, home_team="Arsenal", away_team="Chelsea"),
            dict(base, home_team="Arsenal", away_team="Chelsea"),
            dict(base, home_team="Arsenal", away_team="Fulham")]
    def fetch(url, **kw):
        r = Mock(); r.json.return_value = rows if int(kw["params"]["offset"]) == 0 else []; return r
    monkeypatch.setattr(st.requests, "get", fetch)
    bot = SimpleNamespace(_fd_co_uk_load_csv=lambda league: [], API_FOOTBALL_LEAGUES={"L": 1}, log=Mock())
    st.install(bot)
    assert len(bot._ntr_corner_history("L")) == 2


def test_player_rows_carry_home_flag():
    import netrattler_espn_player_import as pi
    js = {"rosters": [
        {"homeAway": "home", "team": {"id": "1", "displayName": "A"}, "roster": [
            {"athlete": {"id": "9", "displayName": "X Y"}, "stats": [{"name": "appearances", "value": 1}]}]},
        {"team": {"id": "2", "displayName": "B"}, "roster": [
            {"athlete": {"id": "8", "displayName": "Z W"}, "stats": [{"name": "appearances", "value": 1}]}]}],
        "header": {"competitions": [{"competitors": [
            {"homeAway": "home", "team": {"id": "1"}}, {"homeAway": "away", "team": {"id": "2"}}]}]}}
    rows = pi.rows_from_summary(js, {"id": "5", "date": "2026-12-12T10:00Z"}, "L")
    assert {r["player_name"]: r["is_home"] for r in rows} == {"X Y": True, "Z W": False}
