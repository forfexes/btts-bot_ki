"""Read-only source-local history windows, never canonical/model/settlement inputs."""
from collections import defaultdict
from datetime import date, datetime, timezone, timedelta
import math
import re
from netrattler_game_log_sync import _native_provider_identity

METRICS=("shots","shots_on","fouls_committed","fouls_drawn","tackles","goals",
         "assists","yellow","red","saves")
SOURCES={"apif":"apifootball","espn":"espn"}
MAX_SOURCE_ROWS=1_000_000
MAX_RESULT_ROWS=500_000
def _day(v):
    if type(v) is not str: return None
    try:
        d=date.fromisoformat(v)
        return d if d.isoformat()==v else None
    except ValueError: return None
def _text(v):
    return type(v) is str and 0<len(v)<=256 and v==v.strip()
def _count(v):
    return type(v) in (int,float) and 0<=v<=1000 and math.isfinite(v) and int(v)==v
def _pid(v):
    if type(v) is int:
        if not 0<v<10**19: return None
        v=str(v)
    return v if type(v) is str and re.fullmatch(r"[1-9][0-9]{0,18}",v) else None
def _provider_fixture(v):
    if type(v) is not str: return None
    for p,prefix in (("apif","apif:"),("espn","espn-")):
        if v.startswith(prefix) and _pid(v[len(prefix):]): return p,v
    return None
def _ctx(r):
    t,o,l=(r.get(k) for k in ("team","opponent","league"))
    if not (all(_text(v) for v in (t,o,l)) and t.casefold()!=o.casefold() and type(r.get("is_home")) is bool): return None
    return (r["match_date"],l,t if r["is_home"] else o,o if r["is_home"] else t)
def _good_row(r):
    m=r.get("minutes");s,t=r.get("shots"),r.get("shots_on")
    return (_text(r.get("player_name")) and _count(m) and 1<=m<=180 and
            not (_count(s) and _count(t) and t>s))
def _result_status(r,p):
    return (r.get("status")==("FT" if p=="apif" else "finished") and
            _count(r.get("home_score")) and _count(r.get("away_score")))
def build_source_local_profiles(rows, results, *, as_of, days=540,
                                complete_snapshot=False, complete_results=False):
    """Return isolated observed-game windows. Complete snapshot over supplied scope required.
    Date-only cutoff excludes target day. Final support is separate and requires complete
    supplied retained result rows. No native team ID is available in the source table.
    """
    if (complete_snapshot is not True or type(as_of) is not date or
            as_of>datetime.now(timezone.utc).date() or type(days) is not int or not 15<=days<=540 or
            type(rows) not in (list,tuple) or type(results) not in (list,tuple)
            or len(rows)>MAX_SOURCE_ROWS or len(results)>MAX_RESULT_ROWS):
        raise ValueError("complete bounded source snapshot required")
    try: start=as_of-timedelta(days=days)
    except OverflowError: raise ValueError("invalid bounded cutoff") from None
    obs=defaultdict(list); contexts=defaultdict(set); sides=defaultdict(set)
    bad_fixture=set(); bad_player=set()
    for r in rows:
        if type(r) is not dict or _day(r.get("match_date")) is None:
            raise ValueError("invalid source observation date")
        if not start<=_day(r["match_date"])<as_of: continue
        p=r.get("source");fixture=_provider_fixture(r.get("match_id"));pid=_pid(r.get("player_id"))
        if type(p) is not str or p not in SOURCES:
            if fixture:
                bad_fixture.add(fixture)
                if pid: bad_player.add((fixture[0],pid))
            continue
        native=_native_provider_identity(r) if pid and fixture else None
        if not native or native[0]!=p or fixture!=(p,native[1]):
            if pid: bad_player.add((p,pid))
            if fixture: bad_fixture.add(fixture)
            continue
        _,f,pid=native;fk=(p,f);pk=(p,pid)
        c=_ctx(r)
        if c is None:bad_fixture.add(fk)
        else: contexts[fk].add(c);sides[fk].add(r["is_home"])
        if not _good_row(r):bad_player.add(pk)
        obs[(p,f,pid)].append(r)
    bad_fixture.update(k for k,v in contexts.items() if len(v)!=1 or sides[k]!={True,False})
    groups=defaultdict(list)
    for (p,f,pid),repeated in obs.items():
        pk=(p,pid)
        if (p,f) in bad_fixture or any(r!=repeated[0] for r in repeated[1:]):
            bad_player.add(pk)
        groups[pk].append(repeated[0])
    receipt=defaultdict(list)
    if complete_results is True:
        for r in results:
            if type(r) is not dict:raise ValueError("invalid retained result row")
            source=r.get("source");rid=_pid(r.get("event_id"))
            if rid and type(source) is str and source in SOURCES.values():
                receipt[(source,rid)].append(r)
    profiles=[]
    for (p,pid),games in sorted(groups.items()):
        if ((p,pid) in bad_player or len(games)<15 or
            len({r["match_date"] for r in games})!=len(games) or
            len({r["player_name"] for r in games})!=1):continue
        latest=sorted(games,key=lambda r:r["match_date"],reverse=True)[:15]
        metric={}
        for k in METRICS:
            values=[r.get(k) if _count(r.get(k)) else None for r in latest]
            n=sum(v is not None for v in values)
            metric[k]={"measured_count":n,"complete_15":n==15,"values":values}
        history=[]
        for r in latest:
            f=r["match_id"];context=_ctx(r)
            terminal="unknown"
            if complete_results is True:
                matches=receipt.get((SOURCES[p],f[5:]),[])
                terminal="missing_or_ambiguous"
                if len(matches)==1:
                    a=matches[0]
                    native_date=_day(a.get("match_date"))==_day(r["match_date"])
                    if native_date and _result_status(a,p):
                        terminal="native_fixture_date_final"
                        if (a.get("league")==context[1] and a.get("home_team")==context[2]
                            and a.get("away_team")==context[3]):
                            terminal="exact_display_context_final"
                    else:terminal="conflicting_or_nonterminal"
            history.append({"native_fixture_id":f,"date":r["match_date"],
                            "observed_team":r["team"],"observed_opponent":r["opponent"],
                            "observed_is_home":r["is_home"],"minutes":r["minutes"],
                            "terminal_support":terminal})
        profiles.append({"source":p,"native_player_id":pid,"observations_15":history,
                         "metric_measurements":metric,
                         "native_date_final_count":sum(x["terminal_support"] in
                            ("native_fixture_date_final","exact_display_context_final") for x in history),
                         "exact_display_context_final_count":sum(x["terminal_support"]==
                            "exact_display_context_final" for x in history),
                         "native_team_ids_proven":False,"model_eligible":False,"settlement_eligible":False})
    return profiles


def summarize_source_local_profiles(rows, results, **scope):
    """Aggregate-only diagnostic: no fixture/player identifiers or display names."""
    profiles=build_source_local_profiles(rows,results,**scope)
    by_source={}
    for p in SOURCES:
        selected=[x for x in profiles if x["source"]==p]
        by_source[p]={
            "profiles":len(selected),
            "observations":sum(len(x["observations_15"]) for x in selected),
            "profiles_native_date_final_15":sum(x["native_date_final_count"]==15 for x in selected),
            "profiles_exact_display_context_final_15":sum(x["exact_display_context_final_count"]==15 for x in selected),
            "metrics":{k:{
                "profiles_measured_15":sum(x["metric_measurements"][k]["complete_15"] for x in selected),
                "measured_observations":sum(x["metric_measurements"][k]["measured_count"] for x in selected)
            } for k in METRICS},
        }
    return {"scope":"source_local_diagnostic_only","by_source":by_source,
            "native_team_ids_proven":False,"model_eligible":False,"settlement_eligible":False}
