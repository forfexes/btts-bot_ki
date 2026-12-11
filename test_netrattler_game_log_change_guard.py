import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import netrattler_game_log_sync as sync


def row_key(row):
    return row['player_key'], row['event_id']


LOG_FIELDS = (*sync.to_log_row(dict(match_id=1, player_name='Fixture Test', match_date='2025-01-01', source='espn')),)


class Reply:
    def __init__(self, rows=None, bounds="*/0", status=200):
        self.rows = [] if rows is None else rows
        self.headers = {"Content-Range": bounds}
        self.status_code = status
        self.ok = 200 <= status < 300

    def json(self):
        return self.rows


class MainRegression(unittest.TestCase):
    def setUp(self):
        self.day = datetime.now(timezone.utc).date().isoformat()
        self.raw = dict(match_id=901, player_id=77, player_name="Nora Player", source="espn",
                        match_date=self.day, team="Home", league="L", shots=2, shots_on=1)
        self.old = dict(sync.to_log_row(self.raw), tackles=4, minutes=90)
        self.actual = {row_key(self.old): dict(self.old, updated_at="unchanged")}

    def run_sync(self, raw=None, forced_inventory=None, forced_recent=None):
        def get(url, *, headers, timeout, params):
            if url.endswith("/fplci_player_match"):
                return Reply([raw or self.raw] if params["offset"] == "0" else [])
            self.assertTrue(url.endswith("/player_game_log"))
            self.assertIn(params["order"], ("player_key.asc,event_id.asc", "event_id.asc"))
            if params["offset"] != "0" and params["order"] == "event_id.asc":
                return Reply([])
            is_recent = "match_date" in params
            forced = forced_recent if is_recent else forced_inventory
            if forced:
                return forced
            fields = params["select"].split(",")
            rows = [{f: row[f] for f in fields} for row in self.actual.values()
                    if not is_recent or row["match_date"] >= params["match_date"][4:]]
            return Reply(rows, f"0-{len(rows)-1}/{len(rows)}" if rows else "*/0")

        def post(url, *, json, headers, timeout, params=None):
            self.assertTrue(url.endswith("?on_conflict=player_key,event_id"))
            mask = set(params["columns"].split(",")) if params else set(json[0])
            for body in json:
                self.assertEqual(mask, set(body))
                target = self.actual.setdefault(row_key(body), dict.fromkeys(LOG_FIELDS))
                target.update(body)
            return Reply()

        with patch.multiple(sync, SB="https://example.invalid", SK="test"), \
             patch.object(sync.requests, "get", side_effect=get), \
             patch.object(sync.requests, "post", side_effect=post) as send, \
             patch.object(sync.requests, "delete") as delete:
            status = sync.main()
            delete.assert_not_called()
            return status, send.call_args_list

    def test_noop_keeps_timestamp_and_verified_values(self):
        self.assertEqual(self.run_sync(), (0, []))
        self.assertEqual(self.actual[row_key(self.old)]["updated_at"], "unchanged")

    def test_corrected_stat_leaves_other_columns_untouched_then_is_idempotent(self):
        raw = dict(self.raw, shots_on=0)
        status, writes = self.run_sync(raw)
        self.assertEqual(status, 0)
        payload = writes[0].kwargs["json"][0]
        self.assertEqual(payload["sot"], 0)
        self.assertNotIn("tackles", payload)
        self.assertNotIn("minutes", payload)
        self.assertNotIn("shots", payload)
        self.assertEqual(self.actual[row_key(self.old)]["tackles"], 4)
        self.assertEqual(self.actual[row_key(self.old)]["minutes"], 90)
        self.assertEqual(self.run_sync(raw), (0, []))

    def test_fresh_key_is_written(self):
        self.actual.clear()
        status, writes = self.run_sync()
        self.assertEqual(status, 0)
        self.assertEqual(len(writes), 1)
        self.assertEqual(self.actual[row_key(self.old)]["sot"], 1)

    def test_source_with_explicit_zero_still_fills_unknown_stat(self):
        self.actual[row_key(self.old)]["tackles"] = None
        status, writes = self.run_sync(dict(self.raw, tackles=0))
        self.assertEqual(status, 0)
        self.assertEqual(writes[0].kwargs["json"][0]["tackles"], 0)

    def test_other_team_is_no_correction(self):
        self.assertEqual(self.run_sync(dict(self.raw, team="Other", shots_on=0)), (0, []))

    def test_source_provenance_is_not_relabelled_with_an_incomplete_update(self):
        k = row_key(self.old)
        self.actual[k]["source"] = "apif+history"
        status, writes = self.run_sync(dict(self.raw, shots_on=0))
        self.assertEqual(status, 0)
        self.assertNotIn("source", writes[0].kwargs["json"][0])
        self.assertEqual(self.actual[k]["source"], "apif+history")

    def test_missing_count_fails_closed(self):
        self.assertEqual(self.run_sync(forced_inventory=Reply([], "*/*")), (1, []))

    def test_missing_recent_row_fails_closed_even_when_claimed_empty(self):
        self.assertEqual(self.run_sync(forced_recent=Reply([], "*/0")), (1, []))

    def test_partial_payload_fails_closed(self):
        self.assertEqual(self.run_sync(forced_recent=Reply([{"player_key": "nora player"}], "0-0/1")), (1, []))

    def test_duplicate_or_partial_page_fails_closed(self):
        row = {f: self.old[f] for f in ("player_key", "event_id", "match_date")}
        self.assertEqual(self.run_sync(forced_inventory=Reply([row], "0-0/2")), (1, []))

    def test_quota_pauses_without_writes(self):
        self.assertEqual(self.run_sync(forced_recent=Reply(status=402)), (75, []))


if __name__ == "__main__":
    unittest.main()
