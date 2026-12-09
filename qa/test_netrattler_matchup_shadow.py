import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from netrattler_matchup_shadow import Anchor, Appearance, Manifest, Stat, matchup_context


class CandidateContext(unittest.TestCase):
    def setUp(self):
        self.cutoff = datetime(2026, 12, 9, 18, tzinfo=timezone.utc)
        self.a = Anchor("apif", "39", "1", "10")
        self.b = Anchor("apif", "39", "2", "20")
        self.man, self.stats = {}, []
        for a, metric in [(self.a, "fouls_committed"), (self.b, "fouls_drawn")]:
            rows = []
            for n in range(1, 17):
                ended = self.cutoff - timedelta(days=n)
                rows.append(Appearance(a, str(n), ended, ended, 45))
                self.stats.append(Stat(a, str(n), ended, metric, n % 2))
            self.man[a] = Manifest(a, self.cutoff, self.cutoff, tuple(rows))

    def run_context(self, metric="fouls_committed", **overrides):
        args = dict(player=self.a, opponent=self.b, fixture_id="next",
                    kickoff=self.cutoff + timedelta(hours=1), decision_at=self.cutoff,
                    home_id="10", away_id="20", manifests=self.man, stats=self.stats,
                    metric=metric)
        return matchup_context(**(args | overrides))

    def test_fouls_observed_zero_and_minutes_are_descriptive(self):
        self.assertEqual([w.per90 for w in self.run_context()], [16/15, 16/15])

    def test_missing_latest_cannot_be_replaced_by_older_row(self):
        self.stats.pop(0)
        own, opp = self.run_context()
        self.assertEqual((own.observed, own.per90, opp.observed), (14, None, 15))

    def test_post_decision_row_is_ignored_even_if_still_pre_kickoff(self):
        self.stats[0] = replace(self.stats[0], known_at=self.cutoff + timedelta(minutes=1))
        self.assertIsNone(self.run_context()[0].per90)

    def test_same_number_different_provider_or_team_is_not_a_match(self):
        original = self.stats.pop(0)
        self.stats.extend([replace(original, anchor=replace(self.a, provider="other")),
                           replace(original, anchor=replace(self.a, team_id="30"))])
        self.assertEqual(self.run_context()[0].observed, 14)

    def test_incomplete_manifest_is_unknown(self):
        self.man[self.a] = replace(self.man[self.a], complete_as_of=self.cutoff - timedelta(days=1))
        self.assertEqual(self.run_context()[0].observed, 0)

    def test_wrong_teams_same_player_and_exact_kickoff_are_rejected(self):
        self.assertIsNone(self.run_context(away_id="30"))
        self.assertIsNone(self.run_context(opponent=replace(self.b, player_id="1")))
        self.assertIsNone(self.run_context(kickoff=self.cutoff))

    def test_tackle_count_and_won_are_distinct(self):
        self.stats.extend(replace(s, metric="tackles_won") for s in tuple(self.stats)
                          if s.anchor == self.a)
        self.assertIsNone(self.run_context("tackles")[1])
        self.assertIsNone(self.run_context("tackles")[0].per90)
        self.assertEqual(self.run_context("tackles_won")[0].per90, 16/15)

    def test_future_manifest_entry_and_dnp_fail_closed(self):
        p, *rest = self.man[self.a].played
        for row in (replace(p, minutes=0), replace(p, ended_at=self.cutoff)):
            self.man[self.a] = replace(self.man[self.a], played=(row, *rest))
            self.assertEqual(self.run_context()[0].observed, 0)

    def test_conflict_cannot_be_replaced_or_averaged(self):
        self.stats.append(replace(self.stats[0], value=3))
        self.assertEqual(self.run_context()[0].observed, 14)


if __name__ == "__main__":
    unittest.main()
