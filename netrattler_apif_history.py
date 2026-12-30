"""Bounded API-Football history for upcoming teams. No Telegram, raw dumps or invented zeros."""
import os
import json
import hashlib
import hmac
import math
import tempfile
import time
import re
from datetime import datetime, timezone, timedelta
import requests
from netrattler_apif_response import PlanLimitError, checked_response, number
from netrattler_apifootball_players import PRIORITY as _BASE_PRIORITY

# Ultra plan (75k requests/day): history for every league the bot can tip, small ones included
# (Egypt 233, Indonesia 274, Thailand 296, India 323, Saudi 307, Greece 197, Ukraine 235, Poland 106,
# Denmark 119, Sweden 113, Norway 103, Scotland 179, Brazil 71, Argentina 128, Mexico 262, Japan 98,
# Australia 188, Korea 292, MLS 253, Honduras 234, Czech 345, Romania 283, Croatia 210, Serbia 286).
PRIORITY = list(_BASE_PRIORITY) + [lid for lid in (
    233, 274, 296, 323, 307, 197, 235, 106, 119, 113, 103, 179, 71, 128, 262, 98, 188, 292, 253, 234, 345, 283, 210, 286)
    if lid not in _BASE_PRIORITY]

BASE = 'https://v3.football.api-sports.io'


def completed(fx, today):
    if not isinstance(fx, dict) or not isinstance(fx.get('fixture'), dict):
        return False
    f = fx['fixture']
    if not isinstance(f.get('status'), dict) or f['status'].get('short') != 'FT':
        return False
    try:
        return datetime.fromisoformat(f['date'].replace('Z', '+00:00')).date().isoformat() < today
    except (KeyError, AttributeError, ValueError, TypeError):
        return False


def player_rows(payload, fx):
    out = []
    teams = fx['teams']
    for team in payload:
        tid = (team.get('team') or {}).get('id')
        if tid not in (teams['home']['id'], teams['away']['id']):
            continue
        own = teams['home'] if tid == teams['home']['id'] else teams['away']
        opp = teams['away'] if tid == teams['home']['id'] else teams['home']
        for p in team.get('players') or []:
            stats = p.get('statistics') or []
            if len(stats) != 1:
                continue
            s = stats[0]; g = s.get('games') or {}; person = p.get('player') or {}
            if not person.get('id') or not person.get('name') or not number(g.get('minutes')):
                continue
            row = dict(match_id='apif:' + str(fx['fixture']['id']), player_id=person['id'],
                       player_name=person['name'], team=own['name'], opponent=opp['name'],
                       league=fx['league']['name'], match_date=fx['fixture']['date'][:10],
                       minutes=number(g.get('minutes')), position=g.get('position'), source='apif',
                       is_home=(tid == teams['home']['id']))
            for col, group, field in [('shots','shots','total'),('shots_on','shots','on'),
                ('fouls_committed','fouls','committed'),('fouls_drawn','fouls','drawn'),
                ('tackles','tackles','total'),('interceptions','tackles','interceptions'),
                ('yellow','cards','yellow'),('red','cards','red'),('goals','goals','total'),
                ('assists','goals','assists'),('saves','goals','saves')]:
                row[col] = number((s.get(group) or {}).get(field))
            out.append(row)
    return out


PLAYER_STATS = ("shots","shots_on","fouls_committed","fouls_drawn","tackles","interceptions",
                "yellow","red","goals","assists","saves")
_PLAYER_FIELDS = {
    "shots": ("total","on"), "fouls": ("committed","drawn"),
    "tackles": ("total","interceptions"), "cards": ("yellow","red"),
    "goals": ("total","assists","saves"),
}


def _fixture_identity_reason(fx, cutoff=None, statuses=("FT",), target_day=None):
    """Match identity, requested status and explicit source date are required."""
    if not isinstance(fx,dict):
        return "fixture_identity"
    f, league, teams = (fx.get(k) for k in ("fixture","league","teams"))
    if not all(isinstance(x,dict) for x in (f,league,teams)):
        return "fixture_identity"
    h,a=teams.get("home"),teams.get("away")
    if not all(isinstance(x,dict) for x in (h,a)):
        return "fixture_identity"
    if not all(_proof_positive_id(x) for x in (f.get("id"),league.get("id"),h.get("id"),a.get("id"))) or h["id"]==a["id"]:
        return "fixture_identity"
    if not all(isinstance(x.get("name"),str) and x["name"].strip() for x in (h,a,league)):
        return "fixture_identity"
    if not isinstance(f.get("status"),dict) or f["status"].get("short") not in statuses:
        return "fixture_not_completed"
    try:
        kickoff=datetime.fromisoformat(f["date"].replace("Z","+00:00"))
        if kickoff.tzinfo is None:
            return "fixture_date"
        utc_day=kickoff.astimezone(timezone.utc).date().isoformat()
        if (cutoff is not None and (kickoff.date().isoformat()>=cutoff or utc_day>=cutoff)) or (
                target_day is not None and utc_day!=target_day):
            return "fixture_date"
    except (TypeError,ValueError,AttributeError,KeyError):
        return "fixture_date"
    return None


def verified_fixture_player_rows(payload, fx, rejection=None, invalid_measurements=None):
    """Do not mark a partial squad response as an already imported fixture.

    The optional rejection sink contains a bounded categorical reason, never
    raw payload data. NULL statistics and explicit observed zero stay distinct.
    """
    def reject(reason):
        if rejection is not None:
            rejection.append(reason)
        return []

    reason = _fixture_identity_reason(fx)
    if reason:
        return reject(reason)
    if not isinstance(payload,list):
        return reject("malformed_squad")
    if not payload:
        return reject("empty_squad")
    if len(payload)==1:
        return reject("one_side")
    if len(payload)!=2:
        return reject("unexpected_team_count")
    expected={fx["teams"][side]["id"] for side in ("home","away")}
    provider_ids=[]
    invalid={}
    for team in payload:
        if not isinstance(team,dict) or not isinstance(team.get("team"),dict):
            return reject("malformed_squad")
        tid=team["team"].get("id")
        if not _proof_positive_id(tid):
            return reject("team_id_conflict")
        provider_ids.append(tid)
    if set(provider_ids)!=expected:
        return reject("team_id_conflict")
    for team in payload:
        players=team.get("players")
        if not isinstance(players,list):
            return reject("malformed_players")
        if not players:
            return reject("empty_side")
        for p in players:
            if not isinstance(p,dict) or not isinstance(p.get("player"),dict):
                return reject("malformed_players")
            stats=p.get("statistics")
            if not isinstance(stats,list) or len(stats)!=1 or not isinstance(stats[0],dict):
                return reject("malformed_statistics")
            s=stats[0]
            games=s.get("games")
            if not isinstance(games,dict):
                return reject("bad_participation")
            minutes=number(games.get("minutes"))
            if games.get("minutes") is not None and minutes is None:
                return reject("bad_participation")
            if games.get("position") is not None and not isinstance(games["position"],str):
                return reject("malformed_statistics")
            if minutes:
                person=p["player"]
                if not _proof_positive_id(person.get("id")) or not isinstance(person.get("name"),str) or not person["name"].strip():
                    return reject("player_id_conflict")
            for group,fields in _PLAYER_FIELDS.items():
                data=s.get(group)
                if data is None:
                    continue
                if not isinstance(data,dict):
                    return reject("malformed_statistics")
                for field in fields:
                    value=data.get(field)
                    if value is not None and number(value) is None:
                        if not minutes:
                            return reject("malformed_statistics")
                        field_key=group+"."+field
                        invalid[field_key]=invalid.get(field_key,0)+1
                    if not minutes and number(value):
                        return reject("bad_participation")
    rows=player_rows(payload,fx)
    ids=[r["player_id"] for r in rows]
    if any(not _proof_positive_id(i) for i in ids) or len(ids)!=len(set(ids)):
        return reject("player_id_conflict")
    if any(sum(r["is_home"] == side for r in rows)<11 for side in (True,False)):
        return reject("insufficient_participation")
    if invalid_measurements is not None:
        invalid_measurements.update(invalid)
    return rows

APIF_PROOF_FIELDS = ("apif_team_id", "apif_opponent_team_id", "apif_league_id", "apif_kickoff_utc")
APIF_PROOF_VALUES = ("match_id", "player_id", "source", "is_home", "minutes", "match_date", "fetched_at") + APIF_PROOF_FIELDS + PLAYER_STATS


def _proof_positive_id(value):
    return type(value) is int and value > 0


def compact_observation_sha(row):
    """Checksum binds retained normalized evidence, not a provider signature."""
    values = {key: row.get(key) for key in APIF_PROOF_VALUES}
    if values["source"] != "apif" or not re.fullmatch(r"apif:[1-9][0-9]*", str(values["match_id"] or "")):
        return None
    if not all(_proof_positive_id(values[key]) for key in ("player_id", "minutes", "apif_team_id", "apif_opponent_team_id", "apif_league_id")):
        return None
    if values["apif_team_id"] == values["apif_opponent_team_id"] or type(values["is_home"]) is not bool:
        return None
    try:
        # Existing UTC date column is part of the bound observed selection.
        if datetime.fromisoformat(values["match_date"]).date().isoformat()!=values["match_date"]:
            return None
        kickoff = datetime.fromisoformat(values["apif_kickoff_utc"].replace("Z", "+00:00"))
        fetched = datetime.fromisoformat(values["fetched_at"].replace("Z", "+00:00"))
        if kickoff.tzinfo is None or fetched.tzinfo is None or fetched<=kickoff:
            return None
        values["fetched_at"] = fetched.astimezone(timezone.utc).isoformat()
        # Normalize PostgREST's timestamptz representation on readback.
        values["apif_kickoff_utc"] = kickoff.astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError, AttributeError):
        return None
    if any(values[key] is not None and (type(values[key]) is not int or values[key]<0) for key in PLAYER_STATS):
        return None
    raw=json.dumps(values,sort_keys=True,separators=(",",":"),ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def compact_fixture_observations(rows, fx, cutoff, observed_at=None):
    """Retain minimal IDs from the already authenticated provider fixture, never names as IDs."""
    f=fx["fixture"]; league=fx["league"]; teams=fx["teams"]
    h,a=teams["home"],teams["away"]
    fid,lid=f["id"],league["id"]
    if (not all(_proof_positive_id(x) for x in (fid,lid,h["id"],a["id"]))
            or h["id"]==a["id"] or not completed(fx,cutoff)):
        return []
    kickoff=datetime.fromisoformat(f["date"].replace("Z","+00:00"))
    if kickoff.tzinfo is None or kickoff.astimezone(timezone.utc).date().isoformat()>=cutoff:
        return []
    observed_at=observed_at or datetime.now(timezone.utc)
    if observed_at.tzinfo is None or observed_at<=kickoff:
        return []
    result=[]
    for row in rows:
        home_side=row.get("is_home")
        if type(home_side) is not bool or row.get("match_id")!="apif:"+str(fid) or row.get("match_date")!=f["date"][:10]:
            return []
        own,opp=(h,a) if home_side else (a,h)
        if row.get("team")!=own["name"] or row.get("opponent")!=opp["name"]:
            return []
        proof=dict(row,apif_team_id=own["id"],apif_opponent_team_id=opp["id"],
                   apif_league_id=lid,apif_kickoff_utc=kickoff.astimezone(timezone.utc).isoformat(),
                   fetched_at=observed_at.astimezone(timezone.utc).isoformat())
        checksum=compact_observation_sha(proof)
        if not checksum:return []
        proof["apif_observation_sha256"]=checksum
        result.append(proof)
    return result


def compact_columns_missing(exc):
    """Only a specific expected-column schema failure may pause optional proof writes."""
    response=getattr(exc,"response",None)
    if response is None or response.status_code!=400:
        return False
    try:
        data=response.json()
        fields=APIF_PROOF_FIELDS+("apif_observation_sha256",)
        return data.get("code") in {"42703","PGRST204"} and any(
            field in str(data.get("message") or "") for field in fields)
    except (TypeError, ValueError, AttributeError):
        return False


def compact_receipt_valid(row):
    digest=compact_observation_sha(row)
    return bool(digest and digest==row.get("apif_observation_sha256"))


def observed_player_stat_coverage(rows):
    """Count unique measured positive-participation samples, never team matches."""
    observed,conflict={},set()
    for r in rows:
        if not number(r.get("minutes")) or not r.get("match_id") or not r.get("player_id"):
            continue
        for stat in PLAYER_STATS:
            value=number(r.get(stat))
            if value is None: continue
            key=(str(r["player_id"]),str(r["match_id"]),stat)
            if key in observed and observed[key]!=value: conflict.add(key)
            observed[key]=value
    counts={}
    for player,fixture,stat in set(observed)-conflict:
        counts[player,stat]=counts.get((player,stat),0)+1
    return {stat:sum(n>=15 for (player,metric),n in counts.items() if metric==stat) for stat in PLAYER_STATS}

def corner_row(payload, fx):
    # Shared exact, full-time measurement parser used by live history too.
    from netrattler_corner_history import api_corner_row
    return api_corner_row(payload, fx)


def _native_fixture_id(fx):
    f=fx.get("fixture") if isinstance(fx,dict) else None
    fid=f.get("id") if isinstance(f,dict) else None
    return fid if _proof_positive_id(fid) else None


def _record_fixture_copy(fx, seen, conflicts):
    # Inventory exact IDs before filtering any invalid/conflicting copy.
    fid=_native_fixture_id(fx)
    if fid is not None:
        try:
            copy=json.dumps(fx,sort_keys=True,separators=(",",":"),allow_nan=False)
        except (TypeError,ValueError):
            conflicts.add(fid)
        else:
            if fid in seen and seen[fid]!=copy:
                conflicts.add(fid)
            seen.setdefault(fid,copy)
    return fid


def team_finished_history(payload, tid, lid, cutoff, seen=None, conflicts=None):
    """Keep at most 40 exact completed fixtures; conflicting native copies fail closed."""
    seen={} if seen is None else seen
    conflicts=set() if conflicts is None else conflicts
    history={}
    for fx in payload if isinstance(payload,list) else ():
        fid=_record_fixture_copy(fx,seen,conflicts)
        if fid is None or _fixture_identity_reason(fx, cutoff):
            continue
        teams=fx["teams"];league=fx["league"]
        if not all(_proof_positive_id(i) for i in (tid,lid)) or league["id"]!=lid or tid not in (teams["home"]["id"],teams["away"]["id"]):
            continue
        history[fid]=fx
    return sorted((fx for fid,fx in history.items() if fid not in conflicts),
                  key=lambda fx: (fx["fixture"]["date"], fx["fixture"]["id"]), reverse=True)[:40]


# Non-measurement cache: never a proof of completed coverage.  Only an
# authenticated, explicitly empty provider response may defer a repeat.
EMPTY_HISTORY_TTL = 6 * 3600
EMPTY_HISTORY_MAX_BYTES = 65536
EMPTY_HISTORY_MAX_ENTRIES = 512


def empty_fixture_envelope_reason(response, path, params, rows):
    """Exclusive bounded field cause; None means exact explicit-empty proof."""
    if path not in ("/fixtures/players", "/fixtures/statistics") or rows != []:
        return "not_empty_detail"
    if response.status_code != 200:
        return "http_not_200"
    try:
        body = response.json()
        if not isinstance(body, dict):
            return "malformed_envelope"
        if body.get("get") != path[1:]:
            return "endpoint_missing" if "get" not in body else "endpoint_mismatch"
        echo = body.get("parameters")
        if not isinstance(echo, dict) or "fixture" not in echo:
            return "fixture_echo_missing"
        if isinstance(echo.get("fixture"), bool) or str(echo.get("fixture")) != str(params.get("fixture")):
            return "fixture_echo_mismatch"
        if "errors" not in body or body["errors"] not in ([], {}):
            return "errors_missing" if "errors" not in body else "errors_not_empty"
        if type(body.get("results")) is not int or body["results"] != 0:
            return "results_missing" if "results" not in body else "results_not_zero"
        paging = body.get("paging")
        if not isinstance(paging, dict) or "current" not in paging or "total" not in paging:
            return "paging_missing"
        if type(paging.get("current")) is not int or type(paging.get("total")) is not int or paging["current"] != 1 or paging["total"] != 1:
            return "paging_not_single"
        if body.get("response") != []:
            return "response_not_empty"
        return None
    except (ValueError, TypeError, AttributeError):
        return "malformed_envelope"


def explicit_empty_fixture_response(response, path, params, rows):
    return empty_fixture_envelope_reason(response, path, params, rows) is None


def empty_history_key(path, fx):
    if path not in ("/fixtures/players", "/fixtures/statistics") or _fixture_identity_reason(fx):
        return None
    f, league, teams = fx["fixture"], fx["league"], fx["teams"]
    kickoff = datetime.fromisoformat(f["date"].replace("Z", "+00:00")).astimezone(timezone.utc)
    identity = [path, f["id"], league["id"], kickoff.isoformat(), teams["home"]["id"], teams["away"]["id"]]
    return hashlib.sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest()


class EmptyHistoryCache:
    """Bounded signed hashes/expiry only; unknown, missing or bad cache = no deferral."""
    def __init__(self, path, api_key, clock=time.time):
        self.path = path
        self.clock = clock
        self.entries = {}
        self.changed = False
        # Domain-separated MAC; no provider key or native identity is stored.
        self._key = hmac.digest(api_key.encode(), b"netrattler-empty-history-v1", "sha256")
        self._load()
        # Keep the independently authenticated incoming snapshot for this run.
        # New observations may evict future fixture keys from the bounded
        # write set before the scan reaches them; never invalidate a valid
        # restored proof just because a different fixture was observed first.
        self._restored = dict(self.entries)

    def _encoded(self, entries):
        return json.dumps({"version": 1, "entries": entries}, sort_keys=True, separators=(",", ":")).encode()

    def _load(self):
        if not self.path:
            return
        try:
            if os.path.islink(self.path) or not os.path.isfile(self.path):
                return
            with open(self.path, "rb") as file:
                data = file.read(EMPTY_HISTORY_MAX_BYTES + 1)
            if len(data) > EMPTY_HISTORY_MAX_BYTES:
                return
            def unique_object(pairs):
                result = {}
                for key, value in pairs:
                    if key in result:
                        raise ValueError("duplicate cache key")
                    result[key] = value
                return result
            body = json.loads(data, object_pairs_hook=unique_object)
            if not isinstance(body, dict) or set(body) != {"version", "entries", "mac"} or type(body["version"]) is not int or body["version"] != 1:
                return
            entries, mac = body["entries"], body["mac"]
            if not isinstance(entries, list) or len(entries) > EMPTY_HISTORY_MAX_ENTRIES or not isinstance(mac, str):
                return
            if not hmac.compare_digest(hmac.digest(self._key, self._encoded(entries), "sha256").hex(), mac):
                return
            now = self.clock()
            seen, valid = set(), {}
            for item in entries:
                if not isinstance(item, list) or len(item) != 2:
                    return
                key, expiry = item
                if (not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key) or key in seen
                        or type(expiry) not in (int, float) or not math.isfinite(expiry)
                        or expiry > now + EMPTY_HISTORY_TTL):
                    return
                seen.add(key)
                if expiry > now:
                    valid[key] = expiry
            self.entries = valid
        except (OSError, ValueError, TypeError, OverflowError):
            return

    def hit(self, path, fx):
        key = empty_history_key(path, fx)
        return bool(key and max(self.entries.get(key, 0), self._restored.get(key, 0)) > self.clock())

    def remember(self, path, fx):
        key = empty_history_key(path, fx)
        if not self.path or not key:
            return
        now = self.clock()
        self.entries = {k:v for k,v in self.entries.items() if v > now}
        self.entries[key] = now + EMPTY_HISTORY_TTL
        self.entries = dict(sorted(self.entries.items(), key=lambda item: (item[1], item[0]), reverse=True)[:EMPTY_HISTORY_MAX_ENTRIES])
        self.changed = True

    def persist(self):
        if not self.path or not self.changed or os.path.islink(self.path):
            return
        entries = sorted((k,v) for k,v in self.entries.items() if v > self.clock())
        mac = hmac.digest(self._key, self._encoded(entries), "sha256").hex()
        data = json.dumps({"version":1,"entries":entries,"mac":mac}, separators=(",", ":")).encode()
        if len(data) > EMPTY_HISTORY_MAX_BYTES:
            return
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(dir=os.path.dirname(os.path.abspath(self.path)), delete=False) as file:
                tmp = file.name
                file.write(data)
            os.replace(tmp, self.path)
            tmp = None
        except OSError:
            print("Empty history cache unavailable; normal import remains valid")
        finally:
            if tmp is not None:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass


# Only extend a small number of already-listed native historical fixtures.
# A team fixture marker does NOT prove an individual player's L15 coverage.
PLAYER_EXTENSION_MAX_ATTEMPTS = 20
PLAYER_EXTENSION_MAX_FIXTURES = 20


def bounded_player_extension(team_windows, upcoming_by_team, markers, primary_ids, conflicts, *, cache=None, cache_excluded=None):
    """Prioritise proven upcoming teams with incomplete recent fixture markers.

    The existing /fixtures response already supplies positions 16-25; no new
    list request, identity alias, or measured coverage inference is needed.
    """
    ranked=[]
    eligible_teams=0
    for target, recent in team_windows.items():
        upcoming=upcoming_by_team.get(target, [])
        if len(upcoming)!=1 or upcoming[0]["fixture"]["status"]["short"]!="NS":
            continue
        fixture=upcoming[0]
        # This exact native fixture is already conflict-free in the caller.
        # Verify team/league/season relation again; do not use display aliases.
        tid,lid,season=target
        if (_fixture_identity_reason(fixture,statuses=("NS",))
                or fixture["league"]["id"]!=lid or fixture["league"].get("season")!=season
                or tid not in (fixture["teams"]["home"]["id"],fixture["teams"]["away"]["id"])):
            continue
        primary=[fx["fixture"]["id"] for fx in recent[:15] if fx["fixture"]["id"] not in conflicts]
        marker_count=sum(fid in markers for fid in primary)
        if marker_count>=15:
            continue
        candidates=[fx for fx in recent[15:25]
                    if not _fixture_identity_reason(fx) and fx["league"]["id"]==lid
                    and tid in (fx["teams"]["home"]["id"],fx["teams"]["away"]["id"])
                    and fx["fixture"]["id"] not in conflicts and fx["fixture"]["id"] not in primary_ids]
        if candidates:
            eligible_teams+=1
        extras=[]
        for fx in candidates:
            fid=fx["fixture"]["id"]
            # A current exact empty response defers this OPTIONAL candidate;
            # it is not a measured marker and must not use a nomination slot.
            if cache is not None and cache.hit("/fixtures/players",fx):
                if cache_excluded is not None:
                    cache_excluded.add(fid)
                continue
            extras.append(fid)
        if extras:
            kickoff=datetime.fromisoformat(fixture["fixture"]["date"].replace("Z","+00:00"))
            ranked.append((marker_count,kickoff,fixture["fixture"]["id"],tid,extras))
    ranked.sort(key=lambda item:item[:4])
    out=[]; seen=set()
    for i in range(10):
        for _,_,_,_,extras in ranked:
            if i<len(extras) and extras[i] not in seen:
                seen.add(extras[i])
                out.append(extras[i])
                if len(out)>=PLAYER_EXTENSION_MAX_FIXTURES:
                    return out,eligible_teams
    return out,eligible_teams


WINDOW_PILOT_MAX_ATTEMPTS = 48
WINDOW_PILOT_MAX_SEASONS = 2


def planned_window_pilot(importer, team_windows, upcoming, missing, yields, history_ids, cache, now):
    """Plan ONLY observed primary-window marker deficits; not a full L15 claim.
    Discovery+detail nominations fit inside the existing local call cap.
    """
    from netrattler_apif_window_planner import (
        ENDPOINTS, MAX_WINDOWS, fixture_identity, parse_coverage, parse_window, plan_details, Window,
    )
    if not isinstance(cache, EmptyHistoryCache) or not cache.path:
        return (), {}, 0
    start_calls = importer.calls
    limit = min(WINDOW_PILOT_MAX_ATTEMPTS, importer.max_calls-start_calls)
    if limit < 3:
        return (), {}, 0
    stamp = now.isoformat()
    exact_upcoming = []
    upcoming_keys = set()
    for fx in upcoming:
        try:
            _, lid, season, kickoff, home, away = fixture_identity(fx, statuses=("NS",))
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        if not now < kickoff <= now+timedelta(days=3):
            continue
        exact_upcoming.append(fx)
        upcoming_keys.update((lid,season,team) for team in (home,away))
    gaps, ranked = {}, []
    for (team,lid,season), recent in team_windows.items():
        if (lid,season,team) not in upcoming_keys:
            continue
        dates = []
        exact_primary = []
        for position, fx in enumerate(recent):
            try:
                ident=fixture_identity(fx)
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            fid, fl, fs, kickoff, home, away = ident
            if (fl,fs)!=(lid,season) or team not in (home,away) or fid not in history_ids:
                continue
            dates.append(kickoff.date())
            if position<15:
                exact_primary.append(fid)
        if not dates:
            continue
        total_gap = total_yield = 0
        for endpoint in ENDPOINTS:
            gap = len(set(exact_primary) & missing[endpoint])
            measured = yields.get((lid,season,endpoint),0)
            if gap>0 and measured>0:
                gaps[(lid,season,team,endpoint)] = gap
                total_gap+=gap
                total_yield+=measured
        if total_gap:
            # One exact older weekly interval preceding the oldest observed
            # same-season fixture, not arbitrary bulk league scanning.
            end=min(dates)-timedelta(days=1)
            start=end-timedelta(days=6)
            ranked.append((-total_gap,-total_yield,lid,season,start,end))
    if not ranked:
        return (), {}, 0
    candidates=[]
    seasons=[]
    for _,_,lid,season,first,last in sorted(ranked):
        key=(lid,season,first,last)
        if key in candidates:
            continue
        if season not in seasons:
            if len(seasons)>=WINDOW_PILOT_MAX_SEASONS:
                continue
            seasons.append(season)
        candidates.append(key)
        if len(candidates)>=MAX_WINDOWS:
            break
    coverage={}
    windows=[]
    for season in seasons:
        if importer.calls-start_calls+2>=limit:
            break
        try:
            body,status=importer.api("/leagues", {"season":season}, return_envelope=True)
            coverage.update(parse_coverage(body,season=season,http_status=status,observed_at=stamp,now=stamp))
        except (ValueError, KeyError, TypeError, AttributeError, PlanLimitError):
            # Incomplete/unsupported coverage is not eligible.
            continue
    for lid,season,first,last in candidates:
        if importer.calls-start_calls+1>=limit:
            break
        flags=coverage.get((lid,season))
        if flags is None or not any(
                flag is True and any(key[:2]==(lid,season) and key[3]==endpoint for key in gaps)
                for endpoint,flag in zip(ENDPOINTS,(flags.players,flags.corners))):
            continue
        params={"league":lid,"season":season,"from":first.isoformat(),"to":last.isoformat(),"status":"FT"}
        try:
            body,status=importer.api("/fixtures",params,return_envelope=True)
            window=parse_window(body,league=lid,season=season,start=params["from"],end=params["to"],
                                http_status=status,now=stamp)
            # Never repeat a fixture already seen by the normal importer, even
            # if its stored marker was incomplete or its prior payload rejected.
            fresh=tuple(fx for fx in window.fixtures if fx["fixture"]["id"] not in history_ids)
            windows.append(Window(window.league,window.season,window.start,window.end,fresh))
        except (ValueError, KeyError, TypeError, AttributeError, PlanLimitError):
            continue
    remaining=limit-(importer.calls-start_calls)
    if remaining<=0 or not windows:
        return (), {}, importer.calls-start_calls
    try:
        details=plan_details(windows,coverage,exact_upcoming,gaps,set(),cache,now=stamp,
                             reserve_remaining=remaining,observed_yield=yields)
    except (ValueError, KeyError, TypeError, AttributeError):
        return (), {}, importer.calls-start_calls
    # Planner already removes conflicting fixture IDs, exact identity is the
    # key used to bind each nominated measured detail to this source fixture.
    by_identity={fixture_identity(fx):fx for w in windows for fx in w.fixtures}
    return details,by_identity,importer.calls-start_calls


class HistoryQuotaPaused(RuntimeError):
    """Stop secondary history work; never rotate keys or guess provider resets."""


class HistoryQuotaGuard:
    RESERVE = 10000
    MAX_BACKGROUND = 65000
    MAX_PER_MIN = 300
    MAX_SNAPSHOT_AGE = 60.0
    MAX_REFRESH_AGE = 300.0
    MAX_STATUS_REFRESHES = 8
    TIMEOUT = 25.0

    def __init__(self, clock=time.monotonic, sleep=time.sleep):
        self.clock, self.sleep = clock, sleep
        self.snapshot = None
        self.stopped = None
        self.refresh_attempts = 0
        self.last_was_status = False
        self.pause_after_status_increase = False
        self.pause_after_data_nonmonotonic = False
        # Counters used for diagnostics only; never participate in quota admission.
        self._diag_last_status_remaining = None
        self._diag_accepted_data_since_status = 0

    def stop(self, reason):
        self.stopped = reason
        raise HistoryQuotaPaused(reason)

    @staticmethod
    def _integer(value):
        if type(value) is int and value >= 0:
            return value
        if isinstance(value, str) and re.fullmatch(r"[0-9]+", value):
            return int(value)
        return None

    def _counter_context(self, started, *, status, header_left, status_left, minute_left):
        """Numeric provider-counter evidence only; no body, identity or key logging."""
        old = self.snapshot
        elapsed = "n/a"
        if old is not None:
            try:
                delta = started-old[4]
                if math.isfinite(delta):
                    elapsed = f"{delta:.3f}"
            except (TypeError, ValueError, OverflowError):
                pass
        print("APIF quota context: "
              f"response={'status' if status else 'data'} "
              f"header_daily_remaining={header_left} "
              f"body_daily_remaining={status_left if status_left is not None else 'n/a'} "
              f"previous_daily_remaining={old[1] if old is not None else 'n/a'} "
              f"previous_minute_remaining={old[3] if old is not None else 'n/a'} "
              f"observed_minute_remaining={minute_left} "
              f"elapsed_since_previous_request_start_s={elapsed} "
              f"last_status_remaining={self._diag_last_status_remaining if self._diag_last_status_remaining is not None else 'n/a'} "
              f"accepted_data_quota_responses_since_status={self._diag_accepted_data_since_status}",
              flush=True)

    def observe(self, response, started, *, status=False):
        if not 200 <= response.status_code < 300:
            self.stop(f"provider_http_{response.status_code}")
        raw = {str(k).lower(): v for k, v in response.headers.items()}
        daily, left, minute, minute_left = (
            self._integer(raw.get(name)) for name in (
                "x-ratelimit-requests-limit", "x-ratelimit-requests-remaining",
                "x-ratelimit-limit", "x-ratelimit-remaining"))
        if (None in (daily, left, minute, minute_left) or not daily or not minute
                or left > daily or minute_left > minute):
            self.stop("missing_or_invalid_quota_headers")
        header_left = left
        status_left = None
        if status:
            try:
                envelope = response.json()
                account = envelope["response"]
                usage = account["requests"]
                current = self._integer(usage["current"])
                limit = self._integer(usage["limit_day"])
                active = account["subscription"]["active"]
                if envelope.get("get") != "status" or envelope.get("errors") not in ([], {}):
                    self.stop("invalid_status_envelope")
                if active is not True:
                    self.stop("subscription_inactive_or_unknown")
                if limit != daily or current is None or current > daily:
                    self.stop("inconsistent_status_quota")
                # Concurrent usage can change between body and headers. Prefer lower remaining.
                status_left = daily-current
                if self.snapshot is None and header_left != status_left:
                    kind = ("initial_header_above_body" if header_left > status_left
                            else "initial_header_below_body")
                    print(f"APIF quota anomaly: response=status kind={kind}", flush=True)
                    self._counter_context(started, status=True, header_left=header_left,
                                          status_left=status_left, minute_left=minute_left)
                left = min(left, status_left)
            except (ValueError, KeyError, TypeError, AttributeError):
                self.stop("invalid_status_envelope")
        if self.snapshot is not None:
            old_daily, old_left, old_minute, _, _ = self.snapshot
            if daily != old_daily or minute != old_minute:
                kind = ("daily_and_minute_limit_changed" if daily != old_daily and minute != old_minute
                        else "daily_limit_changed" if daily != old_daily else "minute_limit_changed")
                print(f"APIF quota anomaly: response={'status' if status else 'data'} kind={kind}", flush=True)
                self._counter_context(started, status=status, header_left=header_left,
                                      status_left=status_left, minute_left=minute_left)
                self.stop("quota_changed_reset_or_stale")
            if status:
                # The documented status endpoint does not consume daily quota.
                # Equal remaining may therefore be fresh; require BOTH account
                # usage and headers to be non-increasing, not just their min.
                if header_left != status_left:
                    kind = ("refresh_header_above_body" if header_left > status_left
                            else "refresh_header_below_body")
                    print(f"APIF quota anomaly: response=status kind={kind}", flush=True)
                    self._counter_context(started, status=True, header_left=header_left,
                                          status_left=status_left, minute_left=minute_left)
                    self.stop("inconsistent_refresh_quota")
                if (header_left > old_left or status_left > old_left
                        or left > old_left):
                    print(f"APIF quota anomaly: response=status kind=remaining_increased previous_daily_remaining={old_left} observed_daily_remaining={left}", flush=True)
                    self._counter_context(started, status=True, header_left=header_left,
                                          status_left=status_left, minute_left=minute_left)
                    self.pause_after_status_increase = True
                    self.stop("quota_changed_reset_or_stale")
            elif left >= old_left:
                # A data request is charged. Equality is stale or unobserved.
                kind = "remaining_equal" if left == old_left else "remaining_increased"
                print(f"APIF quota anomaly: response=data kind={kind} previous_daily_remaining={old_left} observed_daily_remaining={left}", flush=True)
                self._counter_context(started, status=False, header_left=header_left,
                                      status_left=status_left, minute_left=minute_left)
                self.pause_after_data_nonmonotonic = True
                self.stop("quota_changed_reset_or_stale")
        self.snapshot = (daily, left, minute, minute_left, started)
        self.last_was_status = status
        if status:
            self._diag_last_status_remaining = left
            self._diag_accepted_data_since_status = 0
            print(f"APIF quota observed: daily_limit={daily} daily_remaining={left} "
                  f"minute_limit={minute} minute_remaining={minute_left}", flush=True)
        else:
            self._diag_accepted_data_since_status += 1

    def refresh_needed(self):
        if self.stopped:
            self.stop(self.stopped)
        if self.snapshot is None:
            return False
        age = self.clock()-self.snapshot[4]
        if age < 0:
            self.stop("quota_snapshot_stale")
        return age > self.MAX_SNAPSHOT_AGE

    @staticmethod
    def _minute_headroom(minute, age):
        return max(30, math.ceil(minute/60.0*(age+2.0)))

    def wait_for_refresh_window(self):
        """Defer an elapsed-headroom-only stop to the existing status boundary.

        Wait once; age alone never authorizes a request. A fresh validated
        status, every existing cap and both reserve checks are still required.
        """
        if self.stopped or self.snapshot is None or self.last_was_status:
            return
        daily,left,minute,minute_left,started=self.snapshot
        age=self.clock()-started
        if not 0 <= age <= self.MAX_SNAPSHOT_AGE:
            return
        if self.refresh_attempts >= self.MAX_STATUS_REFRESHES or minute_left<=31:
            return
        paced_age=max(age,60.0/min(self.MAX_PER_MIN,minute))
        if paced_age > self.MAX_SNAPSHOT_AGE:
            return
        if minute_left > self._minute_headroom(minute,paced_age)+1:
            return
        # Check the same daily protection at the later observation boundary.
        boundary=self.MAX_SNAPSHOT_AGE+0.5
        delay=boundary-age
        if not 0 < delay <= 8.0:
            return
        concurrent_daily=minute*(math.ceil((boundary+self.TIMEOUT)/60.0)+1)
        reserve=max(self.RESERVE,daily-self.MAX_BACKGROUND)
        if left<=reserve+concurrent_daily+1:
            return
        self.sleep(delay)

    def before_refresh(self):
        """One observed-status-only probe, never guess a minute/day reset.

        Prior minute headroom is a precondition, not proof of current headroom;
        only a fresh valid status response may authorize a data request.
        """
        if self.stopped:
            self.stop(self.stopped)
        if self.snapshot is None or self.last_was_status:
            self.stop("quota_refresh_without_intervening_data")
        daily,left,minute,minute_left,started=self.snapshot
        age=self.clock()-started
        if not self.MAX_SNAPSHOT_AGE < age <= self.MAX_REFRESH_AGE:
            self.stop("quota_snapshot_stale")
        if self.refresh_attempts >= self.MAX_STATUS_REFRESHES:
            self.stop("quota_refresh_cap")
        concurrent_daily = minute * (math.ceil((age+self.TIMEOUT)/60.0)+1)
        reserve=max(self.RESERVE,daily-self.MAX_BACKGROUND)
        if left <= reserve+concurrent_daily+1:
            self.stop("daily_reserve")
        # No minute reset is inferred. A previous low snapshot must not be
        # chased with a refresh. One paced status request may itself be denied,
        # in which case the same sticky HTTP/transport stop applies.
        if minute_left<=31:
            self.stop("minute_reserve")
        self.refresh_attempts+=1

    def before_data(self):
        if self.stopped:
            self.stop(self.stopped)
        if self.snapshot is None:
            self.stop("quota_status_missing")
        daily, left, minute, minute_left, started = self.snapshot
        delay = max(60.0/min(self.MAX_PER_MIN, minute) - (self.clock()-started), 0.0)
        if delay:
            self.sleep(delay)
        age = self.clock()-started
        if not 0 <= age <= self.MAX_SNAPSHOT_AGE:
            self.stop("quota_snapshot_stale")
        # Conservatively budget whole provider minute windows, including a
        # boundary and the next request timeout, for other concurrent workers.
        concurrent_daily = minute * (math.ceil((age+self.TIMEOUT)/60.0)+1)
        reserve = max(self.RESERVE, daily-self.MAX_BACKGROUND)
        if left <= reserve + concurrent_daily + 1:
            self.stop("daily_reserve")
        # Provider proxy smooths traffic per second. Leave at least 30 calls,
        # two seconds of possible burst, and elapsed consumption for other jobs.
        minute_headroom = self._minute_headroom(minute, age)
        if minute_left <= minute_headroom + 1:
            self.stop("minute_reserve")


# Scheduled runs divide only the former 32-target priority prefix. Exact
# cron strings determine a UTC lane; no actual start timestamp, retry or
# provider counter is used as a selector. Both lanes run daily.
SCHEDULE_TARGET_SLOTS = (
    "11 6 * * *", "27 8 * * *", "37 11 * * *", "53 13 * * *",
    "19 16 * * *", "31 19 * * *", "43 21 * * *",
)


def scoped_history_targets(targets, max_teams, schedule_slot=""):
    """Select a bounded, explicit cohort, not a claim about omitted fixtures."""
    if not schedule_slot:
        return targets[:min(200, max_teams)], set(), None
    if schedule_slot == SCHEDULE_TARGET_SLOTS[-1] and max_teams == 32:
        return targets[:32], set(), 2
    if schedule_slot not in SCHEDULE_TARGET_SLOTS[:-1] or max_teams != 16:
        raise ValueError("Invalid scheduled history target scope")
    former = targets[:32]
    phase = SCHEDULE_TARGET_SLOTS.index(schedule_slot) % 2
    if len(former) <= 16:
        phase = 0
    selected = former[phase*16:(phase+1)*16]
    omitted = {(tid,lid) for tid,lid,_ in former if (tid,lid) not in {(t,l) for t,l,_ in selected}}
    return selected, omitted, phase


def omitted_opponent_fixture_ids(fixtures, omitted):
    """Defer known cross-cohort opponent copies rather than asserting parity.

    Prior full sweep could have exposed disagreements from those team/league
    requests. This does not establish full old-32 cross-copy equivalence for
    fixtures with a different native identity in an unseen response.
    """
    return {fid for fid, fx in fixtures.items()
            if any((fx["teams"][side]["id"], fx["league"]["id"]) in omitted
                   for side in ("home", "away"))}


class Importer:
    def __init__(self):
        self.sb = os.environ['SUPABASE_URL'].rstrip('/')
        self.key = os.getenv('SUPABASE_SERVICE_ROLE_KEY') or os.environ['SUPABASE_KEY']
        self.h = {'apikey': self.key, 'Authorization': 'Bearer ' + self.key}
        keys = (os.getenv('API_FOOTBALL_KEYS') or '').replace('\n', ',').split(',')
        self.api_key = next((k.strip() for k in keys if k.strip()), '')
        if not self.api_key:
            raise RuntimeError('API-Football configuration missing')
        self.calls = 0
        self.quota_guard = HistoryQuotaGuard()
        self.max_calls = min(6000, int(os.getenv('APIF_HISTORY_MAX_CALLS', '2500')))
        self.ceiling = min(6000, float(os.getenv('APIF_HISTORY_MAX_MB', '6000')))
        self.initial_mb = self.capacity()
        self.empty_cache = EmptyHistoryCache(os.getenv('APIF_HISTORY_EMPTY_CACHE',''), self.api_key)

    def capacity(self):
        r = requests.post(self.sb + '/rest/v1/rpc/db_size_mb', headers=self.h, json={}, timeout=30)
        if r.status_code == 402:
            # Supabase-Quota gedrosselt: nichts schreiben, Import pausieren (kein Umgehen)
            raise RuntimeError('History import paused: Supabase quota (HTTP 402), capacity reserve')
        r.raise_for_status(); value = r.json()
        mb = float(value['mb'])
        if not 0 < mb < self.ceiling:
            raise RuntimeError('History import paused: database capacity reserve')
        return mb

    def _api_http_session(self):
        # One connection pool for this sequential, single-key provider only.
        # Database transport stays unchanged and never uses this session.
        if getattr(self, "_api_session", None) is None:
            self._api_session = requests.Session()
        return self._api_session

    def _close_api_session(self):
        session = getattr(self, "_api_session", None)
        self._api_session = None
        if session is not None:
            session.close()

    def _quota_request(self, path, params):
        guard = self.quota_guard
        if guard.stopped:
            guard.stop(guard.stopped)
        cap=min(self.max_calls,getattr(self,"_window_pilot_call_ceiling",None) or self.max_calls)
        if self.calls >= cap:
            guard.stop("local_request_cap")
        if path != "/status":
            if self.calls+1<cap:
                guard.wait_for_refresh_window()
            if guard.refresh_needed() is True:
                # Reserve slots for both one probe and the useful request;
                # a refresh never extends the existing local attempt cap.
                if self.calls+1>=cap:
                    guard.stop("local_request_cap")
                guard.before_refresh()
                self._quota_request("/status",{})
            guard.before_data()
        self.calls += 1
        started = guard.clock()
        try:
            session = self._api_http_session()
            session.cookies.clear()
            try:
                response = session.get(BASE + path, headers={"x-apisports-key": self.api_key},
                                       params=params, timeout=guard.TIMEOUT, allow_redirects=False)
            finally:
                session.cookies.clear()
        except requests.RequestException:
            guard.stop("provider_transport_error")
        guard.observe(response, started, status=path == "/status")
        return response

    def api(self, path, params, *, return_envelope=False):
        self._last_api_outcome = None
        if path not in ("/fixtures", "/fixtures/players", "/fixtures/statistics") and not (
                return_envelope and path == "/leagues"):
            raise ValueError("Unsupported history API endpoint")
        if self.calls >= self.max_calls:
            raise RuntimeError('History API budget reached')
        guard = self.quota_guard
        if guard.snapshot is None:
            self._quota_request("/status", {})
        r = self._quota_request(path, params)
        # Never follow redirects that could pass the API key to another origin.
        try:
            result = checked_response(r)
        except PlanLimitError:
            raise
        except RuntimeError as exc:
            guard.stop("invalid_json" if "invalid JSON" in str(exc) else "provider_response_error")
        reason = empty_fixture_envelope_reason(r, path, params, result)
        self._last_api_outcome = "explicit_empty" if reason is None else "provider_response"
        if path in ("/fixtures/players", "/fixtures/statistics") and result == []:
            if not hasattr(self, "_empty_detail_envelopes"):
                self._empty_detail_envelopes = {}
            counts = self._empty_detail_envelopes.setdefault(path[1:], {})
            key = reason if reason is not None else "explicit_empty_proof"
            counts[key] = counts.get(key, 0) + 1
        return (r.json(), r.status_code) if return_envelope else result

    def window_detail_payload(self, endpoint, fx):
        fid=fx['fixture']['id']
        from netrattler_apif_window_planner import _envelope
        params={"fixture":fid}
        body,status=self.api(endpoint,params,return_envelope=True)
        try:
            rows=_envelope(body,endpoint[1:],params,status)
            if rows:
                expected={fx["teams"][side]["id"] for side in ("home","away")}
                teams=[item["team"]["id"] for item in rows]
                if len(teams)!=2 or any(type(tid) is not int for tid in teams) or set(teams)!=expected:
                    raise ValueError("wrong fixture teams")
            return rows
        except (ValueError, KeyError, TypeError, AttributeError):
            self._last_api_outcome="provider_response"
            return []

    def rest(self, table, params):
        r = requests.get(self.sb + '/rest/v1/' + table, headers=self.h, params=params, timeout=30)
        r.raise_for_status()
        return r.json()

    _HISTORY_WRITE_KEYS = {
        "fplci_player_match": ("match_id", "player_id"),
        "player_game_log": ("player_key", "event_id"),
        "netrattler_api_corner_history": ("fixture_id",),
    }

    def _note_history_write_reply(self, table, rows, conflict, reply):
        """Observe exact PostgREST representations; never authorize a write."""
        stats = getattr(self, "_history_write_receipts", None)
        if stats is None or table not in stats:
            return
        try:
            columns = self._HISTORY_WRITE_KEYS[table]
            if conflict != ",".join(columns):
                raise ValueError("unexpected history conflict columns")

            def identity(row):
                if not isinstance(row, dict):
                    raise ValueError("invalid representation row")
                key = tuple(row[c] for c in columns)
                if any(type(v) not in (str, int) or not str(v).strip() for v in key):
                    raise ValueError("invalid representation identity")
                return key

            requested = {identity(row) for row in rows}
            if not isinstance(reply, list) or len(reply) > len(rows):
                raise ValueError("invalid representation")
            returned = [identity(row) for row in reply]
            if len(set(returned)) != len(returned) or not set(returned) <= requested:
                raise ValueError("unconfirmed representation identity")
            stats[table]["acknowledged_rows"] += len(returned)
        except Exception:
            # Diagnostics never change the original save return/exception path.
            stats[table]["unconfirmed_replies"] += 1

    def save(self, table, rows, conflict):
        if not rows:
            return 0
        self.capacity()
        r = requests.post(self.sb + '/rest/v1/' + table, params={'on_conflict': conflict},
                          headers={**self.h, 'Prefer': 'resolution=ignore-duplicates,return=representation'},
                          json=rows, timeout=40)
        r.raise_for_status()
        reply = r.json()
        count = len(reply)
        self._note_history_write_reply(table, rows, conflict, reply)
        return count

    def run(self):
        self._history_write_receipts = {
            table: {"acknowledged_rows": 0, "unconfirmed_replies": 0}
            for table in self._HISTORY_WRITE_KEYS
        }
        try:
            return self._run()
        except HistoryQuotaPaused:
            guard = getattr(self, "quota_guard", None)
            cache = getattr(self, "empty_cache", None)
            # A later validated-header nonmonotonicity discrepancy cannot
            # authorize another request. Earlier accepted explicit empty
            # envelopes retain their exact signed identity/original expiry.
            # The anomalous data response never returns from quota.observe,
            # and so its body cannot enter the proof cache. Other pauses,
            # changed limits, malformed headers and denied data never salvage.
            if (isinstance(guard, HistoryQuotaGuard)
                    and guard.stopped == "quota_changed_reset_or_stale"
                    and (guard.pause_after_status_increase is True
                         or guard.pause_after_data_nonmonotonic is True)
                    and isinstance(cache, EmptyHistoryCache) and cache.changed):
                # One salvage attempt only; the quota stop stays sticky.
                guard.pause_after_status_increase = False
                guard.pause_after_data_nonmonotonic = False
                cache.persist()
            try:
                print(json.dumps({
                    "probe": "apif_history_quota_paused_writes",
                    "local_attempts": self.calls,
                    "accepted_data_quota_responses_since_status": (
                        guard._diag_accepted_data_since_status
                        if isinstance(guard, HistoryQuotaGuard) else None),
                    "write_receipts": self._history_write_receipts,
                }), flush=True)
            except Exception:
                pass  # Best-effort diagnostics; re-raise original quota pause.
            raise
        finally:
            guard = getattr(self, "quota_guard", None)
            if isinstance(guard, HistoryQuotaGuard) and guard.snapshot is not None:
                daily, left, minute, minute_left, _ = guard.snapshot
                print(f"APIF last observed quota: daily_limit={daily} daily_remaining={left} "
                      f"minute_limit={minute} minute_remaining={minute_left} local_attempts={self.calls} "
                      f"status_refresh_attempts={guard.refresh_attempts}", flush=True)
            self._close_api_session()

    def _run(self):
        self._empty_detail_envelopes = {}
        self._window_pilot_call_ceiling = None
        max_teams = int(os.getenv('APIF_HISTORY_MAX_TEAMS', '16'))
        schedule_slot = os.getenv('APIF_HISTORY_SCHEDULE_SLOT', '')
        # Validate malformed scheduled config before any provider request.
        scoped_history_targets([], max_teams, schedule_slot)
        today = datetime.now(timezone.utc).date()
        upcoming, upcoming_seen, upcoming_conflicts = {}, {}, set()
        for d in range(3):
            try:
                target_day=(today + timedelta(days=d)).isoformat()
                response=self.api('/fixtures', {'date':target_day})
                for fx in response if isinstance(response,list) else ():
                    fid=_record_fixture_copy(fx,upcoming_seen,upcoming_conflicts)
                    if fid is None or _fixture_identity_reason(fx,statuses=("NS","TBD"),target_day=target_day):
                        continue
                    league=fx["league"]
                    if league["id"] in PRIORITY and _proof_positive_id(league.get("season")):
                        upcoming[fid]=fx
            except PlanLimitError as exc:
                # A date outside the plan window must not abort the whole import run.
                print('plan limit, skipping date +%d: %s' % (d, exc))
        fixtures=[fx for fid,fx in upcoming.items() if fid not in upcoming_conflicts]
        fixtures.sort(key=lambda f: (PRIORITY.index(f['league']['id']), f['fixture']['date']))
        # Round-robin leagues so a full PL schedule cannot starve other groups.
        grouped = {lid: [f for f in fixtures if f['league']['id'] == lid] for lid in PRIORITY}
        fixtures = [grouped[lid][i] for i in range(max((len(v) for v in grouped.values()), default=0))
                    for lid in PRIORITY if len(grouped[lid]) > i]
        targets, teams = [], set()
        upcoming_by_team = {}
        for fx in fixtures:
            for side in ('home', 'away'):
                tid = fx['teams'][side]['id']
                target=(tid,fx['league']['id'],fx['league']['season'])
                upcoming_by_team.setdefault(target,[]).append(fx)
                # The existing list request keys on team+league, not season.
                # Keep the ordered first exact target for a repeated competition,
                # but never discard that same native team's other competition.
                request_key=(tid,fx['league']['id'])
                if request_key not in teams:
                    targets.append(target)
                    teams.add(request_key)
        targets, omitted_targets, schedule_phase = scoped_history_targets(targets, max_teams, schedule_slot)
        player_history, corner_history, conflicts, history_seen = {}, {}, set(), {}
        team_windows={}
        extension_enabled=os.getenv("APIF_HISTORY_PLAYER_EXTENSION","0")=="1"
        window_pilot_requested=os.getenv("APIF_HISTORY_WINDOW_PILOT","0")=="1"
        # A split has not seen the other half's team histories. A fresh league
        # window could nominate a conflicting native fixture not present in the
        # selected team lists, so keep pilot discovery on full/unomitted scopes.
        window_pilot_scope_deferred=window_pilot_requested and bool(omitted_targets)
        window_pilot_enabled=window_pilot_requested and not window_pilot_scope_deferred
        for tid, lid, season in targets:
            if self.calls >= self.max_calls:
                break
            # 15 overall games cannot reliably establish 10/15 games at a venue.
            # Primary player window stays 15; optional bounded extension uses
            # positions 16-25 only after primary coverage markers are observed.
            recent = team_finished_history(
                self.api('/fixtures', {'team': tid, 'league': lid, 'last': 40, 'status': 'FT'}),
                tid, lid, today.isoformat(), history_seen, conflicts)
            if extension_enabled or window_pilot_enabled:
                team_windows[(tid,lid,season)]=recent
            for fx in recent[:15]:
                player_history[fx['fixture']['id']] = fx
            for fx in recent:
                fid = fx['fixture']['id']
                if fid in corner_history and corner_history[fid] != fx:
                    conflicts.add(fid)
                corner_history[fid] = fx
        # Keep full conflict inventory for the selected cohort; explicitly
        # withhold histories whose known opposing request is in the omitted
        # half of the old scheduled scope. No detail or storage for these.
        scope_deferred = omitted_opponent_fixture_ids(corner_history, omitted_targets)
        conflicts.update(scope_deferred)
        for fid in conflicts:
            player_history.pop(fid, None)
            corner_history.pop(fid, None)
        # Complete all recent team windows before older corner-only fixtures.
        history = dict(player_history)
        for fid, fx in corner_history.items():
            history.setdefault(fid, fx)
        # Prioritise complete team windows in target order, not random leagues.
        saved_players = saved_corners = player_calls = corner_calls = 0
        cache = getattr(self, "empty_cache", None)
        empty_deferred = {"players":0,"corners":0}
        def deferred(endpoint, fx, label):
            if cache is not None and cache.hit(endpoint, fx):
                empty_deferred[label] += 1
                return True
            return False
        player_budget_full = False
        reviewed_rows, existing_coverage_unknown, rejected_payloads = [], 0, 0
        rejection_sample, rejection_counts, invalid_measurement_counts = [], {}, {}
        capture_proof = os.getenv('APIF_CAPTURE_COMPACT_PROOF','0') == '1'
        capture_schema_unavailable = False
        max_rows = min(40000, int(os.getenv('APIF_HISTORY_MAX_PLAYER_ROWS', '2400')))
        primary_markers=set()
        extension_ids=[]
        extension_cached_excluded=set()
        extension_teams=extension_calls=extension_attempts=extension_inserted=extension_known=0
        primary_missing={"/fixtures/players":set(),"/fixtures/statistics":set()}
        observed_yield={}
        pilot_start=pilot_discovery=pilot_planned=pilot_players=pilot_corners=0
        def player_measurement_observed(rows):
            return all(any(row.get("is_home") is side and any(
                row.get(stat) is not None for stat in PLAYER_STATS) for row in rows)
                for side in (True,False))
        def note_yield(fx, endpoint):
            key=(fx["league"]["id"],fx["league"].get("season"),endpoint)
            if window_pilot_enabled:
                observed_yield[key]=observed_yield.get(key,0)+1
        def work_items():
            nonlocal extension_ids,extension_teams,pilot_start,pilot_discovery,pilot_planned
            for fid, fx in history.items():
                yield fid,fx,False,None
            # Use only spare capacity AFTER all normal player/corner work.
            if extension_enabled and not player_budget_full and saved_players<max_rows:
                extension_ids,extension_teams=bounded_player_extension(team_windows,upcoming_by_team,primary_markers,set(player_history),conflicts,
                    cache=cache, cache_excluded=extension_cached_excluded)
                for fid in extension_ids:
                    yield fid,history[fid],True,None
            if window_pilot_enabled and cache is not None and cache.path:
                if player_budget_full or saved_players>=max_rows:
                    primary_missing["/fixtures/players"].clear()
                if not any(primary_missing.values()) or not observed_yield or self.max_calls-self.calls<3:
                    return
                # Reconfirm existing capacity guard before optional discovery.
                self.capacity()
                pilot_start=self.calls
                self._window_pilot_call_ceiling=min(self.max_calls,pilot_start+WINDOW_PILOT_MAX_ATTEMPTS)
                details,by_identity,pilot_discovery=planned_window_pilot(
                    self,team_windows,fixtures,primary_missing,observed_yield,
                    set(history)|conflicts|set(history_seen),cache,datetime.now(timezone.utc))
                pilot_planned=len(details)
                for detail in details:
                    fx=by_identity[detail.identity]
                    yield detail.identity[0],fx,False,detail.endpoint
        for fid, fx, extended, pilot_endpoint in work_items():
            guard=getattr(self,"quota_guard",None)
            refresh_due=isinstance(guard,HistoryQuotaGuard) and guard.refresh_needed()
            if pilot_endpoint:
                # A pilot item has one data endpoint, plus one possible status.
                needed=2 if refresh_due else 1
                if (self.calls+needed>self.max_calls
                        or self.calls-pilot_start+needed>WINDOW_PILOT_MAX_ATTEMPTS):
                    break
            else:
                # Preserve the old two-slot paired-work precheck. If both
                # endpoints could be requested and a refresh is already due,
                # reserve its slot too. Later DB work can age a new snapshot:
                # cross-endpoint writes are not an atomic transaction.
                paired=(not extended and fid in player_history
                        and not player_budget_full and saved_players<max_rows)
                needed=3 if refresh_due and paired else 2
                if self.calls+needed>self.max_calls or (extended and extension_attempts+2>PLAYER_EXTENSION_MAX_ATTEMPTS):
                    break
            if ((not pilot_endpoint and (fid in player_history or extended)) or pilot_endpoint=="/fixtures/players") and not player_budget_full and saved_players < max_rows:
                fields='player_id' + (',' + ','.join(APIF_PROOF_FIELDS+('apif_observation_sha256',)) if capture_proof else '')
                try:
                    existing = self.rest('fplci_player_match', {'select':fields, 'match_id':'eq.apif:' + str(fid), 'limit':'1'})
                except requests.HTTPError as exc:
                    if not capture_proof or not compact_columns_missing(exc):
                        raise
                    # Existing cheap lookup doubles as schema check, no extra fetch.
                    # Never silently downgrade an explicitly enabled proof capture.
                    print('Compact proof columns unavailable; player inserts paused for run')
                    capture_schema_unavailable=True
                    player_budget_full=True
                    existing=[]
                if pilot_endpoint and not isinstance(existing,list):
                    continue  # unknown inventory is not absence
                if existing:
                    existing_coverage_unknown += 1
                    if extended:
                        extension_known += 1
                    if fid in player_history:
                        primary_markers.add(fid)
                if not existing and not capture_schema_unavailable and not deferred("/fixtures/players",fx,"players"):
                    reasons=[]; invalid={}
                    self._last_api_outcome = None
                    before_calls=self.calls
                    if pilot_endpoint:
                        payload = self.window_detail_payload(pilot_endpoint,fx)
                        pilot_players+=1
                    else:
                        payload = self.api('/fixtures/players', {'fixture':fid})
                    if extended:
                        extension_calls+=1
                        extension_attempts+=self.calls-before_calls
                    if cache is not None and self._last_api_outcome == 'explicit_empty':
                        cache.remember('/fixtures/players',fx)
                    if self._last_api_outcome in ("transport_budget_exhausted","transport_unavailable"):
                        reasons.append(self._last_api_outcome)
                        rows=[]
                    else:
                        rows = verified_fixture_player_rows(payload, fx, reasons, invalid)
                    if capture_proof and rows:
                        rows = compact_fixture_observations(rows, fx, today.isoformat())
                        if rows and not all(compact_receipt_valid(row) for row in rows):
                            rows = []
                    if pilot_endpoint and rows and not player_measurement_observed(rows):
                        rows=[]
                        reasons.append("window_pilot_no_bilateral_measurement")
                    if not rows:
                        rejected_payloads += 1
                        reason=reasons[0] if reasons else ("compact_receipt_invalid" if capture_proof else "unclassified")
                        rejection_counts[reason]=rejection_counts.get(reason,0)+1
                        if len(rejection_sample)<12:
                            rejection_sample.append({"fixture_id":fid,"league_id":fx["league"]["id"],
                                                     "reason":reason})
                    player_calls += 1
                    # Never truncate a match's roster; retry that match in a later run.
                    if rows:
                        for field,count in invalid.items():
                            invalid_measurement_counts[field]=invalid_measurement_counts.get(field,0)+count
                    if rows and saved_players + len(rows) <= max_rows:
                        inserted = self.save('fplci_player_match', rows, 'match_id,player_id')
                        saved_players += inserted
                        if extended:
                            extension_inserted+=inserted
                        if inserted == len(rows):
                            if not pilot_endpoint and player_measurement_observed(rows):
                                note_yield(fx,"/fixtures/players")
                            if fid in player_history:
                                primary_markers.add(fid)
                            reviewed_rows.extend(rows)
                        from netrattler_game_log_sync import to_log_row
                        logs = [to_log_row(r) for r in rows]
                        self.save('player_game_log', [r for r in logs if r], 'player_key,event_id')
                    elif rows:
                        player_budget_full = True
                    elif window_pilot_enabled and not extended and not pilot_endpoint and existing == []:
                        primary_missing["/fixtures/players"].add(fid)
            if extended or pilot_endpoint=="/fixtures/players":
                continue  # original corner work was already completed
            if self.calls >= self.max_calls:
                break
            existing = self.rest('netrattler_api_corner_history', {'select':'fixture_id', 'fixture_id':'eq.' + str(fid)})
            if pilot_endpoint and not isinstance(existing,list):
                continue  # unknown inventory is not absence
            if not existing and not deferred('/fixtures/statistics',fx,'corners'):
                self._last_api_outcome = None
                if pilot_endpoint:
                    payload=self.window_detail_payload(pilot_endpoint,fx)
                    pilot_corners+=1
                else:
                    payload=self.api('/fixtures/statistics', {'fixture':fid})
                row = corner_row(payload, fx)
                if cache is not None and self._last_api_outcome == 'explicit_empty':
                    cache.remember('/fixtures/statistics',fx)
                corner_calls += 1
                if row:
                    inserted=self.save('netrattler_api_corner_history', [row], 'fixture_id')
                    saved_corners+=inserted
                    if inserted==1 and not pilot_endpoint:
                        note_yield(fx,"/fixtures/statistics")
                elif window_pilot_enabled and not pilot_endpoint and existing == []:
                    primary_missing["/fixtures/statistics"].add(fid)
        report = dict(probe='apif_history', teams=len(targets), schedule_target_phase=schedule_phase,
                      omitted_opponent_fixtures_deferred=len(scope_deferred), available_history_fixtures=len(history),
                      available_player_fixtures=len(player_history), available_corner_fixtures=len(corner_history),
                      api_calls=self.calls, player_calls=player_calls, corner_calls=corner_calls,
                      window_pilot_enabled=window_pilot_enabled, window_pilot_scope_deferred=window_pilot_scope_deferred,
                      window_pilot_discovery_calls=pilot_discovery,
                      window_pilot_planned_details=pilot_planned, window_pilot_player_calls=pilot_players,
                      window_pilot_corner_calls=pilot_corners,
                      explicitly_empty_deferred=empty_deferred,
                      player_extension_enabled=extension_enabled,
                      player_extension_candidate_fixtures=len(extension_ids or ()),
                      player_extension_cached_candidates_excluded=len(extension_cached_excluded),
                      player_extension_existing_markers_skipped=extension_known,
                      player_extension_teams_with_incomplete_markers=extension_teams,
                      player_extension_provider_calls=extension_calls,
                      player_extension_actual_attempts=extension_attempts,
                      player_extension_inserted_rows=extension_inserted,
                      inserted_players=saved_players, inserted_corners=saved_corners,
                      before_mb=self.initial_mb, after_mb=self.capacity(), player_row_cap=max_rows,
                      existing_coverage_unknown=existing_coverage_unknown, rejected_squad_payloads=rejected_payloads,
                      rejected_squad_reason_counts=rejection_counts,
                      rejected_squad_examples=rejection_sample,
                      verified_squad_invalid_measurement_counts=invalid_measurement_counts,
                      newly_inserted_sample_at_least15_by_stat=observed_player_stat_coverage(reviewed_rows),
                      compact_capture_enabled=capture_proof,
                      compact_capture_schema_unavailable=capture_schema_unavailable,
                      inserted_valid_compact_observations=sum(compact_receipt_valid(r) for r in reviewed_rows) if capture_proof else 0)
        if cache is not None:
            cache.persist()
        report["empty_detail_envelopes"] = self._empty_detail_envelopes
        # Separate small record so a long list of rejected fixture samples cannot hide the cause.
        print(json.dumps({"probe":"apif_history_empty_detail","counts":self._empty_detail_envelopes}))
        print(json.dumps(report))
        return report


class CapacityPaused(RuntimeError):
    pass


if __name__ == '__main__':
    try:
        Importer().run()
    except HistoryQuotaPaused as e:
        print("PAUSED: APIF history quota guard:", e)
    except RuntimeError as e:
        # Geplante Pause (DB-Reserve oder Provider-Plan/Quota) ist kein Workflow-Fehler.
        if 'capacity reserve' in str(e) or 'provider error' in str(e):
            print('PAUSED:', e)
        else:
            raise
