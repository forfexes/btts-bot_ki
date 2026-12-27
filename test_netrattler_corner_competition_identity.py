"""Offline regression: exact corner competition identity, no rejected price calls."""
import ast
import copy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import unittest
from unittest.mock import patch

import netrattler_apif_corner_quotes as q

NOW = datetime(2026, 12, 20, 9, tzinfo=timezone.utc)
DAY = "2026-12-20"
EGYPT = {"id": 233, "name": "Premier League", "country": "Egypt"}
ENGLAND = {"id": 39, "name": "Premier League", "country": "England"}
EPL = dict(league="Premier League", league_id=39,
           league_identity=("England", "Premier League"))
FEED = {"feed": True}


def fixture(competition=ENGLAND, fid=5001, home="ZED FC", away="Smouha"):
    return {"fixture": {"id": fid, "date": "2026-12-20T15:00:00+00:00",
                        "status": {"short": "NS"}},
            "league": copy.deepcopy(competition),
            "teams": {"home": {"id": 11, "name": home},
                      "away": {"id": 22, "name": away}}}


def odds(fid):
    return [{"fixture": {"id": fid}, "update": (NOW - timedelta(minutes=5)).isoformat(),
             "bookmakers": [{"id": 8, "name": "Bet365",
                             "bets": [{"id": 45, "name": "Corners Over Under",
                                       "values": [{"value": "Over 8.5", "odd": "1.90"}]}]}]}]


def run(fixtures, **kw):
    with patch.object(q, "_ODDS_CACHE", {}), patch.object(q, "_fixtures", return_value=fixtures), \
         patch.object(q, "_get", side_effect=lambda path, p: odds(p["fixture"])) as get, \
         patch.object(q, "feed_corner_receipts", return_value=FEED) as feed, \
         patch.object(q, "odds_history_corner_receipts", return_value={}) as history:
        out = q.observed_corner_receipts("ZED FC", "Smouha", DAY, now=NOW, **kw)
        return out, get.call_args_list, feed.call_count, history.call_count


class CornerCompetitionIdentity(unittest.TestCase):
    def assert_rejected(self, fixtures, **kw):
        self.assertEqual(run(fixtures, **(kw or EPL)), ({}, [], 0, 0))

    def test_exact_native_receipt(self):
        out, calls, feed, history = run([fixture()], **EPL)
        self.assertEqual(out[8.5]["fixture_id"], "5001")
        self.assertEqual(len(calls), 1)
        self.assertEqual((feed, history), (0, 0))

    def test_bad_competition(self):
        for competition in (EGYPT, None, {},
                            {"id": "39", "name": "Premier League", "country": "England"},
                            {"id": True, "name": "Premier League", "country": "England"},
                            {"id": 39, "name": "Premier League U21", "country": "England"},
                            {"id": 39, "name": "Premier League", "country": "Egypt"},
                            {"id": 39, "name": "Premier League", "country": ""},
                            {"id": 39, "name": "", "country": "England"}):
            with self.subTest(competition=competition):
                self.assert_rejected([fixture(competition)])

    def test_bad_fixture_fields(self):
        for key, value in (("id", None), ("date", None),
                           ("date", "2026-12-20T08:00:00+00:00"),
                           ("date", "2026-12-20T23:30:00+00:00"),
                           ("status", {"short": "1H"})):
            with self.subTest(key=key, value=value):
                row = fixture()
                row["fixture"][key] = value
                self.assert_rejected([row])
        for side, bad_id in (("home", None), ("away", None), ("away", 11)):
            with self.subTest(side=side, bad_id=bad_id):
                row = fixture()
                row["teams"][side]["id"] = bad_id
                self.assert_rejected([row])
        self.assert_rejected([fixture(home="Smouha", away="ZED FC")])

    def test_same_id_other_clubs_both_orders(self):
        for bad in (fixture(home="Arsenal", away="Chelsea"),
                    fixture(home="Arsenal", away="Smouha"),
                    fixture(EGYPT),
                    fixture(home="Smouha", away="ZED FC")):
            for rows in ([fixture(), bad], [bad, fixture()]):
                with self.subTest(bad=bad, rows=rows):
                    self.assert_rejected(rows)

    def test_other_fixture_id_does_not_poison_valid_receipt(self):
        for bad in (fixture(EGYPT, fid=5002), fixture(fid=5002, home="Arsenal", away="Chelsea")):
            with self.subTest(bad=bad):
                out, calls, feed, history = run([fixture(), bad], **EPL)
                self.assertEqual(out[8.5]["fixture_id"], "5001")
                self.assertEqual(len(calls), 1)
                self.assertEqual((feed, history), (0, 0))

    def test_unique_and_ambiguous(self):
        self.assertEqual(run([fixture(), fixture()], **EPL)[0][8.5]["fixture_id"], "5001")
        self.assert_rejected([fixture(), fixture(fid=5002)])

    def test_league_country_and_unmapped(self):
        self.assert_rejected([fixture(EGYPT)], league="Premier League", league_id=39, league_country="England")
        self.assert_rejected([fixture()], league="Premier League", league_id=39)
        self.assertEqual(run([fixture()], league="Premier League", league_id="39", league_country="England")[0][8.5]["fixture_id"], "5001")
        self.assertEqual(run([fixture(EGYPT)], league=" Egypt - Premier League ")[0][8.5]["fixture_id"], "5001")
        self.assert_rejected([fixture(EGYPT)], league="Premier League")
        self.assert_rejected([fixture(EGYPT)], league="England - Premier League")

    def test_legacy_and_no_match_fallback(self):
        self.assertEqual(run([fixture(EGYPT)])[0][8.5]["fixture_id"], "5001")
        self.assertEqual(run([], **EPL), (FEED, [], 1, 0))
        self.assertEqual(run([fixture(home="Arsenal", away="Chelsea")], **EPL), (FEED, [], 1, 0))
        self.assertEqual(run([fixture(home="Smouha", away="ZED FC")]), (FEED, [], 1, 0))

    def test_both_production_callers_supply_exact_league(self):
        tree = ast.parse((Path(__file__).parent / "btts_bot.py").read_text(encoding="utf-8"))
        expected = {"league": "league",
                    "league_id": "API_FOOTBALL_LEAGUES.get(league)",
                    "league_identity": "API_FOOTBALL_LEAGUE_IDENTITIES.get(league)",
                    "league_country": "API_FOOTBALL_LEAGUE_COUNTRIES.get(league)"}
        for name in ("analyze_corners_tip_simple", "analyze_corners_tip"):
            functions = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name]
            self.assertEqual(len(functions), 1, name)
            calls = [n for n in ast.walk(functions[0]) if isinstance(n, ast.Call)
                     and isinstance(n.func, ast.Name) and n.func.id == "observed_corner_receipts"]
            self.assertEqual(len(calls), 1, name)
            self.assertEqual({k.arg: ast.unparse(k.value) for k in calls[0].keywords}, expected)


if __name__ == "__main__":
    unittest.main()
