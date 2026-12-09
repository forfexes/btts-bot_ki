import unittest
from datetime import datetime, timedelta, timezone
from dataclasses import replace

from netrattler_matchup_context import (
    Anchor, Appearance, FixtureContext, Manifest, Stat, VenueForecast, production_snapshot, apif_bulk_fixture_contexts
)


class TestProductionSnapshot(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 9, 18, tzinfo=timezone.utc)
        self.kickoff = self.now + timedelta(hours=1)
        player = Anchor("apif", "L1", "P1", "H")
        opp = Anchor("apif", "L1", "P2", "A")
        self.forecast = VenueForecast("forecast", "F", "V", self.kickoff, self.now,
                                      "open", 0.0, None)
        m, stats = {}, []
        for anchor, metric in [(player, "fouls_committed"), (opp, "fouls_drawn")]:
            dates = [self.now - timedelta(days=i) for i in range(1, 16)]
            apps = tuple(Appearance(anchor, str(i), d, d, 90) for i, d in enumerate(dates))
            m[anchor] = Manifest(anchor, self.now, self.now, apps)
            stats.extend(Stat(anchor, p.fixture_id, p.known_at, metric, 1) for p in apps)
        self.f = FixtureContext("apif", "L1", "F", "H", "A", "V", self.kickoff, self.now,
                                m, tuple(stats), {player: self.now, opp: self.now}, self.forecast)
        self.row = dict(identity_provider="apif", provider_league_id="L1", fixture_id="F",
                        home_id="H", away_id="A", kickoff=self.kickoff.isoformat(),
                        player_id="P1", player_team_id="H", opposing_player_id="P2",
                        category="fouls_committed", probability=.55, odds=2.1)

    def snapshot(self, f=None):
        return production_snapshot([self.row], {("apif", "L1", "F"): f or self.f}, self.now)

    def test_exact_starters_and_observed_zero_rain(self):
        original = self.row.copy()
        self.assertEqual(self.snapshot(), {"eligible": 1, "fixture_verified": 1, "own_l15": 1,
                         "opposing_foul_l15": 1, "venue_forecast": 1})
        self.assertEqual(self.row, original)

    def test_wrong_kickoff_wrong_team_or_missing_provider(self):
        for key, value in [("kickoff", self.now.isoformat()), ("away_id", "X"),
                           ("identity_provider", None)]:
            old = self.row[key]
            self.row[key] = value
            self.assertEqual(self.snapshot()["own_l15"], 0)
            self.row[key] = old

    def test_bad_venue_closed_roof_after_decision_or_next_hour(self):
        for changes in [dict(venue_id="X"), dict(roof="closed"),
                        dict(known_at=self.kickoff), dict(forecast_for=self.now)]:
            out = self.snapshot(replace(self.f, forecast=replace(self.forecast, **changes)))
            self.assertEqual(out["venue_forecast"], 0)
            self.assertEqual(out["own_l15"], 1)

    def test_late_starter_or_missing_opponent(self):
        starters = {a: self.kickoff for a in self.f.starters}
        self.assertEqual(self.snapshot(replace(self.f, starters=starters))["own_l15"], 0)
        self.row["opposing_player_id"] = "P3"
        self.assertEqual(self.snapshot()["opposing_foul_l15"], 0)
        self.assertEqual(self.snapshot()["own_l15"], 1)

    def test_bulk_native_identity_partial_context_only(self):
        def event(status="NS", away=20):
            return dict(fixture=dict(id=1, date=self.kickoff.isoformat(), status=dict(short=status)),
                        league=dict(id=39), teams=dict(home=dict(id=10), away=dict(id=away)))
        native = apif_bulk_fixture_contexts([event()], observed_at=self.now)
        row = dict(category="fouls", fixture_provider="api_football", fixture_id=1,
                   home_id=10, away_id=20, kickoff=self.kickoff.isoformat())
        snapshot = production_snapshot([row], native, self.now)
        self.assertEqual((snapshot["fixture_verified"], snapshot["own_l15"],
                          snapshot["venue_forecast"]), (1, 0, 0))
        self.assertEqual(production_snapshot([row | {"fixture_provider": "pinnacle"}],
                                             native, self.now)["fixture_verified"], 0)
        self.assertEqual(apif_bulk_fixture_contexts([event("FT")], observed_at=self.now), {})
        self.assertEqual(apif_bulk_fixture_contexts([event(), event(away=21)], observed_at=self.now), {})

    def test_no_foul_data_accepted_as_tackles(self):
        self.row["category"] = "tackles_won"
        out = self.snapshot()
        self.assertEqual(out["own_l15"], 0)
        self.assertEqual(out["opposing_foul_l15"], 0)


if __name__ == "__main__":
    unittest.main()
