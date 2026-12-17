"""Spieler-ID und Vereins-ID eines Torschuetzen aus dem API-Football-Kader.

Nur ein eindeutiger Treffer im Kader genau des Vereins zaehlt; sonst keine ID.
"""
from __future__ import annotations

import re

import netrattler_apif_corner_quotes as apif
from netrattler_crest_identity import same_club
from netrattler_scorer_identity import norm

_SQUADS: dict = {}


def _words(name):
    return [w for w in (norm(p) for p in re.split(r"[\s\-.]+", str(name or ""))) if w]


def _same_person(wanted, candidate):
    a, b = _words(wanted), _words(candidate)
    if not a or not b:
        return False
    if "".join(a) == "".join(b) or (len(a) > 1 and sorted(a) == sorted(b)):
        return True
    # "S. Bergwijn" == "Steven Bergwijn"
    short, full = sorted((a, b), key=lambda w: len(w[0]))
    return len(short[0]) == 1 and len(short) > 1 and len(full) > 1 \
        and short[1:] == full[-len(short[1:]):] and full[0].startswith(short[0])


def squad_identity(player, team, row):
    """-> {'player_id', 'player_team_id'} oder {}."""
    sides = [str(row.get(tid) or "") for tid, name in (("home_id", "home"), ("away_id", "away"))
             if same_club(team, row.get(name))]
    if len(sides) != 1 or not sides[0]:
        return {}
    tid = sides[0]
    if tid not in _SQUADS:
        found = apif._get("/players/squads", {"team": tid})
        players = [p for item in found if str((item.get("team") or {}).get("id")) == tid
                   for p in item.get("players") or []]
        if not players:  # Abruffehler nicht cachen
            return {}
        _SQUADS[tid] = players
    ids = {str(p["id"]) for p in _SQUADS[tid] if p.get("id") and _same_person(player, p.get("name"))}
    return {"player_id": ids.pop(), "player_team_id": tid} if len(ids) == 1 else {}
