"""Offline Telegram receipt checks through the production group-report entry point."""
import ast
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


def report_namespace(routes, responses, *, send_empty=True):
    source = Path(__file__).with_name("btts_bot.py").read_text(encoding="utf-8")
    names = {"_send_daily_auswertung_to_all_groups", "_ntr_send_telegram_impl", "send_telegram"}
    functions = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.FunctionDef) and node.name in names:
            functions[node.name] = node  # production's last active definition
    messages = []
    post = Mock(side_effect=responses)
    def transmit(url, *, json, timeout):
        return post(url, json=dict(json), timeout=timeout)
    reports = {
        "TELEGRAM_TOKEN": "SANDBOX", "TELEGRAM_CHAT_ID": "-100",
        "TELEGRAM_GROUPS": routes, "requests": SimpleNamespace(post=transmit),
        "_LAST_TELEGRAM_SEND": {}, "_TELEGRAM_CHAT_LAST_SENT_AT": {},
        "_ntr_telegram_rate_wait": lambda *args: None,
        "_get_market_stats_from_supabase": lambda *args: None,
        "_ntr_enhance_message_with_stats": lambda text, *args: text,
        "_ntr_strip_duplicate_group_footer": lambda text: text,
        "env": lambda key, default: ("1" if send_empty else "0") if key == "SEND_EMPTY_PERFORMANCE_CARDS" else default,
        "log": lambda text, level="INFO": messages.append((text, level)),
        "os": SimpleNamespace(getenv=lambda key, default: default),
        "json": json,
    }
    exec(compile(ast.Module(body=list(functions.values()), type_ignores=[]),
                 "btts_bot.py", "exec"), reports)
    return reports["_send_daily_auswertung_to_all_groups"], messages, post


def telegram(message_id, chat_id=-101, *, ok=True, status=200, description="sandbox response"):
    result = {"message_id": message_id}
    if chat_id is not None:
        result["chat"] = {"id": chat_id}
    return SimpleNamespace(ok=status < 300, status_code=status, text=description,
                           json=lambda: {"ok": ok, "result": result, "description": description})


class GroupReceiptTests(unittest.TestCase):
    def test_confirmed_only_for_positive_integer_and_exact_chat(self):
        for response, accepted in [(telegram(31), True), (telegram(None), False),
                                   (telegram(False), False), (telegram(True), False),
                                   (telegram(0), False), (telegram(-31), False),
                                   (telegram("31"), False), (telegram(31, -200), False),
                                   (telegram(31, None), False), (telegram(31, ok=False), False),
                                   (telegram(None, ok=False, status=404), False)]:
            with self.subTest(response=response, accepted=accepted):
                report, messages, post = report_namespace({"btts": "-101"}, [response])
                report()
                self.assertEqual(post.call_count, 1)
                self.assertIn(("Gruppen-Auswertung route=btts status=" +
                               ("confirmed" if accepted else "unconfirmed"),
                               "INFO" if accepted else "WARN"), messages)
                self.assertEqual(messages[-1],
                    (f"Gruppen-Auswertung bestätigt: {int(accepted)}/1 Gruppen",
                     "INFO" if accepted else "WARN"))

    def test_mixed_success_and_failure_alias_is_not_retried(self):
        report, messages, post = report_namespace(
            {"btts": "-101", "btts_ht": "-102", "over15_ht": -102},
            [telegram(123), telegram(None, -102, ok=False, status=404)])
        report()
        self.assertEqual(post.call_count, 2)
        self.assertIn(("Gruppen-Auswertung route=btts_ht status=unconfirmed", "WARN"), messages)
        self.assertIn(("Gruppen-Auswertung route=over15_ht status=skipped_alias", "INFO"), messages)
        self.assertEqual(messages[-1], ("Gruppen-Auswertung bestätigt: 1/2 Gruppen", "WARN"))

    def test_http400_never_redirects_or_retries_even_for_malformed_html(self):
        for description in ("Bad Request: chat not found",
                            "Bad Request: can't parse entities: malformed HTML"):
            with self.subTest(description=description):
                report, messages, post = report_namespace({"btts": "-101"},
                    [telegram(None, None, ok=False, status=400, description=description),
                     telegram(123, -100)])
                report()
                self.assertEqual(post.call_count, 1)
                self.assertEqual(post.call_args.kwargs["json"]["chat_id"], "-101")
                self.assertIn(("Gruppen-Auswertung route=btts status=unconfirmed", "WARN"), messages)
                self.assertEqual(messages[-1], ("Gruppen-Auswertung bestätigt: 0/1 Gruppen", "WARN"))
                logged = "\n".join(message for message, _ in messages)
                self.assertNotIn(description, logged)
                self.assertNotIn("-101", logged)
                self.assertNotIn("-100", logged)
                self.assertNotIn("sandbox response", logged)
                self.assertNotIn("fallback", logged)

    def test_http_failures_and_ambiguous_exception_do_not_retry(self):
        for response in (*[telegram(None, None, ok=False, status=status)
                           for status in (403, 422, 429, 500)],
                         TimeoutError("private-target-SENTINEL")):
            with self.subTest(response=response):
                report, messages, post = report_namespace({"over25": "-101"},
                    [response, telegram(31)])
                report()
                self.assertEqual(post.call_count, 1)
                self.assertIn(("Gruppen-Auswertung route=over25 status=unconfirmed", "WARN"), messages)
                self.assertNotIn("private-target-SENTINEL", "\n".join(message for message, _ in messages))

    def test_nine_logical_markets_seven_distinct_routes_one_rejection(self):
        routes = {"btts":"-101", "over25":"-102", "combo":"-103", "btts_ht":"-104",
                  "over15_ht":-104, "corners":"-105", "builder":"-106",
                  "props":-106, "scorer":"-107"}
        responses = [telegram(31, -101), telegram(32, -102), telegram(33, -103),
                     telegram(34, -104), telegram(35, -105),
                     telegram(None, None, ok=False, status=400, description="PRIVATE_RAW_ERROR"),
                     telegram(37, -107)]
        report, messages, post = report_namespace(routes, responses)
        report()
        self.assertEqual(post.call_count, 7)
        self.assertEqual([call.kwargs["json"]["chat_id"] for call in post.call_args_list],
                         ["-101", "-102", "-103", "-104", "-105", "-106", "-107"])
        self.assertIn(("Gruppen-Auswertung route=over15_ht status=skipped_alias", "INFO"), messages)
        self.assertIn(("Gruppen-Auswertung route=props status=skipped_alias", "INFO"), messages)
        self.assertIn(("Gruppen-Auswertung route=builder status=unconfirmed", "WARN"), messages)
        self.assertIn(("Gruppen-Auswertung route=scorer status=confirmed", "INFO"), messages)
        self.assertEqual(messages[-1], ("Gruppen-Auswertung bestätigt: 6/7 Gruppen", "WARN"))
        logged = "\n".join(message for message, _ in messages)
        for private in ["-100", "-101", "-102", "-103", "-104", "-105", "-106", "-107", "PRIVATE_RAW_ERROR"]:
            self.assertNotIn(private, logged)

    def test_skipped_routes_are_reported_without_sends(self):
        report, messages, post = report_namespace({"btts": "-101"}, [], send_empty=False)
        report()
        self.assertEqual(post.call_count, 0)
        self.assertIn(("Gruppen-Auswertung route=btts status=skipped_insufficient_stats", "INFO"), messages)
        self.assertIn(("Gruppen-Auswertung route=over25 status=skipped_missing", "INFO"), messages)
        self.assertFalse(any("Gruppen-Auswertung bestätigt:" in message for message, _ in messages))


if __name__ == "__main__":
    unittest.main()

