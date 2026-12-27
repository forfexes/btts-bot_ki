"""Closed LOST combo: complete a pending exact corner leg from this run's loaded native rows only.

Offline: synthetic rows, network patched. Parent status/ROI/Telegram receipts are never touched,
and a completed row is never an image edit or retry candidate.
"""
import ast
import copy
import json
import os
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode, parse_qs

os.environ.setdefault("SUPABASE_URL", "http://x")
os.environ.setdefault("SUPABASE_KEY", "x")

import netrattler_settlement_v16_final as s
import netrattler_candidate_dispatch as dispatch

DAY = "2026-12-23"
CORNER = {"match": "Olympiakos Piraeus vs AEK Athens FC", "market": "corners", "tip": "Over 9.5 Ecken",
          "selection": "Over 9.5 Ecken", "line": 9.5, "fixture_id": "1593376", "fixture_provider": "api-football",
          "home_id": "553", "away_id": "575", "kickoff": "2026-12-23T19:30:00+00:00",
          "quote_id": "1593376:8:45:over:9.5"}
LEGS = [
    {"match": "Uthai Thani vs Buriram United", "market": "corners", "tip": "Over 9.5 Ecken", "line": 9.5,
     "fixture_id": "1598121", "fixture_provider": "api-football", "quote_id": "1598121:8:45:over:9.5"},
    {"match": "Persib Bandung vs Bhayangkara", "market": "over_goals", "tip": "Over 2.5 Tore", "line": 2.5,
     "fixture_id": "1622897", "fixture_provider": "api-football", "quote_id": "1622897:8:5:over:2.5"},
    CORNER,
]
RAW = {"telegram_edit_ok": False, "telegram_edit_attempts": 4,
       "telegram_edit_error": "candidate original image update deferred", "strict_match": True}


def closed_combo(**over):
    row = {
        "settlement_id": "8ee4ee403421ced840b8c47a8ba069e338a4c812",
        "tip_id": "combo_3leg_2026-12-23_77ade49cf9e4", "market_group": "combo", "status": "loss",
        "tip_date": DAY, "settled_at": "2026-12-23T19:42:00+00:00", "profit": None, "roi": None,
        "reason": "1/3 Legs gewonnen · 1 verloren · 1 offen", "raw": copy.deepcopy(RAW),
        "tip_payload": {"date": DAY, "market": "combo", "match": "Combo", "legs": copy.deepcopy(LEGS),
                        "telegram_msg_id": 4010, "telegram_chat_id": "-1003941463079", "message_text": "Combo"},
        "legs_payload": [
            {"leg": copy.deepcopy(LEGS[0]), "status": "win", "reason": "Corners 10",
             "result_source": "apifootball_settlement", "result_fixture_id": "1598121"},
            {"leg": copy.deepcopy(LEGS[1]), "status": "loss", "reason": "0:0",
             "result_source": "apifootball_settlement", "result_fixture_id": "1622897"},
            {"leg": copy.deepcopy(CORNER), "status": "pending", "reason": "Corners-Stats fehlen",
             "result_source": "", "result_fixture_id": ""},
        ],
    }
    row.update(over)
    return row


def with_corner_leg(**leg_over):
    row = closed_combo()
    leg = dict(CORNER, **leg_over)
    row["legs_payload"][2]["leg"] = leg
    row["tip_payload"]["legs"][2] = copy.deepcopy(leg)
    return row


def mr(**over):
    row = {"_result_table": "match_results", "source": "apifootball", "event_id": "1593376", "match_date": DAY,
           "home_team": "Olympiakos Piraeus", "away_team": "AEK Athens FC", "home_score": 1, "away_score": 1,
           "status": "finished", "raw": None}
    row.update(over)
    return row


def ch(**over):
    row = {"_result_table": "netrattler_api_corner_history", "fixture_id": "1593376", "league_id": 197,
           "match_date": DAY, "home_team": "Olympiakos Piraeus", "away_team": "AEK Athens FC",
           "home_goals": 1, "away_goals": 1, "home_corners": 4, "away_corners": 5}
    row.update(over)
    return row


def reconcile(existing=None, rows=None, busy=()):
    with patch.object(s, "log", lambda *a, **k: None):
        return s.reconcile_closed_combo_corner_legs([closed_combo()] if existing is None else existing,
                                                   [mr(), ch()] if rows is None else rows, busy)


class Positive(unittest.TestCase):
    def test_pending_exact_corner_leg_completed_parent_untouched(self):
        original = closed_combo()
        row, body = reconcile([original])[0]
        self.assertIs(row, original)
        self.assertEqual(set(body), {"legs_payload", "reason"})
        legs = body["legs_payload"]
        self.assertEqual([x["status"] for x in legs], ["win", "loss", "loss"])
        self.assertEqual((legs[2]["result_source"], legs[2]["result_fixture_id"], legs[2]["reconciled"]),
                         ("netrattler_api_corner_history", "1593376", s.RECONCILED_MARK))
        self.assertEqual(legs[:2], original["legs_payload"][:2])
        self.assertEqual(body["reason"], "1/3 Legs gewonnen · 2 verloren · 0 offen")
        self.assertEqual(original, closed_combo())
        self.assertEqual((original["status"], original["profit"], original["roi"], original["raw"]),
                         ("loss", None, None, RAW))

    def test_completed_row_passes_existing_settlement_evidence(self):
        row, body = reconcile()[0]
        evidence = dispatch.settlement_evidence({"family": "combo", "original": {"legs": LEGS}}, dict(row, **body))
        self.assertEqual([x["status"] for x in evidence["legs"]], ["won", "lost", "lost"])
        self.assertEqual([x["fixture_id"] for x in evidence["legs"]], ["1598121", "1622897", "1593376"])

    def test_no_network_calls_in_reconciliation(self):
        boom = lambda *a, **k: (_ for _ in ()).throw(AssertionError("network"))
        with patch.object(s.requests, "get", boom), patch.object(s.requests, "post", boom), \
                patch.object(s.requests, "patch", boom), patch.object(s, "sb_get_paged", boom):
            self.assertEqual(len(reconcile()), 1)


class Denials(unittest.TestCase):
    def assert_skip(self, existing=None, rows=None, busy=()):
        self.assertEqual(reconcile(existing, rows, busy), [])

    # rows / fixture evidence
    def test_date_not_loaded(self):
        self.assert_skip(rows=[])

    def test_non_native_or_duplicate_or_missing_rows(self):
        for rows in ([mr(source="espn"), ch()], [mr(), mr(), ch()], [mr(), ch(), ch()], [mr()], [ch()]):
            self.assert_skip(rows=rows)

    def test_not_finished(self):
        for status in ("", None, "NS", "postponed"):
            self.assert_skip(rows=[mr(status=status), ch()])

    def test_swapped_order_and_other_day(self):
        swap = dict(home_team="AEK Athens FC", away_team="Olympiakos Piraeus")
        self.assert_skip(rows=[mr(**swap), ch(**swap)])
        self.assert_skip(rows=[mr(match_date="2026-12-24"), ch(match_date="2026-12-24")])

    def test_kickoff_day_must_match_rows(self):
        self.assert_skip(existing=[with_corner_leg(kickoff="2026-12-24T00:30:00+00:00")])

    def test_ft_disagrees_or_conflicting_ft_row(self):
        self.assert_skip(rows=[mr(), ch(home_goals=2)])
        other = {"_result_table": "international_results", "match_date": DAY, "home_team": "Olympiakos Piraeus",
                 "away_team": "AEK Athens FC", "home_score": 2, "away_score": 1}
        self.assert_skip(rows=[mr(), ch(), other])

    def test_conflicting_extra_native_id_on_same_fixture(self):
        other_native = mr(event_id="1599999")
        self.assert_skip(rows=[mr(), ch(), other_native])
        self.assert_skip(rows=[mr(), ch(), ch(fixture_id="1599999")])
        foreign = {"_result_table": "match_results", "source": "sofascore", "event_id": "777", "match_date": DAY,
                   "home_team": "Olympiakos Piraeus", "away_team": "AEK Athens FC", "home_score": 1, "away_score": 1}
        self.assert_skip(rows=[mr(), ch(), foreign])

    def test_same_id_in_third_table(self):
        third = {"_result_table": "football_historical_matches", "event_id": "1593376", "match_date": DAY,
                 "home_team": "Olympiakos Piraeus", "away_team": "AEK Athens FC", "home_score": 1, "away_score": 1}
        self.assert_skip(rows=[mr(), ch(), third])

    def test_scores_and_corners_must_be_exact_ints(self):
        for value in ("1", 1.0, 1.7, True, None, -1):
            self.assert_skip(rows=[mr(home_score=value), ch()])
            self.assert_skip(rows=[mr(), ch(home_goals=value)])
        for value in (None, "4", -1, 4.0, True):
            self.assert_skip(rows=[mr(), ch(home_corners=value)])

    # leg identity (only the leg's own stored receipt)
    def test_missing_or_contradictory_fixture_provider(self):
        for provider in (None, "", "apifootball", "API-Football", "kambi"):
            self.assert_skip(existing=[with_corner_leg(fixture_provider=provider)])

    def test_missing_or_contradictory_quote(self):
        for quote in (None, "", "q3", "1593377:8:45:over:9.5", "1593376:8:45:under:9.5",
                      "1593376:8:45:over:10.5", "1593376:x:45:over:9.5", "1593376:8:45:over:9.5:x"):
            self.assert_skip(existing=[with_corner_leg(quote_id=quote)])

    def test_invalid_line_or_side(self):
        for over in ({"line": 9.0, "quote_id": "1593376:8:45:over:9.0"}, {"line": "9.5"}, {"line": True},
                     {"line": 15.5, "quote_id": "1593376:8:45:over:15.5", "tip": "Over 15.5 Ecken", "selection": ""},
                     {"tip": "Under 9.5 Ecken", "selection": "Under 9.5 Ecken"},
                     {"tip": "Over 10.5 Ecken", "selection": "Over 10.5 Ecken"},
                     {"market": "team_corners"}):
            self.assert_skip(existing=[with_corner_leg(**over)])

    def test_missing_team_ids_or_kickoff(self):
        for over in ({"home_id": None}, {"away_id": "x"}, {"away_id": "553"}, {"kickoff": None},
                     {"kickoff": "2026-12-23"}, {"kickoff": "2026-12-23T19:30:00"}):
            self.assert_skip(existing=[with_corner_leg(**over)])

    def test_no_tip_defaults_for_leg_identity(self):
        row = with_corner_leg(fixture_provider=None)
        row["tip_payload"]["fixture_provider"] = "api-football"    # parent default must not help
        self.assert_skip(existing=[row])

    def test_stored_leg_differs_from_original_selection(self):
        row = closed_combo()
        row["tip_payload"]["legs"][2] = dict(CORNER, quote_id="1593376:9:45:over:9.5")
        self.assert_skip(existing=[row])

    # parent / legacy proofs
    def test_parent_not_lost_combo_or_busy(self):
        for over in ({"status": "win"}, {"status": "pending"}, {"market_group": "builder"},
                     {"market_group": "combo_multi"}):
            self.assert_skip(existing=[closed_combo(**over)])
        self.assert_skip(busy={"combo_3leg_2026-12-23_77ade49cf9e4"})

    def test_legacy_proof_conflicts(self):
        for over in ({"result_fixture_id": "999"}, {"result_fixture_id": ""}, {"result_source": ""},
                     {"status": "void"}):
            row = closed_combo()
            row["legs_payload"][1] = dict(row["legs_payload"][1], **over)
            self.assert_skip(existing=[row])

    def test_already_proved_leg_never_regraded(self):
        row = closed_combo()
        row["legs_payload"][2] = dict(row["legs_payload"][2], status="win", result_fixture_id="1593376",
                                      result_source="old")
        self.assert_skip(existing=[row])

    def test_parent_would_not_stay_loss(self):
        row = closed_combo()
        row["legs_payload"][1] = dict(row["legs_payload"][1], status="pending", result_fixture_id="", result_source="")
        self.assertEqual(reconcile([row], [mr(), ch(home_corners=6, away_corners=6)]), [])


class GuardedApply(unittest.TestCase):
    class Response:
        def __init__(self, status, body):
            self.status_code, self._body = status, body

        def json(self):
            return self._body

    def run_apply(self, response, pairs=None):
        pairs = reconcile() if pairs is None else pairs
        calls = []
        with patch.object(s.requests, "patch", lambda url, **k: calls.append((url, k)) or response):
            done = s.apply_closed_combo_corner_legs(pairs)
        return done, calls

    def test_compare_and_swap_on_exact_old_legs_payload(self):
        row, body = reconcile()[0]
        done, calls = self.run_apply(self.Response(200, [{"settlement_id": row["settlement_id"], "status": "loss", **body}]))
        self.assertEqual(done, 1)
        params = calls[0][1]["params"]
        self.assertEqual((params["settlement_id"], params["status"], params["reason"]),
                         (f"eq.{row['settlement_id']}", "eq.loss", f"eq.{row['reason']}"))
        self.assertTrue(params["legs_payload"].startswith("eq.["))
        self.assertEqual(json.loads(params["legs_payload"][3:]), row["legs_payload"])   # exact old JSON
        # Survives URL encoding unchanged (PostgREST compares jsonb semantically).
        decoded = parse_qs(urlencode(params))["legs_payload"][0]
        self.assertEqual(json.loads(decoded[3:]), row["legs_payload"])
        self.assertEqual(set(json.loads(calls[0][1]["data"])), {"legs_payload", "reason"})

    def test_stale_same_reason_different_legs_is_not_written(self):
        # DB row changed legs but kept the same reason: CAS filter matches nothing -> 0 rows.
        done, calls = self.run_apply(self.Response(200, []))
        self.assertEqual((done, len(calls)), (0, 1))
        row, body = reconcile()[0]
        stale = copy.deepcopy(row["legs_payload"])
        stale[0]["result_source"] = "other"
        self.assertNotEqual(json.loads(calls[0][1]["params"]["legs_payload"][3:]), stale)

    def test_unconfirmed_or_foreign_representation_not_counted(self):
        row, body = reconcile()[0]
        for response in (self.Response(200, [{"settlement_id": row["settlement_id"]}]), self.Response(409, None),
                         self.Response(200, [{"settlement_id": "other", "status": "loss", **body}]),
                         self.Response(200, [{"settlement_id": row["settlement_id"], "status": "win", **body}])):
            self.assertEqual(self.run_apply(response)[0], 0)

    def test_oversized_cas_filter_is_never_sent(self):
        row, body = reconcile()[0]
        big = dict(row, legs_payload=row["legs_payload"] + [{"pad": "x" * s.CAS_FILTER_MAX}])
        done, calls = self.run_apply(self.Response(200, []), [(big, body)])
        self.assertEqual((done, calls), (0, []))


class NoEditOrRetry(unittest.TestCase):
    def test_reconciled_row_is_never_retry_candidate_even_below_four_attempts(self):
        row, body = reconcile()[0]
        completed = dict(row, **body, raw={"telegram_edit_ok": False, "telegram_edit_attempts": 0})
        calls = []
        with patch.object(s, "TODAY", date(2026, 12, 24)), patch.object(s, "edit_original_tip", lambda r, **k: calls.append(r) or True), \
                patch.object(s, "_save_tip_edit_receipt", lambda *a: None), patch.object(s, "log", lambda *a, **k: None):
            self.assertEqual(s.retry_unedited_originals([completed], []), (0, 0))
        self.assertEqual(calls, [])

    def test_unreconciled_row_still_follows_existing_retry_rules(self):
        row = closed_combo(raw={"telegram_edit_ok": False, "telegram_edit_attempts": 0})
        with patch.object(s, "TODAY", date(2026, 12, 24)), patch.object(s, "edit_original_tip", lambda r, **k: False), \
                patch.object(s, "_save_tip_edit_receipt", lambda *a: None), patch.object(s, "log", lambda *a, **k: None):
            self.assertEqual(s.retry_unedited_originals([row], []), (0, 1))


class Wiring(unittest.TestCase):
    SRC = Path(s.__file__).read_text(encoding="utf-8")

    def test_snapshot_keeps_rows_merged_by_dedup(self):
        tables = {"match_results": [mr()], "netrattler_api_corner_history": [ch()]}
        get = lambda table, params, **k: [dict(r) for r in tables.get(table, [])] if params.get("match_date") == f"eq.{DAY}" else []
        with patch.object(s, "sb_get_paged", get), patch.object(s, "public_results", lambda d: []), \
                patch.object(s, "log", lambda *a, **k: None):
            self.assertEqual(len(s.load_results([DAY], [])), 1)
        self.assertEqual(sorted(r["_result_table"] for r in s.PRE_DEDUP_RESULTS),
                         ["match_results", "netrattler_api_corner_history"])

    def test_main_runs_it_after_upsert_outside_edit_newly_closed_retry(self):
        tree = ast.parse(self.SRC)
        main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")
        src = ast.get_source_segment(self.SRC, main)
        self.assertEqual(src.count("reconcile_closed_combo_corner_legs("), 1)
        self.assertEqual(src.count("apply_closed_combo_corner_legs("), 1)
        for line in src.splitlines():
            if "closed_combo_corner_legs" in line:
                for name in ("newly_closed", "edit_updates", "retry_unedited_originals", "to_write"):
                    self.assertNotIn(name, line)
        self.assertLess(src.index('sb_upsert("netrattler_settlements"'), src.index("reconcile_closed_combo_corner_legs("))
        self.assertLess(src.index("reconcile_closed_combo_corner_legs("), src.index("edit_updates = "))
        self.assertIn("_reconciled(old_rows.get(", src)


if __name__ == "__main__":
    unittest.main(verbosity=1)
