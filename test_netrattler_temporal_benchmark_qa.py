from unittest import TestCase
from netrattler_temporal_benchmark_qa import evaluate


def q(observed="2026-11-29T18:55:00Z", **extra):
    item = dict(
        provider="verified-provider", fixture_id="id-1", bookmaker="Book A", market="btts",
        selection="yes", quote_verified=True, kickoff_at="2026-11-29T19:00:00Z",
        observed_at=observed, odds=1.80, home_team="Same FC", away_team="Other FC",
    )
    item.update(extra)
    return item


def case(**extra):
    item = dict(
        decision_at="2026-11-29T17:00:00Z", kickoff_at="2026-11-29T19:00:00Z",
        candidate_training_through="2026-11-28T00:00:00Z",
        baseline_training_through="2026-11-28T00:00:00Z",
        prediction_recorded_at="2026-11-29T16:50:00Z",
        candidate_probability=.7, baseline_probability=.6, outcome="win", settlement_verified=True,
        settled_at="2026-11-29T21:00:00Z", result_fixture_provider="verified-provider",
        result_fixture_id="id-1", result_market="btts", result_selection="yes",
        opening=q("2026-11-29T16:40:00Z", odds=1.90),
    )
    item.update(extra)
    return item


class TemporalEvidenceTest(TestCase):
    def test_exact_latest_strictly_pre_kickoff_and_post_decision(self):
        rows = [q(odds=1.80), q("2026-11-29T18:50:00Z", odds=1.75),
                q("2026-11-29T19:00:00Z", odds=2.50), q("2026-11-29T19:05:00Z", odds=3),
                q("2026-11-29T16:45:00Z", odds=3)]
        v = evaluate([case()], rows)
        self.assertEqual(v["paired"], 1)
        self.assertEqual(v["candidate_brier"], .09)
        self.assertEqual(v["baseline_brier"], .16)
        self.assertEqual(v["mean_same_book_clv"], .055556)

    def test_no_team_name_date_or_bookmaker_substitution(self):
        v = evaluate([case()], [q(fixture_id="other"), q(bookmaker="Book B"), q(provider="other"),
                                q(market="1x2", selection="home")])
        self.assertEqual(v["paired"], 0)
        self.assertIsNone(v["mean_same_book_clv"])

    def test_only_future_opening_close_or_timestamp_unverified_are_rejected(self):
        self.assertEqual(evaluate([case()], [q("2026-11-29T19:02:00Z")])["paired"], 0)
        self.assertEqual(evaluate([case(opening=q(odds=1.9))], [q()])["paired"], 0)
        self.assertEqual(evaluate([case()], [q("2026-11-29T18:55:00")])["paired"], 0)
        self.assertEqual(evaluate([case()], [q(None, imported_at="2026-11-29T18:55:00Z")])["paired"], 0)

    def test_training_cutoff_and_exact_result_are_mandatory(self):
        for bad in (case(candidate_training_through="2026-11-29T17:01:00Z"),
                    case(prediction_recorded_at="2026-11-29T17:01:00Z"),
                    case(result_fixture_provider="another-provider"),
                    case(result_market="1x2", result_selection="home"),
                    case(settlement_verified=False)):
            self.assertEqual(evaluate([bad], [q()])["paired"], 0)

    def test_same_timestamp_conflict_fails_closed(self):
        self.assertEqual(evaluate([case()], [q(), q(odds=1.86)])["paired"], 0)
        self.assertEqual(evaluate([case()], [q(), q()])["paired"], 1)

    def test_duplicate_tip_cannot_move_the_sample_mean(self):
        v = evaluate([case(), case(candidate_probability=.99)], [q()])
        self.assertEqual(v["paired"], 0)
        self.assertEqual(v["rejected"], {"repeated fixture-market-selection": 2})
