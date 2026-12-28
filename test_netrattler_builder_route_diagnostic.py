"""No network: route checks use a strict fake getChat session."""
import unittest
from types import SimpleNamespace

from netrattler_builder_route_diagnostic import diagnose, BUILDER, STATS, EXPECTED

CONFIGURED = -1001234567890
OTHER = -1002345678901
THIRD = -1003456789012
TOKEN = "SECRET_TOKEN_SENTINEL"
ENV = {
    "GITHUB_REF": "refs/heads/main",
    "GITHUB_EVENT_NAME": "workflow_dispatch",
    "GITHUB_RUN_ATTEMPT": "1",
    "GITHUB_REPOSITORY_OWNER": "forfexes",
    "GITHUB_ACTOR": "forfexes",
    "GITHUB_TRIGGERING_ACTOR": "forfexes",
    "TELEGRAM_TOKEN": TOKEN,
    BUILDER: str(CONFIGURED),
    STATS: str(OTHER),
    EXPECTED: str(CONFIGURED),
}


def response(*, http=200, ok=True, result=None, invalid_json=False, parameters=None):
    if result is None:
        result = {"id": CONFIGURED, "title": "PROP BUILDER", "type": "supergroup"}
    raw = {"ok": ok, "result": result, "description": "PRIVATE_RESPONSE_SENTINEL"}
    if parameters is not None:
        raw["parameters"] = parameters

    def decode():
        if invalid_json:
            raise ValueError("PRIVATE_RESPONSE_SENTINEL")
        return raw

    return SimpleNamespace(status_code=http,
                           ok=type(http) is int and 200 <= http < 400,
                           json=decode)


class FakeSession:
    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        reply = self.reply.pop(0) if isinstance(self.reply, list) else self.reply
        if isinstance(reply, Exception):
            raise reply
        return reply


def run(env=None, reply=None):
    if env is None:
        env = ENV
    if reply is None:
        reply = response()
    lines = []
    session = FakeSession(reply)
    factories = []

    def factory():
        factories.append(True)
        return session

    good = diagnose(env, session_factory=factory, output=lines.append)
    return good, "\n".join(lines), session.calls, factories


class BuilderRouteDiagnosticTests(unittest.TestCase):
    def safe(self, output):
        for forbidden in (TOKEN, str(CONFIGURED), str(OTHER), str(THIRD), "PRIVATE_RESPONSE_SENTINEL",
                          "PRIVATE_TITLE_SENTINEL", "PRIVATE_TYPE_SENTINEL"):
            self.assertNotIn(forbidden, output)

    def exactly_one_get_chat(self, calls):
        self.assertEqual(len(calls), 1)
        url, kwargs = calls[0]
        self.assertEqual(url, "https://api.telegram.org/bot" + TOKEN + "/getChat")
        self.assertEqual(kwargs, {"json": {"chat_id": CONFIGURED},
                                  "timeout": (5, 15), "allow_redirects": False})

    def test_exact_group_local_comparisons_and_one_read_only_request(self):
        good, log, calls, factories = run()
        self.assertTrue(good)
        self.exactly_one_get_chat(calls)
        self.assertEqual(factories, [True])
        for want in ("builder_format=valid", "builder_vs_stats=different",
                     "builder_equals_expected=true", "http=2xx", "telegram_ok=true",
                     "configured_id=equal", "expected_id=equal", "type=supergroup",
                     "title=match", "outcome=builder_group_preflight_confirmed",
                     "target=owner_expected reused_configured=confirmed"):
            self.assertIn(want, log)
        self.safe(log)

    def test_owner_context_is_required_before_any_session(self):
        for key, value in (("GITHUB_REF", "refs/heads/some-branch"),
                           ("GITHUB_EVENT_NAME", "pull_request"),
                           ("GITHUB_RUN_ATTEMPT", "2"),
                           ("GITHUB_REPOSITORY_OWNER", "other"),
                           ("GITHUB_ACTOR", "other"),
                           ("GITHUB_TRIGGERING_ACTOR", "other")):
            with self.subTest(key=key):
                good, log, calls, factories = run({**ENV, key: value})
                self.assertFalse(good)
                self.assertEqual(calls, [])
                self.assertEqual(factories, [])
                self.assertIn("outcome=owner_context_required", log)

    def test_numeric_format_or_credentials_blocks_before_transport(self):
        for key, value, expected_field in (
                (BUILDER, "", "builder_format=missing"),
                (BUILDER, "PRIVATE_RESPONSE_SENTINEL", "builder_format=invalid"),
                (BUILDER, str(-CONFIGURED), "builder_format=invalid"),
                ("TELEGRAM_TOKEN", "", "credentials=missing")):
            with self.subTest(key=key, expected_field=expected_field):
                good, log, calls, factories = run({**ENV, EXPECTED: "", key: value})
                self.assertFalse(good)
                self.assertEqual(calls, [])
                self.assertEqual(factories, [])
                self.assertIn(expected_field, log)
                self.safe(log)

    def test_http_or_api_errors_never_retry_or_accept_forged_result(self):
        for status, category in ((400, "http_400"), (401, "http_401"),
                                 (403, "http_403"), (404, "http_404"),
                                 (429, "http_429"), (302, "redirect_blocked"),
                                 (503, "5xx")):
            with self.subTest(status=status):
                good, log, calls, _ = run(reply=response(http=status, ok=False))
                self.assertFalse(good)
                self.exactly_one_get_chat(calls)
                self.assertIn("http=" + category, log)
                self.assertIn("telegram_ok=false", log)
                self.assertIn("configured_id=not_checked", log)
                self.assertIn("outcome=getchat_http_unconfirmed", log)
                self.safe(log)
        good, log, calls, _ = run(reply=response(http=302, ok=True))
        self.assertFalse(good)
        self.exactly_one_get_chat(calls)
        self.assertIn("configured_id=not_checked", log)

    def test_response_exception_json_or_ok_flag_are_separate_categories(self):
        for reply, result in (
                (TimeoutError(TOKEN + " " + str(CONFIGURED)), "transport_or_response_exception"),
                (response(invalid_json=True), "response_json_invalid"),
                (response(ok=False), "telegram_ok_unconfirmed"),
                (response(ok=1), "telegram_ok_unconfirmed"),
                (response(result="PRIVATE_RESPONSE_SENTINEL"), "result_shape_invalid")):
            with self.subTest(result=result):
                good, log, calls, _ = run(reply=reply)
                self.assertFalse(good)
                self.exactly_one_get_chat(calls)
                self.assertIn("outcome=" + result, log)
                self.safe(log)

    def test_exact_integer_id_group_type_and_title_are_distinguished(self):
        base = {"id": CONFIGURED, "type": "group", "title": "PROP BUILDER"}
        for changes, field, outcome in (
                ({"id": OTHER}, "configured_id=different", "configured_id_unconfirmed"),
                ({"id": str(CONFIGURED)}, "configured_id=invalid_type", "configured_id_unconfirmed"),
                ({"id": True}, "configured_id=invalid_type", "configured_id_unconfirmed"),
                ({"id": None}, "configured_id=missing", "configured_id_unconfirmed"),
                ({"type": "channel"}, "type=channel", "group_type_unconfirmed"),
                ({"type": "private"}, "type=private", "group_type_unconfirmed"),
                ({"type": "PRIVATE_TYPE_SENTINEL"}, "type=other", "group_type_unconfirmed"),
                ({"title": "PRIVATE_TITLE_SENTINEL"}, "title=mismatch", "exact_title_unconfirmed"),
                ({"title": None}, "title=missing", "exact_title_unconfirmed")):
            with self.subTest(field=field):
                good, log, calls, _ = run(reply=response(result={**base, **changes}))
                self.assertFalse(good)
                self.exactly_one_get_chat(calls)
                self.assertIn(field, log)
                self.assertIn("outcome=" + outcome, log)
                self.safe(log)

    def test_title_normalization_is_diagnostic_only_never_accepts_variants(self):
        for title, same_len in (("PROP\u00a0BUILDER", "true"), ("PROP BUILDER ", "false"),
                                ("prop builder", "true")):
            with self.subTest(title=title):
                good, log, calls, _ = run(reply=response(result={
                    "id": CONFIGURED, "type": "supergroup", "title": title}))
                self.assertFalse(good)
                self.exactly_one_get_chat(calls)
                self.assertIn("title=mismatch", log)
                self.assertIn("title_normalized_equal=true", log)
                self.assertIn("title_len_equal=" + same_len, log)
                self.assertIn("outcome=exact_title_unconfirmed", log)
                self.safe(log)

    def test_migrate_hint_is_only_typed_presence_never_follows_destination(self):
        for migrate, present in ((THIRD, "true"), (str(THIRD), "false"),
                                 (True, "false"), (None, "false")):
            with self.subTest(present=present):
                good, log, calls, _ = run(reply=response(http=400, ok=False,
                    parameters={"migrate_to_chat_id": migrate}))
                self.assertFalse(good)
                self.exactly_one_get_chat(calls)
                self.assertIn("has_migrate_to=" + present, log)
                self.assertIn("outcome=getchat_http_unconfirmed", log)
                self.safe(log)

    def test_distinct_owner_expected_target_probed_once_not_unrelated_stats(self):
        good, log, calls, _ = run({**ENV, EXPECTED: str(THIRD)}, reply=[
            response(http=400, ok=False),
            response(result={"id": THIRD, "type": "supergroup", "title": "PROP BUILDER"}),
        ])
        self.assertFalse(good)
        self.assertEqual(len(calls), 2)
        self.assertEqual([call[1]["json"]["chat_id"] for call in calls], [CONFIGURED, THIRD])
        self.assertTrue(all(call[0].endswith("/getChat") and call[1]["allow_redirects"] is False
                            for call in calls))
        self.assertIn("stats_equals_expected=false", log)
        self.assertIn("builder_equals_expected=false", log)
        self.assertIn("target=configured http=http_400", log)
        self.assertIn("target=owner_expected http=2xx", log)
        self.assertIn("expected_id=equal", log)
        self.assertIn("requested_id=equal", log)
        self.assertIn("outcome=builder_group_preflight_confirmed", log)
        self.safe(log)

    def test_expected_can_equal_stats_but_only_explicit_expected_is_probed(self):
        good, log, calls, _ = run({**ENV, EXPECTED: str(OTHER)}, reply=[
            response(), response(result={"id": OTHER, "type": "supergroup", "title": "PROP BUILDER"}),
        ])
        self.assertFalse(good)
        self.assertEqual([call[1]["json"]["chat_id"] for call in calls], [CONFIGURED, OTHER])
        self.assertIn("stats_equals_expected=true", log)
        self.assertIn("outcome=owner_expected_id_mismatch", log)
        self.assertIn("target=owner_expected http=2xx", log)
        self.safe(log)

    def test_invalid_configured_route_can_probe_only_authorized_expected(self):
        good, log, calls, _ = run({**ENV, BUILDER: "PRIVATE_RESPONSE_SENTINEL"})
        self.assertFalse(good)
        self.exactly_one_get_chat(calls)  # this is the independently supplied expected ID
        self.assertIn("target=configured outcome=configured_route_unusable", log)
        self.assertIn("target=owner_expected http=2xx", log)
        self.safe(log)

    def test_missing_expected_is_not_inferred_and_malformed_is_unconfirmed(self):
        good, log, calls, _ = run({**ENV, EXPECTED: ""})
        self.assertTrue(good)
        self.exactly_one_get_chat(calls)
        self.assertIn("expected_format=missing", log)
        self.assertIn("expected_id=not_checked", log)
        good, log, calls, _ = run({**ENV, EXPECTED: "PRIVATE_RESPONSE_SENTINEL"})
        self.assertFalse(good)
        self.exactly_one_get_chat(calls)
        self.assertIn("outcome=owner_expected_id_invalid", log)
        self.safe(log)


if __name__ == "__main__":
    unittest.main()

