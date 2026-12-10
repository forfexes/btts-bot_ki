"""Open tips whose result was stored but never matched (real rows of 2026-09..11)."""
import netrattler_settlement_v16_final as s


def row(home, away, hs, aw, day, league="", source="fotmob"):
    return {"home_team": home, "away_team": away, "home_score": hs, "away_score": aw,
            "match_date": day, "league": league, "source": source}


def score(match, day, league, rows):
    res = s.find_result({"match": match, "date": day, "league": league, "market": "over25"}, rows)
    return None if res is None else (res["home_score"], res["away_score"])


SENIOR = row("Slavia Prague", "Arsenal", 1, 2, "2026-11-04", "Champions League")
YOUTH = row("Slavia Prague U19", "Arsenal U19", 1, 0, "2026-11-04", "UEFA Youth League - League Stage")


def test_u19_tip_takes_the_u19_row_next_to_the_senior_game():
    assert score("Slavia Prague vs Arsenal", "2026-11-04", "UEFA - Youth League U19", [SENIOR, YOUTH]) == (1, 0)


def test_u19_tip_never_takes_the_senior_score():
    assert score("Slavia Prague vs Arsenal", "2026-11-04", "UEFA - Youth League U19", [SENIOR]) is None


def test_senior_tip_keeps_the_senior_score():
    assert score("Slavia Prague vs Arsenal", "2026-11-04", "UEFA - Champions League", [SENIOR, YOUTH]) == (1, 2)


def test_nordic_letters_and_transliterations():
    pairs = [("Sundby BK vs Vanloese IF", row("Sundby BK", "Vanløse IF", 0, 1, "2026-10-03")),
             ("Skjervoey vs Skedsmo", row("Skjervøy", "Skedsmo", 1, 2, "2026-10-03")),
             ("Hvidovre vs Hillerod Fodbold", row("Hvidovre", "Hillerød", 1, 0, "2026-10-03")),
             ("FC Nordsjaelland vs Odense BK", row("FC Nordsjælland", "Odense BK", 0, 0, "2026-10-03")),
             ("Hearts vs St Mirren", row("Heart of Midlothian", "St Mirren", 5, 0, "2026-10-03"))]
    for match, stored in pairs:
        assert score(match, "2026-10-03", "", [stored]) == (stored["home_score"], stored["away_score"]), match


def test_reserve_suffix_spellings_are_the_same_side():
    stored = row("Mallorca B", "Orihuela", 0, 2, "2026-10-18")
    assert score("Mallorca II vs Orihuela", "2026-10-18", "", [stored]) == (0, 2)


def test_reserve_row_never_settles_the_first_team():
    stored = row("Vizela", "Sporting CP B", 0, 2, "2026-10-10")
    assert score("Vizela vs Sporting CP", "2026-10-10", "", [stored]) is None
