import unittest
import netrattler_x1_snapshot_collector as c

class T(unittest.TestCase):
    def test_league_filter(self):
        self.assertTrue(c.wanted_league("England. Premier League"))
        self.assertTrue(c.wanted_league("UEFA Champions League"))
        self.assertFalse(c.wanted_league("England. Premier League. Women"))
        self.assertFalse(c.wanted_league("Thailand. League 3"))

    def test_pick_skips_done_and_out_of_window(self):
        now = 1_000_000.0
        items = [
            {"I": 1, "O1": "Arsenal", "O2": "Chelsea", "L": "England. Premier League", "S": now + 3600},
            {"I": 2, "O1": "Leeds", "O2": "Hull", "L": "England. Championship", "S": now + 3600},
            {"I": 3, "O1": "Bayern", "O2": "Mainz", "L": "Germany. Bundesliga", "S": now + 5 * 86400},
            {"I": 4, "O1": "A", "O2": "B", "L": "Thailand. League 3", "S": now + 3600},
        ]
        got = c.pick_games(items, {"Leeds vs Hull"}, now, 36, 10)
        self.assertEqual(got, [(1, "Arsenal vs Chelsea")])

    def test_game_detail_requests_subgames(self):
        import inspect, netrattler_prop_sources as ps
        self.assertIn('"isSubGames": "true"', inspect.getsource(c.run))
        self.assertIn('"isSubGames": "true"', inspect.getsource(ps.fetch_1xbet_player_props))

    def test_tip_run_snapshot_dedups_repeated_subgames(self):
        import netrattler_prop_sources as ps
        sub = {"Value": {"E": [{"G": 7, "T": 1, "P": 0.5, "C": 1.9, "PL": {"N": "Bukayo Saka", "T": 1}}] * 5}}
        val = {"SG": [{"TG": "Players' stats", "CI": 1}, {"TG": "Players' stats", "CI": 2}]}
        old_get, old_rows, old_seen = ps._get_json, list(ps.X1_SNAPSHOT), set(ps._X1_SNAPSHOT_SEEN)
        try:
            ps._get_json = lambda *a, **k: sub
            ps.X1_SNAPSHOT.clear(); ps._X1_SNAPSHOT_SEEN.clear()
            ps._snapshot_x1_player_markets("https://h", val, "Arsenal vs Chelsea")
            self.assertEqual(len(ps.X1_SNAPSHOT), 1)
            self.assertLessEqual(ps._X1_SNAPSHOT_MAX_ROWS, 5000)
        finally:
            ps._get_json = old_get
            ps.X1_SNAPSHOT[:] = old_rows
            ps._X1_SNAPSHOT_SEEN.clear(); ps._X1_SNAPSHOT_SEEN.update(old_seen)

if __name__ == "__main__":
    unittest.main()


def test_prune_windows_are_small_ordered_and_bounded():
    from datetime import datetime, timedelta, timezone
    import netrattler_x1_snapshot_collector as c
    cut = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)
    w = c.prune_windows(cut - timedelta(hours=10), cut, 3, 40)
    assert len(w) == 4 and w[0][0] == (cut - timedelta(hours=10)).isoformat() and w[-1][1] == cut.isoformat()
    assert all(a < b for a, b in w)
    assert len(c.prune_windows(cut - timedelta(days=30), cut, 3, 40)) == 40
    assert c.prune_windows(cut, cut, 3, 40) == []


def test_prune_timeout_never_aborts_collector(monkeypatch):
    from datetime import datetime, timedelta, timezone
    import requests
    import netrattler_x1_snapshot_collector as c
    monkeypatch.setattr(c, "_oldest_captured", lambda: datetime.now(timezone.utc) - timedelta(days=3))
    calls = []

    def boom(*a, **k):
        calls.append(k.get("params"))
        raise requests.exceptions.ReadTimeout("slow")
    monkeypatch.setattr(c.requests, "delete", boom)
    info = c.prune()
    assert info["failed"] == 1 and len(calls) == 1
    assert "captured_at.gte." in calls[0]["and"] and "captured_at.lt." in calls[0]["and"]
