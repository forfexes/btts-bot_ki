import netrattler_espn_player_import as e

def test_rows_from_summary_skips_bench_and_maps_stats():
    js = {"rosters": [
        {"team": {"displayName": "Columbus Crew"}, "roster": [
            {"athlete": {"id": "11", "displayName": "Chase Adams"}, "position": {"abbreviation": "M"},
             "stats": [{"name": "appearances", "value": 1.0}, {"name": "totalShots", "value": 2.0}, {"name": "shotsOnTarget", "value": 1.0},
                       {"name": "foulsCommitted", "value": 3.0}, {"name": "yellowCards", "value": 1.0}]},
            {"athlete": {"id": "12", "displayName": "Bench Guy"}, "stats": [{"name": "appearances", "value": 0.0}, {"name": "totalShots", "value": 0.0}]}]},
        {"team": {"displayName": "Charlotte FC"}, "roster": []}]}
    rows = e.rows_from_summary(js, {"id": "999", "date": "2026-10-14T23:30Z"}, "MLS")
    assert len(rows) == 1
    r = rows[0]
    assert (r["match_id"], r["player_id"], r["team"], r["opponent"], r["league"], r["match_date"]) == ("espn-999", 11, "Columbus Crew", "Charlotte FC", "MLS", "2026-10-14")
    assert (r["shots"], r["shots_on"], r["fouls_committed"], r["yellow"], r["source"]) == (2, 1, 3, 1, "espn")
    assert "goals" not in r


def _entry(pid, name, starter, sub_in=False, sub_out=False, plays=None):
    return {"athlete": {"id": str(pid), "displayName": name}, "starter": starter, "subbedIn": sub_in, "subbedOut": sub_out,
            "stats": [{"name": "appearances", "value": 1.0}], "plays": plays or []}


def _play(clock, substitution=False, red=False):
    return {"clock": {"displayValue": clock}, "substitution": substitution, "redCard": red}


def test_minutes_from_starters_subs_red_and_stoppage():
    js = {"keyEvents": [{"clock": {"value": 5700.0, "displayValue": "95'"}}], "rosters": [
        {"team": {"displayName": "A"}, "roster": [
            _entry(1, "Full Game", True),
            _entry(2, "Subbed Off", True, sub_out=True, plays=[_play("61'", substitution=True)]),
            _entry(3, "Sent Off", True, plays=[_play("70'", red=True)]),
            _entry(4, "Came On", False, sub_in=True, plays=[_play("61'", substitution=True)]),
            _entry(5, "In And Out", False, sub_in=True, sub_out=True, plays=[_play("46'", substitution=True), _play("80'", substitution=True)]),
            _entry(6, "Unknown Sub", False, sub_in=True)]},
        {"team": {"displayName": "B"}, "roster": []}]}
    rows = {r["player_name"]: r.get("minutes") for r in e.rows_from_summary(js, {"id": "1", "date": "2026-12-05T15:00Z"}, "X")}
    assert rows["Full Game"] == 95
    assert rows["Subbed Off"] == 61
    assert rows["Sent Off"] == 70
    assert rows["Came On"] == 34
    assert rows["In And Out"] == 34
    assert rows["Unknown Sub"] is None


def test_clock_minute_parsing_and_default_end():
    assert e._clock_minute("61'") == 61
    assert e._clock_minute("90'+3'") == 93
    assert e._clock_minute("") is None
    assert e.match_end_minute({}) == 90


def test_upsert_never_pads_missing_columns_with_null(monkeypatch):
    sent = []

    class R:
        status_code = 200

    monkeypatch.setattr(e, "SB", "http://x"); monkeypatch.setattr(e, "SK", "k")
    monkeypatch.setattr(e.requests, "post", lambda url, headers=None, json=None, timeout=0: sent.append(json) or R())
    n = e.upsert([{"match_id": "m", "player_id": 1, "minutes": 90}, {"match_id": "m", "player_id": 2}])
    assert n == 2 and len(sent) == 2 and all("minutes" not in b[0] for b in sent if b[0]["player_id"] == 2)
