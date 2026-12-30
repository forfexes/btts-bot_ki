"""Offline exact native APIF side repair; no provider or database transport."""
from copy import deepcopy
from types import SimpleNamespace

import netrattler_apif_side_backfill as b
from test_netrattler_apif_result_transport import guarded_get

DAY="2026-11-24"

def row(**kw):
    return dict(player_key="fixture player",event_id="apif:123",source="apif",player_id="45",
                match_date=DAY,team="Man City",league="Premier League",home_team="Man City",away_team=None) | kw


def fixture(**kw):
    return dict(fixture={"id":123,"status":{"short":"FT"},"date":DAY+"T20:00:00Z"},
                league={"id":39,"country":"England","name":"Premier League"},
                teams={"home":{"id":1,"name":"Man City"},"away":{"id":2,"name":"Man Utd"}}) | kw


def envelope(rows,**kw):
    return dict(get="fixtures",parameters={"date":DAY},errors=[],results=len(rows),
                paging={"current":1,"total":1},response=rows) | kw


def cycle(monkeypatch, rows, body, dry=False, status=200, cap=300, anomaly_at=None, expected_provider_paths=None):
    writes,reads=[],[]
    def reply(body,status=200):
        return SimpleNamespace(json=lambda:body,ok=200<=status<300,status_code=status,raise_for_status=lambda:None)
    def get(url,**kw):
        reads.append((url,kw))
        if url.endswith("/rest/v1/player_game_log"):
            return reply(rows if kw["params"]["offset"]==0 else [])
        assert url==b.BASE+"/fixtures"
        return reply(body(kw['params']['date']) if callable(body) else body,status)
    def write(url,**kw):
        writes.append((url,kw))
        return reply({})
    monkeypatch.setenv("SUPABASE_URL","https://db.example.test")
    monkeypatch.setenv("SUPABASE_KEY","offline")
    monkeypatch.setenv("API_FOOTBALL_KEYS","offline")
    monkeypatch.setattr(b,"DRY",dry)
    monkeypatch.setattr(b,"MAX_CALLS",cap)
    trace=[]
    monkeypatch.setattr(b.requests,"get",guarded_get(get,trace,anomaly_at=anomaly_at))
    monkeypatch.setattr(b.requests,"patch",write)
    monkeypatch.setattr(b.time,"sleep",lambda _:None)
    b.main()
    data=[r for r in reads if r[0]==b.BASE+"/fixtures"]
    assert len(trace)<=cap
    if trace: assert trace[0]==b.BASE+"/status"
    assert sum(url.endswith('/fixtures') for url in trace)==len(data)
    if expected_provider_paths is not None:
        assert [url.removeprefix(b.BASE) for url in trace]==expected_provider_paths
    return data,writes


def test_eight_legacy_rows_never_query_provider_or_write(monkeypatch):
    rows=[row(player_key=f"legacy {i}",event_id=f"{DAY}:legacy {i}",source="fplci",
              team="Man City" if i<4 else "Man Utd",player_id=str(i+1)) for i in range(8)]
    calls,writes=cycle(monkeypatch,rows,envelope([fixture()]))
    assert calls==[] and writes==[]
    # APIF source does not turn the old date:name into a native fixture.
    for r in rows:r["source"]="apif"
    calls,writes=cycle(monkeypatch,rows,envelope([fixture()]))
    assert calls==[] and writes==[]


def test_actual_native_patch_only_null_and_exact_snapshot(monkeypatch):
    r=row()
    calls,writes=cycle(monkeypatch,[r],envelope([fixture()]))
    assert len(calls)==len(writes)==1
    w=writes[0][1]
    assert w["json"]=={"away_team":"Man Utd"}
    assert w["params"]=={
        "player_key":"eq.fixture player","event_id":"eq.apif:123","source":"eq.apif",
        "player_id":"eq.45","match_date":"eq."+DAY,"team":"eq.Man City",
        "league":"eq.Premier League","home_team":"eq.Man City","away_team":"is.null"}
    calls,writes=cycle(monkeypatch,[row(home_team=None,away_team=None)],envelope([fixture()]))
    assert writes[0][1]["json"]=={"home_team":"Man City","away_team":"Man Utd"}
    assert writes[0][1]["params"]["home_team"]==writes[0][1]["params"]["away_team"]=="is.null"
    calls,writes=cycle(monkeypatch,[row(team="Man Utd",home_team=None,away_team="Man Utd")],envelope([fixture()]))
    assert writes[0][1]["json"]=={"home_team":"Man City"}
    calls,writes=cycle(monkeypatch,[r],envelope([fixture()]),dry=True)
    assert len(calls)==1 and not writes


def test_native_identity_known_side_competition_and_status_fail_closed(monkeypatch):
    fx=fixture()
    wrong_league=fixture(league={"id":10,"country":"England","name":"Other league"})
    wrong_date=fixture(fixture={"id":123,"status":{"short":"FT"},"date":"2026-11-25T20:00:00Z"})
    pst=fixture(fixture={"id":123,"status":{"short":"PST"},"date":DAY+"T20:00:00Z"})
    ns=fixture(fixture={"id":123,"status":{"short":"NS"},"date":DAY+"T20:00:00Z"})
    wrong_id=fixture(fixture={"id":124,"status":{"short":"FT"},"date":DAY+"T20:00:00Z"})
    for r,fixtures in ((row(home_team="Wrong"),[fx]),(row(league="Serie A U19"),[fx]),
                        (row(team="City"),[fx]),(row(),[wrong_league]),(row(),[wrong_date]),
                        (row(),[pst]),(row(),[ns]),(row(),[wrong_id]),
                        (row(),[fx,deepcopy(fx)]),(row(),[fx,pst])):
        calls,writes=cycle(monkeypatch,[r],envelope(fixtures))
        assert len(calls)==1 and not writes
    # Duplicate exact PK must also not produce any native request.
    calls,writes=cycle(monkeypatch,[row(),row(home_team=None)],envelope([fx]))
    assert not calls and not writes
    calls,writes=cycle(monkeypatch,[row(),row(player_key="other",match_date="2026-11-25")],envelope([fx]))
    assert not calls and not writes


def test_malformed_response_or_denial_never_writes(monkeypatch):
    fx=fixture()
    for invalid in (envelope([fx],get="wrong"),envelope([fx],errors={"token":"bad"}),
                    envelope([fx],results=2),envelope([fx],parameters={"date":"wrong"}),
                    envelope([fx],paging={"current":1,"total":2}),envelope([None]),[]):
        calls,writes=cycle(monkeypatch,[row()],invalid)
        assert len(calls)==1 and not writes
    for status in (401,402,403,429):
        calls,writes=cycle(monkeypatch,[row()],envelope([fx]),status=status)
        assert len(calls)==1 and not writes


def test_only_native_apif_source_supported(monkeypatch):
    for invalid in (row(source="apif+history"),row(event_id="123"),row(event_id="apif:0"),
                    row(player_id="legacy"),row(event_id="apif:000123")):
        calls,writes=cycle(monkeypatch,[invalid],envelope([fixture()]))
        assert not calls and not writes

def test_later_native_copy_or_bad_date_cannot_invalidate_earlier_patch(monkeypatch):
    later="2026-11-25"
    r1=row()
    r2=row(player_key="second player",event_id="apif:124",match_date=later)
    other=fixture(fixture={"id":124,"status":{"short":"FT"},"date":later+"T20:00:00Z"})
    # The provider supplies the same native ID on a different requested day.
    # The first fixture must not be patched before the conflict is observed.
    conflicting=fixture(fixture={"id":123,"status":{"short":"FT"},"date":later+"T20:00:00Z"})
    def response(day):
        return envelope([fixture()]) if day==DAY else envelope([other,conflicting],parameters={"date":later})
    calls,writes=cycle(monkeypatch,[r1,r2],response,cap=3,expected_provider_paths=["/status","/fixtures","/fixtures"])
    assert len(calls)==2 and len(writes)==1
    assert writes[0][1]["params"]["event_id"]=="eq.apif:124"
    calls,writes=cycle(monkeypatch,[r1,r2],response,cap=2,expected_provider_paths=[])
    assert not calls and not writes
    def invalid_later(day):
        return envelope([fixture()]) if day==DAY else envelope([other],parameters={"date":later},paging={"current":1,"total":2})
    calls,writes=cycle(monkeypatch,[r1,r2],invalid_later)
    assert len(calls)==2 and not writes



def test_budget_and_quota_anomaly_prevent_all_incomplete_inventory_writes(monkeypatch):
    later="2026-11-25"
    r2=row(player_key="second player",event_id="apif:124",match_date=later)
    other=fixture(fixture={"id":124,"status":{"short":"FT"},"date":later+"T20:00:00Z"})
    def response(day):
        return envelope([fixture()]) if day==DAY else envelope([other],parameters={"date":later})
    for cap, cohort in ((0,[row()]),(1,[row()]),(2,[row(),r2])):
        calls,writes=cycle(monkeypatch,cohort,response,cap=cap,expected_provider_paths=[])
        assert not calls and not writes
    calls,writes=cycle(monkeypatch,[row(),r2],response,cap=3,expected_provider_paths=["/status","/fixtures","/fixtures"])
    assert len(calls)==len(writes)==2
    calls,writes=cycle(monkeypatch,[row(),r2],response,anomaly_at=2)
    assert len(calls)==2 and not writes
