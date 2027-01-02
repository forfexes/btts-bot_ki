from test_netrattler_apif_result_transport import guarded_get
from netrattler_corner_tip_backfill import split_match, pick_fixture

def fx(i, h, a, st="FT"):
    return {"fixture": {"id": i, "status": {"short": st}}, "teams": {"home": {"name": h}, "away": {"name": a}}}

def test_split():
    assert split_match("Acassuso vs All Boys") == ("Acassuso", "All Boys")
    assert split_match("nix") == (None, None)

def test_unique_and_finished_only():
    pool = [fx(1, "Acassuso", "All Boys"), fx(2, "Other", "Team"), fx(3, "Acassuso", "All Boys", "NS")]
    assert pick_fixture(pool, "Acassuso", "All Boys")["fixture"]["id"] == 1
    assert pick_fixture(pool, "All Boys", "Acassuso") is None
    assert pick_fixture(pool + [fx(4, "Acassuso", "All Boys")], "Acassuso", "All Boys") is None

def test_exact_canonical_identity_only():
    # Known syntactic club tokens remain accepted; arbitrary subset matches
    # can identify a different squad even when only one fixture is returned.
    assert pick_fixture([fx(1, "FC Acassuso", "All Boys")], "Acassuso", "All Boys")["fixture"]["id"] == 1
    for h,a in (("Club Atletico Acassuso","All Boys"),
                ("Acassuso Reserves","All Boys"),
                ("Acassuso Women","All Boys"),
                ("Acassuso U21","All Boys")):
        assert pick_fixture([fx(1,h,a)], "Acassuso","All Boys") is None
    assert pick_fixture([fx(2,"Bedford","Radcliffe Borough")],"Bedford Town","Radcliffe") is None


def test_native_duplicate_copy_conflicts_fail_closed():
    import copy
    one=fx(1,"Acassuso","All Boys")
    assert pick_fixture([one,copy.deepcopy(one)],"Acassuso","All Boys")==one
    for other in (fx(1,"Acassuso","All Boys","NS"),
                  fx(1,"Acassuso Reserves","All Boys"),
                  dict(one,goals={"home":1,"away":0})):
        assert pick_fixture([one,other],"Acassuso","All Boys") is None
        assert pick_fixture([other,one],"Acassuso","All Boys") is None
    assert pick_fixture([fx(1,"Acassuso","All Boys","AET")],"Acassuso","All Boys") is None
    assert pick_fixture([one,fx(2,"Acassuso","All Boys","PEN")],"Acassuso","All Boys") is None


def test_actual_main_never_repeats_empty_stats_and_discards_late_conflict(monkeypatch,capsys):
    from collections import Counter
    from types import SimpleNamespace
    import copy
    import netrattler_corner_tip_backfill as backfill

    def full(fid,home,away,hid,aid,day="2020-01-02"):
        return dict(fixture=dict(id=fid,status={"short":"FT"},date=day+"T15:00:00Z"),
                    teams={"home":{"id":hid,"name":home},"away":{"id":aid,"name":away}},
                    league={"id":88,"country":"Argentina","name":"Primera"},goals={"home":2,"away":1})
    early=full(1,"Acassuso","All Boys",10,11)
    empty=full(2,"Bedford Town","Radcliffe",20,21)
    stable=full(3,"Example Home","Example Away",30,31)
    wrong=full(4,"Acassuso Reserves","All Boys",40,11)
    invalid=full(5,"Rejected Home","Rejected Away",50,51)
    conflicting=copy.deepcopy(early)
    conflicting["goals"]["home"]=3
    tips=[{"date":"2020-01-02","match":"Acassuso vs All Boys","league":"Argentina - Primera"},
          *[{"date":"2020-01-02","match":"Bedford Town vs Radcliffe","league":"Argentina - Primera"} for _ in range(5)],
          {"date":"2020-01-02","match":"Example Home vs Example Away","league":"Argentina - Primera"},
          {"date":"2020-01-02","match":"Rejected Home vs Rejected Away","league":"Argentina - Primera"},
          {"date":"2020-01-10","match":"Acassuso vs All Boys","league":"Argentina - Primera"},
          {"date":"2020-01-20","match":"Acassuso vs All Boys","league":"Argentina - Primera"}]
    fixtures={"2020-01-02":[early,empty,stable,invalid],"2020-01-11":[conflicting],
              "2020-01-20":[wrong]}
    stats_calls=Counter()
    posts=[]
    def answer(body):
        return SimpleNamespace(json=lambda:body,raise_for_status=lambda:None)
    def fake_get(url,**kw):
        if url.endswith("/rest/v1/tips"):
            return answer(tips)
        if url.endswith("/fixtures/statistics"):
            fid=kw["params"]["fixture"]
            stats_calls[fid]+=1
            if fid==2:return answer({"errors":[],"response":[]})
            if fid==5:return answer({"errors":[],"response":[{"team":{"id":50},"statistics":[{"type":"Corner Kicks","value":0}]}]})
            assert fid in (1,3)
            hid,aid={1:(10,11),3:(30,31)}[fid]
            return answer({"errors":[],"response":[{"team":{"id":hid},"statistics":[{"type":"Corner Kicks","value":0}]},
                                       {"team":{"id":aid},"statistics":[{"type":"Corner Kicks","value":7}]}]})
        if url.endswith("/rest/v1/netrattler_api_corner_history"):return answer([])
        assert url.endswith("/fixtures")
        return answer({"errors":{},"response":fixtures.get(kw["params"]["date"],[])})
    def fake_post(url,**kw):
        assert url.endswith("/rest/v1/netrattler_api_corner_history")
        posts.append(kw)
        return answer({})
    monkeypatch.setenv("SUPABASE_URL","https://db.example.test")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY","offline")
    monkeypatch.setenv("API_FOOTBALL_KEYS","offline")
    monkeypatch.setattr(backfill,"DRY",False)
    monkeypatch.setattr(backfill,"MAX_CALLS",100)
    monkeypatch.setattr(backfill.requests,"get",guarded_get(fake_get))
    monkeypatch.setattr(backfill.requests,"post",fake_post)
    monkeypatch.setattr(backfill.time,"sleep",lambda _:None)
    backfill.main()
    assert stats_calls=={2:1,3:1,5:1}
    assert "CTB_DIAG date_calls=9 stats_calls=3 unique_selected=3 stats_empty=1 stats_rejected=1 stats_measured=1" in capsys.readouterr().out
    assert len(posts)==1
    assert posts[0]["params"]=={"on_conflict":"fixture_id"}
    assert posts[0]["headers"]["Prefer"]=="resolution=ignore-duplicates,return=minimal"
    assert posts[0]["json"]==[dict(fixture_id=3,league_id=88,match_date="2020-01-02",
        home_team="Example Home",away_team="Example Away",home_corners=0,away_corners=7,
        home_goals=2,away_goals=1)]

    # A paid response with an equal daily counter must discard all staged
    # writes even when a previous detail response already measured corners.
    import pytest
    stats_calls.clear(); posts.clear()
    trace=[]
    monkeypatch.setattr(backfill.requests,"get",guarded_get(fake_get,trace,anomaly_at=12))
    with pytest.raises(backfill.HistoryQuotaPaused,match="quota_changed_reset_or_stale"):
        backfill.main()
    assert stats_calls=={2:1,3:1,5:1}
    assert not posts and len(trace)==13
    out=capsys.readouterr().out
    assert "CTB_QUOTA_PAUSE phase=measurement local_attempts=13 accepted_date_calls=9 accepted_stats_calls=2 staged_rows_discarded=1 writes_attempted=0 unique_selected=3 measurement_remaining=1 stats_empty=1 stats_rejected=0" in out

    stats_calls.clear(); posts.clear(); trace.clear()
    monkeypatch.setattr(backfill.requests,"get",guarded_get(fake_get,trace,anomaly_at=2))
    with pytest.raises(backfill.HistoryQuotaPaused,match="quota_changed_reset_or_stale"):
        backfill.main()
    assert not posts and not stats_calls and len(trace)==3
    assert "CTB_QUOTA_PAUSE phase=inventory local_attempts=3 accepted_date_calls=1 accepted_stats_calls=0 staged_rows_discarded=0 writes_attempted=0 unique_selected=0 measurement_remaining=unknown stats_empty=0 stats_rejected=0" in capsys.readouterr().out


def test_main_aborts_on_tip_http_or_malformed_source_envelope(monkeypatch):
    from types import SimpleNamespace
    import pytest
    import netrattler_corner_tip_backfill as backfill
    monkeypatch.setenv("SUPABASE_URL","https://db.example.test")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY","offline")
    monkeypatch.setenv("API_FOOTBALL_KEYS","offline")
    monkeypatch.setattr(backfill,"DRY",False)
    monkeypatch.setattr(backfill,"MAX_CALLS",100)
    monkeypatch.setattr(backfill.time,"sleep",lambda _:None)
    posts=[]
    monkeypatch.setattr(backfill.requests,"post",lambda *a,**k:posts.append(k))
    def answer(body):
        return SimpleNamespace(json=lambda:body,raise_for_status=lambda:None)
    def no_status():
        raise RuntimeError("HTTP request failed")
    monkeypatch.setattr(backfill.requests,"get",
        lambda *a,**kw:SimpleNamespace(json=lambda:[],raise_for_status=no_status))
    with pytest.raises(RuntimeError,match="HTTP"):
        backfill.main()
    assert not posts
    monkeypatch.setattr(backfill.requests,"get",lambda *a,**kw:answer({"error":"bad tips"}))
    with pytest.raises(ValueError,match="Pending corner tips"):
        backfill.main()

    good=dict(fixture=dict(id=1,status={"short":"FT"},date="2020-01-02T15:00:00Z"),
              teams={"home":{"id":10,"name":"Home"},"away":{"id":11,"name":"Away"}},
              league={"id":88,"country":"Argentina","name":"Primera"},goals={"home":2,"away":1})
    measured=[{"team":{"id":10},"statistics":[{"type":"Corner Kicks","value":0}]},
              {"team":{"id":11},"statistics":[{"type":"Corner Kicks","value":3}]}]
    tips=[{"date":"2020-01-02","match":"Home vs Away","league":"Argentina - Primera"},
          {"date":"2020-01-07","match":"Other vs Team","league":"Argentina - Primera"}]
    for bad in ({"errors":["quota exceeded"],"response":[]},{"response":[]},
                {"errors":[],"response":None},{"errors":[],"response":[None]}):
        def fake_get(url,**kw):
            if url.endswith("/rest/v1/tips"):
                return answer(tips)
            if url.endswith("/fixtures/statistics"):
                return answer({"errors":[],"response":measured})
            if url.endswith("/rest/v1/netrattler_api_corner_history"):return answer([])
            day=kw["params"]["date"]
            if day=="2020-01-06":
                # Even after a legitimate earlier measurement was staged, no
                # writes should occur if a later source response is invalid.
                return answer(bad)
            return answer({"errors":[],"response":[good] if day=="2020-01-02" else []})
        monkeypatch.setattr(backfill.requests,"get",guarded_get(fake_get))
        with pytest.raises(ValueError,match="API-Football response"):
            backfill.main()
        assert not posts
    previous_get=fake_get
    def http_failure(url,**kw):
        if kw.get("params",{}).get("date")=="2020-01-06":
            return SimpleNamespace(json=lambda:{"errors":[],"response":[]},raise_for_status=no_status)
        return previous_get(url,**kw)
    monkeypatch.setattr(backfill.requests,"get",guarded_get(http_failure))
    with pytest.raises(RuntimeError,match="HTTP"):
        backfill.main()
    assert not posts

    def quota_denial(url,**kw):
        if kw.get("params",{}).get("date")=="2020-01-06":
            return SimpleNamespace(status_code=429,ok=False,json=lambda:[],raise_for_status=no_status)
        return previous_get(url,**kw)
    monkeypatch.setattr(backfill.requests,"get",guarded_get(quota_denial))
    with pytest.raises(backfill.HistoryQuotaPaused,match="provider_http_429"):
        backfill.main()
    assert not posts

def test_retained_exact_skips_only_native_proof(monkeypatch,capsys):
    from types import SimpleNamespace
    import netrattler_corner_tip_backfill as b
    from collections import Counter
    games=[]
    tips=[]
    for fid in range(1,6):
        h,a=f"Home {fid}",f"Away {fid}"
        games.append(dict(fixture=dict(id=fid,status={"short":"FT"},date="2020-02-02T15:00:00Z"),
                          teams={"home":{"id":fid*10,"name":h},"away":{"id":fid*10+1,"name":a}},
                          league={"id":88,"country":"Argentina","name":"Primera"},
                          goals={"home":2,"away":1}))
        tips.append({"date":"2020-02-02","match":f"{h} vs {a}",
                     "league":"Italy - Serie A U19" if fid==5 else "Argentina - Primera"})
    def retained(fid):
        return dict(fixture_id=fid,league_id=88,match_date="2020-02-02",
                    home_team=f"Home {fid}",away_team=f"Away {fid}",home_goals=2,
                    away_goals=1,home_corners=0,away_corners=7)
    assert b.retained_exact(retained(1),games[0])
    for key,value in (("league_id",99),("match_date","2020-02-03"),("home_goals",3),
                      ("away_team","Other"),("home_corners",True),("away_corners",31)):
        assert not b.retained_exact(dict(retained(1),**{key:value}),games[0])
    assert not b.competition_matches("Primera",games[0])
    assert not b.competition_matches("Italy - Primera",games[0])
    calls=Counter()
    posts=[]
    def ans(body):return SimpleNamespace(json=lambda:body,raise_for_status=lambda:None)
    def get(url,**kw):
        if url.endswith("/rest/v1/tips"):return ans(tips)
        if url.endswith("/rest/v1/netrattler_api_corner_history"):
            assert kw["params"]["fixture_id"]=="in.(1,2,3,4,5)"
            calls["retained"]+=1
            return ans([retained(1),dict(retained(2),home_goals=3),retained(3),retained(3),retained(5)])
        if url.endswith("/fixtures/statistics"):
            fid=kw["params"]["fixture"]
            calls[fid]+=1
            return ans({"errors":[],"response":[{"team":{"id":fid*10},"statistics":[{"type":"Corner Kicks","value":0}]},
                                                 {"team":{"id":fid*10+1},"statistics":[{"type":"Corner Kicks","value":7}]}]})
        return ans({"errors":[],"response":games if kw["params"]["date"]=="2020-02-02" else []})
    monkeypatch.setenv("SUPABASE_URL","https://db.example.test")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY","offline")
    monkeypatch.setenv("API_FOOTBALL_KEYS","offline")
    monkeypatch.setattr(b,"DRY",False)
    monkeypatch.setattr(b,"MAX_CALLS",100)
    monkeypatch.setattr(b.requests,"get",guarded_get(get))
    monkeypatch.setattr(b.requests,"post",lambda *a,**k:(posts.append(k),ans({}))[1])
    monkeypatch.setattr(b.time,"sleep",lambda _:None)
    b.main()
    assert calls=={"retained":1,4:1}
    assert posts[0]["json"]==[retained(4)]
    out=capsys.readouterr().out
    assert "CTB_DIAG date_calls=3 stats_calls=1 unique_selected=5 stats_empty=0 stats_rejected=0 stats_measured=1" in out
    assert "retained_exact=2" in out and "retained_conflict=2" in out and "Wettbewerb unklar 1" in out

def test_retained_read_failure_never_falls_back_to_provider(monkeypatch):
    from types import SimpleNamespace
    import pytest
    import netrattler_corner_tip_backfill as b
    fixture=dict(fixture=dict(id=1,status={"short":"FT"},date="2020-02-02T15:00:00Z"),
                 teams={"home":{"id":10,"name":"Home"},"away":{"id":11,"name":"Away"}},
                 league={"id":88,"country":"Argentina","name":"Primera"},goals={"home":2,"away":1})
    monkeypatch.setenv("SUPABASE_URL","https://db.example.test")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY","offline")
    monkeypatch.setenv("API_FOOTBALL_KEYS","offline")
    monkeypatch.setattr(b,"DRY",False)
    monkeypatch.setattr(b,"MAX_CALLS",100)
    monkeypatch.setattr(b.time,"sleep",lambda _:None)
    def forbidden(*a,**kw):raise AssertionError("unexpected stats/write")
    monkeypatch.setattr(b.requests,"post",forbidden)
    for bad in (401,402,403,429,{"error":"not a row list"},[{"fixture_id":999}], [None]):
        def get(url,**kw):
            if url.endswith("/rest/v1/tips"):
                body=[{"date":"2020-02-02","match":"Home vs Away","league":"Argentina - Primera"}]
            elif url.endswith("/fixtures/statistics"):
                forbidden()
            elif url.endswith("/rest/v1/netrattler_api_corner_history"):
                if type(bad) is int:
                    def fail():raise RuntimeError(f"HTTP {bad}")
                    return SimpleNamespace(json=lambda:[],raise_for_status=fail)
                body=bad
            else:
                body={"errors":[],"response":[fixture] if kw["params"]["date"]=="2020-02-02" else []}
            return SimpleNamespace(json=lambda:body,raise_for_status=lambda:None)
        monkeypatch.setattr(b.requests,"get",guarded_get(get))
        with pytest.raises((RuntimeError,ValueError)):
            b.main()


def test_diagnostic_budget_no_extra_requests(monkeypatch,capsys):
    from types import SimpleNamespace
    import netrattler_corner_tip_backfill as b
    requests=[]
    fixture=dict(fixture=dict(id=1,status={"short":"FT"},date="2020-02-02T15:00:00Z"),
                 teams={"home":{"id":10,"name":"Home"},"away":{"id":11,"name":"Away"}},
                 league={"id":88,"country":"Argentina","name":"Primera"},goals={"home":2,"away":1})
    def answer(body):return SimpleNamespace(json=lambda:body,raise_for_status=lambda:None)
    def get(url,**kw):
        requests.append((url,kw.get("params")))
        if url.endswith("/rest/v1/tips"):
            return answer([{"date":"2020-02-02","match":"Home vs Away","league":"Argentina - Primera"}])
        if url.endswith("/rest/v1/netrattler_api_corner_history"):
            return answer([])
        if url.endswith("/fixtures/statistics"):
            raise AssertionError("budget gate must not issue stats request")
        return answer({"errors":[],"response":[fixture] if kw["params"]["date"]=="2020-02-02" else []})
    monkeypatch.setenv("SUPABASE_URL","https://db.example.test")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY","offline")
    monkeypatch.setenv("API_FOOTBALL_KEYS","offline")
    monkeypatch.setattr(b,"DRY",False)
    monkeypatch.setattr(b,"MAX_CALLS",4)
    trace=[]
    monkeypatch.setattr(b.requests,"get",guarded_get(get, trace))
    monkeypatch.setattr(b.requests,"post",lambda *a,**kw:(_ for _ in ()).throw(AssertionError("unexpected post")))
    monkeypatch.setattr(b.time,"sleep",lambda _:None)
    b.main()
    out=capsys.readouterr().out
    assert "API-Budget erreicht" in out
    assert "CTB_DIAG date_calls=3 stats_calls=0 unique_selected=1 stats_empty=0 stats_rejected=0 stats_measured=0" in out
    assert "API-Calls 4" in out
    assert len(requests)==5
    assert len(trace)==4 and trace[0].endswith('/status')

    # Status counts within the original cap. An incomplete discovery must
    # not read retained proof or query measurements, even for an earlier hit.
    requests.clear(); trace.clear()
    monkeypatch.setattr(b,"MAX_CALLS",3)
    monkeypatch.setattr(b.requests,"get",guarded_get(get,trace))
    b.main()
    assert len(trace)==3 and len(requests)==3
    assert not any('netrattler_api_corner_history' in url for url,_ in requests)
    assert "API-Calls 3" in capsys.readouterr().out



def test_rotating_measurement_window_covers_all_stable_ids():
    from netrattler_corner_tip_backfill import measurement_window
    ids = list(reversed(range(1, 216))) + [7, 7]
    windows = [measurement_window(ids, 40, i) for i in range(6)]
    assert [len(w) for w in windows] == [40, 40, 40, 40, 40, 15]
    assert sorted(x for w in windows for x in w) == list(range(1, 216))
    assert measurement_window(ids, 40, 6) == windows[0]
    assert measurement_window([4, 2, 3], 40, 123) == [2, 3, 4]


def test_main_rotates_bounded_measurements_without_loosening_quota(monkeypatch, capsys):
    from types import SimpleNamespace
    import netrattler_corner_tip_backfill as b
    games, tips, stats, posts = [], [], [], []
    for i in range(1, 6):
        h, a = f"Home {i}", f"Away {i}"
        games.append(dict(fixture=dict(id=i,status={"short":"FT"},date="2020-02-02T15:00:00Z"),
                          teams={"home":{"id":i*10,"name":h},"away":{"id":i*10+1,"name":a}},
                          league={"id":88,"country":"Argentina","name":"Primera"},
                          goals={"home":2,"away":1}))
        tips.append({"date":"2020-02-02","match":f"{h} vs {a}","league":"Argentina - Primera"})
    def answer(body):
        return SimpleNamespace(json=lambda:body,raise_for_status=lambda:None)
    def get(url, **kw):
        if url.endswith("/rest/v1/tips"): return answer(tips)
        if url.endswith("/rest/v1/netrattler_api_corner_history"): return answer([])
        if url.endswith("/fixtures/statistics"):
            fid = kw["params"]["fixture"]
            stats.append(fid)
            if fid != 4: return answer({"errors":[],"response":[]})
            return answer({"errors":[],"response":[
                {"team":{"id":40},"statistics":[{"type":"Corner Kicks","value":0}]},
                {"team":{"id":41},"statistics":[{"type":"Corner Kicks","value":7}]}]})
        return answer({"errors":[],"response":games if kw["params"]["date"]=="2020-02-02" else []})
    monkeypatch.setenv("SUPABASE_URL","https://db.example.test")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY","offline")
    monkeypatch.setenv("API_FOOTBALL_KEYS","offline")
    monkeypatch.setenv("GITHUB_RUN_NUMBER","0")
    monkeypatch.setattr(b,"DRY",False)
    monkeypatch.setattr(b,"MAX_CALLS",100)
    monkeypatch.setattr(b,"MEASUREMENT_BATCH",2)
    monkeypatch.setattr(b.requests,"get",guarded_get(get))
    monkeypatch.setattr(b.requests,"post",lambda *a,**kw:(posts.append(kw),answer({}))[1])
    monkeypatch.setattr(b.time,"sleep",lambda _:None)
    b.main()
    assert stats == [1,2] and not posts
    monkeypatch.setenv("GITHUB_RUN_NUMBER","1")
    monkeypatch.setattr(b.requests,"get",guarded_get(get))
    b.main()
    assert stats == [1,2,3,4]
    assert len(posts)==1 and posts[0]["json"][0]["fixture_id"]==4
    assert "selected_for_measurement=2 deferred=3" in capsys.readouterr().out
