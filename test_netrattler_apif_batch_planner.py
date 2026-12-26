from copy import deepcopy
from datetime import datetime,timedelta,timezone
from unittest.mock import patch
import pytest
from netrattler_apif_history import EmptyHistoryCache
from netrattler_apif_window_planner import Detail, fixture_identity
from netrattler_apif_batch_planner import plan_batch,parse_batch,PLAYER_ENDPOINT,CORNER_ENDPOINT

P,C=PLAYER_ENDPOINT,CORNER_ENDPOINT
NOW=datetime.now(timezone.utc).isoformat()


def fixture(fid):
    stamp=(datetime.fromisoformat(NOW)-timedelta(days=7)).isoformat()
    return {"fixture":{"id":fid,"date":stamp,"status":{"short":"FT"}},
            "league":{"id":39,"season":2026,"name":"League"},
            "teams":{"home":{"id":fid*10+1,"name":"Home"},
                     "away":{"id":fid*10+2,"name":"Away"}},"goals":{"home":1,"away":0}}


def detailed(fx):
    f=deepcopy(fx)
    ids=[f["teams"][x]["id"] for x in ("home","away")]
    f["players"]=[{"team":{"id":team},"players":[{"player":{"id":team*100+i,"name":f"P{chr(65+i)}"},
        "statistics":[{"games":{"minutes":90},"shots":{"total":0}}]} for i in range(11)]} for team in ids]
    f["statistics"]=[{"team":{"id":team},"statistics":[{"type":"Corner Kicks","value":i}]} for i,team in enumerate(ids)]
    f["events"]=[{"private_ignored":"ignored"}]; f["lineups"]=[{"ignored":"ignored"}]
    return f


def case(tmp_path,count=3,*,row_cap=200,existing=(),absent=None,storage_ok=True,attempts=1):
    fxs=[fixture(i) for i in range(1,count+1)]
    by={fixture_identity(f):f for f in fxs}
    ds=[Detail(e,i,3) for i in by for e in (P,C)]
    cache=EmptyHistoryCache(str(tmp_path/"unused"),"synthetic")
    plan=plan_batch(ds,by,absent=set((d.endpoint,d.identity) for d in ds) if absent is None else set(absent),
                    existing=set(existing),empty_cache=cache,now=NOW,storage_ok=storage_ok,
                    attempt_budget=attempts,row_cap_remaining=row_cap)
    return plan,fxs,cache


def envelope(plan,rows):
    return {"get":"fixtures","parameters":plan.params,"errors":[],"results":len(rows),
            "paging":{"current":1,"total":1},"response":rows}


def test_exact_batch_measured_rows_only_and_no_cache_mutation(tmp_path):
    plan,fxs,cache=case(tmp_path)
    assert plan.params=={"ids":"1-2-3"}
    with patch.object(cache,"remember",side_effect=AssertionError("not standalone empty evidence")), \
         patch.object(cache,"persist",side_effect=AssertionError("offline only")):
        result=parse_batch(envelope(plan,[detailed(f) for f in reversed(fxs)]),plan,http_status=200,now=NOW)
    assert len(result.player_rows)==66 and len(result.corner_rows)==3
    assert {r["match_id"] for r in result.player_rows}=={"apif:1","apif:2","apif:3"}
    assert all(r["shots"]==0 and r["shots_on"] is None for r in result.player_rows)
    assert all(r["home_corners"]==0 and r["away_corners"]==1 for r in result.corner_rows)
    assert all("events" not in r and "lineups" not in r for r in result.player_rows+result.corner_rows)


@pytest.mark.parametrize("change",[
    lambda b:b["parameters"].update(ids="2-1"),
    lambda b:b.update(get="fixtures/players"),
    lambda b:b["parameters"].update(team="19"),
    lambda b:b["paging"].update(total=2),
    lambda b:b.update(results=1),
    lambda b:b.update(errors={"requests":"example"}),
    lambda b:b["response"].pop(),
    lambda b:b["response"].append(deepcopy(b["response"][0])),
    lambda b:b["response"][1]["fixture"].update(id=999),
    lambda b:b["response"][1]["fixture"].update(id=True),
    lambda b:b["response"][1]["fixture"]["status"].update(short="LIVE"),
    lambda b:b["response"][1]["fixture"].update(date="2026-01-01T00:00:00Z"),
    lambda b:b["response"][1]["league"].update(id=4),
    lambda b:b["response"][1]["league"].update(season=2025),
    lambda b:b["response"][1]["teams"]["home"].update(id=999),
    lambda b:b["response"][1]["teams"]["away"].update(id=999),
    lambda b:b["response"][1]["goals"].update(home=2),
])
def test_invalid_batch_cannot_emit_partial_measurements(tmp_path,change):
    plan,fxs,_=case(tmp_path,2)
    body=envelope(plan,[detailed(f) for f in fxs]);change(body)
    with pytest.raises(ValueError):
        parse_batch(body,plan,http_status=200,now=NOW)


def test_child_unknown_independent_measurement_families(tmp_path):
    plan,fxs,_=case(tmp_path,3)
    f=[detailed(x) for x in fxs]
    f[0]["players"]=[]  # not standalone authoritative empty
    f[1].pop("statistics")  # unknown; valid players still measured
    f[2]["statistics"].append(deepcopy(f[2]["statistics"][0]))  # foreign third team
    f[2]["statistics"][-1]["team"]["id"]=999999
    for block in f[2]["players"]:
        for player in block["players"]:
            player["statistics"][0]["shots"]={"total":None}
    result=parse_batch(envelope(plan,f),plan,http_status=200,now=NOW)
    assert {r["match_id"] for r in result.player_rows}=={"apif:2"}
    assert {r["fixture_id"] for r in result.corner_rows}=={1}
    assert (1,P,"unknown_or_invalid_child") in result.outcomes
    assert (2,C,"unknown_or_invalid_child") in result.outcomes
    assert (3,P,"unknown_or_invalid_child") in result.outcomes
    assert (3,C,"unknown_or_invalid_child") in result.outcomes


def test_plan_caps_and_verified_absence(tmp_path):
    plan,fxs,_=case(tmp_path,7)
    assert len(plan.fixtures)==5 and plan.params=={"ids":"1-2-3-4-5"}
    assert case(tmp_path,1)[0] is None
    assert case(tmp_path,3,absent=[])[0] is None
    assert case(tmp_path,3,storage_ok=False)[0] is None
    assert case(tmp_path,3,attempts=0)[0] is None
    both=[(e,fixture_identity(fxs[0])) for e in (P,C)]
    skipped,_,_=case(tmp_path,3,existing=both)
    assert skipped.params=={"ids":"2-3"}
    corners_only,_,_=case(tmp_path,3,row_cap=0)
    assert all(f.endpoints==(C,) for f in corners_only.fixtures)


def test_actual_roster_over_row_cap_not_truncated(tmp_path):
    plan,fxs,_=case(tmp_path,2,row_cap=44)
    measured=[detailed(f) for f in fxs]
    # One extra positive-minutes substitute creates 23 valid rows; the
    # remainder cannot hold the next full 22-row fixture.
    p=deepcopy(measured[0]["players"][0]["players"][0]);p["player"].update(id=999999,name="Sub")
    measured[0]["players"][0]["players"].append(p)
    result=parse_batch(envelope(plan,measured),plan,http_status=200,now=NOW)
    assert len(result.player_rows)==23
    assert (2,P,"row_cap") in result.outcomes
    assert len(result.corner_rows)==2


def test_prior_authenticated_empty_defers_only_that_family(tmp_path):
    fxs=[fixture(i) for i in range(1,4)]
    by={fixture_identity(f):f for f in fxs}
    ds=[Detail(e,i,3) for i in by for e in (P,C)]
    cache=EmptyHistoryCache(str(tmp_path/"unused"),"synthetic")
    cache.remember(P,fxs[0])  # independently observed prior standalone proof, not batch evidence
    plan=plan_batch(ds,by,absent={(d.endpoint,d.identity) for d in ds},existing=set(),
                    empty_cache=cache,now=NOW,storage_ok=True,attempt_budget=1,row_cap_remaining=200)
    assert plan.fixtures[0].endpoints==(C,)
    before=dict(cache.entries)
    rows=[detailed(f) for f in fxs]
    rows[1]["players"]=[]  # bundled missing child must never add a negative cache key
    result=parse_batch(envelope(plan,rows),plan,http_status=200,now=NOW)
    assert cache.entries==before and (2,P,"unknown_or_invalid_child") in result.outcomes
    assert {r["match_id"] for r in result.player_rows}=={"apif:3"}


def test_http_denial_cannot_emit_rows(tmp_path):
    plan,fxs,_=case(tmp_path,2)
    with pytest.raises(ValueError):
        parse_batch(envelope(plan,[detailed(f) for f in fxs]),plan,http_status=429,now=NOW)


def test_sorted_request_ids_preserve_ranked_fixture_limit(tmp_path):
    fxs=[fixture(i) for i in (9,3,7,2,8,1)]
    by={fixture_identity(f):f for f in fxs}
    ds=[Detail(C,ident,1) for ident in by]
    plan=plan_batch(ds,by,absent={(d.endpoint,d.identity) for d in ds},existing=set(),
                    empty_cache=EmptyHistoryCache(str(tmp_path/"unused"),"synthetic"),
                    now=NOW,storage_ok=True,attempt_budget=1,row_cap_remaining=0)
    assert [f.identity[0] for f in plan.fixtures]==[9,3,7,2,8]
    assert plan.params=={"ids":"2-3-7-8-9"}


@pytest.mark.parametrize("kind",["player_extra_team","duplicate_corner"])
def test_child_wrong_team_and_duplicate_corner_do_not_veto_other_family(tmp_path,kind):
    plan,fxs,_=case(tmp_path,2)
    rows=[detailed(f) for f in fxs]
    if kind=="player_extra_team":
        foreign=deepcopy(rows[0]["players"][0]);foreign["team"]["id"]=999999
        rows[0]["players"].append(foreign)
    else:
        stats=rows[0]["statistics"][0]["statistics"]
        stats.append(deepcopy(stats[0]))
    result=parse_batch(envelope(plan,rows),plan,http_status=200,now=NOW)
    if kind=="player_extra_team":
        assert {r["match_id"] for r in result.player_rows}=={"apif:2"}
        assert len(result.corner_rows)==2
    else:
        assert len(result.player_rows)==44
        assert {r["fixture_id"] for r in result.corner_rows}=={2}
