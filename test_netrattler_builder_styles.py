#!/usr/bin/env python3
from __future__ import annotations
import os
os.environ.setdefault("NETRATTLER_PROP_PROB_SHRINK", "1")
os.environ.setdefault("NETRATTLER_BUILDER_MIN_GAMES", "0")  # tests cover other guard logic; shrink has its own test

import os

import netrattler_builder_engine as builder
import netrattler_builder_styles as styles

styles.install()

os.environ["NETRATTLER_BUILDER_MIN_ODDS"] = "2.5"
os.environ["NETRATTLER_PROP_BUILDER_MIN_ODDS"] = "2.5"
os.environ["NETRATTLER_BUILDER_MAX_LEGS"] = "9"
os.environ["NETRATTLER_BUILDER_MIN_LEG_EDGE"] = "2.0"


def row(player, market, category, line, odds, prob, match="Sunderland vs Arsenal"):
    return {
        "player": player, "team": "", "match": match, "league": "PL",
        "market": market, "category": category, "line": line, "odds": odds,
        "source": "kambi_ub", "model_prob": prob, "probability": prob,
        "hit_rate": prob, "games": 15,
    }


def test_tips_bible_and_nate():
    rows = [
        row("Bukayo Saka", "To Score or Assist", "score_assist", .5, 1.75, .66),
        row("Kai Havertz", "1+ Shots on Target", "sot", .5, 1.45, .74),
        row("Bukayo Saka", "1+ Shots on Target", "sot", .5, 1.38, .78),
        row("Enzo Le Fee", "1+ Shots", "shots", .5, 1.28, .84),
        row("Nordi Mukiele", "2+ Tackles", "tackles", 1.5, 1.55, .71),
        row("Jurrien Timber", "1+ Tackles", "tackles", .5, 1.30, .82),
        row("Riccardo Calafiori", "1+ Tackles", "tackles", .5, 1.32, .80),
        row("Bukayo Saka", "2+ Fouls Won", "fouls_won", 1.5, 1.80, .65),
        row("Granit Xhaka", "1+ Tackles", "tackles", .5, 1.35, .79),
        row("Declan Rice", "1+ Fouls Committed", "fouls", .5, 1.30, .83),
        row("Martin Odegaard", "1+ Fouls Won", "fouls_won", .5, 1.40, .76),
    ]
    picks = builder.build_builder_picks(rows, match_date="2026-09-25", max_builders=30)
    assert any(p.style == "TIPS BIBLE" for p in picks)
    assert any(p.style == "NATE CATEGORY" for p in picks)
    assert any(p.style == "GODTIPSTER PROFILE" for p in picks)
    noisy = {"SAME GAME MIXED", "SAME MATCH AVAILABLE", "MIXED EDGE", "FAVORITE SCRIPT", "ATTACK SCRIPT"}
    assert all(p.style not in noisy for p in picks)
    same = next(p for p in picks if p.style == "TIPS BIBLE")
    msg = builder.format_builder_message(same)
    assert "Einzelquoten multipliziert" in msg
    assert "Gesamt-Quote" not in msg
    db = same.to_row()
    assert db["total_odds"] == 0.0 and db["stake"] == 0.0 and db["estimated_odds"] is True


def test_aystar_and_alt_lines():
    cards = [
        row("Bruno Fernandes", "To Score or Assist", "score_assist", .5, 2.10, .55, "Man Utd vs Man City"),
        row("Phil Foden", "To Score or Assist", "score_assist", .5, 2.00, .57, "Man Utd vs Man City"),
        row("Patrick Dorgu", "To Get a Card", "yellow_cards", .5, 3.00, .39, "Man Utd vs Man City"),
        row("Lisandro Martinez", "To Get a Card", "yellow_cards", .5, 3.20, .38, "Man Utd vs Man City"),
    ]
    picks = builder.build_builder_picks(cards, match_date="2026-09-25", max_builders=20)
    assert any(p.style == "AYSTAR BOOKING" for p in picks)
    assert any(p.style == "AYSTAR MIX" for p in picks)
    assert all("SAFE" not in p.variant for p in picks if p.style.startswith("AYSTAR"))

    alts = [
        row("Player X", "1+ Tackles", "tackles", .5, 1.45, .78, "M vs N"),
        row("Player X", "2+ Tackles", "tackles", 1.5, 2.10, .58, "M vs N"),
        row("Player X", "3+ Tackles", "tackles", 2.5, 3.40, .38, "M vs N"),
        row("Player Y", "1+ Fouls", "fouls", .5, 1.40, .76, "M vs N"),
        row("Player Z", "1+ SOT", "sot", .5, 1.50, .72, "M vs N"),
    ]
    picks = builder.build_builder_picks(alts, match_date="2026-09-25", max_builders=20)
    nate = [p for p in picks if p.style == "NATE ALT-LINE"]
    assert not nate  # no provider-backed original receipt in this legacy fixture


def test_library_same_game_mix_with_real_teamline():
    old_allow = os.environ.get("NETRATTLER_BUILDER_ALLOW_TEAM_MARKETS")
    os.environ["NETRATTLER_BUILDER_ALLOW_TEAM_MARKETS"] = "true"
    try:
        rows = [
            row("Bruno Fernandes", "To Assist", "assist", .5, 2.10, .56, "Hull vs Man Utd"),
            row("Bryan Mbeumo", "To Score", "score", .5, 2.20, .53, "Hull vs Man Utd"),
            row("Match Cards", "Over 3 Cards", "match_cards", 3.0, 1.85, .66, "Hull vs Man Utd"),
            row("Bruno Fernandes", "2+ Shots", "shots", 1.5, 1.60, .70, "Hull vs Man Utd"),
        ]
        picks = builder.build_builder_picks(rows, match_date="2026-09-25", max_builders=30)
        mixed = [p for p in picks if p.style == "LIBRARY SAME GAME"]
        assert mixed, picks
        assert any(
            {"assist", "score", "shots"} & {x.category for x in p.legs}
            and "match_cards" in {x.category for x in p.legs}
            for p in mixed
        ), mixed
    finally:
        if old_allow is None:
            os.environ.pop("NETRATTLER_BUILDER_ALLOW_TEAM_MARKETS", None)
        else:
            os.environ["NETRATTLER_BUILDER_ALLOW_TEAM_MARKETS"] = old_allow


def test_library_cross_match_uses_distinct_games():
    rows = [
        row("P1", "2+ Shots", "shots", 1.5, 1.65, .72, "Game A vs Game B"),
        row("P2", "1+ SOT", "sot", .5, 1.70, .70, "Game C vs Game D"),
        row("P3", "2+ Fouls Won", "fouls_won", 1.5, 1.80, .67, "Game E vs Game F"),
        row("P4", "To Get a Card", "yellow_cards", .5, 2.20, .55, "Game G vs Game H"),
        row("P5", "2+ Tackles", "tackles", 1.5, 1.75, .68, "Game I vs Game J"),
    ]
    picks = builder.build_builder_picks(rows, match_date="2026-09-25", max_builders=30)
    cross = [p for p in picks if p.style == "LIBRARY CROSS MATCH"]
    assert any(len(p.legs) == 2 for p in cross), cross
    assert any(len(p.legs) >= 3 for p in cross), cross
    for pick in cross:
        assert len({x.match for x in pick.legs}) == len(pick.legs), pick
        msg = builder.format_builder_message(pick)
        assert "Rechnerische Kombi-Quote" in msg
        assert "Kein bestätigtes Kombi-Angebot" in msg
        assert "Gesamt-Quote:" not in msg


def test_unmodelled_and_bad_correlation_rejected():
    unmodelled = [
        {"player": "A", "match": "A vs B", "league": "X", "market": "1+ Shots",
         "category": "shots", "line": .5, "odds": 1.40, "source": "kambi_ub"},
        {"player": "B", "match": "A vs B", "league": "X", "market": "1+ SOT",
         "category": "sot", "line": .5, "odds": 1.50, "source": "kambi_ub"},
        {"player": "C", "match": "A vs B", "league": "X", "market": "1+ Fouls",
         "category": "fouls", "line": .5, "odds": 1.50, "source": "kambi_ub"},
    ]
    # STRICT_EDGE: legs without independent model edge never become builders.
    os.environ["NETRATTLER_BUILDER_STRICT_EDGE"] = "true"
    try:
        assert builder.build_builder_picks(unmodelled, match_date="2026-09-25", max_builders=20) == []
    finally:
        os.environ.pop("NETRATTLER_BUILDER_STRICT_EDGE", None)

    score = builder.normalize_prop(row("P", "To Score", "score", .5, 2.4, .50, "Q vs R"))
    assist = builder.normalize_prop(row("P", "To Give an Assist", "assist", .5, 3.0, .40, "Q vs R"))
    assert score and assist
    assert builder.valid_builder([score, assist]) is False


def test_compat_real_odds_fallback_run802():
    """Run #802: 84 real Kambi legs without model edge produced generated=0."""
    os.environ["NETRATTLER_BUILDER_ALLOW_UNMODELLED"] = "1"  # Legacy-Pfad explizit; Produktion sperrt ungeratene Legs
    try:
        _compat_real_odds_fallback_body()
    finally:
        os.environ.pop("NETRATTLER_BUILDER_ALLOW_UNMODELLED", None)


def _compat_real_odds_fallback_body():
    os.environ.pop("NETRATTLER_BUILDER_STRICT_EDGE", None)
    rows = []
    for m in range(4):
        match = f"T{m}A vs T{m}B"
        for p in range(6):
            rows.append({"player": f"Sot{m}{p}", "match": match, "league": "X", "market": "1+ SOT",
                         "category": "sot", "line": .5, "odds": 1.6 + .1 * p, "source": "kambi_ub"})
        for p in range(5):
            rows.append({"player": f"Sc{m}{p}", "match": match, "league": "X", "market": "Anytime Scorer",
                         "category": "score", "line": .5, "odds": 2.4 + .3 * p, "source": "kambi_ub"})
    from unittest.mock import patch
    histories = {(builder.norm(row["player"]), row["category"]): [1] * 10 for row in rows}
    with patch.dict(builder.LEG_HISTORY, histories):
        picks = builder.build_builder_picks(rows, match_date="2026-10-10", max_builders=18)
    assert picks, "real-odds pool with measured recent form must yield builders"
    assert all(not any(x.estimated for x in p.legs) for p in picks)
    assert all(x.odds > 1 and x.source.startswith("kambi") for p in picks for x in p.legs)
    msg = builder.format_builder_message(picks[0])
    assert "Edge +0.0%" not in msg


def main():
    test_compat_real_odds_fallback_run802()
    test_tips_bible_and_nate()
    test_aystar_and_alt_lines()
    test_library_same_game_mix_with_real_teamline()
    test_library_cross_match_uses_distinct_games()
    test_unmodelled_and_bad_correlation_rejected()
    print("OK: NETRATTLER screenshot builder styles regression passed")


if __name__ == "__main__":
    main()


def test_ladder_tiers_added_to_builder_message():
    import netrattler_builder_styles as st
    for n in ("A", "B"):
        builder.LEG_HISTORY[(builder.norm(n), "shots")] = [2, 3, 2, 4, 2, 3, 2, 3, 2, 2]
    legs = [builder.PropLeg(player=n, team="", match="X vs Y", league="L", market="shots", category="shots", line=2.0,
                            odds=1.5, probability=.7, source="kambi_ub", quality=.7, edge=3.0) for n in ("A", "B")]
    pick = builder.BuilderPick(builder_id="t", style="NATE CATEGORY", variant="v", legs=legs, total_odds=2.25, stake=0.0,
                               estimated_odds=True, match_date="2026-10-29")
    msg = st.format_builder_message(pick)
    assert "Leiter" in msg and "3+ bei allen Beinen" in msg
    builder.LEG_HISTORY.clear()


def test_single_prop_tips_cards_fouls_tackles():
    import netrattler_builder_engine as eng
    def leg(player, cat, match, odds=2.0, prob=0.58, edge=8.0):
        return eng.PropLeg(player=player, team="T", match=match, league="L", market=f"{player} {cat}", category=cat,
                           line=1.5, odds=odds, probability=prob, source="1xbet", kickoff="", hit_rate=0.0,
                           games=5, quality=0.6, estimated=False, edge=edge, fair_odds=1/prob)
    props = [leg("A One", "yellow_cards", "X vs Y"), leg("B Two", "fouls", "X vs Y"),
             leg("C Three", "tackles_committed", "X vs Y"), leg("D Four", "fouls", "X vs Y", edge=-5.0),
             leg("E Five", "tackles_committed", "X vs Y")]
    picks = eng._single_prop_tips(props, "2026-11-10")
    cats = sorted(p.legs[0].category for p in picks)
    assert cats == ["fouls", "tackles_committed", "tackles_committed", "yellow_cards"]  # negative-edge fouls leg dropped
    assert all(p.leg_count == 1 and p.style.startswith("EINZELWETTE") for p in picks)


def test_nate_foul_duel_favorite_won_vs_underdog_committed():
    m = "Arsenal vs Sunderland"
    def r(p, cat, team, odds, prob, mk):
        d = row(p, mk, cat, .5, odds, prob, match=m); d["team"] = team; return d
    rows = [
        r("Bukayo Saka", "fouls_won", "Arsenal", 1.70, .72, "1+ Fouls Won"),
        r("Martin Odegaard", "fouls_won", "Arsenal", 1.60, .70, "1+ Fouls Won"),
        r("Granit Xhaka", "fouls", "Sunderland", 1.65, .70, "1+ Fouls Committed"),
        r("Enzo Le Fee", "fouls", "Sunderland", 1.60, .72, "1+ Fouls Committed"),
    ]
    ctx = [{"match": m, "home_odds": 1.40, "away_odds": 7.0}]
    picks = styles.build_builder_picks(rows, ctx, "2026-11-21")
    assert not any(p.style == 'NATE FOUL DUEL' for p in picks)


def test_nate_foul_duel_two_strong_teams():
    m = "Bayern vs Dortmund"
    def r(p, team, odds, prob):
        d = row(p, "1+ Fouls Committed", "fouls", .5, odds, prob, match=m); d["team"] = team; return d
    rows = [r("A Kimmich", "Bayern", 1.65, .72), r("B Goretzka", "Bayern", 1.60, .70),
            r("C Can", "Dortmund", 1.62, .71), r("D Sabitzer", "Dortmund", 1.66, .69)]
    ctx = [{"match": m, "home_odds": 2.0, "away_odds": 2.2}]
    picks = styles.build_builder_picks(rows, ctx, "2026-11-21")
    duel = [p for p in picks if getattr(p, "style", "") == "NATE FOUL DUEL"]
    assert not duel  # a shared rank does not prove both players have FC + FW


def test_nate_foul_duel_mix_with_sot_and_tackles():
    m = "Arsenal vs Sunderland"
    def r(p, cat, team, odds, prob, mk):
        d = row(p, mk, cat, .5, odds, prob, match=m); d["team"] = team; return d
    rows = [
        r("Saka", "fouls_won", "Arsenal", 1.70, .72, "1+ Fouls Won"),
        r("Havertz", "sot", "Arsenal", 1.60, .73, "1+ Shots on Target"),
        r("Xhaka", "tackles", "Sunderland", 1.62, .71, "1+ Tackles"),
        r("Le Fee", "fouls", "Sunderland", 1.66, .70, "1+ Fouls Committed"),
    ]
    ctx = [{"match": m, "home_odds": 1.40, "away_odds": 7.0}]
    duel = [p for p in styles.build_builder_picks(rows, ctx, "2026-11-21") if getattr(p, "style", "") == "NATE FOUL DUEL"]
    assert not duel  # unrelated shots/tackles are not exact foul-duel legs


def test_distinct_scorer_and_assist_exact_fixture():
    a = dict(row("Kai Havertz", "Anytime Goalscorer", "score", .5, 2.1, .68),
             fixture_id="731", player_id="11", quote_id="q11", odds_observed=True)
    b = dict(row("Bukayo Saka", "To Give an Assist", "assist", .5, 2.2, .68),
             fixture_id="731", player_id="12", quote_id="q12", odds_observed=True)
    def variants(rows):
        return [p for p in builder.build_builder_picks(rows, match_date="2026-09-25", max_builders=30)
                if p.variant == "SCORER + ASSIST 2L"]
    matched = variants([a, b])
    assert len(matched) == 1
    assert [x.category for x in matched[0].legs] == ["score", "assist"]
    for changed in ({"fixture_id": "999"}, {"player_id": "11"}, {"quote_id": "q11"},
                    {"odds_observed": False}, {"fixture_id": ""}):
        assert not variants([a, dict(b, **changed)])


def test_cross_mix_five_and_six_require_exact_mixed_legs():
    pool = [dict(row("Player "+name, "1+ Shots", "shots", .5, 1.8, .71, f"Home{i} vs Away{i}"),
                 fixture_id=str(i+1), player_id=str(10+i), quote_id=f"q{i}", odds_observed=True,
                 quote_observed_at="2026-09-25T10:00:00Z", kickoff="2026-09-25T20:00:00Z")
            for i, name in enumerate(("Alpha", "Bravo", "Charlie", "Delta", "Echo", "Foxtrot"))]
    alternative = dict(pool[0], market="1+ Shots on Target", category="sot",
                       odds=1.9, model_prob=.60, probability=.60, quote_id="alt")
    def selected(rows):
        return [p for p in builder.build_builder_picks(rows, match_date="2026-09-25", max_builders=30)
                if p.style == "LIBRARY CROSS MIX"]
    assert not selected(pool)
    assert not selected(pool + [dict(alternative, odds_observed=False)])
    assert not selected(pool + [dict(alternative, quote_observed_at="")])
    assert not selected(pool + [dict(alternative, quote_observed_at=alternative["kickoff"])])
    picks = selected(pool + [alternative])
    assert {len(p.legs) for p in picks} == {5, 6}
    by_size = {len(p.legs): {x.quote_id for x in p.legs} for p in picks}
    assert by_size[5] < by_size[6]
    for p in picks:
        assert len({x.fixture_id for x in p.legs}) == len(p.legs)
        assert {x.category for x in p.legs} == {"shots", "sot"}
        assert not getattr(p, "bookmaker_total_odds", None)
    assert {len(p.legs) for p in selected(pool[:-1] + [alternative])} == {5}
    from unittest.mock import patch
    real_make = builder._make_builder
    def reject_five(style, variant, legs, match_date, stake):
        if style == "LIBRARY CROSS MIX":
            assert len(legs) == 5  # six must not reach the model cap check
            return None
        return real_make(style, variant, legs, match_date, stake)
    with patch.object(builder, "_make_builder", side_effect=reject_five):
        assert not selected(pool + [alternative])
