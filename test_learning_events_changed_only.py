"""Learning cycle must not rewrite unchanged event rows (table bloat on the 500 MB project)."""
import netrattler_learning_engine as le


class DB:
    def __init__(self):
        self.rows = {}

    def get(self, table, **kwargs):
        assert table == "netrattler_learning_events"
        return [{"event_id": k, "content_hash": v["payload"].get("_content_hash")} for k, v in self.rows.items()]

    def write(self, events):
        for event in events:
            self.rows[event["event_id"]] = event


def _events(status="win", **extra):
    tip = {"tip_id": "t1", "status": status, "odds": 1.8, "date": "2026-12-01", "market": "btts", **extra}
    return le.build_learning_events([tip], [])


def test_unchanged_event_is_not_rewritten():
    db = DB()
    first = le.changed_learning_events(db, _events())
    assert len(first) == 1
    db.write(first)
    # new run: created_at / fallback settled_at differ, content does not
    again = _events()
    again[0]["created_at"] = "2030-01-01T00:00:00+00:00"
    again[0]["settled_at"] = "2030-01-01T00:00:00+00:00"
    assert le.changed_learning_events(db, again) == []


def test_changed_result_or_payload_is_written():
    db = DB()
    db.write(le.changed_learning_events(db, _events()))
    assert len(le.changed_learning_events(db, _events(status="loss"))) == 1
    assert len(le.changed_learning_events(db, _events(legs_payload=[{"status": "win"}]))) == 1


def test_rows_without_stored_hash_are_written_once():
    db = DB()
    event = _events()[0]
    db.rows[event["event_id"]] = event  # legacy row, no hash
    assert len(le.changed_learning_events(db, [event])) == 1
    assert "_content_hash" not in event["payload"]  # input stays untouched
