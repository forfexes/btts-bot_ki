"""SportAPI.ai daily collector (at most 1 fixture-list + 2 detail calls per match).
Finished matches of yesterday: team stats and selected match events, stored in sapiai_match.
Only complete, successful detail responses are eligible for the insert-only batch."""
import math
import os
import datetime as dt
import requests

B = "https://sportapi.ai/api"
KEY = os.getenv("SPORTAPI_AI_KEY", "").strip()
SB = (os.getenv("SUPABASE_URL") or "").rstrip("/")
SK = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY") or ""
MAX_MATCHES = int(os.getenv("SAPIAI_MAX_MATCHES", "55"))  # 2 requests per match


class CollectorError(RuntimeError):
    """The run could not establish the source or database response."""


class HTTPFailure(CollectorError):
    def __init__(self, stage, status):
        self.status = status
        super().__init__(f"{stage}: HTTP {status}")


def _num(v):
    if type(v) not in (int, float, str):
        return None
    try:
        n = v if type(v) in (int, float) else (float(v) if "." in v else int(v))
        return n if isinstance(n, int) or math.isfinite(n) else None
    except (TypeError, ValueError, OverflowError):
        return None


def parse_stats(data):
    """Both sides must contain at least one measured numeric stat; zero is valid."""
    if not isinstance(data, dict):
        return None
    result = {}
    for side in ("home", "away"):
        values = data.get(side)
        if not isinstance(values, dict):
            return None
        result[side] = {k: n for k, v in values.items() if (n := _num(v)) is not None}
        if not result[side]:
            return None
    return result


CORE_COUNTS = {"shots", "shots_on_target", "shots_off_target", "fouls", "tackles",
               "yellow_cards", "saves", "total_passes"}
CORE_PERCENTAGES = {"pass_accuracy", "tackle_success"}


def _complete_stats(data):
    if data is None:
        return False
    for side in ("home", "away"):
        measured = data[side]
        if not (CORE_COUNTS | CORE_PERCENTAGES).issubset(measured):
            return False
        if any(measured[k] < 0 or (type(measured[k]) is float and not measured[k].is_integer())
               for k in CORE_COUNTS):
            return False
        if any(not 0 <= measured[k] <= 100 for k in CORE_PERCENTAGES):
            return False
    return True


def parse_events(data):
    """An explicit empty list is valid, a missing/malformed list is not."""
    if not isinstance(data, list):
        return None
    if any(not isinstance(e, dict) or not isinstance(e.get("event_type"), str)
           or not e["event_type"] for e in data):
        return None
    keep = {"goal", "assist", "yellow_card", "red_card"}
    return [{"minute": e.get("minute"), "type": e.get("event_type"), "player": e.get("player_name"), "side": e.get("team_side")}
            for e in data if e["event_type"] in keep]


def _valid_id(value):
    return (type(value) is int and value > 0) or (
        type(value) is str and 0 < len(value) <= 30 and value.isascii()
        and value.isdigit() and not value.startswith("0"))


def _score(value):
    if type(value) is int and value >= 0:
        return value
    if type(value) is str and 0 < len(value) <= 9 and value.isascii() and value.isdigit():
        return int(value)
    return None


def _fixture_teams(m):
    home, away = m.get("home_team"), m.get("away_team")
    if (not isinstance(home, str) or not isinstance(away, str) or
            not home.strip() or not away.strip() or home.strip().casefold() == away.strip().casefold()):
        return None
    return home.strip(), away.strip()


def _identity(m):
    return (_fixture_teams(m), _score(m.get("home_score")), _score(m.get("away_score")),
            m.get("home_id"), m.get("away_id"))


def pick_finished(fixtures, known, limit):
    out = []
    seen = set(known)
    for m in fixtures:
        if m.get("status") == "FT" and _valid_id(m.get("id")) and str(m["id"]) not in seen:
            out.append(m)
            seen.add(str(m["id"]))
    return out[:max(0, limit)]


def _h():
    return {"X-Api-Key": KEY, "Accept": "application/json"}


def _sb():
    return {"apikey": SK, "Authorization": f"Bearer {SK}", "Content-Type": "application/json"}


def _get_json(url, headers, timeout, stage):
    try:
        response = requests.get(url, headers=headers, timeout=timeout)
    except requests.RequestException:
        raise CollectorError(f"{stage}: request failed") from None
    if not 200 <= response.status_code < 300:
        raise HTTPFailure(stage, response.status_code)
    try:
        return response.json()
    except ValueError:
        raise CollectorError(f"{stage}: invalid JSON") from None


def _source_data(url, stage, *, fixture_id=None, day=None, stats=False):
    payload = _get_json(url, _h(), 30, stage)
    if not isinstance(payload, dict) or payload.get("success") is not True:
        raise CollectorError(f"{stage}: unsuccessful or malformed source response")
    if fixture_id is not None and (not _valid_id(payload.get("fixture_id")) or
                                   str(payload["fixture_id"]) != str(fixture_id)):
        raise CollectorError(f"{stage}: fixture ID mismatch")
    if day is not None and "date" in payload and payload["date"] != day:
        raise CollectorError(f"{stage}: fixture date mismatch")
    if stats:
        if payload.get("available") is False:
            return None
        if payload.get("available") is not True:
            raise CollectorError(f"{stage}: missing availability flag")
    if "data" not in payload:
        raise CollectorError(f"{stage}: missing data")
    return payload["data"]


def _fatal_detail(error):
    # Stop immediately on blocked credentials, payment, or exhausted quota.
    return isinstance(error, HTTPFailure) and error.status in (401, 402, 403, 429)


def _save_rows(rows):
    if not rows:
        return 0
    try:
        response = requests.post(f"{SB}/rest/v1/sapiai_match", json=rows, timeout=40,
                                 headers={**_sb(), "Prefer": "resolution=ignore-duplicates,return=minimal"})
    except requests.RequestException:
        raise CollectorError("database insert: request failed (write result unknown)") from None
    if not 200 <= response.status_code < 300:
        raise HTTPFailure("database insert", response.status_code)
    # ignore-duplicates can accept fewer rows than submitted. Do not claim insert count.
    print("database accepted batch:", len(rows), "submitted rows")
    return len(rows)


def run():
    if not (KEY and SB and SK):
        raise CollectorError("missing secrets")
    day = (dt.date.today() - dt.timedelta(days=1)).isoformat()
    fx = _source_data(f"{B}/fixtures/date/{day}", "fixture list", day=day)
    if not isinstance(fx, list) or any(not isinstance(m, dict) for m in fx):
        raise CollectorError("fixture list: expected a list of fixture objects")
    # A failed/malformed known-ID lookup must never turn every match into a candidate.
    finished = [m for m in fx if m.get("status") == "FT"]
    if any("date" in m and m["date"] != day for m in finished):
        raise CollectorError("fixture list: mismatched finished fixture date")
    if any(not _valid_id(m.get("id")) for m in finished):
        raise CollectorError("fixture list: invalid finished fixture ID")
    identities = {}
    for m in finished:
        fixture_id = str(m["id"])
        identity = _identity(m)
        if fixture_id in identities and identities[fixture_id] != identity:
            raise CollectorError("fixture list: conflicting duplicate fixture IDs")
        identities[fixture_id] = identity
    ids = sorted(identities)
    if not ids:
        print("no finished fixtures")
        return 0
    known_rows = _get_json(f"{SB}/rest/v1/sapiai_match?select=fixture_id&fixture_id=in.({','.join(ids)})",
                           _sb(), 20, "database known-ID lookup")
    if (not isinstance(known_rows, list) or
            any(not isinstance(x, dict) or not _valid_id(x.get("fixture_id")) for x in known_rows)):
        raise CollectorError("database known-ID lookup: invalid response")
    known = {str(x["fixture_id"]) for x in known_rows}
    if not known.issubset(ids):
        raise CollectorError("database known-ID lookup: unexpected fixture IDs")
    rows = []
    unavailable = 0
    failed = 0
    for m in pick_finished(finished, known, MAX_MATCHES):
        home_score, away_score = _score(m.get("home_score")), _score(m.get("away_score"))
        if home_score is None or away_score is None or _fixture_teams(m) is None:
            unavailable += 1
            continue
        try:
            stats = parse_stats(_source_data(f"{B}/fixtures/{m['id']}/stats", "fixture stats", fixture_id=m["id"], stats=True))
            if not _complete_stats(stats):
                unavailable += 1
                continue
            events = parse_events(_source_data(f"{B}/fixtures/{m['id']}/events", "fixture events", fixture_id=m["id"]))
            if events is None or (home_score + away_score > 0 and
                                  not any(e["type"] == "goal" for e in events)):
                unavailable += 1
                continue
        except CollectorError as error:
            if _fatal_detail(error):
                raise
            failed += 1
            print(f"fixture {m['id']} skipped: {error}")
            continue
        rows.append({"fixture_id": m["id"], "match_date": day, "league": m.get("league_name"),
                     "home_team": m.get("home_team"), "away_team": m.get("away_team"),
                     "home_score": m.get("home_score"), "away_score": m.get("away_score"),
                     "team_stats": stats, "events": events})
    accepted = _save_rows(rows)
    print(f"complete submitted={accepted}, unavailable={unavailable}, failed={failed}")
    if failed:
        raise CollectorError(f"{failed} detail request(s) failed; incomplete fixtures not inserted")
    return accepted


if __name__ == "__main__":
    try:
        run()
    except CollectorError as error:
        print(f"collector failed: {error}")
        raise SystemExit(1) from None
