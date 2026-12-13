import unittest
from unittest import mock
import netrattler_espn_ht_backfill as m

def ev(done=True, h=(1, 2), a=(0, 1)):
    return {"competitions": [{"status": {"type": {"completed": done}}, "competitors": [
        {"homeAway": "home", "linescores": [{"value": h[0]}, {"value": h[1]}]},
        {"homeAway": "away", "linescores": [{"value": a[0]}, {"value": a[1]}]}]}]}

class T(unittest.TestCase):
    def test_ok(self):
        self.assertEqual(m.ht_from_event(ev()), (1, 0))
    def test_not_completed(self):
        self.assertIsNone(m.ht_from_event(ev(done=False)))
    def test_missing_linescore(self):
        e = ev(); e["competitions"][0]["competitors"][0]["linescores"] = []
        self.assertIsNone(m.ht_from_event(e))

class Fallback(unittest.TestCase):
    def test_summary_display_values(self):
        e = ev()
        for c, v in zip(e["competitions"][0]["competitors"], ("1", "0")):
            c["linescores"] = [{"displayValue": v}, {"displayValue": "1"}]
        self.assertEqual(m.ht_from_event(e), (1, 0))

    def test_plausibility(self):
        self.assertTrue(m.plausible_ht((1, 0), {"home_score": 1, "away_score": 0}))
        self.assertFalse(m.plausible_ht((2, 0), {"home_score": 1, "away_score": 0}))

    def test_summary_used_when_scoreboard_has_no_linescores(self):
        bare = ev(); bare["id"] = "7"
        for c in bare["competitions"][0]["competitors"]:
            c.pop("linescores")
        row = {"id": 1, "event_id": "7", "match_date": "2026-12-06", "home_score": 2, "away_score": 1}

        def get(url, **kw):
            if url.endswith("/tips"):
                data = []
            elif "match_results" in url:
                data = [row]
            elif url.endswith("/summary"):
                data = {"header": ev()}
            else:
                data = {"events": [bare]}
            return mock.Mock(ok=True, json=lambda: data)

        with mock.patch.object(m, "SB", "https://x.test"), mock.patch.object(m, "SK", "k"), \
                mock.patch.object(m.requests, "get", side_effect=get), \
                mock.patch.object(m.requests, "patch", return_value=mock.Mock(ok=True)) as patched, \
                mock.patch.object(m.requests, "post"):
            self.assertEqual(m.run(), 1)
        self.assertEqual(patched.call_args.kwargs["json"], {"ht_home": 1, "ht_away": 0})

    def test_all_scoreboard_is_queried_first(self):
        e = ev(); e["id"] = "9"
        row = {"id": 2, "event_id": "9", "match_date": "2026-12-06", "home_score": 2, "away_score": 1}
        urls = []

        def get(url, **kw):
            urls.append(url)
            if url.endswith("/tips"):
                data = []
            else:
                data = [row] if "match_results" in url else {"events": [e]}
            return mock.Mock(ok=True, json=lambda: data)

        with mock.patch.object(m, "SB", "https://x.test"), mock.patch.object(m, "SK", "k"), \
                mock.patch.object(m.requests, "get", side_effect=get), \
                mock.patch.object(m.requests, "patch", return_value=mock.Mock(ok=True)), \
                mock.patch.object(m.requests, "post"):
            self.assertEqual(m.run(), 1)
        self.assertEqual(urls[2], m.BASE + "/all/scoreboard")
        self.assertEqual(len(urls), 3)

    def test_old_pending_ht_tip_is_included(self):
        def get(url, **kw):
            if url.endswith("/tips"):
                data = [{"date": "2026-09-04", "match": "Alpha vs Beta"}]
            else:
                data = [{"id": 1, "event_id": "1", "match_date": "2026-09-04", "home_team": "Alpha", "away_team": "Beta"},
                        {"id": 2, "event_id": "2", "match_date": "2026-09-04", "home_team": "Other", "away_team": "Club"}]
            return mock.Mock(ok=True, json=lambda: data)

        with mock.patch.object(m, "SB", "https://x.test"), mock.patch.object(m.requests, "get", side_effect=get):
            self.assertEqual([r["id"] for r in m.pending_ht_rows("2026-12-01")], [1])


if __name__ == "__main__":
    unittest.main()
