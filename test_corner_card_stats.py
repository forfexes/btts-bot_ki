from datetime import datetime, timezone
import pytest
from netrattler_candidate_dispatch import corner_stats
import netrattler_five_owner_dynamic_qa as q

NOW = datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc)
ROW = {"fixture_id": "1612299", "selection": "Over 8.5 Ecken", "probability": 63.4, "expected_corners": 10.4,
       "home_avg_corners": 5.8, "away_avg_corners": 4.1, "home_avg_corners_against": 4.2,
       "away_avg_corners_against": 5.0, "corner_history_home_games": 15, "corner_history_away_games": 12}

def test_three_real_values():
    s = corner_stats(ROW, NOW)
    assert s["stat_1"]["value"] == "H 5,8 · A 4,1 (L15/L12)"
    assert s["stat_2"]["value"] == "Erwartet 10,4 · geg. 4,2/5,0"
    assert s["stat_3"]["value"] == "Over 8,5 · 63 %"
    assert all(v["event_id"] == "1612299" for v in s.values())

@pytest.mark.parametrize("drop", ["home_avg_corners", "expected_corners", "probability"])
def test_missing_value_blocks_card(drop):
    with pytest.raises(ValueError):
        corner_stats({k: v for k, v in ROW.items() if k != drop}, NOW)

def test_too_little_history_blocks_card():
    with pytest.raises(ValueError):
        corner_stats(dict(ROW, corner_history_away_games=3), NOW)

def test_production_never_draws_dash():
    with pytest.raises(ValueError):
        q._stat({"stats": {}, "_production_stats_required": True}, "stat_1", NOW, "1")
    assert q._stat({"stats": {}}, "stat_1", NOW, "1") == "—"
