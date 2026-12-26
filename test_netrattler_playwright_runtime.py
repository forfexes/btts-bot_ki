#!/usr/bin/env python3
"""Regression: Chromium remains bounded, and ESPN 400 cannot corrupt fixtures."""
import unittest
import ast
from pathlib import Path
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

import netrattler_playwright_runtime as runtime


class BrowserRuntimeTests(unittest.TestCase):
    def make_bot(self, response):
        get = Mock(return_value=response)
        bot = SimpleNamespace(
            ESPN_LEAGUE_IDS={"Premier League": ("soccer", "eng.1"),
                             "Saudi Pro League": ("soccer", "sau.1")},
            ESPN_CACHE={},
            _AF_BULK_FIXTURES={"Saudi Pro League": [
                {"home": "Saudi A", "away": "Saudi B", "source": "api_football"}]},
            requests=SimpleNamespace(get=get), get_local_time=lambda x: "local",
            log=Mock(),
            scrape_with_playwright=Mock(return_value="<html>ok</html>"),
            fetch_espn_fixtures=lambda *args: ["old"],
        )
        return bot, get

    def test_espn_400_does_not_start_browser_or_parse_error_json(self):
        response = SimpleNamespace(ok=False, status_code=400, json=Mock(side_effect=AssertionError("must not parse 400")))
        bot, get = self.make_bot(response)
        runtime.install(bot)
        result = bot.fetch_espn_fixtures("Saudi Pro League", "2026-10-16")
        self.assertEqual(result[0]["source"], "api_football")
        self.assertEqual(bot.fetch_espn_fixtures("Saudi Pro League", "2026-10-16"), result)
        self.assertEqual(get.call_count, 1)
        response.json.assert_not_called()
        bot.scrape_with_playwright._ntr_browser_stats["used"] == 0

    def test_espn_valid_json_keeps_future_match_with_correct_teams(self):
        future = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
        event = {
            "id": "33", "date": future,
            "competitions": [{"status": {"type": {"name": "STATUS_SCHEDULED"}},
                              "competitors": [
                                  {"homeAway": "away", "team": {"displayName": "Chelsea", "id": "8"}},
                                  {"homeAway": "home", "team": {"displayName": "Arsenal", "id": "1"}},
                              ]}],
        }
        response = SimpleNamespace(ok=True, status_code=200, json=lambda: {"events": [event]})
        bot, get = self.make_bot(response)
        runtime.install(bot)
        out = bot.fetch_espn_fixtures("Premier League", future[:10])
        self.assertEqual(len(out), 1)
        self.assertEqual((out[0]["home"], out[0]["away"]), ("Arsenal", "Chelsea"))
        self.assertEqual(out[0]["source"], "espn")
        self.assertEqual(get.call_count, 1)

    def test_espn_filters_finished_and_past_without_browser(self):
        past = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
        event = {"id": "33", "date": past, "competitions": [
            {"status": {"type": {"name": "STATUS_FINAL"}}, "competitors": [
                {"homeAway": "home", "team": {"displayName": "Arsenal"}},
                {"homeAway": "away", "team": {"displayName": "Chelsea"}},
            ]}]}
        bot, _ = self.make_bot(SimpleNamespace(ok=True, status_code=200,
                                               json=lambda: {"events": [event]}))
        runtime.install(bot)
        self.assertEqual(bot.fetch_espn_fixtures("Premier League", past[:10]), [])

    def test_browser_is_enabled_and_limited_to_two_public_pages(self):
        bot, _ = self.make_bot(SimpleNamespace(ok=False, status_code=400))
        original = bot.scrape_with_playwright
        with (patch.dict("os.environ", {"NETRATTLER_PLAYWRIGHT_ENABLED": "true",
                                       "NETRATTLER_PLAYWRIGHT_MAX_PAGES": "2",
                                       "NETRATTLER_PLAYWRIGHT_BUDGET_SEC": "30"}),
              patch.object(runtime.importlib.util, "find_spec", return_value=object())):
            runtime.install(bot)
        self.assertTrue(bot.PLAYWRIGHT_AVAILABLE)
        self.assertEqual(bot.scrape_with_playwright("https://example.org/one"), "<html>ok</html>")
        self.assertEqual(bot.scrape_with_playwright("https://example.org/two"), "<html>ok</html>")
        self.assertIsNone(bot.scrape_with_playwright("https://example.org/three"))
        self.assertIsNone(bot.scrape_with_playwright("file:///etc/passwd"))
        self.assertEqual(original.call_count, 2)
        self.assertEqual(original.call_args.kwargs["timeout"], 8000)
        self.assertEqual(bot.log.call_count, 1)
        # Only hosts and outcomes are logged, never page paths or query tokens.
        summary = bot.log.call_args.args[0]
        self.assertIn("hosts=example.org:2", summary)
        self.assertIn("nonempty_html=2 empty=0; parsed_rows=unknown", summary)
        self.assertNotIn("/one", summary)
        self.assertNotIn("/two", summary)
        runtime.install(bot)
        self.assertEqual(original.call_count, 2)

    def test_browser_budget_telemetry_tracks_empty_without_leaking_urls(self):
        bot, _ = self.make_bot(SimpleNamespace(ok=False, status_code=400))
        bot.scrape_with_playwright = Mock(side_effect=[None, "<html>ok</html>"])
        with (patch.dict("os.environ", {
                "NETRATTLER_PLAYWRIGHT_ENABLED": "true",
                "NETRATTLER_PLAYWRIGHT_MAX_PAGES": "2",
                "NETRATTLER_PLAYWRIGHT_BUDGET_SEC": "30"}),
              patch.object(runtime.importlib.util, "find_spec", return_value=object())):
            runtime.install(bot)
        secret_url = "https://sports.example.org/public?q=private"
        self.assertIsNone(bot.scrape_with_playwright(secret_url))
        self.assertIsNotNone(bot.scrape_with_playwright("https://stats.example.org/"))
        self.assertIsNone(bot.scrape_with_playwright("https://elsewhere.example/"))
        msg = bot.log.call_args.args[0]
        self.assertIn("sports.example.org:1", msg)
        self.assertIn("stats.example.org:1", msg)
        self.assertIn("nonempty_html=1 empty=1; parsed_rows=unknown", msg)
        self.assertNotIn("q=private", msg)
        self.assertNotIn("/public", msg)


    def test_fbref_failed_advanced_stats_circuits_across_leagues(self):
        """Two failing leagues cannot trigger repeated blocked source attempts."""
        bot, _ = self.make_bot(SimpleNamespace(ok=False, status_code=403))
        class AdvancedPropsManager:
            _requests = 0
            def scrape_fbref_advanced_stats(self, league):
                AdvancedPropsManager._requests += 1
                return {}
        bot.AdvancedPropsManager = AdvancedPropsManager
        with patch.dict("os.environ", {"NETRATTLER_FBREF_MAX_FAILED_LEAGUES": "2"}):
            runtime.install(bot)
        obj = AdvancedPropsManager()
        self.assertEqual(obj.scrape_fbref_advanced_stats("Bundesliga"), {})
        self.assertEqual(obj.scrape_fbref_advanced_stats("Serie A"), {})
        self.assertEqual(obj.scrape_fbref_advanced_stats("La Liga"), {})
        self.assertEqual(AdvancedPropsManager._requests, 2)
        self.assertEqual(bot.log.call_count, 1)
        runtime.install(bot)
        self.assertEqual(obj.scrape_fbref_advanced_stats("Ligue 1"), {})
        self.assertEqual(AdvancedPropsManager._requests, 2)

    def test_fbref_browser_not_used_after_upstream_access_denial(self):
        bot, _ = self.make_bot(SimpleNamespace(ok=False, status_code=403))
        original = bot.scrape_with_playwright
        with (patch.dict("os.environ", {
                "NETRATTLER_PLAYWRIGHT_ENABLED": "true",
                "NETRATTLER_PLAYWRIGHT_MAX_PAGES": "4"}),
              patch.object(runtime.importlib.util, "find_spec", return_value=object())):
            runtime.install(bot)
        self.assertIsNone(bot.scrape_with_playwright("https://fbref.com/en/comps/9/"))
        self.assertIsNone(bot.scrape_with_playwright("https://www.fbref.com/en/comps/9/"))
        self.assertEqual(original.call_count, 0)
        self.assertEqual(bot.scrape_with_playwright._ntr_browser_stats["used"], 0)
        # Valid publicly accessible sites remain eligible.
        self.assertEqual(bot.scrape_with_playwright("https://example.org/"), "<html>ok</html>")
        self.assertEqual(original.call_count, 1)

    def test_valid_fbref_advanced_source_does_not_trip_circuit(self):
        bot, _ = self.make_bot(SimpleNamespace(ok=False, status_code=403))
        class AdvancedPropsManager:
            _requests = 0
            def scrape_fbref_advanced_stats(self, league):
                AdvancedPropsManager._requests += 1
                if AdvancedPropsManager._requests % 2 == 0:
                    return {"Player": {"shots_per90": 2.0}}
                return {}
        bot.AdvancedPropsManager = AdvancedPropsManager
        runtime.install(bot)
        obj = AdvancedPropsManager()
        self.assertEqual(obj.scrape_fbref_advanced_stats("Bundesliga"), {})
        self.assertIn("Player", obj.scrape_fbref_advanced_stats("Serie A"))
        self.assertEqual(obj.scrape_fbref_advanced_stats("La Liga"), {})
        self.assertIn("Player", obj.scrape_fbref_advanced_stats("Ligue 1"))
        self.assertEqual(AdvancedPropsManager._requests, 4)
        bot.log.assert_not_called()

    def test_known_disabled_sofascore_never_launches_browser(self):
        bot, _ = self.make_bot(SimpleNamespace(ok=False, status_code=403))
        original = bot.scrape_with_playwright
        with (patch.dict("os.environ", {"NETRATTLER_PLAYWRIGHT_ENABLED": "true"}),
              patch.object(runtime.importlib.util, "find_spec", return_value=object())):
            runtime.install(bot)
        for url in ("https://sofascore.com/", "https://api.sofascore.com/",
                    "https://WWW.SOFASCORE.COM./football/"):
            self.assertIsNone(bot.scrape_with_playwright(url))
        original.assert_not_called()
        self.assertEqual(bot.scrape_with_playwright._ntr_browser_stats["used"], 0)

    def test_wrapper_pauses_refused_host_before_budget(self):
        bot, _ = self.make_bot(SimpleNamespace(ok=False, status_code=403))
        bot._PW_REFUSED_HOSTS = {"example.org"}
        original = bot.scrape_with_playwright
        with (patch.dict("os.environ", {"NETRATTLER_PLAYWRIGHT_ENABLED": "true"}),
              patch.object(runtime.importlib.util, "find_spec", return_value=object())):
            runtime.install(bot)
        self.assertIsNone(bot.scrape_with_playwright("https://www.example.org/"))
        original.assert_not_called()
        self.assertEqual(bot.scrape_with_playwright._ntr_browser_stats["used"], 0)

    def test_browser_disabled_by_default(self):
        bot, _ = self.make_bot(SimpleNamespace(ok=False, status_code=403))
        with (patch.dict("os.environ", {"NETRATTLER_PLAYWRIGHT_ENABLED": "false"}),
              patch.object(runtime.importlib.util, "find_spec", return_value=object())):
            runtime.install(bot)
        self.assertFalse(bot.PLAYWRIGHT_AVAILABLE)
        self.assertIsNone(bot.scrape_with_playwright("https://example.org"))
        self.assertEqual(bot.scrape_with_playwright._ntr_browser_stats["used"], 0)


class ActualLoaderTests(unittest.TestCase):
    def make_loader(self, status, html="<html>ok</html>", final_url="https://example.org/first"):
        # Execute the actual production loader body in an isolated namespace:
        # no btts_bot import side effects, DB, real browser or source calls.
        source = Path(__file__).with_name("btts_bot.py").read_text(encoding="utf-8")
        node = next(node for node in ast.parse(source).body
                    if isinstance(node, ast.FunctionDef) and node.name == "scrape_with_playwright")
        page = Mock()
        page.goto.return_value = SimpleNamespace(status=status, url=final_url)
        page.content.return_value = html
        browser = Mock()
        browser.new_context.return_value.new_page.return_value = page
        entered = SimpleNamespace(chromium=SimpleNamespace(launch=Mock(return_value=browser)))
        context = Mock()
        context.__enter__ = Mock(return_value=entered)
        context.__exit__ = Mock(return_value=False)
        env = dict(PLAYWRIGHT_AVAILABLE=True, PLAYWRIGHT_CACHE={}, _PW_REFUSED_HOSTS=set(),
                   _PW_FAST_TIPS=False, _PW_ATTEMPTS=0, _PW_CALL_CAP_HIT=False,
                   _PW_FIRST_CALL_TS=None, _PW_BUDGET_HIT=False, _PW_MAX_CALLS=4, _PW_BUDGET_SEC=45,
                   sync_playwright=Mock(return_value=context), log=Mock())
        exec(compile(ast.Module(body=[node], type_ignores=[]), "btts_bot.py", "exec"), env)
        return env["scrape_with_playwright"], env, page, browser

    def test_real_loader_refusal_never_reads_or_caches_then_pauses(self):
        for status in (403, 429):
            render, env, page, browser = self.make_loader(status)
            self.assertIsNone(render("https://example.org/first"))
            self.assertIsNone(render("https://www.example.org/second"))
            self.assertEqual(page.goto.call_count, 1)
            page.content.assert_not_called()
            self.assertEqual(env["PLAYWRIGHT_CACHE"], {})
            self.assertIn("example.org", env["_PW_REFUSED_HOSTS"])
            self.assertIn(f"status={status}", env["log"].call_args.args[0])
            browser.close.assert_called_once()

    def test_real_loader_legitimate_empty_html_is_not_refused(self):
        render, env, page, browser = self.make_loader(200, html="")
        self.assertEqual(render("https://example.org/first"), "")
        self.assertEqual(render("https://example.org/second"), "")
        self.assertEqual(page.content.call_count, 2)
        self.assertFalse(env["_PW_REFUSED_HOSTS"])

    def test_real_loader_success_keeps_cache_and_selector(self):
        render, env, page, browser = self.make_loader(200)
        self.assertEqual(render("https://example.org/first", wait_for="#x"), "<html>ok</html>")
        self.assertEqual(render("https://example.org/first"), "<html>ok</html>")
        page.wait_for_selector.assert_called_once_with("#x", timeout=5000)
        page.goto.assert_called_once()
        browser.close.assert_called_once()

    def test_real_loader_known_disabled_source_before_cache(self):
        render, env, page, browser = self.make_loader(200)
        env["PLAYWRIGHT_CACHE"]["pw_https://www.sofascore.com/"] = "<html>old</html>"
        self.assertIsNone(render("https://www.sofascore.com/"))
        page.goto.assert_not_called()
        page.content.assert_not_called()


if __name__ == "__main__":
    unittest.main()
