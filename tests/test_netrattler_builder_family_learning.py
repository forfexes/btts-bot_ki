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

    def test_pattern_denominators_and_sizes_five_six(self):
        def expanded(n, fixture="900", cross=None):
            obj = row(fixture=fixture)
            while len(obj["legs_payload"]) < n:
                leg = copy.deepcopy(obj["legs_payload"][0])
                leg["leg"]["player_id"] = str(30 + len(obj["legs_payload"]))
                obj["legs_payload"].append(leg)
            obj["leg_count"] = n
            if cross:
                last = obj["legs_payload"][-1]
                last["result_fixture_id"] = last["leg"]["fixture_id"] = cross
            return obj

        same_fixture = expanded(5)
        same_fixture["legs_payload"][0]["leg"]["player_id"] = "11"
        report = self.run_learning(
            expanded(5), same_fixture, expanded(5, "901"),
            expanded(6, cross="902"), expanded(6, cross="903"),
        )
        sizes = report["by_leg_count"]
        self.assertEqual(sizes["5"], {"variants": 3, "families": 3, "fixture_sets": 2,
                                     "distinct_fixtures": 2, "fixture_sets_overlap": False})
        self.assertEqual(sizes["6"], {"variants": 2, "families": 2, "fixture_sets": 2,
                                     "distinct_fixtures": 3, "fixture_sets_overlap": True})
        five = next(p for p in report["patterns"].values() if p["n"] == 3)
        six = next(p for p in report["patterns"].values() if p["n"] == 2)
        self.assertEqual((five["fixture_sets"], six["fixture_sets"]), (2, 2))
        self.assertTrue(six["fixture_sets_overlap"])
        self.assertEqual(self.run_learning()["by_leg_count"]["6"]["variants"], 0)


if __name__ == "__main__":
    unittest.main()
