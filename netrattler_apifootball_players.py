"""API-Football free key: yesterday's finished matches -> player stats (fouls, fouls drawn, cards, shots).
1 request for the fixture list + up to MAX_REQ-1 player requests per run (Pro-Plan: 7500/Tag)."""
import os
import datetime as dt
import math
import re
import time
import requests
from netrattler_apif_response import checked_response

B = "https://v3.football.api-sports.io"
KEYS = [k.strip() for k in (os.getenv("API_FOOTBALL_KEYS") or "").replace("\n", ",").split(",") if k.strip()]
SB = (os.getenv("SUPABASE_URL") or "").rstrip("/")
SK = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY") or ""
MAX_REQ = int(os.getenv("APIF_MAX_REQ", "90"))
# priority: PL, LaLiga, Bundesliga, SerieA, Ligue1, UCL, UEL, ECL, NL, PT, Super Lig, CH, AT, BE
PRIORITY = [39, 140, 78, 135, 61, 2, 3, 848, 88, 94, 203, 207, 218, 144, 79, 40, 141, 136, 62]


def _i(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def _native_id(value):
    return type(value) is int and value > 0


def _daily_identity(fx, day):
    """Exact provider fixture identity for UTC day and regular-time finished games."""
    if not isinstance(fx, dict):
        return None
    f, league, teams = fx.get("fixture"), fx.get("league"), fx.get("teams")
    if not all(isinstance(x, dict) for x in (f, league, teams)):
        return None
    h, a = teams.get("home"), teams.get("away")
    status = f.get("status")
    if not all(isinstance(x, dict) for x in (h, a, status)) or status.get("short") != "FT":
        return None
    fid, lid, hid, aid = f.get("id"), league.get("id"), h.get("id"), a.get("id")
    if not all(_native_id(x) for x in (fid, lid, hid, aid)) or hid == aid:
        return None
    if any(not isinstance(team.get("name"), str) or not team["name"].strip() for team in (h, a)):
        return None
    try:
        kickoff = dt.datetime.fromisoformat(f["date"].replace("Z", "+00:00"))
        if kickoff.utcoffset() != dt.timedelta(0) or kickoff.date().isoformat() != day:
            return None
    except (KeyError, AttributeError, TypeError, ValueError):
        return None
    return fid, lid, kickoff.isoformat(), hid, aid, h["name"], a["name"]


def verified_daily_fixtures(payload, day):
    """Deduplicate exact native fixture copies; contradictory copies invalidate the ID."""
    accepted, conflicts = {}, set()
    for fx in payload if isinstance(payload, list) else []:
        f = fx.get("fixture") if isinstance(fx, dict) else None
        fid = f.get("id") if isinstance(f, dict) else None
        if not _native_id(fid):
            continue
        identity = _daily_identity(fx, day)
        if identity is None:
            conflicts.add(fid)
            continue
        if fid in accepted and accepted[fid][0] != identity:
            conflicts.add(fid)
        else:
            accepted[fid] = (identity, fx)
    return [fx for fid, (_, fx) in accepted.items() if fid not in conflicts]


def pick_fixtures(resp, known, limit):
    known_ids = {str(fid) for fid in known}
    ft = [x for x in resp if (x.get("fixture") or {}).get("status", {}).get("short") == "FT"
          and str(x["fixture"]["id"]) not in known_ids]
    def rank(x):
        lid = (x.get("league") or {}).get("id")
        return PRIORITY.index(lid) if lid in PRIORITY else len(PRIORITY)
    ft.sort(key=rank)
    return ft[:limit]


def _stat(v):
    from netrattler_apif_response import number
    return number(v)


def parse_players(resp, fx):
    rows = []
    fid = fx["fixture"]["id"]
    for t in resp or []:
        for p in t.get("players") or []:
            stats = p.get("statistics") or []
            if not isinstance(stats, list) or len(stats) != 1 or not isinstance(stats[0], dict):
                continue
            s = stats[0]
            g = s.get("games") or {}
            if not isinstance(g, dict):
                continue
            minutes = _stat(g.get("minutes"))
            if not minutes:
                continue
            rows.append({
                "fixture_id": fid, "player_id": p["player"]["id"], "player_name": p["player"].get("name"),
                "team": (t.get("team") or {}).get("name"), "league_id": (fx.get("league") or {}).get("id"),
                "match_date": (fx["fixture"].get("date") or "")[:10] or None,
                "minutes": minutes, "position": g.get("position"),
                "shots": _stat((s.get("shots") or {}).get("total")), "shots_on": _stat((s.get("shots") or {}).get("on")),
                "fouls_committed": _stat((s.get("fouls") or {}).get("committed")),
                "fouls_drawn": _stat((s.get("fouls") or {}).get("drawn")),
                "yellow": _stat((s.get("cards") or {}).get("yellow")), "red": _stat((s.get("cards") or {}).get("red")),
                "tackles": _stat((s.get("tackles") or {}).get("total")), "passes": _stat((s.get("passes") or {}).get("total")),
            })
    return rows


def verified_daily_player_rows(payload, fx, day, rejection=None):
    """Only import independently identified two-sided participation blocks.

    A missing metric on an observed positive-minute player remains unknown.
    A fixture with an incomplete/contradictory squad must not become known
    merely because a few rows could be parsed.
    """
    def reject(reason):
        if rejection is not None and not rejection:
            rejection.append(reason)
        return []

    if _daily_identity(fx, day) is None:
        return reject("fixture_identity")
    if not isinstance(payload, list):
        return reject("response_shape")
    if not payload:
        return reject("empty_response")
    if len(payload) != 2:
        return reject("team_block_count")
    expected = {fx["teams"][side]["id"]: fx["teams"][side]["name"] for side in ("home", "away")}
    seen_teams, seen_players, normalized = set(), set(), []
    # Only known numeric fields used by parse_players; invalid/missing values
    # are not rendered as zero. Positive cells with unknown participation
    # contradict the absence of positive-minute evidence.
    groups = {"shots": ("total", "on"), "fouls": ("committed", "drawn"),
              "cards": ("yellow", "red"), "tackles": ("total",), "passes": ("total",)}
    for block in payload:
        if not isinstance(block, dict) or not isinstance(block.get("team"), dict):
            return reject("team_block_shape")
        tid = block["team"].get("id")
        players = block.get("players")
        if not _native_id(tid) or tid not in expected or tid in seen_teams:
            return reject("team_identity")
        if not isinstance(players, list):
            return reject("player_block_shape")
        seen_teams.add(tid)
        played = []
        for p in players:
            if not isinstance(p, dict) or not isinstance(p.get("player"), dict):
                return reject("player_row_shape")
            person, stats = p["player"], p.get("statistics")
            pid, name = person.get("id"), person.get("name")
            if (not _native_id(pid) or pid in seen_players
                    or not isinstance(name, str) or not name.strip()
                    or not isinstance(stats, list) or len(stats) != 1 or not isinstance(stats[0], dict)):
                return reject("player_identity_or_statistics_shape")
            seen_players.add(pid)
            s, g = stats[0], stats[0].get("games")
            if not isinstance(g, dict) or "minutes" not in g:
                return reject("participation_missing")
            raw_minutes = g["minutes"]
            minutes = _stat(raw_minutes)
            if raw_minutes is not None and minutes is None:
                return reject("participation_invalid")
            for group, fields in groups.items():
                metric = s.get(group)
                if metric is not None and not isinstance(metric, dict):
                    return reject("metric_group_shape")
                if not minutes and metric and any((_stat(metric.get(f)) or 0) > 0 for f in fields):
                    return reject("participation_stat_conflict")
            if minutes:
                played.append(p)
        if len(played) < 11:
            return reject("positive_minutes_below_eleven")
        # Bind the team name to the exact native fixture ID, never use a
        # missing or conflicting display name from the player block.
        normalized.append({"team": {"id": tid, "name": expected[tid]}, "players": played})
    if seen_teams != set(expected):
        return reject("team_identity")
    rows = parse_players(normalized, fx)
    return rows if len(rows) == sum(len(block["players"]) for block in normalized) else reject("normalized_row_count")


def post_with_retry(url, rows, headers, tries=4, pause=3.0):
    """POST mit Wiederholung bei 5xx/Netzfehlern (Supabase 503 ist meist kurzzeitig)."""
    import time
    last = None
    for i in range(tries):
        try:
            p = requests.post(url, json=rows, timeout=30, headers=headers)
            if p.status_code < 500:
                return p
            try:
                if p.json().get("code") == "53100":
                    return p  # hard capacity stop is not a transient 5xx
            except (AttributeError, TypeError, ValueError):
                pass
            last = p
        except requests.RequestException as e:
            last = e
        time.sleep(pause * (i + 1))
    if isinstance(last, requests.Response):
        return last
    raise last


def get_with_retry(url, headers, tries=4, pause=3.0):
    """GET mit Wiederholung bei 5xx/Netzfehlern (Supabase 503 ist meist kurzzeitig)."""
    import time
    last = None
    for i in range(tries):
        try:
            g = requests.get(url, timeout=20, headers=headers)
            if g.status_code < 500:
                return g
            last = g
        except requests.RequestException as e:
            last = e
        time.sleep(pause * (i + 1))
    if isinstance(last, requests.Response):
        return last
    raise last


def _sb(h=None):
    return {"apikey": SK, "Authorization": f"Bearer {SK}", "Content-Type": "application/json", **(h or {})}


# DB metadata confirms bigint NOT NULL PRIMARY KEY(fixture_id, player_id).
# Never infer an absence from one capped PostgREST page.
MARKER_CHUNK = 100
MARKER_PAGE = 1000
MARKER_MAX_PAGES = 128
MARKER_MAX_SECONDS = 180


class MarkerInventoryError(RuntimeError):
    pass


def _marker_id(value):
    if type(value) is int and value > 0:
        return value
    if isinstance(value, str) and value.isascii() and value.isdecimal() and int(value) > 0:
        return int(value)
    raise MarkerInventoryError("invalid existing-marker identity")


def fetch_known_fixture_ids(ids):
    """Bounded, deterministic, minimal existing-marker scan; never returns a partial inventory."""
    candidates = sorted({_marker_id(i) for i in ids})
    if not candidates:
        return set()
    known = set()
    pages = 0
    deadline = time.monotonic() + MARKER_MAX_SECONDS
    for i in range(0, len(candidates), MARKER_CHUNK):
        chunk = candidates[i:i + MARKER_CHUNK]
        wanted = set(chunk)
        offset, previous = 0, None
        reported_total = None
        while True:
            remaining = deadline - time.monotonic()
            if pages >= MARKER_MAX_PAGES or remaining <= 0:
                raise MarkerInventoryError("existing-marker lookup cap reached; refusing partial inventory")
            pages += 1
            try:
                resp = requests.get(f"{SB}/rest/v1/apif_player_match", headers=_sb(), params={
                    "select": "fixture_id,player_id",
                    "fixture_id": "in.(" + ",".join(map(str, chunk)) + ")",
                    "order": "fixture_id.asc,player_id.asc", "limit": MARKER_PAGE, "offset": offset,
                }, timeout=min(20, remaining))
            except requests.RequestException:
                raise MarkerInventoryError("existing-marker request failed; refusing partial inventory") from None
            if resp.status_code not in (200, 206):
                raise MarkerInventoryError(f"existing-marker HTTP {resp.status_code}; refusing partial inventory")
            try:
                rows = resp.json()
            except ValueError:
                raise MarkerInventoryError("existing-marker response is not JSON") from None
            if not isinstance(rows, list) or len(rows) > MARKER_PAGE:
                raise MarkerInventoryError("invalid existing-marker page")
            content_range = resp.headers.get("Content-Range")
            if content_range:
                m = re.fullmatch(r"(\d+)-(\d+)/(\d+|\*)", content_range)
                empty = re.fullmatch(r"\*/(\d+|\*)", content_range)
                if rows:
                    if not m or int(m[1]) != offset or int(m[2]) != offset + len(rows) - 1:
                        raise MarkerInventoryError("existing-marker Content-Range contradicts page")
                    total = m[3]
                else:
                    if not empty:
                        raise MarkerInventoryError("invalid empty existing-marker Content-Range")
                    total = empty[1]
                if total != "*":
                    n = int(total)
                    if reported_total is not None and n != reported_total:
                        raise MarkerInventoryError("existing-marker total changed during scan")
                    reported_total = n
                    if (rows and offset + len(rows) > n) or (not rows and offset < n):
                        raise MarkerInventoryError("existing-marker total contradicts page")
            for row in rows:
                if not isinstance(row, dict):
                    raise MarkerInventoryError("invalid existing-marker row")
                key = (_marker_id(row.get("fixture_id")), _marker_id(row.get("player_id")))
                if key[0] not in wanted or previous is not None and key <= previous:
                    raise MarkerInventoryError("foreign or repeated/out-of-order existing-marker key")
                previous = key
                known.add(key[0])
            offset += len(rows)
            # A partial HTTP response with an unknown total and a short, nonempty page
            # is not proof of exhaustion (e.g. a lower server max-row cap).
            short_complete = (len(rows) < MARKER_PAGE and (reported_total is None or offset >= reported_total)
                              and (resp.status_code != 206 or reported_total is not None or not rows))
            if short_complete:
                break
            if not rows:
                raise MarkerInventoryError("existing-marker page ended early")
    return known


def is_rate_limited(e):
    """Minutenlimit: Provider-Fehler 'rateLimit' oder nackter HTTP 429."""
    m = str(e)
    return "rateLimit" in m or "HTTP 429" in m


def is_quota_exhausted(e):
    """Tageskontingent des Plans aufgebraucht (Provider-Fehlerfeld 'requests'): kein Code-Fehler,
    der naechste Lauf nach Kontingent-Reset holt den Rest nach. Kein Umgehen per Key-Wechsel."""
    return "fields: requests" in str(e)


def is_suspended(e):
    """Anbieter hat das Konto gesperrt: nur der Kontoinhaber kann das klaeren. Kein Key-Wechsel."""
    return "account suspended" in str(e)


def report_suspended():
    """Sichtbar vermerken (Actions-Warnung + netrattler_card_diag) statt taeglich rot ohne Aktion."""
    print("::warning::API-Football account suspended - player import skipped (rows=0); check provider dashboard")
    try:
        requests.post(f"{SB}/rest/v1/netrattler_card_diag", headers=_sb({"Prefer": "return=minimal"}), timeout=20,
                      json={"info": {"probe": "apif_players", "skipped": "account_suspended", "rows": 0}})
    except requests.RequestException as exc:
        print(f"diag not saved: {type(exc).__name__}")


def fetch_players(H, fixture_id, wait=65, budget=None, rejection=None):
    """Spielerdaten holen; bei rateLimit (Minutenkontingent) einmal warten und wiederholen."""
    import time
    for attempt in (0, 1):
        if budget is not None:
            if budget[0] <= 0:
                raise RuntimeError("API-Football configured request budget exhausted")
            budget[0] -= 1
        r = requests.get(B + "/fixtures/players", headers=H, params={"fixture": fixture_id}, timeout=30)
        try:
            rows = checked_response(r)
            body = r.json()  # same response; no extra request
            params = body.get("parameters")
            if isinstance(params, dict) and "fixture" in params:
                echoed = params["fixture"]
                if isinstance(echoed, bool) or str(echoed) != str(fixture_id):
                    if rejection is not None:
                        rejection.append("envelope_fixture_mismatch")
                    return []
            if "results" in body and (isinstance(body["results"], bool) or str(body["results"]) != str(len(rows))):
                if rejection is not None:
                    rejection.append("envelope_result_count_mismatch")
                return []
            return rows
        except RuntimeError as e:
            if attempt == 0 and is_rate_limited(e) and (budget is None or budget[0] > 0):
                time.sleep(wait)
                continue
            raise


BULK_PAUSE_MB = 6000.0  # Pro-Tarif; hart begrenzt der DB-Trigger netrattler_bulk_capacity_guard


def db_paused():
    """Fail closed on denied/unknown capacity; only explicit missing legacy RPC falls back to DB trigger."""
    try:
        r = requests.post(f"{SB}/rest/v1/rpc/db_size_mb", headers=_sb(), json={}, timeout=30)
        if r.status_code == 404:
            # Compatibility only for an explicitly missing function. A generic
            # 404/denial must not authorize paid provider requests.
            data = r.json()
            if isinstance(data, dict) and data.get("code") in ("PGRST202", "42883"):
                print("::warning::capacity RPC missing; using existing DB bulk trigger fallback")
                return False
        if r.status_code != 200:
            print(f"::warning::CAPACITY_PAUSED: capacity RPC HTTP {r.status_code}")
            return True
        data = r.json()
        value = data.get("mb") if isinstance(data, dict) else None
        if isinstance(value, bool):
            raise ValueError("invalid capacity value")
        mb = float(value)
        if not math.isfinite(mb) or mb < 0:
            raise ValueError("invalid capacity value")
        if mb >= BULK_PAUSE_MB:
            print(f"::warning::CAPACITY_PAUSED: DB >= {BULK_PAUSE_MB:.0f} MB")
            return True
        return False
    except Exception:
        print("::warning::CAPACITY_PAUSED: capacity RPC unavailable or malformed")
        return True

# Repair only recent stored observations, never create rows or infer shots from SOT.
SHOT_REPAIR_FIXTURES = 5
SHOT_REPAIR_ROWS = 50
SHOT_REPAIR_SCAN = 150
SHOT_REPAIR_SECONDS = 90
SHOT_REPAIR_FIELDS = "fixture_id,player_id,league_id,match_date,team,minutes,shots_on,shots"


class ShotRepairStop(RuntimeError):
    """Only owned, bounded reason strings; no exception payloads."""


def _repair_http_reason(stage, status):
    # Only a real numeric HTTP status is safe to include in diagnostics.
    return f"shots {stage} HTTP {status}" if type(status) is int and 100 <= status <= 599 else f"shots {stage} invalid HTTP status"


def _repair_timeout(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ShotRepairStop("shots repair time cap reached")
    return min(20, remaining)


def _shot_identity(row):
    """Exact native key and corroborating stored game/team/participation."""
    if not isinstance(row, dict) or not all(_native_id(row.get(k)) for k in ("fixture_id", "player_id", "league_id", "minutes")):
        return None
    day, team, sot = row.get("match_date"), row.get("team"), row.get("shots_on")
    if not isinstance(day, str) or not isinstance(team, str) or not team.strip() or type(sot) is not int or sot < 0:
        return None
    try:
        if dt.date.fromisoformat(day).isoformat() != day:
            return None
    except ValueError:
        return None
    return (row["fixture_id"], row["player_id"], row["league_id"], day, team, row["minutes"], sot)


def _repair_provider(H, path, params, budget, deadline):
    if budget[0] <= 0:
        raise ShotRepairStop("API-Football configured request budget exhausted")
    timeout = _repair_timeout(deadline)
    budget[0] -= 1
    r = requests.get(B + path, headers=H, params=params, timeout=timeout)
    try:
        rows = checked_response(r)
    except RuntimeError:
        # Provider error fields may contain arbitrary text; log only an owned code.
        raise ShotRepairStop("provider response rejected") from None
    body = r.json()
    echoed = body.get("parameters")
    # Unlike ordinary ingest, historical correction requires the exact query
    # ID echoed by the provider. Reject truncated/malformed replies.
    key = "id" if path == "/fixtures" else "fixture"
    result_count = body.get("results")
    paging = body.get("paging")
    if (not isinstance(echoed, dict) or isinstance(echoed.get(key), bool)
            or str(echoed.get(key)) != str(params[key])
            or type(result_count) is not int or result_count != len(rows)
            or not isinstance(paging, dict) or type(paging.get("current")) is not int
            or type(paging.get("total")) is not int or paging["current"] != 1 or paging["total"] != 1):
        return []
    return rows


def repair_scan_windows(today):
    """Rotate the first day daily; wrap around without an unbounded scan."""
    lower = today - dt.timedelta(days=14)
    upper = today - dt.timedelta(days=1)
    pivot = lower + dt.timedelta(days=today.toordinal() % 14)
    windows = [(pivot.isoformat(), upper.isoformat())]
    if pivot > lower:
        windows.append((lower.isoformat(), (pivot - dt.timedelta(days=1)).isoformat()))
    return windows


def repair_recent_shots(H, today, budget):
    """At most 5 exact fixtures / 50 NULL-only PATCHes using spare daily quota."""
    if budget[0] < 2:
        return 0
    deadline = time.monotonic() + SHOT_REPAIR_SECONDS
    # Bounded recent window; no complete-history scan. A missing value remains
    # unknown if the source does not explicitly supply it on this cycle.
    url = f"{SB}/rest/v1/apif_player_match"
    fixed = 0
    attempted = 0
    try:
        groups, seen = {}, set()
        for lower, upper in repair_scan_windows(today):
            remaining = SHOT_REPAIR_SCAN - len(seen)
            if remaining <= 0 or len(groups) >= SHOT_REPAIR_FIXTURES:
                break
            response = requests.get(url, headers=_sb(), timeout=_repair_timeout(deadline), params={
                "select": SHOT_REPAIR_FIELDS, "shots": "is.null", "minutes": "gt.0", "shots_on": "gte.0",
                "and": f"(match_date.gte.{lower},match_date.lte.{upper})",
                "order": "match_date.asc,fixture_id.asc,player_id.asc", "limit": remaining,
            })
            if response.status_code not in (200, 206):
                raise ShotRepairStop(_repair_http_reason("candidate", response.status_code))
            rows = response.json()
            if not isinstance(rows, list) or len(rows) > remaining:
                raise ShotRepairStop("invalid shots repair candidate page")
            for row in rows:
                identity = _shot_identity(row)
                if identity is None or "shots" not in row or row["shots"] is not None or not lower <= identity[3] <= upper:
                    raise ShotRepairStop("invalid shots repair candidate identity")
                if identity[:2] in seen:
                    raise ShotRepairStop("duplicate shots repair candidate identity")
                seen.add(identity[:2])
                groups.setdefault(identity[0], []).append(row)
        for fid, candidates in list(groups.items())[:SHOT_REPAIR_FIXTURES]:
            if budget[0] < 2 or attempted >= SHOT_REPAIR_ROWS:
                break
            anchor = _shot_identity(candidates[0])
            if any(_shot_identity(row)[2:4] != anchor[2:4] for row in candidates):
                continue
            fixtures = _repair_provider(H, "/fixtures", {"id": fid, "timezone": "UTC"}, budget, deadline)
            if len(fixtures) != 1:
                continue
            fx = fixtures[0]
            identity = _daily_identity(fx, anchor[3])
            if identity is None or identity[:2] != (fid, anchor[2]):
                continue
            blocks = _repair_provider(H, "/fixtures/players", {"fixture": fid}, budget, deadline)
            verified = verified_daily_player_rows(blocks, fx, anchor[3])
            by_player = {r["player_id"]: r for r in verified}
            for row in candidates:
                if attempted >= SHOT_REPAIR_ROWS:
                    break
                key = _shot_identity(row)
                provider = by_player.get(row["player_id"])
                if (_shot_identity(provider) != key or provider is None
                        or type(provider.get("shots")) is not int or provider["shots"] < key[6]):
                    continue
                value = provider["shots"]
                # Atomic predicate preserves any intervening measured value
                # and rejects changed identity; only the one missing cell is written.
                filters = {k: f"eq.{row[k]}" for k in
                           ("fixture_id", "player_id", "league_id", "match_date", "team", "minutes", "shots_on")}
                filters.update({"shots": "is.null", "select": SHOT_REPAIR_FIELDS})
                attempted += 1
                result = requests.patch(url, headers=_sb({"Prefer": "return=representation"}),
                                        params=filters, json={"shots": value}, timeout=_repair_timeout(deadline))
                if result.status_code != 200:
                    raise ShotRepairStop(_repair_http_reason("PATCH", result.status_code))
                actual = result.json()
                if actual == []:
                    continue  # concurrent correction or changed predicate: never retry
                if (not isinstance(actual, list) or len(actual) != 1
                        or _shot_identity(actual[0]) != key
                        or type(actual[0].get("shots")) is not int or actual[0]["shots"] != value):
                    raise ShotRepairStop("shots repair PATCH readback ambiguous; no retry")
                fixed += 1
    except (RuntimeError, ValueError, TypeError, KeyError, IndexError, requests.RequestException) as e:
        # Do not leak URLs, response bodies, or credentials; do not retry.
        reason = str(e) if isinstance(e, ShotRepairStop) else "transport or malformed response"
        print(f"::warning::shots repair stopped after {fixed} confirmed updates ({reason}); no retry")
    print(f"recent shots repair: {fixed} NULL-only updates confirmed by returned rows, {attempted} PATCH attempts; unobserved values remain unknown")
    return fixed


_DIAG_MAX_GROUPS = 25
_DIAG_OUTCOMES = ("valid", "empty_response", "player_identity_or_statistics_shape", "other", "not_completed")


def _league_season_key(fx):
    """Diagnostics only: exact numeric league and season, no inferred coverage."""
    league = fx.get("league") if isinstance(fx, dict) else None
    lid = league.get("id") if isinstance(league, dict) else None
    season = league.get("season") if isinstance(league, dict) else None
    return (lid if _native_id(lid) else "unknown",
            season if type(season) is int and 1900 <= season <= 2100 else "unknown")


def _league_season_outcome(rows, rejection):
    if rows:
        return "valid"
    reason = rejection[0] if rejection else None
    return reason if reason in ("empty_response", "player_identity_or_statistics_shape") else "other"


def league_season_diagnostic_lines(counts, max_groups=_DIAG_MAX_GROUPS):
    def order(item):
        (lid, season), c = item
        return (-c["selected"], lid == "unknown", lid if lid != "unknown" else 0,
                season == "unknown", season if season != "unknown" else 0)
    items = sorted(counts.items(), key=order)
    lines = []
    for (lid, season), c in items[:max_groups]:
        lines.append(f"daily player outcome league={lid} season={season} selected={c['selected']} "
                     + " ".join(f"{k}={c[k]}" for k in _DIAG_OUTCOMES))
    if len(items) > max_groups:
        rest = items[max_groups:]
        lines.append(f"daily player outcome omitted_groups={len(rest)} "
                     + " ".join(f"{k}={sum(c[k] for _, c in rest)}"
                                for k in ("selected",) + _DIAG_OUTCOMES))
    return lines


def run():
    if not (KEYS and SB and SK):
        raise RuntimeError("API-Football player import configuration missing")
    if db_paused():
        print("PAUSED: DB capacity/permission guard, player import skipped (no provider calls)")
        return 0
    H = {"x-apisports-key": KEYS[0]}
    if MAX_REQ <= 0:
        return 0
    budget = [MAX_REQ - 1]  # fixture list request
    today = dt.datetime.now(dt.timezone.utc).date()
    d = (today - dt.timedelta(days=1)).isoformat()
    try:
        resp = checked_response(requests.get(B + "/fixtures", headers=H, params={"date": d, "timezone": "UTC"}, timeout=30))
    except RuntimeError as e:
        if is_quota_exhausted(e):
            print("QUOTA: API-Football-Tageskontingent erschoepft, Spieler-Import ausgesetzt (rows=0)")
            return 0
        if is_suspended(e):
            report_suspended()
            return 0
        raise RuntimeError("API-Football fixture-list response rejected") from None
    candidates = verified_daily_fixtures(resp, d)
    ids = [x["fixture"]["id"] for x in candidates]
    known = fetch_known_fixture_ids(ids)
    saved = 0
    partial = 0
    rejection_counts = {}
    selected = pick_fixtures(candidates, known, budget[0])
    # Local observations only; no additional data reads or request decisions.
    outcome_counts = {}
    for fx in selected:
        c = outcome_counts.setdefault(_league_season_key(fx), dict.fromkeys(("selected",) + _DIAG_OUTCOMES, 0))
        c["selected"] += 1
        c["not_completed"] += 1
    provider_stopped = False
    print(f"daily eligible fixtures={len(candidates)} selected={len(selected)} existing_markers={len(known)}; existing fixture IDs are skipped, historical completeness unverified")
    for fx in selected:
        if budget[0] <= 0:
            provider_stopped = True
            break
        try:
            rejection = []
            rows = verified_daily_player_rows(
                fetch_players(H, fx["fixture"]["id"], budget=budget, rejection=rejection),
                fx, d, rejection=rejection)
        except RuntimeError as e:
            if is_rate_limited(e):
                # Minutenlimit trotz Wartezeit: bereits gespeicherte Spiele bleiben, Rest folgt im naechsten Lauf.
                print(f"rate limit, stop early with rows={saved}")
                provider_stopped = True
                break
            if is_quota_exhausted(e):
                print(f"QUOTA: API-Football-Tageskontingent erschoepft, stop early with rows={saved}")
                provider_stopped = True
                break
            raise RuntimeError("API-Football player response rejected") from None
        c = outcome_counts[_league_season_key(fx)]
        c["not_completed"] -= 1
        c[_league_season_outcome(rows, rejection)] += 1
        if not rows:
            partial += 1
            reason = rejection[0] if rejection else "unclassified"
            rejection_counts[reason] = rejection_counts.get(reason, 0) + 1
            print(f"::warning::API-Football fixture {fx['fixture']['id']} incomplete or invalid player blocks; not written; reason={reason}")
        if rows:
            p = post_with_retry(f"{SB}/rest/v1/apif_player_match", rows,
                                _sb({"Prefer": "resolution=ignore-duplicates,return=minimal"}))
            p.raise_for_status()
            saved += len(rows)
    if not provider_stopped and os.getenv("APIF_REPAIR_RECENT_SHOTS") == "1":
        repair_recent_shots(H, today, budget)
    print("daily player block rejection counts:", " ".join(
        f"{reason}={count}" for reason, count in sorted(rejection_counts.items())) or "none")
    for line in league_season_diagnostic_lines(outcome_counts):
        print(line)
    if selected and saved == 0:
        print("::warning::Daily player import observed zero valid rows; data availability not verified")
    print("rows", saved, "submitted and acknowledged (not independently counted inserts); partial_or_invalid_fixtures", partial)
    return saved


if __name__ == "__main__":
    run()
