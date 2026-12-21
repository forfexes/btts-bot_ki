"""Offline tests of the actual strict-card stat reader using stored fixture evidence."""
import os
import unittest
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import netrattler_neon_design as neon


DAY = "2026-12-11"
TEAM = "Example FC"
OPPONENT = "Opponent City"
PLAYER = "Example Player"


class StoredApiTacklesTests(unittest.TestCase):
    def setUp(self):
        self.db = patch.dict(os.environ, {
            "SUPABASE_PLAYERS_URL": "https://example.invalid",
            "SUPABASE_PLAYERS_SERVICE_KEY": "dummy-key",
        })
        self.db.start()
        self.addCleanup(self.db.stop)
        self.addCleanup(neon._observed_game_log.cache_clear)
        neon._observed_game_log.cache_clear()
        self.rows = [
            dict(player_name=PLAYER, team=TEAM, league="Premier League",
                 home_team=TEAM, away_team=OPPONENT, event_id=f"canonical-{i}",
                 minutes=90, tackles=1, match_date=(date.fromisoformat(DAY) -
                                                 timedelta(days=i + 1)).isoformat())
            for i in range(15)
        ]
        self.rows[0]["tackles"] = None
        self.tackles = [dict(fixture_id=123, player_id=456, player_name=PLAYER,
                             team=TEAM, league_id=39, minutes=90, tackles=0,
                             match_date=self.rows[0]["match_date"])]
        self.teams = [dict(fixture_id=123, team=team, league_id=39,
                           match_date=self.rows[0]["match_date"]) for team in (TEAM, OPPONENT)]
        self.calls = []

    def series(self):
        def get(url, headers, params, timeout):
            self.calls.append((url, params))
            if url.endswith("/player_game_log"):
                out = self.rows
            elif url.endswith("/apif_player_match"):
                out = self.teams if "fixture_id" in params else self.tackles
            else:
                raise AssertionError(url)
            return SimpleNamespace(ok=True, json=lambda: out)
        leg = SimpleNamespace(player=PLAYER, team=TEAM, category="tackles_committed")
        engine = SimpleNamespace(LEG_HISTORY={}, norm=str.lower)
        with patch("requests.get", side_effect=get):
            return neon._stat_series(leg, engine, DAY)

    def test_exact_fixture_fills_real_zero_without_mutating_row(self):
        self.assertEqual(self.series(), [0] + [1] * 14)
        self.assertEqual(len(self.calls), 3)
        self.assertIsNone(self.rows[0]["tackles"])

    def test_wrong_opponent_does_not_skip_recent_match(self):
        self.teams[1]["team"] = "Another club"
        self.assertEqual(self.series(), [])

    def test_wrong_provider_league_or_day_fails_closed(self):
        self.tackles[0]["league_id"] = 140
        self.assertEqual(self.series(), [])
        neon._observed_game_log.cache_clear()
        self.tackles[0]["league_id"] = 39
        self.tackles[0]["match_date"] = DAY
        self.assertEqual(self.series(), [])

    def test_duplicate_identity_is_not_guessed(self):
        self.tackles.append(dict(self.tackles[0], player_id=789))
        self.assertEqual(self.series(), [])

    def test_known_tackle_never_overwritten_and_no_extra_read(self):
        self.rows[0]["tackles"] = 3
        self.assertEqual(self.series(), [3] + [1] * 14)
        self.assertEqual(len(self.calls), 1)

    def test_older_missing_tackle_does_not_trigger_extra_reads(self):
        self.rows[0]["tackles"] = 3
        self.rows.append(dict(self.rows[-1], event_id="older",
                              match_date="2026-11-25", tackles=None))
        self.assertEqual(self.series(), [3] + [1] * 14)
        self.assertEqual(len(self.calls), 1)

    def test_unplayed_source_row_cannot_fill_played_fixture(self):
        self.tackles[0]["minutes"] = 0
        self.assertEqual(self.series(), [])

    def test_same_day_canonical_duplicates_are_ambiguous(self):
        self.rows.insert(1, dict(self.rows[0], event_id="alternate-fixture"))
        self.assertEqual(self.series(), [])

    def test_unsupported_competition_does_not_guess(self):
        self.rows[0]["league"] = "Champions League"
        self.assertEqual(self.series(), [])
        self.assertEqual(len(self.calls), 1)


if __name__ == "__main__":
    unittest.main()
