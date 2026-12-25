"""Offline tests. Match fixture synthetic; event values from paper Box 6."""
import copy
import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch
import netrattler_wyscout_archive as src

def match():
    return {"wyId": 2576335, "competitionId": 1, "seasonId": 1,
            "dateutc": "2018-01-01 12:00:00", "duration": "Regular", "status": "Played",
            "winner": 3161, "teamsData": {
                "3161": {"teamId": 3161, "side": "home", "scoreHT": 0, "score": 2},
                "9000": {"teamId": 9000, "side": "away", "scoreHT": 0, "score": 0}}}

def event():
    return {"eventId": 8, "eventName": "Pass", "eventSec": 2.4175,
            "id": 253668302, "matchId": 2576335, "matchPeriod": "1H",
            "playerId": 3344, "teamId": 3161, "subEventId": 85, "tags": [{"id": 1801}]}

class TestArchive(unittest.TestCase):
    def test_documented_event_and_provenance(self):
        out = src.audit([match()], [event()])
        self.assertEqual(out["matches"][0]["home_ht"], 0)
        self.assertEqual(out["matches"][0]["away_ft"], 0)
        row = out["observed_player_event_counts"][0]
        self.assertEqual((row["native_player_id"], row["native_event_type_id"], row["observed_count"]), (3344, 8, 1))
        self.assertTrue(row["archive_only"])
        self.assertFalse(row["eligible_live"])
        self.assertFalse(row["eligible_l15"])
        self.assertFalse(out["input_completeness_verified"])
        self.assertNotIn("shots", row)
        self.assertNotIn("minutes", row)

    def test_no_guessed_zero(self):
        self.assertEqual(src.audit([match()], [])["observed_player_event_counts"], [])
        row = event(); row["playerId"] = 0
        self.assertEqual(src.audit([match()], [row])["observed_player_event_counts"], [])

    def test_invalid_match(self):
        for field, value in (("status", "Postponed"), ("duration", "ExtraTime"),
                             ("dateutc", "2026-12-25 12:00:00"), ("winner", 0),
                             ("wyId", True), ("teamsData", {})):
            with self.subTest(field=field):
                row = match(); row[field] = value
                with self.assertRaises(ValueError): src.audit([row], [])
        for score in (None, -1, True, 3):
            row = match(); row["teamsData"]["3161"]["scoreHT"] = score
            with self.assertRaises(ValueError): src.audit([row], [])

    def test_invalid_event(self):
        for field, value in (("matchId", 4), ("teamId", 5), ("playerId", -1),
                             ("eventSec", float("nan")), ("matchPeriod", "E1"),
                             ("id", True), ("eventId", 0)):
            with self.subTest(field=field):
                row = event(); row[field] = value
                with self.assertRaises(ValueError): src.audit([match()], [row])

    def test_duplicates_and_identity_conflict(self):
        with self.assertRaises(ValueError): src.audit([match(), match()], [])
        with self.assertRaises(ValueError): src.audit([match()], [event(), event()])
        row = event(); row["teamId"] = 9000; row["id"] += 1
        with self.assertRaises(ValueError): src.audit([match()], [event(), row])
        row["teamId"] = 3161
        self.assertEqual(src.audit([match()], [event(), row])["observed_player_event_counts"][0]["observed_count"], 2)

    def test_cli_reads_local_files_and_hashes(self):
        values = [json.dumps([match()]).encode(), json.dumps([event()]).encode()]
        with patch.object(src.Path, "read_bytes", side_effect=values), redirect_stdout(io.StringIO()) as stream:
            src.main(["--matches", "matches.json", "--events", "events.json"])
        out = json.loads(stream.getvalue())
        self.assertEqual(out["input_sha256"]["matches"], src.hashlib.sha256(values[0]).hexdigest())
        self.assertEqual(out["input_sha256"]["events"], src.hashlib.sha256(values[1]).hexdigest())

if __name__ == "__main__":
    unittest.main()
