#!/usr/bin/env python3
"""Screenshot-derived NETRATTLER Prop Builder styles.

This module is a surgical runtime layer over netrattler_builder_engine. It keeps
REAL_ODDS_ONLY and the existing guard, but replaces the noisy "one of every
legacy style" output with a small set of patterns reconstructed from the user's
Aystar / Tips-Bible / Nate / GodTipster screenshot library.

Important pricing rule: same-game builder legs are correlated. Individual leg
odds are observed bookmaker prices; their mathematical product is used only as
an internal selection/risk heuristic and is NEVER published as a bookmaker
Bet-Builder quote. The message explicitly asks for the live builder price.
"""
from __future__ import annotations

import math
from datetime import datetime
import re
import os
from typing import Dict, List, Optional, Sequence, Tuple

import netrattler_builder_engine as builder

_INSTALLED = False
_ORIG_BUILD = builder.build_builder_picks
_ORIG_FORMAT = builder.format_builder_message
_ORIG_TO_ROW = builder.BuilderPick.to_row
_ORIG_VALID = builder.valid_builder


def _f(value, default=0.0) -> float:
    try:
        return float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return default


def _min_edge() -> float:
    return _f(os.getenv("NETRATTLER_BUILDER_MIN_LEG_EDGE", "2.0"), 2.0)


def _modelled(leg: builder.PropLeg, min_edge: Optional[float] = None) -> bool:
    threshold = _min_edge() if min_edge is None else float(min_edge)
    return bool(not leg.estimated and leg.odds > 1 and leg.edge >= threshold)


def _strength(leg: builder.PropLeg) -> float:
    edge = max(0.0, min(30.0, float(leg.edge or 0.0))) / 100.0
    return (
        max(0.0, min(0.95, leg.probability)) * 0.57
        + max(0.0, min(1.0, leg.quality)) * 0.28
        + edge * 0.15
    )


def _valid_builder(legs, min_legs=2, max_legs=6):
    if not _ORIG_VALID(legs, min_legs=min_legs, max_legs=max_legs):
        return False
    by_player: Dict[str, set] = {}
    for leg in legs:
        by_player.setdefault(builder.norm(leg.player), set()).add(leg.category)
    for cats in by_player.values():
        if "score" in cats and "assist" in cats:
            return False
    return True


def _low_line(leg: builder.PropLeg) -> bool:
    limits = {
        "shots": 1.5,
        "sot": 1.5,
        "fouls": 1.5,
        "fouls_won": 1.5,
        "tackles": 2.0,
        "tackles_committed": 2.0,
        "tackles_received": 2.0,
        "offsides": 1.5,
        "goalkeeper_saves": 3.0,
    }
    limit = limits.get(leg.category)
    return bool(limit is not None and leg.line <= limit and leg.probability >= 0.53 and _modelled(leg))


def _pick_distinct(legs: Sequence[builder.PropLeg], count: int) -> List[builder.PropLeg]:
    out: List[builder.PropLeg] = []
    used = set()
    for leg in sorted(legs, key=_strength, reverse=True):
        key = builder.norm(leg.player)
        if not key or key in used:
            continue
        used.add(key)
        out.append(leg)
        if len(out) >= count:
            break
    return out


def _tips_bible(props: Sequence[builder.PropLeg], match_date: str) -> List[builder.BuilderPick]:
    out: List[builder.BuilderPick] = []
    by_match: Dict[str, List[builder.PropLeg]] = {}
    for leg in props:
        by_match.setdefault(leg.match, []).append(leg)

    for _, rows in by_match.items():
        volume = sorted([x for x in rows if _low_line(x)], key=_strength, reverse=True)
        anchors = sorted(
            [x for x in rows if x.category == "score_assist" and x.probability >= 0.35 and _modelled(x)],
            key=_strength,
            reverse=True,
        )
        if len(volume) < 3:
            continue

        def pick_volume(max_legs: int, min_prob: float) -> List[builder.PropLeg]:
            chosen: List[builder.PropLeg] = []
            per_player: Dict[str, int] = {}
            per_cat: Dict[str, int] = {}
            for leg in volume:
                if leg.probability < min_prob:
                    continue
                pkey = builder.norm(leg.player)
                if per_player.get(pkey, 0) >= 2 or per_cat.get(leg.category, 0) >= 4:
                    continue
                if not _valid_builder(chosen + [leg], min_legs=1, max_legs=12):
                    continue
                chosen.append(leg)
                per_player[pkey] = per_player.get(pkey, 0) + 1
                per_cat[leg.category] = per_cat.get(leg.category, 0) + 1
                if len(chosen) >= max_legs:
                    break
            return chosen

        safe = pick_volume(3, 0.62)
        value = pick_volume(5, 0.56)
        deep8 = pick_volume(8, 0.53)
        deep9 = pick_volume(9, 0.53)
        if anchors:
            anchor = anchors[0]
            deep8 = ([anchor] + [x for x in deep8 if x.key() != anchor.key()])[:8]
            deep9 = ([anchor] + [x for x in deep9 if x.key() != anchor.key()])[:9]

        configs = (
            (safe, 3, "SAFE LOW-LINE 3L", 2.0, 7.5, 0.75),
            (value, 5, "VALUE LOW-LINE 5L", 3.0, 16.0, 0.50),
            (deep8, 8, "DEEP LOW-LINE 8L", 5.0, 35.0, 0.25),
            (deep9, 9, "DEEP LOW-LINE 9L", 7.0, 55.0, 0.10),
        )
        for legs, size, variant, min_product, max_product, stake in configs:
            if len(legs) != size:
                continue
            pick = builder._make_builder("TIPS BIBLE", variant, legs, match_date, stake)
            if pick and min_product <= pick.total_odds <= max_product:
                out.append(pick)
    return out


def _nate_category(props: Sequence[builder.PropLeg], match_date: str) -> List[builder.BuilderPick]:
    out: List[builder.BuilderPick] = []
    labels = {
        "shots": "SHOTS", "sot": "SOT", "fouls": "FOULS", "fouls_won": "FOULS WON", "yellow_cards": "YELLOW CARDS",
        "tackles": "TACKLES", "tackles_committed": "TACKLES", "tackles_received": "TACKLES RECEIVED",
        "goalkeeper_saves": "KEEPER SAVES",
    }
    groups: Dict[Tuple[str, str], List[builder.PropLeg]] = {}
    for leg in props:
        if leg.category in labels and _modelled(leg):
            groups.setdefault((leg.match, leg.category), []).append(leg)
    for (_, category), rows in groups.items():
        ranked = _pick_distinct(rows, 6)
        # Nate style: ONE builder per category and match, as long as the legs allow (6 -> 5 -> 4 -> 3).
        for size, tier, cap in ((6, "HIGH", 65.0), (5, "VALUE", 35.0), (4, "VALUE", 22.0), (3, "SAFE", 18.0)):
            if len(ranked) < size:
                continue
            if tier == "SAFE" and any(x.probability < 0.60 for x in ranked[:size]):
                continue
            pick = builder._make_builder("NATE CATEGORY", f"{labels[category]} {tier} {size}L", ranked[:size], match_date, 0.5)
            if pick and pick.total_odds <= cap:
                out.append(pick)
                break
    return out


def _nate_foul_duel(props: Sequence[builder.PropLeg], match_date: str, contexts=None) -> List[builder.BuilderPick]:
    """Nate-Duell: Favorit 'gefoult werden' + Aussenseiter 'Fouls begangen'; oder zwei gleich starke Teams.
    Mehr Beine (bis 6) nur, wenn jedes Bein hohe Wahrscheinlichkeit hat."""
    out: List[builder.BuilderPick] = []
    by_match: Dict[str, List[builder.PropLeg]] = {}
    for leg in props:
        if leg.category in ("fouls", "fouls_won", "sot", "shots", "tackles", "tackles_committed") and _modelled(leg):
            by_match.setdefault(leg.match, []).append(leg)
    fav_cats = ("fouls_won", "sot", "shots")
    dog_cats = ("fouls", "tackles", "tackles_committed")
    caps = {6: 80.0, 5: 55.0, 4: 40.0, 3: 25.0, 2: 12.0}
    for match, rows in by_match.items():
        dog = builder.underdog_team(match, contexts or [])
        if dog:
            side_a = [x for x in rows if x.category in fav_cats and x.team and not builder.team_matches(x.team, dog)]
            side_b = [x for x in rows if x.category in dog_cats and x.team and builder.team_matches(x.team, dog)]
            tag = "FAV ATTACK + DOG DUELS"
        else:
            ctx = builder._context_for_match(match, contexts or []) or {}
            ho = builder.as_float(ctx.get("home_odds") or ctx.get("odds_home") or ctx.get("home_win_odds") or ctx.get("homeOdds"))
            ao = builder.as_float(ctx.get("away_odds") or ctx.get("odds_away") or ctx.get("away_win_odds") or ctx.get("awayOdds"))
            if not (1.0 < ho <= 3.2 and 1.0 < ao <= 3.2 and abs(ho - ao) < 0.25):
                continue
            teams: Dict[str, List[builder.PropLeg]] = {}
            for x in rows:
                if x.category in ("fouls", "sot", "tackles", "tackles_committed") and x.team and x.probability >= 0.65:
                    teams.setdefault(builder.norm(x.team), []).append(x)
            if len(teams) < 2:
                continue
            side_a, side_b = list(teams.values())[:2]
            tag = "BALANCED MIX"
        side_a, side_b = _pick_distinct(sorted(side_a, key=_strength, reverse=True), 3), _pick_distinct(sorted(side_b, key=_strength, reverse=True), 3)
        if not side_a or not side_b:
            continue
        pool = []  # abwechselnd, staerkste zuerst
        for i in range(3):
            pool += [x for x in (side_a[i:i + 1] + side_b[i:i + 1])]
        for size in (6, 5, 4, 3, 2):
            chosen = pool[:size]
            if len(chosen) < size or len({builder.norm(x.team) for x in chosen}) < 2:
                continue
            if size > 4 and any(x.probability < 0.65 for x in chosen):
                continue  # mehr Beine nur mit hoher Wahrscheinlichkeit
            pick = builder._make_builder("NATE FOUL DUEL", f"{tag} {size}L", chosen, match_date, 0.25 if size > 3 else 0.30)
            if pick and pick.total_odds <= caps[size]:
                out.append(pick)
                break
    return out


def _godtipster_profiles(props: Sequence[builder.PropLeg], match_date: str) -> List[builder.BuilderPick]:
    out: List[builder.BuilderPick] = []
    groups: Dict[Tuple[str, str], List[builder.PropLeg]] = {}
    for leg in props:
        if _modelled(leg):
            groups.setdefault((leg.match, builder.norm(leg.player)), []).append(leg)
    for _, rows in groups.items():
        best: Dict[str, builder.PropLeg] = {}
        for leg in sorted(rows, key=_strength, reverse=True):
            best.setdefault(leg.category, leg)
        profiles = (
            ("ATTACK", [best.get("score_assist"), best.get("sot"), best.get("shots")]),
            ("ATTACK + FOUL MAGNET", [best.get("score_assist"), best.get("sot"), best.get("fouls_won")]),
            ("SHOTS + SOT", [best.get("shots"), best.get("sot")]),
            ("ALL-ROUND VOLUME", [best.get("shots"), best.get("sot"), best.get("fouls_won"), best.get("tackles") or best.get("tackles_committed")]),
            ("MIDFIELD", [best.get("fouls"), best.get("fouls_won"), best.get("tackles") or best.get("tackles_committed")]),
            ("DISCIPLINE", [best.get("yellow_cards"), best.get("fouls")]),
        )
        for variant, maybe in profiles:
            legs = [x for x in maybe if x is not None]
            if len(legs) < 2 or not _valid_builder(legs):
                continue
            pick = builder._make_builder("GODTIPSTER PROFILE", variant, legs, match_date, 0.35)
            if pick and pick.total_odds <= (35.0 if variant == "DISCIPLINE" else 18.0):
                out.append(pick)
    return out


def _nate_alt_lines(props: Sequence[builder.PropLeg], match_date: str) -> List[builder.BuilderPick]:
    out: List[builder.BuilderPick] = []
    by_match: Dict[str, List[builder.PropLeg]] = {}
    for leg in props:
        by_match.setdefault(leg.match, []).append(leg)
    allowed = {"shots", "sot", "fouls", "fouls_won", "tackles", "tackles_committed", "goalkeeper_saves"}
    for _, rows in by_match.items():
        groups: Dict[Tuple[str, str], List[builder.PropLeg]] = {}
        for leg in rows:
            if leg.category in allowed and _modelled(leg):
                groups.setdefault((builder.norm(leg.player), leg.category), []).append(leg)
        for (player_key, _), lines in groups.items():
            by_line: Dict[float, builder.PropLeg] = {}
            for leg in sorted(lines, key=_strength, reverse=True):
                by_line.setdefault(round(leg.line, 3), leg)
            variants = sorted(by_line.values(), key=lambda x: x.line)
            if len(variants) < 2:
                continue
            supports = sorted(
                [x for x in rows if builder.norm(x.player) != player_key and x.category in allowed and _modelled(x)],
                key=_strength,
                reverse=True,
            )
            if not supports:
                continue
            support = supports[0]
            for leg in variants[:3]:
                tier = "SAFE" if leg.probability >= 0.68 else "VALUE" if leg.probability >= 0.52 else "HIGH"
                pick = builder._make_builder("NATE ALT-LINE", f"{tier} {leg.line:g}+", [leg, support], match_date, 0.35)
                if pick and pick.total_odds <= 20.0:
                    out.append(pick)
    return out


def _aystar_booking(props: Sequence[builder.PropLeg], match_date: str) -> List[builder.BuilderPick]:
    out: List[builder.BuilderPick] = []
    cards = [x for x in props if x.category == "yellow_cards" and _modelled(x)]
    by_match: Dict[str, List[builder.PropLeg]] = {}
    for leg in cards:
        by_match.setdefault(leg.match, []).append(leg)
    for _, rows in by_match.items():
        ranked = _pick_distinct(rows, 4)
        for size, variant, cap in ((2, "SAME GAME 2L", 25.0), (3, "SAME GAME 3L", 55.0), (4, "SAME GAME 4L", 100.0)):
            if len(ranked) >= size:
                pick = builder._make_builder("AYSTAR BOOKING", variant, ranked[:size], match_date, 0.20)
                if pick and pick.total_odds <= cap:
                    out.append(pick)
    best_by_match: Dict[str, builder.PropLeg] = {}
    for leg in sorted(cards, key=_strength, reverse=True):
        best_by_match.setdefault(builder.norm(leg.match), leg)
    cross = list(best_by_match.values())
    for size, cap in ((3, 60.0), (4, 120.0)):
        if len(cross) >= size:
            pick = builder._make_builder("AYSTAR BOOKING", f"CROSS MATCH {size}L", cross[:size], match_date, 0.10)
            if pick and pick.total_odds <= cap:
                out.append(pick)
    return out


def _aystar_mix(props: Sequence[builder.PropLeg], match_date: str) -> List[builder.BuilderPick]:
    out: List[builder.BuilderPick] = []
    by_match: Dict[str, List[builder.PropLeg]] = {}
    for leg in props:
        by_match.setdefault(leg.match, []).append(leg)
    for _, rows in by_match.items():
        attack = sorted([x for x in rows if x.category == "score_assist" and _modelled(x)], key=_strength, reverse=True)
        cards = _pick_distinct([x for x in rows if x.category == "yellow_cards" and _modelled(x)], 4)
        configs = (
            (attack[:1] + cards[:2], 3, "ATTACK + 2 BOOKED 3L", 45.0),
            (attack[:2] + cards[:2], 4, "2 ATTACK + 2 BOOKED 4L", 100.0),
        )
        for legs, size, variant, cap in configs:
            if len(legs) != size or not _valid_builder(legs):
                continue
            pick = builder._make_builder("AYSTAR MIX", variant, legs, match_date, 0.10)
            if pick and pick.total_odds <= cap:
                out.append(pick)
    return out


def _library_same_game_mix(props: Sequence[builder.PropLeg], match_date: str) -> List[builder.BuilderPick]:
    """Library-style same-game mixes using only real/modelled legs.

    Examples mirrored from the user's reference set:
    attack/scorer/assist + cards, player volume + fouls, player + corners/teamline.
    Same-game combined price is never synthesized for publication.
    """
    out: List[builder.BuilderPick] = []
    by_match: Dict[str, List[builder.PropLeg]] = {}
    for leg in props:
        if _modelled(leg):
            by_match.setdefault(leg.match, []).append(leg)

    attack_cats = {"score", "assist", "score_assist", "shots", "sot"}
    contact_cats = {"fouls", "fouls_won", "tackles", "tackles_committed", "tackles_received", "yellow_cards"}
    team_cats = {"team_cards", "match_cards", "team_corners", "corners", "match_corners", "btts", "btts_ht", "over_goals", "match_goals"}

    for match, rows in by_match.items():
        attack = sorted([x for x in rows if x.category in attack_cats], key=_strength, reverse=True)
        contact = sorted([x for x in rows if x.category in contact_cats], key=_strength, reverse=True)
        team = sorted([x for x in rows if x.category in team_cats], key=_strength, reverse=True)

        configs = []
        if attack and team:
            configs.append(("PLAYER + TEAMLINE 2L", [attack[0], team[0]], 0.50))
        if attack and contact:
            configs.append(("ATTACK + CONTACT 2L", [attack[0], contact[0]], 0.50))
        if attack and contact and team:
            configs.append(("ATTACK + CONTACT + TEAMLINE 3L", [attack[0], contact[0], team[0]], 0.30))

        # Two different players and two observed prices, not the single
        # "score OR assist" market. Fixture and player names alone aren't proof.
        scorer_assist = next(
            ([score, assist] for score in attack for assist in attack
             if score.category == "score" and assist.category == "assist"
             and score.line == assist.line == 0.5
             and score.fixture_id and score.fixture_id == assist.fixture_id
             and score.player_id and assist.player_id and score.player_id != assist.player_id
             and builder.norm(score.player) != builder.norm(assist.player)
             and score.quote_id and assist.quote_id and score.quote_id != assist.quote_id
             and score.odds_observed is True and assist.odds_observed is True
             and _valid_builder([score, assist], min_legs=2, max_legs=2)),
            None,
        )
        if scorer_assist:
            configs.append(("SCORER + ASSIST 2L", scorer_assist, 0.25))

        scorer = next((x for x in attack if x.category in {"score", "assist", "score_assist"}), None)
        cards = next((x for x in team if x.category in {"team_cards", "match_cards"}), None)
        second_attack = next((x for x in attack if scorer is None or x.key() != scorer.key()), None)
        if scorer and cards and second_attack:
            configs.append(("SCORER/ASSIST + CARDS + ATTACK 3L", [scorer, cards, second_attack], 0.25))

        corner = next((x for x in team if x.category in {"team_corners", "corners", "match_corners"}), None)
        player_volume = next((x for x in attack if x.category in {"shots", "sot"}), None)
        if corner and player_volume:
            configs.append(("PLAYER + CORNERS 2L", [player_volume, corner], 0.40))

        seen = set()
        for variant, legs, stake in configs:
            key = tuple(sorted(x.key() for x in legs))
            if key in seen or len({x.key() for x in legs}) != len(legs):
                continue
            seen.add(key)
            if not _valid_builder(legs, min_legs=2, max_legs=4):
                continue
            pick = builder._make_builder("LIBRARY SAME GAME", variant, legs, match_date, stake)
            if pick:
                out.append(pick)
    return out


def _library_cross_match(props: Sequence[builder.PropLeg], match_date: str) -> List[builder.BuilderPick]:
    """Library rule: cross-match builders use 2-5 DIFFERENT games.

    One real/modelled leg per game; mixed-market and same-category variants.
    REAL_ODDS_ONLY/model-edge guards remain unchanged.
    """
    eligible = [
        x for x in props
        if _modelled(x)
        and x.category in {
            "shots", "sot", "fouls", "fouls_won", "tackles",
            "tackles_committed", "tackles_received", "yellow_cards",
            "goalkeeper_saves", "score", "assist", "score_assist", "offsides",
        }
    ]
    by_match: Dict[str, List[builder.PropLeg]] = {}
    for leg in eligible:
        by_match.setdefault(builder.norm(leg.match), []).append(leg)

    best_per_match: List[builder.PropLeg] = []
    for rows in by_match.values():
        ranked = sorted(rows, key=_strength, reverse=True)
        if ranked:
            best_per_match.append(ranked[0])
    best_per_match.sort(key=_strength, reverse=True)

    out: List[builder.BuilderPick] = []
    configs = (
        (2, "CROSS 2 MATCHES", 12.0, 0.75),
        (3, "CROSS 3 MATCHES", 25.0, 0.50),
        (4, "CROSS 4 MATCHES", 60.0, 0.25),
        (5, "CROSS 5 MATCHES", 120.0, 0.10),
    )
    for size, label, max_odds, stake in configs:
        if len(best_per_match) < size:
            continue
        chosen: List[builder.PropLeg] = []
        used_cats = set()
        # First pass favors market diversity.
        for leg in best_per_match:
            if leg.category in used_cats:
                continue
            chosen.append(leg)
            used_cats.add(leg.category)
            if len(chosen) >= size:
                break
        # Fill remaining slots from other matches if categories repeat.
        if len(chosen) < size:
            used_matches = {builder.norm(x.match) for x in chosen}
            for leg in best_per_match:
                if builder.norm(leg.match) in used_matches:
                    continue
                chosen.append(leg)
                used_matches.add(builder.norm(leg.match))
                if len(chosen) >= size:
                    break
        if len(chosen) != size or len({builder.norm(x.match) for x in chosen}) != size:
            continue
        pick = builder._make_builder("LIBRARY CROSS MATCH", label, chosen, match_date, stake)
        if pick and pick.total_odds <= max_odds:
            out.append(pick)

    # Same-category cross-match variants like booking/shots/fouls accas.
    labels = {
        "yellow_cards": "BOOKINGS",
        "shots": "SHOTS",
        "sot": "SOT",
        "fouls": "FOULS",
        "fouls_won": "FOULS WON",
        "tackles": "TACKLES",
        "tackles_committed": "TACKLES",
        "goalkeeper_saves": "SAVES",
    }
    for cat, title in labels.items():
        per_match: List[builder.PropLeg] = []
        for rows in by_match.values():
            ranked = sorted([x for x in rows if x.category == cat], key=_strength, reverse=True)
            if ranked:
                per_match.append(ranked[0])
        per_match.sort(key=_strength, reverse=True)
        for size, cap in ((2, 18.0), (3, 40.0), (4, 80.0)):
            if len(per_match) < size:
                continue
            legs = per_match[:size]
            if len({builder.norm(x.match) for x in legs}) != size:
                continue
            pick = builder._make_builder(
                "LIBRARY CROSS MATCH",
                f"{title} {size} GAMES",
                legs,
                match_date,
                0.35 if size == 2 else 0.20,
            )
            if pick and pick.total_odds <= cap:
                out.append(pick)
    return out


def _library_cross_mix(props: Sequence[builder.PropLeg], match_date: str) -> List[builder.BuilderPick]:
    """Five/six independently modelled markets, one exact quote per fixture."""
    allowed = {"shots", "sot", "fouls", "fouls_won", "tackles", "tackles_committed",
               "tackles_received", "yellow_cards", "goalkeeper_saves", "score",
               "assist", "score_assist", "offsides"}
    def observed_before_kickoff(leg):
        try:
            quote = datetime.fromisoformat(leg.quote_observed_at.replace("Z", "+00:00"))
            kickoff = datetime.fromisoformat(leg.kickoff.replace("Z", "+00:00"))
            return quote.utcoffset() is not None and kickoff.utcoffset() is not None and quote < kickoff
        except (AttributeError, TypeError, ValueError):
            return False

    ranked = sorted((x for x in props if x.category in allowed and _modelled(x)
                     and x.fixture_id and x.player_id and x.quote_id
                     and x.odds_observed is True and observed_before_kickoff(x)), key=_strength, reverse=True)
    def market_type(leg):
        return "tackles_committed" if leg.category == "tackles" else leg.category

    best = {}
    for leg in ranked:
        best.setdefault(leg.fixture_id, leg)
    out = []
    for size in (5, 6):
        if size == 6:
            if not out:
                break
            seed = out[0].legs
            used = {x.fixture_id for x in seed}
            options = [seed + [x] for x in ranked if x.fixture_id not in used]
        else:
            seed = list(best.values())[:size]
            if len(seed) != size:
                break
            options = [seed]
        if size == 5 and len({market_type(x) for x in seed}) == 1:
            for alternative in ranked:
                if market_type(alternative) != market_type(seed[0]):
                    i = next((i for i, x in enumerate(seed)
                              if x.fixture_id == alternative.fixture_id), size - 1)
                    options.append(seed[:i] + [alternative] + seed[i + 1:])
        for legs in options:
            if (len({market_type(x) for x in legs}) < 2
                    or len({x.fixture_id for x in legs}) != size
                    or len({builder.norm(x.match) for x in legs}) != size
                    or len({x.quote_id for x in legs}) != size
                    or not _valid_builder(legs, min_legs=size, max_legs=size)):
                continue
            pick = builder._make_builder("LIBRARY CROSS MIX", f"CROSS MIX {size}L",
                                         legs, match_date, 0.10)
            if pick and pick.total_odds <= 120.0:
                out.append(pick)
                break
    return out


def _pick_rank(pick: builder.BuilderPick) -> Tuple[float, float, float, float]:
    avg_q = sum(x.quality for x in pick.legs) / len(pick.legs)
    avg_p = sum(x.probability for x in pick.legs) / len(pick.legs)
    avg_e = sum(max(0.0, x.edge) for x in pick.legs) / len(pick.legs)
    diversity = len({x.category for x in pick.legs}) / len(pick.legs)
    style_bonus = {
        "TIPS BIBLE": 0.30,
        "GODTIPSTER PROFILE": 0.28,
        "NATE CATEGORY": 0.24,
        "NATE FOUL DUEL": 0.22,
        "NATE ALT-LINE": 0.20,
        "AYSTAR BOOKING": 0.16,
        "AYSTAR MIX": 0.15,
        "KEEPER SAVES": 0.10,
        "SAME PLAYER": 0.08,
        "PLAYER DUEL": 0.07,
        "CROSS MATCH PROP ACCA": 0.05,
    }.get(pick.style, 0.0)
    odds_penalty = max(0.0, math.log(max(1.0, pick.total_odds / 15.0))) * 0.10
    score = avg_q + avg_p * 0.22 + min(0.12, avg_e / 100.0 * 0.35) + diversity * 0.06 + style_bonus - odds_penalty
    return score, avg_p, avg_e, -pick.total_odds


# Styles with >=11 settled picks in 14 days and <=1 win (2026-10-22): SAME GAME MIXED 0/45, CROSS MATCH PROP ACCA 1/37,
# CROSS MATCH 0/20, SAME MATCH AVAILABLE 0/19, SOT LADDER 0/11. Override: NETRATTLER_BUILDER_DISABLED_STYLES (comma list, "-" = none).
_DEFAULT_DISABLED = "SAME GAME MIXED,CROSS MATCH PROP ACCA,CROSS MATCH,SAME MATCH AVAILABLE,SOT LADDER"


def disabled_styles() -> set:
    raw = os.getenv("NETRATTLER_BUILDER_DISABLED_STYLES", _DEFAULT_DISABLED).strip()
    return set() if raw in ("", "-") else {x.strip().upper() for x in raw.split(",") if x.strip()}


def _strict_edge() -> bool:
    return str(os.getenv("NETRATTLER_BUILDER_STRICT_EDGE", "false")).lower() in {"1", "true", "yes", "on"}


def build_builder_picks(raw_props, match_contexts=None, match_date=None, max_builders=None):
    """Premium/modelled builders first; COMPAT fallback for real observed quotes.

    Bug (Run #802): the premium gate above needs an independent model edge on
    every leg. Kambi/Pinnacle player props without matched player history carry
    edge=0 on purpose (bookmaker-implied probability is never a model edge), so
    84 valid real-odds legs produced 0 builders. When nothing modelled
    qualifies and STRICT_EDGE is off (engine mode COMPAT_REAL_ODDS), fall back
    to the engine builders built from real observed quotes only. Estimated or
    derived legs stay excluded, no odds are invented.
    """
    picks = _build_modelled(raw_props, match_contexts, match_date, max_builders)
    if picks or _strict_edge():
        return picks
    run_date = match_date or builder.date.today().isoformat()
    max_count = max_builders or builder.as_int(os.getenv("NETRATTLER_MAX_BUILDERS_PER_RUN", "30"), 30)
    compat = _ORIG_BUILD(raw_props, match_contexts, run_date, max_builders=max_count)
    return [p for p in compat if not any(x.estimated for x in p.legs)][:max_count]


def _build_modelled(raw_props, match_contexts=None, match_date=None, max_builders=None):
    run_date = match_date or builder.date.today().isoformat()
    max_count = max_builders or builder.as_int(os.getenv("NETRATTLER_MAX_BUILDERS_PER_RUN", "30"), 30)
    props = builder.deduplicate_props(raw_props)
    allow_team = str(os.getenv("NETRATTLER_BUILDER_ALLOW_TEAM_MARKETS", "false")).lower() in {"1", "true", "yes", "on"}
    if not allow_team:
        props = [p for p in props if p.category in builder.PLAYER_CATEGORIES and p.category != "result"]
    props = [p for p in props if _modelled(p)]

    premium: List[builder.BuilderPick] = []
    premium += _tips_bible(props, run_date)
    premium += _nate_category(props, run_date)
    from netrattler_nate_patterns import selections
    premium += selections(props, run_date, _modelled, _strength)
    premium += _godtipster_profiles(props, run_date)
    premium += _aystar_booking(props, run_date)
    premium += _aystar_mix(props, run_date)
    premium += _library_same_game_mix(props, run_date)
    cross_mix = _library_cross_mix(props, run_date)
    mixed_legsets = {frozenset(leg.key() for leg in pick.legs) for pick in cross_mix}
    premium += [pick for pick in _library_cross_match(props, run_date)
                if frozenset(leg.key() for leg in pick.legs) not in mixed_legsets]
    premium += cross_mix

    legacy = _ORIG_BUILD(raw_props, match_contexts, run_date, max_builders=max(30, max_count * 2))
    fallback_styles = {"KEEPER SAVES", "SAME PLAYER", "PLAYER DUEL", "CROSS MATCH PROP ACCA"}
    legacy = [
        p for p in legacy
        if p.style in fallback_styles
        and all(_modelled(x) for x in p.legs)
        and not any(x.estimated for x in p.legs)
    ]

    combined = premium + legacy
    seen = set()
    unique: List[builder.BuilderPick] = []
    for pick in combined:
        if pick.builder_id in seen:
            continue
        seen.add(pick.builder_id)
        unique.append(pick)
    unique = [p for p in unique if p.style not in disabled_styles()]
    unique.sort(key=_pick_rank, reverse=True)

    limits = {
        "TIPS BIBLE": 4, "GODTIPSTER PROFILE": 4, "NATE CATEGORY": 4, "NATE FOUL DUEL": 3,
        "NATE ALT-LINE": 4, "NATE ALT-TOGETHER": 2, "NATE FIXED 2X2": 3,
        "NATE ALT-LINE 5L": 1, "NATE ALT-LINE 6L": 1, "NATE ALT-TOGETHER 5L": 1, "NATE ALT-TOGETHER 6L": 1,
        "NATE FOUL TACKLES": 3, "NATE SHOT TRIPLET": 3, "NATE SIZE FIVE": 2, "NATE SIZE SIX": 2, "AYSTAR BOOKING": 3, "AYSTAR MIX": 2,
        "KEEPER SAVES": 2, "SAME PLAYER": 2, "PLAYER DUEL": 1,
        "CROSS MATCH PROP ACCA": 2,
        "LIBRARY SAME GAME": 4,
        "LIBRARY CROSS MATCH": 4, "LIBRARY CROSS MIX": 2,
    }
    out: List[builder.BuilderPick] = []
    style_count: Dict[str, int] = {}
    match_count: Dict[str, int] = {}
    max_per_match = builder.as_int(os.getenv("NETRATTLER_MAX_BUILDERS_PER_MATCH", "8"), 8)

    for style in ("NATE FOUL DUEL", "NATE FOUL TACKLES", "NATE SHOT TRIPLET", "NATE FIXED 2X2",
                  "NATE SIZE FIVE", "NATE SIZE SIX", "NATE ALT-LINE 5L", "NATE ALT-TOGETHER 5L",
                  "NATE ALT-LINE 6L", "NATE ALT-TOGETHER 6L", "NATE ALT-LINE", "NATE ALT-TOGETHER", "TIPS BIBLE", "GODTIPSTER PROFILE",
                  "NATE CATEGORY", "AYSTAR BOOKING", "AYSTAR MIX", "LIBRARY SAME GAME", "LIBRARY CROSS MATCH", "LIBRARY CROSS MIX"):
        for pick in unique:
            if pick.style != style:
                continue
            key = pick.legs[0].match if len({x.match for x in pick.legs}) == 1 else "CROSS"
            if key != "CROSS" and match_count.get(key,0)>=max_per_match:
                continue
            out.append(pick)
            style_count[style] = 1
            match_count[key] = match_count.get(key, 0) + 1
            break
        if len(out) >= max_count:
            return out

    selected = {x.builder_id for x in out}
    for pick in unique:
        if pick.builder_id in selected:
            continue
        limit = limits.get(pick.style, 1)
        if style_count.get(pick.style, 0) >= limit:
            continue
        key = pick.legs[0].match if len({x.match for x in pick.legs}) == 1 else "CROSS"
        if key != "CROSS" and match_count.get(key, 0) >= max_per_match:
            continue
        out.append(pick)
        selected.add(pick.builder_id)
        style_count[pick.style] = style_count.get(pick.style, 0) + 1
        match_count[key] = match_count.get(key, 0) + 1
        if len(out) >= max_count:
            break
    return out


_CAT_DE = {
    "sot": "Schüsse aufs Tor", "shots": "Schüsse", "fouls": "Fouls", "fouls_won": "Gefoult",
    "tackles": "Tacklings", "tackles_committed": "Tacklings", "tackles_received": "Getackelt",
    "yellow_cards": "Gelbe Karte", "sot_outside_box": "Schüsse aufs Tor (außerhalb Box)",
    "shots_outside_box": "Schüsse (außerhalb Box)", "score": "Torschütze", "assist": "Vorlage",
    "first_scorer": "Erster Torschütze", "last_scorer": "Letzter Torschütze",
    "saves": "Paraden", "offsides": "Abseits", "passes": "Pässe",
}


def _clean_player(name):
    text = re.sub(r"\s+player'?s?\b.*$", "", str(name or ""), flags=re.I).strip()
    return text or str(name or "")


def _clean_market(leg):
    label = _CAT_DE.get(leg.category)
    if label:
        try:
            line = float(leg.line)
        except (TypeError, ValueError):
            line = 0.0
        if leg.category in ("score", "first_scorer", "last_scorer", "yellow_cards", "assist"):
            return label
        return f"{label} Über {line:g}" if line else label
    text = str(leg.market or "")
    text = re.sub(r"\(.*?\)", "", text)
    text = text.split("|")[0]
    text = re.sub(r"player'?s?\s+(occurrence\s+line\s+)?", "", text, flags=re.I)
    text = " ".join(text.split())
    pl = " ".join(str(getattr(leg, "player", "") or "").split())
    while pl and text.lower().startswith(pl.lower()):  # Spielername steht schon in der Zeile davor
        text = text[len(pl):].strip()
    text = re.sub(r"\b((?:over|under)\s+[\d.]+)\s+\1\b", r"\1", text, flags=re.I)
    return text or str(leg.market or "")


def _nate_market(leg):
    """'Schüsse Über 2' -> '2+ Schüsse' (Nate-Schreibweise); sonst der bereinigte Markt."""
    label = _CAT_DE.get(leg.category)
    try:
        line = float(leg.line)
    except (TypeError, ValueError):
        line = 0.0
    if label and leg.category not in ("score", "first_scorer", "last_scorer", "yellow_cards", "assist") and line:
        need = int(line) if line == int(line) else int(line) + 1
        return f"{need}+ {label}"
    return _clean_market(leg)


_LADDER_CATS = {"shots", "sot", "fouls", "fouls_won", "tackles", "tackles_committed", "shots_outside_box", "sot_outside_box"}


def ladder_tiers(pick, steps=3, floor=0.03):
    """Nate-Leiter: alle Beine zusammen eine Stufe hoeher (2+ -> 3+ -> 4+), Wahrscheinlichkeit aus der L10-Reihe.
    Nur wenn jedes Bein eine Historie hat und eine zaehlbare Kategorie ist; Rueckgabe [(shift, [(leg, need)], p)]."""
    legs = list(pick.legs)
    if len(legs) < 2 or any(l.category not in _LADDER_CATS for l in legs):
        return []
    series = []
    for l in legs:
        ser = (builder.LEG_HISTORY.get((builder.norm(l.player), l.category)) or [])[:10]
        if len(ser) < 5:
            return []
        series.append(ser)
    out = []
    for shift in range(steps):
        p, needs = 1.0, []
        for l, ser in zip(legs, series):
            ln = float(l.line or 1)
            need = (int(ln) if ln == int(ln) else int(ln) + 1) + shift
            hits = sum(1 for v in ser if v >= need)
            p *= (hits + 1) / (len(ser) + 2)
            needs.append(need)
        p *= 0.97 ** (len(legs) - 1)
        if p >= floor:
            out.append((shift, needs, p))
    return out


PUBLIC_STYLE = {
    "NATE FIXED 2X2": "2×2", "NATE FOUL TACKLES": "Fouls + Tackles",
    "NATE ALT-LINE 5L": "Alt-Line · 5 Beine", "NATE ALT-LINE 6L": "Alt-Line · 6 Beine",
    "NATE ALT-TOGETHER 5L": "Alt-Line · Alle 5", "NATE ALT-TOGETHER 6L": "Alt-Line · Alle 6",
    "NATE SIZE FIVE": "5er-Erweiterung", "NATE SIZE SIX": "6er-Erweiterung",
    "NATE SHOT TRIPLET": "Schuss-Trio", "NATE ALT-TOGETHER": "Alt-Line · Alle",
    "NATE ALT-LINE": "Alt-Line", "NATE FOUL DUEL": "Foul-Duell", "NATE CATEGORY": "Kategorie", "GODTIPSTER PROFILE": "Profil",
    "TIPS BIBLE": "Standard", "AYSTAR BOOKING": "Karten", "AYSTAR MIX": "Mix",
    "LIBRARY SAME GAME": "Same Game", "LIBRARY CROSS MATCH": "Cross Match", "LIBRARY CROSS MIX": "Cross-Mix",
}


def public_style(style):
    """Sichtbarer Stilname ohne Quellen-/Personennamen."""
    return PUBLIC_STYLE.get(str(style).upper(), str(style).title())


def format_builder_message(pick: builder.BuilderPick) -> str:
    same_match = len({x.match for x in pick.legs}) == 1 and len(pick.legs) > 1
    try:
        import netrattler_player_photos as _npp
        _photo = _npp.anchor(_clean_player(pick.legs[0].player))
    except Exception:
        _photo = ""
    lines = [f"{_photo}🔥 <b>BET BUILDER</b> · {public_style(pick.style)}", f"<i>{pick.variant}</i>"]
    if same_match:
        lines.append(f"⚽ <b>{pick.legs[0].match}</b>")
    lines.append("")
    for leg in pick.legs:
        icon = builder.CATEGORY_ICON.get(leg.category, "🎯")
        match_suffix = "" if same_match else f"  <i>({leg.match})</i>"
        lines.append(f"{icon} <b>{_clean_player(leg.player)}</b> {_nate_market(leg)} @ {leg.odds:.2f}{match_suffix}")
        try:
            _hist = builder.history_text(leg)
        except Exception:
            _hist = ""
        if _hist:
            lines.append(f"      📈 <i>{_hist}</i>")
    tiers = ladder_tiers(pick)
    if len(tiers) >= 2:
        lines += ["", "🪜 <b>Leiter</b> (alle Beine eine Stufe höher):"]
        for shift, needs, p in tiers:
            lbl = f"{needs[0]}+" if len(set(needs)) == 1 else "/".join(f"{n}+" for n in needs)
            lines.append(f"    {lbl} bei allen Beinen · {p * 100:.0f}% · faire Quote {1 / p:.1f}")
        lines.append("    <i>faire Modellquote, Buchmacherquote der Stufe prüfen</i>")
    lines.append("")
    if same_match:
        _prod = 1.0
        for _l in pick.legs:
            _prod *= float(_l.odds)
        lines.append(f"💰 Quote (Einzelquoten multipliziert): <b>{_prod:.2f}</b> · Buchmacher-Builder-Preis liegt meist tiefer, live prüfen")
    else:
        lines.append(f"💰 Rechnerische Kombi-Quote: <b>{pick.total_odds:.2f}</b> · Kein bestätigtes Kombi-Angebot, beim Buchmacher prüfen")
        lines.append(f"🔥 Einsatz: <b>{pick.stake:.2f} Units</b> (nur bei bestätigter Quote)")
    return "\n".join(lines)


def _to_row(self: builder.BuilderPick):
    row = _ORIG_TO_ROW(self)
    if len({x.match for x in self.legs}) == 1 and len(self.legs) > 1:
        row["total_odds"] = 0.0
        row["stake"] = 0.0
        row["estimated_odds"] = True
    return row


def install() -> None:
    global _INSTALLED
    if _INSTALLED:
        return
    builder.valid_builder = _valid_builder
    builder.build_builder_picks = build_builder_picks
    builder.format_builder_message = format_builder_message
    builder.BuilderPick.to_row = _to_row
    _INSTALLED = True
