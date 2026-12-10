import netrattler_rapid_results as r

B = {"response": {"matches": [
    {"id": 1, "home": {"longName": "Everton", "score": 0}, "away": {"longName": "Chelsea", "score": 2},
     "status": {"finished": True, "cancelled": False}, "leagueId": 47},
    {"id": 2, "home": {"name": "A", "score": 1}, "away": {"name": "B", "score": 1}, "status": {"finished": False}},
    {"id": 3, "home": {"name": "C", "score": 1}, "away": {"name": "D", "score": 0}, "status": {"finished": True, "cancelled": True}}]}}


def test_only_finished():
    rows = r.parse_matches(B, "2026-10-17")
    assert len(rows) == 1 and rows[0]["home_team"] == "Everton" and rows[0]["away_score"] == 2 and rows[0]["source"] == "rapidapi"


def test_bad_body():
    assert r.parse_matches(None, "x") == [] and r.parse_matches({"response": {}}, "x") == []


def test_string_status_shape_does_not_crash_and_stays_conservative():
    def m(i, status, eliminated=None):
        return {"id": i, "status": status, "statusId": 4, "eliminatedTeamId": eliminated, "leagueId": 11,
                "home": {"name": "Valencia", "score": 0}, "away": {"name": "Levante", "score": 1}}
    rows = r.parse_matches({"response": {"matches": [
        m(1, "Ended"), m(2, "Not started"), m(3, "Postponed"), m(4, "Ended", eliminated=150)]}}, "2026-10-17")
    assert [x["event_id"] for x in rows] == ["1"]
    assert rows[0]["away_score"] == 1 and rows[0]["ht_home"] is None
