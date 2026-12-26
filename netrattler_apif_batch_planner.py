"""Offline-only APIF multi-fixture batch planning and measured normalization.

Provider docs: /fixtures?ids=id-id can embed statistics and players, up to 20
fixture IDs (plan-dependent). First conservative pilot plans 2–5 IDs only.
No transport, database writes, cache writes, or production activation.
"""
from dataclasses import dataclass

from netrattler_apif_history import (
    EmptyHistoryCache, PLAYER_STATS, verified_fixture_player_rows, corner_row,
)
from netrattler_apif_window_planner import Detail, ENDPOINTS, fixture_identity, _envelope, _utc

PROVIDER_MAX_IDS = 20
PILOT_MAX_IDS = 5
MIN_PLAYER_ROWS = 22
PLAYER_ENDPOINT, CORNER_ENDPOINT = ENDPOINTS


@dataclass(frozen=True)
class PlannedFixture:
    identity: tuple
    home_name: str
    away_name: str
    league_name: str
    goals: tuple
    endpoints: tuple


@dataclass(frozen=True)
class BatchPlan:
    fixtures: tuple
    row_cap_remaining: int

    @property
    def params(self):
        return {"ids":"-".join(str(fid) for fid in sorted(f.identity[0] for f in self.fixtures))}


@dataclass(frozen=True)
class BatchResult:
    player_rows: tuple
    corner_rows: tuple
    outcomes: tuple


def _goals(fx):
    goals = fx.get("goals")
    if not isinstance(goals,dict):
        raise ValueError("missing final goals")
    scores=(goals.get("home"),goals.get("away"))
    if any(type(x) is not int or x<0 for x in scores):
        raise ValueError("invalid final goals")
    return scores


def plan_batch(details, fixtures_by_identity, *, absent, existing, empty_cache,
               now, storage_ok, attempt_budget, row_cap_remaining):
    """Use only previously ranked exact Detail nominations with verified
    absence of each requested marker. Existing/unknown markers never fetch.
    """
    now=_utc(now)
    if type(attempt_budget) is not int or attempt_budget<0:
        raise ValueError("invalid attempt budget")
    if type(row_cap_remaining) is not int or row_cap_remaining<0:
        raise ValueError("invalid row budget")
    if storage_ok is not True or attempt_budget<1:
        return None
    if not isinstance(empty_cache,EmptyHistoryCache):
        raise ValueError("authenticated empty cache required")
    planned={}
    by_id={}
    reserved_player_rows=0
    for detail in details:
        if not isinstance(detail,Detail) or detail.endpoint not in ENDPOINTS:
            raise ValueError("invalid detail nomination")
        ident=detail.identity
        fx=fixtures_by_identity.get(ident)
        if fx is None or fixture_identity(fx)!=ident or ident[3]>=now:
            raise ValueError("invalid planned fixture identity")
        fid=ident[0]
        if fid in by_id and by_id[fid]!=ident:
            raise ValueError("conflicting planned native fixture")
        by_id[fid]=ident
        key=(detail.endpoint,ident)
        if key in existing or key not in absent or empty_cache.hit(detail.endpoint,fx):
            continue
        if type(detail.gap) is not int or detail.gap<=0:
            continue
        if ident not in planned and len(planned)>=PILOT_MAX_IDS:
            continue
        if detail.endpoint in planned.get(ident,()):
            continue
        if detail.endpoint==PLAYER_ENDPOINT:
            if reserved_player_rows+MIN_PLAYER_ROWS>row_cap_remaining:
                continue
            reserved_player_rows+=MIN_PLAYER_ROWS
        planned.setdefault(ident,[]).append(detail.endpoint)
    if len(planned)<2:
        return None
    out=[]
    for ident,endpoints in planned.items():
        fx=fixtures_by_identity[ident]
        out.append(PlannedFixture(ident,fx["teams"]["home"]["name"],fx["teams"]["away"]["name"],
                                  fx["league"]["name"],_goals(fx),tuple(endpoints)))
    return BatchPlan(tuple(out),row_cap_remaining)


def _paired(payload, ident):
    # A missing/empty child in a bundled fixture is UNKNOWN, not a standalone
    # explicit empty response. No negative-cache evidence is emitted here.
    if not isinstance(payload,list) or len(payload)!=2:
        return False
    try:
        ids=[item["team"]["id"] for item in payload]
        return all(type(x) is int for x in ids) and set(ids)=={ident[4],ident[5]}
    except (TypeError,KeyError):
        return False


def parse_batch(body, plan, *, http_status, now):
    """Validate the entire requested fixture set before normalizing any rows.
    Measurement families are independent and unknown stays unknown.
    """
    now=_utc(now)
    if (not isinstance(plan,BatchPlan) or not 2<=len(plan.fixtures)<=PILOT_MAX_IDS
            or type(plan.row_cap_remaining) is not int or plan.row_cap_remaining<0):
        raise ValueError("invalid batch plan")
    expected={}
    for item in plan.fixtures:
        ident=item.identity
        if (ident[0] in expected or ident[3]>=now or not item.endpoints
                or len(set(item.endpoints))!=len(item.endpoints)
                or not set(item.endpoints)<=set(ENDPOINTS)):
            raise ValueError("invalid planned fixture")
        expected[ident[0]]=item
    rows=_envelope(body,"fixtures",plan.params,http_status)
    returned={}
    for fx in rows:
        ident=fixture_identity(fx)
        item=expected.get(ident[0])
        if item is None or ident[0] in returned or ident!=item.identity or _goals(fx)!=item.goals:
            raise ValueError("unexpected, conflicting or duplicate fixture")
        returned[ident[0]]=fx
    if set(returned)!=set(expected):
        raise ValueError("incomplete requested fixture set")
    players,corners,outcomes=[],[],[]
    for item in plan.fixtures:
        fid=item.identity[0]
        fx=returned[fid]
        # Pass only the verified fixture identity and goals plus prior native
        # labels. Never retain or normalize events, lineups, or raw payloads.
        ident=item.identity
        exact={"fixture":{"id":fid,"date":ident[3].isoformat(),"status":{"short":"FT"}},
               "league":{"id":ident[1],"season":ident[2],"name":item.league_name},
               "teams":{"home":{"id":ident[4],"name":item.home_name},
                        "away":{"id":ident[5],"name":item.away_name}},
               "goals":{"home":item.goals[0],"away":item.goals[1]}}
        for endpoint in item.endpoints:
            payload=fx.get("players" if endpoint==PLAYER_ENDPOINT else "statistics")
            if not _paired(payload,ident):
                outcomes.append((fid,endpoint,"unknown_or_invalid_child"))
                continue
            if endpoint==PLAYER_ENDPOINT:
                measured=verified_fixture_player_rows(payload,exact)
                bilateral=all(any(r.get("is_home") is side and any(
                    r.get(stat) is not None for stat in PLAYER_STATS) for r in measured)
                    for side in (True,False))
                if not measured or not bilateral:
                    outcomes.append((fid,endpoint,"unknown_or_invalid_child"))
                elif len(players)+len(measured)>plan.row_cap_remaining:
                    outcomes.append((fid,endpoint,"row_cap"))
                else:
                    players.extend(measured)
                    outcomes.append((fid,endpoint,"measured"))
            else:
                measured=corner_row(payload,exact)
                if measured:
                    corners.append(measured)
                    outcomes.append((fid,endpoint,"measured"))
                else:
                    outcomes.append((fid,endpoint,"unknown_or_invalid_child"))
    return BatchResult(tuple(players),tuple(corners),tuple(outcomes))
