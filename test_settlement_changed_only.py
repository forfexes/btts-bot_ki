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
