import netrattler_footballdata_io as f

D = {"match": {"status": "complete", "match_id": "9", "match_date": "2026-10-21 19:00:00",
               "score": {"home": "2", "away": "2"}, "league": {"name": "UCL"},
               "home_team": {"team_name": "Bayern"}, "away_team": {"team_name": "Arsenal"}},
     "stats": {"fouls": {"home": "15", "away": "6", "total": "21"}, "half_time_goals": {"home": "1", "away": "1"}, "junk": 1}}


def test_parse():
    r = f.parse_match(D)
    assert r["match_id"] == "9" and r["home_goals"] == 2 and r["ht_away"] == 1
    assert r["stats"]["fouls"]["total"] == "21" and "junk" not in r["stats"]
    assert r["match_date"] == "2026-10-21T19:00:00+00:00"


def test_incomplete_none():
    assert f.parse_match({"match": {"status": "incomplete", "match_id": "1"}}) is None


def test_pick_new_limit():
    res = [{"match_id": i, "status": "complete"} for i in range(1, 40)]
    assert len(f.pick_new(res, {"1"}, 24)) == 24 and "1" not in f.pick_new(res, {"1"}, 24)


import unittest
from unittest.mock import Mock, patch


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.config = patch.multiple(f, KEY="fake", SB="https://example.invalid", SK="fake", MAX_REQ=25)
        self.config.start()
        self.addCleanup(self.config.stop)
        self.fixture = [{"match_id": 9, "status": "complete"}]

    @staticmethod
    def response(data, status=200, content_range=None):
        headers = {} if content_range is None else {"Content-Range": content_range}
        return Mock(ok=200 <= status < 300, status_code=status, headers=headers, json=lambda: data)

    def test_documented_envelopes_and_empty(self):
        for data in (self.fixture, {"matches": self.fixture}):
            with self.subTest(data=data), patch.object(f.requests, "get", side_effect=[
                self.response({"success": True, "data": data}),
                self.response([], content_range="*/0"),
                self.response({"success": True, "data": D}),
            ]) as get, patch.object(f.requests, "post", return_value=self.response(None, 201)) as post:
                self.assertEqual(f.run(), 1)
                self.assertEqual(get.call_count, 3)
                post.assert_called_once()
                self.assertEqual(post.call_args.kwargs["json"]["match_id"], "9")
                self.assertEqual(get.call_args_list[1].kwargs["headers"]["Prefer"], "count=exact")
        for data in ([], {"matches": []}):
            with patch.object(f.requests, "get", return_value=self.response({"data": data})) as get, \
                 patch.object(f.requests, "post") as post:
                self.assertEqual(f.run(), 0)
                get.assert_called_once()
                post.assert_not_called()

    def test_fixture_failures_never_continue(self):
        for response, reason in (
            (self.response(None, 429), "http_429"),
            (self.response({"success": False, "error": {"message": "secret"}}), "provider_error"),
            (self.response({"data": {}}), "invalid_shape"),
            (self.response({"data": [{"match_id": True, "status": "complete"}]}), "invalid_identity"),
            (Mock(ok=True, json=Mock(side_effect=ValueError("secret"))), "invalid_json"),
        ):
            with self.subTest(reason=reason), patch.object(f.requests, "get", return_value=response) as get, \
                 patch.object(f.requests, "post") as post:
                with self.assertRaisesRegex(RuntimeError, "fixture_list: " + reason):
                    f.run()
                get.assert_called_once()
                post.assert_not_called()

    def test_known_inventory_must_be_complete_before_detail(self):
        for response, reason in (
            (self.response(None, 403), "http_403"),
            (self.response([], content_range=None), "incomplete_inventory"),
            (self.response([{"match_id":"9"}], content_range="0-0/2"), "incomplete_inventory"),
            (self.response([{"match_id":"10"}], content_range="0-0/1"), "invalid_identity"),
            (self.response([{"match_id":"9"},{"match_id":"9"}], content_range="0-1/2"), "invalid_identity"),
            (self.response({"error":"secret"}), "invalid_shape"),
        ):
            with self.subTest(reason=reason), patch.object(f.requests, "get", side_effect=[
                self.response({"data": self.fixture}), response]) as get, patch.object(f.requests, "post") as post:
                with self.assertRaisesRegex(RuntimeError, "known_lookup: " + reason):
                    f.run()
                self.assertEqual(get.call_count, 2)
                post.assert_not_called()
        for stored_id in ("9", 9):
            with patch.object(f.requests, "get", side_effect=[
                self.response({"data": self.fixture}),
                self.response([{"match_id": stored_id}], content_range="0-0/1")]) as get, \
                 patch.object(f.requests, "post") as post:
                self.assertEqual(f.run(), 0)
                self.assertEqual(get.call_count, 2)
                post.assert_not_called()

    def test_detail_identity_and_post_failure_stop_without_retry(self):
        for detail, reason in (
            (self.response(None, 429), "http_429"),
            (self.response({"data": {"match": {"match_id": 10}}}), "invalid_identity"),
            (self.response({"data": {}}), "invalid_shape"),
        ):
            with self.subTest(reason=reason), patch.object(f.requests, "get", side_effect=[
                self.response({"data": self.fixture}), self.response([], content_range="*/0"), detail]) as get, \
                 patch.object(f.requests, "post") as post:
                with self.assertRaisesRegex(RuntimeError, "match_detail: " + reason):
                    f.run()
                self.assertEqual(get.call_count, 3)
                post.assert_not_called()
        with patch.object(f.requests, "get", side_effect=[
            self.response({"data": self.fixture}), self.response([], content_range="*/0"),
            self.response({"data": D})]) as get, \
             patch.object(f.requests, "post", return_value=self.response(None, 402)) as post:
            with self.assertRaisesRegex(RuntimeError, "write: http_402"):
                f.run()
            self.assertEqual(get.call_count, 3)
            post.assert_called_once()

    def test_request_budget_does_not_increase(self):
        with patch.object(f, "MAX_REQ", 0), patch.object(f.requests, "get") as get, \
             patch.object(f.requests, "post") as post:
            self.assertEqual(f.run(), 0)
            get.assert_not_called()
            post.assert_not_called()
