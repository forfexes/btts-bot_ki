"""Offline contract: serialize all game-log writer workflows without dropping pending runs."""
import unittest
from pathlib import Path
import yaml

ROOT = Path(__file__).parent / ".github" / "workflows"
EXPECTED = {
    "netrattler_game_log_sync.yml": (["55 4,10,16,22 * * *"], [("netrattler_game_log_sync.py", None)]),
    "netrattler_espn_player_import.yml": (["40 3,9,15,21 * * *"], [("netrattler_espn_player_import.py", None), ("netrattler_game_log_sync.py", "always()")]),
    "netrattler_fplci_import.yml": (["25 8 * * *", "25 18 * * *"], [("netrattler_fplci_import.py", None), ("netrattler_game_log_sync.py", "success()")]),
}

class TestGameLogWorkflowQueue(unittest.TestCase):
    def test_all_three_share_non_canceling_queue(self):
        actual = set()
        for path in ROOT.glob("*.yml"):
            if "run: python netrattler_game_log_sync.py" in path.read_text(encoding="utf-8"):
                actual.add(path.name)
        self.assertEqual(actual, set(EXPECTED))
        for name, (crons, commands) in EXPECTED.items():
            with self.subTest(name=name):
                data = yaml.safe_load((ROOT / name).read_text(encoding="utf-8"))
                self.assertEqual(data["concurrency"], {"group": "netrattler-game-log-sync", "queue": "max", "cancel-in-progress": False})
                triggers = data.get("on", data.get(True))
                self.assertEqual([x["cron"] for x in triggers["schedule"]], crons)
                self.assertIn("workflow_dispatch", triggers)
                actual_cmds = [(s["run"].removeprefix("python "), s.get("if"))
                               for job in data["jobs"].values() for s in job["steps"]
                               if s.get("run", "").startswith("python netrattler_")]
                self.assertEqual(actual_cmds, commands)

if __name__ == "__main__":
    unittest.main()
