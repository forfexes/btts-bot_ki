"""Public result fallback must run when DB rows do not cover the day's pending fixtures."""
import unittest
from datetime import datetime, timezone
from unittest import mock

import netrattler_settlement_v16_final as s


def _row(home, away, day, hs=1, as_=0):
    return {"home_team": home, "away_team": away, "match_date": day,
            "home_score": hs, "away_score": as_}


DB_ROWS = [_row(f"Club{i} City", f"Club{i} United", "2026-11-20") for i in range(6)]


class PublicFallbackCoverageTests(unittest.TestCase):
    def _run(self, tips, dates=("2026-11-20",)):
        public = [_row("Leeds United", "Newcastle United", "2026-11-20", 2, 2)]
        with mock.patch.object(s, "sb_get_paged", side_effect=lambda t, p, **k:
                               list(DB_ROWS) if t == "match_results" else []), \
                mock.patch.object(s, "RESULT_TABLES", {"match_results": ["match_date"]}), \
                mock.patch.object(s, "public_results", return_value=public) as pub, \
                mock.patch.object(s, "log"):
            out = s.load_results(list(dates), tips)
        return out, pub

    def test_uncovered_pending_fixture_triggers_public_fallback(self):
        tips = [{"match": "Leeds United vs Newcastle United", "date": "2026-11-20"}]
        out, pub = self._run(tips)
        pub.assert_called_once_with("2026-11-20")
        self.assertTrue(any(r["home_team"] == "Leeds United" for r in out))

    def test_covered_day_skips_public_fallback(self):
        tips = [{"match": "Club1 City vs Club1 United", "date": "2026-11-20"}]
        _, pub = self._run(tips)
        pub.assert_not_called()

    def test_without_tips_keeps_previous_behaviour(self):
        _, pub = self._run(None)
        pub.assert_not_called()

    def test_budget_limits_days(self):
        tips = [{"match": "Leeds United vs Newcastle United", "date": "2026-11-20"},
                {"match": "Leeds United vs Newcastle United", "date": "2026-11-25"}]
        # With one slot, old and new uncovered dates must rotate; never use
        # wall-clock time or permanently starve the older fixture.
        for hour, expected in ((13, "2026-11-20"), (23, "2026-11-25")):
            with self.subTest(hour=hour), \
                    mock.patch.object(s, "NOW", datetime(2026, 12, 30, hour, 20, tzinfo=timezone.utc)), \
                    mock.patch.dict("os.environ", {"RESULT_PUBLIC_FALLBACK_UNCOVERED_MAX_DAYS": "1"}):
                _, pub = self._run(tips, dates=("2026-11-20", "2026-11-25"))
                self.assertEqual([c.args[0] for c in pub.call_args_list], [expected])


if __name__ == "__main__":
    unittest.main()
