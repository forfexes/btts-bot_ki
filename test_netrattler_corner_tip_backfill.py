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


def test_actual_main_never_repeats_empty_stats_and_discards_late_conflict(monkeypatch):
    from collections import Counter
    from types import SimpleNamespace
    import copy
    import netrattler_corner_tip_backfill as backfill

    def full(fid,home,away,hid,aid,day="2020-01-02"):
        return dict(fixture=dict(id=fid,status={"short":"FT"},date=day+"T15:00:00Z"),
                    teams={"home":{"id":hid,"name":home},"away":{"id":aid,"name":away}},
                    league={"id":88},goals={"home":2,"away":1})
    early=full(1,"Acassuso","All Boys",10,11)
    empty=full(2,"Bedford Town","Radcliffe",20,21)
    stable=full(3,"Example Home","Example Away",30,31)
    wrong=full(4,"Acassuso Reserves","All Boys",40,11)
    conflicting=copy.deepcopy(early)
    conflicting["goals"]["home"]=3
    tips=[{"date":"2020-01-02","match":"Acassuso vs All Boys"},
          *[{"date":"2020-01-02","match":"Bedford Town vs Radcliffe"} for _ in range(5)],
          {"date":"2020-01-02","match":"Example Home vs Example Away"},
          {"date":"2020-01-10","match":"Acassuso vs All Boys"},
          {"date":"2020-01-20","match":"Acassuso vs All Boys"}]
    fixtures={"2020-01-02":[early,empty,stable],"2020-01-11":[conflicting],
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
            assert fid in (1,3)
            hid,aid={1:(10,11),3:(30,31)}[fid]
            return answer({"errors":[],"response":[{"team":{"id":hid},"statistics":[{"type":"Corner Kicks","value":0}]},
                                       {"team":{"id":aid},"statistics":[{"type":"Corner Kicks","value":7}]}]})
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
    monkeypatch.setattr(backfill.requests,"get",fake_get)
    monkeypatch.setattr(backfill.requests,"post",fake_post)
    monkeypatch.setattr(backfill.time,"sleep",lambda _:None)
    backfill.main()
    assert stats_calls=={1:1,2:1,3:1}
    assert len(posts)==1
    assert posts[0]["params"]=={"on_conflict":"fixture_id"}
    assert posts[0]["headers"]["Prefer"]=="resolution=ignore-duplicates,return=minimal"
    assert posts[0]["json"]==[dict(fixture_id=3,league_id=88,match_date="2020-01-02",
        home_team="Example Home",away_team="Example Away",home_corners=0,away_corners=7,
        home_goals=2,away_goals=1)]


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
              league={"id":88},goals={"home":2,"away":1})
    measured=[{"team":{"id":10},"statistics":[{"type":"Corner Kicks","value":0}]},
              {"team":{"id":11},"statistics":[{"type":"Corner Kicks","value":3}]}]
    tips=[{"date":"2020-01-02","match":"Home vs Away"},
          {"date":"2020-01-07","match":"Other vs Team"}]
    for bad in ({"errors":["quota exceeded"],"response":[]},{"response":[]},
                {"errors":[],"response":None},{"errors":[],"response":[None]}):
        def fake_get(url,**kw):
            if url.endswith("/rest/v1/tips"):
                return answer(tips)
            if url.endswith("/fixtures/statistics"):
                return answer({"errors":[],"response":measured})
            day=kw["params"]["date"]
            if day=="2020-01-06":
                # Even after a legitimate earlier measurement was staged, no
                # writes should occur if a later source response is invalid.
                return answer(bad)
            return answer({"errors":[],"response":[good] if day=="2020-01-02" else []})
        monkeypatch.setattr(backfill.requests,"get",fake_get)
        with pytest.raises(ValueError,match="API-Football response"):
            backfill.main()
        assert not posts
    previous_get=fake_get
    def http_failure(url,**kw):
        if kw.get("params",{}).get("date")=="2020-01-06":
            return SimpleNamespace(json=lambda:{"errors":[],"response":[]},raise_for_status=no_status)
        return previous_get(url,**kw)
    monkeypatch.setattr(backfill.requests,"get",http_failure)
    with pytest.raises(RuntimeError,match="HTTP"):
        backfill.main()
    assert not posts
