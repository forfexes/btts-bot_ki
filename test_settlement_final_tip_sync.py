"""Tips closed in `tips` but pending in netrattler_settlements are re-synced from evidence."""
import netrattler_settlement_v16_final as s

RES = {"id": 21032, "source": "espn", "match_date": "2026-09-16", "home_team": "Altrincham",
       "away_team": "Hartlepool United", "home_score": 2, "away_score": 1, "ht_home": None,
       "ht_away": None, "league": "regular-season", "status": "finished", "event_id": "401889303"}


def _tip(status, match="Altrincham vs Hartlepool United"):
    return {"id": 35439, "tip_id": "btts_2026-09-16_61315", "date": "2026-09-16", "market": "btts",
            "match": match, "league": "England - National League", "tip": "YES", "odds": "1.85",
            "units": 3, "status": status, "result": status, "telegram_msg_id": 7753}


def test_evidence_matching_source_status_is_synced():
    rows, stats = s.sync_final_source_tips([_tip("win")], [RES], [])
    assert stats["synced"] == 1 and rows[0]["status"] == "win"


def test_contradicting_evidence_is_not_synced():
    rows, stats = s.sync_final_source_tips([_tip("loss")], [RES], [])
    assert rows == [] and stats["conflict"] == 1


def test_missing_evidence_keeps_row():
    rows, stats = s.sync_final_source_tips([_tip("win", "Foo vs Bar")], [RES], [])
    assert rows == [] and stats["no_evidence"] == 1


def test_only_pending_tips_rows_are_candidates():
    existing = [{"tip_id": "a", "settlement_id": "legacy-a", "status": "pending", "source_table": "tips"},
                {"tip_id": "b", "settlement_id": "sb", "status": "win", "source_table": "tips"},
                {"tip_id": "c", "settlement_id": "sc", "status": "pending", "source_table": "netrattler_builder_picks"}]
    assert s.stale_pending_final_tip_ids(existing) == {"a": ["legacy-a"]}


def test_sync_updates_the_existing_legacy_row_in_place():
    synced, _ = s.sync_final_source_tips([_tip("win")], [RES], [])
    assert synced[0]["settlement_id"] == s.stable_settlement_id(_tip("win"))
    rows = s.rows_for_pending_ids(synced, {"btts_2026-09-16_61315": ["legacy-id"]})
    assert [r["settlement_id"] for r in rows] == ["legacy-id"] and rows[0]["status"] == "win"
    assert s.rows_for_pending_ids(synced, {}) == []


def test_roman_division_in_league_is_not_a_reserve_fixture():
    tip = {"tip_id": "over25_2026-11-07_44758", "date": "2026-11-07", "match": "Veszprem vs Komaromi VSE",
           "league": "Hungary - NB 3", "market": "over25", "tip": "YES", "odds": "1.82", "status": "pending"}
    res = {"source": "web_verified", "match_date": "2026-11-07", "home_team": "Veszprem",
           "away_team": "Komaromi VSE", "home_score": 1, "away_score": 1, "ht_home": 1, "ht_away": 1,
           "league": "Hungary NB III", "status": "finished"}
    assert s.settle_tip(tip, [res], [])["status"] == "loss"


def test_reserve_team_name_still_flags():
    assert "reserve" in s._category_flags("Germany - 3. Liga", "Bayern II", "Ulm")
    assert "reserve" not in s._category_flags("Romania Liga II", "Arges", "Unirea")
