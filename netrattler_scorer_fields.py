"""Always-complete player fields for saved Goal Hunter (scorer) tips.

Older rows (2026-09-09 .. 2026-10-31) were saved without player_name/player_team/prop_market even though the
name is in the tip_id and often in the Telegram text. This module normalizes new rows and powers a read-only backfill.
"""
from __future__ import annotations

import html
import re

_DATE = re.compile(r"_(\d{4}-\d{2}-\d{2})$")
_TEXT_PLAYER = re.compile(r"Spieler:\s*<b>([^<]+)</b>")
_TEXT_TEAM = re.compile(r"Team:[ \t]*([^\n<]+?)[ \t]*(?:\n|$)")


def _clean(value) -> str:
    return " ".join(html.unescape(str(value or "")).split())


def player_from_tip_id(tip_id: str, match: str) -> str:
    """scorer_<Player_Name>_<Home_vs_Away>_<date> -> 'Player Name' (only when the match part lines up)."""
    text = _DATE.sub("", str(tip_id or ""))
    if not text.startswith("scorer_"):
        return ""
    body = text[len("scorer_"):]
    suffix = "_" + _clean(match).replace(" ", "_")
    if suffix.strip("_") and body.endswith(suffix):
        return body[: -len(suffix)].replace("_", " ").strip()
    return ""


def scorer_fields(tip: dict, *, tip_id: str = "", message_text: str = "") -> dict:
    """Return player_name, player_team, prop_market/line/side for a scorer tip; empty strings never win."""
    name = _clean(tip.get("player") or tip.get("player_name") or tip.get("name"))
    if not name:
        found = _TEXT_PLAYER.search(message_text or "")
        name = _clean(found.group(1)) if found else ""
    if not name:
        name = player_from_tip_id(tip_id or tip.get("tip_id", ""), tip.get("match", ""))
    team = _clean(tip.get("team") or tip.get("player_team"))
    if not team:
        found = _TEXT_TEAM.search(message_text or "")
        team = _clean(found.group(1)) if found else ""
    return {"player_name": name or None, "player_team": team or None, "prop_market": "score", "prop_line": 0.5, "prop_side": "over"}
