"""SportsGameOdds (Gratisplan: MLS + Champions League) -> Spieler-Prop-Zeilen fuer den Builder-Pool.

Nur echte Buchmacher-Quoten (beste Quote ueber die Buecher). Quoten kommen im amerikanischen Format und werden in
Dezimal umgerechnet. Keine Wahrscheinlichkeit: die bestimmt das ML-Modell anhand der Spielerhistorie (player_game_log).
Aktiv nur mit SPORTSGAMEODDS_API_KEY; Abschalten: NETRATTLER_SGO=off."""
from __future__ import annotations

import math
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import requests

BASE = os.getenv("SGO_BASE", "https://api.sportsgameodds.com/v2")
LEAGUES = {"MLS": "MLS", "UEFA_CHAMPIONS_LEAGUE": "Champions League"}
# SGO statID -> Builder-Kategorie
STAT_CATEGORY = {"shots": "shots", "shots_onGoal": "sot", "tackles": "tackles_committed", "assists": "assist",
                 "goalie_saves": "saves", "yellowCards": "yellow_cards"}
# combinedCards includes reds and cannot be settled against yellow cards.
MIN_ODDS, MAX_ODDS = 1.20, 15.0


def american_to_decimal(value: Any) -> Optional[float]:
    try:
        v = float(str(value).replace("+", ""))
    except (TypeError, ValueError):
        return None
    if v == 0:
        return None
    return round(1 + v / 100.0, 3) if v > 0 else round(1 + 100.0 / abs(v), 3)


def _line_to_n_plus(over_under: Any) -> Optional[float]:
    """Only half-point Overs are equivalent to an integer N+ market."""
    try:
        line = float(over_under)
    except (TypeError, ValueError):
        return None
    if isinstance(over_under, bool) or not math.isfinite(line) or line < 0.5 or line % 1 != 0.5:
        return None  # Whole/Asian lines can push or half-settle; not an N+ market.
    return line + 0.5


def parse_event(ev: Dict[str, Any], league_label: str, *, observed_at=None) -> List[Dict[str, Any]]:
    """Ein Event -> Zeilen {player, team, match, league, category, line, odds, source, kickoff}."""
    teams = ev.get("teams") or {}
    home = ((teams.get("home") or {}).get("names") or {}).get("long") or ""
    away = ((teams.get("away") or {}).get("names") or {}).get("long") or ""
    if not home or not away:
        return []
    match = f"{home} vs {away}"
    kickoff = str((ev.get("status") or {}).get("startsAt") or "")
    players = ev.get("players") or {}
    best: Dict[tuple, Dict[str, Any]] = {}
    for oid, od in (ev.get("odds") or {}).items():
        stat = od.get("statID")
        cat = STAT_CATEGORY.get(stat)
        pid = od.get("playerID")
        if not cat or not pid or od.get("periodID") != "game":
            continue
        bt, side = od.get("betTypeID"), od.get("sideID")
        if (bt, side) not in {("ou", "over"), ("yn", "yes")}:
            continue
        pinfo = players.get(pid) or {}
        name = pinfo.get("name") or " ".join(str(pid).split("_")[:-2]).title()
        team_id = pinfo.get("teamID") or ""
        team = home if team_id and team_id == (teams.get("home") or {}).get("teamID") else (
            away if team_id and team_id == (teams.get("away") or {}).get("teamID") else "")
        for book, bd in (od.get("byBookmaker") or {}).items():
            if not bd.get("available", True):
                continue
            dec = american_to_decimal(bd.get("odds"))
            if dec is None or not (MIN_ODDS <= dec <= MAX_ODDS):
                continue
            line = 1.0 if bt == "yn" else _line_to_n_plus(bd.get("overUnder"))
            if line is None or line < 1:
                continue
            key = (pid, cat, line)
            evidence={}
            # eventID and odds-map key are actual provider identities.
            # A timestamp is the observation of a successful live HTTP
            # response, not a fabricated historical bookmaker update.
            event_id=ev.get("eventID")
            home_id=(teams.get("home") or {}).get("teamID")
            away_id=(teams.get("away") or {}).get("teamID")
            if (event_id and oid and book and pid and home_id and away_id and team_id
                    and team and observed_at and bd.get("available") is True):
                evidence={"fixture_id":str(event_id),"fixture_provider":"sportsgameodds",
                          "home_id":str(home_id),"away_id":str(away_id),"player_id":str(pid),
                          "player_team_id":str(team_id),
                          "quote_id":str(event_id)+":"+str(oid)+":"+str(book),
                          "quote_observed_at":observed_at,"quote_observed":True,
                          "odds_observed":True,"price_estimated":False,"bookmaker":f"sgo_{book}"}
            # Keep a source-verifiable quote ahead of a display-only price.
            previous = best.get(key)
            if previous is None or (bool(evidence), dec) > (previous.get("quote_observed") is True, previous["odds"]):
                best[key] = {**evidence,"player": name, "team": team, "match": match, "league": league_label, "category": cat,
                             "line": line, "odds": dec, "source": f"sgo_{book}", "kickoff": kickoff,
                             "market": f"{stat} {'1+' if bt == 'yn' else 'Over ' + str(bd.get('overUnder'))}"}
    return list(best.values())


def fetch_rows(hours_ahead: int = 36, limit: int = 10) -> List[Dict[str, Any]]:
    key = os.getenv("SPORTSGAMEODDS_API_KEY", "")
    if os.getenv("NETRATTLER_SGO", "on").lower() in {"off", "0", "false"}:
        print("SGO_PROP_FEED state=disabled", flush=True)
        return []
    if not key:
        print("SGO_PROP_FEED state=missing_credentials", flush=True)
        return []
    now = datetime.now(timezone.utc)
    rows: List[Dict[str, Any]] = []
    for lg, label in LEAGUES.items():
        try:
            r = requests.get(f"{BASE}/events", headers={"X-Api-Key": key}, timeout=40, params={
                "leagueID": lg, "oddsAvailable": "true", "finalized": "false", "limit": str(limit),
                "startsAfter": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "startsBefore": (now + timedelta(hours=hours_ahead)).strftime("%Y-%m-%dT%H:%M:%SZ")})
            if not r.ok:
                print(f"SGO_PROP_FEED league={lg} state=http_error http={r.status_code}", flush=True)
                continue
            observed_at = datetime.now(timezone.utc).isoformat()
            payload = r.json()
            events = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(events, list) or payload.get("success") is False:
                print(f"SGO_PROP_FEED league={lg} state=invalid_response", flush=True)
                continue
            league_rows = []
            failed = 0
            for ev in events:
                try:
                    league_rows.extend(parse_event(ev, label, observed_at=observed_at))
                except (AttributeError, TypeError, ValueError):
                    failed += 1
            verified = sum(row.get("quote_observed") is True for row in league_rows)
            rows.extend(league_rows)
            print(f"SGO_PROP_FEED league={lg} state=ok events={len(events)} "
                  f"props={len(league_rows)} verified={verified} event_errors={failed}", flush=True)
        except Exception as exc:
            # Exception messages may contain URL or request data.
            print(f"SGO_PROP_FEED league={lg} state=error class={type(exc).__name__}", flush=True)
    return rows
