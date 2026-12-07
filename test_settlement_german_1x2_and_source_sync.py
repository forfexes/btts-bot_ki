import netrattler_settlement_v16_final as s
import netrattler_stale_pending_void as stale

RESULT = {"home_score": 1, "away_score": 0}


def _tip(selection):
    return {"market": "1x2", "market_name": "Sieger (1X2)", "tip": selection, "match": "Red Star vs Metz"}


def test_german_home_and_away_selection_settle():
    assert s.settle_score_market(_tip("Heimsieg"), RESULT)[0] == "win"
    assert s.settle_score_market(_tip("Auswärtssieg"), RESULT)[0] == "loss"


def test_source_tips_behind_only_final_with_pending_source():
    rows = [{"tip_id": "a", "status": "win", "tip_payload": {"status": "pending"}},
            {"tip_id": "b", "status": "win", "tip_payload": {"status": "win"}},
            {"tip_id": "c", "status": "pending", "tip_payload": {"status": "pending"}},
            {"tip_id": "d", "status": "void", "tip_payload": {"status": "pending"}}]
    assert [r["tip_id"] for r in s.source_tips_behind(rows)] == ["a"]


def test_stale_audit_pages_beyond_1000(monkeypatch):
    class R:
        ok, status_code = True, 200

        def __init__(self, n):
            self.n = n

        def json(self):
            return [{}] * self.n

    monkeypatch.setattr(stale.requests, "get",
                        lambda *a, **k: R(1000 if k["params"]["offset"] != "2000" else 7))
    assert len(stale.fetch_all({})) == 2007
