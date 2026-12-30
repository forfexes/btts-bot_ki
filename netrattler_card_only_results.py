"""Ergebnis fuer gepostete Karten ohne eigenen Tipp-Datensatz.

Der Match-Card-Versand speichert nur die Karte (netrattler_match_cards), nicht
immer eine Zeile in `tips`. Solche Karten wurden nie abgerechnet. Hier wird nur
bewertet, was die Karte selbst belegt (Markt, Auswahl, Spiel, Datum) und wofuer
ein echtes Endergebnis vorliegt. Keine DB-Zeilen, keine neuen Telegram-Posts.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Callable, Dict, List, Sequence

# Auswahl -> nur die Seiten, die der Bot tatsaechlich spielt; alles andere bleibt offen.
_YES_MARKETS = {"btts", "over25", "btts_ht", "over15_ht"}
SUPPORTED = _YES_MARKETS | {"1x2"}


def _selection_ok(market: str, selection: str) -> bool:
    pick = str(selection or "").strip().lower()
    if market == "1x2":
        return pick in {"1", "x", "2"}
    return (pick == "yes"
            or (market == "over25" and pick in {"over 2.5", "over 2.5 tore"})
            or (market == "over15_ht" and pick in {"over 1.5 ht", "over 1.5 tore ht"}))


def _card_tip(card: Dict[str, Any]) -> Dict[str, Any] | None:
    entries = card.get("entries") or []
    if len(entries) != 1:
        return None
    try:
        market, entry = entries[0]
    except (TypeError, ValueError):
        return None
    market = str(market)
    if market not in SUPPORTED or not isinstance(entry, dict):
        return None
    if not _selection_ok(market, entry.get("tip")):
        return None
    match = str(card.get("match") or entry.get("match") or "")
    if entry.get("match") and entry["match"] != match:
        return None
    day = str(entry.get("date") or card.get("card_date") or "")[:10]  # fixture day wins
    if " vs " not in match or not day:
        return None
    return {"market": market, "market_group": market, "tip": str(entry.get("tip")),
            "match": match, "date": day, "league": entry.get("league", ""),
            "telegram_chat_id": card.get("chat_id"), "telegram_msg_id": card.get("message_id"),
            "odds": entry.get("odds") or entry.get("oddsYes")}


def open_card_tips(cards: Sequence[Dict[str, Any]], covered_messages: set, today: date,
                   days: int = 7) -> List[Dict[str, Any]]:
    """Offene, zugestellte Karten der letzten `days` Tage ohne Settlement-Zeile."""
    first, last = (today - timedelta(days=days)).isoformat(), today.isoformat()
    out = []
    for card in cards:
        if card.get("result") or not int(card.get("message_id") or 0) > 0:
            continue
        if (str(card.get("chat_id")), str(card.get("message_id"))) in covered_messages:
            continue
        tip = _card_tip(card)
        if tip and first <= tip["date"] < last:
            out.append(tip)
    return out


def settle_card_tips(tips: Sequence[Dict[str, Any]], results: Sequence[Dict[str, Any]],
                     find_result: Callable, settle_score_market: Callable) -> List[Dict[str, Any]]:
    """Pseudo-Settlement-Zeilen im Format von send_result_cards; nur win/loss."""
    rows, seen = [], set()
    for tip in tips:
        key = (tip.get("telegram_chat_id"), tip.get("telegram_msg_id"),
               tip["date"], tip["match"], tip["market"], tip["tip"])
        if key in seen:
            continue
        seen.add(key)
        result = find_result(tip, results)
        if not result:
            continue
        status, _reason = settle_score_market(tip, result)
        if status not in {"win", "loss"}:
            continue
        rows.append({"market_group": tip["market"], "status": status, "tip_payload": tip,
                     "tip_date": tip["date"], "match_result": result})
    return rows
