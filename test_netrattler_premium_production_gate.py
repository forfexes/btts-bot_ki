"""Fail-closed policy contract for NETRATTLER release workflow.

No Telegram API, no Supabase and no live data. Repository owner variables
are intentionally not read or mocked into true in this test.
"""
from pathlib import Path
import re
import unittest

WORKFLOW = Path(__file__).resolve().parent / ".github" / "workflows" / "btts_tips.yml"


def workflow_parts():
    raw = WORKFLOW.read_text(encoding="utf-8")
    if "\n  run-bot:\n" not in raw or "\n  owner-card-preflight:\n" not in raw:
        raise AssertionError("Independent QA and production jobs required")
    start = raw.index("\n  owner-card-preflight:\n")
    boundary = raw.index("\n  run-bot:\n", start)
    return raw, raw[start:boundary], raw[boundary:]


class ProductionReleaseGate(unittest.TestCase):
    def test_qa_available_without_credentials(self):
        raw, preflight, live = workflow_parts()
        self.assertNotIn("if: " + "$" + "{{ false }}", preflight)
        for empty in ('TELEGRAM_TOKEN: ""', 'TELEGRAM_CHAT_ID: ""',
                      'SUPABASE_URL: ""', 'SUPABASE_KEY: ""'):
            self.assertIn(empty, preflight)
        for filename in ("test_netrattler_premium_flexible_renderer.py",
                         "test_netrattler_premium_mobile_pages.py",
                         "test_netrattler_premium_mobile_telegram_plan.py",
                         "test_netrattler_premium_live_bridge.py"):
            self.assertIn(filename, preflight)
        self.assertIn("NETRATTLER_OWNER_CARD_QA_PASS", preflight)

    def test_publish_requires_qa_and_owner_approval(self):
        raw, preflight, live = workflow_parts()
        cond = next((line for line in live.splitlines()
                     if line.strip().startswith("if: ")), "")
        self.assertTrue(cond, "Production job must have an explicit if")
        self.assertIn("needs.owner-card-preflight.result == 'success'", cond)
        self.assertIn("vars.NETRATTLER_TG_PRODUCTION_APPROVED == 'true'", cond)
        self.assertIn("github.event_name == 'schedule'", cond)
        self.assertIn("github.event_name == 'workflow_dispatch'", cond)
        self.assertIn("inputs.publish_telegram == true", cond)
        self.assertIn("github.ref == 'refs/heads/main'", cond)
        self.assertIn("vars.NETRATTLER_TG_PRODUCTION_APPROVED == ''", cond)
        self.assertIn("needs.owner-card-preflight.outputs.repository_approved == 'true'", cond)
        self.assertIn("github.event_name == 'push' && needs.owner-card-preflight.outputs.explicit_send == 'true'", cond)
        self.assertIn("python netrattler_owner_release.py", preflight)
        self.assertIn("needs.owner-card-preflight.outputs.stadium_ready == 'true'", cond)
        self.assertIn("test_netrattler_stadium_portrait.py", preflight)
        self.assertIn("Validate strict stadium production route", live)
        self.assertIn("needs: [owner-card-preflight]", live)

    def test_explicit_owner_push_policy(self):
        from netrattler_owner_release import approved, explicit_send, RECORD, SEND_MARKER, SCOPE
        record = {"approved": True, "scope": SCOPE, "request_id": "2026-11-25-test"}
        args = {"event_name": "push", "ref": "refs/heads/main",
                "message": SEND_MARKER, "changed": [RECORD]}
        self.assertTrue(approved(record))
        self.assertTrue(explicit_send(record, **args))
        self.assertFalse(approved({**record, "approved": "true"}))
        self.assertFalse(explicit_send({**record, "approved": False}, **args))
        for overrides in ({"event_name": "schedule"}, {"ref": "refs/heads/qa"},
                          {"message": "ordinary change"}, {"changed": []},
                          {"changed": ["btts_bot.py"]}):
            self.assertFalse(explicit_send(record, **{**args, **overrides}))

    def test_manual_release_defaults_off(self):
        raw, _, live = workflow_parts()
        block = re.search(r"^      publish_telegram:\s*\n"
                          r"(?:^        .+\n){1,8}", raw, re.M)
        self.assertIsNotNone(block)
        self.assertRegex(block.group(0), r"default:\s*false")
        self.assertRegex(block.group(0), r"type:\s*boolean")
        self.assertIn("NETRATTLER_BLOCK_OVERPAINTED_MASTERS:", live)
        self.assertIn("NETRATTLER_ORIGINAL_ONLY:", live)

    def test_original_art_safety_tests_still_mandatory(self):
        raw, _, live = workflow_parts()
        self.assertIn("Mandatory offline premium-card sandbox hardtest before Telegram", live)
        self.assertIn("test_netrattler_original_templates.py", live)
        self.assertIn('NETRATTLER_ORIGINAL_ONLY:   "1"', live)
        self.assertIn('NETRATTLER_BLOCK_OVERPAINTED_MASTERS: "1"', live)


class ProductionTelegramRoutes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import ast

        # Execute production routes and report send functions without
        # importing the bot or accessing credentials and network clients.
        tree = ast.parse((WORKFLOW.parents[2] / "btts_bot.py").read_text(encoding="utf-8"))
        names = {"env", "_ntr_props_routes", "_ntr_explicit_stats_group_chat",
                 "_send_global_daily_stats_only_to_stats_group", "send_daily_report",
                 "_send_stat_insight_fallback"}
        nodes = [node for node in tree.body if (
            isinstance(node, ast.FunctionDef) and node.name in names
        ) or (
            isinstance(node, ast.Assign) and any(
                isinstance(dst, ast.Name) and dst.id == "TELEGRAM_GROUPS" for dst in node.targets
            )
        )]
        assert len(nodes) == len(names) + 1
        cls.code = compile(ast.Module(body=nodes, type_ignores=[]), "<production routes>", "exec")

    def production(self, **routes):
        from datetime import datetime, timedelta, timezone
        from types import SimpleNamespace

        calls = []
        values = {"NETRATTLER_ORIGINAL_ONLY": "1", **routes}
        today = datetime.now(timezone.utc).date().isoformat()
        response = SimpleNamespace(ok=True, json=lambda: [{"date": today, "status": "win"}])
        def exact_report_transport(message, chat, *, exact_target):
            self.assertIs(exact_target, True)
            calls.append(chat)
            return 101

        ns = {
            "os": SimpleNamespace(getenv=lambda k, default="": values.get(k, default)),
            "TELEGRAM_CHAT_ID": "main",
            "SUPABASE_URL": "not-used",
            "SUPABASE_KEY": "not-used",
            "requests": SimpleNamespace(get=lambda *_a, **_kw: response),
            "datetime": datetime, "timedelta": timedelta, "timezone": timezone,
            "_daily_report_line": lambda *_: "",
            "_ntr_calc_stats_from_rows": lambda *_: {"w": 1, "settled": 1},
            "_auto_void_old_pending": lambda: None,
            "_claim_daily_send": lambda *_: True,
            "log": lambda *_: None,
            "send_telegram": lambda message, chat: calls.append(chat) or 101,
            "_ntr_send_telegram_impl": exact_report_transport,
        }
        exec(self.code, ns)
        return ns, calls

    def test_explicit_builder_does_not_receive_standalone_props(self):
        ns, _ = self.production(TELEGRAM_GROUP_BUILDER=" -101 ", TELEGRAM_GROUP_STATS="-301")
        self.assertEqual(ns["TELEGRAM_GROUPS"]["builder"], "-101")
        self.assertEqual(ns["TELEGRAM_GROUPS"]["props"], "")
        self.assertEqual(ns["TELEGRAM_GROUPS"]["advanced_props"], "")

    def test_explicit_props_does_not_receive_builder_and_no_stats_fallback(self):
        ns, _ = self.production(TELEGRAM_GROUP_PLAYER_PROPS="-201", TELEGRAM_GROUP_STATS="-301")
        self.assertEqual(ns["TELEGRAM_GROUPS"]["builder"], "")
        self.assertEqual(ns["TELEGRAM_GROUPS"]["props"], "-201")
        self.assertEqual(ns["TELEGRAM_GROUPS"]["advanced_props"], "-201")
        ns, _ = self.production(TELEGRAM_GROUP_STATS="-301")
        for family in ("builder", "props", "advanced_props"):
            self.assertEqual(ns["TELEGRAM_GROUPS"][family], "")

    def test_both_report_entrypoints_block_builder_or_props_collision(self):
        for route in ("TELEGRAM_GROUP_BUILDER", "TELEGRAM_GROUP_PLAYER_PROPS"):
            with self.subTest(route=route):
                ns, calls = self.production(TELEGRAM_GROUP_STATS="-101", **{route: "-101"})
                ns["_send_global_daily_stats_only_to_stats_group"]("global report")
                self.assertIsNone(ns["send_daily_report"]())
                self.assertEqual(calls, [])

    def test_reports_keep_explicit_separate_stats_and_do_not_use_main(self):
        ns, calls = self.production(TELEGRAM_GROUP_STATS="-301", TELEGRAM_GROUP_BUILDER="-101",
                                    TELEGRAM_GROUP_PLAYER_PROPS="-201")
        ns["_send_global_daily_stats_only_to_stats_group"]("global report")
        self.assertTrue(ns["send_daily_report"]())
        self.assertEqual(calls, ["-301", "-301"])
        ns, calls = self.production(TELEGRAM_GROUP_BUILDER="-101")
        ns["_send_global_daily_stats_only_to_stats_group"]("global report")
        self.assertIsNone(ns["send_daily_report"]())
        self.assertEqual(calls, [])

    def test_original_only_never_sends_plain_text_builder_fallback(self):
        ns, calls = self.production(TELEGRAM_GROUP_STATS="-301", TELEGRAM_GROUP_BUILDER="-101")
        ns["_send_stat_insight_fallback"]("Home vs Away", [])
        self.assertEqual(calls, [])

    def test_legacy_mode_preserves_previous_props_routes(self):
        ns, _ = self.production(NETRATTLER_ORIGINAL_ONLY="0", TELEGRAM_GROUP_STATS="-301",
                                TELEGRAM_GROUP_PLAYER_PROPS="-201")
        self.assertEqual(ns["TELEGRAM_GROUPS"]["props"], "-201")
        self.assertEqual(ns["TELEGRAM_GROUPS"]["builder"], "-201")


    def test_builder_photo_provenance_diagnostic_preserves_exact_dispatch(self):
        import ast
        import json
        import os
        import sys
        from types import ModuleType, SimpleNamespace
        from unittest.mock import patch

        root = WORKFLOW.parents[2]

        def actual(filename, functions):
            nodes = ast.parse((root / filename).read_text(encoding="utf-8")).body
            module = ModuleType(filename.removesuffix(".py"))
            module.json = json
            exec(compile(ast.Module(body=[n for n in nodes
                if isinstance(n, ast.FunctionDef) and n.name in functions],
                type_ignores=[]), filename, "exec"), module.__dict__)
            return module

        card = actual("netrattler_builder_cards.py", {"send_builder_card"})
        dispatcher = actual("netrattler_candidate_dispatch.py",
                            {"_asset_name", "_asset_native_id", "log_multi_asset_failure"})
        real_log = dispatcher.log_multi_asset_failure

        def module(name, **attrs):
            obj = ModuleType(name)
            obj.__dict__.update(attrs)
            return obj

        base = dict(home="QA Home", away="QA Away", player_name="QA Athlete",
                    player_team="QA Home", fixture_id="123", player_id="456",
                    player_team_id="10", quote_id="https://private.test/secret")
        for family in ("builder", "cross_mix"):
            for source, changes, expected, logger_error in (
                ("", {}, True, False),
                ("", {"player_name": "https://private.test/secret"}, True, False),
                ("", {"player_id": "https://private.test/secret"}, False, False),
                ("", {"fixture_id": "0"}, False, False),
                ("", {"player_team_id": True}, False, False),
                ("confirmed-source", {}, False, False),
                ("", {}, False, True),
            ):
                with self.subTest(family=family, source=source, changes=changes,
                                  logger_error=logger_error):
                    events, calls = [], []
                    row = dict(base, **changes)
                    pick = SimpleNamespace(legs=[SimpleNamespace(
                        confirmed_starter=True, player_photo_source=source)])
                    record = {"category": family, "legs": [row]}
                    def dispatch(cards, token, chat, category, candidate, log):
                        calls.append((chat, category, candidate))
                        if not candidate["legs"][0]["player_photo_source"]:
                            raise ValueError("Verified player identity, photo provenance and starting XI required · fehlt: player_photo_source")
                        return 123
                    def emit(*args):
                        if logger_error:
                            raise RuntimeError("not a delivery gate")
                        real_log(*args)
                    dispatcher.dispatch = dispatch
                    dispatcher.log_multi_asset_failure = emit
                    mocks = {
                        "netrattler_stats_match_cards": module("netrattler_stats_match_cards",
                            _badge_bytes=None, _player_photo=None),
                        "netrattler_candidate_dispatch": dispatcher,
                        "netrattler_premium_live_bridge": module("netrattler_premium_live_bridge",
                            builder_candidate_record=lambda *a, **k: record),
                        "netrattler_visual_gate": module("netrattler_visual_gate",
                            validate_builder=lambda pick: (pick, [])),
                    }
                    with patch.dict(sys.modules, mocks), patch.dict(os.environ,
                            {"NETRATTLER_ORIGINAL_ONLY": "1"}):
                        result = card.send_builder_card("fake", "-100", pick, events.append,
                            cross_chat="-200", with_receipt=True)
                    target = "-100" if family == "builder" else "-200"
                    if source:
                        self.assertEqual(result, {"ok": True, "result": {
                            "message_id": 123, "chat": {"id": target}}})
                        self.assertTrue(pick.formula_only)
                    else:
                        self.assertIsNone(result)
                        self.assertFalse(hasattr(pick, "formula_only"))
                        self.assertEqual(events.pop(), "BUILDER_CARD_DEFERRED: Verified player identity, photo provenance and starting XI required · fehlt: player_photo_source")
                    self.assertEqual(calls, [(target, family, record)])
                    self.assertEqual(row["player_photo_source"], source)
                    self.assertIs(row["confirmed_starter"], True)
                    if not expected:
                        self.assertEqual(events, [])
                    else:
                        self.assertEqual(len(events), 1)
                        self.assertNotIn("https://", events[0])
                        actual_data = json.loads(events[0].split(" ", 1)[1])
                        expected_data = {k: base[k] for k in ("home", "away", "fixture_id",
                            "player_team", "player_id", "player_team_id")}
                        if not changes:
                            expected_data["player_name"] = base["player_name"]
                        expected_data.update(family=family, asset="player",
                                             failure_class="missing_photo_provenance")
                        self.assertEqual(actual_data, expected_data)

    def test_builder_cards_route_by_verified_family_and_return_exact_receipt(self):
        import ast
        import os
        import sys
        from types import ModuleType, SimpleNamespace
        from unittest.mock import patch
        from datetime import datetime, timezone
        from netrattler_builder_engine import select_builder_window_cohort

        class FixedClock(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2030, 1, 1, 15, 52, tzinfo=timezone.utc).astimezone(tz)

        root = WORKFLOW.parents[2]
        def parse(filename):
            return ast.parse((root / filename).read_text(encoding="utf-8"))

        runner = next(node for node in ast.walk(parse("btts_bot.py"))
                      if isinstance(node, ast.If) and
                      ast.unparse(node.test) == "len(_builder_prop_pool) >= 2")
        code = compile(ast.Module(body=[runner], type_ignores=[]), "<production dispatcher>", "exec")
        card = next(node for node in parse("netrattler_builder_cards.py").body
                    if isinstance(node, ast.FunctionDef) and node.name == "send_builder_card")
        card_module = ModuleType("netrattler_builder_cards")
        exec(compile(ast.Module(body=[card], type_ignores=[]), "<card dispatcher>", "exec"),
             card_module.__dict__)
        def run(builder_chat, combo_chat, *, transport_ok=True, pool_size=5, next_day=False):
            ns, text_calls = self.production(TELEGRAM_GROUP_BUILDER=builder_chat,
                                             TELEGRAM_GROUP_PLAYER_PROPS=builder_chat,
                                             TELEGRAM_GROUP_COMBOS=combo_chat)
            calls, receipts, engine_calls = [], [], []
            def fake_engine(**kwargs):
                engine_calls.append(kwargs["raw_props"])
                self.assertEqual(kwargs["match_date"], "2030-01-02" if next_day else "2030-01-01")
                if next_day:
                    self.assertEqual(kwargs["raw_props"], ns["_builder_prop_pool"])
                    self.assertTrue(all(a is b for a, b in zip(kwargs["raw_props"], ns["_builder_prop_pool"])))
                else:
                    self.assertIs(kwargs["raw_props"], ns["_builder_prop_pool"])
                self.assertEqual(len(kwargs["raw_props"]), pool_size)
                if pool_size == 2:
                    self.assertEqual([r["quote_id"] for r in kwargs["raw_props"]], ["quote-0", "quote-1"])
                    self.assertTrue(all(r["odds_observed"] is True and r["quote_observed"] is True
                                        and r["fixture_id"] == "123" for r in kwargs["raw_props"]))
                families = (("LIBRARY CROSS MIX", "cross_mix"), ("LIBRARY CROSS MATCH", "cross_mix"),
                            ("NATE ALT-LINE 5L", "builder"))
                if next_day:
                    families = (("PLAYER PROP ALTERNATE", "builder"),)
                for style, category in families:
                    pick = SimpleNamespace(legs=[object()] * 5, style=style, category=category)
                    result = kwargs["send_pick"](pick, "")
                    if result:
                        receipts.append(result["result"])
                        self.assertTrue(pick.formula_only)
                        self.assertTrue(pick.estimated_odds)
                return len(receipts), []
            def dispatch(cards, token, chat, category, record, log):
                calls.append((chat, category))
                return len(calls) if transport_ok else None
            def module(name, **attrs):
                obj = ModuleType(name)
                for key, value in attrs.items():
                    setattr(obj, key, value)
                return obj
            mocks = {
                "netrattler_builder_cards": card_module,
                "netrattler_stats_match_cards": module("netrattler_stats_match_cards",
                                                       _badge_bytes=None, _player_photo=None),
                "netrattler_candidate_dispatch": module("netrattler_candidate_dispatch", dispatch=dispatch),
                "netrattler_premium_live_bridge": module("netrattler_premium_live_bridge",
                    builder_candidate_record=lambda pick, **_: {"category": pick.category,
                                                                "legs": [{} for _ in pick.legs]}),
                "netrattler_visual_gate": module("netrattler_visual_gate",
                    validate_builder=lambda pick: (pick, []), builder_leg_filter=lambda *_: None),
                "netrattler_builder_engine": module("netrattler_builder_engine",
                    select_builder_window_cohort=select_builder_window_cohort),
                "netrattler_model_builders": module("netrattler_model_builders"),
            }
            # Receipt-shaped fixtures: no real bookmaker access or delivery.
            pool = [dict(player=f"Player {i}", team="Home", match="Home vs Away",
                         category="shots", market="Player shots 1+", line=1, odds=1.6,
                         fixture_provider="apifootball", fixture_id="123", home_id="10", away_id="20",
                         player_id=str(100+i), player_team_id="10", quote_id=f"quote-{i}",
                         source="kambi_ub", quote_observed=True, odds_observed=True, price_estimated=False,
                         kickoff="2030-01-02T08:40:00Z" if next_day else "2030-01-01T20:00:00Z",
                         quote_observed_at="2030-01-01T15:50:00Z",
                         hit_rate=80, games=15) for i in range(pool_size)]
            ns.update(_builder_prop_pool=pool, TELEGRAM_TOKEN="mock", target_date="2030-01-01",
                      _builder_contexts=[], run_builder_engine=fake_engine, datetime=FixedClock,
                      _win_start_utc=datetime(2030, 1, 1, 19, tzinfo=timezone.utc),
                      _win_end_utc=datetime(2030, 1, 2, 11, tzinfo=timezone.utc))
            with patch.dict(sys.modules, mocks), patch.dict(os.environ, {"NETRATTLER_ORIGINAL_ONLY": "1"}):
                exec(code, ns)
            self.assertEqual(text_calls, [])
            self.assertEqual(len(engine_calls), int(pool_size >= 2 and bool(builder_chat or combo_chat)))
            self.assertEqual([x["chat"]["id"] for x in receipts],
                             [x[0] for x in calls] if transport_ok else [])
            return calls

        self.assertEqual(run("-101", "-201"),
                         [("-201", "cross_mix"), ("-201", "cross_mix"), ("-101", "builder")])
        self.assertEqual(run("-101", ""), [("-101", "builder")])
        self.assertEqual(run("-101", "-101"), [("-101", "builder")])
        self.assertEqual(run("", "-201"), [("-201", "cross_mix"), ("-201", "cross_mix")])
        self.assertEqual(run("", ""), [])
        self.assertEqual(run("-101", "-201", pool_size=2),
                         [("-201", "cross_mix"), ("-201", "cross_mix"), ("-101", "builder")])
        self.assertEqual(run("-101", "-201", pool_size=2, next_day=True), [("-101", "builder")])
        self.assertEqual(run("-101", "-201", pool_size=1), [])
        self.assertEqual(run("-101", "-201", pool_size=0), [])
        self.assertEqual(run("-101", "-201", transport_ok=False),
                         [("-201", "cross_mix"), ("-201", "cross_mix"), ("-101", "builder")])


    def test_two_exact_player_quotes_are_existing_builder_family(self):
        from netrattler_builder_engine import PropLeg, _alternate_real_prop_builders
        from unittest.mock import patch
        rows = [PropLeg(f"Player {i}", "Home", "Home vs Away", "Example League",
            "shots 1+", "shots", 1.0, 1.60, 0.72, "pinnacle", quality=0.8, edge=15,
            fixture_id="123", home_id="10", away_id="20", player_id=str(100+i),
            player_team_id="10", quote_id=f"quote-{i}", odds_observed=True,
            quote_observed_at="2030-01-01T15:50:00Z", kickoff="2030-01-01T20:00:00Z",
            games=15, hit_rate=80)
            for i in range(2)]
        # Existing family accepts a valid two-leg pair; no policy or source change.
        with patch.dict("os.environ", {}, clear=True):
            picks = _alternate_real_prop_builders(rows, "2030-01-01")
            self.assertEqual(_alternate_real_prop_builders(rows[:1], "2030-01-01"), [])
            self.assertEqual(_alternate_real_prop_builders([], "2030-01-01"), [])
        self.assertEqual(len(picks), 1)
        self.assertEqual(picks[0].leg_count, 2)
        self.assertEqual({leg.quote_id for leg in picks[0].legs}, {"quote-0", "quote-1"})


if __name__ == "__main__":
    unittest.main()
