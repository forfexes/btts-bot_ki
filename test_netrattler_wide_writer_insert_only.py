"""Offline PostgREST replay: partial imports cannot erase existing measurements."""
import ast
import contextlib
import io
from collections import defaultdict
from copy import deepcopy
from pathlib import Path
import re
from types import SimpleNamespace
from typing import Any, Dict, List
import unittest

TARGETS = {"_norm_entity_name", "_dedupe_rows", "_rows_by_keyset", "_sb_post",
           "_long_to_wide", "_game_log_diagnostics", "write_player_game_log"}

class FakePostgrest:
    RequestException = RuntimeError
    def __init__(self):
        self.rows = {}
        self.calls = []

    def post(self, endpoint, *, headers, params, json, timeout):
        assert endpoint == "https://example.invalid/rest/v1/player_game_log"
        assert params == {"on_conflict": "player_key,event_id"}
        self.calls.append((headers["Prefer"], deepcopy(json)))
        for item in json:
            key = (item["player_key"], item["event_id"])
            if key not in self.rows:
                self.rows[key] = deepcopy(item)
            elif "resolution=merge-duplicates" in headers["Prefer"]:
                self.rows[key].update(deepcopy(item))
        return SimpleNamespace(ok=True, status_code=201, text="")

def actual_writer():
    source = Path(__file__).with_name("scrape_player_stats.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    nodes = [node for node in tree.body
             if (isinstance(node, ast.FunctionDef) and node.name in TARGETS)
             or (isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "_WIDE_STATS"
                                                      for t in node.targets))]
    transport = FakePostgrest()
    env = dict(Any=Any, Dict=Dict, List=List, defaultdict=defaultdict, re=re,
               requests=transport, SUPABASE_URL="", SUPABASE_KEY="",
               PLAYERS_DB_URL="https://example.invalid", PLAYERS_DB_KEY="test",
               _league_wanted=lambda league: True, _REJECTED_EVENTS=set())
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "scrape_player_stats.py", "exec"), env)
    return env["write_player_game_log"], transport

def rows(event, stats):
    base = dict(source="espn", player_name="Alex Example", player_id="7", event_id=event,
                team="Home FC", league="Test League", home_team="Home FC", away_team="Away FC",
                match_date="2026-12-26")
    return [dict(base, stat_name=k, stat_value=v) for k, v in stats.items()]

class WideInsertOnly(unittest.TestCase):
    def test_partial_second_batch_cannot_null_measured_cells(self):
        write, transport = actual_writer()
        write(rows("401", dict(minutes=90, shots=3, sot=2, goals=1)))
        baseline = deepcopy(transport.rows)
        write(rows("401", dict(minutes=90)))
        self.assertEqual(transport.rows, baseline)
        self.assertTrue(all("resolution=ignore-duplicates" in pref for pref, _ in transport.calls))
        self.assertEqual(len(transport.calls), 2)

    def test_new_keys_insert_and_identical_rerun_is_noop(self):
        write, transport = actual_writer()
        batch = rows("401", dict(minutes=90, shots=3)) + rows("402", dict(minutes=10, goals=0))
        self.assertEqual(write(batch), 2)
        baseline = deepcopy(transport.rows)
        self.assertEqual(write(batch), 2)
        self.assertEqual(len(transport.rows), 2)
        self.assertEqual(transport.rows, baseline)
        self.assertEqual(len(transport.calls), 2)

    def test_existing_null_remains_and_acknowledgement_is_not_insert_count(self):
        write, transport = actual_writer()
        write(rows("401", dict(minutes=90)))
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            acknowledged = write(rows("401", dict(minutes=90, shots=3)))
        self.assertEqual(acknowledged, 1)
        self.assertIsNone(transport.rows[("alex example|home fc", "401")]["shots"])
        self.assertIn("Insert-Versuche bestätigt", output.getvalue())
        self.assertIn("neue Zeilen unbekannt", output.getvalue())

if __name__ == "__main__":
    unittest.main()

