#!/usr/bin/env python3
"""NETRATTLER Goal Hunter: ESPN live data, only a further 0.5 goal from minute 65.

No API-Football, bookmaker odds, fabricated percentages or second goal lines.
One Telegram alert per verified fixture. Fail closed on missing statistics.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys

import requests

from netrattler_last_minute_goal import match_metrics
from netrattler_lmg_next_goal import select_next_goal

ESPN = "https://site.api.espn.com/apis/site/v2/sports/soccer"
MIN_MINUTE = 65
MAX_FIXTURES_PER_RUN = 16
MAX_MINUTE = 85


def _get(url, *, params=None):
    response = requests.get(url, params=params, headers={"Accept": "application/json"}, timeout=18)
    response.raise_for_status()
    return response.json()


def _int(value):
    if value is None or isinstance(value, bool):
        return None
    string = str(value).strip()
    if not re.fullmatch(r"\d+(?:\.0+)?", string):
        return None
    try:
        return int(float(string))
    except (ValueError, OverflowError):
        return None


def _date(value):
    try:
        date = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return date.astimezone(dt.timezone.utc) if date.tzinfo else None
    except (TypeError, ValueError):
        return None


def fixtures_from_espn(payload, *, coverage=None):
    out = []
    def count(key):
        if coverage is not None:
            coverage[key] = coverage.get(key, 0) + 1
    for event in (payload or {}).get("events") or []:
        count("received")
        try:
            status = event.get("status") or {}
            kind = status.get("type") or {}
            if kind.get("state") != "in" or _int(status.get("period")) != 2:
                count("not_live_second_half")
                continue
            count("live_second_half")
            clock = str(status.get("displayClock") or "").strip()
            matched = re.match(r"^(\d{1,3})(?:[:+']|$)", clock)
            minute = int(matched.group(1)) if matched else -1
            if minute < MIN_MINUTE or minute > MAX_MINUTE:
                count("invalid_clock" if not matched else "before_window" if minute < MIN_MINUTE else "after_window")
                continue
            count("in_window")
            competition = (event.get("competitions") or [])[0]
            participants = {x.get("homeAway"): x for x in competition.get("competitors") or []}
            home_row, away_row = participants["home"], participants["away"]
            home_goals, away_goals = _int(home_row.get("score")), _int(away_row.get("score"))
            home, away = home_row.get("team") or {}, away_row.get("team") or {}
            kickoff, event_id = _date(event.get("date")), _int(event.get("id"))
            if (home_goals is None or away_goals is None or kickoff is None or event_id is None
                    or not home.get("id") or not away.get("id")
                    or not home.get("displayName") or not away.get("displayName")):
                count("missing_fixture_fields")
                continue
            league = event.get("league") or competition.get("league") or {}
            leagues = payload.get("leagues") or []
            league_name = league.get("name") or (leagues[0].get("name") if len(leagues) == 1 else "")
            # Use the provider's competition code when present, not the display name.
            slug = league.get("slug") or league.get("abbreviation") or "all"
            out.append({"fixture_id": event_id, "minute": minute, "clock": clock,
                        "home": home["displayName"], "away": away["displayName"],
                        "home_id": str(home["id"]), "away_id": str(away["id"]),
                        "home_logo_url": home.get("logo"), "away_logo_url": away.get("logo"),
                        "hg": home_goals, "ag": away_goals, "kickoff": kickoff,
                        "league": league_name, "slug": slug})
            count("accepted")
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            count("malformed_event")
            continue
    return out


def metrics_from_espn(summary, fixture):
    rows = []
    by_team = {}
    aliases = {"Shots on Goal": ("shotsontarget", "shotsongoal"),
               "Total Shots": ("totalshots", "shots"),
               "Corner Kicks": ("cornerkicks", "corners"),
               "Red Cards": ("redcards", "redcard")}
    for entry in ((summary or {}).get("boxscore") or {}).get("teams") or []:
        team_id = str((entry.get("team") or {}).get("id") or "")
        if team_id not in (fixture["home_id"], fixture["away_id"]):
            continue
        values = {}
        for stat in entry.get("statistics") or []:
            key = re.sub(r"[^a-z0-9]", "", str(stat.get("name") or "").lower())
            value = _int(stat.get("value"))
            if value is None:
                value = _int(stat.get("displayValue"))
            if value is not None:
                values[key] = value
        prepared = []
        for label, keys in aliases.items():
            for key in keys:
                if key in values:
                    prepared.append({"type": label, "value": values[key]})
                    break
        rows.append({"team": {"id": team_id}, "statistics": prepared})
        by_team[team_id] = {entry["type"]: entry["value"] for entry in prepared}
    metrics = match_metrics(rows, fixture)
    if metrics is None:
        return None
    # ESPN is only used for a team when the provider's real team ID is verified.
    home_stats = by_team.get(str(fixture["home_id"])) or {}
    away_stats = by_team.get(str(fixture["away_id"])) or {}
    metrics["teams"] = {
        "home": {out: home_stats[title] for out, title in
                 (("shots", "Total Shots"), ("sot", "Shots on Goal"), ("corners", "Corner Kicks"))
                 if title in home_stats},
        "away": {out: away_stats[title] for out, title in
                 (("shots", "Total Shots"), ("sot", "Shots on Goal"), ("corners", "Corner Kicks"))
                 if title in away_stats},
    }
    return metrics


def select_goal_tier(fixture, metrics):
    """Use only verified cumulative shots and available corners, never invented momentum."""
    minute = fixture["minute"]
    if not MIN_MINUTE <= minute <= MAX_MINUTE or not metrics:
        return None
    shots, on_target, corners = metrics["shots"], metrics["sot"], metrics.get("corners")
    if minute >= 81:
        # Final five minutes need demonstrably stronger pressure.
        if on_target < 9 or shots < 18 or (corners is not None and corners < 4):
            return None
        return "PREMIUM"
    if on_target >= 8 and shots >= 16:
        return "PREMIUM"
    return "STANDARD"


def format_tip(fixture, metrics):
    corners = metrics.get("corners")
    teams = metrics.get("teams") or {}
    team_lines = []
    if "home" in teams and "away" in teams:
        for side, name in (("home",fixture["home"]),("away",fixture["away"])):
            values=teams[side]
            parts=[]
            if values.get("shots") is not None:
                parts.append(f"Schüsse {values['shots']}")
            if values.get("sot") is not None:
                parts.append(f"aufs Tor {values['sot']}")
            if values.get("corners") is not None:
                parts.append(f"Ecken {values['corners']}")
            if values.get("xg") is not None:
                parts.append(f"xG {values['xg']:.2f}")
            if parts:
                team_lines.append(f"• {name}: " + " · ".join(parts))
    stats_line = ("📊 Teamstatistik\n" + "\n".join(team_lines) if len(team_lines)==2
                  else f"📊 Schüsse {metrics['shots']} · aufs Tor {metrics['sot']}"
                       + (f" · Ecken {corners}" if corners is not None else ""))
    return (f"⚽ NETRATTLER · LAST MINUTE GOAL\n"
            f"🎯 OVER 0.5 RESTSPIELZEIT · {metrics['tier']}\n\n"
            f"🏆 {fixture['league'] or 'Fussball'}\n"
            f"🏟 {fixture['home']} – {fixture['away']}\n"
            f"⏱ {fixture.get('clock') or str(fixture['minute']) + chr(39)} · {fixture['hg']}:{fixture['ag']}\n"
            f"✅ Prognose: Noch mindestens 1 Tor ab jetzt\n"
            f"{stats_line}\n"
            f"🏁 Auswertung: ⏳ offen")


def reserve_alert(fixture, metrics=None):
    """Reserve only after the clean owner's picture is explicitly released.

    A disabled send must not leave a durable SQLite 'reserved' record that
    prevents the fixture being sent once its design is approved.
    """
    from netrattler_lmg_owner_release import check_release
    if os.getenv("LMG_OWNER_CLEAN_RELEASED", "0") != "1" or not check_release():
        raise RuntimeError("last_minute_original_visual_release_required")
    from netrattler_lmg_next_goal import select_next_goal
    claimed=(metrics or {}).get("next_goal_side")
    if claimed is not None and claimed != select_next_goal(metrics):
        raise ValueError("Unverified next-goal prediction; no SQLite reservation")
    from netrattler_lmg_store import reserve_alert as sqlite_reserve
    return sqlite_reserve(fixture, metrics)


def _master_live_png(fixture, metrics, crest_png):
    """Last Minute Goal card on the master background; real observed stats only."""
    import netrattler_master_cards as M
    teams = metrics.get("teams") or {}
    rows = []
    for label, key in (("SCHÜSSE", "shots"), ("AUFS TOR", "sot"), ("ECKEN", "corners")):
        a = (teams.get("home") or {}).get(key)
        b = (teams.get("away") or {}).get(key)
        if a is not None and b is not None:
            rows.append((label, a, b))
    xa, xb = (teams.get("home") or {}).get("xg"), (teams.get("away") or {}).get("xg")
    if xa is not None and xb is not None:
        rows.append(("xG", f"{float(xa):.2f}", f"{float(xb):.2f}"))
    if not rows:
        raise ValueError("No observed per-team live stats for the card")
    spec = dict(title="LAST MINUTE GOAL", subtitle="Tor in der Schlussphase",
                home_goals=fixture["hg"], away_goals=fixture["ag"], minute=fixture["minute"],
                live_stats=rows, tip="OVER 0.5 RESTSPIELZEIT", odds=None)
    return M.render_live(spec, fixture["home"], fixture["away"],
                         crest_png(fixture.get("home_logo_url") or fixture.get("home_logo_id")),
                          crest_png(fixture.get("away_logo_url") or fixture.get("away_logo_id")))


class CrestUnavailable(ValueError):
    """No usable transparent team crest: skip this fixture, never the whole scan."""


def _prepare_alert(fixture, metrics):
    """Never send the old sample-painted card or an unapproved replacement.

    The owner-derived clean plate is a distinct PNG renderer with real data
    layers; no text caption, no fallback to the legacy JPEG compositor.
    """
    from netrattler_lmg_owner_release import check_release
    if os.getenv("LMG_OWNER_CLEAN_RELEASED", "0") != "1" or not check_release():
        raise RuntimeError("last_minute_original_visual_release_required")
    from io import BytesIO
    from netrattler_lmg_card import crest
    from last_minute_owner_20261122.live_data_bridge import make_live

    token = os.getenv("TELEGRAM_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")
    chat = os.getenv("TELEGRAM_GROUP_LATE_GOALS")
    if not token or not chat:
        raise RuntimeError("Telegram Goal Hunter group/bot secret missing")
    def verified_crest_png(source):
        badge=crest(source)
        if badge is None:
            raise CrestUnavailable("Verified Goal Hunter team crest unavailable")
        with BytesIO() as buff:
            badge.save(buff,format="PNG")
            return buff.getvalue()
    vetted_metrics=dict(metrics or {})
    claimed=vetted_metrics.get("next_goal_side")
    if claimed is not None:
        from netrattler_lmg_next_goal import select_next_goal
        if claimed not in ("home","away") or select_next_goal(vetted_metrics)!=claimed:
            raise ValueError("Unverified next-goal prediction; no Telegram upload")
        # Recomputed from the same provider-observed stats, not accepted as a
        # caller-supplied directional claim or calibrated probability.
        vetted_metrics["next_goal_verified"]=True
    from netrattler_bright_background import background, VERSION
    with background(VERSION):
        photo=_master_live_png(fixture,vetted_metrics,verified_crest_png)
    return token, chat, photo


def send_alert(fixture, metrics, *, reservation_key=None):
    """Only mark a freshly reserved alert not attempted if local preflight fails.

    The caller must pass the key it just obtained from reserve_alert. Direct
    calls without a reservation keep their previous behaviour. Never classify
    an exception during/after the POST as proof of non-delivery.
    """
    if reservation_key is not None and reservation_key != str(fixture["fixture_id"]):
        raise RuntimeError("goal_hunter_reservation_fixture_mismatch")
    try:
        token, chat, photo = _prepare_alert(fixture, metrics)
    except Exception as exc:
        if reservation_key is not None:
            from netrattler_lmg_store import mark_not_attempted
            try:
                mark_not_attempted(reservation_key)
            except Exception as state_exc:
                raise state_exc from exc
        raise
    resp=requests.post(
        f"https://api.telegram.org/bot{token}/sendPhoto",
        data={"chat_id":chat},
        files={"photo":("last_minute_owner_original.png",photo,"image/png")},timeout=30)
    resp.raise_for_status()
    payload=resp.json()
    message_id=(payload.get("result") or {}).get("message_id")
    if payload.get("ok") is not True or type(message_id) is not int or message_id <= 0:
        raise RuntimeError("Telegram photo delivery not confirmed")
    acknowledged_chat=(payload.get("result") or {}).get("chat")
    if isinstance(acknowledged_chat,dict) and acknowledged_chat.get("id") is not None:
        if str(acknowledged_chat["id"]) != str(chat):
            raise RuntimeError("Telegram returned another chat")
    return message_id


def mark_sent(key, message_id):
    from netrattler_lmg_store import mark_sent as sqlite_mark_sent
    return sqlite_mark_sent(key, message_id)


def load_espn_live_fixtures(now=None):
    """Include the previous index day near UTC midnight, with freshness checks."""
    now = now or dt.datetime.now(dt.timezone.utc)
    url = f"{ESPN}/all/scoreboard"
    def board(day):
        return _get(url, params={"dates": day.strftime("%Y%m%d"), "limit": "1000"})

    def parse_board(payload, index):
        if not isinstance(payload, dict) or not isinstance(payload.get("events"), list):
            # An invalid envelope is not an observed empty scoreboard. Preserve
            # the original parser behavior, including its top-level exceptions.
            print("LMG_ESPN_FEED_COVERAGE", json.dumps({"index": index, "envelope_invalid": True}), flush=True)
            return fixtures_from_espn(payload)
        # live_second_half/in_window are intermediate stage counts; accepted
        # is parser output before any previous-index dedupe/freshness filters.
        coverage = dict.fromkeys(("received", "not_live_second_half", "live_second_half",
                                  "invalid_clock", "before_window", "after_window", "in_window",
                                  "missing_fixture_fields", "malformed_event", "accepted"), 0)
        fixtures = fixtures_from_espn(payload, coverage=coverage)
        print("LMG_ESPN_FEED_COVERAGE", json.dumps({"index": index, "envelope_invalid": False, **coverage}), flush=True)
        return fixtures

    current = board(now)
    fixtures = parse_board(current, "current")
    if now.hour >= 8:
        return fixtures
    current_ids = {str(event.get("id")) for event in (current or {}).get("events") or []
                   if isinstance(event, dict) and event.get("id") is not None}
    try:
        backlog = board(now - dt.timedelta(days=1))
    except requests.RequestException as exc:
        print("LMG_ESPN_PREVIOUS_DATE_UNAVAILABLE", str(exc).splitlines()[0][:120], flush=True)
        return fixtures
    known = {fx["fixture_id"] for fx in fixtures}
    for fx in parse_board(backlog, "previous"):
        # The current index is more recent even when it says finished or
        # otherwise ineligible. Never let a previous-day snapshot override it.
        elapsed = (now - fx["kickoff"]).total_seconds()
        if (str(fx["fixture_id"]) in current_ids or fx["fixture_id"] in known
                or not 45*60 <= elapsed <= 180*60):
            continue
        fixtures.append({**fx,"previous_index_day":True})
        known.add(fx["fixture_id"])
    return fixtures


def _verify_previous_index_live(summary, fixture):
    header = summary.get("header") or {}
    games = header.get("competitions") or []
    if len(games) != 1 or str(header.get("id")) != str(fixture["fixture_id"]):
        return None
    game = games[0]
    projected = fixtures_from_espn({"events":[{
        "id":header.get("id"), "date":game.get("date"),
        "status":game.get("status"), "competitions":[game],
    }]})
    if len(projected)!=1:
        return None
    # Require exact fixture, participants, and unchanged score before scoring;
    # if play advances out of the eligible window, do not send a stale alert.
    actual = projected[0]
    if any(actual[k] != fixture[k] for k in ("kickoff", "home_id", "away_id", "hg", "ag")):
        return None
    if actual["minute"] < fixture["minute"]:
        return None
    return {**fixture, "minute": actual["minute"], "clock": actual["clock"]}


def main(*, now=None):
    send_enabled = (os.getenv("LMG_SEND") or "false").lower() in {"true", "yes", "1"}
    fixtures = load_espn_live_fixtures(now)
    fixtures.sort(key=lambda f: (f["minute"], f["fixture_id"]))
    report = {"live_candidates": len(fixtures), "stats_checked": 0,
              "qualified": 0, "sent": 0, "odds_calls": 0, "send_enabled": send_enabled}
    for fixture in fixtures[:MAX_FIXTURES_PER_RUN]:
        try:
            summary = _get(f"{ESPN}/{fixture['slug']}/summary",
                           params={"event": str(fixture["fixture_id"])})
        except requests.HTTPError as exc:
            print("LMG_STATS_UNAVAILABLE", fixture["fixture_id"], str(exc)[:110])
            continue
        report["stats_checked"] += 1
        if fixture.get("previous_index_day"):
            verified = _verify_previous_index_live(summary, fixture)
            if verified is None:
                print("LMG_PREVIOUS_DATE_UNVERIFIED_LIVE", fixture["fixture_id"], flush=True)
                continue
            fixture = verified
        metrics = metrics_from_espn(summary, fixture)
        tier = select_goal_tier(fixture, metrics)
        if tier is None:
            continue
        metrics["tier"] = tier
        metrics["next_goal_side"] = select_next_goal(metrics)
        report["qualified"] += 1
        print("LMG_SIGNAL", json.dumps({"fixture": fixture["fixture_id"],
                                       "minute": fixture["minute"], "score": [fixture["hg"], fixture["ag"]],
                                       "target": "one_more_goal", "metrics": metrics}))
        if send_enabled:
            key = reserve_alert(fixture, metrics)
            if key:
                try:
                    msg_id = send_alert(fixture, metrics, reservation_key=key)
                except CrestUnavailable as exc:
                    print("LMG_SKIP_NO_CREST", fixture["fixture_id"], str(exc))
                    continue
                mark_sent(key, msg_id)
                report["sent"] += 1
    print("LMG_FREE_SUMMARY", json.dumps(report))
    return report


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, requests.RequestException) as exc:
        print("LMG_FAIL_CLOSED", str(exc).splitlines()[0][:180], file=sys.stderr)
        raise SystemExit(1)
