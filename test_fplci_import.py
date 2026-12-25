import netrattler_fplci_import as f

def test_helpers():
    assert f.inum("3.0") == 3 and f.inum("") is None and f.fnum("x") is None
    assert f.league_of("26-27-prem-arsenal-vs-chelsea") == "Premier League"
    assert f.league_of("26-27-champions-league-a-vs-b-2026-09-08") == "Champions League"

def test_rows_for(monkeypatch):
    data = {
        "matches.csv": [{"match_id": "26-27-prem-arsenal-vs-chelsea", "kickoff_time": "2026-10-03T15:00:00", "finished": "True", "home_team": "1.0", "away_team": "2.0"}],
        "playermatchstats.csv": [
            {"match_id": "26-27-prem-arsenal-vs-chelsea", "player_id": "7", "minutes_played": "90.0", "total_shots": "3", "shots_on_target": "1", "tackles": "2", "tackles_won": "1", "fouls_committed": "2", "was_fouled": "1", "interceptions": "0", "xg": "0.4", "goals": "1", "assists": "0"},
            {"match_id": "26-27-prem-arsenal-vs-chelsea", "player_id": "8", "minutes_played": "0.0"}],
        "teams.csv": [{"id": "1", "code": "10", "name": "Arsenal"}, {"id": "2", "code": "20", "name": "Chelsea"}],
        "players.csv": [{"player_id": "7", "web_name": "Saka", "team_code": "10", "position": "Midfielder"},
                        {"player_id": "8", "web_name": "Bench", "team_code": "10", "position": "Defender"}],
    }
    monkeypatch.setattr(f, "fetch_csv", lambda url: data[url.rsplit("/", 1)[1]])
    rows = f.rows_for("2026-2027", 5)
    assert len(rows) == 1
    r = rows[0]
    assert (r["player_name"], r["team"], r["opponent"], r["tackles"], r["fouls_committed"], r["fouls_drawn"], r["shots_on"], r["match_date"]) == ("Saka", "Arsenal", "Chelsea", 2, 2, 1, 1, "2026-10-03")

    assert (r["goals"], r["assists"], r["is_home"]) == (1, 0, True)


def test_prefer_header_ignores_duplicates_by_default(monkeypatch):
    monkeypatch.delenv("FPLCI_UPSERT_MODE", raising=False)
    assert "ignore-duplicates" in f.prefer_header()
    monkeypatch.setenv("FPLCI_UPSERT_MODE", "merge")
    assert "merge-duplicates" in f.prefer_header()

def test_source_actual_code_namespace_and_documented_id_collisions(monkeypatch):
    # Same aliases/IDs seen in 2026-27 GW16 matches.csv and teams.csv.
    # 3 is Arsenal FPL code but Bournemouth ID; 1 is United code but Arsenal ID.
    team_rows = [
        {"id": "1", "code": "3", "name": "Arsenal"},
        {"id": "16", "code": "1", "name": "Man Utd"},
        {"id": "3", "code": "91", "name": "Bournemouth"},
        {"id": "15", "code": "43", "name": "Man City"},
        {"id": "11", "code": "88", "name": "Hull City"},
    ]
    fixtures = [
        ("26-27-prem-arsenal-vs-manchester-united", "3.0", "1.0"),  # actual code
        ("26-27-prem-manchester-city-vs-hull-city", "43.0", "88.0"),  # actual code
        ("26-27-efl-cup-arsenal-vs-manchester-united-2026-12-14", "1", "16"),  # documented IDs
        ("26-27-efl-cup-manchester-city-vs-bradford-city-2026-12-14", "43.0", ""),
    ]
    data = {
        "matches.csv": [dict(match_id=mid, finished="True", kickoff_time="2026-12-15T20:00:00",
                             home_team=home, away_team=away) for mid, home, away in fixtures],
        "playermatchstats.csv": [
            {"match_id": mid, "player_id": pid, "minutes_played": "90"} for mid, _h, _a in fixtures
            for pid in ("7", "8", "389")],
        "teams.csv": team_rows,
        "players.csv": [{"player_id": pid, "web_name": name, "team_code": code, "position": "MID"}
                        for pid, name, code in (("7", "Arsenal player", "3"), ("8", "United player", "1"),
                                                ("389", "Matheus N.", "43"))],
    }
    monkeypatch.setattr(f, "fetch_csv", lambda url: data[url.rsplit("/", 1)[1]])
    rows = {(r["match_id"], r["player_id"]): r for r in f.rows_for("2026-2027", 16)}
    for mid in (fixtures[0][0], fixtures[2][0]):
        assert (rows[mid, 7]["opponent"], rows[mid, 7]["is_home"]) == ("Man Utd", True)
        assert (rows[mid, 8]["opponent"], rows[mid, 8]["is_home"]) == ("Arsenal", False)
        assert rows[mid, 389]["opponent"] is rows[mid, 389]["is_home"] is None
    row = rows[fixtures[1][0], 389]
    assert (row["opponent"], row["is_home"]) == ("Hull City", True)
    row = rows[fixtures[3][0], 389]
    assert row["match_date"] == "2026-12-15"  # The 14Dec suffix is stale, never the date.
    assert row["opponent"] is row["is_home"] is None  # Native away numeric ID missing.


def test_import_rejects_unknown_ambiguous_malformed_or_reused_ids(monkeypatch):
    mid = "26-27-prem-team-alpha-vs-team-beta"
    data = {
        "matches.csv": [dict(match_id=mid, finished="True", kickoff_time="2026-12-15T20:00:00",
                             home_team="10.0", away_team="20.0")],
        "playermatchstats.csv": [
            {"match_id": mid, "player_id": "7", "minutes_played": "90"},
            {"match_id": mid, "player_id": "7.4", "minutes_played": "90"}],
        "teams.csv": [{"id": "1", "code": "10", "name": "Alpha", "fotmob_name": "Team Alpha"},
                      {"id": "2", "code": "20", "name": "Beta", "fotmob_name": "Team Beta"}],
        "players.csv": [{"player_id": "7", "web_name": "Actual", "team_code": "10", "position": "MID"}],
    }
    monkeypatch.setattr(f, "fetch_csv", lambda url: data[url.rsplit("/", 1)[1]])
    def actual():
        return f.rows_for("2026-2027", 16)
    rows = actual()
    assert len(rows) == 1 and rows[0]["is_home"] is True and rows[0]["opponent"] == "Beta"
    for bad in ("", "20.4", "nan", "-20", "2e1", "999", "True", "10"):
        data["matches.csv"][0]["away_team"] = bad
        rows = actual()
        assert len(rows) == 1 and rows[0]["is_home"] is rows[0]["opponent"] is None, bad
    data["matches.csv"][0]["away_team"] = "20"
    original = list(data["teams.csv"])
    data["teams.csv"].append({"id": "3", "code": "20", "name": "Nonunique code"})
    assert actual()[0]["opponent"] is None
    data["teams.csv"] = original + [{"id": "3", "code": "99", "name": "Beta duplicate",
                                       "fotmob_name": "Team Beta"}]
    assert actual()[0]["opponent"] is None
    data["teams.csv"] = original
    data["matches.csv"].append(dict(data["matches.csv"][0], away_team="999"))
    assert actual() == []  # conflicting duplicate native match
    data["matches.csv"] = data["matches.csv"][:1]
    data["matches.csv"][0]["kickoff_time"] = "2026-02-31"
    assert actual() == []


def test_historic_alias_not_accepted_for_wrong_current_club_or_explicit_conflict():
    mid = "26-27-prem-manchester-city-vs-arsenal"
    date = f._ordered_slug(mid, "2026-2027")
    assert date == ("manchester-city", "arsenal")
    assert f._ordered_slug(mid, "2025-2026") is None
    assert f._ordered_slug("26-27-prem-man-city-vs-man-city", "2026-2027") is None
    for row in (
        {"id": "15", "code": "43", "name": "Other Club"},
        {"id": "15", "code": "44", "name": "Man City"},
        {"id": "15", "code": "43", "name": "Man City", "fotmob_name": "Other Club"},
    ):
        assert f._resolve_side(row["code"], date[0], f._unique_index([row], "id"),
                               f._unique_index([row], "code")) is None
