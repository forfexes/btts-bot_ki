"""Original-Quittungen fuer Spielmarkt-Legs (BTTS, Over 2.5, 1X2) aus API-Football.

Die Kombi-Karte verlangt je Leg Spiel-, Team- und Quoten-ID. Es wird nur ein exakt
passendes, noch nicht angepfiffenes Spiel verwendet; Quote und Identitaet stammen aus
derselben Beobachtung. Die Gesamtquote bleibt das Produkt der Einzelquoten.
"""
from __future__ import annotations

from datetime import datetime, timezone
from math import isfinite
from zoneinfo import ZoneInfo

import netrattler_apif_corner_quotes as apif
from netrattler_clean_card_renderer import PREMATCH_MAX_AGE

_PREF = ("bet365", "pinnacle", "betano", "1xbet", "marathonbet", "unibet")


def _wanted(row):
    market = str(row.get("market") or "").strip().lower()
    pick = str(row.get("selection") or row.get("tip") or "").strip().upper()
    if market == "btts" and (pick in ("", "YES", "JA") or pick.startswith("BTTS YES")):
        return "both teams score", "yes", "YES"
    if market == "over25" and (pick in ("", "YES", "JA") or pick.startswith("OVER 2.5")):
        return "goals over/under", "over 2.5", "YES"
    if market == "1x2" and pick in ("1", "X", "2", "HOME", "DRAW", "AWAY"):
        value = {"1": "home", "X": "draw", "2": "away"}.get(pick, pick.lower())
        return "match winner", value, pick
    return None


def _stamp(value):
    try:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return result if result.tzinfo is not None else None
    except (TypeError, ValueError):
        return None


def attach_receipt(row, *, day=None, now=None):
    """-> neue Zeile mit beobachteter Quote und Quittung, sonst die Zeile unveraendert."""
    from netrattler_builder_engine import is_bookmaker_source
    from netrattler_crest_identity import same_club
    wanted = _wanted(row)
    match = str(row.get("match") or "")
    if row.get("quote_id") or not wanted or " vs " not in match:
        return row
    clock = now or datetime.now(timezone.utc)
    day = str(day or row.get("date") or clock.astimezone(ZoneInfo("Europe/Zurich")).date())[:10]
    home, away = (part.strip() for part in match.split(" vs ", 1))
    found = set()
    for fx in apif._fixtures(day):
        f = fx.get("fixture") or {}
        teams = fx.get("teams") or {}
        ht, at = teams.get("home") or {}, teams.get("away") or {}
        ko = _stamp(f.get("date"))
        if (ko and ko > clock and ko.astimezone(ZoneInfo("Europe/Zurich")).date().isoformat() == day
                and f.get("id") and ht.get("id") and at.get("id") and ht["id"] != at["id"]
                and same_club(home, ht.get("name")) and same_club(away, at.get("name"))
                and (f.get("status") or {}).get("short") in ("NS", "TBD")):
            found.add((f["id"], ht["id"], at["id"], ko))
    if len(found) != 1:
        return row
    fid, hid, aid, ko = found.pop()
    if fid not in apif._ODDS_CACHE:
        apif._ODDS_CACHE[fid] = apif._get("/odds", {"fixture": fid})
    bet_name, value_name, selection = wanted
    quotes = []
    for item in apif._ODDS_CACHE[fid]:
        if str((item.get("fixture") or {}).get("id")) != str(fid):
            continue
        seen = _stamp(item.get("update"))
        if not seen or not 0 <= (clock - seen).total_seconds() <= PREMATCH_MAX_AGE.total_seconds():
            continue
        for book in item.get("bookmakers") or []:
            name = str(book.get("name") or "").strip()
            if not book.get("id") or not is_bookmaker_source(name):
                continue
            for market in book.get("bets") or []:
                if str(market.get("name") or "").strip().lower() != bet_name or not market.get("id"):
                    continue
                for value in market.get("values") or []:
                    if str(value.get("value") or "").strip().lower() != value_name:
                        continue
                    try:
                        price = float(value.get("odd"))
                    except (TypeError, ValueError):
                        continue
                    if isfinite(price) and 1.01 < price <= 30:
                        rank = next((i for i, p in enumerate(_PREF) if p in name.lower()), len(_PREF))
                        quotes.append((rank, name, book["id"], market["id"], price, seen))
    if not quotes:
        return row
    # The leg was ranked on its own bookmaker's price. Prove that same
    # bookmaker's observed quote when API-Football carries it; the general
    # preference order only applies otherwise. No price shopping.
    origin = " ".join(str(row.get("bookmaker") or row.get("_source") or "").lower().split())

    def same_book(name):
        return bool(origin) and origin in " ".join(name.lower().split())
    _, name, book_id, market_id, price, seen = min(
        quotes, key=lambda q: (not same_book(q[1]), q[0], q[1]))
    return {**row, "odds": price, "oddsYes": price, "bookmaker": name, "bookmaker_odds": price,
            "_source": name, "selection": selection, "fixture_id": str(fid),
            "fixture_provider": "api-football", "home_id": str(hid), "away_id": str(aid),
            "kickoff": ko.isoformat(), "quote_observed_at": seen.isoformat(),
            "quote_id": ":".join(map(str, (fid, book_id, market_id, value_name))),
            "quote_observed": True, "odds_observed": True, "price_estimated": False,
            "_no_real_odds": False}
