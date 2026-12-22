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
APIF_PROVIDER = "api-football"

# Explicit, documented origin labels only (exact match after normalisation).
# "pinnacle" is the _source label of the Pinnacle loop in btts_bot.py; API-Football
# lists Pinnacle as bookmaker id 4. Unknown or ambiguous labels never count as
# the same bookmaker (no substring matching).
_CANONICAL_BOOKS = {
    "pinnacle": {"labels": frozenset({"pinnacle"}), "apif_ids": frozenset({4}),
                 "apif_names": frozenset({"pinnacle"})},
}


def _norm_label(value):
    return " ".join(str(value or "").strip().lower().split())


def canonical_origin(row):
    """Canonical book of the price the leg was ranked on, or None if unknown."""
    labels = {_norm_label(row.get(k)) for k in ("bookmaker", "_source")} - {""}
    if not labels:
        return None
    # Every stated label must name the same documented book; any unknown or
    # conflicting label makes the origin ambiguous.
    hits = [key for key, spec in _CANONICAL_BOOKS.items() if labels <= spec["labels"]]
    return hits[0] if len(hits) == 1 else None


def provider_id(value):
    """Strictly positive integer provider id, else None (no bool/float/inf/sign)."""
    if type(value) is int:
        return value if value > 0 else None
    if type(value) is str and value.isascii() and value.isdigit():
        number = int(value)
        return number if number > 0 else None
    return None


def _is_canonical(book_id, name, canon):
    spec = _CANONICAL_BOOKS.get(canon)
    bid = provider_id(book_id)
    return bool(spec) and bid is not None and bid in spec["apif_ids"] and _norm_label(name) in spec["apif_names"]


def _prob01(value):
    try:
        p = float(value)
    except (TypeError, ValueError):
        return None
    if not isfinite(p):
        return None
    p = p / 100.0 if p > 1.0 else p
    return p if 0.0 < p < 1.0 else None


def _existing_identity_conflict(row, fid, hid, aid, ko):
    """True if the row's stated identity disagrees with the API-Football match.

    An explicitly stated kickoff is an absolute time and is always compared
    (malformed counts as conflict; same instant with another offset is fine).
    Ids are only compared within the API-Football namespace; an id from another
    or an unstated provider cannot be verified and is never rebound.
    """
    if "kickoff" in row and row.get("kickoff") not in (None, ""):
        stated = row["kickoff"]
        seen = _stamp(stated.isoformat() if hasattr(stated, "isoformat") else stated)
        if seen is None or seen != ko:
            return True
    keys = ("fixture_id", "home_id", "away_id")
    if not any(str(row.get(k) or "").strip() for k in keys):
        return False
    if _norm_label(row.get("fixture_provider")) != APIF_PROVIDER:
        return True
    want = {"fixture_id": str(fid), "home_id": str(hid), "away_id": str(aid)}
    for key in keys:
        have = str(row.get(key) or "").strip()
        if have and have != want[key]:
            return True
    return False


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
                and provider_id(f.get("id")) and provider_id(ht.get("id")) and provider_id(at.get("id"))
                and provider_id(ht.get("id")) != provider_id(at.get("id"))
                and same_club(home, ht.get("name")) and same_club(away, at.get("name"))
                and (f.get("status") or {}).get("short") in ("NS", "TBD")):
            found.add((provider_id(f["id"]), provider_id(ht["id"]), provider_id(at["id"]), ko))
    if len(found) != 1:
        return row
    fid, hid, aid, ko = found.pop()
    if _existing_identity_conflict(row, fid, hid, aid, ko):
        return row  # fail closed: never rebind an existing identity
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
            if provider_id(book.get("id")) is None or not is_bookmaker_source(name):
                continue
            for market in book.get("bets") or []:
                if (str(market.get("name") or "").strip().lower() != bet_name
                        or provider_id(market.get("id")) is None):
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
                        quotes.append((rank, name, provider_id(book["id"]), provider_id(market["id"]),
                                       price, seen))
    if not quotes:
        return row
    # The leg was ranked on its own bookmaker's price. Prove that same
    # bookmaker's observed quote when API-Football carries it (explicit
    # canonical ids only); otherwise the general preference order applies.
    canon = canonical_origin(row)
    _, name, book_id, market_id, price, seen = min(
        quotes, key=lambda q: (not _is_canonical(q[2], q[1], canon), q[0], q[1]))
    out = {**row, "odds": price, "oddsYes": price, "bookmaker": name, "bookmaker_odds": price,
           "_source": name, "selection": selection, "fixture_id": str(fid),
           "fixture_provider": APIF_PROVIDER, "home_id": str(hid), "away_id": str(aid),
           "kickoff": ko.isoformat(), "quote_observed_at": seen.isoformat(),
           "quote_id": ":".join(map(str, (fid, book_id, market_id, value_name))),
           "quote_observed": True, "odds_observed": True, "price_estimated": False,
           "_no_real_odds": False,
           "receipt_same_book": bool(canon) and _is_canonical(book_id, name, canon)}
    # Price-dependent ranking metrics must describe the receipted quote.
    p = _prob01(row.get("probability") if row.get("probability") is not None
                else row.get("model_prob", row.get("prob")))
    for stale in ("edge", "edge_pct", "ev", "ev_pct"):
        out.pop(stale, None)
    if p is not None:
        edge = p - 1.0 / price
        out["edge"] = round(edge, 6)
        out["edge_pct"] = round(edge * 100.0, 2)
    return out
