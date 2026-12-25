"""Bounded API-Football history for upcoming teams. No Telegram, raw dumps or invented zeros."""
import os
import json
import hashlib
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
        self.max_calls = min(6000, int(os.getenv('APIF_HISTORY_MAX_CALLS', '2500')))
        self.ceiling = min(6000, float(os.getenv('APIF_HISTORY_MAX_MB', '6000')))
        self.initial_mb = self.capacity()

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

    def api(self, path, params):
        self._last_api_outcome = None
        if self.calls >= self.max_calls:
            raise RuntimeError('History API budget reached')
        r = None
        for attempt in range(2):
            if self.calls >= self.max_calls:
                self._last_api_outcome = "transport_budget_exhausted"
                return []  # a retry may not exceed the same actual request cap
            self.calls += 1
            try:
                r = requests.get(BASE + path, headers={'x-apisports-key': self.api_key}, params=params, timeout=25)
                break
            except (requests.exceptions.Timeout, requests.exceptions.ConnectionError):
                if attempt == 1:
                    print('API timeout, skipping call:', path)
                    self._last_api_outcome = "transport_unavailable"
                    return []
        result = checked_response(r)
        self._last_api_outcome = "provider_response"
        return result

    def rest(self, table, params):
        r = requests.get(self.sb + '/rest/v1/' + table, headers=self.h, params=params, timeout=30)
        r.raise_for_status()
        return r.json()

    def save(self, table, rows, conflict):
        if not rows:
            return 0
        self.capacity()
        r = requests.post(self.sb + '/rest/v1/' + table, params={'on_conflict': conflict},
                          headers={**self.h, 'Prefer': 'resolution=ignore-duplicates,return=representation'},
                          json=rows, timeout=40)
        r.raise_for_status()
        return len(r.json())

    def run(self):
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
        for fx in fixtures:
            for side in ('home', 'away'):
                tid = fx['teams'][side]['id']
                if tid not in teams:
                    targets.append((tid, fx['league']['id'], fx['league']['season']))
                    teams.add(tid)
        targets = targets[:min(200, int(os.getenv('APIF_HISTORY_MAX_TEAMS', '16')))]
        player_history, corner_history, conflicts, history_seen = {}, {}, set(), {}
        for tid, lid, season in targets:
            if self.calls >= self.max_calls:
                break
            # 15 overall games cannot reliably establish 10/15 games at a venue.
            # Expand corners only: keep the original 15-fixture player window.
            recent = team_finished_history(
                self.api('/fixtures', {'team': tid, 'league': lid, 'last': 40, 'status': 'FT'}),
                tid, lid, today.isoformat(), history_seen, conflicts)
            for fx in recent[:15]:
                player_history[fx['fixture']['id']] = fx
            for fx in recent:
                fid = fx['fixture']['id']
                if fid in corner_history and corner_history[fid] != fx:
                    conflicts.add(fid)
                corner_history[fid] = fx
        for fid in conflicts:
            player_history.pop(fid, None)
            corner_history.pop(fid, None)
        # Complete all recent team windows before older corner-only fixtures.
        history = dict(player_history)
        for fid, fx in corner_history.items():
            history.setdefault(fid, fx)
        # Prioritise complete team windows in target order, not random leagues.
        saved_players = saved_corners = player_calls = corner_calls = 0
        player_budget_full = False
        reviewed_rows, existing_coverage_unknown, rejected_payloads = [], 0, 0
        rejection_sample, rejection_counts, invalid_measurement_counts = [], {}, {}
        capture_proof = os.getenv('APIF_CAPTURE_COMPACT_PROOF','0') == '1'
        capture_schema_unavailable = False
        max_rows = min(40000, int(os.getenv('APIF_HISTORY_MAX_PLAYER_ROWS', '2400')))
        for fid, fx in history.items():
            if self.calls + 2 > self.max_calls:
                break
            if fid in player_history and not player_budget_full and saved_players < max_rows:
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
                if existing:
                    existing_coverage_unknown += 1
                if not existing and not capture_schema_unavailable:
                    reasons=[]; invalid={}
                    self._last_api_outcome = None
                    payload = self.api('/fixtures/players', {'fixture':fid})
                    if self._last_api_outcome in ("transport_budget_exhausted","transport_unavailable"):
                        reasons.append(self._last_api_outcome)
                        rows=[]
                    else:
                        rows = verified_fixture_player_rows(payload, fx, reasons, invalid)
                    if capture_proof and rows:
                        rows = compact_fixture_observations(rows, fx, today.isoformat())
                        if rows and not all(compact_receipt_valid(row) for row in rows):
                            rows = []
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
                        if inserted == len(rows):
                            reviewed_rows.extend(rows)
                        from netrattler_game_log_sync import to_log_row
                        logs = [to_log_row(r) for r in rows]
                        self.save('player_game_log', [r for r in logs if r], 'player_key,event_id')
                    elif rows:
                        player_budget_full = True
            if self.calls >= self.max_calls:
                break
            existing = self.rest('netrattler_api_corner_history', {'select':'fixture_id', 'fixture_id':'eq.' + str(fid)})
            if not existing:
                row = corner_row(self.api('/fixtures/statistics', {'fixture':fid}), fx)
                corner_calls += 1
                if row:
                    saved_corners += self.save('netrattler_api_corner_history', [row], 'fixture_id')
        report = dict(probe='apif_history', teams=len(targets), available_history_fixtures=len(history),
                      available_player_fixtures=len(player_history), available_corner_fixtures=len(corner_history),
                      api_calls=self.calls, player_calls=player_calls, corner_calls=corner_calls,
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
        print(json.dumps(report))
        return report


class CapacityPaused(RuntimeError):
    pass


if __name__ == '__main__':
    try:
        Importer().run()
    except RuntimeError as e:
        # Geplante Pause (DB-Reserve oder Provider-Plan/Quota) ist kein Workflow-Fehler.
        if 'capacity reserve' in str(e) or 'provider error' in str(e):
            print('PAUSED:', e)
        else:
            raise
