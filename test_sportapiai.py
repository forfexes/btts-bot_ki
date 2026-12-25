import netrattler_sportapiai as s


def test_parse_stats_numeric():
    r = s.parse_stats({"home": {"fouls": "9", "pass_accuracy": "79.5", "x": "n/a"}, "away": {"fouls": "11"}})
    assert r["home"] == {"fouls": 9, "pass_accuracy": 79.5} and r["away"]["fouls"] == 11
    assert s.parse_stats({}) is None and s.parse_stats(None) is None


def test_parse_events_keeps_relevant():
    ev = [{"minute": "13'", "event_type": "assist", "player_name": "D. Munoz", "team_side": "away"},
          {"minute": "20'", "event_type": "substitution", "player_name": "X"},
          {"minute": "50'", "event_type": "yellow_card", "player_name": "Y", "team_side": "home"}]
    r = s.parse_events(ev)
    assert [e["type"] for e in r] == ["assist", "yellow_card"] and r[1]["player"] == "Y"


def test_pick_finished_skips_known_and_limits():
    fx = [{"id": i, "status": "FT"} for i in range(1, 10)] + [{"id": 99, "status": "LIVE"}]
    got = s.pick_finished(fx, {"1"}, 3)
    assert [m["id"] for m in got] == [2, 3, 4]


from contextlib import contextmanager
from unittest.mock import patch
from unittest import TestCase
raises = TestCase().assertRaises
raises_regex = TestCase().assertRaisesRegex


class Reply:
    def __init__(self, status, payload=None):
        self.status_code = status
        self.payload = payload

    def json(self):
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


def source(payload):
    return Reply(200, {"success": True, "data": payload})


def stats(payload, fixture_id=1, available=True):
    return Reply(200, {"success": True, "data": payload, "fixture_id": fixture_id, "available": available})


def events(payload, fixture_id=1):
    return Reply(200, {"success": True, "data": payload, "fixture_id": fixture_id})


def fixture(i=1, home=0, away=0):
    return {"id": i, "status": "FT", "home_score": home, "away_score": away,
            "home_team": f"Home {i}", "away_team": f"Away {i}"}


def measured():
    return {side: {"shots": shots, "shots_on_target": 0, "shots_off_target": shots,
                   "fouls": 0, "tackles": 0, "yellow_cards": 0, "saves": 0,
                   "total_passes": 0, "pass_accuracy": 0, "tackle_success": 0}
            for side, shots in (("home", 0), ("away", 1))}


class Transport:
    def __init__(self, replies, post_reply):
        self.replies = list(replies)
        self.post_reply = post_reply
        self.gets = []
        self.posts = []

    def get(self, url, **kwargs):
        self.gets.append(url)
        assert self.replies, f"unexpected GET {url}"
        marker, reply = self.replies.pop(0)
        assert marker in url, (marker, url)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def post(self, url, **kwargs):
        self.posts.append((url, kwargs))
        if isinstance(self.post_reply, Exception):
            raise self.post_reply
        return self.post_reply


@contextmanager
def offline(replies, post_reply=None):
    transport = Transport(replies, post_reply or Reply(201))
    with patch.multiple(s, KEY="test-key", SB="https://example.invalid", SK="test-db", MAX_MATCHES=55),          patch.object(s.requests, "get", transport.get),          patch.object(s.requests, "post", transport.post):
        yield transport
    assert not transport.replies, "expected requests not consumed"


def first(fixtures=None, known=None):
    return [("/fixtures/date/", source([fixture()] if fixtures is None else fixtures)),
            ("select=fixture_id", Reply(200, [] if known is None else known))]


def test_parse_rejects_missing_side_nonfinite_and_malformed_events():
    assert s.parse_stats({"home": {"shots": 0}}) is None
    assert s.parse_stats({"home": {"shots": 0}, "away": {"shots": None}}) is None
    assert s.parse_stats({"home": {"shots": "1.e309"}, "away": {"shots": 1}}) is None
    assert s.parse_stats({"home": {"shots": True}, "away": {"shots": 1}}) is None
    assert s.parse_stats(measured())["home"]["shots"] == 0
    assert s.parse_events(None) is None
    assert s.parse_events([{}]) is None
    assert s.parse_events({}) is None
    assert s.parse_events([]) == []
    assert s.parse_events([{"event_type": "substitution"}]) == []


def test_run_accepts_measured_zero_and_explicit_empty_events_for_scoreless_fixture_once():
    with offline(first([fixture(), fixture(), fixture(2)], [{"fixture_id": 2}]) +
                 [("/fixtures/1/stats", stats(measured())), ("/fixtures/1/events", events([]))]) as tr:
        assert s.run() == 1
        assert len(tr.posts) == 1
        url, kwargs = tr.posts[0]
        assert url.endswith("/sapiai_match")
        assert kwargs["headers"]["Prefer"] == "resolution=ignore-duplicates,return=minimal"
        assert kwargs["json"][0]["team_stats"]["home"]["shots"] == 0
        assert kwargs["json"][0]["events"] == []
        assert kwargs["json"][0]["fixture_id"] == 1
        assert len(tr.gets) == 4


def test_run_invalid_fixture_response_never_reads_database():
    for reply in (Reply(402), Reply(500), Reply(200, ValueError("bad")),
                  Reply(200, {"success": False, "data": []}), source(None),
                  source([{"status": "FT", "id": None}])):
        with offline([("/fixtures/date/", reply)]) as tr:
            with raises(s.CollectorError):
                s.run()
            assert len(tr.gets) == 1 and not tr.posts


def test_run_known_lookup_failure_never_fetches_any_details_or_writes():
    for reply in (Reply(402), Reply(500), Reply(200, ValueError("bad")),
                  Reply(200, None), Reply(200, [{}]),
                  Reply(200, [{"fixture_id": 999}])):
        with offline([("/fixtures/date/", source([fixture()])), ("select=fixture_id", reply)]) as tr:
            with raises(s.CollectorError):
                s.run()
            assert len(tr.gets) == 2 and not tr.posts


def test_run_no_finished_or_all_known_means_no_detailed_requests():
    with offline([("/fixtures/date/", source([{"id": 1, "status": "LIVE"}]))]) as tr:
        assert s.run() == 0 and not tr.posts
    with offline(first(known=[{"fixture_id": 1}])) as tr:
        assert s.run() == 0 and not tr.posts


def test_run_incomplete_stats_or_final_score_not_inserted():
    for bad_stats in (None, {}, {"home": {"shots": 0}},
                      {"home": {"shots": 0}, "away": {"shots": None}}):
        with offline(first() + [("/fixtures/1/stats", stats(bad_stats))]) as tr:
            assert s.run() == 0
            assert len(tr.gets) == 3 and not tr.posts
    with offline(first([fixture(home=None)])) as tr:
        assert s.run() == 0 and not tr.posts


def test_run_incomplete_event_payloads_and_nonzero_empty_not_inserted():
    for payload in (None, {}, [{}], [], [{"event_type": "substitution"}],
                   [{"event_type": "yellow_card"}], [{"event_type": "assist"}]):
        with offline(first([fixture(home=1)]) +
                     [("/fixtures/1/stats", stats(measured())), ("/fixtures/1/events", events(payload))]) as tr:
            assert s.run() == 0 and not tr.posts


def test_run_explicit_goal_event_on_nonzero_score_is_preserved():
    payload = [{"minute": "12'", "event_type": "goal", "player_name": "A", "team_side": "home"}]
    with offline(first([fixture(home=1)]) +
                 [("/fixtures/1/stats", stats(measured())), ("/fixtures/1/events", events(payload))]) as tr:
        assert s.run() == 1
        assert tr.posts[0][1]["json"][0]["events"][0]["type"] == "goal"


def test_run_transient_error_skips_fixture_never_saves_partial_and_reports_failure():
    with offline(first([fixture(), fixture(2)]) +
                 [("/fixtures/1/stats", stats(measured())), ("/fixtures/1/events", Reply(503)),
                  ("/fixtures/2/stats", stats(measured(), fixture_id=2)), ("/fixtures/2/events", events([], fixture_id=2))]) as tr:
        with raises_regex(s.CollectorError, "detail request"):
            s.run()
        assert len(tr.posts) == 1
        assert [row["fixture_id"] for row in tr.posts[0][1]["json"]] == [2]


def test_run_quota_auth_and_payment_failure_stops_immediately_no_post():
    for status in (401, 402, 403, 429):
        with offline(first([fixture(), fixture(2), fixture(3)]) +
                     [("/fixtures/1/stats", stats(measured())), ("/fixtures/1/events", events([])),
                      ("/fixtures/2/stats", Reply(status))]) as tr:
            with raises(s.HTTPFailure) as exc:
                s.run()
            assert exc.exception.status == status and len(tr.gets) == 5 and not tr.posts


def test_run_failed_write_raises_not_saved_count_no_retry():
    for reply in (Reply(402), Reply(500), s.requests.Timeout("timeout")):
        with offline(first() + [("/fixtures/1/stats", stats(measured())), ("/fixtures/1/events", events([]))],
                     post_reply=reply) as tr:
            with raises(s.CollectorError):
                s.run()
            assert len(tr.posts) == 1


def test_run_missing_secrets_fails_before_network():
    with offline([]) as tr, patch.object(s, "KEY", ""):
        with raises_regex(s.CollectorError, "missing secrets"):
            s.run()
        assert not tr.gets and not tr.posts


def test_run_exact_fixture_identity_availability_and_source_date_required_when_present():
    for bad in (stats(measured(), fixture_id=2),
                Reply(200, {"success": True, "data": measured(), "fixture_id": 1})):
        with offline(first() + [("/fixtures/1/stats", bad)]) as tr:
            with raises(s.CollectorError):
                s.run()
            assert not tr.posts
    with offline(first() + [("/fixtures/1/stats", stats(measured(), available=False))]) as tr:
        assert s.run() == 0 and not tr.posts
    with offline(first() + [("/fixtures/1/stats", stats(measured())), 
                            ("/fixtures/1/events", events([], fixture_id=2))]) as tr:
        with raises(s.CollectorError):
            s.run()
        assert not tr.posts
    with offline([("/fixtures/date/", Reply(200, {"success": True, "date": "1900-01-01", "data": []}))]) as tr:
        with raises(s.CollectorError):
            s.run()
        assert not tr.posts
    m = dict(fixture(), date="1900-01-01")
    with offline([("/fixtures/date/", source([m]))]) as tr:
        with raises(s.CollectorError):
            s.run()
        assert not tr.posts


def test_run_core_stats_incomplete_negative_fractional_and_outside_percentage_rejected():
    bad = []
    for side, key, value in (("home", "shots_on_target", None), ("away", "yellow_cards", -1),
                             ("home", "saves", 0.5), ("away", "pass_accuracy", 101),
                             ("home", "tackle_success", -0.1), ("away", "fouls", True)):
        payload = measured()
        payload[side][key] = value
        bad.append(payload)
    payload = measured()
    del payload["home"]["total_passes"]
    bad.append(payload)
    for payload in bad:
        with offline(first() + [("/fixtures/1/stats", stats(payload))]) as tr:
            assert s.run() == 0 and not tr.posts


def test_run_conflicting_duplicate_identity_never_queries_db_and_invalid_teams_never_fetches_details():
    for duplicate in (fixture(home=1), dict(fixture(), home_team="Another"),
                      dict(fixture(), home_id=123)):
        with offline([("/fixtures/date/", source([fixture(), duplicate]))]) as tr:
            with raises_regex(s.CollectorError, "conflicting duplicate"):
                s.run()
            assert len(tr.gets) == 1 and not tr.posts
    for m in (dict(fixture(), home_team=None), dict(fixture(), away_team=" "),
              dict(fixture(), away_team=" home 1 ")):
        with offline(first([m])) as tr:
            assert s.run() == 0
            assert len(tr.gets) == 2 and not tr.posts
