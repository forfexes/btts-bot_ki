"""Ecken aus API-Football/FotMob liegen auf der obersten Ebene der Ergebniszeile (nicht in raw)
und muessen trotzdem benutzt werden; Quoten-Guard-VOIDs muessen auch in tips ankommen."""
import netrattler_settlement_v16_final as s

DB_ROW = {"source": "espn", "_result_table": "match_results", "match_date": "2026-09-19",
          "home_team": "Vasco da Gama", "away_team": "Coritiba", "home_score": 2, "away_score": 1, "raw": {}}
API_ROW = {"source": "apifootball_settlement", "_result_table": "apifootball_settlement",
           "match_date": "2026-09-19", "home_team": "Vasco da Gama", "away_team": "Coritiba",
           "home_score": 2, "away_score": 1, "home_corners": 6, "away_corners": 4}
TIP = {"_table": "tips", "id": 1, "tip_id": "corners_x", "date": "2026-09-19", "market": "corners",
       "match": "Vasco da Gama vs Coritiba", "tip": "Over 7.5 Ecken", "odds": "1.80",
       "league": "Brazil - Serie A", "status": "pending"}


def test_top_level_corners_count_as_corner_evidence():
    assert s._has_corners(API_ROW) and not s._has_corners(DB_ROW)
    assert s._has_corners({"raw": {"home_corners": 3, "away_corners": 2}})


def test_corner_tip_uses_api_row_when_db_row_has_no_corners():
    res = s.find_result(TIP, [dict(DB_ROW), dict(API_ROW)])
    assert s._has_corners(res)
    settled = s.settle_tip(dict(TIP), [dict(DB_ROW), dict(API_ROW)], [])
    assert settled["status"] == "win", settled.get("reason")


def test_merge_corners_from_top_level_sister_row():
    keep = dict(DB_ROW)
    s._merge_corners(keep, dict(API_ROW))
    assert s._has_corners(keep)


def test_odds_guard_void_is_synced_to_tips_but_never_edits_telegram(monkeypatch):
    tip = dict(TIP, odds="239.0")
    settled = s.settle_tip(tip, [dict(API_ROW)], [])
    assert settled["status"] == "void" and settled["reason"].startswith("unplausible odds")
    assert s._writes_to_source(settled) and not s._original_update_allowed(settled)
    calls = []
    monkeypatch.setattr(s, "sb_patch", lambda table, col, val, payload: calls.append((table, payload)) or True)
    monkeypatch.setattr(s, "UPDATE_SOURCE_TIPS", True)
    s.update_source_tip(settled)
    assert calls[0][0] == "tips" and calls[0][1]["status"] == "void"
    assert not s._writes_to_source({"status": "void", "reason": "void: kein Ergebnis nach 6 Tagen"})
