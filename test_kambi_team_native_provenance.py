"""Offline source-native Kambi TEAM metadata preservation; synthetic rows only."""
import copy
import datetime as dt
import json
import os
import re
from pathlib import Path
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import netrattler_odds_harvester as h

KEY = "kambi_team_native_v1"


class Frozen(dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return dt.datetime(2026, 12, 30, 12, tzinfo=dt.timezone.utc)


def event():
    return {"id": 101, "homeName": "Alpha FC", "awayName": "Beta FC",
            "start": "2026-12-30T14:00:00Z"}


def offer(oid=202, sid=303):
    return {"id": oid, "eventId": 101,
            "criterion": {"label": "Both Teams To Score and Total Goals"},
            "outcomes": [{"id": sid, "betOfferId": oid, "label": "Yes & Over 2.5",
                          "type": "OT_UNTYPED", "odds": 2100, "status": "OPEN"}]}


def rows(brand="ub", ev=None, bo=None):
    return h._kambi_rows(brand, copy.deepcopy(event() if ev is None else ev),
                         [copy.deepcopy(offer() if bo is None else bo)], "L")


def stripped(row):
    result = copy.deepcopy(row)
    result["raw"].pop(KEY, None)
    return result


def expected_legacy(brand="ub", eid="101"):
    return {"source": "kambi", "match_id": eid, "home_team": "Alpha FC",
            "away_team": "Beta FC", "match_date": "2026-12-30",
            "captured_date": "2026-12-30", "market": "btts_over_2_5",
            "bookmaker": "kambi_" + brand, "selection": "yes", "odds": 2.1,
            "raw": {"brand": brand, "line": 2.5, "commence_time": "2026-12-30T14:00:00Z",
                    "league": "L", "captured_at": "2026-12-30T12:00:00+00:00"}}


class KambiTeamNative(unittest.TestCase):
    def setUp(self):
        self.clock = patch.object(h, "datetime", Frozen)
        self.clock.start()
        self.addCleanup(self.clock.stop)

    def test_explicit_source_linked_ids_without_top_level_eligibility(self):
        row, = rows()
        self.assertEqual(stripped(row), expected_legacy())
        self.assertEqual(row["raw"][KEY], {
            "brand": "ub", "event_id": "101", "offer_id": "202", "offer_event_id": "101",
            "outcome_id": "303", "outcome_offer_id": "202"})
        for key in ("fixture_id", "quote_id", "odds_observed", "quote_observed"):
            self.assertNotIn(key, row)
            self.assertNotIn(key, row["raw"])

    def test_missing_conflicting_or_noncanonical_ids_keep_legacy_row(self):
        for obj, key, val in (
            ("event", "id", None), ("event", "id", True), ("event", "id", "0101"),
            ("offer", "id", None), ("offer", "eventId", 999), ("offer", "eventId", None),
            ("outcome", "id", False), ("outcome", "id", "0"),
            ("outcome", "betOfferId", 999), ("outcome", "betOfferId", None), ("outcome", "id", "1.0"),
            ("offer", "id", "1" * 33), ("outcome", "id", 10 ** 5000)
        ):
            with self.subTest(obj=obj, key=key, value_type=type(val).__name__):
                ev, bo = event(), offer()
                {"event": ev, "offer": bo, "outcome": bo["outcomes"][0]}[obj][key] = val
                row, = rows(ev=ev, bo=bo)
                eid = str(ev["id"] or h._stable("2026-12-30", "Alpha FC", "Beta FC"))
                self.assertEqual(row, expected_legacy(eid=eid))
        row, = rows(bo={"criterion": {"label": "Both Teams To Score and Total Goals"},
                       "outcomes": [{"label": "Yes & Over 2.5", "type": "OT_UNTYPED",
                                     "odds": 2100, "status": "OPEN"}]})
        self.assertEqual(row, expected_legacy())

    def test_string_integer_parent_links_and_unsupported_market(self):
        bo = offer("202", "303")
        bo["eventId"] = "101"
        bo["outcomes"][0]["betOfferId"] = 202
        self.assertEqual(rows(bo=bo), rows())
        bo["criterion"]["label"] = "Both Teams To Score and Total Goals 1st half"
        self.assertEqual(rows(bo=bo), [])

    def test_representative_brand_only_and_exact_slim_allowlist(self):
        with patch.dict(os.environ, {"NETRATTLER_KAMBI_KEEP_ALL_BRANDS": ""}):
            kept, = h._collapse_kambi_brands(rows() + rows("atg", bo=offer(204, 305)))
        self.assertEqual(kept["bookmaker"], "kambi_atg")
        self.assertEqual(kept["raw"]["same_price_brands"], ["kambi_ub"])
        self.assertEqual(kept["raw"][KEY]["offer_id"], "204")
        self.assertEqual(kept["raw"][KEY]["outcome_id"], "305")
        slim = h._slim_raw(kept)
        self.assertEqual(slim["raw"][KEY], kept["raw"][KEY])
        self.assertNotIn("brand", slim["raw"])
        for k,v in (("brand","ub"),("event_id","999"),("offer_event_id","999"),
                    ("outcome_offer_id","999"),("outcome_id",""),("outcome_id",303),
                    ("extra","no")):
            corrupt=copy.deepcopy(kept)
            corrupt["raw"][KEY][k]=v
            self.assertEqual(h._slim_raw(corrupt), stripped(slim))
        for k,v in (("source","not-kambi"),("bookmaker","kambi_ub"),("match_id","999")):
            corrupt=copy.deepcopy(kept);corrupt[k]=v
            self.assertNotIn(KEY,h._slim_raw(corrupt)["raw"])

    def test_push_runs_parser_qa_without_live_provider_collection(self):
        workflow = Path(__file__).with_name('.github') / 'workflows' / 'netrattler_odds_harvester.yml'
        text = workflow.read_text()
        step = text.split('      - name: Collect Bet365 and every available bookmaker\n', 1)[1]
        first_next = step.split('      - uses: actions/upload-artifact', 1)[0]
        guard = re.search(r"^        if: (.+)$", first_next, flags=re.M)
        self.assertIsNotNone(guard)
        self.assertEqual(guard.group(1), "github.event_name == 'schedule' || github.event_name == 'workflow_dispatch'")
        for token in ('push:', 'schedule:', 'workflow_dispatch:', '45 6,11,17 * * *', '35 3 * * 0'):
            self.assertIn(token, text)
        self.assertIn('python netrattler_odds_harvester.py --live', first_next)
        self.assertIn('python netrattler_odds_harvester.py --all --start-year 2010', first_next)
        self.assertLess(text.index('Test bookmaker odds parser'), text.index('Collect Bet365 and every available bookmaker'))
        self.assertLess(text.index('Verify 22bet full-match corner isolation'), text.index('Collect Bet365 and every available bookmaker'))

    def test_actual_persist_preserves_representative_with_no_live_io(self):
        captures, posts = [], []
        class FakePath:
            def __init__(self, *_): pass
            def write_text(self, content, **kw): captures.append(json.loads(content))
        def post(url, **kw):
            posts.append((url, kw))
            return SimpleNamespace(ok=True)
        with patch.object(h, "Path", FakePath), patch.object(h, "SUPABASE_URL", "https://synthetic.invalid"), \
             patch.object(h, "SUPABASE_KEY", "synthetic"), patch.object(h.requests, "post", side_effect=post), \
             patch.object(h.requests, "get", side_effect=AssertionError("unexpected GET")), \
             patch.dict(os.environ, {"NETRATTLER_KAMBI_KEEP_ALL_BRANDS": ""}):
            stats = h.persist_odds(rows() + rows("atg", bo=offer(204, 305)), "synthetic.json")
        self.assertEqual(len(captures), 1)
        self.assertEqual([stripped(r) for r in captures[0]["rows"]],
                         [expected_legacy(), expected_legacy("atg")])
        self.assertEqual(len(posts), 1)
        row, = posts[0][1]["json"]
        self.assertEqual(row["bookmaker"], "kambi_atg")
        self.assertEqual(row["raw"][KEY]["brand"], "atg")
        self.assertEqual(row["raw"]["same_price_brands"], ["kambi_ub"])
        self.assertEqual(stats["kambi_collapsed"], 1)


if __name__ == "__main__":
    unittest.main()
