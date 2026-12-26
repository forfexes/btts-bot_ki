"""Offline APIF historical eligibility, never an HTTP client or import dispatcher."""
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from netrattler_apif_history import EmptyHistoryCache, _fixture_identity_reason

ENDPOINTS = ("/fixtures/players", "/fixtures/statistics")
MAX_WINDOWS = 6
MAX_PER_ENDPOINT = 20
MAX_COVERAGE_AGE = timedelta(hours=24)


def _uid(value):
    if type(value) is not int or value <= 0:
        raise ValueError("invalid native id")
    return value


def _utc(value):
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.utcoffset() != timedelta(0):
        raise ValueError("UTC timestamp required")
    return stamp


def _envelope(body, endpoint, expected, http_status):
    if http_status != 200 or not isinstance(body, dict) or body.get("get") != endpoint:
        raise ValueError("invalid endpoint response")
    echo = body.get("parameters")
    if (not isinstance(echo, dict) or set(echo) != set(expected)
            or any(isinstance(echo[k], bool) or str(echo[k]) != str(v) for k, v in expected.items())):
        raise ValueError("parameter echo mismatch")
    if body.get("errors") not in ([], {}):
        raise ValueError("provider errors")
    paging = body.get("paging")
    if not isinstance(paging, dict) or any(type(paging.get(k)) is not int or paging[k] != 1 for k in ("current", "total")):
        raise ValueError("incomplete pages")
    rows = body.get("response")
    if not isinstance(rows, list) or type(body.get("results")) is not int or body["results"] != len(rows):
        raise ValueError("incomplete results")
    return rows


@dataclass(frozen=True)
class Coverage:
    league: int
    season: int
    observed: datetime
    players: bool
    corners: bool


def parse_coverage(body, *, season, http_status, observed_at, now):
    _uid(season)
    observed = _utc(observed_at)
    now = _utc(now)
    if not timedelta(0) <= now-observed <= MAX_COVERAGE_AGE:
        raise ValueError("stale coverage")
    result = {}
    rows = _envelope(body, "leagues", {"season": season}, http_status)
    if len(rows)>2000:
        raise ValueError("oversized league response")
    for row in rows:
        league = _uid(row["league"]["id"])
        matches = [x for x in row["seasons"] if type(x.get("year")) is int and x["year"] == season]
        if len(matches) != 1 or (league, season) in result:
            raise ValueError("ambiguous coverage season")
        fixtures = matches[0]["coverage"]["fixtures"]
        p, c = fixtures.get("statistics_players"), fixtures.get("statistics_fixtures")
        if type(p) is not bool or type(c) is not bool:
            raise ValueError("unknown coverage")
        result[(league, season)] = Coverage(league, season, observed, p, c)
    return result


def fixture_identity(fx, *, statuses=("FT",)):
    if _fixture_identity_reason(fx, statuses=statuses):
        raise ValueError("invalid fixture identity")
    f, l, t = fx["fixture"], fx["league"], fx["teams"]
    return (_uid(f["id"]), _uid(l["id"]), _uid(l["season"]),
            _utc(f["date"]), _uid(t["home"]["id"]), _uid(t["away"]["id"]))


@dataclass(frozen=True)
class Window:
    league: int
    season: int
    start: date
    end: date
    fixtures: tuple


def parse_window(body, *, league, season, start, end, http_status, now):
    _uid(league); _uid(season)
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    if not 0 <= (last-first).days <= 6 or last >= _utc(now).date():
        raise ValueError("invalid historical window")
    rows = _envelope(body, "fixtures", {"league": league, "season": season, "from": start,
                   "to": end, "status": "FT"}, http_status)
    if len(rows)>800:
        raise ValueError("oversized fixture window")
    seen = set()
    verified = []
    for fx in rows:
        ident = fixture_identity(fx)
        fid, lid, yr, kickoff, _, _ = ident
        if fid in seen or (lid, yr) != (league, season) or not first <= kickoff.date() <= last:
            raise ValueError("duplicate or wrong window fixture")
        seen.add(fid); verified.append(fx)
    return Window(league, season, first, last, tuple(verified))


@dataclass(frozen=True)
class Detail:
    endpoint: str
    identity: tuple
    gap: int


def plan_details(windows, coverage, upcoming, measured_gaps, existing, empty_cache,
                 *, now, reserve_remaining, observed_yield):
    """Return a bounded offline nomination list only. existing contains exact
    (endpoint, fixture_identity) measured markers; gaps and yield independently
    measured, keyed by (league,season,team,endpoint)/(league,season,endpoint).
    Never treats an empty cache or coverage flag as evidence of measurements.
    """
    now = _utc(now)
    if type(reserve_remaining) is not int or reserve_remaining < 0:
        raise ValueError("invalid remaining budget")
    if len(windows) > MAX_WINDOWS:
        raise ValueError("too many windows")
    if not isinstance(empty_cache, EmptyHistoryCache):
        raise ValueError("authenticated empty cache required")
    future = {}
    upcoming_seen = {}
    for fx in upcoming:
        ident = fixture_identity(fx, statuses=("NS",))
        fid, league, season, kick, home, away = ident
        if fid in upcoming_seen and upcoming_seen[fid] != fx:
            raise ValueError("conflicting upcoming fixture")
        upcoming_seen[fid] = fx
        if not now < kick <= now+timedelta(days=3):
            continue
        for team in (home, away):
            key = league,season,team
            future[key] = min(kick, future.get(key, kick))
    candidates = {}
    conflicted = set()
    for window in windows:
        for fx in window.fixtures:
            ident = fixture_identity(fx)
            fid, league, season, kick, home, away = ident
            if (league,season)!=(window.league,window.season) or not window.start<=kick.date()<=window.end or kick>=now:
                raise ValueError("window identity conflict")
            if fid in candidates and (candidates[fid][0] != ident or candidates[fid][1] != fx):
                conflicted.add(fid)
            candidates[fid]=(ident,fx)
    ranked = []
    for fid,(ident,fx) in candidates.items():
        if fid in conflicted:
            continue
        _,league,season,kick,home,away=ident
        flags=coverage.get((league,season))
        if not isinstance(flags,Coverage) or (flags.league,flags.season)!=(league,season) or not timedelta(0)<=now-flags.observed<=MAX_COVERAGE_AGE:
            continue
        for endpoint, allowed in zip(ENDPOINTS,(flags.players,flags.corners)):
            if allowed is not True or (endpoint,ident) in existing or empty_cache.hit(endpoint,fx):
                continue
            yield_count=observed_yield.get((league,season,endpoint),0)
            if type(yield_count) is not int or yield_count<=0:
                continue
            affected=[]
            for team in (home,away):
                next_game=future.get((league,season,team))
                gap=measured_gaps.get((league,season,team,endpoint),0)
                if next_game and type(gap) is int and gap>0:
                    affected.append((next_game,gap))
            if not affected:
                continue
            earliest=min(x[0] for x in affected)
            gap=sum(x[1] for x in affected)
            ranked.append((earliest,-gap,-yield_count,-kick.timestamp(),fid,endpoint,Detail(endpoint,ident,gap)))
    out=[]; counts={endpoint:0 for endpoint in ENDPOINTS}
    for *_,detail in sorted(ranked, key=lambda x:x[:-1]):
        if len(out)>=min(reserve_remaining,2*MAX_PER_ENDPOINT):
            break
        if counts[detail.endpoint]>=MAX_PER_ENDPOINT:
            continue
        counts[detail.endpoint]+=1
        out.append(detail)
    return tuple(out)
