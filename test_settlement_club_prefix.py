"""Club-form prefixes (AS/SS) must not block strict settlement matching.

Real case 2026-12-04: tip "Bologna vs Roma" stayed pending although ESPN stored
"Bologna vs AS Roma" 1-0 in match_results.
"""
import os

os.environ.setdefault("SUPABASE_URL", "")
os.environ.setdefault("SUPABASE_KEY", "")

import netrattler_identity_hub as hub
import netrattler_settlement_v16_final as s


def test_prefix_variants_match():
    assert hub.teams_match("Roma", "AS Roma")
    assert hub.teams_match("Lazio", "SS Lazio")
    assert hub.teams_match("Monaco", "AS Monaco")


def test_prefix_does_not_merge_different_clubs():
    assert not hub.teams_match("AS Roma", "AS Monaco")
    assert not hub.teams_match("Roma", "Lazio")
    assert not hub.teams_match("USA", "US Lecce")
    assert not hub.teams_match("Inter", "Inter Miami")


def test_bologna_roma_settles_against_espn_row():
    tip = {"tip_id": "btts_2026-12-04_30294", "date": "2026-12-04", "market": "btts",
           "match": "Bologna vs Roma", "league": "Serie A", "tip": "YES", "status": "pending"}
    res = {"source": "espn", "match_date": "2026-12-04", "home_team": "Bologna", "away_team": "AS Roma",
           "home_score": 1, "away_score": 0, "league": "2026-27-italian-serie-a", "status": "finished",
           "event_id": "401874984", "_result_table": "match_results"}
    found = s.find_result(tip, [res])
    assert found and (found["home_score"], found["away_score"]) == (1, 0)
    out = s.settle_tip(tip, [res], [])
    assert out["status"] == "loss"
