import netrattler_settlement_v16_final as st


def test_unchanged_pending_rows_are_not_rewritten():
    existing = [{"settlement_id": "a", "status": "pending", "odds": "2.10", "legs_payload": [{"x": 1}],
                 "profit": None, "settled_at": "2026-12-01T00:00:00+00:00"},
                {"settlement_id": "b", "status": "pending", "odds": 1.9, "profit": None}]
    settled = [{"settlement_id": "a", "status": "pending", "odds": 2.1, "legs_payload": [{"x": 1}],
                "profit": None, "settled_at": "2026-12-03T00:00:00+00:00"},
               {"settlement_id": "b", "status": "win", "odds": 1.9, "profit": 0.9},
               {"settlement_id": "c", "status": "pending", "odds": 3.0, "profit": None}]
    ids = [r["settlement_id"] for r in st.changed_settlements(settled, existing)]
    assert ids == ["b", "c"]


def test_changed_json_payload_or_new_column_is_written():
    existing = [{"settlement_id": "a", "status": "pending", "legs_payload": [{"status": "pending"}]}]
    settled = [{"settlement_id": "a", "status": "pending", "legs_payload": [{"status": "win"}]}]
    assert len(st.changed_settlements(settled, existing)) == 1
    settled = [{"settlement_id": "a", "status": "pending", "legs_payload": [{"status": "pending"}], "reason": "x"}]
    assert len(st.changed_settlements(settled, existing)) == 1


def test_override_writes_everything(monkeypatch):
    monkeypatch.setenv("SETTLEMENT_WRITE_UNCHANGED", "1")
    rows = [{"settlement_id": "a", "status": "pending"}]
    assert st.changed_settlements(rows, rows) == rows


def test_rewrite_keys_are_counted_for_churn_diagnostics():
    existing = [{"settlement_id": "a", "status": "pending", "raw": None, "reason": "x"}]
    settled = [{"settlement_id": "a", "status": "pending", "raw": {"strict_match": True}, "reason": "x"},
               {"settlement_id": "n", "status": "pending"}]
    assert len(st.changed_settlements(settled, existing)) == 2
    assert st.CHANGED_SETTLEMENT_KEYS["raw"] == 1
    assert st.CHANGED_SETTLEMENT_KEYS["<new>"] == 1
    assert "reason" not in st.CHANGED_SETTLEMENT_KEYS
    assert st.CHANGED_SETTLEMENT_SAMPLES["raw"]["old"] == "null"


def test_match_result_source_swap_with_same_scores_is_not_rewritten():
    base = {"home": "A", "away": "B", "home_score": 0, "away_score": 2, "home_score_ht": None, "away_score_ht": None}
    existing = [{"settlement_id": "a", "status": "pending",
                 "match_result": {**base, "raw": {"id": 1, "source": "fotmob"}, "match_score": 0.9}}]
    same = [{"settlement_id": "a", "status": "pending",
             "match_result": {**base, "raw": {"source": "espn"}, "match_score": 1.0}}]
    assert st.changed_settlements(same, existing) == []
    ht = [{"settlement_id": "a", "status": "pending",
           "match_result": {**base, "home_score_ht": 0, "away_score_ht": 1, "raw": {}}}]
    assert len(st.changed_settlements(ht, existing)) == 1


def test_paged_settlement_load_has_unique_tiebreaker():
    assert st._stable_page_order("netrattler_settlements", {"order": "settled_at.desc.nullslast"})["order"] \
        == "settled_at.desc.nullslast,settlement_id.asc"
    assert st._stable_page_order("tips", {"order": "date.desc"})["order"] == "date.desc,id.asc"
    assert st._stable_page_order("tips", {"order": "id.desc"})["order"] == "id.desc"
    assert "order" not in st._stable_page_order("match_results", {})
