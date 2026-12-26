"""Synthetic unit and CLI QA; no credentials or network."""
from copy import deepcopy
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import netrattler_v1_history_rehearsal as r


def envelope(get, parameter, n, rows):
    return {"get": get, "parameters": {parameter: str(n)}, "errors": [],
            "paging": {"current": 1, "total": 1}, "results": len(rows), "response": rows,
            "receipt": {"source": "apifootball", "http_status": 200,
                        "observed_at_utc": "2026-10-14T00:10:00Z"}}


def sample():
    ids = dict(fixture_id=1, league_id=2, season=2026, home_id=3, away_id=4)
    fixture = {**ids, "date": "2026-10-13", "status": "FT", "source": "apifootball"}
    existing = {"passes": None, "shots": None, "sot": None, "fouls_committed": 1,
                "fouls_won": 2, "tackles": 3, "yellow_cards": 0, "red_cards": 0}
    target = {**ids, "date": fixture["date"], "target_key": "synthetic-only",
              "source": "apif", "player_id": 5, "team_id": 3, "minutes": 90,
              "existing": existing, "measured": list(k for k in existing if existing[k] is not None)}
    stats = {"games": {"minutes": 90}, "passes": {"total": 0}, "shots": {"total": 3, "on": 1},
             "fouls": {"committed": 1, "drawn": 2}, "tackles": {"total": 3},
             "cards": {"yellow": 0, "red": 0}}
    native = {"fixture": {"id": 1, "date": "2026-10-13T18:00:00+00:00", "timezone": "UTC",
                          "status": {"short": "FT"}},
              "league": {"id": 2, "season": 2026},
              "teams": {"home": {"id": 3}, "away": {"id": 4}}}
    players = [{"team": {"id": 3}, "players": [{"player": {"id": 5}, "statistics": [stats]}]},
               {"team": {"id": 4}, "players": [{"player": {"id": 6}, "statistics": [{"games": {"minutes": 45}}]}]}]
    return {"project": "NETRATTLER_V1", "week": ["2026-10-13", "2026-10-19"],
            "fixtures": [fixture], "targets": [target],
            "receipts": {"1": {"fixture": envelope("fixtures", "id", 1, [native]),
                              "players": envelope("fixtures/players", "fixture", 1, players)}}}


def player(x):
    return x["receipts"]["1"]["players"]["response"][0]["players"][0]


def fixture(x):
    return x["receipts"]["1"]["fixture"]["response"][0]


class RehearsalTest(unittest.TestCase):
    def test_plan_and_zero(self):
        result = r.reconcile(sample())
        self.assertEqual(result["anticipated_total_requests"], 2)
        self.assertEqual(result["provider_requests_made"], 0)
        self.assertEqual(result["database_writes"], 0)
        self.assertEqual(result["evidence_tiers"], {"two_to_five": 3})
        self.assertEqual({x["field"]: x["new_value"] for x in result["proposed_cells"]},
                         {"passes": 0, "shots": 3, "sot": 1})
        self.assertTrue(all(x["expected_old"] is None for x in result["proposed_cells"]))

    def test_existing_six_and_null_only(self):
        x = sample()
        x["targets"][0]["existing"]["sot"] = 1
        x["targets"][0]["measured"].append("sot")
        plan = r.reconcile(x)
        self.assertEqual(plan["evidence_tiers"], {"six_plus": 2})
        self.assertNotIn("sot", [cell["field"] for cell in plan["proposed_cells"]])

    def test_null_absent_not_zero(self):
        x = sample()
        player(x)["statistics"][0]["passes"]["total"] = None
        del player(x)["statistics"][0]["shots"]["on"]
        self.assertEqual([cell["field"] for cell in r.reconcile(x)["proposed_cells"]], ["shots"])

    def test_manifest_scope_and_duplicates(self):
        for mutation in (lambda x: x.update(project="V2"),
                         lambda x: x["fixtures"][0].update(date="2026-10-20"),
                         lambda x: x["fixtures"][0].update(fixture_id="2026-10-13:pseudo"),
                         lambda x: x["targets"].append(deepcopy(x["targets"][0])),
                         lambda x: x["targets"][0].update(measured=["fouls_committed"]),
                         lambda x: x["targets"][0].update(team_id=77),
                         lambda x: x["targets"][0].update(minutes=0)):
            with self.subTest(mutation=mutation):
                x = sample()
                mutation(x)
                with self.assertRaises(r.Rejected):
                    r.reconcile(x)

    def test_receipt_and_stats_conflict_block(self):
        for mutation in (
            lambda x: fixture(x)["league"].update(season=2025),
            lambda x: fixture(x)["fixture"]["status"].update(short="NS"),
            lambda x: fixture(x)["teams"]["home"].update(id=4),
            lambda x: fixture(x)["fixture"].update(date="2026-10-14T01:00:00Z"),
            lambda x: x["receipts"]["1"]["players"].update(errors={"requests": "limit"}),
            lambda x: x["receipts"]["1"]["players"].update(parameters={"fixture": "2"}),
            lambda x: x["receipts"]["1"]["players"].update(parameters={"fixture": True}),
            lambda x: x["receipts"]["1"]["players"].update(paging={"current": 1, "total": 2}),
            lambda x: x["receipts"]["1"]["players"].update(results=99),
            lambda x: x["receipts"]["1"]["players"]["response"][1]["players"].append(deepcopy(player(x))),
            lambda x: player(x)["statistics"][0]["games"].update(minutes=89),
            lambda x: player(x)["statistics"][0]["fouls"].update(committed=99),
            lambda x: player(x)["statistics"][0]["passes"].update(total=False),
            lambda x: player(x)["statistics"][0]["shots"].update(on=4),
            lambda x: player(x)["statistics"][0].update(fouls={}, tackles={}, cards={}),
        ):
            with self.subTest(mutation=mutation):
                x = sample()
                mutation(x)
                result = r.reconcile(x)
                self.assertEqual(result["proposed_cells"], [])
                self.assertTrue(result["rejections"])

    def test_receipt_metadata_is_required_for_both_envelopes(self):
        for route in ("fixture", "players"):
            for mutation in (lambda e: e.pop("receipt"),
                             lambda e: e["receipt"].update(http_status=403),
                             lambda e: e["receipt"].update(http_status="200"),
                             lambda e: e["receipt"].update(source="unknown"),
                             lambda e: e["receipt"].update(observed_at_utc="invalid"),
                             lambda e: e["receipt"].update(observed_at_utc="2026-10-13T18:00:00Z"),
                             lambda e: e["receipt"].update(observed_at_utc="2026-10-14T00:10:00"),
                             lambda e: e["receipt"].update(observed_at_utc="2026-10-14T01:10:00+01:00")):
                with self.subTest(route=route, mutation=mutation):
                    x = sample()
                    mutation(x["receipts"]["1"][route])
                    result = r.reconcile(x)
                    self.assertEqual(result["proposed_cells"], [])
                    self.assertTrue(result["rejections"])

    def test_effective_shots_consistency_blocks_all_cells(self):
        x = sample()
        x["targets"][0]["existing"]["sot"] = 4
        player(x)["statistics"][0]["shots"]["on"] = None
        self.assertEqual(r.reconcile(x)["proposed_cells"], [])
        x = sample()
        x["targets"][0]["existing"]["shots"] = 0
        player(x)["statistics"][0]["shots"]["total"] = None
        self.assertEqual(r.reconcile(x)["proposed_cells"], [])

    def test_duplicate_json_rejected_by_cli(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "duplicate.json"
            raw = json.dumps(sample()).replace('"project":', '"project":"V2","project":', 1)
            path.write_text(raw)
            proc = subprocess.run([sys.executable, "-S", str(Path(r.__file__)), str(path)],
                                  capture_output=True, text=True)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("duplicate_json_key", proc.stderr)
            self.assertEqual(proc.stdout, "")

    def test_missing_envelopes_returns_only_budget(self):
        x = sample()
        x["receipts"] = {}
        result = r.reconcile(x)
        self.assertEqual(result["anticipated_total_requests"], 2)
        self.assertEqual(result["proposed_cells"], [])
        self.assertEqual(result["rejections"], {"receipt_missing": 1})

    def test_scope_caps_reject_before_planning(self):
        x = sample()
        x["fixtures"] = x["fixtures"] * (r.MAX_FIXTURES + 1)
        with self.assertRaises(r.Rejected):
            r.reconcile(x)

    def test_cli_stdout_only(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "synthetic.json"
            original = json.dumps(sample())
            path.write_text(original)
            cli = Path(r.__file__)
            proc = subprocess.run([sys.executable, "-S", str(cli), str(path)], check=True,
                                  capture_output=True, text=True)
            self.assertEqual(json.loads(proc.stdout)["anticipated_total_requests"], 2)
            self.assertEqual(path.read_text(), original)
            self.assertEqual(list(Path(tmp).iterdir()), [path])


if __name__ == "__main__":
    unittest.main()
