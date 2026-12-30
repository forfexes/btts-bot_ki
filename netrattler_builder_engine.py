#!/usr/bin/env python3
"""
NETRATTLER Builder Engine
=========================

Pure, testable builder selection layer for football player props and match markets.

It creates data-driven builder families from a normalized prop pool:
- Multi-player shot ladders (1+ / 2+ / 3+)
- Underdog shot ladders when match/team context is available
- Shots-on-target trios
- Fouls and tackles ladders
- Attacking mixed builders (shots, SOT, score/assist)
- Corner fusion builders (player props + one corner leg)
- Balanced cross-match builders

FIX40 adds keeper ladders, full 1+/2+/3+/4+/5+/6+ prop ladders, same-player correlations, player duels, match-market builders, mixed same-game builders and cross-match prop accas.

The module does not scrape. It consumes rows already gathered by btts_bot.py.
It never sends on import and can be unit-tested offline.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import unicodedata
from dataclasses import dataclass, asdict
from datetime import date, timedelta
from itertools import combinations
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

import requests


SOURCE_WEIGHT = {
    "supabasestatsadaptive": 1.00,
    "supabasematchstats": 0.98,
    "supabasestats": 0.96,
    "statz.ai": 0.92,
    "scoutingstats": 0.90,
    "pinnacle": 0.88,
    "supabasedb:pinnacle": 0.86,
    "statsbomb": 0.84,
    "fotmob": 0.78,
    "oddspedia": 0.74,
    "supabasedb": 0.72,
}

CATEGORY_ICON = {
    "shots": "💥",
    "sot": "🎯",
    "fouls": "👊",
    "fouls_won": "🧲",
    "tackles": "🛡️",
    "tackles_committed": "🛡️",
    "tackles_received": "🎯🛡️",
    "yellow_cards": "🟨",
    "sot_outside_box": "🎯",
    "shots_outside_box": "💥",
    "first_scorer": "🥇⚽",
    "last_scorer": "🏁⚽",
    "result": "🏆",
    "score": "⚽",
    "assist": "🅰️",
    "score_assist": "⚽🅰️",
    "team_corners": "🔵",
    "corners": "🔵",
    "match_corners": "🔵",
    "team_shots": "📈",
    "match_sot": "🎯",
    "team_cards": "🟨",
    "match_goals": "⚽",
    "btts": "⚽",
    "over_goals": "🎯",
    "offsides": "🚩",
    "goalkeeper_saves": "🧤",
    "double_chance": "🛡️",
    "match_cards": "🟨",
    "btts_ht": "⏱️⚽",
}

PLAYER_CATEGORIES = {
    "shots", "sot", "sot_outside_box", "shots_outside_box",
    "fouls", "fouls_won", "tackles", "tackles_committed",
    "tackles_received", "yellow_cards", "score", "first_scorer",
    "last_scorer", "assist", "score_assist", "result", "offsides",
    "goalkeeper_saves",
}

TEAM_CATEGORIES = {
    "team_corners", "corners", "match_corners",
    "team_shots", "match_sot", "match_goals",
    "team_cards", "match_cards", "btts", "btts_ht", "over_goals",
    "double_chance", "result", "half_goals_1st", "half_goals_2nd",
}


# (norm(player), category) -> letzte Spielwerte, neueste zuerst; von btts_bot befuellt, nur Anzeige.
LEG_HISTORY: Dict[Tuple[str, str], List[float]] = {}


def leg_hit_rate(leg: "PropLeg", n: int = 10) -> Optional[float]:
    """Trefferquote der Linie in den letzten n Spielen; None ohne ausreichende Historie."""
    series = (LEG_HISTORY.get((norm(leg.player), leg.category)) or [])[:n]
    if len(series) < 5:
        return None
    ln = float(leg.line or 1)
    need = int(ln) if ln == int(ln) else math.floor(ln) + 1
    return sum(1 for v in series if v >= need) / len(series)


def weak_leg(leg: "PropLeg") -> bool:
    """Bein unter der Mindest-Trefferquote (Standard 70 %) -> der Builder wird verworfen."""
    hr = leg_hit_rate(leg)
    if hr is None:
        # A real bookmaker quote alone does not establish recent player form.
        return leg.category in PLAYER_CATEGORIES - TEAM_CATEGORIES
    minimum = as_float(os.getenv("NETRATTLER_BUILDER_MIN_HIT", "0.70"), 0.70)
    if hr < minimum:
        return True
    # L15 guards against short-lived form spikes when 15 real games exist.
    # With 5-14 observed games retain the existing L10 behavior.
    series = LEG_HISTORY.get((norm(leg.player), leg.category)) or []
    if len(series) >= 15:
        l15_min = as_float(os.getenv("NETRATTLER_BUILDER_MIN_L15_HIT", "0.60"), 0.60)
        l15 = leg_hit_rate(leg, n=15)
        if l15 is None or l15 < l15_min:
            return True
    return False


def history_text(leg: "PropLeg", n: int = 10) -> str:
    """z. B. 'L10: 1,3,2,3,3,2,6,4,2,4 (2+ in 9/10)'; leer ohne echte Historie."""
    series = LEG_HISTORY.get((norm(leg.player), leg.category)) or []
    if len(series) < 5:
        return ""
    series = series[:n]
    ln = float(leg.line or 1)  # ganzzahlig = 'N+' (Ueber 2 -> 2+); Bruch 1.5 -> 2+
    need = int(ln) if ln == int(ln) else math.floor(ln) + 1
    hits = sum(1 for v in series if v >= need)
    seq = ",".join(str(v) for v in series)
    l5 = series[:5]
    l5_txt = f" · L5: {sum(1 for v in l5 if v >= need)}/{len(l5)}" if len(l5) == 5 else ""
    return f"L{len(series)}: {seq} ({need}+ in {hits}/{len(series)}){l5_txt}"


@dataclass(frozen=True)
class PropLeg:
    player: str
    team: str
    match: str
    league: str
    market: str
    category: str
    line: float
    odds: float
    probability: float
    source: str
    kickoff: str = ""
    hit_rate: float = 0.0
    games: int = 0
    quality: float = 0.0
    estimated: bool = False
    edge: float = 0.0
    fair_odds: float = 0.0
    # Keep original provider evidence available to the strict image/settlement
    # bridge. Empty fields stay unknown; never generate replacement receipt IDs.
    fixture_id: str = ""
    home_id: str = ""
    away_id: str = ""
    player_id: str = ""
    quote_id: str = ""
    quote_observed_at: str = ""
    odds_observed: Optional[bool] = None
    confirmed_starter: Optional[bool] = None
    player_photo_source: str = ""
    player_team_id: str = ""

    def key(self) -> Tuple[str, str, str, float]:
        return (norm(self.player), norm(self.match), self.category, round(self.line, 2))


@dataclass
class BuilderPick:
    builder_id: str
    style: str
    variant: str
    legs: List[PropLeg]
    total_odds: float
    stake: float
    estimated_odds: bool
    match_date: str
    market_group: str = "builder"

    @property
    def leg_count(self) -> int:
        return len(self.legs)

    @property
    def family(self) -> str:
        """Classify by the actual leg categories, not the style label, so a
        future style name never silently drifts out of sync with this.
        "match" = every leg is a team/match market (BTTS, goals, corners...),
        "player" = every leg is an individual player prop, "mixed" = both."""
        cats = {x.category for x in self.legs}
        is_team = bool(cats) and cats <= TEAM_CATEGORIES
        is_player = bool(cats) and cats <= PLAYER_CATEGORIES
        if is_team and not is_player:
            return "match"
        if is_player and not is_team:
            return "player"
        if is_team and is_player:
            # Ambiguous categories like "result" appear in both sets; a
            # builder made only of such legs still reads as a match builder.
            return "match"
        return "mixed"

    def to_row(self) -> Dict[str, Any]:
        return {
            "builder_id": self.builder_id,
            "tip_id": self.builder_id,
            "style": self.style,
            "variant": self.variant,
            "market_group": self.market_group,
            "match_date": self.match_date,
            "status": "pending",
            "stake": self.stake,
            "total_odds": self.total_odds,
            "estimated_odds": self.estimated_odds,
            "leg_count": self.leg_count,
            "legs": [asdict(x) for x in self.legs],
            "source": "calculated_builder_leg_product" if getattr(self,"formula_only",False) else "NETRATTLER_BUILDER_ENGINE",
        }


def norm(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value or "").lower().strip())
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return default


def as_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def market_line(market: str, fallback: float = 1.0) -> float:
    text = str(market or "")
    plus = re.search(r"(\d+(?:\.\d+)?)\s*\+", text)
    if plus:
        return as_float(plus.group(1), fallback)
    over = re.search(r"over\s*(\d+(?:\.\d+)?)", text, re.I)
    if over:
        # An over 1.5 market means 2+ occurrences.
        return math.floor(as_float(over.group(1), fallback)) + 1
    return fallback


def probability_from_row(row: Dict[str, Any]) -> float:
    candidates = [
        as_float(row.get("model_prob")),
        as_float(row.get("probability")),
        as_float(row.get("prob")),
        as_float(row.get("hit_rate")),
    ]
    normalized = []
    for value in candidates:
        if value <= 0:
            continue
        normalized.append(value / 100.0 if value > 1 else value)
    if normalized:
        return max(0.05, min(0.95, max(normalized)))
    odds = as_float(row.get("odds"))
    if odds > 1:
        return max(0.05, min(0.90, 1.0 / odds))
    return 0.50


def source_weight(source: str) -> float:
    source_norm = norm(source).replace(" ", "")
    for key, weight in SOURCE_WEIGHT.items():
        if key.replace(" ", "") in source_norm:
            return weight
    return 0.68


def quality_score(row: Dict[str, Any]) -> float:
    probability = probability_from_row(row)
    hit_rate = as_float(row.get("hit_rate"))
    hit_rate = hit_rate / 100.0 if hit_rate > 1 else hit_rate
    games = as_int(row.get("games") or row.get("sb_games"))
    sample = min(1.0, math.log(games + 1) / math.log(21)) if games > 0 else 0.15
    real_odds = 1.0 if str(row.get("source", "")).lower().startswith("pinnacle") else 0.55
    return round(
        probability * 0.48
        + max(hit_rate, probability) * 0.18
        + source_weight(str(row.get("source", ""))) * 0.18
        + sample * 0.10
        + real_odds * 0.06,
        4,
    )


def is_bookmaker_source(source: str) -> bool:
    raw = str(source or "").strip().lower()
    # SportsGameOdds parser emits sgo_<actual byBookmaker key> only for
    # available, numeric offered prices. Do not reject these observed quotes
    # merely because the bookmaker (e.g. FanDuel) is absent from this list.
    if re.fullmatch(r"sgo_[a-z0-9][a-z0-9_-]{1,60}", raw):
        return True
    s = norm(source).replace(" ", "")
    tokens = (
        "pinnacle", "kambi", "bet365", "1xbet", "22bet", "oddspedia",
        "oddsapi", "oddspapi", "betfair", "unibet", "betsson",
        "nordicbet", "888", "sportsbook", "bookmaker", "observed",
    )
    return any(token.replace(" ", "") in s for token in tokens)


def builder_pool_quote_counts(rows: Iterable[Dict[str, Any]]) -> Dict[str, int]:
    """Aggregates only; receipt fields present does not mean a card is eligible."""
    counts = {"model_only": 0, "missing_or_unverified_receipt": 0, "receipt_fields_present": 0}
    for row in rows:
        source = str(row.get("source") or row.get("_source") or row.get("bookmaker") or row.get("odds_source") or "")
        odds = as_float(row.get("odds") or row.get("pinnacle_odds") or row.get("bookmaker_odds") or row.get("decimal_odds") or row.get("oddsYes") or row.get("odd") or row.get("price"))
        if source == "model_line_fouls" and odds <= 1:
            counts["model_only"] += 1
            continue
        ids = [str(row.get(k) or "").strip() for k in (
            "fixture_id", "home_id", "away_id", "player_id", "player_team_id", "quote_id", "quote_observed_at")]
        estimated = any(row.get(k) for k in ("estimated", "estimated_odds", "synthetic", "_synthetic", "model_odds", "price_estimated", "price_calculated")) or str(row.get("price_type") or "").lower() in {"synthetic", "estimated", "model", "model_odds", "calculated_from_leg_odds", "derived_builder"}
        has_fields = (math.isfinite(odds) and odds > 1 and is_bookmaker_source(source)
                      and not estimated and row.get("price_estimated") is False
                      and row.get("quote_observed") is True and row.get("odds_observed") is not False
                      and all(ids) and ids[1] != ids[2])
        counts["receipt_fields_present" if has_fields else "missing_or_unverified_receipt"] += 1
    return counts


def select_player_enrichment_candidates(rows, cap, normalize_name, *, now=None, stats=None, model_lines=None,
                                        ambiguous_names_out=None):
    """Allocate an existing ML budget without starving resolved provider rows.

    Receipt-shaped rows alone never qualify for a card. Prioritize only the
    current exact output contracts of the existing Kambi->API-Football resolver
    and SGO native parser; the unchanged model, L15 and visual gates still
    decide whether any resulting leg is eligible. No I/O or extra budget.
    """
    from datetime import datetime, timedelta, timezone

    def utc(value):
        try:
            stamp = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
            return stamp.astimezone(timezone.utc) if stamp.tzinfo and stamp.utcoffset() is not None else None
        except (TypeError, ValueError, OverflowError):
            return None

    now = now if now is not None else datetime.now(timezone.utc)
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("timezone-aware clock required")

    # Use the existing pre-match card age; the resolver's 15-minute
    # issuance limit is checked at its source, not re-applied after a scan.
    try:
        age_minutes = float(os.getenv("NETRATTLER_QUOTE_MAX_AGE_MIN", "720"))
        max_age = timedelta(minutes=age_minutes) if math.isfinite(age_minutes) and age_minutes >= 0 else None
    except (TypeError, ValueError, OverflowError):
        max_age = None

    excluded = {
        "btts", "btts_ht", "over_goals", "result", "double_chance",
        "team_corners", "match_corners", "team_cards", "match_cards",
        "match_goals", "half_goals_1st", "half_goals_2nd",
    }

    def resolved(row, category, line):
        if builder_pool_quote_counts([row])["receipt_fields_present"] != 1:
            return None
        if row.get("odds_observed") is not True or isinstance(row.get("line"), bool):
            return None
        fields = ("fixture_id", "home_id", "away_id", "player_id", "player_team_id", "quote_id")
        ids = tuple(str(row.get(k) or "").strip() for k in fields)
        fixture, home, away, player, team, quote = ids
        if team not in (home, away):
            return None
        source = str(row.get("source") or "")
        provider = str(row.get("fixture_provider") or "")
        starts = [utc(row[k]) for k in ("kickoff", "commence_time", "_kickoff", "kickoff_utc",
                  "fixture_kickoff", "kickoff_at", "ko") if row.get(k)]
        observed = utc(row.get("quote_observed_at"))
        if not starts or None in starts or len(set(starts)) != 1 or observed is None:
            return None
        kickoff = starts[0]
        if max_age is None or not observed <= now < kickoff or now - observed > max_age:
            return None
        names = str(row.get("match") or "").split(" vs ")
        if len(names) != 2 or not row.get("team") or normalize_name(names[0]) == normalize_name(names[1]):
            return None
        selected = names[0 if team == home else 1]
        from netrattler_crest_identity import same_club
        if same_club(names[0], names[1]) or not same_club(row["team"], selected):
            return None
        # Both existing producers encode native outcome identity. A name-only
        #/synthetic/bare receipt-shaped row is not promoted to this priority.
        market = str(row.get("market") or "")
        over = re.search(r"\bOver\s+(\d+\.5)\s*$", market, re.I)
        if provider == "apifootball" and source.startswith("kambi_"):
            brand = source.removeprefix("kambi_")
            token = quote.split(":")
            from netrattler_prop_routing import valid_market
            if (row.get("bookmaker") not in (None, "", source)
                    or not re.fullmatch(r"[a-z0-9]+", brand) or not valid_market(category, market)
                    or len(token) != 6 or token[:2] != ["kambi", brand]
                    or not all(re.fullmatch(r"[1-9][0-9]*", x)
                               for x in (*ids[:5], *token[2:]))):
                return None
            # The existing Kambi bridge rewrites native half-line to explicit
            # N+ count, never infer it for an arbitrary integer/Asian market.
            if not over or float(over.group(1)) + .5 != line:
                return None
        elif provider == "sportsgameodds" and source.startswith("sgo_"):
            from netrattler_sgo_props import STAT_CATEGORY
            book = source.removeprefix("sgo_")
            prefix, suffix = fixture + ":", ":" + book
            if (not book or row.get("bookmaker") != source
                    or not quote.startswith(prefix) or not quote.endswith(suffix)
                    or len(quote) <= len(prefix) + len(suffix)):
                return None
            stat = market.split(" ", 1)[0]
            if STAT_CATEGORY.get(stat) != category:
                return None
            if over:
                if float(over.group(1)) + .5 != line:
                    return None
            elif not (market == stat + " 1+" and line == 1):
                return None
        else:
            return None
        return (provider, fixture, home, away, player, team, source, quote,
                observed.isoformat(), kickoff.isoformat(), category, line,
                market, float(row["odds"]))

    eligible = []
    # Legacy dedupe used names before checking receipt. Keep its behaviour
    # when no exact producer-backed row exists, and preserve distinct original
    # native receipts rather than collapsing them by a display key.
    identities = {}
    for row in rows:
        try:
            odds = float(row.get("odds") or 0)
            if not math.isfinite(odds) or odds <= 1:
                continue
            player = str(row.get("player") or "").strip()
            category = str(row.get("category") or "").strip()
            if not player or category in excluded:
                continue
            line = float(row.get("line") or .5)
            if not math.isfinite(line):
                continue
            key = (normalize_name(player), str(row.get("match") or ""), category, line)
        except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
            continue
        try:
            proof = resolved(row, category, line)
        except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
            proof = None  # retain the existing anonymous ranking path
        eligible.append((row, key, proof))
        if proof is not None:
            identities.setdefault(key[0], set()).add((proof[0], proof[4]))
    # A resolved collision is incompatible with name-keyed history. Do not
    # send any row for the ambiguous display name through legacy enrichment.
    ambiguous_names = {name for name, ids in identities.items() if len(ids) > 1}
    if ambiguous_names_out is not None:
        ambiguous_names_out.clear()
        ambiguous_names_out.update(ambiguous_names)
    if stats is not None:
        stats["ambiguous_native_name"] = sum(key[0] in ambiguous_names for _, key, _ in eligible)
    promoted = {key for _, key, proof in eligible
                if proof is not None and key[0] not in ambiguous_names}
    seen_proofs, seen_legacy, ranked = set(), set(), []
    for row, key, proof in eligible:
        if key[0] in ambiguous_names:
            continue
        if key in promoted:
            if proof is None or proof in seen_proofs:
                continue
            seen_proofs.add(proof)
            priority = True
        else:
            if key in seen_legacy:
                continue
            seen_legacy.add(key)
            priority = False
        ranked.append((row, priority))
    def rank(item):
        row, priority = item
        try:
            games = int(float(row.get("games") or 0))
        except (TypeError, ValueError, OverflowError):
            games = 0
        return (not priority, -games, abs(float(row["odds"]) - 2.0))
    ranked.sort(key=rank)
    selected = ranked[:max(0, cap)]
    # Only explicit native half-point Overs of non-binary count markets
    # have the same event as the Builder's integer N+ threshold. Keep this
    # private model lookup plan separate; never rewrite a quoted line/receipt.
    if model_lines is not None:
        model_lines.clear()
        coverage = {}
        def count(reason):
            coverage[reason] = coverage.get(reason, 0) + 1
        for row, priority in selected:
            if not priority:
                continue
            category = row.get("category")
            # Aggregate only fixed categories and bounded count lines. Never
            # include raw market labels, names, source IDs or provider payloads.
            known_categories = {"shots", "sot", "fouls", "fouls_won", "tackles_committed",
                                "score", "yellow_cards", "saves", "offsides"}
            bucket = category if category in known_categories else "other"
            observed_line = float(row["line"])
            line_bucket = str(int(observed_line)) if observed_line in (1, 2, 3, 4, 5, 6) else (
                "gt6" if observed_line > 6 else "other")
            count("selected_" + bucket + "_line_" + line_bucket)
            if category not in {
                "shots", "sot", "fouls", "fouls_won", "tackles_committed",
            }:
                count("translation_category_not_supported")
                continue
            market = str(row.get("market") or "")
            over = re.search(r"\bOver\s+(\d+\.5)\s*$", market, re.I)
            if not over or float(over.group(1)) + .5 != float(row["line"]):
                count("translation_over_contract_not_supported")
                continue
            label = " ".join(market[:over.start()].casefold().split())
            original_label = label
            if row.get("fixture_provider") == "apifootball":
                player = " ".join(str(row.get("player") or "").casefold().split())
                prefixed_player = bool(player and label.startswith(player + " "))
                if prefixed_player:
                    label = label[len(player)+1:]
                # Only the already resolved two-token participant may appear
                # again as "surname, first" in the native criterion. Do not
                # guess a partial/multi-token name or alter the receipt itself.
                reversed_name = False
                tokens = player.split()
                if prefixed_player and len(tokens) == 2 and tokens[0] != tokens[1] and all("," not in t for t in tokens):
                    surname_first = tokens[1] + ", " + tokens[0] + " "
                    if label.startswith(surname_first):
                        label = label[len(surname_first):]
                        reversed_name = True
                label = re.sub(r"^player(?:'s)?\s+", "", label)
                label = re.sub(r"^(?:total|number of)\s+", "", label)
                # The exact Kambi provider criterion suffix names the statistics vendor, not a counting scope.
                label = re.sub(r"\s+\(settled using opta data\)$", "", label)
                # Do not borrow a trained target for specialty or different
                # counting contracts (e.g. tackles won != total tackles).
                contracts = {
                    "shots": {"shot", "shots"},
                    "sot": {"shot on target", "shots on target"},
                    "fouls": {"foul committed", "fouls committed"},
                    "fouls_won": {"foul won", "fouls won", "fouls drawn"},
                    "tackles_committed": {"tackle", "tackles", "tackles made", "tackles committed"},
                }
                if label not in contracts[row["category"]]:
                    count("translation_kambi_label_not_supported")
                    # Fixed shape buckets only: never a label, name or ID.
                    # Exactly one name-form and one contract-form bucket per row.
                    if original_label.endswith(" (settled using opta data)"):
                        count("translation_kambi_unsupported_opta_suffix")
                    words = label.split()
                    if any(len(t) > 1 and t in words for t in tokens):
                        count("translation_kambi_unsupported_name_token_residual")
                    elif "," in label:
                        count("translation_kambi_unsupported_name_comma_residual")
                    elif reversed_name:
                        count("translation_kambi_unsupported_name_surname_first")
                    elif prefixed_player:
                        count("translation_kambi_unsupported_name_prefixed")
                    else:
                        count("translation_kambi_unsupported_name_not_prefixed")
                    padded = " " + label + " "
                    if any(label in forms for cat, forms in contracts.items() if cat != row["category"]):
                        count("translation_kambi_unsupported_contract_other_category")
                    elif any(" " + form + " " in padded for form in contracts[row["category"]]):
                        count("translation_kambi_unsupported_contract_with_extra_words")
                    else:
                        count("translation_kambi_unsupported_contract_other_form")
                    continue
                if reversed_name:
                    count("translation_kambi_exact_surname_first")
            # For an SGO receipt, resolved() already requires the exact
            # native statID, explicit over and matching source outcome.
            model_lines[id(row)] = float(over.group(1))
            count("translated_exact_native_line")
        if stats is not None:
            stats["native_model_coverage"] = coverage
    if stats is not None:
        stats["receipt_candidates"] = sum(priority for _, priority in ranked)
        stats["receipt_selected"] = sum(priority for _, priority in selected)
    return [row for row, _ in selected]

def select_builder_window_cohort(rows, contexts, target_day, win_start, win_end, *, now):
    """Reuse one engine call: tomorrow only if its verified cohort is exclusive.

    Mixed-date generation needs a shared cross-date ranking and dedupe budget;
    do not create a second engine invocation or relabel unverified rows here.
    """
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    def stamp(value):
        try:
            d = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
            return d if d.tzinfo is not None and d.utcoffset() is not None else None
        except (TypeError, ValueError, OverflowError):
            return None

    legacy = (str(target_day), rows, contexts)
    try:
        today = date.fromisoformat(str(target_day))
        tomorrow = (today + timedelta(days=1)).isoformat()
        tz = ZoneInfo("Europe/Zurich")
        now, start, end = stamp(now), stamp(win_start), stamp(win_end)
        if not (now and start and end and max(now, start) < end
                and now.astimezone(tz).date() == today):
            return legacy
    except (TypeError, ValueError, OverflowError):
        return legacy

    next_rows = []
    fixture_scope = {}
    for row in rows:
        if not isinstance(row, dict) or builder_pool_quote_counts([row])["receipt_fields_present"] != 1:
            continue
        # No fallback from game names or midnight inference; only original
        # provider identity and mutually agreeing offset-aware timestamps.
        provider = str(row.get("fixture_provider") or "").strip().casefold()
        fixture, home, away, player_team = (str(row.get(k) or "").strip()
            for k in ("fixture_id", "home_id", "away_id", "player_team_id"))
        kickoff_fields = [row[k] for k in ("kickoff", "commence_time", "_kickoff",
                           "kickoff_utc", "fixture_kickoff", "kickoff_at", "ko") if row.get(k)]
        kickoff_values = {stamp(value) for value in kickoff_fields}
        observed = stamp(row.get("quote_observed_at"))
        if (not provider or player_team not in (home, away) or not kickoff_values
                or None in kickoff_values or len(kickoff_values) != 1 or not observed):
            return legacy  # a complete-shaped but ambiguous receipt blocks date switching
        kickoff = next(iter(kickoff_values))
        if observed > now or observed >= kickoff:
            return legacy
        scope = (provider, fixture)
        identity = (home, away, kickoff)
        if scope in fixture_scope and fixture_scope[scope] != identity:
            return legacy
        fixture_scope[scope] = identity
        if not (max(start, now) <= kickoff < end and kickoff > now):
            continue
        if kickoff.astimezone(tz).date().isoformat() != tomorrow:
            return legacy
        next_rows.append(row)
    if not next_rows:
        return legacy
    # Name-only match contexts carry no exact fixture/date key, so do not
    # apply today's contextual assumptions to a different calendar day.
    return tomorrow, next_rows, []


def max_sane_leg_odds(category: str) -> float:
    """Sanity ceiling for one observed decimal quote.

    This is not a value filter. It only prevents parser/unit mistakes (e.g.
    145.0 being treated as a normal BTTS/corner/result leg) from poisoning
    builders and multi-combos.
    """
    category = str(category or "").lower()
    caps = {
        "btts": 6.0, "btts_ht": 10.0, "over_goals": 8.0,
        "half_goals_1st": 10.0, "half_goals_2nd": 10.0,
        "result": 8.0, "double_chance": 5.0,
        "team_corners": 10.0, "corners": 10.0, "match_corners": 10.0,
        "team_cards": 12.0, "match_cards": 12.0,
        "team_shots": 12.0, "match_sot": 12.0, "match_goals": 10.0,
        "shots": 15.0, "sot": 15.0, "sot_outside_box": 20.0,
        "shots_outside_box": 20.0, "fouls": 20.0, "fouls_won": 20.0,
        "tackles": 20.0, "tackles_committed": 20.0, "tackles_received": 20.0,
        "yellow_cards": 25.0, "offsides": 20.0, "goalkeeper_saves": 20.0,
        "assist": 25.0, "score_assist": 30.0,
        "score": 35.0, "first_scorer": 50.0, "last_scorer": 50.0,
    }
    try:
        fallback = max(2.0, as_float(os.getenv("NETRATTLER_BUILDER_MAX_LEG_ODDS", "25.0"), 25.0))
    except Exception:
        fallback = 25.0
    return float(caps.get(category, fallback))


def max_sane_builder_odds(style: str, variant: str) -> float:
    """Style-aware total-odds ceiling.

    High-risk/lottery families keep a wide ceiling, while anything labelled
    SAFE/VALUE from match markets must remain a normal usable builder.
    """
    env_global = as_float(os.getenv("NETRATTLER_BUILDER_MAX_ODDS", "0"), 0.0)
    if env_global > 0:
        return env_global

    tag = f"{style} {variant}".upper()
    if any(x in tag for x in ("LOTTERY", "HIGH ODDS", "BOOKING LADDER", "HIGH LINE")):
        return max(100.0, as_float(os.getenv("NETRATTLER_BUILDER_LOTTERY_MAX_ODDS", "5000"), 5000.0))
    if any(x in tag for x in ("MATCH BUILDER", "TEAM BUILDER", "SAME MATCH AVAILABLE", "CORNER FUSION")):
        return max(10.0, as_float(os.getenv("NETRATTLER_BUILDER_STANDARD_MAX_ODDS", "75"), 75.0))
    return max(25.0, as_float(os.getenv("NETRATTLER_BUILDER_FALLBACK_MAX_ODDS", "250"), 250.0))


_LAST_REJECT = ['']
# Only used by receipt-funnel diagnostics; never participates in eligibility.
_LAST_MIN_EDGE_BUCKETS = [None]


def normalize_prop(row: Dict[str, Any]) -> Optional[PropLeg]:
    _LAST_MIN_EDGE_BUCKETS[0] = None
    player = str(row.get("player") or row.get("selection") or "").strip()
    match = str(row.get("match") or row.get("fixture") or "").strip()
    market = str(row.get("market") or row.get("type") or "").strip()
    category = str(row.get("category") or "").strip().lower()
    category = {
        "booked": "yellow_cards",
        "cards": "yellow_cards",
        "fouls_committed": "fouls",
        "fouls_drawn": "fouls_won",
        "tackles_made": "tackles_committed",
        "tackles_won": "tackles_committed",
        "tackled": "tackles_received",
        "saves": "goalkeeper_saves",
        "keeper_saves": "goalkeeper_saves",
        "goalkeeper_save": "goalkeeper_saves",
        "goalkeeper_saves": "goalkeeper_saves",
        "cards_total": "match_cards",
        "total_cards": "match_cards",
        "match_cards": "match_cards",
        "double_chance": "double_chance",
        "btts_ht": "btts_ht",
    }.get(category, category)
    if not player or not match or not market or not category:
        _LAST_REJECT[0] = 'r1'
        return None
    if category not in PLAYER_CATEGORIES | TEAM_CATEGORIES:
        _LAST_REJECT[0] = 'r2'
        return None
    line = as_float(row.get("line"), market_line(market, 1.0))
    # Builder bets require a real offered bookmaker price. Never turn fair/model odds into a quote.
    odds = as_float(row.get("odds") or row.get("pinnacle_odds") or row.get("bookmaker_odds") or row.get("decimal_odds") or row.get("oddsYes") or row.get("odd") or row.get("price"))
    probability = probability_from_row(row)
    if odds <= 1 or odds > max_sane_leg_odds(category):
        _LAST_REJECT[0] = 'r3'
        return None
    quote_source = str(row.get("source") or row.get("_source") or row.get("bookmaker") or row.get("odds_source") or "")
    if not is_bookmaker_source(quote_source):
        _LAST_REJECT[0] = 'r4'
        return None
    estimated = bool(row.get("estimated") or row.get("estimated_odds") or
                     row.get("synthetic") or row.get("_synthetic") or row.get("model_odds") or
                     row.get("price_estimated") or row.get("price_calculated") or
                     str(row.get("price_type") or "").lower() in
                     {"synthetic", "estimated", "model", "model_odds", "calculated_from_leg_odds", "derived_builder"})
    if estimated or row.get("odds_observed") is False or row.get("quote_observed") is False:
        _LAST_REJECT[0] = 'r5'
        return None
    fair_odds = as_float(row.get("fair_odds")) or (1.0 / probability if probability > 0 else 0.0)

    # SAFE ROLLBACK: before the FIX36 strict-edge gate, real observed player
    # props were allowed into the Builder pool even when no independent player
    # model/history was available. V37 accidentally converted those to implied
    # probability -> 0% edge -> rejected 623/624 legs. Restore compatibility.
    # Only probabilities with explicit independent provenance may create model edge.
    # Raw bookmaker-derived "prob"/"probability" values (e.g. Pinnacle 95% of
    # implied probability) are market context, not an independent model signal.
    probability_source = norm(
        row.get("probability_source")
        or row.get("model_source")
        or row.get("history_source")
        or ""
    )
    has_independent_probability = (
        as_float(row.get("model_prob")) > 0
        or any(token in probability_source for token in (
            "model", "history", "empirical", "fbref", "statsbomb", "fotmob", "supabase"
        ))
    )
    edge = as_float(row.get("edge_pct") or row.get("edge"))
    if 0 < abs(edge) < 1:
        edge *= 100.0
    if edge == 0 and probability > 0 and has_independent_probability:
        edge = (probability * odds - 1.0) * 100.0
    elif not has_independent_probability:
        edge = 0.0  # do not pretend bookmaker-implied probability is model edge

    strict_edge = str(os.getenv("NETRATTLER_BUILDER_STRICT_EDGE", "false")).lower() in {"1", "true", "yes", "on"}
    if strict_edge:
        min_edge = as_float(os.getenv("NETRATTLER_BUILDER_MIN_LEG_EDGE", "2.0"), 2.0)
        max_edge = as_float(os.getenv("NETRATTLER_BUILDER_MAX_LEG_EDGE", "35.0"), 35.0)
        if edge < min_edge or edge > max_edge:
            _LAST_REJECT[0] = 'r6'
            return None
    # Preserve observed selection precision (Kambi supplies milliodds).
    # Keep anonymous legacy rounding unchanged; this is not a receipt grant.
    source_receipt = ((row.get("odds_observed") is True or row.get("quote_observed") is True)
                      and all(str(row.get(k) or "").strip() for k in (
                          "fixture_id", "home_id", "away_id", "player_id", "quote_id",
                          "quote_observed_at"))
                      and str(row["home_id"]).strip() != str(row["away_id"]).strip())
    return PropLeg(
        player=player[:100],
        team=str(row.get("team") or "")[:100],
        match=match[:180],
        league=str(row.get("league") or "")[:100],
        market=market[:160],
        category=category,
        line=line,
        odds=odds if source_receipt else round(odds, 2),
        probability=round(probability, 4),
        source=quote_source[:80],
        kickoff=str(row.get("kickoff") or row.get("commence_time") or row.get("_kickoff") or row.get("kickoff_utc") or row.get("fixture_kickoff") or row.get("kickoff_at") or row.get("ko") or "")[:40],
        hit_rate=as_float(row.get("hit_rate")),
        games=as_int(row.get("games") or row.get("sb_games")),
        quality=quality_score(row),
        estimated=estimated,
        edge=round(edge, 2),
        fair_odds=round(fair_odds, 2),
        fixture_id=str(row.get("fixture_id") or row.get("event_id") or ""),
        home_id=str(row.get("home_id") or ""),
        away_id=str(row.get("away_id") or ""),
        player_id=str(row.get("player_id") or ""),
        quote_id=str(row.get("quote_id") or ""),
        quote_observed_at=str(row.get("quote_observed_at") or ""),
        odds_observed=(True if row.get("odds_observed") is True or row.get("quote_observed") is True else None),
        confirmed_starter=row.get("confirmed_starter") if type(row.get("confirmed_starter")) is bool else None,
        player_photo_source=str(row.get("player_photo_source") or ""),
        player_team_id=str(row.get("player_team_id") or ""),
    )


_NON_PLAYER_NAME = re.compile(r"amount of goals|total goals|either team|both teams|first team|correct score|odd/even|\\b(draw|over|under)\\b")


def deduplicate_props(rows: Iterable[Dict[str, Any]]) -> List[PropLeg]:
    # Legacy history uses a name/category key rather than an athlete ID. Keep
    # the existing conservative collapse for rows lacking fixture evidence.
    # Only split exact source-backed fixtures of the *same* athlete; different
    # player IDs under a shared name are unsafe for the name-keyed history.
    from datetime import datetime, timezone

    def receipt_identity(leg, row):
        if not (leg.odds_observed is True and all(
                (leg.fixture_id, leg.home_id, leg.away_id, leg.player_id,
                 leg.quote_id, leg.quote_observed_at, leg.kickoff))
                and leg.home_id != leg.away_id):
            return None
        try:
            kickoff = datetime.fromisoformat(leg.kickoff.replace("Z", "+00:00"))
            observed = datetime.fromisoformat(leg.quote_observed_at.replace("Z", "+00:00"))
            if not kickoff.tzinfo or not observed.tzinfo or observed >= kickoff:
                return None
        except (TypeError, ValueError, OverflowError):
            return None
        return (str(row.get("fixture_provider") or "").strip().casefold(),
                leg.fixture_id, leg.home_id, leg.away_id,
                kickoff.astimezone(timezone.utc).isoformat())

    def exact_label(value):
        return " ".join(unicodedata.normalize("NFC", str(value or "")).casefold().split())

    def rank(item):
        has_receipt = (item.odds_observed is True and all(
            (item.fixture_id, item.home_id, item.away_id, item.player_id,
             item.quote_id, item.quote_observed_at, item.kickoff)))
        # Last component breaks genuine ties independently of source order.
        # Always choose one complete original leg; never merge fields.
        return (has_receipt, item.quality, not item.estimated, item.odds,
                json.dumps(asdict(item), sort_keys=True, ensure_ascii=True))

    def unambiguous(entries):
        contracts = {contract for _, contract, _ in entries}
        if len(contracts) > 1 and any(contracts):
            return False
        # The engine has only one yellow-card category. Do not arbitrate
        # differently worded card contracts (e.g. booking vs yellow vs red/
        # points) on price; there is no distinct settlement representation.
        if entries[0][0].category == "yellow_cards":
            if len({exact_label(leg.market) for leg, _, _ in entries}) != 1:
                return False
        return True

    player_buckets = {}
    team_best = {}
    name_ids = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        leg = normalize_prop(row)
        if not leg:
            continue
        if leg.category not in PLAYER_CATEGORIES:
            key = leg.key()
            old = team_best.get(key)
            if old is None or rank(leg) > rank(old):
                team_best[key] = leg
            continue
        if _NON_PLAYER_NAME.search(str(leg.player).lower()):
            continue
        name = norm(leg.player)
        identity = receipt_identity(leg, row)
        if identity is not None:
            name_ids.setdefault(name, set()).add((identity[0], leg.player_id))
        player_buckets.setdefault((name, leg.category, leg.line), []).append(
            (leg, exact_label(row.get("provider_contract")), identity))

    best = list(team_best.values())
    for (name, _, _), entries in player_buckets.items():
        if len(name_ids.get(name, ())) > 1:
            continue  # ambiguous athlete history, even across different categories
        backed = [entry for entry in entries if entry[2] is not None]
        if not backed:
            if unambiguous(entries):
                best.append(max((entry[0] for entry in entries), key=rank))
            continue
        # Conflicting official fixture metadata is not multiple fixtures.
        fixtures_by_id = {}
        ids_by_fixture = {}
        by_fixture = {}
        for entry in backed:
            fixture = entry[2]
            fixtures_by_id.setdefault(fixture[:2], set()).add(fixture[2:])
            ids_by_fixture.setdefault((fixture[0], *fixture[2:]), set()).add(fixture[1])
            by_fixture.setdefault(fixture, []).append(entry)
        # Without a declared identity namespace, even equally spelled IDs
        # across fixtures do not prove the same athlete. Keep one-fixture
        # legacy receipt selection only.
        if len(by_fixture) > 1 and any(not fixture[0] for fixture in by_fixture):
            continue
        for fixture, exact_entries in by_fixture.items():
            if len(fixtures_by_id[fixture[:2]]) != 1 or len(ids_by_fixture[(fixture[0], *fixture[2:])]) != 1:
                continue
            if unambiguous(exact_entries):
                best.append(max((entry[0] for entry in exact_entries), key=rank))
    legs = sorted(best, key=lambda x: (x.quality, x.probability, rank(x)), reverse=True)
    if _LEG_FILTER is not None:
        # Nur Beine kombinieren, die die Karten-Pruefung bestehen koennen; sonst wird
        # jeder Builder erst beim Senden verworfen. Gilt fuer alle Builder-Stile.
        legs = [x for x in legs if _LEG_FILTER(x)]
        FUNNEL['after_card_gate'] = len(legs)
    return legs


_LEG_FILTER: Optional[Callable[[Any], bool]] = None


def parse_match(match: str) -> Tuple[str, str]:
    for separator in (" vs ", " v ", " - "):
        if separator in str(match):
            home, away = str(match).split(separator, 1)
            return home.strip(), away.strip()
    return "", ""


def _context_for_match(match: str, contexts: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    target = norm(match)
    for row in contexts or []:
        candidate = norm(row.get("match") or row.get("fixture") or "")
        if candidate == target or (candidate and (candidate in target or target in candidate)):
            return row
    return {}


def underdog_team(match: str, contexts: Sequence[Dict[str, Any]]) -> str:
    context = _context_for_match(match, contexts)
    explicit = str(context.get("underdog_team") or context.get("underdog") or "").strip()
    if explicit:
        return explicit
    home, away = parse_match(match)
    home_odds = as_float(context.get("home_odds") or context.get("odds_home") or context.get("home_win_odds") or context.get("homeOdds"))
    away_odds = as_float(context.get("away_odds") or context.get("odds_away") or context.get("away_win_odds") or context.get("awayOdds"))
    if home and away and home_odds > 1 and away_odds > 1:
        if abs(home_odds - away_odds) >= 0.25:
            return home if home_odds > away_odds else away
    home_prob = as_float(context.get("home_prob") or context.get("home_probability") or context.get("home_win_probability") or context.get("homeWinProb"))
    away_prob = as_float(context.get("away_prob") or context.get("away_probability") or context.get("away_win_probability") or context.get("awayWinProb"))
    if home_prob > 1: home_prob /= 100.0
    if away_prob > 1: away_prob /= 100.0
    if home and away and home_prob > 0 and away_prob > 0 and abs(home_prob-away_prob) >= 0.08:
        return home if home_prob < away_prob else away
    favorite = str(context.get("favorite_team") or context.get("favorite") or "").strip()
    if favorite and home and away:
        return away if norm(favorite) == norm(home) else home
    return ""


def team_matches(leg_team: str, desired_team: str) -> bool:
    a, b = norm(leg_team), norm(desired_team)
    return bool(a and b and (a == b or a in b or b in a))


def total_odds(legs: Sequence[PropLeg]) -> float:
    result = 1.0
    for leg in legs:
        result *= max(1.01, leg.odds)
    return round(result, 2)


def builder_formula(pick, *, conditional_probabilities=None,
                    joint_observations=None, observed_ticket=None):
    """Recalculate real Builder model/fair odds, without fake bookmaker price.

    Same-game markets (shots, fouls, tackles, cards, goals) may be correlated:
    their probabilities are NEVER multiplied without a source-based chain
    probability or an observed shared historical event sample.
    """
    from premium_joint_formula import estimate_combo
    rows=[]
    for leg in (pick.get("legs",[]) if isinstance(pick,dict)
                else getattr(pick,"legs",[]) or []):
        field=(lambda name: leg.get(name) if isinstance(leg,dict)
               else getattr(leg,name,None))
        rows.append({
            "game":field("match") or field("game"),
            "event_id":field("event_id"),
            "odds":field("odds"),
            "model_probability":field("probability"),
            "odds_observed":field("odds_observed") is True,
        })
    return estimate_combo(rows,
        conditional_probabilities=conditional_probabilities,
        joint_observations=joint_observations,
        observed_ticket=observed_ticket,
        allow_missing_leg_prices=True)


def builder_signature(style: str, legs: Sequence[PropLeg], match_date: str) -> str:
    tokens = sorted(f"{norm(x.match)}|{norm(x.player)}|{x.category}|{x.line}" for x in legs)
    raw = f"{match_date}|{style}|" + "||".join(tokens)
    return "nb_" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:24]


def valid_builder(legs: Sequence[PropLeg], min_legs: int = 2, max_legs: int = 7) -> bool:
    max_legs = min(7, as_int(os.getenv("NETRATTLER_BUILDER_MAX_LEGS", "7"), 7))  # max 7 owner-original rows
    if not (min_legs <= len(legs) <= max_legs):
        return False
    keys = [x.key() for x in legs]
    if len(keys) != len(set(keys)):
        return False
    # Prevent the low-probability same-player scorer + card stack.
    by_player: Dict[str, set] = {}
    for leg in legs:
        by_player.setdefault(norm(leg.player), set()).add(leg.category)
    for cats in by_player.values():
        if cats & {"score", "score_assist"} and "yellow_cards" in cats:
            return False
    return True


def _best_distinct_players(legs: Sequence[PropLeg], count: int = 3) -> List[PropLeg]:
    out: List[PropLeg] = []
    used = set()
    for leg in sorted(legs, key=lambda x: (x.quality, x.probability), reverse=True):
        key = norm(leg.player)
        if key in used:
            continue
        out.append(leg)
        used.add(key)
        if len(out) >= count:
            break
    return out


def _derive_lower_line(leg: PropLeg, line: int, market_name: str, probability_floor: float) -> PropLeg:
    if leg.line <= line and int(round(leg.line)) == line:
        return leg
    # Conservative derived line from a higher verified line. This is marked estimated.
    probability = max(probability_floor, min(0.90, leg.probability + 0.12 * max(0, leg.line - line)))
    odds = round(max(1.08, min(2.20, 1.0 / probability)), 2)
    return PropLeg(
        player=leg.player,
        team=leg.team,
        match=leg.match,
        league=leg.league,
        market=market_name,
        category=leg.category,
        line=float(line),
        odds=odds,
        probability=round(probability, 4),
        source=leg.source + ":derived",
        kickoff=leg.kickoff,
        hit_rate=leg.hit_rate,
        games=leg.games,
        quality=round(min(1.0, leg.quality + 0.04), 4),
        estimated=True,
    )


def _make_builder(style: str, variant: str, legs: List[PropLeg], match_date: str, stake: float = 0.5) -> Optional[BuilderPick]:
    if not valid_builder(legs):
        return None
    odds = total_odds(legs)
    min_odds = max(
        as_float(os.getenv("NETRATTLER_BUILDER_MIN_ODDS", "1.75"), 1.75),
        as_float(os.getenv("NETRATTLER_PROP_BUILDER_MIN_ODDS", "0"), 0.0),
    )
    max_odds = max_sane_builder_odds(style, variant)
    if odds < min_odds or odds > max_odds:
        return None
    if any(x.estimated for x in legs):
        return None
    _strict_edge = str(os.getenv("NETRATTLER_BUILDER_STRICT_EDGE", "false")).lower() in {"1", "true", "yes", "on"}
    if _strict_edge and any(x.edge < as_float(os.getenv("NETRATTLER_BUILDER_MIN_LEG_EDGE", "2.0"), 2.0) for x in legs):
        return None
    # Einsatz automatisch nach Risikostufe. Explizit kleinere Stakes bleiben erhalten.
    auto_stake = 0.75 if odds <= 3.5 else 0.50 if odds <= 10 else 0.25 if odds <= 25 else 0.10
    stake = min(stake, auto_stake) if stake else auto_stake
    return BuilderPick(
        builder_id=builder_signature(style + variant, legs, match_date),
        style=style,
        variant=variant,
        legs=legs,
        total_odds=odds,
        stake=stake,
        estimated_odds=any(x.estimated for x in legs),
        match_date=match_date,
    )


def _shot_ladders(props: Sequence[PropLeg], contexts: Sequence[Dict[str, Any]], match_date: str) -> List[BuilderPick]:
    builders: List[BuilderPick] = []
    by_match: Dict[str, List[PropLeg]] = {}
    for leg in props:
        if leg.category == "shots":
            by_match.setdefault(leg.match, []).append(leg)

    for match, shot_props in by_match.items():
        dog = underdog_team(match, contexts)
        candidate_pool = [x for x in shot_props if not dog or team_matches(x.team, dog)]
        if len({norm(x.player) for x in candidate_pool}) < 3:
            candidate_pool = shot_props
        base = _best_distinct_players(candidate_pool, 3)
        if len(base) < 3:
            continue
        style = "UNDERDOG SHOT LADDER" if dog and all(team_matches(x.team, dog) for x in base) else "SHOT LADDER"

        safe = [_derive_lower_line(x, 1, "1+ Shot", 0.74) for x in base]
        value = [_derive_lower_line(x, 2, "2+ Shots", 0.58) for x in base if x.line >= 2 or x.probability >= 0.56]
        aggressive = [_derive_lower_line(x, 3, "3+ Shots", 0.42) for x in base if x.line >= 3 or x.probability >= 0.50]

        for variant, legs in (("SAFE 1+", safe), ("VALUE 2+", value), ("AGGRESSIVE 3+", aggressive)):
            if len(legs) == 3:
                pick = _make_builder(style, variant, legs, match_date, 0.75 if variant.startswith("SAFE") else 0.5)
                if pick:
                    builders.append(pick)
    return builders


def _category_trios(props: Sequence[PropLeg], match_date: str) -> List[BuilderPick]:
    """Same-match PAIR/TRIO ladders using only exact real bookmaker lines."""
    builders: List[BuilderPick] = []
    labels = {
        "shots": "SHOT LADDER", "sot": "SOT LADDER", "sot_outside_box": "OUTSIDE BOX SOT",
        "fouls": "FOUL PRESS", "fouls_won": "FOUL MAGNET", "tackles": "TACKLES",
        "tackles_committed": "TACKLES", "tackles_received": "TACKLES RECEIVED",
        "yellow_cards": "BOOKING LADDER", "goalkeeper_saves": "KEEPER SAVES",
    }
    groups: Dict[Tuple[str, str, float], List[PropLeg]] = {}
    for leg in props:
        if leg.category in labels and not leg.estimated and leg.odds > 1:
            groups.setdefault((leg.match, leg.category, leg.line), []).append(leg)
    for (match, category, line), candidates in groups.items():
        base = _best_distinct_players(candidates, 3)
        for size in ([2, 3] if len(base) >= 3 else [2] if len(base) == 2 else []):
            chosen = base[:size]
            risk = "SAFE" if line <= 1 else "VALUE" if line <= 2 else "HIGH" if line <= 4 else "LOTTERY"
            pick = _make_builder(labels[category], f"{risk} {line:g}+ · {size}L", chosen, match_date, 0.5)
            if pick:
                builders.append(pick)
    return builders

def _mixed_builders(props: Sequence[PropLeg], match_date: str) -> List[BuilderPick]:
    builders: List[BuilderPick] = []
    by_match: Dict[str, List[PropLeg]] = {}
    for leg in props:
        by_match.setdefault(leg.match, []).append(leg)

    for match, candidates in by_match.items():
        # One strong leg per category, distinct players where possible.
        ordered_categories = [
            "result", "score", "first_scorer", "shots", "sot",
            "fouls", "tackles_committed", "tackles_received",
            "team_cards", "yellow_cards", "score_assist"
        ]
        selected: List[PropLeg] = []
        used_players = set()
        for category in ordered_categories:
            pool = sorted((x for x in candidates if x.category == category), key=lambda x: x.quality, reverse=True)
            for leg in pool:
                player_key = norm(leg.player)
                if player_key in used_players and category not in {
                    "fouls", "tackles", "tackles_committed", "tackles_received"
                }:
                    continue
                selected.append(leg)
                used_players.add(player_key)
                break
            if len(selected) >= 4:
                break
        if len(selected) >= 3:
            pick = _make_builder("MIXED EDGE", "PLAYER MIX", selected[:4], match_date, 0.5)
            if pick:
                builders.append(pick)

        # Corner fusion: 2-3 player legs + exactly one team/corner leg.
        corner = next(iter(sorted((x for x in candidates if x.category in {"team_corners", "corners"}), key=lambda x: x.quality, reverse=True)), None)
        player_legs = _best_distinct_players([
            x for x in candidates if x.category in {
                "shots", "sot", "fouls", "fouls_won",
                "tackles", "tackles_committed", "tackles_received"
            }
        ], 3)
        if corner and len(player_legs) >= 2:
            fusion_legs = player_legs[:3] + [corner]
            pick = _make_builder("CORNER FUSION", "PLAYER + CORNERS", fusion_legs, match_date, 0.5)
            if pick:
                builders.append(pick)
    return builders




def _same_match_available_builders(
    props: Sequence[PropLeg], match_date: str
) -> List[BuilderPick]:
    """Build robust same-match builders from real quoted player props.

    The old version only tried a single prefix of the ranked legs. A couple of
    high-priced scorer/SOT legs could therefore push the combined price above
    the sane builder ceiling and yield zero builders despite dozens of valid
    same-match legs. This version searches several real-leg combinations and
    keeps the best usable pairs/triples without inventing prices.
    """
    builders: List[BuilderPick] = []
    by_match: Dict[str, List[PropLeg]] = {}
    for leg in props:
        by_match.setdefault(leg.match, []).append(leg)

    for match, candidates in by_match.items():
        if len(candidates) < 2:
            continue

        ordered = sorted(
            candidates,
            key=lambda x: (x.quality, x.probability, -x.odds),
            reverse=True,
        )

        # First preserve category diversity for the classic 2-5 leg builder.
        selected: List[PropLeg] = []
        used_keys = set()
        used_categories = set()
        for leg in ordered:
            key = (norm(leg.player), leg.category)
            if key in used_keys or leg.category in used_categories:
                continue
            selected.append(leg)
            used_keys.add(key)
            used_categories.add(leg.category)
            if len(selected) >= 5:
                break

        if len(selected) < 2:
            for leg in ordered:
                key = (norm(leg.player), leg.category)
                if key in used_keys:
                    continue
                selected.append(leg)
                used_keys.add(key)
                if len(selected) >= 5:
                    break

        seen_ids = set()
        for size in range(2, min(5, len(selected)) + 1):
            pick = _make_builder(
                "SAME MATCH AVAILABLE",
                f"{size} REAL LEGS",
                selected[:size],
                match_date,
                0.5 if size <= 3 else 0.25,
            )
            if pick and pick.builder_id not in seen_ids:
                builders.append(pick)
                seen_ids.add(pick.builder_id)

        # Robust fallback: search real pairs/triples instead of assuming that
        # the first ranked legs form a sane combined price. This is especially
        # important when the pool is mostly SOT + anytime-goalscorer markets.
        pool = ordered[:24]
        pair_candidates = []
        for i, a in enumerate(pool):
            for b in pool[i + 1:]:
                if (norm(a.player), a.category, a.line) == (norm(b.player), b.category, b.line):
                    continue
                if not valid_builder([a, b], min_legs=2):
                    continue
                product = a.odds * b.odds
                if product < 1.75 or product > max_sane_builder_odds("SAME MATCH AVAILABLE", "SAFE PAIR"):
                    continue
                score = (a.quality + b.quality, a.probability + b.probability, -product)
                pair_candidates.append((score, [a, b]))
        pair_candidates.sort(key=lambda row: row[0], reverse=True)

        for _, legs in pair_candidates[:4]:
            pick = _make_builder(
                "SAME MATCH AVAILABLE",
                "SAFE REAL PAIR",
                legs,
                match_date,
                0.5,
            )
            if pick and pick.builder_id not in seen_ids:
                builders.append(pick)
                seen_ids.add(pick.builder_id)
                if len(seen_ids) >= 4:
                    break

        # Try a practical 3-leg combination from the best successful pair.
        if pair_candidates:
            base = list(pair_candidates[0][1])
            for extra in pool:
                if extra in base:
                    continue
                candidate = base + [extra]
                if not valid_builder(candidate, min_legs=3):
                    continue
                pick = _make_builder(
                    "SAME MATCH AVAILABLE",
                    "3 REAL LEGS",
                    candidate,
                    match_date,
                    0.35,
                )
                if pick and pick.builder_id not in seen_ids:
                    builders.append(pick)
                    seen_ids.add(pick.builder_id)
                    break

    return builders


def _same_game_narratives(props: Sequence[PropLeg], match_date: str) -> List[BuilderPick]:
    """Screenshot-inspirierte Same-Game-Builder mit einer klaren Match-Hypothese."""
    builders: List[BuilderPick] = []
    by_match: Dict[str, List[PropLeg]] = {}
    for leg in props:
        by_match.setdefault(leg.match, []).append(leg)

    templates = [
        ("FAVORITE SCRIPT", ["result", "score", "shots", "sot"], 3),
        ("INTENSITY SCRIPT", ["team_cards", "yellow_cards", "fouls", "tackles_committed", "tackles_received"], 4),
        ("ATTACK SCRIPT", ["score", "shots", "sot", "sot_outside_box", "assist"], 4),
        ("MIDFIELD BATTLE", ["fouls", "fouls_won", "tackles_committed", "tackles_received", "yellow_cards"], 4),
    ]

    for match, candidates in by_match.items():
        for style, categories, max_legs in templates:
            selected: List[PropLeg] = []
            used_players = set()
            for category in categories:
                pool = sorted(
                    (x for x in candidates if x.category == category),
                    key=lambda x: (x.quality, x.probability, not x.estimated),
                    reverse=True,
                )
                for leg in pool:
                    pkey = norm(leg.player)
                    if pkey in used_players and category not in {
                        "fouls", "fouls_won", "tackles_committed", "tackles_received"
                    }:
                        continue
                    selected.append(leg)
                    used_players.add(pkey)
                    break
                if len(selected) >= max_legs:
                    break
            if len(selected) >= 2:
                pick = _make_builder(
                    style,
                    f"SAME GAME {len(selected)}L",
                    selected,
                    match_date,
                    0.5 if len(selected) <= 3 else 0.25,
                )
                if pick:
                    builders.append(pick)
    return builders



def _cross_match_builder(props: Sequence[PropLeg], match_date: str) -> List[BuilderPick]:
    best_by_match: Dict[str, PropLeg] = {}
    for leg in sorted(props, key=lambda x: (x.quality, x.probability), reverse=True):
        if leg.category not in {
            "shots", "sot", "fouls", "fouls_won", "tackles",
            "tackles_committed", "tackles_received", "score",
            "first_scorer", "score_assist"
        }:
            continue
        if leg.match not in best_by_match:
            best_by_match[leg.match] = leg
    legs = list(best_by_match.values())[:5]
    builders = []
    for size in (3, 4, 5):
        if len(legs) >= size:
            pick = _make_builder("CROSS MATCH", f"{size} LEGS", legs[:size], match_date, 0.5)
            if pick:
                builders.append(pick)
    return builders


def _team_correlation_builders(
    props: Sequence[PropLeg], match_date: str
) -> List[BuilderPick]:
    """
    Team Correlation Builder — wie Screenshot 4:
    BTTS HT + BTTS 2HT + Over 2 Goals HT/2HT aus demselben Spiel.
    Erkennt torreiches Profil und kombiniert passende Team-Märkte.
    """
    builders: List[BuilderPick] = []
    by_match: Dict[str, List[PropLeg]] = {}
    for leg in props:
        by_match.setdefault(leg.match, []).append(leg)

    TEAM_CATS = {"btts", "btts_ht", "over_goals", "over15_ht", "team_corners", "corners", "match_corners", "team_cards", "match_sot", "match_goals", "half_goals_1st", "half_goals_2nd"}

    for match, candidates in by_match.items():
        team_legs = [l for l in candidates if l.category in TEAM_CATS]
        if len(team_legs) < 2:
            continue

        # BTTS-Kombination: BTTS + BTTS HT (Screenshot 4 Stil)
        btts = [l for l in team_legs if l.category == "btts"]
        btts_ht = [l for l in team_legs if l.category == "btts_ht"]
        over_goals = [l for l in team_legs if l.category in {"over_goals", "over15_ht"}]
        corners = [l for l in team_legs if l.category in {"team_corners", "corners"}]

        # 1. BTTS Team Builder (BTTS + BTTS HT + Over Goals)
        combo1 = (btts[:1] + btts_ht[:1] + over_goals[:1])
        if len(combo1) >= 2:
            pick = _make_builder("TEAM BUILDER", "BTTS COMBO", combo1[:3], match_date, 0.5)
            if pick:
                builders.append(pick)

        # 2. Voller Korrelations-Builder (alle 4 Märkte wie Screenshot 4)
        combo2 = (btts[:1] + btts_ht[:1] + over_goals[:2])
        if len(combo2) >= 3:
            pick = _make_builder("TEAM BUILDER", "BTTS FULL CORR", combo2[:4], match_date, 0.5)
            if pick:
                builders.append(pick)

        # 3. Corners + BTTS (Eckball-Tore-Kombi)
        if corners and btts:
            combo3 = btts[:1] + corners[:1]
            if len(combo3) >= 2:
                pick = _make_builder("TEAM BUILDER", "BTTS + CORNERS", combo3, match_date, 0.5)
                if pick:
                    builders.append(pick)

        # 4. Half Goals Builder (1st Half + 2nd Half Goal Lines — Screenshot)
        half1 = [l for l in team_legs if l.category == "half_goals_1st"]
        half2 = [l for l in team_legs if l.category == "half_goals_2nd"]

        # BTTS HT + BTTS 2HT + Half Goals = 9.00 (Screenshot)
        combo_half = btts_ht[:1] + half1[:1] + half2[:1]
        if len(combo_half) >= 2:
            pick = _make_builder("TEAM BUILDER", "BTTS HT + HALF GOALS", combo_half, match_date, 0.5)
            if pick:
                builders.append(pick)

        # Full Half Goals: BTTS HT + BTTS 2HT + Over Goals HT + Over Goals 2HT = 13.00
        combo_full_half = btts[:1] + btts_ht[:1] + half1[:1] + half2[:1]
        if len(combo_full_half) >= 3:
            pick = _make_builder("TEAM BUILDER", "BTTS HALF CORR FULL", combo_full_half, match_date, 0.5)
            if pick:
                builders.append(pick)

        # 5. Match SOT + Goals (torreiche Spiele)
        match_sot = [l for l in team_legs if l.category == "match_sot"]
        match_goals = [l for l in team_legs if l.category == "match_goals"]
        if match_sot and match_goals:
            combo_sot = match_sot[:1] + match_goals[:1] + btts[:1]
            if len(combo_sot) >= 2:
                pick = _make_builder("TEAM BUILDER", "SOT + GOALS", combo_sot, match_date, 0.5)
                if pick:
                    builders.append(pick)

    return builders


def _high_odds_booking_builder(
    props: Sequence[PropLeg], match_date: str
) -> List[BuilderPick]:
    """
    High Odds Booking Ladder — High-Odds:
    2× Booked = ~15-30 (Quote 9/2–14/1)
    3× Booked = ~40-80 (Quote 55/1)
    4× Booked = ~150-400 (Quote 321/1)
    5× Booked = ~500-2000 (extreme)
    Einsatz: 0.1u für alle Varianten.
    """
    builders: List[BuilderPick] = []
    by_match: Dict[str, List[PropLeg]] = {}
    for leg in props:
        by_match.setdefault(leg.match, []).append(leg)

    for match, candidates in by_match.items():
        booking_legs = sorted(
            [l for l in candidates if l.category == "yellow_cards"],
            key=lambda x: x.quality, reverse=True
        )
        legs_pool = _best_distinct_players(booking_legs, 5)

        for size, label, min_odds, max_odds, stake in [
            (2, "2× BOOKED",      8.0,   60.0,  0.25),
            (3, "3× BOOKED HIGH", 15.0,  200.0, 0.10),
            (4, "4× BOOKED HIGH",   50.0,  800.0, 0.10),
            (5, "5× BOOKED LOTTERY",   200.0, 5000.0, 0.05),
        ]:
            if len(legs_pool) >= size:
                pick = _make_builder("BOOKING LADDER", label, legs_pool[:size], match_date, stake)
                if pick and min_odds <= pick.total_odds:
                    builders.append(pick)

    return builders


def _fouls_tackles_combo_builder(
    props: Sequence[PropLeg], match_date: str
) -> List[BuilderPick]:
    """
    Fouls + Tackles Combo — High-Odds (Screenshot: Haaland 3+ Fouls + Konsa 4+ Tackles = 170/1)
    Kombiniert hohe Fouls-Lines mit hohen Tackles-Lines für High-Odds Builder.
    """
    builders: List[BuilderPick] = []
    by_match: Dict[str, List[PropLeg]] = {}
    for leg in props:
        by_match.setdefault(leg.match, []).append(leg)

    for match, candidates in by_match.items():
        fouls = sorted(
            [l for l in candidates if l.category in {"fouls", "fouls_won"}],
            key=lambda x: x.quality, reverse=True
        )
        tackles = sorted(
            [l for l in candidates if l.category in {"tackles_committed", "tackles_received", "tackles"}],
            key=lambda x: x.quality, reverse=True
        )

        if not fouls or not tackles:
            continue

        # Fouls + Tackles (2-3 Spieler total, gemischte Märkte)
        for n_fouls, n_tackles in [(2, 1), (1, 2), (1, 1), (2, 2)]:
            selected = (
                [_derive_lower_line(l, 2, "2+ Fouls Committed", 0.44) for l in fouls[:n_fouls]] +
                [_derive_lower_line(l, 2, "2+ Tackles Committed", 0.44) for l in tackles[:n_tackles]]
            )
            selected = [l for l in selected if l is not None]
            if len(selected) >= 2 and valid_builder(selected):
                pick = _make_builder("FOULS + TACKLES", f"FOUL+TACKLE {len(selected)}L",
                                     selected, match_date, 0.1)
                if pick and 8.0 <= pick.total_odds:
                    builders.append(pick)
                    break

        # High-Line Variante (3+ Fouls, 4+ Tackles wie Screenshot)
        hi_fouls = [_derive_lower_line(l, 3, "3+ Fouls Committed", 0.25) for l in fouls[:2]]
        hi_tackles = [_derive_lower_line(l, 3, "3+ Tackles Committed", 0.25) for l in tackles[:2]]
        selected_hi = [l for l in hi_fouls + hi_tackles if l is not None]
        if len(selected_hi) >= 2:
            pick = _make_builder("FOULS + TACKLES", "HIGH LINE FOUL+TACKLE",
                                 selected_hi[:3], match_date, 0.1)
            if pick and 30.0 <= pick.total_odds:
                builders.append(pick)

    return builders


def _jk_multi_shot_builder(
    props: Sequence[PropLeg], match_date: str
) -> List[BuilderPick]:
    """
    High-Odds Multi-Shot Builder — Screenshot (France vs Spain):
    Olise 3+ Shots + Baena 2+ Shots + Olmo 3+ Shots + Porro 1+ Shots + Rodri 1+ Shots
    Bis zu 5 Spieler, gemischte Shot-Lines, hohe Quoten.
    """
    builders: List[BuilderPick] = []
    by_match: Dict[str, List[PropLeg]] = {}
    for leg in props:
        by_match.setdefault(leg.match, []).append(leg)

    for match, candidates in by_match.items():
        shot_legs = sorted(
            [l for l in candidates if l.category in {"shots", "sot", "sot_outside_box"}],
            key=lambda x: x.quality, reverse=True
        )
        pool = _best_distinct_players(shot_legs, 5)
        if len(pool) < 3:
            continue

        for size, label, min_odds, stake in [
            (3, "3-SHOT LADDER",  6.0,  0.25),
            (4, "4-SHOT LADDER", 15.0,  0.10),
            (5, "5-SHOT LADDER", 40.0,  0.10),
        ]:
            if len(pool) >= size:
                # Gemischte Lines: Top-Spieler höhere Line, Rest 1+
                legs_mixed = []
                for i, leg in enumerate(pool[:size]):
                    if i == 0 and leg.probability >= 0.50:
                        legs_mixed.append(_derive_lower_line(leg, 2, "2+ Shots", 0.45))
                    else:
                        legs_mixed.append(_derive_lower_line(leg, 1, "1+ Shot", 0.60))
                legs_mixed = [l for l in legs_mixed if l is not None]
                if len(legs_mixed) >= size:
                    pick = _make_builder("SHOT LADDER", label, legs_mixed, match_date, stake)
                    if pick and pick.total_odds >= min_odds:
                        builders.append(pick)

    return builders



def _outside_box_sot_builder(
    props: Sequence[PropLeg], match_date: str
) -> List[BuilderPick]:
    """
    SOT Outside Box Builder — wie Screenshot 2:
    2 Spieler mit 1+ SOT Outside the Box aus demselben Spiel = Quote ~20.
    Typisch für technische Mittelfeldspieler (Fabian Ruiz, Olise etc.)
    """
    builders: List[BuilderPick] = []
    by_match: Dict[str, List[PropLeg]] = {}
    for leg in props:
        by_match.setdefault(leg.match, []).append(leg)

    for match, candidates in by_match.items():
        outside = sorted(
            [l for l in candidates if l.category == "sot_outside_box"],
            key=lambda x: x.quality, reverse=True
        )
        if len(outside) < 2:
            continue

        legs = _best_distinct_players(outside, 3)
        for size in [2, 3]:
            if len(legs) >= size:
                pick = _make_builder("OUTSIDE BOX SOT", f"SOT OUTSIDE {size}L",
                                     legs[:size], match_date, 0.25)
                if pick and pick.total_odds >= 8.0:
                    builders.append(pick)
    return builders


def _full_profile_builder(
    props: Sequence[PropLeg], match_date: str
) -> List[BuilderPick]:
    """
    Full Profile Builder — High-Odds (Screenshot England vs Argentina):
    Messi To Score + Bellingham Score/Assist + 3× Tackles + Over Corners + Over SOT = 17.00

    Kombiniert das KOMPLETTE Spielprofil:
    1. Goalscorer/Score-or-Assist (1-2 Spieler)
    2. Defensive Midfield Tackles (2-3 Spieler)
    3. Match-Level Team-Märkte (Corners, SOT)
    """
    builders: List[BuilderPick] = []
    by_match: Dict[str, List[PropLeg]] = {}
    for leg in props:
        by_match.setdefault(leg.match, []).append(leg)

    for match, candidates in by_match.items():
        # 1. Goalscorer-Legs
        scorers = sorted(
            [l for l in candidates if l.category in {"score", "score_assist", "first_scorer"}],
            key=lambda x: x.quality, reverse=True
        )
        # 2. Tackle-Legs (defensive Sechser, Innenverteidiger)
        tackles = sorted(
            [l for l in candidates if l.category in
             {"tackles_committed", "tackles_received", "tackles"}],
            key=lambda x: x.quality, reverse=True
        )
        # 3. Team/Match Märkte
        team_mkt = sorted(
            [l for l in candidates if l.category in
             {"team_corners", "corners", "match_corners", "over_goals", "btts", "btts_ht", "match_sot", "match_goals", "team_cards"}],
            key=lambda x: x.quality, reverse=True
        )

        if not scorers or len(tackles) < 2:
            continue

        tackle_pool = _best_distinct_players(tackles, 3)

        # Variante A: Scorer + 2 Tackles + Corner/SOT (wie Screenshot)
        for n_tackles in [3, 2]:
            if len(tackle_pool) >= n_tackles:
                legs = scorers[:1] + tackle_pool[:n_tackles]
                if team_mkt:
                    legs += team_mkt[:1]
                if valid_builder(legs, min_legs=4):
                    pick = _make_builder("FULL PROFILE", f"SCORE+TACKLE+TEAM {len(legs)}L",
                                         legs, match_date, 0.5)
                    if pick and 6.0 <= pick.total_odds:
                        builders.append(pick)
                        break

        # Variante B: Score+Assist + Tackles (2 Goalscorer-Legs + 2 Tackles)
        if len(scorers) >= 2 and len(tackle_pool) >= 2:
            legs_b = scorers[:2] + tackle_pool[:2]
            if team_mkt:
                legs_b += team_mkt[:1]
            if valid_builder(legs_b, min_legs=4):
                pick = _make_builder("FULL PROFILE", "DUAL SCORER+TACKLE",
                                      legs_b, match_date, 0.5)
                if pick and 10.0 <= pick.total_odds:
                    builders.append(pick)

    return builders


def _goalscorer_combo_builder(
    props: Sequence[PropLeg], match_date: str
) -> List[BuilderPick]:
    """Goalscorer Combo: Messi To Score + Fouls/Cards/Tackles = 8.50"""
    builders: List[BuilderPick] = []
    by_match: Dict[str, List[PropLeg]] = {}
    for leg in props:
        by_match.setdefault(leg.match, []).append(leg)

    for match, candidates in by_match.items():
        scorers = sorted(
            [l for l in candidates if l.category in {"score", "first_scorer"}],
            key=lambda x: x.quality, reverse=True
        )
        if not scorers:
            continue

        # Anker-Legs: Fouls, Tackles, Bookings vom gleichen Spiel
        anchors = sorted(
            [l for l in candidates if l.category in
             {"fouls", "fouls_won", "yellow_cards", "tackles_committed",
              "sot", "shots", "team_cards", "btts"}],
            key=lambda x: x.quality, reverse=True
        )
        if not anchors:
            continue

        # Top Scorer + 1-2 Anker
        top_scorer = scorers[0]
        for n_anchors in [2, 1]:
            selected = [top_scorer] + anchors[:n_anchors]
            if valid_builder(selected):
                label = "GOALSCORER MIX" if n_anchors == 1 else "GOALSCORER + FOULS"
                pick = _make_builder("PLAYER BUILDER", label, selected, match_date, 0.5)
                if pick and 4.0 <= pick.total_odds:
                    builders.append(pick)
                    break
    return builders



def _goalkeeper_save_builders(props: Sequence[PropLeg], match_date: str) -> List[BuilderPick]:
    """Keeper ladders/pairs from real offered 2+/3+/4+/5+/6+ save lines."""
    out: List[BuilderPick] = []
    by_match: Dict[str, List[PropLeg]] = {}
    for leg in props:
        if leg.category == "goalkeeper_saves":
            by_match.setdefault(leg.match, []).append(leg)
    for match, legs in by_match.items():
        # One best real quote per keeper/line.
        for line in sorted({x.line for x in legs}):
            same_line = _best_distinct_players([x for x in legs if x.line == line], 2)
            if len(same_line) == 2:
                risk = "SAFE" if line <= 3 else "VALUE" if line <= 4 else "HIGH" if line <= 5 else "LOTTERY"
                pick = _make_builder("KEEPER SAVES", f"{risk} {line:g}+", same_line, match_date, 0.5)
                if pick:
                    out.append(pick)
        # Mixed keeper lines when two keepers have different best-value thresholds.
        best_by_keeper: Dict[str, PropLeg] = {}
        for leg in sorted(legs, key=lambda x: (x.edge, x.quality, x.probability), reverse=True):
            best_by_keeper.setdefault(norm(leg.player), leg)
        pair = list(best_by_keeper.values())[:2]
        if len(pair) == 2:
            pick = _make_builder("KEEPER SAVES", "BEST VALUE PAIR", pair, match_date, 0.5)
            if pick:
                out.append(pick)
    return out


def _same_player_correlation_builders(props: Sequence[PropLeg], match_date: str) -> List[BuilderPick]:
    """Same-player profiles such as booked+fouls and shots+fouls-won+tackles."""
    out: List[BuilderPick] = []
    groups: Dict[Tuple[str, str], List[PropLeg]] = {}
    for leg in props:
        if leg.player and leg.category in {"shots", "sot", "fouls", "fouls_won", "tackles", "tackles_committed", "yellow_cards"}:
            groups.setdefault((leg.match, norm(leg.player)), []).append(leg)
    for (_, _), legs in groups.items():
        best: Dict[str, PropLeg] = {}
        for leg in sorted(legs, key=lambda x: (x.edge, x.quality), reverse=True):
            best.setdefault(leg.category, leg)
        profiles = [
            ("BOOKED + FOULS", [best.get("yellow_cards"), best.get("fouls")]),
            ("SHOT + FOUL MAGNET", [best.get("shots"), best.get("fouls_won")]),
            ("FULL PLAYER PROFILE", [best.get("shots"), best.get("fouls_won"), best.get("tackles") or best.get("tackles_committed")]),
        ]
        for variant, maybe in profiles:
            chosen = [x for x in maybe if x is not None]
            if len(chosen) >= 2:
                pick = _make_builder("SAME PLAYER", variant, chosen, match_date, 0.35)
                if pick:
                    out.append(pick)
    return out


def _long_fouls_builders(props: Sequence[PropLeg], match_date: str) -> List[BuilderPick]:
    """4-9 leg same-game foul builders, preserving only independently qualified legs."""
    out: List[BuilderPick] = []
    by_match: Dict[str, List[PropLeg]] = {}
    for leg in props:
        if leg.category in {"fouls", "fouls_won"}:
            by_match.setdefault(leg.match, []).append(leg)
    for match, legs in by_match.items():
        ranked = sorted(legs, key=lambda x: (x.edge, x.quality, x.probability), reverse=True)
        selected: List[PropLeg] = []
        seen = set()
        for leg in ranked:
            key = (norm(leg.player), leg.category)
            if key in seen:
                continue
            seen.add(key); selected.append(leg)
            if len(selected) == 9:
                break
        for n in (4, 6, 9):
            if len(selected) >= n:
                pick = _make_builder("FOULS BUILDER", f"{n} LEGS", selected[:n], match_date, 0.2)
                if pick:
                    out.append(pick)
    return out



def _match_market_builders(props: Sequence[PropLeg], match_date: str) -> List[BuilderPick]:
    """Same-game builders from team/match markets plus optional qualified player legs.

    Supports the screenshot structures BTTS, double chance, goals/cards and player props.
    Only real quoted, positive-edge legs have survived normalize_prop at this point.
    """
    out: List[BuilderPick] = []
    by_match: Dict[str, List[PropLeg]] = {}
    team_families = {"btts", "btts_ht", "over_goals", "half_goals_1st", "half_goals_2nd",
                     "double_chance", "result", "team_cards", "match_cards", "team_shots",
                     "team_corners", "corners", "match_corners"}
    player_families = {"shots", "sot", "fouls", "fouls_won", "tackles",
                       "tackles_committed", "yellow_cards", "goalkeeper_saves",
                       "score", "assist", "score_assist"}
    for leg in props:
        by_match.setdefault(leg.match, []).append(leg)
    for match, legs in by_match.items():
        team = sorted([x for x in legs if x.category in team_families],
                      key=lambda x: (x.edge, x.quality, x.probability), reverse=True)
        players = sorted([x for x in legs if x.category in player_families],
                         key=lambda x: (x.edge, x.quality, x.probability), reverse=True)
        # one leg per team-market family, so we do not stack duplicate lines blindly
        distinct_team: List[PropLeg] = []
        seen_fam = set()
        for leg in team:
            if leg.category in seen_fam:
                continue
            seen_fam.add(leg.category); distinct_team.append(leg)
        if len(distinct_team) >= 2:
            for n, label in ((2, "SAFE"), (3, "VALUE"), (4, "HIGH")):
                if len(distinct_team) >= n:
                    pick = _make_builder("MATCH BUILDER", label, distinct_team[:n], match_date, 0.5)
                    if pick: out.append(pick)
        # Mixed same-game: team narrative + player props. Avoid duplicate player/category.
        mixed = distinct_team[:2]
        used = set()
        for leg in players:
            k=(norm(leg.player), leg.category)
            if k in used: continue
            used.add(k); mixed.append(leg)
            if len(mixed) >= 8: break
        for n, label in ((4, "MIXED SAFE"), (6, "MIXED VALUE"), (8, "MIXED HIGH")):
            if len(mixed) >= n:
                pick = _make_builder("SAME GAME MIXED", label, mixed[:n], match_date, 0.25)
                if pick: out.append(pick)
    return out


def _alternate_real_prop_builders(props: Sequence[PropLeg], match_date: str) -> List[BuilderPick]:
    """Produce additional, genuinely distinct bookmaker-priced player builders.

    Previously the same ranked prefix was regenerated every run and all picks
    were skipped as existing. This bounded pool explores other real quoted legs
    without changing odds, bypassing the quality gate, or changing old IDs.
    """
    groups: Dict[str, List[PropLeg]] = {}
    for leg in props:
        if (leg.category not in PLAYER_CATEGORIES or leg.category == "result"
                or leg.estimated or leg.edge < 0
                or not 1.15 <= leg.odds <= 4.5 or not norm(leg.player)):
            continue
        groups.setdefault(norm(leg.match), []).append(leg)

    builders: List[BuilderPick] = []
    for match_legs in groups.values():
        pool = sorted(
            match_legs,
            key=lambda x: (x.quality, x.probability, x.edge, -x.odds),
            reverse=True,
        )[:12]
        if len({norm(x.player) for x in pool}) < 2:
            continue
        for size, ceiling in ((2, 8.0), (3, 18.0)):
            scored: List[Tuple[Tuple[float, float, float], BuilderPick]] = []
            for legs in combinations(pool, size):
                # One quote per real player: no incompatible alternate lines,
                # same-player parlay stacks, or copies of a fake derived price.
                if len({norm(x.player) for x in legs}) != size:
                    continue
                pick = _make_builder(
                    "PLAYER PROP ALTERNATE", f"{size} REAL LEGS",
                    list(legs), match_date, 0.25,
                )
                if not pick or pick.total_odds > ceiling:
                    continue
                score = (
                    sum(x.quality for x in legs) / size,
                    sum(x.probability for x in legs) / size,
                    -pick.total_odds,
                )
                scored.append((score, pick))
            scored.sort(key=lambda pair: pair[0], reverse=True)
            seen = set()
            for _, pick in scored:
                if pick.builder_id in seen:
                    continue
                builders.append(pick)
                seen.add(pick.builder_id)
                if len(seen) >= 4:
                    break
    return builders


def _cross_match_prop_accas(props: Sequence[PropLeg], match_date: str) -> List[BuilderPick]:
    """Cross-match prop accumulators: one independently qualified player prop per match."""
    allowed = {"shots", "sot", "fouls", "fouls_won", "tackles", "tackles_committed",
               "goalkeeper_saves", "yellow_cards", "score", "assist", "score_assist"}
    grouped: Dict[str, List[PropLeg]] = {}
    for leg in [x for x in props if x.category in allowed]:
        grouped.setdefault(norm(leg.match), []).append(leg)
    best_by_match: Dict[str, PropLeg] = {}
    for key, legs in grouped.items():
        # Prefer a strong but usable real price. If every leg is long odds, keep
        # the best-quality one and let _make_builder's sanity ceiling decide.
        practical = [x for x in legs if 1.15 < x.odds <= 6.0]
        source = practical or legs
        best_by_match[key] = sorted(
            source, key=lambda x: (x.quality, x.probability, x.edge, -x.odds), reverse=True
        )[0]
    ranked = sorted(
        best_by_match.values(),
        key=lambda x: (x.quality, x.probability, -x.odds),
        reverse=True,
    )
    out=[]
    for n, label in ((2,"DOUBLE"),(3,"TRIPLE"),(4,"4-FOLD"),(5,"5-FOLD"),(6,"6-FOLD")):
        if len(ranked) >= n:
            pick=_make_builder("CROSS MATCH PROP ACCA", label, ranked[:n], match_date, 0.25)
            if pick: out.append(pick)
    return out


def _correlated_duel_builders(props: Sequence[PropLeg], match_date: str) -> List[BuilderPick]:
    """Two-player duel: each player's booked + fouls committed when all four real lines exist."""
    out=[]
    by_match: Dict[str, Dict[str, Dict[str, PropLeg]]] = {}
    for leg in props:
        if leg.category not in {"yellow_cards", "fouls"} or not leg.player:
            continue
        slot=by_match.setdefault(leg.match,{}).setdefault(norm(leg.player),{})
        old=slot.get(leg.category)
        if old is None or (leg.edge,leg.quality)>(old.edge,old.quality): slot[leg.category]=leg
    for match, players in by_match.items():
        complete=[]
        for _, cats in players.items():
            if "yellow_cards" in cats and "fouls" in cats:
                complete.append((cats["yellow_cards"].quality+cats["fouls"].quality, cats))
        complete.sort(key=lambda x:x[0], reverse=True)
        if len(complete)>=2:
            legs=[]
            for _,cats in complete[:2]: legs.extend([cats["yellow_cards"],cats["fouls"]])
            pick=_make_builder("PLAYER DUEL", "2x BOOKED + FOULS", legs, match_date, 0.20)
            if pick: out.append(pick)
    return out

def _booking_series_builders(props: Sequence[PropLeg], match_date: str) -> List[BuilderPick]:
    """Booking-Singles (Top-3) plus Booking-Double/Treble/4-Fold ueber verschiedene Spiele.

    Nur echte Quoten, nur Legs mit positivem Edge und Mindest-Wahrscheinlichkeit
    (env NETRATTLER_BOOKING_MIN_PROB, default 0.30). Ein Spieler pro Spiel.
    """
    min_prob = as_float(os.getenv("NETRATTLER_BOOKING_MIN_PROB", "0.30"), 0.30)
    best: Dict[str, PropLeg] = {}
    for leg in props:
        if leg.category != "yellow_cards" or not leg.player or leg.estimated:
            continue
        if leg.edge <= 0 or leg.probability < min_prob or not (1.5 <= leg.odds <= 8.0):
            continue
        k = norm(leg.match)
        cur = best.get(k)
        if cur is None or (leg.quality, leg.probability, leg.edge) > (cur.quality, cur.probability, cur.edge):
            best[k] = leg
    ranked = sorted(best.values(), key=lambda x: (x.quality, x.probability, x.edge), reverse=True)
    out: List[BuilderPick] = []
    for leg in ranked[:3]:
        out.append(BuilderPick(
            builder_id=builder_signature("BOOKING SINGLE", [leg], match_date),
            style="BOOKING SINGLE", variant="1x BOOKED", legs=[leg], total_odds=leg.odds,
            stake=0.5, estimated_odds=False, match_date=match_date))
    for n, label in ((2, "DOUBLE"), (3, "TREBLE"), (4, "4-FOLD")):
        if len(ranked) >= n:
            pick = _make_builder("BOOKING SERIES", label, ranked[:n], match_date, 0.5)
            if pick:
                out.append(pick)
    return out


FUNNEL: Dict[str, Any] = {}
REJECT: Dict[str, int] = {}


def _cat_counts(props) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for p in props:
        out[p.category] = out.get(p.category, 0) + 1
    return out


_SINGLE_LABELS = {
    "yellow_cards": "KARTEN", "fouls": "FOULS BEGANGEN", "fouls_won": "FOULS GEZOGEN",
    "tackles_committed": "TACKLES", "tackles": "TACKLES", "offsides": "ABSEITS",
    "goalkeeper_saves": "PARADEN", "sot": "SCHUSS AUFS TOR",
}


def _single_prop_tips(props: Sequence[PropLeg], match_date: str) -> List[BuilderPick]:
    """Einzelwetten (1 Leg) fuer Karten, Fouls, Tackles, Paraden, Abseits, Schuss aufs Tor.

    Nur echte Buchmacherquoten mit unabhaengiger (zum Markt hin geschrumpfter) Wahrscheinlichkeit
    und positivem Edge; pro Kategorie die besten, max. 2 pro Spiel."""
    cats = {c.strip() for c in os.getenv("NETRATTLER_SINGLE_PROP_CATEGORIES", ",".join(_SINGLE_LABELS)).split(",") if c.strip()}
    min_edge = as_float(os.getenv("NETRATTLER_SINGLE_PROP_MIN_EDGE", "1.0"), 1.0)
    min_prob = as_float(os.getenv("NETRATTLER_SINGLE_PROP_MIN_PROB", "0.50"), 0.50)
    per_cat = as_int(os.getenv("NETRATTLER_SINGLE_PROP_PER_CATEGORY", "5"), 5)
    per_match = as_int(os.getenv("NETRATTLER_SINGLE_PROP_PER_MATCH", "2"), 2)
    by_cat: Dict[str, List[PropLeg]] = {}
    for leg in props:
        if (leg.category not in cats or leg.estimated or not norm(leg.player)
                or leg.edge < min_edge or leg.probability < min_prob
                or not 1.50 <= leg.odds <= 3.20):
            continue
        by_cat.setdefault(leg.category, []).append(leg)
    out: List[BuilderPick] = []
    for cat, legs in by_cat.items():
        legs.sort(key=lambda x: (x.edge * max(0.1, x.quality), x.probability), reverse=True)
        used_players, match_n, n = set(), {}, 0
        for leg in legs:
            if norm(leg.player) in used_players or match_n.get(norm(leg.match), 0) >= per_match:
                continue
            used_players.add(norm(leg.player))
            match_n[norm(leg.match)] = match_n.get(norm(leg.match), 0) + 1
            style = "EINZELWETTE " + _SINGLE_LABELS.get(cat, cat.upper())
            out.append(BuilderPick(
                builder_id=builder_signature(style, [leg], match_date), style=style, variant="1 LEG",
                legs=[leg], total_odds=round(leg.odds, 2), stake=0.5, estimated_odds=False,
                match_date=match_date))
            n += 1
            if n >= per_cat:
                break
    return out


def _ext(candidates, name, fn, *args):
    """Generator-Aufruf mit Zaehler fuer die Diagnose (builder_funnel)."""
    try:
        got = fn(*args)
    except Exception as exc:
        FUNNEL.setdefault("errors", {})[name] = type(exc).__name__
        return
    FUNNEL.setdefault("generated", {})[name] = len(got)
    candidates.extend(got)


_STYLE_HEALTH_CACHE: Dict[str, Any] = {}


def _style_health() -> Dict[str, Dict[str, float]]:
    """Selbstkorrektur: Trefferquote je Stil aus abgerechneten Buildern (rollierend, 45 Tage).

    Stil wird gedrosselt (nur 1 Pick pro Lauf als Datensammler), wenn er klar unter Erwartung liegt."""
    if "v" in _STYLE_HEALTH_CACHE:
        return _STYLE_HEALTH_CACHE["v"]
    out: Dict[str, Dict[str, float]] = {}
    url = (os.getenv("SUPABASE_URL") or "").rstrip("/")
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY") or ""
    if url and key and str(os.getenv("NETRATTLER_STYLE_TUNING", "1")).lower() in {"1", "true", "yes", "on"}:
        try:
            since = (date.today() - timedelta(days=45)).isoformat()
            r = requests.get(
                f"{url}/rest/v1/netrattler_builder_picks",
                headers=_supabase_headers(key, "return=representation"),
                params={"select": "style,status,joint_probability", "status": "in.(win,won,loss,lost)",
                        "match_date": f"gte.{since}", "limit": "5000"}, timeout=15)
            if r.ok:
                acc: Dict[str, List[Tuple[int, float]]] = {}
                for row in r.json():
                    jp = row.get("joint_probability")
                    acc.setdefault(str(row.get("style") or ""), []).append(
                        (1 if str(row.get("status")) in {"win", "won"} else 0, float(jp) if jp not in (None, "") else -1.0))
                for st, rows in acc.items():
                    n = len(rows)
                    hit = sum(w for w, _ in rows) / n
                    preds = [q for _, q in rows if 0 < q <= 1]
                    pred = sum(preds) / len(preds) if len(preds) >= max(10, n // 2) else None
                    muted = (n >= 15 and hit <= 0.05) or (n >= 30 and hit < 0.15) or \
                            (pred is not None and n >= 30 and hit < 0.6 * pred)
                    out[st] = {"n": n, "hit": round(hit, 3), "pred": round(pred, 3) if pred else -1.0, "muted": 1.0 if muted else 0.0}
        except Exception:
            pass
    _STYLE_HEALTH_CACHE["v"] = out
    return out


def build_builder_picks(
    raw_props: Sequence[Dict[str, Any]],
    match_contexts: Optional[Sequence[Dict[str, Any]]] = None,
    match_date: Optional[str] = None,
    max_builders: Optional[int] = None,
) -> List[BuilderPick]:
    props = deduplicate_props(raw_props)
    FUNNEL.clear()
    if _LEG_FILTER is not None:
        # props ist bereits gefiltert; clear() darf den Zaehler der Karten-Pruefung nicht verlieren.
        FUNNEL['after_card_gate'] = len(props)
    FUNNEL['props_in'] = len(props)
    FUNNEL['cats_in'] = _cat_counts(props)
    run_date = match_date or date.today().isoformat()
    max_count = max_builders or as_int(os.getenv("NETRATTLER_MAX_BUILDERS_PER_RUN", "30"), 30)

    # Stable production default: Prop Builder is PLAYER-PROP only.
    # Team/match markets (BTTS, goals, corners, 1X2) already have their own
    # single-tip + multi-combo pipeline and must not leak into the Player Builder.
    # They can be re-enabled later behind an explicit opt-in once regression-tested.
    _allow_team = str(os.getenv("NETRATTLER_BUILDER_ALLOW_TEAM_MARKETS", "false")).lower() in {"1", "true", "yes", "on"}
    if not _allow_team:
        props = [p for p in props if p.category in PLAYER_CATEGORIES and p.category != "result"]

    # A known negative edge is never a publishable builder leg. edge=0 remains
    # allowed in COMPAT mode only for real bookmaker rows lacking an independent
    # player model/history signal.
    FUNNEL['after_player_filter'] = len(props)
    props = [p for p in props if p.edge >= 0]
    FUNNEL['after_edge_ge0'] = len(props)
    FUNNEL['cats_after_edge'] = _cat_counts(props)
    candidates: List[BuilderPick] = []
    _ext(candidates, '_shot_ladders', _shot_ladders, props, match_contexts or [], run_date)
    _ext(candidates, '_goalkeeper_save_builders', _goalkeeper_save_builders, props, run_date)
    _ext(candidates, '_same_player_correlation_builders', _same_player_correlation_builders, props, run_date)
    _ext(candidates, '_long_fouls_builders', _long_fouls_builders, props, run_date)
    _ext(candidates, '_correlated_duel_builders', _correlated_duel_builders, props, run_date)
    _ext(candidates, '_match_market_builders', _match_market_builders, props, run_date)
    _ext(candidates, '_cross_match_prop_accas', _cross_match_prop_accas, props, run_date)
    _ext(candidates, '_booking_series_builders', _booking_series_builders, props, run_date)
    _ext(candidates, '_category_trios', _category_trios, props, run_date)
    _ext(candidates, '_mixed_builders', _mixed_builders, props, run_date)
    _ext(candidates, '_same_match_available_builders', _same_match_available_builders, props, run_date)
    _ext(candidates, '_alternate_real_prop_builders', _alternate_real_prop_builders, props, run_date)
    _ext(candidates, '_same_game_narratives', _same_game_narratives, props, run_date)
    _ext(candidates, '_cross_match_builder', _cross_match_builder, props, run_date)
    # Team & Korrelations-Builder
    _ext(candidates, '_team_correlation_builders', _team_correlation_builders, props, run_date)
    _ext(candidates, '_goalscorer_combo_builder', _goalscorer_combo_builder, props, run_date)
    # High-Odds High-Odds Builder
    _ext(candidates, '_high_odds_booking_builder', _high_odds_booking_builder, props, run_date)    # 2-5× Booked
    _ext(candidates, '_fouls_tackles_combo_builder', _fouls_tackles_combo_builder, props, run_date)  # Fouls + Tackles = 170/1
    _ext(candidates, '_jk_multi_shot_builder', _jk_multi_shot_builder, props, run_date)        # 3-5 Spieler Shots = 100/1+
    _ext(candidates, '_outside_box_sot_builder', _outside_box_sot_builder, props, run_date)      # SOT Outside Box = 21/1
    _ext(candidates, '_full_profile_builder', _full_profile_builder, props, run_date)         # Messi+Bellingham+Tackles+Corners
    _ext(candidates, '_single_prop_tips', _single_prop_tips, props, run_date)  # Einzelwetten Karten/Fouls/Tackles

    # Stable dedup, then rank safe/high-quality builders first.
    seen = set()
    seen_legsets = set()
    unique: List[BuilderPick] = []
    for pick in candidates:
        if pick.builder_id in seen:
            continue
        _ls = frozenset(x.key() for x in pick.legs)
        if _ls in seen_legsets:
            continue
        if any(weak_leg(x) for x in pick.legs):
            FUNNEL['weak_leg_dropped'] = FUNNEL.get('weak_leg_dropped', 0) + 1
            continue
        seen.add(pick.builder_id)
        seen_legsets.add(_ls)
        unique.append(pick)

    def rank(pick: BuilderPick) -> Tuple[float, float, float]:
        avg_quality = sum(x.quality for x in pick.legs) / max(1, len(pick.legs))
        avg_prob = sum(x.probability for x in pick.legs) / max(1, len(pick.legs))
        # Keep enormous jackpot odds below safer builders.
        odds_penalty = max(0.0, math.log(max(1.0, pick.total_odds / 12.0))) * 0.08
        return (avg_quality - odds_penalty, avg_prob, -pick.total_odds)

    unique.sort(key=rank, reverse=True)
    # Selbstkorrektur: schlechte Stile hoechstens 1x pro Lauf (Datensammler), Rest raus.
    _health = _style_health()
    _muted = {st for st, h in _health.items() if h.get("muted")}
    if _muted:
        _kept_once: set = set()
        _filtered: List[BuilderPick] = []
        for _p in unique:
            if _p.style in _muted:
                if _p.style in _kept_once:
                    FUNNEL['style_muted_dropped'] = FUNNEL.get('style_muted_dropped', 0) + 1
                    continue
                _kept_once.add(_p.style)
            _filtered.append(_p)
        unique = _filtered
        FUNNEL['styles_muted'] = sorted(_muted)[:20]
    FUNNEL['unique'] = len(unique)

    diversified: List[BuilderPick] = []
    style_counts: Dict[str, int] = {}
    match_counts: Dict[str, int] = {}
    selected_ids = set()
    selected_legsets: List[frozenset] = []
    leg_use: Dict[Any, int] = {}

    def _try_add(pick: BuilderPick, force_style: bool = False) -> bool:
        if pick.builder_id in selected_ids:
            return False
        _pls = frozenset(x.key() for x in pick.legs)
        if any(legsets_overlap(_pls, _prev) for _prev in selected_legsets):
            return False  # Fast-Duplikat eines besser gerankten Builders
        _maxuse = as_int(os.getenv("NETRATTLER_MAX_LEG_REUSE", "2"), 2)
        if any(leg_use.get(k, 0) >= _maxuse for k in _pls):
            return False  # dasselbe Bein nicht in 5 Buildern wiederholen
        match_key = pick.legs[0].match if len({x.match for x in pick.legs}) == 1 else "CROSS"
        if not force_style and style_counts.get(pick.style, 0) >= 8:
            return False
        if match_key != "CROSS" and match_counts.get(match_key, 0) >= as_int(os.getenv("NETRATTLER_MAX_BUILDERS_PER_MATCH", "30"), 30):
            return False
        diversified.append(pick)
        selected_ids.add(pick.builder_id)
        selected_legsets.append(_pls)
        for k in _pls:
            leg_use[k] = leg_use.get(k, 0) + 1
        style_counts[pick.style] = style_counts.get(pick.style, 0) + 1
        match_counts[match_key] = match_counts.get(match_key, 0) + 1
        return True

    # Pass 1: Mindestens einen Builder pro tatsächlich vorhandener Stilart sichern.
    seen_styles = set()
    for pick in unique:
        if pick.style in seen_styles:
            continue
        if _try_add(pick, force_style=True):
            seen_styles.add(pick.style)
        if len(diversified) >= max_count:
            return diversified

    # Pass 2: Restliche Plätze nach Ranking auffüllen.
    for pick in unique:
        _try_add(pick)
        if len(diversified) >= max_count:
            break

    return diversified


def format_builder_message(pick: BuilderPick) -> str:
    # Remove external tipster names only from the Telegram presentation.
    # Keep original style/variant in database, logs and builder IDs.
    def neutral_label(value: str) -> str:
        label = re.sub(r"\b(?:AYSTAR|NATE|GODTIPSTER|TIPS[ _-]*BIBLE)\b", "", str(value or ""), flags=re.IGNORECASE)
        return re.sub(r"\s+", " ", label).strip(" -_·:|") or "BUILDER"

    sep = "━" * 18
    estimate = " · Modell/Fair" if pick.estimated_odds else ""
    lines = [
        f"🏗️ <b>NETRATTLER {neutral_label(pick.style)}</b>",
        f"<b>{neutral_label(pick.variant)}</b>",
        sep,
    ]
    MARKET_LABELS = {
        "btts": "BTTS YES", "over25": "Over 2.5 Tore", "combo": "BTTS + Over 2.5",
        "btts_ht": "BTTS HT", "over15_ht": "Over 1.5 HT", "corners": "Ecken",
        "shots": "Schüsse", "cards": "Karte", "goals": "Tor",
    }
    same_match = len({x.match for x in pick.legs}) == 1 and len(pick.legs) > 1
    if same_match and pick.legs:
        lines.append(f"⚽ <b>{pick.legs[0].match}</b>")
    for index, leg in enumerate(pick.legs, 1):
        icon = CATEGORY_ICON.get(leg.category, "🎯")
        match_suffix = "" if same_match else f" · {leg.match}"
        source_note = " ~" if leg.estimated else (f" · Edge {leg.edge:+.1f}%" if abs(leg.edge) >= 0.1 else " · echte Quote")
        # Zeige nur den lesbaren Namen, nicht die market_id
        market_label = MARKET_LABELS.get(leg.market, leg.market)
        display_name = leg.player if leg.player and leg.player != leg.market else market_label
        lines.append(
            f"{index}. {icon} <b>{display_name}</b> — {market_label}"
            f"{source_note}{match_suffix}"
        )
    lines.extend([
        sep,
        f"💰 Gesamt-Quote: <b>{pick.total_odds:.2f}</b>{estimate}",
        f"🔥 Einsatz: <b>{pick.stake:.2f} Units</b>",
    ])
    return "\n".join(lines)


def _supabase_headers(key: str, prefer: str = "resolution=merge-duplicates,return=minimal") -> Dict[str, str]:
    return {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Prefer": prefer,
    }


def builder_pick_exists(pick: BuilderPick, supabase_url: str, supabase_key: str) -> Optional[bool]:
    if not supabase_url or not supabase_key:
        return None
    base = supabase_url.rstrip("/")
    try:
        existing = requests.get(
            f"{base}/rest/v1/netrattler_builder_picks",
            headers=_supabase_headers(supabase_key, "return=representation"),
            params={"builder_id": f"eq.{pick.builder_id}", "select": "builder_id", "limit": "1"},
            timeout=8,
        )
        if not existing.ok:
            return None
        if existing.json():
            return True
        # Gleiche Legs unter anderem Stil/Variante am selben Tag = Duplikat.
        same_day = requests.get(
            f"{base}/rest/v1/netrattler_builder_picks",
            headers=_supabase_headers(supabase_key, "return=representation"),
            params={"match_date": f"eq.{pick.match_date}", "telegram_sent": "eq.true",
                    "select": "style,variant,legs", "limit": "500"},
            timeout=8,
        )
        if not same_day.ok:
            return None
        mine = legset_from_legs([{"player": x.player, "match": x.match, "category": x.category, "line": x.line}
                                 for x in pick.legs])
        rows = same_day.json()
        if any(_booking_aware_overlap(legset_from_legs(r.get("legs")), mine, r, pick) for r in rows):
            return True
        # Tages-Deckel pro Spiel (ueber alle Laeufe): Same-Game-Builder aus demselben Spiel sind stark korreliert
        matches = {x.match for x in pick.legs}
        if len(matches) == 1:
            cap = as_int(os.getenv("NETRATTLER_MAX_BUILDERS_PER_MATCH_DAY", "6"), 6)
            m = norm(next(iter(matches)))
            same_game = 0
            for r in rows:
                legs = r.get("legs") or []
                if isinstance(legs, str):
                    try:
                        legs = json.loads(legs)
                    except Exception:
                        legs = []
                ms = {norm((l or {}).get("match")) for l in legs if isinstance(l, dict)}
                if ms == {m}:
                    same_game += 1
            if cap > 0 and same_game >= cap:
                return True
        return False
    except Exception:
        return None


def is_booking_one_plus(leg: Any) -> bool:
    """Accept the native half-line or an explicit observed binary booking market.

    Keep the provider's line and quote receipt unchanged. A generic total, or an
    integer price point without a positive booking market label, is not proof
    of equivalence with Over 0.5.
    """
    def field(name, default=None):
        return leg.get(name, default) if isinstance(leg, dict) else getattr(leg, name, default)
    if field("category") != "yellow_cards":
        return False
    try:
        line = float(field("line"))
    except (TypeError, ValueError):
        return False
    if line == 0.5:
        return True
    return bool(line == 1.0 and field("odds_observed") is True
                and field("quote_id") and field("quote_observed_at")
                and norm(field("market")) in {"player to be booked", "to be booked"})


def booking_leg_identity(leg: Any) -> Optional[Tuple[Tuple[str, str, str, str], str]]:
    """Return fixture and player identity only for verified single bookings."""
    def field(name, default=None):
        return leg.get(name, default) if isinstance(leg, dict) else getattr(leg, name, default)

    fixture = str(field("fixture_id") or "").strip()
    home = str(field("home_id") or "").strip()
    away = str(field("away_id") or "").strip()
    player = str(field("player_id") or "").strip()
    match = norm(field("match"))
    if not (fixture and home and away and home != away and player and match
            and field("odds_observed") is True and field("quote_id") and field("quote_observed_at")
            and is_booking_one_plus(leg)):
        return None
    return (fixture, home, away, match), player


BOOKING_BUILDER_SIZES = (2, 3, 4, 5, 6)


def _booking_size_family(pick: Any) -> Optional[Tuple[str, str, str, str]]:
    """Allow a size variant only within the explicit, identified CARD BUILDER path."""
    if isinstance(pick, dict):
        style, variant, legs = pick.get("style"), pick.get("variant"), pick.get("legs")
    else:
        style, variant, legs = pick.style, pick.variant, pick.legs
    if style != "CARD BUILDER" or not isinstance(legs, (tuple, list)):
        return None
    size = len(legs)
    if size not in BOOKING_BUILDER_SIZES or variant != f"BOOKED {size}L":
        return None
    identities = [booking_leg_identity(leg) for leg in legs]
    if any(identity is None for identity in identities):
        return None
    fixtures = {identity[0] for identity in identities}
    players = {identity[1] for identity in identities}
    return next(iter(fixtures)) if len(fixtures) == 1 and len(players) == size else None


def _booking_aware_overlap(a: frozenset, b: frozenset, left: Any, right: Any) -> bool:
    family = _booking_size_family(left)
    if family is not None and family == _booking_size_family(right):
        # One pick per size for the verified booking family. Preserve the
        # default overlap rule for other styles and unreliable identity.
        return len(a) == len(b) or a == b
    return legsets_overlap(a, b)


def legsets_overlap(a: frozenset, b: frozenset, threshold: float = None) -> bool:
    """Duplikat = exakt gleiche Beine (Spieler, Spiel, Markt, Linie).

    Reine Erweiterungen (3L -> 4L mit denselben Beinen) gelten als Duplikat (abschaltbar per NETRATTLER_BUILDER_BLOCK_EXTENSIONS=0). Erlaubt bleiben: Leitern (gleicher Spieler, andere Linie)
    und Varianten, in denen ein anderer Spieler ein Bein ersetzt. Optional strenger ueber
    NETRATTLER_BUILDER_MAX_OVERLAP (Anteil gemeinsamer Beine, z. B. 0.66)."""
    if not a or not b:
        return False
    if a == b:
        return True
    try:
        threshold = float(os.getenv("NETRATTLER_BUILDER_MAX_OVERLAP", "0")) if threshold is None else threshold
    except Exception:
        threshold = 0.0
    only_a, only_b = a - b, b - a
    if bool(only_a) != bool(only_b):
        return os.getenv("NETRATTLER_BUILDER_BLOCK_EXTENSIONS", "1") == "1"
    if threshold <= 0:
        return False
    if {tuple(x[:3]) for x in only_a} == {tuple(x[:3]) for x in only_b}:
        return False
    return len(a & b) / float(min(len(a), len(b))) >= threshold


def legset_from_legs(legs: Any) -> frozenset:
    out = set()
    for x in legs or []:
        try:
            out.add((norm(x.get("player")), norm(x.get("match")), str(x.get("category") or ""),
                     round(float(x.get("line") or 0), 2)))
        except Exception:
            continue
    return frozenset(out)


def persist_builder_pick(
    pick: BuilderPick,
    supabase_url: str,
    supabase_key: str,
    check_existing: bool = True,
    *,
    telegram_sent: bool = False,
    telegram_message_id: Any = None,
    telegram_chat_id: Any = None,
    message_text: str = "",
) -> Optional[bool]:
    """Persist a builder; delivery is recorded only after Telegram confirms success."""
    if not supabase_url or not supabase_key:
        return None
    base = supabase_url.rstrip("/")
    try:
        if check_existing:
            exists = builder_pick_exists(pick, supabase_url, supabase_key)
            if exists is True:
                return False
        payload = pick.to_row()
        if telegram_sent:
            payload["telegram_sent"] = True
            payload["message_text"] = str(message_text or format_builder_message(pick))
            if telegram_message_id is not None and not isinstance(telegram_message_id, bool):
                payload["telegram_msg_id"] = str(telegram_message_id)
            if telegram_chat_id is not None:
                payload["telegram_chat_id"] = str(telegram_chat_id)
        response = requests.post(
            f"{base}/rest/v1/netrattler_builder_picks",
            headers=_supabase_headers(supabase_key),
            params={"on_conflict": "builder_id"},
            data=json.dumps(payload, ensure_ascii=False, default=str),
            timeout=12,
        )
        return True if response.status_code in (200, 201, 204) else None
    except Exception:
        return None


def _log_complete_receipt_funnel(raw_props, normalized, logger):
    """Count only structural receipts; never infer eligibility or emit raw identifiers."""
    from collections import Counter
    # An exact normalized row may represent several duplicate source rows.
    counts = Counter()
    previous_reject = _LAST_REJECT[0]
    previous_edge_buckets = _LAST_MIN_EDGE_BUCKETS[0]
    try:
        retained = {json.dumps(asdict(leg), sort_keys=True, ensure_ascii=True)
                    for leg in normalized}
        for row in raw_props:
            if not isinstance(row, dict) or not builder_pool_quote_counts([row])["receipt_fields_present"]:
                continue
            counts["input_rows"] += 1
            _LAST_REJECT[0] = ""
            _LAST_MIN_EDGE_BUCKETS[0] = None
            leg = normalize_prop(row)
            if leg is None:
                gate = _LAST_REJECT[0]
                # Do not allow arbitrary reason strings into the aggregate.
                allowed = {"r1", "r2", "r3", "r4", "r5", "r6", "g_sanitize",
                           "g_implied", "g_no_history", "g_min_edge", "g_max_edge",
                           "g_model_ratio", "g_unmodelled"}
                counts["normalize_" + (gate if gate in allowed else "other")] += 1
                if gate == "g_min_edge" and _LAST_MIN_EDGE_BUCKETS[0] is not None:
                    category, raw_bucket, shrunk_bucket = _LAST_MIN_EDGE_BUCKETS[0]
                    counts[f"min_edge_raw_pp_{category}_{raw_bucket}"] += 1
                    counts[f"min_edge_shrunk_pp_{category}_{shrunk_bucket}"] += 1
            # PropLeg collapses quote/odds observation to one flag and
            # denotes estimated prices in one field. Check the equivalent
            # structural receipt projection before attributing dedup outcomes.
            elif not (math.isfinite(leg.odds) and leg.odds > 1
                      and is_bookmaker_source(leg.source)
                      and leg.estimated is False and leg.odds_observed is True
                      and all(str(getattr(leg, k) or "").strip() for k in (
                          "fixture_id", "home_id", "away_id", "player_id",
                          "player_team_id", "quote_id", "quote_observed_at"))
                      and str(leg.home_id).strip() != str(leg.away_id).strip()):
                counts["normalized_receipt_fields_missing"] += 1
            elif json.dumps(asdict(leg), sort_keys=True, ensure_ascii=True) in retained:
                counts["normalized_identity_present"] += 1
            else:
                counts["normalized_identity_absent"] += 1
    except Exception:
        # Diagnostics are not a new availability gate, even for unexpected
        # normalization/serialization failures. Never log the exception payload.
        counts = Counter({"unavailable": 1})
    finally:
        _LAST_REJECT[0] = previous_reject
        _LAST_MIN_EDGE_BUCKETS[0] = previous_edge_buckets
    if "unavailable" not in counts:
        counts.setdefault("input_rows", 0)
    logger("MASTER BUILDER structural receipt funnel: "
           + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))


def run_builder_engine(
    raw_props: Sequence[Dict[str, Any]],
    send_message: Callable[[str], Any],
    match_contexts: Optional[Sequence[Dict[str, Any]]] = None,
    match_date: Optional[str] = None,
    supabase_url: str = "",
    supabase_key: str = "",
    logger: Optional[Callable[[str], Any]] = None,
    chat_id: Any = None,
    send_pick: Optional[Callable[[BuilderPick, str], Any]] = None,
    leg_filter: Optional[Callable[[Any], bool]] = None,
) -> Tuple[int, List[BuilderPick]]:
    normalized = deduplicate_props(raw_props)
    if logger:
        _log_complete_receipt_funnel(raw_props, normalized, logger)
    if logger and raw_props and len(normalized) < len(raw_props) * 0.5:
        # Report schema/provenance issues without dumping player names or full quote payloads.
        from collections import Counter
        reasons = Counter()
        for row in raw_props:
            if not isinstance(row, dict):
                reasons["non_dict"] += 1
                continue
            if not (row.get("player") or row.get("selection")):
                reasons["missing_player"] += 1
            if not (row.get("match") or row.get("fixture")):
                reasons["missing_match"] += 1
            if not (row.get("market") or row.get("type")):
                reasons["missing_market"] += 1
            if not row.get("category"):
                reasons["missing_category"] += 1
            if not (row.get("odds") or row.get("pinnacle_odds") or row.get("bookmaker_odds") or row.get("decimal_odds") or row.get("oddsYes") or row.get("odd") or row.get("price")):
                reasons["missing_quote"] += 1
            src = row.get("source") or row.get("_source") or row.get("bookmaker") or row.get("odds_source")
            if not is_bookmaker_source(str(src or "")):
                reasons["unrecognized_bookmaker"] += 1
            if row.get("estimated") or row.get("estimated_odds"):
                reasons["estimated_quote"] += 1
            # Attribute every rejected leg to its earliest failing validation gate.
            # Do not log personal names, raw bookmaker payloads, or tokens.
            if normalize_prop(row) is None:
                reasons["normalize_rejected"] += 1
                category = str(row.get("category") or "").strip().lower()
                aliases = {"booked":"yellow_cards","cards":"yellow_cards","fouls_committed":"fouls","fouls_drawn":"fouls_won","tackles_made":"tackles_committed","tackles_won":"tackles_committed","tackled":"tackles_received","saves":"goalkeeper_saves","keeper_saves":"goalkeeper_saves","goalkeeper_save":"goalkeeper_saves","cards_total":"match_cards","total_cards":"match_cards"}
                category = aliases.get(category, category)
                market = str(row.get("market") or row.get("type") or "").strip()
                player = str(row.get("player") or row.get("selection") or "").strip()
                match = str(row.get("match") or row.get("fixture") or "").strip()
                odds = as_float(row.get("odds") or row.get("pinnacle_odds") or row.get("bookmaker_odds") or row.get("decimal_odds") or row.get("oddsYes") or row.get("odd") or row.get("price"))
                src = str(row.get("source") or row.get("_source") or row.get("bookmaker") or row.get("odds_source") or "")
                if not player or not match or not market or not category:
                    gate = "required_fields"
                elif category not in PLAYER_CATEGORIES | TEAM_CATEGORIES:
                    gate = "unsupported_category"
                elif odds <= 1:
                    gate = "invalid_or_missing_odds"
                elif odds > max_sane_leg_odds(category):
                    gate = "odds_above_category_cap"
                elif not is_bookmaker_source(src):
                    gate = "unrecognized_source"
                elif row.get("estimated") or row.get("estimated_odds"):
                    gate = "estimated_odds"
                else:
                    gate = "other_validation_" + str(_LAST_REJECT[0])
                reasons["gate_" + gate] += 1
                reasons["gate_category_" + category[:24] + "_" + gate] += 1
        logger("MASTER BUILDER reject diagnostics: " + ", ".join(f"{k}={v}" for k, v in sorted(reasons.items())))
        REJECT.clear()
        REJECT.update(dict(reasons.most_common(60)))
        category_rejections = Counter()
        for row in raw_props:
            if isinstance(row, dict) and normalize_prop(row) is None:
                category_rejections[str(row.get("category") or "missing")[:40].lower()] += 1
        logger("MASTER BUILDER rejected by category: " + ", ".join(
            f"{k}={v}" for k, v in sorted(category_rejections.items())
        ))
    global _LEG_FILTER
    _LEG_FILTER = leg_filter
    try:
        picks = build_builder_picks(raw_props, match_contexts, match_date)
    finally:
        _LEG_FILTER = None
    # The compatibility selector may intentionally generate single props.
    # Keep selection rankings/caps unchanged, but never deliver or count a
    # singleton (or empty ticket) as a Builder. Do not refill or reroute it.
    FUNNEL["single_prop_candidates_not_builder"] = 0
    FUNNEL["empty_candidates_not_builder"] = 0
    FUNNEL["malformed_candidates_not_builder"] = 0
    eligible_picks = []
    for pick in picks:
        legs = getattr(pick, "legs", None)
        if not isinstance(pick, BuilderPick) or not isinstance(legs, (list, tuple)) or not all(isinstance(leg, PropLeg) for leg in legs):
            FUNNEL["malformed_candidates_not_builder"] += 1
        elif len(legs) == 1:
            FUNNEL["single_prop_candidates_not_builder"] += 1
        elif not legs:
            FUNNEL["empty_candidates_not_builder"] += 1
        else:
            eligible_picks.append(pick)
    picks = eligible_picks
    def is_cross_mix(pick):
        # Mirror the strict renderer: different fixture IDs, not match labels.
        fixtures = {str(leg.fixture_id or "").strip() for leg in pick.legs}
        return "" not in fixtures and len(fixtures) > 1

    cross_mix_generated = sum(is_cross_mix(pick) for pick in picks)
    cross_mix_receipts = 0
    if leg_filter is not None:
        FUNNEL['after_card_gate'] = FUNNEL.get('after_card_gate', 0)
    if logger:
        _strict = str(os.getenv("NETRATTLER_BUILDER_STRICT_EDGE", "false")).lower() in {"1", "true", "yes", "on"}
        logger(f"MASTER BUILDER mode={'STRICT_EDGE' if _strict else 'COMPAT_REAL_ODDS'}")
        if leg_filter is not None:
            # Beine, die die Karten-Pruefung (Anbieter-Quittung, Anstoss, Foto, L15) bestehen.
            logger(f"MASTER BUILDER card-gate passed={int(FUNNEL.get('after_card_gate', 0))}")
        category_counts: Dict[str, int] = {}
        match_counts: Dict[str, int] = {}
        for leg in normalized:
            category_counts[leg.category] = category_counts.get(leg.category, 0) + 1
            match_counts[leg.match] = match_counts.get(leg.match, 0) + 1
        logger(
            "MASTER BUILDER normalized="
            f"{len(normalized)} · matches={len(match_counts)} · "
            f"same-match≥2={sum(1 for v in match_counts.values() if v >= 2)} · "
            f"generated={len(picks)} · "
            f"single_prop_candidates_not_builder={FUNNEL['single_prop_candidates_not_builder']} · "
            f"empty_candidates_not_builder={FUNNEL['empty_candidates_not_builder']} · "
            f"malformed_candidates_not_builder={FUNNEL['malformed_candidates_not_builder']}"
        )
        logger(
            "MASTER BUILDER categories: "
            + ", ".join(
                f"{k}={v}" for k, v in sorted(
                    category_counts.items(), key=lambda item: item[1], reverse=True
                )[:12]
            )
        )

    sent = 0
    _sent_legsets: List[Tuple[frozenset, BuilderPick]] = []
    def _form(pk):
        v = [float(getattr(x, "hit_rate", 0) or 0) for x in pk.legs]
        return sum(v) / len(v) if v else 0.0
    # On identical form, prefer the named booking family to a generic duplicate.
    picks = sorted(picks, key=lambda p: (_form(p), _booking_size_family(p) is not None), reverse=True)
    # A fixture may send only four tickets. Rank new large booking variants
    # before smaller siblings in the same family, without moving the slots
    # of other fixtures or styles in the existing delivery order.
    booking_slots = {}
    for index, pick in enumerate(picks):
        family = _booking_size_family(pick)
        if family is not None:
            booking_slots.setdefault(family, []).append(index)
    for indices in booking_slots.values():
        ranked = sorted((picks[i] for i in indices), key=lambda p: p.leg_count >= 5, reverse=True)
        for index, pick in zip(indices, ranked):
            picks[index] = pick
    for pick in picks:
        try:
            import netrattler_builder_limit as _bl
            if _bl.at_limit(supabase_url, supabase_key, match_date, pick.legs):
                if logger:
                    logger(f"MASTER BUILDER Spiel-Limit erreicht: {pick.style} {pick.variant}")
                continue
        except Exception:
            pass
        _mine = legset_from_legs([{"player": x.player, "match": x.match, "category": x.category, "line": x.line}
                                  for x in pick.legs])
        if any(_booking_aware_overlap(_mine, _prev, pick, other) for _prev, other in _sent_legsets):
            if logger:
                logger(f"MASTER BUILDER near-duplicate skipped: {pick.style} {pick.variant}")
            continue
        # Check duplicate before Telegram, but write only after a confirmed send.
        # A Telegram 429 must never create a DB row that blocks the retry next run.
        exists = builder_pick_exists(pick, supabase_url, supabase_key)
        if exists is True:
            if logger:
                logger(f"MASTER BUILDER duplicate skipped: {pick.builder_id}")
            continue
        if exists is None and supabase_url and supabase_key:
            # Fail closed: if the DB check times out, Telegram delivery cannot
            # be proven unique, so never risk a duplicate send.
            if logger:
                logger(f"MASTER BUILDER dedupe unavailable; send blocked: {pick.builder_id}")
            continue
        try:
            message_text = format_builder_message(pick)
            send_result = send_pick(pick, message_text) if send_pick else send_message(message_text)
            if send_result is None or send_result is False or send_result == 0:
                if logger:
                    logger(f"MASTER BUILDER send failed/no message_id: {pick.style} {pick.variant}")
                continue
            telegram_message_id = None
            # Prefer the chat the caller actually sent to; env names are only a fallback.
            telegram_chat_id = (chat_id or os.getenv("TELEGRAM_GROUP_BUILDER") or os.getenv("TELEGRAM_GROUP_PLAYER_PROPS") or os.getenv("TELEGRAM_GROUP_PROPS") or os.getenv("TELEGRAM_CHAT_ID") or None)
            if isinstance(send_result, dict):
                # A Telegram HTTP response can be truthy even when ok=false.
                payload = send_result.get("result", send_result)
                if send_result.get("ok") is False or not isinstance(payload, dict) or not payload.get("message_id"):
                    if logger:
                        logger(f"MASTER BUILDER Telegram declined send: {pick.style} {pick.variant}")
                    continue
                telegram_message_id = payload["message_id"]
                telegram_chat = payload.get("chat")
                if isinstance(telegram_chat, dict):
                    telegram_chat_id = telegram_chat.get("id")
            elif isinstance(send_result, int) and not isinstance(send_result, bool):
                telegram_message_id = send_result
            else:
                if logger:
                    logger(f"MASTER BUILDER unverified Telegram response: {pick.style} {pick.variant}")
                continue

            persisted = persist_builder_pick(
                pick, supabase_url, supabase_key, check_existing=False,
                telegram_sent=True, telegram_message_id=telegram_message_id,
                telegram_chat_id=telegram_chat_id, message_text=message_text,
            )
            sent += 1
            if (is_cross_mix(pick) and isinstance(send_result, dict)
                    and send_result.get("ok") is True and isinstance(telegram_chat, dict)
                    and telegram_chat.get("id") is not None
                    and isinstance(telegram_message_id, int)
                    and not isinstance(telegram_message_id, bool) and telegram_message_id > 0):
                cross_mix_receipts += 1
            _sent_legsets.append((_mine, pick))
            if logger:
                logger(
                    f"MASTER BUILDER {pick.style} {pick.variant}: "
                    f"{pick.leg_count}L @ {pick.total_odds:.2f} | DB={persisted}"
                )
        except Exception as exc:
            if logger:
                logger(f"MASTER BUILDER send failed: {exc}")
    if logger:
        logger(f"MASTER CROSS-MIX generated={cross_mix_generated} · confirmed_receipts={cross_mix_receipts}")
    return sent, picks


__all__ = [
    "PropLeg",
    "BuilderPick",
    "build_builder_picks",
    "format_builder_message",
    "builder_pick_exists",
    "persist_builder_pick",
    "run_builder_engine",
    "market_line",
    "quality_score",
    "underdog_team",
]
