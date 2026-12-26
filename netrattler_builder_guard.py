#!/usr/bin/env python3
"""NETRATTLER runtime safety guard for player-prop builders and quote sanity.

Production rules enforced here:
- REAL_ODDS_ONLY remains mandatory.
- Pinnacle Arcadia prices are converted from American to decimal before use.
- Multi-player / specialty markets are not fed into single-player ML models.
- First-half player props are excluded until dedicated HT player models exist.
- Binary player markets use line=0.5, never bogus ``Over 1`` labels.
- Generic outcome labels such as ``Over 0.5`` are never accepted as player names.
- Trained player models are used only on exact supported lines.
- Modelled builder edge is model probability minus bookmaker implied probability.
- Implausibly large player-model gaps are rejected as parser/model mismatch.
- The old LLM Advanced-Props builder with estimated combo prices is disabled.
- Cross-match combos 3-12 use the best validated tips across all groups, including
  independently modelled player props, with a different market mix per leg count.
"""
from __future__ import annotations

import math
import os
import re
from dataclasses import replace
from datetime import datetime, timezone
from netrattler_correlated_observation import OBSERVATION, observed_related_market
from typing import Any, Dict, List

import netrattler_builder_engine as builder
import netrattler_ml_player as player_ml
import netrattler_prop_sources as prop_sources


_BINARY_CATEGORIES = {"score", "assist", "yellow_cards", "first_scorer", "last_scorer", "score_assist"}
_SPECIALTY_SCORER_TERMS = (
    "header", "headed", "outside the box", "outside box", "from outside",
    "penalty", "free kick", "first goal", "last goal", "next goal",
    "either player", "any of", "both players",
)
_HALF_TERMS = ("1st half", "first half", "1st-half", "first-half", "1h")
_MULTI_PLAYER_TERMS = ("||", " either player", "both players", "any of ")
_CLEAN_BINARY_MARKET = {
    "score": "To Score",
    "assist": "To Give an Assist",
    "yellow_cards": "To Get a Card",
    "first_scorer": "First Goalscorer",
    "last_scorer": "Last Goalscorer",
    "score_assist": "To Score or Assist",
}
_GENERIC_PLAYER_RE = re.compile(
    r"^(?:over|under)?\s*[+-]?\d+(?:[\.,]\d+)?(?:\s*(?:goals?|shots?|cards?|tackles?|fouls?))?$",
    re.I,
)


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return default


def _prob01(value: Any) -> float:
    p = _as_float(value, 0.0)
    if p > 1.0:
        p /= 100.0
    return min(0.999, max(0.0, p))


def _pinnacle_decimal(value: Any) -> float:
    """Convert Pinnacle Arcadia American prices to decimal; keep decimal input."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0.0
    if v <= -100.0:
        return round(1.0 + 100.0 / abs(v), 4)
    if v >= 100.0:
        return round(1.0 + v / 100.0, 4)
    if 1.001 <= v <= 100.0:
        return round(v, 4)
    return 0.0


def _edge_pp_limit() -> float:
    raw = _as_float(os.getenv("NETRATTLER_PROP_BUILDER_MAX_ABS_EDGE", "0.30"), 0.30)
    if raw <= 0:
        return 0.0
    return raw * 100.0 if raw <= 1.0 else raw


def _model_market_ratio_limit() -> float:
    return max(0.0, _as_float(os.getenv("NETRATTLER_PROP_BUILDER_MAX_MODEL_MARKET_RATIO", "4.0"), 4.0))


def _is_multi_player(player: str, market: str) -> bool:
    text = f" {player} {market} ".lower()
    return any(term in text for term in _MULTI_PLAYER_TERMS)


def _is_generic_player_label(player: str) -> bool:
    text = str(player or "").strip()
    low = text.lower()
    if not text or low in {"over", "under", "yes", "no", "home", "away", "draw", "player", "total"}:
        return True
    if _GENERIC_PLAYER_RE.match(text):
        return True
    if low.startswith("over ") or low.startswith("under "):
        return True
    if any(t in low for t in ("same amount", "player's", "players'", "any other", "no goalscorer")):
        return True
    return False


def _is_unsupported_specialty(category: str, market: str) -> bool:
    low = str(market or "").lower()
    if category in {"score", "first_scorer", "last_scorer", "score_assist"}:
        if any(term in low for term in _SPECIALTY_SCORER_TERMS):
            return True
    if category in builder.PLAYER_CATEGORIES and any(term in low for term in _HALF_TERMS):
        return True
    return False



# Binary categories settle the first occurrence only. Do not bind the quote
# identity of a higher threshold or an explicitly negative outcome to it.
_BINARY_NEGATIVE = re.compile(r"\b(?:no|not|never|without|none|neither|exactly)\b|\b(?:at most|less than|up to)\b|\bunder(?=\W|\d|$)", re.I)
_BINARY_OVER_NUMBER = re.compile(r"\bover\s*([+-]?\d+(?:[.,]\d+)?)", re.I)
_BINARY_N_PLUS = re.compile(r"(?<![\w.,])([+-]?\d+(?:[.,]\d+)?)\s*\+", re.I)
_BINARY_MINIMUM = re.compile(r"\bat\s+least\s+([+-]?\d+(?:[.,]\d+)?)|(?<![\w.,])([+-]?\d+(?:[.,]\d+)?)\s+or\s+more\b", re.I)
_BINARY_COUNT = re.compile(r"(?<![\w.,])([+-]?\d+(?:[.,]\d+)?)\s+(?:goals?|assists?|(?:yellow\s+)?cards?)\b", re.I)
_BINARY_WORD_THRESHOLDS = re.compile(r"\b(?:two|three|four|five|six|seven|eight|nine|ten)\s*(?:\+|or\s+more|goals?\b|assists?\b|cards?\b)|\b(?:brace|hat[ -]?trick)\b", re.I)
_BINARY_BLANK_LABELS = {
    "score": {"to score", "to score a goal", "anytime goalscorer", "anytime goal scorer", "any time goalscorer", "any time goal scorer"},
    "assist": {"to give an assist", "to make an assist", "to record an assist"},
    "yellow_cards": {"to get a card", "to be booked", "to receive a yellow card", "to get a yellow card"},
    "first_scorer": {"first goalscorer", "first goal scorer"},
    "last_scorer": {"last goalscorer", "last goal scorer"},
    "score_assist": {"to score or assist", "to score or give an assist"},
}


def _binary_text(value: Any, player: str) -> str:
    text = str(value or "").strip()
    # A participant's full name may itself contain "No", "Not" or "Under".
    # Strip only the independently identified exact phrase, never infer names.
    if player:
        text = re.sub(r"(?<!\w)" + re.escape(player) + r"(?!\w)", " ", text, flags=re.I)
    return " ".join(text.casefold().split())


def _binary_first_occurrence(out: Dict[str, Any], category: str, player: str, market: str) -> bool:
    label = _binary_text(market, player)
    texts = (label, _binary_text(out.get("side"), "")) + tuple(
        _binary_text(out.get(k), player) for k in ("selection", "outcome"))
    for text in texts:
        if _BINARY_NEGATIVE.search(text) or _BINARY_WORD_THRESHOLDS.search(text):
            return False
        for m in _BINARY_OVER_NUMBER.finditer(text):
            if _as_float(m.group(1), math.nan) not in (0.5, 1.0):
                return False
        for pattern in (_BINARY_N_PLUS, _BINARY_MINIMUM, _BINARY_COUNT):
            for m in pattern.finditer(text):
                if pattern is _BINARY_COUNT and re.search(r"\bover\s*$", text[:m.start()], re.I):
                    continue  # an explicit O/U threshold was checked above
                if _as_float(next(g for g in m.groups() if g is not None), math.nan) != 1.0:
                    return False
    line = out.get("line")
    if line is None or (isinstance(line, str) and not line.strip()):
        # A missing number must not become an inferred first occurrence.
        # Exact legacy positive labels, or an explicit first threshold, prove it.
        positive = label.removeprefix("player ").removesuffix(" yes").strip()
        return (positive in _BINARY_BLANK_LABELS.get(category, set())
                or any(_BINARY_OVER_NUMBER.search(t) or _BINARY_N_PLUS.search(t)
                       or _BINARY_MINIMUM.search(t) for t in texts))
    if isinstance(line, bool) or not isinstance(line, (int, float, str)):
        return False
    return _as_float(line, math.nan) in (0.5, 1.0)


def _sanitize_row(row: Dict[str, Any]) -> Dict[str, Any] | None:
    out = dict(row or {})
    category = str(out.get("category") or "").strip().lower()
    category = {
        "booked": "yellow_cards",
        "cards": "yellow_cards",
        "fouls_committed": "fouls",
        "fouls_drawn": "fouls_won",
        "tackles_made": "tackles_committed",
        "tackles_won": "tackles_committed",
        "tackled": "tackles_received",
        "saves": "goalkeeper_saves",
    }.get(category, category)
    out["category"] = category
    player = str(out.get("player") or out.get("selection") or "").strip()
    market = str(out.get("market") or out.get("type") or "").strip()

    if not player or not market:
        return out
    if _is_generic_player_label(player):
        return None
    if _is_multi_player(player, market):
        return None
    if _is_unsupported_specialty(category, market):
        return None

    if category in _BINARY_CATEGORIES:
        if not _binary_first_occurrence(out, category, player, market):
            return None
        out["line"] = 0.5
        out["market"] = _CLEAN_BINARY_MARKET.get(category, market)

    return out


_orig_fetch_kambi_player_props = prop_sources.fetch_kambi_player_props


def fetch_kambi_player_props_safe(home: str, away: str, brand: str = "ub") -> List[Dict[str, Any]]:
    rows = _orig_fetch_kambi_player_props(home, away, brand=brand) or []
    clean: List[Dict[str, Any]] = []
    for row in rows:
        safe = _sanitize_row(row)
        if safe is not None:
            clean.append(safe)
    return clean


prop_sources.fetch_kambi_player_props = fetch_kambi_player_props_safe


def model_for_exact(category: str, line: float):
    table = player_ml._LINE_MODELS.get(category)
    if not table:
        return None
    if category in {"first_scorer", "last_scorer", "sot_outside_box", "tackles_received"}:
        return None
    try:
        target = float(line if line is not None else 0.5)
    except (TypeError, ValueError):
        return None
    for supported_line, name in table.items():
        if math.isclose(float(supported_line), target, rel_tol=0.0, abs_tol=1e-6):
            return name
    return None


player_ml.model_for = model_for_exact


_orig_normalize_prop = builder.normalize_prop


def _edge_pp_bucket(value):
    """Fixed-cardinality diagnostic buckets in percentage points, never EV."""
    if not math.isfinite(value):
        return "nonfinite"
    if value < 0:
        return "negative"
    if value < 2:
        return "0_to_lt2"
    if value < 5:
        return "2_to_lt5"
    if value < 10:
        return "5_to_lt10"
    return "ge10"


def normalize_prop_safe(row: Dict[str, Any]):
    builder._LAST_MIN_EDGE_BUCKETS[0] = None
    safe_row = _sanitize_row(row)
    if safe_row is None:
        builder._LAST_REJECT[0] = 'g_sanitize'
        return None

    builder._LAST_REJECT[0] = ''
    leg = _orig_normalize_prop(safe_row)
    if leg is None:
        return None

    probability_source = str(
        safe_row.get("probability_source")
        or safe_row.get("model_source")
        or safe_row.get("history_source")
        or ""
    ).strip().lower()
    has_independent = (
        _as_float(safe_row.get("model_prob")) > 0
        or any(token in probability_source for token in (
            "model", "history", "empirical", "fbref", "statsbomb", "fotmob", "supabase"
        ))
    )

    if has_independent and leg.odds > 1:
        implied = 1.0 / leg.odds
        if implied <= 0:
            builder._LAST_REJECT[0] = 'g_implied'
            return None
        # Karten ohne belegbare Spieler-Historie ("Historie nicht verfuegbar") sind nur ML-Raten.
        try:
            _min_games = int(os.getenv("NETRATTLER_BUILDER_MIN_GAMES", "3"))
        except Exception:
            _min_games = 4
        if (leg.category in builder.PLAYER_CATEGORIES and _min_games > 0
                and int(getattr(leg, "games", 0) or 0) < _min_games):
            builder._LAST_REJECT[0] = 'g_no_history'
            return None
        # Settled builders 2026-11-04..08: model joint 48% vs market 35% vs actual 31% (2 legs) ->
        # raw model probabilities are overconfident. Shrink toward the market-implied probability.
        _raw_edge_pp = (leg.probability - implied) * 100.0
        _raw_ratio = leg.probability / implied
        if leg.category in builder.PLAYER_CATEGORIES:
            k = min(1.0, max(0.0, _as_float(os.getenv("NETRATTLER_PROP_PROB_SHRINK", "0.4"), 0.4)))
            shrunk = implied + k * (leg.probability - implied)
            leg = replace(leg, probability=round(max(0.03, min(0.95, shrunk)), 6))
        edge_pp = (leg.probability - implied) * 100.0

        min_edge_raw = _as_float(os.getenv("NETRATTLER_PROP_BUILDER_MIN_EDGE", "0.02"), 0.02)
        min_edge_pp = min_edge_raw * 100.0 if 0 < min_edge_raw <= 1 else min_edge_raw
        if leg.category in {"yellow_cards", "fouls", "fouls_won", "tackles", "tackles_committed"}:
            # Weak/noisy models (cards AUC ~0.59): allow near-fair legs so card/foul builders exist.
            min_edge_pp = _as_float(os.getenv("NETRATTLER_PROP_BUILDER_MIN_EDGE_CONTACT", "-8.0"), -8.0)
        if edge_pp < min_edge_pp:
            builder._LAST_REJECT[0] = 'g_min_edge'
            category = leg.category if leg.category in builder.PLAYER_CATEGORIES | builder.TEAM_CATEGORIES else "other"
            builder._LAST_MIN_EDGE_BUCKETS[0] = (
                category, _edge_pp_bucket(_raw_edge_pp), _edge_pp_bucket(edge_pp))
            return None

        max_edge_pp = _edge_pp_limit()
        if max_edge_pp > 0 and max(abs(edge_pp), abs(_raw_edge_pp)) > max_edge_pp:
            builder._LAST_REJECT[0] = 'g_max_edge'
            return None

        ratio_limit = _model_market_ratio_limit()
        model_market_ratio = max(leg.probability / implied, _raw_ratio)
        if ratio_limit > 0 and model_market_ratio > ratio_limit:
            builder._LAST_REJECT[0] = 'g_model_ratio'
            return None

        fair = 1.0 / leg.probability if leg.probability > 0 else 0.0
        leg = replace(leg, edge=round(edge_pp, 2), fair_odds=round(fair, 2))
    else:
        # Spieler-Legs ohne unabhaengige Historien-/Modellwahrscheinlichkeit sind geraten -> nie in Builder.
        if (leg.category in builder.PLAYER_CATEGORIES
                and os.getenv("NETRATTLER_BUILDER_ALLOW_UNMODELLED", "0") != "1"):
            builder._LAST_REJECT[0] = 'g_unmodelled'
            return None
        leg = replace(leg, edge=0.0)

    return leg


builder.normalize_prop = normalize_prop_safe


def _pin_btts_kind(desc):
    """Classify a Pinnacle related-market description: 'plain' (BTTS yes/no), 'combo' (BTTS & Over 2.5) or None.
    'BTTS & Home win', 'BTTS & Over 3.5', half/team variants are different markets with far higher prices."""
    d = str(desc or "").lower()
    if not ("both teams to score" in d or "btts" in d):
        return None
    if ("and total goals" in d or "& total goals" in d) and not any(w in d for w in ("half", "corner", "card")):
        return "combo_total"  # outcomes: "Yes & Over 2.5", "Yes & Under 2.5", ...
    combo = ("over 2.5" in d or "over 2,5" in d or "2.5 goals" in d)
    if combo:
        return None if any(w in d for w in ("win", "draw", "result", "3.5", "1.5", "4.5", "half")) else "combo"
    d = d.replace("1st half", "").replace("first half", "")
    if any(w in d for w in ("&", " and ", "+", "result", "win", "draw", "double chance", "total", "goals", "corner",
                            "card", "first", "second", "either", "home", "away", "team to score", "half")):
        return None
    return "plain"


def _pin_outcome_name(sub, price) -> str:
    """Pinnacle special prices carry participantId (designation is null): map it to the outcome name."""
    pid = price.get("participantId")
    for part in (sub.get("participants") or []):
        if pid is not None and part.get("id") == pid:
            return str(part.get("name") or "").strip().lower()
    return str(price.get("designation") or "").strip().lower()


def _pin_wanted(kind: str, name: str) -> bool:
    n = " ".join(name.replace("&", " & ").split())
    if kind == "combo_total":
        return n in {"yes & over 2.5", "yes & over 2,5"}
    if kind == "combo":
        return n in {"yes", "home"} or n.startswith("yes")
    return n in {"yes", "home"}



def _install_pinnacle_guard(bot) -> None:
    """Replace the buggy direct Pinnacle reader that treated American odds as decimal."""
    def fetch_pinnacle_match_odds_safe(match_id: int):
        cache_key = f"odds_{match_id}"
        cached = bot._cache_get(bot._PIN_ODDS_CACHE, cache_key)
        if cached is not None:
            return cached
        try:
            r = bot.requests.get(
                f"{bot.PINNACLE_BASE}/matchups/{match_id}/markets/related/straight",
                headers=bot.PINNACLE_HEADERS,
                timeout=10,
            )
            if not r.ok:
                bot._cache_set(bot._PIN_ODDS_CACHE, cache_key, None)
                return None

            result = {"match_id": match_id}
            for market in r.json() or []:
                mtype = str(market.get("type") or "").lower()
                period = int(market.get("period") or 0)
                for price in market.get("prices") or []:
                    pv = _pinnacle_decimal(price.get("price"))
                    des = str(price.get("designation") or "").lower()
                    pts = price.get("points")
                    if pv <= 1:
                        continue
                    if mtype == "moneyline" and period == 0:
                        if des == "home":
                            result["home_win"] = pv
                        elif des == "draw":
                            result["draw"] = pv
                        elif des == "away":
                            result["away_win"] = pv
                    elif mtype == "total" and period == 0 and pts == 2.5:
                        if des == "over":
                            result["over_25"] = pv
                        elif des == "under":
                            result["under_25"] = pv
                    elif mtype == "total" and period == 1:
                        if pts == 1.5 and des == "over":
                            result["over_15_ht"] = pv
                        elif pts == 0.5 and des == "over":
                            result["over_05_ht"] = pv

            correlated_observations = []
            try:
                r2 = bot.requests.get(
                    f"{bot.PINNACLE_BASE}/matchups/{match_id}/related",
                    headers=bot.PINNACLE_HEADERS,
                    timeout=8,
                )
                if r2.ok:
                    for sub in r2.json() or []:
                        desc = str((sub.get("special") or {}).get("description") or sub.get("description") or "").lower()
                        _kind = _pin_btts_kind(desc)
                        if _kind is None:
                            continue
                        is_combo = _kind in ("combo", "combo_total")
                        sub_id = sub.get("id")
                        if not sub_id:
                            if is_combo:
                                correlated_observations.append(None)
                            continue
                        rs = bot.requests.get(
                            f"{bot.PINNACLE_BASE}/matchups/{sub_id}/markets/straight",
                            headers=bot.PINNACLE_HEADERS,
                            timeout=8,
                        )
                        if not rs.ok:
                            if is_combo:
                                correlated_observations.append(None)
                            continue
                        received_at = datetime.now(timezone.utc).isoformat()
                        for m in rs.json() or []:
                            pp = int(m.get("period") or 0)
                            for p in m.get("prices") or []:
                                if not _pin_wanted(_kind, _pin_outcome_name(sub, p)):
                                    continue
                                observed = _pinnacle_decimal(p.get("price"))
                                if observed <= 1:
                                    continue
                                if is_combo and pp == 0:
                                    result["btts_over25_yes"] = observed
                                    # Evidence only; no quote_id or eligibility is inferred.
                                    correlated_observations.append(observed_related_market(
                                        match_id, sub, m, p, observed, received_at))
                                elif pp == 0:
                                    result["btts_yes"] = observed
                                elif pp == 1:
                                    result["btts_yes_ht"] = observed
            except Exception:
                # A partial/failed lookup cannot certify source observation completeness.
                correlated_observations.append(None)
            if len(correlated_observations) == 1 and correlated_observations[0] is not None:
                result[OBSERVATION] = correlated_observations[0]
            bot._cache_set(bot._PIN_ODDS_CACHE, cache_key, result)
            return result
        except Exception:
            bot._cache_set(bot._PIN_ODDS_CACHE, cache_key, None)
            return None

    bot.fetch_pinnacle_match_odds = fetch_pinnacle_match_odds_safe

    # Respect the configured cap for normal match singles after quote conversion.
    original_filter = bot.filter_tips_legacy_safe

    def filter_tips_legacy_safe_guarded(tips, market="btts", odds_data=None):
        rows = original_filter(tips, market=market, odds_data=odds_data)
        market_key = str(market or "").lower()
        if market_key not in {"1x2", "btts", "over25"}:
            return rows
        max_single = _as_float(os.getenv("NETRATTLER_MAX_SINGLE_ODDS", "0"), 0.0)
        if max_single <= 0:
            return rows
        clean = []
        for row in rows:
            q = _as_float(row.get("odds") or row.get("oddsYes"), 0.0)
            if 1.0 < q <= max_single:
                clean.append(row)
        return clean

    bot.filter_tips_legacy_safe = filter_tips_legacy_safe_guarded


def _combo_blocked_groups():
    raw = os.getenv("NETRATTLER_COMBO_BLOCK_GROUPS", "over15_ht,btts_ht")
    return {x.strip() for x in raw.split(",") if x.strip()}


def _combo_group(row: Dict[str, Any]) -> str:
    market = str(row.get("market") or "").lower()
    if market in {"btts", "over25", "combo", "btts_ht", "over15_ht", "1x2", "corners", "scorer"}:
        return market
    if market == "player_prop" or row.get("player"):
        return "player_prop"
    return market or "other"


def _combo_quality(row: Dict[str, Any], num_tips: int = 3) -> float:
    q = _as_float(row.get("odds") or row.get("oddsYes"), 0.0)
    p = _prob01(row.get("probability") or row.get("model_prob") or row.get("prob"))
    edge_pp = _as_float(row.get("edge_pct"), 0.0)
    if edge_pp == 0.0 and q > 1 and p > 0:
        edge_pp = (p - 1.0 / q) * 100.0
    confidence = _as_float(row.get("confidence"), 3.0)
    score = p * 100.0 + max(-10.0, min(30.0, edge_pp)) * 1.20 + confidence * 1.5
    # Longer accumulators should prefer stronger/lower-odds legs so 9-11 legs
    # can still fit inside the configured total-odds safety cap.
    if q > 1 and num_tips >= 7:
        score -= math.log(q) * (num_tips - 6) * 5.0
    return score


def _player_prop_combo_candidates(bot) -> List[Dict[str, Any]]:
    """Expose only independently modelled REAL-ODDS player props to cross-match combos."""
    out: List[Dict[str, Any]] = []
    strict = os.getenv("NETRATTLER_ORIGINAL_ONLY", "0") == "1"
    if strict:
        from netrattler_candidate_dispatch import combo_leg_has_source_proof, receipt_fields
    min_prob = _as_float(os.getenv("NETRATTLER_PLAYER_PROP_MIN_PROB", "0.55"), 0.55)
    if min_prob > 1:
        min_prob /= 100.0
    # Kombi-Beine muessen nur positiven Modell-Edge haben (kein Value-Zwang pro Bein).
    min_edge = _as_float(os.getenv("NETRATTLER_COMBO_PROP_MIN_EDGE", "0.0"), 0.0)
    if min_edge > 1:
        min_edge /= 100.0

    for raw in list(getattr(bot, "_NTR_BUILDER_PROP_POOL", []) or []):
        if not isinstance(raw, dict):
            continue
        safe = _sanitize_row(raw)
        if safe is None:
            continue
        q = _as_float(safe.get("odds"), 0.0)
        if q <= 1 or safe.get("real_observed_line") is False:
            continue

        p_raw = safe.get("model_prob")
        if p_raw in (None, "", 0, 0.0):
            p_raw = safe.get("probability") or safe.get("prob") or safe.get("hit_rate")
        p = _prob01(p_raw)
        if p < min_prob:
            continue
        edge = p - (1.0 / q)
        if edge <= min_edge:
            continue

        player = str(safe.get("player") or "").strip()
        market_label = str(safe.get("market") or safe.get("category") or "Player Prop").strip()
        if not player or _is_generic_player_label(player):
            continue
        category = str(safe.get("category") or "player_prop").lower()
        if category in {"first_scorer", "last_scorer"}:
            continue
        evidence = {}
        if strict:
            # The original Combo renderer presents scorer legs as Anytime.
            # Check the incoming market before binary normalization rewrites it.
            original_market = " ".join(str(raw.get("market") or "").lower().split())
            sides = {str(raw.get(key) or "").strip().lower() for key in ("side", "direction")}
            team_id = str(raw.get("player_team_id") or "").strip()
            if (category != "score" or original_market not in {
                    "anytime goalscorer", "anytime goal scorer", "to score", "player to score"}
                    or _as_float(raw.get("line"), -1.0) != 0.5
                    or not sides <= {"", "yes", "over"}
                    or not str(raw.get("player_id") or "").strip()
                    or not team_id or team_id not in {
                        str(raw.get("home_id") or "").strip(), str(raw.get("away_id") or "").strip()}
                    or not combo_leg_has_source_proof(raw)):
                continue
            evidence = receipt_fields(raw)
        market = "scorer" if category == "score" else "player_prop"
        selection = f"{player} — {market_label}"
        out.append({
            **evidence,
            "match": safe.get("match", ""),
            "league": safe.get("league", ""),
            "market": market,
            "tip": selection,
            "selection": selection,
            "player": player,
            "team": safe.get("team", ""),
            "category": category,
            "line": safe.get("line"),
            "odds": q,
            "oddsYes": q,
            "probability": round(p * 100.0, 2),
            "confidence": 3,
            "edge": round(edge, 6),
            "edge_pct": round(edge * 100.0, 2),
            "_no_real_odds": False,
            "_source": safe.get("source") or "observed_player_prop",
        })
    return out


def _install_multi_combo_guard(bot) -> None:
    """Build 3-12 leg variants from the best validated tips across every group."""
    original_generate = bot.generate_multi_combo_bets

    profiles = [
        ["btts", "over25", "corners", "1x2", "player_prop", "btts_ht", "over15_ht", "combo", "scorer"],
        ["player_prop", "1x2", "btts_ht", "over25", "corners", "btts", "scorer", "combo", "over15_ht"],
        ["corners", "combo", "scorer", "btts", "over15_ht", "player_prop", "1x2", "over25", "btts_ht"],
        ["1x2", "btts", "player_prop", "over25", "btts_ht", "corners", "combo", "scorer", "over15_ht"],
    ]

    def generate_all_groups_combo(all_tips, num_tips=3, *, target_date=None):
        try:
            n = max(3, min(12, int(num_tips)))
        except Exception:
            n = 3

        pool: List[Dict[str, Any]] = [dict(x) for x in (all_tips or []) if isinstance(x, dict)]
        pool.extend(_player_prop_combo_candidates(bot))

        strict_combo = os.getenv("NETRATTLER_ORIGINAL_ONLY", "0") == "1"
        if strict_combo:
            from datetime import datetime, timezone
            from netrattler_candidate_dispatch import combo_leg_has_source_proof
            clock = datetime.now(timezone.utc)
            from netrattler_apif_match_quotes import attach_receipt
            pool = [attach_receipt(row, now=clock) for row in pool]
            counted = len(pool)
            pool = [row for row in pool if combo_leg_has_source_proof(row, now=clock, target_date=target_date)]
            if len(pool) < counted:
                bot.log(f"COMBO_SOURCE_PROOF: {counted-len(pool)} excluded before ranking; {len(pool)} with source proof")


        # Deduplicate exact selections while retaining the strongest version.
        best: Dict[tuple, Dict[str, Any]] = {}
        from collections import Counter as _Counter
        drops = _Counter()  # diagnostics only; gates below are unchanged
        for row in pool:
            q = _as_float(row.get("odds") or row.get("oddsYes"), 0.0)
            p = _prob01(row.get("probability") or row.get("model_prob") or row.get("prob"))
            match = str(row.get("match") or "").strip()
            selection = str(row.get("selection") or row.get("tip") or "").strip()
            if not match or " vs " not in match or q <= 1 or p <= 0 or row.get("_no_real_odds") is True:
                drops["missing_match_quote_or_probability"] += 1
                continue
            grp = _combo_group(row)
            # The downstream generator has its own allow-list and quote/value gates.
            # Apply those before group diversification so rejected legs cannot crowd out valid ones.
            allowed_fn = getattr(bot, "_multi_combo_allowed_markets", None)
            if callable(allowed_fn):
                allowed = allowed_fn()
                market = str(row.get("market") or "btts").lower()
                if market not in allowed:
                    drops["market_not_allowed"] += 1
                    continue
                if q < 1.40:
                    drops["odds_below_1_40"] += 1
                    continue
                if p <= 1.0 / q:
                    drops["probability_not_above_implied"] += 1
                    continue
                caps = {"btts":4.0,"over25":4.5,"combo":8.0,"btts_ht":8.0,
                        "over15_ht":6.0,"1x2":4.0,"corners":6.0,"scorer":30.0}
                if q > caps.get(market, _as_float(os.getenv("NETRATTLER_MULTI_COMBO_MAX_LEG_ODDS", "12"),12)):
                    drops["leg_odds_cap"] += 1
                    continue
                if market != "scorer" and (p*q-1)*100 > 200:
                    drops["implausible_edge"] += 1
                    continue
            # Abgerechnete Kombis: Halbzeit-Maerkte (ohne Modell) 6 % Treffer, 1x2-Legs mit Fantasiequoten 13 %.
            if grp in _combo_blocked_groups():
                drops["blocked_group"] += 1
                continue
            if grp == "1x2" and q > _as_float(os.getenv("NETRATTLER_COMBO_MAX_1X2_ODDS", "4.5"), 4.5):
                drops["1x2_odds_cap"] += 1
                continue
            if q > builder.max_sane_leg_odds({"btts": "btts", "over25": "over_goals", "corners": "corners",
                                              "scorer": "score", "player_prop": "shots"}.get(grp, grp)):
                drops["max_sane_leg_odds"] += 1
                continue
            key = (
                match.lower(), _combo_group(row), selection.lower(),
                str(row.get("player") or "").lower(), str(row.get("line") or ""),
            )
            prev = best.get(key)
            if prev is None or _combo_quality(row, n) > _combo_quality(prev, n):
                best[key] = row
        pool = list(best.values())
        if strict_combo:
            fixtures = {str(r.get("fixture_id") or "").strip() for r in pool} - {""}
            reasons = ", ".join(f"{k}={v}" for k, v in sorted(drops.items()))
            bot.log(f"COMBO_RANKING_GATES: eligible={len(pool)} independent_fixtures={len(fixtures)} "
                    f"dropped=[{reasons}]")
        if len(pool) < n:
            if strict_combo:
                bot.log(f"COMBO_RANKING: {len(pool)} eligible selections for {n} legs")
            if os.getenv("NETRATTLER_COMBO_ALLOW_UNFILTERED_FALLBACK", "0") == "1":
                return original_generate(pool if strict_combo else all_tips, num_tips=n)
            return None

        by_group: Dict[str, List[Dict[str, Any]]] = {}
        for row in pool:
            by_group.setdefault(_combo_group(row), []).append(row)
        for rows in by_group.values():
            rows.sort(key=lambda r: _combo_quality(r, n), reverse=True)

        profile = profiles[(n - 3) % len(profiles)]
        selected: List[Dict[str, Any]] = []
        used_matches = set()
        used_keys = set()

        def add_row(row: Dict[str, Any]) -> bool:
            match_key = str(row.get("match") or "").lower().strip()
            key = (
                match_key, _combo_group(row),
                str(row.get("selection") or row.get("tip") or "").lower(),
            )
            if not match_key or match_key in used_matches or key in used_keys:
                return False
            selected.append(row)
            used_matches.add(match_key)
            used_keys.add(key)
            return True

        # First pass deliberately rotates groups, preventing the old corner-only
        # nesting (3L subset of 4L subset of 5L) and producing distinct variants.
        for group in profile:
            if len(selected) >= n:
                break
            for row in by_group.get(group, []):
                if add_row(row):
                    break

        # Fill remaining slots with the strongest unused tips from every group.
        if len(selected) < n:
            remaining = sorted(pool, key=lambda r: _combo_quality(r, n), reverse=True)
            for row in remaining:
                if len(selected) >= n:
                    break
                add_row(row)

        if len(selected) < n and not strict_combo:
            return None

        # Respect the existing combined-odds cap. If the diversified selection is
        # too expensive, rebuild with quality/odds efficiency for long combos.
        cap = _as_float(
            os.getenv("NETRATTLER_MULTI_COMBO_MAX_TOTAL_ODDS")
            or os.getenv("NETRATTLER_MULTI_COMBO_MAX_ODDS", "500"),
            500.0,
        )
        product = 1.0
        for row in selected:
            product *= _as_float(row.get("odds") or row.get("oddsYes"), 1.0)
        if cap > 0 and product > cap:
            selected = []
            used_matches.clear()
            efficiency = sorted(
                pool,
                key=lambda r: (
                    _combo_quality(r, n) / max(1.0, math.log(max(1.0001, _as_float(r.get("odds") or r.get("oddsYes"), 1.01))) + 1.0),
                    _combo_quality(r, n),
                ),
                reverse=True,
            )
            running = 1.0
            for row in efficiency:
                if len(selected) >= n:
                    break
                q = _as_float(row.get("odds") or row.get("oddsYes"), 0.0)
                match_key = str(row.get("match") or "").lower().strip()
                if q <= 1 or not match_key or match_key in used_matches:
                    continue
                # Keep room under the hard cap; for the final slot exact cap applies.
                if cap > 0 and running * q > cap:
                    continue
                selected.append(row)
                used_matches.add(match_key)
                running *= q
            if len(selected) < n and not strict_combo:
                return None

        from collections import Counter
        from netrattler_combo_rejection_diag import capture_rejections
        rejected_attempts = Counter()

        def evaluate(rows):
            if len(rows) != n:
                if strict_combo:
                    rejected_attempts["incomplete_candidate"] += 1
                return None
            if strict_combo:
                fixture_ids = {str(r.get("fixture_id") or "").strip() for r in rows}
                if "" in fixture_ids or len(fixture_ids) != n:
                    rejected_attempts["fixture_identity_conflict"] += 1
                    return None
                if cap > 0 and math.prod(_as_float(r.get("odds") or r.get("oddsYes"), 0.0)
                                         for r in rows) > cap:
                    rejected_attempts["wrapper_total_odds_cap"] += 1
                    return None
                with capture_rejections() as reasons:
                    result = original_generate(rows, num_tips=n)
                if not result:
                    rejected_attempts[reasons[0] if reasons else "unclassified_final_rejection"] += 1
                return result
            # Preserve the sole final evaluator and its inputs.
            return original_generate(rows, num_tips=n)

        result = evaluate(selected)
        if strict_combo and not result:
            # Diversification is a preference, not the only permitted ticket.
            # Try small deterministic alternatives from the same verified pool.
            # Never rerun source attach/filter or relax final evaluation.
            shrink = _as_float(os.getenv("NETRATTLER_COMBO_LEG_SHRINK_PP", "8"), 8.0) / 100.0

            def odds(row):
                return _as_float(row.get("oddsYes", row.get("odds")), 0.0)

            def net_value(row):
                p = _prob01(row.get("probability") or row.get("model_prob") or row.get("prob"))
                return max(0.05, min(0.95, p - shrink)) * odds(row)

            def identity(row):
                return (str(row.get("fixture_id") or "").strip(),
                        str(row.get("match") or "").strip().casefold(),
                        str(row.get("quote_id") or "").strip())

            ranked = sorted(pool, key=lambda row: (-net_value(row), -_combo_quality(row, n), identity(row)))
            priced = sorted(pool, key=lambda row: (odds(row), -net_value(row), identity(row)))
            try:
                max_props = max(0, int(os.getenv("NETRATTLER_MULTI_COMBO_MAX_PROP_LEGS", "1")))
            except (TypeError, ValueError):
                max_props = 1

            def ticket(order):
                rows, fixtures, matches = [], set(), set()
                props, total = 0, 1.0
                for row in order:
                    fixture, match, _ = identity(row)
                    market = str(row.get("market") or "btts").lower()
                    prop = market not in {
                        "btts", "over25", "corners", "1x2", "btts_ht", "over15_ht", "combo", "scorer",
                    }
                    if (not fixture or fixture in fixtures or not match or match in matches
                            or (prop and props >= max_props)):
                        continue
                    q = odds(row)
                    if q <= 1 or (cap > 0 and total * q > cap):
                        continue
                    rows.append(row)
                    fixtures.add(fixture)
                    matches.add(match)
                    props += prop
                    total *= q
                    if len(rows) == n:
                        break
                return rows

            seen = set()
            candidates = [ranked, priced]
            # Move one verified option to the front, then fill by adjusted EV.
            # At most 26 alternate evaluations, independent of pool size.
            for row in ranked[:16] + priced[:8]:
                candidates.append([row, *(r for r in ranked if r is not row)])
            for order in candidates:
                alternate = ticket(order)
                key = frozenset(identity(r) for r in alternate)
                if key in seen:
                    continue
                seen.add(key)
                result = evaluate(alternate)
                if result:
                    bot.log(f"COMBO_RANKING: verified alternative accepted for {n} legs")
                    break
            # Greedy orders can miss a feasible set under the combined price cap.
            # Exhaust small verified pools (for example 8 choose 3 = 56) without
            # adding odds requests or changing any final gate.
            from itertools import combinations
            exhaustive = math.comb(len(ranked), n) <= 56
            if not result and exhaustive:
                seen.add(frozenset(identity(r) for r in selected))
                for alternate in combinations(ranked, n):
                    key = frozenset(identity(r) for r in alternate)
                    if key in seen:
                        continue
                    seen.add(key)
                    result = evaluate(alternate)
                    if result:
                        bot.log(f"COMBO_RANKING: verified small-pool alternative accepted for {n} legs")
                        break
            if not result:
                coverage = "exhaustive" if exhaustive else "bounded"
                reasons = ", ".join(f"{code}={count}" for code, count in sorted(rejected_attempts.items()))
                bot.log(f"COMBO_RANKING: {len(pool)} eligible selections, no {n}-leg ticket passed "
                        f"final evaluation ({coverage} search); attempts={sum(rejected_attempts.values())}; "
                        f"reject_reasons=[{reasons}]")
        if result:
            groups = []
            for row in result.get("tips", []) or []:
                g = _combo_group(row)
                if g not in groups:
                    groups.append(g)
            result["combo_variant"] = f"mix-{(n - 3) % len(profiles) + 1}"
            result["source_groups"] = groups
            result["desc"] = f"ALL-GROUPS MIX · {', '.join(groups)}"
            try:
                bot.log(f"🎰 Combo {n}: All-Groups Mix · {', '.join(groups)}")
            except Exception:
                pass
        return result

    bot.generate_multi_combo_bets = generate_all_groups_combo


def main() -> None:
    import btts_bot

    _install_pinnacle_guard(btts_bot)
    _install_multi_combo_guard(btts_bot)

    def _legacy_estimated_builder_disabled(*_args, **_kwargs):
        try:
            btts_bot.log("🔑 Legacy Advanced-Props LLM Builder übersprungen — REAL_ODDS_ONLY")
        except Exception:
            pass
        return None

    btts_bot.run_advanced_props_bot = _legacy_estimated_builder_disabled
    btts_bot.main()


if __name__ == "__main__":
    main()
