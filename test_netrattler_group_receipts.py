"""Offline Telegram receipt checks through the production group-report entry point."""
import ast
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


def report_namespace(routes, responses):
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
        "env": lambda key, default: "1" if key == "SEND_EMPTY_PERFORMANCE_CARDS" else default,
        "log": lambda text, level="INFO": messages.append((text, level)),
        "os": SimpleNamespace(getenv=lambda key, default: default),
        "json": json,
    }
    exec(compile(ast.Module(body=list(functions.values()), type_ignores=[]),
                 "btts_bot.py", "exec"), reports)
    return reports["_send_daily_auswertung_to_all_groups"], messages, post


def telegram(message_id, chat_id=-101, *, ok=True, status=200):
    result = {"message_id": message_id}
    if chat_id is not None:
        result["chat"] = {"id": chat_id}
    return SimpleNamespace(ok=status < 300, status_code=status, text="sandbox response",
                           json=lambda: {"ok": ok, "result": result})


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
                self.assertEqual(messages[-1],
                    (f"Gruppen-Auswertung bestätigt: {int(accepted)}/1 Gruppen",
                     "INFO" if accepted else "WARN"))

    def test_mixed_success_and_failure_alias_is_not_retried(self):
        report, messages, post = report_namespace(
            {"btts": "-101", "btts_ht": "-102", "over15_ht": -102},
            [telegram(123), telegram(None, -102, ok=False, status=404)])
        report()
        self.assertEqual(post.call_count, 2)
        self.assertEqual(messages[-1], ("Gruppen-Auswertung bestätigt: 1/2 Gruppen", "WARN"))

    def test_main_fallback_is_not_delivery_to_the_intended_group(self):
        report, messages, post = report_namespace({"btts": "-101"},
            [telegram(None, None, ok=False, status=400), telegram(123, -100)])
        report()
        self.assertEqual(post.call_count, 2)
        self.assertEqual([call.kwargs["json"]["chat_id"] for call in post.call_args_list],
                         ["-101", "-100"])
        self.assertEqual(messages[-1], ("Gruppen-Auswertung bestätigt: 0/1 Gruppen", "WARN"))


if __name__ == "__main__":
    unittest.main()

