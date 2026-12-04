"""Builder kickoff lookup must survive an exhausted API-Football key."""
import datetime as dt
import unittest
from unittest import mock

import netrattler_visual_gate as gate


class _Resp:
    def __init__(self, payload, ok=True):
        self._payload, self.ok = payload, ok

    def json(self):
        return self._payload


def _future(days=1):
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=days)).replace(microsecond=0)


def _espn_payload(stamp):
    return {"events": [{"date": stamp, "competitions": [{"date": stamp, "competitors": [
        {"homeAway": "home", "team": {"id": "359", "displayName": "Arsenal"}},
        {"homeAway": "away", "team": {"id": "364", "displayName": "Liverpool"}}]}]}]}


class KickoffFallbackTests(unittest.TestCase):
    def setUp(self):
        gate._day_fixtures.cache_clear()

    def tearDown(self):
        gate._day_fixtures.cache_clear()

    def test_parse_espn_rows_have_kickoff_and_no_ids(self):
        rows = gate.parse_espn_fixtures(_espn_payload("2026-12-05T15:00Z"))
        self.assertEqual(rows[0]["fixture"]["date"], "2026-12-05T15:00:00+00:00")
        self.assertEqual(rows[0]["teams"]["home"]["name"], "Arsenal")
        self.assertIsNone(rows[0]["teams"]["home"]["id"])
        self.assertEqual(gate.parse_espn_fixtures(None), [])
        self.assertEqual(gate.parse_espn_fixtures({"events": [{"competitions": [{}]}]}), [])

    def test_exhausted_key_falls_back_to_second_key_then_espn(self):
        ko = _future(1)
        day = ko.date().isoformat()
        limit = _Resp({"errors": {"requests": "You have reached the request limit for the day"},
                       "response": []})
        espn = _Resp(_espn_payload(ko.strftime("%Y-%m-%dT%H:%MZ")))
        calls = []

        def fake_get(url, **kw):
            calls.append(url)
            return espn if "espn" in url else limit

        with mock.patch.dict("os.environ", {"API_FOOTBALL_KEYS": "k1,k2"}), \
                mock.patch.object(gate.requests, "get", side_effect=fake_get):
            stamp = gate.kickoff_for_match("Arsenal vs Liverpool", day)
        self.assertTrue(stamp.startswith(ko.strftime("%Y-%m-%dT%H:%M")))
        self.assertEqual(sum("api-sports" in c for c in calls), 2 * 4)  # both keys, 4 days
        self.assertTrue(any("espn" in c for c in calls))

    def test_espn_rows_never_feed_squad_lookup(self):
        from netrattler_player_club import club_from_squads
        rows = gate.parse_espn_fixtures(_espn_payload("2026-12-05T15:00Z"))
        with mock.patch("netrattler_player_club.squad_names") as squads:
            self.assertEqual(club_from_squads("Bukayo Saka", "Arsenal", "Liverpool", rows,
                                             gate.club_same), "")
            squads.assert_not_called()

    def test_fallback_can_be_disabled(self):
        with mock.patch.dict("os.environ", {"API_FOOTBALL_KEYS": "",
                                            "NETRATTLER_ESPN_KICKOFF_FALLBACK": "0"}), \
                mock.patch.object(gate.requests, "get") as get:
            self.assertEqual(gate._day_fixtures("2026-12-05"), ())
            get.assert_not_called()


if __name__ == "__main__":
    unittest.main()
