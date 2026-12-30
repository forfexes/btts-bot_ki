import unittest
import netrattler_x1_snapshot_collector as c

class T(unittest.TestCase):
    def test_league_filter(self):
        self.assertTrue(c.wanted_league("England. Premier League"))
        self.assertTrue(c.wanted_league("UEFA Champions League"))
        self.assertFalse(c.wanted_league("England. Premier League. Women"))
        self.assertFalse(c.wanted_league("Thailand. League 3"))

    def test_pick_skips_done_and_out_of_window(self):
        now = 1_000_000.0
        items = [
            {"I": 1, "O1": "Arsenal", "O2": "Chelsea", "L": "England. Premier League", "S": now + 3600},
            {"I": 2, "O1": "Leeds", "O2": "Hull", "L": "England. Championship", "S": now + 3600},
            {"I": 3, "O1": "Bayern", "O2": "Mainz", "L": "Germany. Bundesliga", "S": now + 5 * 86400},
            {"I": 4, "O1": "A", "O2": "B", "L": "Thailand. League 3", "S": now + 3600},
        ]
        got = c.pick_games(items, {"Leeds vs Hull"}, now, 36, 10)
        self.assertEqual(got, [(1, "Arsenal vs Chelsea")])

    def test_game_detail_requests_subgames(self):
        import inspect, netrattler_prop_sources as ps
        self.assertIn('"isSubGames": "true"', inspect.getsource(c.run))
        self.assertIn('"isSubGames": "true"', inspect.getsource(ps.fetch_1xbet_player_props))

    def test_tip_run_snapshot_dedups_repeated_subgames(self):
        import netrattler_prop_sources as ps
        sub = {"Value": {"E": [{"G": 7, "T": 1, "P": 0.5, "C": 1.9, "PL": {"N": "Bukayo Saka", "T": 1}}] * 5}}
        val = {"SG": [{"TG": "Players' stats", "CI": 1}, {"TG": "Players' stats", "CI": 2}]}
        old_get, old_rows, old_seen = ps._get_json, list(ps.X1_SNAPSHOT), set(ps._X1_SNAPSHOT_SEEN)
        try:
            ps._get_json = lambda *a, **k: sub
            ps.X1_SNAPSHOT.clear(); ps._X1_SNAPSHOT_SEEN.clear()
            ps._snapshot_x1_player_markets("https://h", val, "Arsenal vs Chelsea")
            self.assertEqual(len(ps.X1_SNAPSHOT), 1)
            self.assertLessEqual(ps._X1_SNAPSHOT_MAX_ROWS, 5000)
        finally:
            ps._get_json = old_get
            ps.X1_SNAPSHOT[:] = old_rows
            ps._X1_SNAPSHOT_SEEN.clear(); ps._X1_SNAPSHOT_SEEN.update(old_seen)

if __name__ == "__main__":
    unittest.main()


def test_prune_windows_are_small_ordered_and_bounded():
    from datetime import datetime, timedelta, timezone
    import netrattler_x1_snapshot_collector as c
    cut = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)
    w = c.prune_windows(cut - timedelta(hours=10), cut, 3, 40)
    assert len(w) == 4 and w[0][0] == (cut - timedelta(hours=10)).isoformat() and w[-1][1] == cut.isoformat()
    assert all(a < b for a, b in w)
    assert len(c.prune_windows(cut - timedelta(days=30), cut, 3, 40)) == 40
    assert c.prune_windows(cut, cut, 3, 40) == []


def test_prune_timeout_never_aborts_collector(monkeypatch):
    from datetime import datetime, timedelta, timezone
    import requests
    import netrattler_x1_snapshot_collector as c
    monkeypatch.setattr(c, "_oldest_captured", lambda: datetime.now(timezone.utc) - timedelta(days=3))
    calls = []

    def boom(*a, **k):
        calls.append(k.get("params"))
        raise requests.exceptions.ReadTimeout("slow")
    monkeypatch.setattr(c.requests, "delete", boom)
    info = c.prune()
    assert info["failed"] == 1 and len(calls) == 1
    assert "captured_at.gte." in calls[0]["and"] and "captured_at.lt." in calls[0]["and"]


def test_pick_diagnostics_explain_zero_picks_and_preserve_ten_hour_window():
    now=1_000_000
    def game(i, start, league="England. Premier League"):
        return {"I":i,"O1":f"Home {i}","O2":f"Away {i}","L":league,"S":start}
    rows=[game(1,now+32*3600),game(2,now-1),game(3,None),game(4,float("nan")),
          game(5,True),game(6,now+3600,"Other"),game(7,now+3600),game(0,now+3600),
          {"I":9,"S":now+3600},None]
    diag={}
    assert not c.pick_games(rows,{"Home 7 vs Away 7"},now,10,40,diag)
    assert diag=={"scanned":10,"beyond_window":1,"already_started":1,"missing_or_invalid_start":3,
                  "outside_league_scope":1,"already_snapshotted":1,"missing_fixture_id":1,
                  "missing_teams":1,"malformed_item":1}
    diag={}
    assert c.pick_games([game(1,now+10*3600),game(2,now+3600)],set(),now,10,1,diag)==[(1,"Home 1 vs Away 1")]
    assert diag=={"scanned":2,"eligible":1,"limit_skipped":1}


def test_run_detail_diagnostics_distinguish_no_response_no_subgame_parse_zero_and_raw_rows(monkeypatch):
    import netrattler_prop_sources as ps
    from types import SimpleNamespace
    now=1_000_000
    host="https://example.test"
    def fixture(i,start):
        return {"I":i,"O1":f"Home {i}","O2":f"Away {i}","L":"England. Premier League","S":start}
    items=[fixture(i,now+3600) for i in range(1,6)]+[fixture(6,now+32*3600),fixture(7,now+3600)]
    def details(i):
        return {**items[i-1],"SG":[{"CI":100+i,"TG":"Players' stats"}]}
    e={"G":3217,"T":4416,"PL":{"N":"Test Player","T":1,"I":42},"C":2.1,"P":.5}
    sub5={**items[4],"TG":"Players' stats","GE":[{"G":3217,"E":[[e]]}],"E":[e]}
    sub3={**items[2],"TG":"Players' stats","GE":[],"E":[]}
    responses={1:None,2:{"Value":{**items[1],"SG":[]}},3:{"Value":details(3)},
               4:{"Value":details(4)},5:{"Value":details(5)},7:{"Value":items[6]},103:{"Value":sub3},
               104:None,105:{"Value":sub5}}
    calls=[]
    def get(url,params,timeout=15):
        calls.append((url.rsplit("/",1)[-1],params.get("id")))
        if url.endswith("GetChampsZip"):
            return {"Value":[{"L":"England. Premier League","LI":1}]}
        if url.endswith("Get1x2_VZip"):
            return {"Value":items}
        return responses[params["id"]]
    monkeypatch.setattr(c,"SB","https://db.example.test")
    monkeypatch.setattr(c,"SK","offline-key")
    monkeypatch.setattr(c,"H",{})
    monkeypatch.setattr(c,"prune",lambda:{})
    monkeypatch.setattr(c,"already_snapshotted",lambda:set())
    monkeypatch.setattr(c,"db_too_full",lambda:False)
    monkeypatch.setattr(c,"HOURS_AHEAD",10)
    monkeypatch.setattr(c.time,"time",lambda:now)
    monkeypatch.setattr(c.time,"sleep",lambda *_:None)
    monkeypatch.setattr(ps,"_1X_HOSTS",[host])
    monkeypatch.setattr(ps,"_get_json",get)
    monkeypatch.setattr(ps,"X1_SNAPSHOT",[])
    monkeypatch.setattr(ps,"_X1_SNAPSHOT_SEEN",set())
    posts=[]
    monkeypatch.setattr(c.requests,"post",lambda *a,**kw: posts.append(kw.get("json")) or SimpleNamespace(status_code=201))
    stats=c.run()
    assert stats["listed"]==7 and stats["picked"]==6 and stats["not_selected"]==1
    assert stats["pick_window_hours"]==10 and stats["pick_diagnostics"]["beyond_window"]==1
    assert stats["with_player_subgames"]==3 and stats["matches_saved"]==1 and stats["rows"]==1
    d=stats["detail_diagnostics"]
    assert d["detail_attempted"]==6 and d["detail_response_ok"]==5 and d["detail_no_response"]==1
    assert d["detail_subgame_field_missing"]==1
    assert d["detail_no_player_subgame"]==1 and d["detail_with_player_subgame"]==3
    assert d["subgame_attempted"]==3 and d["subgame_response_ok"]==2 and d["subgame_no_response"]==1
    assert d["subgame_decoder_payload"]==2 and d["subgame_decoded_zero"]==1 and d["subgame_decoded_rows"]==1
    assert d["subgame_no_flat_rows"]==1 and d["subgame_snapshot_zero"]==1 and d["snapshot_rows_emitted"]==1
    assert d["detail_snapshot_zero"]==3
    assert not any(id_==6 for _,id_ in calls)
    assert len(posts)==2  # existing mocked snapshot write and existing diagnostic write, no extra requests


def test_snapshot_distinguishes_schema_or_identity_missing_from_decoded_zero(monkeypatch):
    import netrattler_prop_sources as ps
    val={"O1":"Home","O2":"Away","SG":[{"TG":"Players' stats","CI":1},{"TG":"Players' stats","CI":2}]}
    payloads=iter([{"Value":{"E":[]}},{"Value":{"TG":"Players' stats","GE":[],"O1":"Wrong","O2":"Away"}}])
    monkeypatch.setattr(ps,"X1_SNAPSHOT",[])
    monkeypatch.setattr(ps,"_X1_SNAPSHOT_SEEN",set())
    monkeypatch.setattr(ps,"_get_json",lambda *a,**k:next(payloads))
    diag={}
    ps._snapshot_x1_player_markets("https://example.test",val,"Home vs Away",diagnostics=diag)
    assert diag["subgame_response_ok"]==2
    assert diag["subgame_decoder_schema_missing"]==1 and diag["subgame_decoder_identity_mismatch"]==1
    assert "subgame_decoded_zero" not in diag and diag["subgame_snapshot_zero"]==2


def test_explicit_subgame_team_conflict_never_emits_shadow_rows(monkeypatch):
    import netrattler_prop_sources as ps
    val = {"O1": "Home", "O2": "Away",
           "SG": [{"TG": "Players' stats", "CI": 1}]}
    event = {"G": 7, "T": 1, "P": 0.5, "C": 1.9, "PL": {"N": "Test Player", "T": 1}}
    for subteams, expect in [
        ({"O1": "Wrong", "O2": "Away"}, 0),
        ({"O1": "Away", "O2": "Home"}, 0),
        ({"O2": "Wrong"}, 0),
        ({"O1": "Home", "O2": "Away"}, 1),
        ({}, 1),  # Missing identity is still unverified shadow data, not a decoded prop.
    ]:
        payload = {"Value": {"E": [event], **subteams}}
        monkeypatch.setattr(ps, "_get_json", lambda *a, **k: payload)
        for diagnostics in (None, {}):
            monkeypatch.setattr(ps, "X1_SNAPSHOT", [])
            monkeypatch.setattr(ps, "_X1_SNAPSHOT_SEEN", set())
            ps._snapshot_x1_player_markets("https://example.test", val, "Home vs Away",
                                           diagnostics=diagnostics)
            assert len(ps.X1_SNAPSHOT) == expect
            if diagnostics is not None:
                assert diagnostics.get("subgame_snapshot_identity_conflict", 0) == 1 - expect
