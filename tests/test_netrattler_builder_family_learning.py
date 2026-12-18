"""Regression tests for the real v36 builder learning entry point."""
import copy
import unittest
from unittest.mock import patch

import netrattler_builder_learning_v36 as learning


def row(a=1, b=1, fixture="900", player="10"):
    return {
        "market_group": "builder", "status": "win", "raw": {"strict_match": True},
        "leg_count": 2, "legs_payload": [
            {"status": "win", "result_source": "api_football", "result_fixture_id": fixture,
             "leg": {"fixture_id": fixture, "player_id": player,
                     "category": "shots", "line": a, "market": f"{a}+ shots"}},
            {"status": "win", "result_source": "api_football", "result_fixture_id": fixture,
             "leg": {"fixture_id": fixture, "player_id": "20",
                     "category": "sot", "line": b, "market": f"{b}+ SOT"}},
        ],
    }


class FakeDB:
    enabled = True

    def __init__(self, rows):
        self.rows = rows
        self.writes = []

    def get(self, table, **kwargs):
        if table == "netrattler_learning_events":
            return []
        assert table == "netrattler_settlements"
        assert kwargs["filters"]["market_group"] == "eq.builder"
        return self.rows

    def upsert(self, *args):
        self.writes.append(args)


class FamilyLearningTests(unittest.TestCase):
    def run_learning(self, *rows):
        db = FakeDB(rows)
        with patch.object(learning, "_write") as write:
            payload = learning.learn(db)
        write.assert_called_once_with(payload)
        self.assertEqual(db.writes, [])
        self.assertEqual(payload["pairs"], {})
        return payload["builder_family_shadow"]

    def test_matrix_and_reordered_duplicate(self):
        rows = [row(a, b) for a, b in ((1, 1), (2, 1), (1, 2), (2, 2))]
        duplicate = copy.deepcopy(rows[0])
        duplicate["legs_payload"].reverse()
        report = self.run_learning(*rows, duplicate)
        self.assertEqual((report["families"], report["variants"]), (1, 4))
        self.assertEqual(len(report["patterns"]), 4)

    def test_identity_dimensions_are_not_collapsed(self):
        report = self.run_learning(row(), row(fixture="901"), row(player="11"))
        self.assertEqual((report["families"], report["fixture_sets"], report["variants"]), (3, 2, 3))

    def test_conflicting_duplicate_leg_signatures_are_not_credited(self):
        conflict = row()
        conflict["legs_payload"][0]["status"] = "loss"
        conflict["status"] = "loss"
        report = self.run_learning(row(), conflict)
        self.assertEqual((report["variants"], report["conflicts"]), (0, 1))

    def test_pending_dnp_missing_and_mismatched_receipts(self):
        invalid = []
        for key, value in (("status", "pending"), ("status", "void"),
                           ("result_fixture_id", "999"), ("result_source", "")):
            obj = row()
            obj["legs_payload"][0][key] = value
            invalid.append(obj)
        obj = row()
        obj["raw"] = {}
        invalid.append(obj)
        obj = row()
        obj["legs_payload"][0]["leg"]["market"] = "under 1.5 shots"
        invalid.append(obj)
        obj = row()
        obj["legs_payload"][0]["leg"]["player_id"] = ""
        invalid.append(obj)
        report = self.run_learning(*invalid)
        self.assertEqual((report["variants"], report["rejected"]), (0, 7))


if __name__ == "__main__":
    unittest.main()
