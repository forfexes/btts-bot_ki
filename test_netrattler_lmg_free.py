"""Offline regression tests for no-odds 65'+ Goal Hunter signals."""
import datetime as dt
import unittest
from unittest.mock import patch

import netrattler_lmg_free as lmg

UTC = dt.timezone.utc


def fixture(minute=65, score=(0, 3)):
    return {"fixture_id": 1234, "minute": minute, "clock": str(minute) + "'",
            "home": "Lecce", "away": "Roma", "hg": score[0], "ag": score[1],
            "home_id": "10", "away_id": "20", "league": "Serie A",
            "kickoff": dt.datetime(2026, 11, 18, 12, tzinfo=UTC)}


def board(minute=65, score=(0, 3), period=2):
    return {"leagues": [{"name": "Serie A"}], "events": [{
        "id": "1234", "date": "2026-11-18T12:00:00Z",
        "status": {"period": period, "displayClock": f"{minute}:17", "type": {"state": "in"}},
        "competitions": [{"competitors": [
            {"homeAway": "home", "score": str(score[0]),
             "team": {"id": "10", "displayName": "Lecce"}},
            {"homeAway": "away", "score": str(score[1]),
             "team": {"id": "20", "displayName": "Roma"}}
        ]}]}]}


def stats():
    return {"boxscore": {"teams": [
        {"team": {"id": "10"}, "statistics": [
            {"name": "totalShots", "value": 10},
            {"name": "shotsOnTarget", "value": 4},
            {"name": "cornerKicks", "value": 3}]},
        {"team": {"id": "20"}, "statistics": [
            {"name": "totalShots", "value": 12},
            {"name": "shotsOnTarget", "value": 5},
            {"name": "cornerKicks", "value": 4}]}
    ]}}


class GoalHunterFreeTests(unittest.TestCase):
    def test_espn_feed_coverage_preserves_parser_and_main(self):
        import copy
        import io
        import json
        from contextlib import redirect_stdout

        events = [board(65)["events"][0], board(85)["events"][0],
                  board(64)["events"][0], board(86)["events"][0],
                  board(65, period=1)["events"][0], board()["events"][0],
                  board()["events"][0], board()["events"][0],
                  board()["events"][0], None, 42, copy.deepcopy(board()["events"][0])]
        events[5]["status"]["type"]["state"] = "post"
        events[6]["status"]["displayClock"] = "HT"
        events[7]["competitions"][0]["competitors"][0]["score"] = None
        events[8]["competitions"] = []
        payload = {"events": events}
        expected = lmg.fixtures_from_espn(payload)
        self.assertEqual(len(expected), 3)  # duplicates unchanged by diagnostics
        expected.sort(key=lambda f: (f["minute"], f["fixture_id"]))
        output = io.StringIO()
        with patch.dict("os.environ", {"LMG_SEND": "false"}), \
             patch.object(lmg, "_get", side_effect=[payload, {}, {}, {}]) as get, \
             patch.object(lmg, "metrics_from_espn", return_value=None), \
             patch.object(lmg, "select_goal_tier", return_value=None) as scoring, \
             patch.object(lmg, "send_alert") as send, redirect_stdout(output):
            result = lmg.main(now=dt.datetime(2026, 11, 18, 16, tzinfo=UTC))
        self.assertEqual(result["live_candidates"], 3)
        self.assertEqual([call.args[0] for call in scoring.call_args_list], expected)
        self.assertEqual(get.call_count, 4)
        send.assert_not_called()
        records = [json.loads(line.split(" ", 1)[1]) for line in output.getvalue().splitlines()
                   if line.startswith("LMG_ESPN_FEED_COVERAGE ")]
        self.assertEqual(records, [{"index": "current", "envelope_invalid": False, "received": 12,
            "not_live_second_half": 2, "live_second_half": 8, "invalid_clock": 1,
            "before_window": 1, "after_window": 1, "in_window": 5,
            "missing_fixture_fields": 1, "malformed_event": 3, "accepted": 3}])

    def test_espn_invalid_envelope_never_claims_empty_feed(self):
        import io
        import json
        from contextlib import redirect_stdout

        now = dt.datetime(2026, 11, 18, 16, tzinfo=UTC)
        for payload in (None, [], "error", {}, {"events": None},
                        {"events": "error"}, {"events": {"a": 1}}, {"events": 7}):
            with self.subTest(payload=payload):
                output = io.StringIO()
                try:
                    expected = lmg.fixtures_from_espn(payload)
                except (TypeError, AttributeError) as exc:
                    with patch.object(lmg, "_get", return_value=payload) as get, \
                         redirect_stdout(output), self.assertRaises(type(exc)):
                        lmg.load_espn_live_fixtures(now)
                else:
                    with patch.object(lmg, "_get", return_value=payload) as get, redirect_stdout(output):
                        self.assertEqual(lmg.load_espn_live_fixtures(now), expected)
                self.assertEqual(get.call_count, 1)
                self.assertEqual([json.loads(line.split(" ", 1)[1])
                    for line in output.getvalue().splitlines()
                    if line.startswith("LMG_ESPN_FEED_COVERAGE ")],
                    [{"index": "current", "envelope_invalid": True}])

    def test_espn_feed_coverage_separates_index_days(self):
        import io
        import json
        from contextlib import redirect_stdout

        previous = board()
        previous["events"][0]["date"] = "2026-11-18T23:10:00Z"
        now = dt.datetime(2026, 11, 19, 0, 25, tzinfo=UTC)
        output = io.StringIO()
        with patch.object(lmg, "_get", side_effect=[{"events": []}, previous]) as get, \
             redirect_stdout(output):
            found = lmg.load_espn_live_fixtures(now)
        self.assertEqual(get.call_count, 2)
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0]["previous_index_day"])
        records = [json.loads(line.split(" ", 1)[1]) for line in output.getvalue().splitlines()
                   if line.startswith("LMG_ESPN_FEED_COVERAGE ")]
        self.assertEqual([(r["index"], r["received"], r["accepted"]) for r in records],
                         [("current", 0, 0), ("previous", 1, 1)])

        # A more recent current index suppresses the same previous native ID.
        current = board()
        current["events"][0]["status"]["type"]["state"] = "post"
        output = io.StringIO()
        with patch.object(lmg, "_get", side_effect=[current, previous]) as get, \
             redirect_stdout(output):
            self.assertEqual(lmg.load_espn_live_fixtures(now), [])
        self.assertEqual(get.call_count, 2)
        records = [json.loads(line.split(" ", 1)[1]) for line in output.getvalue().splitlines()
                   if line.startswith("LMG_ESPN_FEED_COVERAGE ")]
        self.assertEqual([(r["index"], r["received"], r["accepted"]) for r in records],
                         [("current", 1, 0), ("previous", 1, 1)])

        output = io.StringIO()
        with patch.object(lmg, "_get", side_effect=[{"events": []}, lmg.requests.RequestException("unavailable")]) as get, \
             redirect_stdout(output):
            self.assertEqual(lmg.load_espn_live_fixtures(now), [])
        self.assertEqual(get.call_count, 2)
        records = [json.loads(line.split(" ", 1)[1]) for line in output.getvalue().splitlines()
                   if line.startswith("LMG_ESPN_FEED_COVERAGE ")]
        self.assertEqual([(r["index"], r["received"]) for r in records], [("current", 0)])

    def test_midnight_previous_day_requires_fresh_live_summary(self):
        previous = board()
        row = previous["events"][0]
        row["date"] = "2026-11-18T23:10:00Z"
        now = dt.datetime(2026, 11, 19, 0, 25, tzinfo=UTC)
        with patch.object(lmg,"_get",side_effect=[{"events":[]},previous]) as get:
            found=lmg.load_espn_live_fixtures(now)
            self.assertEqual([x.kwargs["params"]["dates"] for x in get.call_args_list],
                             ["20261119","20261118"])
        self.assertEqual([fx["fixture_id"] for fx in found],[1234])
        summary={"header":{"id":"1234","competitions":[
            {**row["competitions"][0], "date":row["date"], "status":row["status"]}]}}
        self.assertTrue(lmg._verify_previous_index_live(summary,found[0]))
        final={**row["status"],"type":{"state":"post"}}
        summary["header"]["competitions"][0]["status"]=final
        self.assertFalse(lmg._verify_previous_index_live(summary,found[0]))
        with patch.object(lmg,"_get",side_effect=[{"events":[]},previous,summary]), \
                patch.object(lmg,"send_alert") as send:
            result = lmg.main(now=now)
            self.assertEqual(result["live_candidates"],1)
            self.assertEqual(result["qualified"],0)
            send.assert_not_called()
        with patch.object(lmg,"_get",side_effect=[{"events":[dict(row,status=final)]},previous]):
            self.assertEqual(lmg.load_espn_live_fixtures(now),[])
        with patch.object(lmg,"_get",side_effect=[{"events":[]},previous]):
            self.assertEqual(lmg.load_espn_live_fixtures(now.replace(hour=6)),[])

    def test_previous_day_main_uses_verified_minute_and_rejects_mismatch(self):
        previous = board(65)
        date = "2026-11-18T23:10:00Z"
        previous["events"][0]["date"] = date
        now = dt.datetime(2026, 11, 19, 0, 35, tzinfo=UTC)
        for mismatch in (None, "team", "score", "clock"):
            with self.subTest(mismatch=mismatch):
                row = board(76 if mismatch != "clock" else 86)["events"][0]
                game = {**row["competitions"][0], "date": date, "status": row["status"]}
                if mismatch == "team":
                    game["competitors"][0]["team"]["id"] = "999"
                if mismatch == "score":
                    game["competitors"][0]["score"] = "1"
                summary = {**stats(), "header": {"id": "1234", "competitions": [game]}}
                with patch.dict("os.environ", {"LMG_SEND": "true"}), \
                     patch.object(lmg, "_get", side_effect=[{"events": []}, previous, summary]), \
                     patch.object(lmg, "select_goal_tier", wraps=lmg.select_goal_tier) as scoring, \
                     patch.object(lmg, "reserve_alert", return_value="1234"), \
                     patch.object(lmg, "send_alert", return_value=777) as send, \
                     patch.object(lmg, "mark_sent") as mark:
                    result = lmg.main(now=now)
                if mismatch is None:
                    self.assertEqual(result["sent"], 1)
                    self.assertEqual(scoring.call_args.args[0]["minute"], 76)
                    sent_fixture, metrics = send.call_args.args
                    self.assertEqual(sent_fixture["minute"], 76)
                    self.assertEqual(sent_fixture["clock"], "76:17")
                    self.assertEqual(sent_fixture["league"], "Serie A")
                    mark.assert_called_once_with("1234", 777)
                else:
                    self.assertEqual(result["qualified"], 0)
                    send.assert_not_called()
                    scoring.assert_not_called()

    def test_minute_64_no_alert_65_to_85_allowed_and_86_plus_blocked(self):
        self.assertEqual(lmg.fixtures_from_espn(board(64)), [])
        self.assertEqual(lmg.fixtures_from_espn(board(65))[0]["minute"], 65)
        self.assertEqual(lmg.fixtures_from_espn(board(85))[0]["minute"], 85)
        self.assertEqual(lmg.fixtures_from_espn(board(86)), [])
        self.assertEqual(lmg.fixtures_from_espn(board(90)), [])
        self.assertEqual(lmg.fixtures_from_espn(board(65, period=1)), [])

    def test_provider_logo_urls_preserved_without_guessing_team_ids(self):
        payload = board()
        teams = payload["events"][0]["competitions"][0]["competitors"]
        teams[0]["team"]["logo"] = "https://a.espncdn.com/i/teamlogos/soccer/500/10.png"
        teams[1]["team"]["logo"] = "https://a.espncdn.com/i/teamlogos/soccer/500/20.png"
        item = lmg.fixtures_from_espn(payload)[0]
        self.assertEqual(item["home_logo_url"], teams[0]["team"]["logo"])
        self.assertEqual(item["away_logo_url"], teams[1]["team"]["logo"])
        self.assertEqual(item["home_id"], "10")
        self.assertEqual(item["away_id"], "20")
        without_logos = lmg.fixtures_from_espn(board())[0]
        self.assertIsNone(without_logos["home_logo_url"])
        self.assertIsNone(without_logos["away_logo_url"])

    def test_zero_zero_score_and_numeric_zero_are_valid(self):
        payload = board(65, (0, 0))
        payload["events"][0]["competitions"][0]["competitors"][0]["score"] = 0
        self.assertEqual(lmg.fixtures_from_espn(payload)[0]["hg"], 0)

    def test_missing_score_is_never_interpreted_as_zero(self):
        payload = board()
        payload["events"][0]["competitions"][0]["competitors"][0]["score"] = None
        self.assertEqual(lmg.fixtures_from_espn(payload), [])

    def test_real_espn_stats_and_no_missing_value_guess(self):
        metrics = lmg.metrics_from_espn(stats(), fixture())
        self.assertEqual(metrics["sot"], 9)
        self.assertEqual(metrics["tier"], "PREMIUM")
        broken = stats()
        broken["boxscore"]["teams"][1]["statistics"] = []
        self.assertIsNone(lmg.metrics_from_espn(broken, fixture()))

    def test_only_one_extra_goal_no_price_no_percent_no_two_goals(self):
        msg = lmg.format_tip(fixture(), lmg.metrics_from_espn(stats(), fixture()))
        self.assertIn("OVER 0.5 RESTSPIELZEIT", msg)
        self.assertIn("Noch mindestens 1 Tor", msg)
        self.assertNotIn("3.5", msg)
        self.assertNotIn("4.5", msg)
        self.assertNotIn(" @ ", msg)
        self.assertNotIn("%", msg)
        self.assertIn("0:3", msg)

    def test_real_pressure_signal_even_with_no_bookmaker_key(self):
        with patch.dict("os.environ", {"LMG_SEND": "false", "PULSESCORE_API_KEY": "",
                                    "API_FOOTBALL_KEYS": ""}), \
             patch.object(lmg, "_get", side_effect=[board(), stats()]) as request:
            result = lmg.main(now=dt.datetime(2026, 11, 18, 12, tzinfo=UTC))
        self.assertEqual(result["qualified"], 1)
        self.assertEqual(result["odds_calls"], 0)
        self.assertEqual(result["sent"], 0)
        self.assertEqual(request.call_count, 2)

    def test_signal_sent_exactly_once_and_without_odds(self):
        with patch.dict("os.environ", {"LMG_SEND": "true", "PULSESCORE_API_KEY": "",
                                    "API_FOOTBALL_KEYS": ""}), \
             patch.object(lmg, "_get", side_effect=[board(), stats()]), \
             patch.object(lmg, "reserve_alert", return_value="1234") as reserve, \
             patch.object(lmg, "send_alert", return_value=777) as send, \
             patch.object(lmg, "mark_sent") as settle:
            result = lmg.main(now=dt.datetime(2026, 11, 18, 12, tzinfo=UTC))
        self.assertEqual(result["sent"], 1)
        reserve.assert_called_once()
        send.assert_called_once()
        settle.assert_called_once_with("1234", 777)

    def test_missing_crest_skips_fixture_without_failing_scan(self):
        with patch.dict("os.environ", {"LMG_SEND": "true"}), \
             patch.object(lmg, "_get", side_effect=[board(), stats()]), \
             patch.object(lmg, "reserve_alert", return_value="1234"), \
             patch.object(lmg, "send_alert", side_effect=lmg.CrestUnavailable("no crest")), \
             patch.object(lmg, "mark_sent") as settle:
            result = lmg.main(now=dt.datetime(2026, 11, 18, 12, tzinfo=UTC))
        self.assertEqual(result["sent"], 0)
        settle.assert_not_called()

    def test_duplicate_signal_not_sent_again(self):
        with patch.dict("os.environ", {"LMG_SEND": "true"}), \
             patch.object(lmg, "_get", side_effect=[board(), stats()]), \
             patch.object(lmg, "reserve_alert", return_value=None), \
             patch.object(lmg, "send_alert") as send:
            result = lmg.main(now=dt.datetime(2026, 11, 18, 12, tzinfo=UTC))
        self.assertEqual(result["sent"], 0)
        send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
