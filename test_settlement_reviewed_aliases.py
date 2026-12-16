"""Gepruefte Vereins-Aliasse: offene Faelle vom 2026-12-16 mit vorhandenem DB-Ergebnis."""
import pytest

import netrattler_settlement_v16_final as s

CASES = [
    ("Spartak Varna", "Arda", "Spartak Varna", "Arda Kardzhali"),
    ("Boluspor", "Bodrumspor", "Boluspor", "Bodrum FK"),
    ("Shirak", "BKMA Yerevan", "Shirak", "BKMA"),
    ("Fredericia", "Akademisk Boldklub", "Fredericia", "AB"),
    ("Sfax Railway Sport", "AS Soliman", "Sfax Railways", "AS Soliman"),
    ("Amedspor", "Konyaspor", "Amed Sportif", "Konyaspor"),
    ("Skeid", "Ullensaker/Kisa", "Skeid", "Ull/Kisa"),
]


def _find(home, away, result_home, result_away, league=""):
    day = "2026-10-18"
    rows = [{"date": day, "match_date": day, "home_team": result_home, "away_team": result_away,
             "home_score": 2, "away_score": 1, "status": "FT", "league": league}]
    return s.find_result({"date": day, "match": f"{home} vs {away}", "market": "over25"}, rows)


@pytest.mark.parametrize("home,away,rh,ra", CASES)
def test_reviewed_alias_settles(home, away, rh, ra):
    res = _find(home, away, rh, ra)
    assert res and (res["home_score"], res["away_score"]) == (2, 1)


def test_alias_needs_strict_opponent():
    assert _find("Levski Sofia", "Arda", "CSKA Sofia", "Arda Kardzhali") is None


def test_unrelated_opponent_stays_pending():
    assert _find("Guidonia Montecelio", "Giugliano", "Guidonia Montecelio", "Perugia") is None


def test_youth_side_is_not_the_senior_side():
    assert _find("Ajax", "PSV", "Ajax", "PSV Eindhoven U19") is None
