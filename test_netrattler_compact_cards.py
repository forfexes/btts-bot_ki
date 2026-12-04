from datetime import datetime,timezone
from netrattler_compact_cards import _observed_stats

def test_live_score_is_never_duplicated_from_stats_feed():
    now=datetime(2026,12,4,19,tzinfo=timezone.utc)
    d=dict(current_score="0:0",fixture_id="one",stats={
        "stat_1":dict(value="3:1",event_id="one",source="delayed",observed_at=now),
        "stat_2":dict(value="5 · 6",event_id="one",source="scout",observed_at=now),
        "stat_3":dict(value="44% · 56%",event_id="different",source="scout",observed_at=now)})
    assert _observed_stats(d,now,"live_halftime")==[("SCHUESSE / XG","5 · 6")]
