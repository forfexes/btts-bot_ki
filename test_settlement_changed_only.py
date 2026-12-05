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
    assert st._stable_page_order("tips", {"order": "date.desc"})["order"] == "date.desc,id.asc"
    assert st._stable_page_order("tips", {"order": "id.desc"})["order"] == "id.desc"
    assert "order" not in st._stable_page_order("match_results", {})


class _Resp:
    def __init__(self, rows, code=200):
        import json as _j
        self.status_code = code
        self._rows = rows
        self.text = _j.dumps(rows)

    def json(self):
        return self._rows


def test_settlement_history_uses_keyset_paging_and_keeps_newest_first(monkeypatch):
    data = [{"settlement_id": f"s{i:05d}", "settled_at": (None if i % 3 == 0 else f"2026-11-{1 + i % 28:02d}T00:00:00")}
            for i in range(1, 1201)]
    calls = []

    def fake_get(url, headers=None, params=None, timeout=None):
        calls.append(dict(params))
        last = (params.get("settlement_id") or "gt.").split("gt.", 1)[1]
        rows = [r for r in data if r["settlement_id"] > last][: int(params["limit"])]
        return _Resp(rows)

    monkeypatch.setattr(st, "SUPABASE_URL", "https://x.test")
    monkeypatch.setattr(st, "SUPABASE_KEY", "k")
    monkeypatch.setattr(st.requests, "get", fake_get)
    rows = st.existing_settlements()
    assert len(rows) == 1200 and len({r["settlement_id"] for r in rows}) == 1200
    assert all("offset" not in c and c["order"] == "settlement_id.asc" for c in calls)
    dated = [r["settled_at"] for r in rows if r["settled_at"]]
    assert dated == sorted(dated, reverse=True)
    assert rows[-1]["settled_at"] is None


def test_settlement_history_page_failure_aborts(monkeypatch):
    monkeypatch.setattr(st, "SUPABASE_URL", "https://x.test")
    monkeypatch.setattr(st, "SUPABASE_KEY", "k")
    monkeypatch.setattr(st.time, "sleep", lambda s: None)
    monkeypatch.setattr(st.requests, "get", lambda *a, **k: _Resp([], 500))
    import pytest
    with pytest.raises(SystemExit):
        st.existing_settlements()


def test_match_result_text_column_json_matches_dict():
    import json
    mr = {"home": "Toulouse", "away": "PSG", "home_score": 0, "away_score": 2, "raw": {"id": 1}}
    existing = [{"settlement_id": "a", "status": "pending", "match_result": json.dumps(mr)}]
    settled = [{"settlement_id": "a", "status": "pending", "match_result": {**mr, "raw": {"id": 2}, "match_score": 1.0}}]
    assert st.changed_settlements(settled, existing) == []
    settled[0]["match_result"]["away_score"] = 3
    assert len(st.changed_settlements(settled, existing)) == 1
