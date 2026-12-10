"""The single RapidAPI request must target a real match day with a missing result."""
from datetime import date

import netrattler_pending_result_backfill as b

TODAY = date(2026, 12, 10)
TIPS = [{"match": "Hereford vs Buxton", "date": "2026-12-08"},
        {"match": "Vissel Kobe vs Shimizu S-Pulse", "date": "2026-12-09"},
        {"match": "Old FC vs Older FC", "date": "2026-11-01"},
        {"match": "Freiburg vs Panathinaikos", "date": "2026-12-10"}]


def test_adjacent_days_and_old_or_future_days_are_never_chosen():
    own = b.own_day_pairs(TIPS)
    assert b.rapid_candidate_days(own, [], TODAY) == ["2026-12-08", "2026-12-09"]


def test_resolved_fixture_is_not_requested_again():
    own = b.own_day_pairs(TIPS)
    found = [{"home_team": "Hereford", "away_team": "Buxton", "home_score": 1, "away_score": 0, "event_id": "1"}]
    assert b.rapid_candidate_days(own, found, TODAY) == ["2026-12-09"]


def test_builder_legs_use_their_own_day():
    own = b.own_day_pairs([{"match_date": "2026-12-09", "legs": [{"match": "A Town vs B City"}]}])
    assert own == {"2026-12-09": {("A Town", "B City")}}
