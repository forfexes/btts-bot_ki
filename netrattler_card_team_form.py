"""Display-only form snapshot from stored, finished match results."""
from datetime import date, datetime, timedelta
import json
import re

HOME_FORM = "card_home_form_l5"
AWAY_FORM = "card_away_form_l5"
DIRECT_H2H = "card_verified_direct_h2h_v1"
_DIRECT_SOURCES = ("web_verified", "github:openfootball/worldcup",
                   "openfootball_worldcup_json", "github:openfootball/worldcup.json")

# Explicit first-team equivalence observed in stored fixture names. Never
# fuzzy-match youth, women's, reserve or similarly named clubs.
_FREIBURG_NAMES = ("Freiburg", "SC Freiburg")


def _exact_team_names(team):
    return _FREIBURG_NAMES if team in _FREIBURG_NAMES else (team,)


def snapshot(rows, team, before):
    # A date-only source cannot safely include another fixture on kickoff day.
    # Keep duplicates from inflating the count and omit ambiguous dates.
    from netrattler_crest_identity import identity

    team_names = _exact_team_names(team)
    days = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("status") != "finished":
            continue
        home, away = row.get("home_team"), row.get("away_team")
        is_home, is_away = home in team_names, away in team_names
        if not home or not away or is_home == is_away:
            continue
        try:
            day = date.fromisoformat(row.get("match_date"))
        except (TypeError, ValueError):
            continue
        if not before - timedelta(days=120) <= day <= before:
            continue
        hs, aws = row.get("home_score"), row.get("away_score")
        if any(type(n) is not int or not 0 <= n <= 50 for n in (hs, aws)):
            continue
        own, other = (hs, aws) if is_home else (aws, hs)
        def opponent_key(name):
            key = identity(name)
            return {"tokyo verdy 1969": "tokyo verdy"}.get(key, key) or name

        opponent = opponent_key(away if is_home else home)
        days.setdefault(day, set()).add((is_home, opponent, own, other))
    letters = []
    for day, games in sorted((d, g) for d, g in days.items() if d < before)[-5:]:
        if len(games) != 1:
            continue
        game = next(iter(games))
        # Don't count two feeds' adjacent date aliases as two appearances.
        if any(game in days.get(day + timedelta(days=offset), ()) for offset in (-1, 1)):
            continue
        _, _, own, other = game
        letters.append("S" if own > other else "N" if own < other else "U")
    return "".join(letters)


def direct_snapshot(rows, home, away, before):
    """At most two completed exact-pair results in the card's club order."""
    home_names, away_names = _exact_team_names(home), _exact_team_names(away)
    dates = {}
    for row in rows:
        if (not isinstance(row, dict) or row.get("status") != "finished"
                or row.get("source") not in _DIRECT_SOURCES):
            continue
        left, right = row.get("home_team"), row.get("away_team")
        forward = left in home_names and right in away_names
        reverse = right in home_names and left in away_names
        if forward == reverse:
            continue
        try:
            day = date.fromisoformat(row.get("match_date"))
        except (ValueError, TypeError):
            continue
        hs, aws = row.get("home_score"), row.get("away_score")
        if day >= before or any(type(n) is not int or not 0 <= n <= 50 for n in (hs, aws)):
            continue
        dates.setdefault(day, set()).add((hs, aws) if forward else (aws, hs))
    out = []
    for day, scores in sorted(dates.items(), reverse=True):
        if len(scores) != 1:
            continue
        score, = scores
        # A date alias from a second feed is ambiguous, not a second meeting.
        if any(score in dates.get(day + timedelta(days=off), ()) for off in (-1, 1)):
            continue
        out.append((day.isoformat(), f"{score[0]}:{score[1]}"))
    return out[:2]


def h2h_panel(tip):
    raw = tip.get(DIRECT_H2H)
    try:
        rows = json.loads(raw) if isinstance(raw, str) and len(raw) < 256 else None
        if not isinstance(rows, list) or len(rows) > 2:
            return None
        output = []
        for game in rows:
            if not isinstance(game, list) or len(game) != 2:
                return None
            day, score = game
            if not isinstance(score, str) or not re.fullmatch(r"\d{1,2}:\d{1,2}", score):
                return None
            output.append((date.fromisoformat(day).strftime("%d.%m.%Y"), score))
        return output
    except (ValueError, TypeError):
        return None


def _quoted(name):
    return '"' + name.replace(chr(92), chr(92) * 2).replace('"', chr(92) + '"') + '"'


def _load_direct(url, headers, home, away, day, requests):
    h = ",".join(_quoted(team) for team in _exact_team_names(home))
    a = ",".join(_quoted(team) for team in _exact_team_names(away))
    try:
        response = requests.get(url, headers=headers, timeout=(2, 3), params={
            "select": "match_date,home_team,away_team,home_score,away_score,status,source",
            "status": "eq.finished", "match_date": f"lt.{day}",
            "source": "in.(" + ",".join(_quoted(source) for source in _DIRECT_SOURCES) + ")",
            "or": f"(and(home_team.in.({h}),away_team.in.({a})),and(home_team.in.({a}),away_team.in.({h})))",
            "order": "match_date.desc", "limit": "50",
        })
        data = response.json() if response.ok else None
        if isinstance(data, list):
            return json.dumps(direct_snapshot(data, home, away, day), separators=(",", ":"))
    except (requests.RequestException, AttributeError, TypeError, ValueError):
        pass
    return ""


def attach(tip, *, with_h2h=False):
    """Snapshot before rendering and persisting; never reads on settlement."""
    from netrattler_premium_live_bridge import _split_match
    from netrattler_stats_match_cards import _sb, requests
    from netrattler_strict_delivery import _regular_kickoff

    row = dict(tip)
    row[HOME_FORM] = row[AWAY_FORM] = ""
    row.pop(DIRECT_H2H, None)
    if with_h2h:
        row[DIRECT_H2H] = ""
    try:
        from zoneinfo import ZoneInfo
        home, away = _split_match(row.get("match"))
        _, kickoff = _regular_kickoff(row)
        day = kickoff.astimezone(ZoneInfo("Europe/Zurich")).date()
        url, headers = _sb()
        if not url or not url.endswith("/rest/v1/netrattler_match_cards") or set(_exact_team_names(home)) & set(_exact_team_names(away)):
            return row

        url = url.rsplit("/", 1)[0] + "/match_results"
        if with_h2h:
            from netrattler_reviewed_h2h import attach as attach_reviewed, visible
            reviewed = visible(attach_reviewed(row), home, away)
            if reviewed:
                # The curated exact-fixture snapshot is independent of the V1 lookup.
                row[DIRECT_H2H] = json.dumps([
                    (datetime.strptime(stamp, "%d.%m.%Y").date().isoformat(), score)
                    for stamp, score in reviewed[1][:2]], separators=(",", ":"))
            else:
                row[DIRECT_H2H] = _load_direct(url, headers, home, away, day, requests)
        filters = ",".join(f"{field}.eq.{_quoted(team)}" for field in ("home_team", "away_team")
                           for team in (*_exact_team_names(home), *_exact_team_names(away)))
        response = requests.get(url,
                                headers=headers, timeout=(2, 3), params={
            "select": "match_date,home_team,away_team,home_score,away_score,status",
            "status": "eq.finished", "or": "(" + filters + ")",
            "and": f"(match_date.gte.{day - timedelta(days=120)},match_date.lte.{day})",
            "order": "match_date.desc", "limit": "100",
        })
        if response.ok:
            rows = response.json()
            if isinstance(rows, list):
                row[HOME_FORM] = snapshot(rows, home, day)
                row[AWAY_FORM] = snapshot(rows, away, day)
    except (requests.RequestException, AttributeError, TypeError, ValueError):
        pass
    return row
