"""Echte Quittungen fuer Builder-Beine aus Kambi/1xBet.

Die Karte verlangt je Bein Fixture-, Team-, Spieler- und Quoten-ID. Die Quoten-ID
kommt unveraendert vom Anbieter (nichts wird erfunden); Fixture, Teams und Spieler
werden ueber API-Football zugeordnet. Nur eindeutige Treffer, sonst bleibt das Bein
ohne Identitaet und die Kartenpruefung sperrt es wie bisher.
"""
import os
import unicodedata
from datetime import datetime, timezone

import requests

BASE = "https://v3.football.api-sports.io"
MAX_SQUAD_CALLS = int(os.getenv("NETRATTLER_RECEIPT_MAX_SQUADS", "120"))


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def quote_receipt(provider, seen, *parts):
    """Quittung nur, wenn jede Anbieter-ID und der Abrufzeitpunkt vorhanden sind."""
    if not seen or any(p in (None, "") for p in parts):
        return {}
    return {"quote_id": ":".join([provider, *map(str, parts)]), "quote_observed_at": seen,
            "quote_observed": True, "odds_observed": True, "price_estimated": False}


def _norm(value):
    s = unicodedata.normalize("NFKD", str(value or "")).casefold()
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join("".join(c if c.isalnum() else " " for c in s).split())


def match_player(name, squad):
    """squad = [(player_id, provider_name, team_id)]. Voller Name, sonst Initiale + Nachname."""
    wanted = _norm(name).split()
    if len(wanted) < 2:
        return None
    exact = [p for p in squad if _norm(p[1]).split() == wanted]
    if exact:
        return exact[0] if len(exact) == 1 else None
    # Initiale nur akzeptieren, wenn die Kaderseite wirklich abgekuerzt ist ("A. Gonzalez").
    hits = []
    for p in squad:
        got = _norm(p[1]).split()
        if (len(got) >= 2 and len(got[0]) == 1 and got[0] == wanted[0][0]
                and got[1:] == wanted[-len(got[1:]):]):
            hits.append(p)
    return hits[0] if len(hits) == 1 else None


def _api_get(path, params, key):
    r = requests.get(BASE + path, params=params, headers={"x-apisports-key": key}, timeout=20)
    r.raise_for_status()
    return r.json().get("response") or []


def attach_identities(rows, day, key, *, same_team=None, get=None):
    """Ergaenzt Zeilen mit Quoten-ID um Fixture/Team/Spieler. Gibt Zaehler zurueck."""
    if same_team is None:
        from netrattler_visual_gate import club_same as same_team
    if get is None and key:
        get = lambda path, params: _api_get(path, params, key)
    stats = {"with_quote": 0, "resolved": 0, "no_fixture": 0, "no_player": 0, "team_conflict": 0, "squad_calls": 0}
    todo = [r for r in rows if r.get("quote_id") and not r.get("fixture_id") and " vs " in str(r.get("match") or "")]
    stats["with_quote"] = len(todo)
    if not todo or get is None:
        return stats
    fixtures = get("/fixtures", {"date": str(day)[:10], "timezone": "Europe/Zurich"})
    by_match, squads = {}, {}

    def find_fixture(match):
        if match not in by_match:
            home, away = match.split(" vs ", 1)
            hits = [f for f in fixtures
                    if same_team(home, f["teams"]["home"]["name"]) and same_team(away, f["teams"]["away"]["name"])]
            by_match[match] = hits[0] if len(hits) == 1 else None
        return by_match[match]

    def squad(team_id):
        if team_id not in squads:
            if stats["squad_calls"] >= MAX_SQUAD_CALLS:
                return []
            stats["squad_calls"] += 1
            data = get("/players/squads", {"team": team_id})
            squads[team_id] = [(p.get("id"), p.get("name"), team_id)
                               for block in data for p in block.get("players") or [] if p.get("id")]
        return squads[team_id]

    for row in todo:
        fixture = find_fixture(str(row["match"]))
        if not fixture:
            stats["no_fixture"] += 1
            continue
        home, away = fixture["teams"]["home"], fixture["teams"]["away"]
        hs, as_ = squad(home["id"]), squad(away["id"])
        player = match_player(row.get("player"), hs + as_) if hs and as_ else None
        if not player:
            stats["no_player"] += 1
            continue
        names = str(row["match"]).split(" vs ", 1)
        side = 0 if player[2] == home["id"] else 1
        if row.get("team") and not same_team(row["team"], names[side]):
            stats["team_conflict"] += 1
            continue
        kickoff = fixture["fixture"]["date"]
        row.update(fixture_id=str(fixture["fixture"]["id"]), fixture_provider="apifootball",
                   home_id=str(home["id"]), away_id=str(away["id"]), player_id=str(player[0]),
                   player_team_id=str(player[2]), team=names[side], kickoff=kickoff)
        stats["resolved"] += 1
    return stats
