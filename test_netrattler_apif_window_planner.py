from copy import deepcopy
from datetime import datetime, timedelta, timezone
import pytest

from netrattler_apif_history import EmptyHistoryCache
from netrattler_apif_window_planner import (
    parse_coverage, parse_window, plan_details, fixture_identity, ENDPOINTS
)

NOW="2026-12-26T12:00:00Z"
LEAGUE=39
SEASON=2026
P,C=ENDPOINTS


def env(endpoint, params, rows):
    return dict(get=endpoint, parameters={k:str(v) for k,v in params.items()},
                errors=[], results=len(rows), paging={"current":1,"total":1}, response=rows)


def coverage(p=True,c=True):
    return env("leagues",{"season":SEASON},[{"league":{"id":LEAGUE},
       "seasons":[{"year":SEASON,"coverage":{"fixtures":{"statistics_players":p,"statistics_fixtures":c}}}]}])


def fx(fid, day, home=10, away=20, status="FT", season=SEASON):
    return {"fixture":{"id":fid,"date":day+"T18:00:00Z","status":{"short":status}},
            "league":{"id":LEAGUE,"season":season,"name":"League"},
            "teams":{"home":{"id":home,"name":"Home"},"away":{"id":away,"name":"Away"}}}


def cov(body=None, observed=NOW):
    return parse_coverage(coverage() if body is None else body,season=SEASON,http_status=200,
                          observed_at=observed,now=NOW)


def window(rows):
    params={"league":LEAGUE,"season":SEASON,"from":"2026-12-19","to":"2026-12-25","status":"FT"}
    return parse_window(env("fixtures",params,rows),league=LEAGUE,season=SEASON,
                        start=params["from"],end=params["to"],http_status=200,now=NOW)


@pytest.mark.parametrize("edit",[
    lambda e:e.update(errors={"rateLimit":"bad"}),
    lambda e:e["paging"].update(total=2),
    lambda e:e.update(results=2),
    lambda e:e["parameters"].update(season="2025"),
    lambda e:e["response"].append(deepcopy(e["response"][0])),
    lambda e:e["response"][0]["seasons"][0]["coverage"]["fixtures"].update(statistics_players="true"),
])
def test_coverage_fail_closed(edit):
    body=coverage();edit(body)
    with pytest.raises(ValueError):cov(body)


def test_coverage_stale_or_http_error():
    with pytest.raises(ValueError):cov(observed="2026-12-24T12:00:00Z")
    with pytest.raises(ValueError):parse_coverage(coverage(),season=SEASON,http_status=403,
                                                  observed_at=NOW,now=NOW)


def test_window_exact_identity_and_duplicate_rejection():
    row=fx(1,"2026-12-21")
    assert len(window([row]).fixtures)==1
    for rows in ([row,row],[fx(1,"2026-12-21",season=2025)],
                 [fx(1,"2026-12-18")],[fx(1,"2026-12-21",home=20,away=20)]):
        with pytest.raises(ValueError):window(rows)


def setup_plan(tmp_path, rows=None, flags=None, budget=40, existing=(), cache=None):
    rows=rows or [fx(1,"2026-12-21"),fx(2,"2026-12-22",30,40)]
    upcoming=[fx(101,"2026-12-26",10,20,"NS"),fx(102,"2026-12-27",30,40,"NS")]
    gaps={(LEAGUE,SEASON,t,e):12 for t in (10,20,30,40) for e in ENDPOINTS}
    yields={(LEAGUE,SEASON,e):42 for e in ENDPOINTS}
    cache=cache or EmptyHistoryCache(str(tmp_path/"empty"),"offline-synthetic")
    return plan_details([window(rows)],flags if flags is not None else cov(),upcoming,gaps,
                        set(existing),cache,now=NOW,reserve_remaining=budget,observed_yield=yields)


def test_plan_near_kickoff_existing_flags_and_budget(tmp_path):
    row=fx(1,"2026-12-21")
    result=setup_plan(tmp_path,flags=cov(coverage(p=True,c=False)),budget=1)
    assert [(d.endpoint,d.identity[0]) for d in result]==[(P,1)]
    assert not setup_plan(tmp_path,flags={})
    assert not setup_plan(tmp_path,budget=0)
    both=setup_plan(tmp_path,existing={(P,fixture_identity(row))})
    assert (P,1) not in {(d.endpoint,d.identity[0]) for d in both}
    assert (C,1) in {(d.endpoint,d.identity[0]) for d in both}


def test_authenticated_empty_cache_only_and_ttl(tmp_path):
    path=str(tmp_path/"signed")
    epoch=datetime.fromisoformat(NOW.replace("Z","+00:00")).timestamp()
    row=fx(1,"2026-12-21")
    cache=EmptyHistoryCache(path,"offline-synthetic",clock=lambda:epoch)
    cache.remember(P,row);cache.persist()
    restored=EmptyHistoryCache(path,"offline-synthetic",clock=lambda:epoch+1)
    assert (P,1) not in {(d.endpoint,d.identity[0]) for d in setup_plan(tmp_path,cache=restored)}
    expired=EmptyHistoryCache(path,"offline-synthetic",clock=lambda:epoch+21601)
    assert (P,1) in {(d.endpoint,d.identity[0]) for d in setup_plan(tmp_path,cache=expired)}
    wrong_key=EmptyHistoryCache(path,"wrong-synthetic",clock=lambda:epoch+1)
    assert (P,1) in {(d.endpoint,d.identity[0]) for d in setup_plan(tmp_path,cache=wrong_key)}


def test_plan_cap_and_dedup(tmp_path):
    rows=[fx(i,"2026-12-21") for i in range(1,30)]
    planned=setup_plan(tmp_path,rows=rows,budget=5000)
    assert len(planned)==40
    assert sum(d.endpoint==P for d in planned)==20
    assert sum(d.endpoint==C for d in planned)==20
    assert len({(d.endpoint,d.identity) for d in planned})==40
    assert planned==setup_plan(tmp_path,rows=list(reversed(rows)),budget=5000)
