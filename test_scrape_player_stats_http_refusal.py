"""Offline regressions using the actual stats scraper transport functions.

No import of scrape_player_stats module, no provider requests/DB/browser launch.
AST-select code excludes production initialization and optional dependencies.
"""
import ast
from pathlib import Path
import json
import re
import sys
from threading import Lock
import types
from typing import Any, Optional
from urllib.parse import urlsplit
import unittest
from unittest.mock import Mock, patch


TARGETS = {"_http_source_key", "_http_source_refused", "_remember_http_refusal",
           "_playwright_get", "_fetch_text", "_fetch_json"}
CONSTANTS = {"_HTTP_REFUSAL_STATUSES", "_HTTP_REFUSED_SOURCES", "_HTTP_REFUSAL_LOCK"}


def response(status, text=""):
    return types.SimpleNamespace(ok=200 <= status < 400, status_code=status, text=text)


def actual_transport():
    tree = ast.parse(Path(__file__).with_name("scrape_player_stats.py").read_text(encoding="utf-8"))
    nodes = [node for node in tree.body
             if (isinstance(node, ast.FunctionDef) and node.name in TARGETS)
             or (isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in CONSTANTS
                                                     for t in node.targets))]
    env = dict(Lock=Lock, urlsplit=urlsplit, Optional=Optional, Any=Any,
               requests=Mock(), HEADERS={"User-Agent": "test", "Accept": "test"}, json=json, re=re)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "scrape_player_stats.py", "exec"), env)
    return env


def fake_browser(status, body="[]"):
    page = Mock()
    page.goto.return_value = types.SimpleNamespace(status=status)
    page.locator.return_value.inner_text.return_value = body
    page.content.return_value = "<html></html>"
    browser = Mock()
    browser.new_page.return_value = page
    entry = types.SimpleNamespace(chromium=types.SimpleNamespace(launch=Mock(return_value=browser)))
    context = Mock()
    context.__enter__ = Mock(return_value=entry)
    context.__exit__ = Mock(return_value=False)
    mod = types.SimpleNamespace(sync_playwright=Mock(return_value=context))
    return mod, page, browser


class RefusalTransportTests(unittest.TestCase):
    def test_direct_all_explicit_refusals_never_fallback_or_parse(self):
        for status in (401, 402, 403, 429):
            with self.subTest(status=status):
                env = actual_transport()
                env["requests"].get.return_value = response(status, '{"misleading":true}')
                browser = Mock()
                env["_playwright_get"] = browser
                cloud = Mock()
                with patch.dict(sys.modules, {"cloudscraper": cloud}):
                    self.assertIsNone(env["_fetch_json"]("https://www.sofascore.com/first"))
                    self.assertIsNone(env["_fetch_json"]("https://api.sofascore.com/next"))
                    self.assertIsNone(env["_fetch_json"]("https://sofascore.com/third"))
                self.assertEqual(env["requests"].get.call_count, 1)
                cloud.create_scraper.assert_not_called()
                browser.assert_not_called()

    def test_denial_from_second_transport_does_not_trigger_browser(self):
        env = actual_transport()
        env["requests"].get.return_value = response(200, "")
        cloud = Mock()
        cloud.create_scraper.return_value.get.return_value = response(403, '{"misleading":true}')
        browser = Mock()
        env["_playwright_get"] = browser
        with patch.dict(sys.modules, {"cloudscraper": cloud}):
            self.assertIsNone(env["_fetch_json"]("https://www.fotmob.com/first"))
            self.assertIsNone(env["_fetch_json"]("https://api.fotmob.com/second"))
        self.assertEqual(env["requests"].get.call_count, 1)
        self.assertEqual(cloud.create_scraper.return_value.get.call_count, 1)
        browser.assert_not_called()

    def test_browser_refusal_does_not_read_body_and_pauses_source(self):
        for status in (403, 429):
            env = actual_transport()
            mod, page, browser = fake_browser(status)
            with patch.dict(sys.modules, {"playwright": types.ModuleType("playwright"),
                                         "playwright.sync_api": mod}):
                self.assertIsNone(env["_playwright_get"]("https://example.org/first"))
                self.assertIsNone(env["_playwright_get"]("https://www.example.org/second"))
            mod.sync_playwright.assert_called_once()
            page.locator.assert_not_called()
            page.content.assert_not_called()
            browser.close.assert_called_once()

    def test_plain_success_and_other_source_unaffected(self):
        env = actual_transport()
        env["requests"].get.side_effect = [response(403), response(200, '{"valid":true}')]
        cloud = Mock()
        with patch.dict(sys.modules, {"cloudscraper": cloud}):
            self.assertIsNone(env["_fetch_json"]("https://www.sofascore.com/denied"))
            self.assertEqual(env["_fetch_json"]("https://independent.example/allowed"), {"valid": True})
        cloud.create_scraper.assert_not_called()

    def test_empty_success_not_marked_refused_and_json_fallback_unchanged(self):
        env = actual_transport()
        env["requests"].get.return_value = response(200, "")
        cloud = Mock()
        cloud.create_scraper.return_value.get.return_value = response(200, '[]')
        with patch.dict(sys.modules, {"cloudscraper": cloud}):
            self.assertEqual(env["_fetch_json"]("https://example.org/empty", allow_playwright=False), [])
        self.assertFalse(env["_http_source_refused"]("https://example.org/next"))

    def test_successful_browser_returns_json_without_refusal(self):
        env = actual_transport()
        mod, page, browser = fake_browser(200, "[]")
        with patch.dict(sys.modules, {"playwright": types.ModuleType("playwright"),
                                     "playwright.sync_api": mod}):
            self.assertEqual(env["_playwright_get"]("https://example.org/first"), "[]")
        page.locator.assert_called_once_with("body")
        browser.close.assert_called_once()
        self.assertFalse(env["_http_source_refused"]("https://example.org/next"))


if __name__ == "__main__":
    unittest.main()
