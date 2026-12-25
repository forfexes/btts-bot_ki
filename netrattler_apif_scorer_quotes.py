"""Beobachtete Anytime-Torschuetzen-Quoten aus API-Football mit Original-Identitaet.

Gleiche Regeln wie die Ecken-Quittungen (netrattler_apif_corner_quotes): exaktes
Spiel am Schweizer Spieltag, noch nicht angepfiffen, Quote hoechstens PREMATCH_MAX_AGE alt.
Die Heim-/Gast-Maerkte des Buchmachers belegen die Vereinsseite des Spielers.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from math import isfinite
from zoneinfo import ZoneInfo

import netrattler_apif_corner_quotes as apif
from netrattler_clean_card_renderer import PREMATCH_MAX_AGE

APIF_SCORER_SNAPSHOT_MAX_AGE = timedelta(hours=12)
APIF_SCORER_SNAPSHOT_SOURCE = "api-football-prematch-scorer"

_MARKETS = {"home anytime goal scorer": "home", "away anytime goal scorer": "away"}


def _stamp(value):
    try:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return result if result.tzinfo is not None else None
    except (TypeError, ValueError):
        return None


def observed_scorer_quotes(home, away, day, *, now=None):
    """-> Prop-Zeilen fuer analyze_scorer_tips; leer, wenn irgendetwas nicht belegt ist."""
    from netrattler_builder_engine import is_bookmaker_source
    from netrattler_crest_identity import same_club
    clock = now or datetime.now(timezone.utc)
    matches = []
    for fx in apif._fixtures(str(day)):
        f = fx.get("fixture") or {}
        teams = fx.get("teams") or {}
        ht, at = teams.get("home") or {}, teams.get("away") or {}
        ko = _stamp(f.get("date"))
        if (not ko or ko <= clock or ko.astimezone(ZoneInfo("Europe/Zurich")).date().isoformat() != str(day)
                or not f.get("id") or not ht.get("id") or not at.get("id") or ht["id"] == at["id"]
                or not same_club(home, ht.get("name")) or not same_club(away, at.get("name"))
                or (f.get("status") or {}).get("short") not in ("NS", "TBD")):
            continue
        matches.append((f["id"], ht["id"], at["id"], ko))
    if len(set(matches)) != 1:
        return []
    fid, hid, aid, ko = matches[0]
    if fid not in apif._ODDS_CACHE:
        apif._ODDS_CACHE[fid] = apif._get("/odds", {"fixture": fid})
    rows, sides = {}, {}
    for item in apif._ODDS_CACHE[fid]:
        if str((item.get("fixture") or {}).get("id")) != str(fid):
            continue
        seen = _stamp(item.get("update"))
        if not seen or not timedelta(0) <= clock - seen <= min(PREMATCH_MAX_AGE, APIF_SCORER_SNAPSHOT_MAX_AGE):
            continue
        for book in item.get("bookmakers") or []:
            name = str(book.get("name") or "").strip()
            if not book.get("id") or not is_bookmaker_source(name):
                continue
            for market in book.get("bets") or []:
                side = _MARKETS.get(str(market.get("name") or "").strip().lower())
                if not side or not market.get("id"):
                    continue
                for value in market.get("values") or []:
                    if value.get("suspended") is True or value.get("available") is False:
                        continue
                    player = str(value.get("value") or "").strip()
                    try:
                        price = float(value.get("odd"))
                    except (TypeError, ValueError):
                        continue
                    if not player or not (isfinite(price) and 1.2 < price <= 10):
                        continue
                    sides.setdefault(player.casefold(), set()).add(side)
                    row = {
                        "market": "Anytime Goalscorer (goals)", "category": "score", "player": player,
                        "team": home if side == "home" else away, "home": home, "away": away,
                        "match": f"{home} vs {away}", "odds": price, "_source": name,
                        "fixture_id": str(fid), "fixture_provider": "api-football",
                        "home_id": str(hid), "away_id": str(aid), "kickoff": ko.isoformat(),
                        "quote_id": ":".join(map(str, (fid, book["id"], market["id"], player))),
                        "player_side": side, "provider_bookmaker_id": book["id"],
                        "provider_market_id": market["id"], "provider_market_name": market["name"],
                        "provider_player_name": player,
                        "quote_snapshot_source": APIF_SCORER_SNAPSHOT_SOURCE,
                        "quote_observed_at": seen.isoformat(), "quote_observed": True,
                        "odds_observed": True, "price_estimated": False,
                        "bookmaker": name, "bookmaker_odds": price,
                    }
                    old = rows.get(player.casefold())
                    if old is None or price > old["odds"]:
                        rows[player.casefold()] = row
    # Derselbe Name auf beiden Seiten ist nicht eindeutig.
    return [row for key, row in rows.items() if len(sides[key]) == 1]
