import ast
import os
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple
from netrattler_original_quote_receipt import (
    EXACT_SOURCE, attach_persisted_receipt, eligible_offer, native_prices, opening_receipt,
)

OBSERVED = "2026-12-05T14:00:00Z"
DECISION = "2026-12-05T14:00:01Z"
SELECTED = "2026-12-05T14:01:00Z"
KICKOFF = "2026-12-05T15:00:00Z"


def market(m="moneyline", side="home", opts=None, price=1.81, **extra):
    row = {"matchupId": 27, "type": m, "period": 0,
           "prices": [dict(designation=side, points=opts, price=price)]}
    row.update(extra)
    return row


def proof(market_code="1x2", selection="1", rows=None, match=None):
    pm = {"match_id": 27, "starts": KICKOFF}
    if match:
        pm.update(match)
    payload = rows if rows is not None else [market(), market("total", "over", 2.5, 1.92)]
    source = {"match_id": 27, "_native_prematch_quotes": native_prices(payload, 27, OBSERVED)}
    return opening_receipt(pm, source, market_code, selection, DECISION)


def get_tree(filename):
    sources = globals().get("__production_sources__", {})
    return ast.parse(sources.get(filename) or Path(filename).read_text())


class OriginalQuoteReceiptTest(TestCase):
    def test_exact_native_fixture_and_original_selection(self):
        a, b = proof(), proof("over25", "YES")
        self.assertEqual((a["fixture_id"], a["market"], a["selection"], a["odds"]), ("27", "1x2", "home", "1.81"))
        self.assertEqual((b["market"], b["selection"], b["line"], b["odds"]), ("totals_2_5", "over_2_5", "2.5", "1.92"))
        self.assertEqual(a["observed_at"], "2026-12-05T14:00:00+00:00")
        self.assertIsNone(proof("1x2", "2"))

    def test_fails_closed_on_missing_or_inferred_identity_line_and_time(self):
        self.assertIsNone(proof(match={"match_id": 28}))
        self.assertIsNone(proof(match={"_pinnacle_id": 27, "source": "oddspapi_recovery"}))
        self.assertIsNone(proof(match={"starts": "2026-12-05T15:00:00"}))
        self.assertIsNone(proof(match={"starts": OBSERVED}))
        self.assertIsNone(proof(rows=[market(matchupId=28)]))
        self.assertIsNone(proof(rows=[market(period=1)]))
        self.assertIsNone(proof("over25", "YES", rows=[market("total", "over", 3.5)]))
        self.assertIsNone(proof("btts", "YES", rows=[market("moneyline", "home")]))

    def test_conflicting_prices_are_not_arbitrarily_ordered(self):
        self.assertIsNone(proof(rows=[market(), market(price=1.88)]))
        self.assertIsNotNone(proof(rows=[market(), market()]))

    def test_other_book_equal_price_and_replacement_quote_are_not_relabelled_at_save(self):
        row = {"_original_pinnacle_quote": proof(), "_kickoff": KICKOFF, "oddsYes": "1.81"}
        dest = {"market": "1x2", "tip": "1", "odds": "1.81", "learning_features": {"old": True}}
        self.assertFalse(attach_persisted_receipt(dict(dest), {**row, "_source":"bet365:odds_data"}, SELECTED))
        self.assertFalse(attach_persisted_receipt(dict(dest), {**row, "_source":"pinnacle"}, SELECTED))
        self.assertFalse(attach_persisted_receipt(dict(dest), {**row, "_source":EXACT_SOURCE, "bookmaker":"bet365"}, SELECTED))
        self.assertFalse(attach_persisted_receipt(dict(dest), {**row, "_source":EXACT_SOURCE, "bookmaker_odds":"1.95"}, SELECTED))
        self.assertFalse(attach_persisted_receipt(dict(dest), {**row, "_source":EXACT_SOURCE}, KICKOFF))
        self.assertFalse(attach_persisted_receipt(dict(dest), {**row, "_source":EXACT_SOURCE, "_kickoff":"2026-12-05T15:01:00Z"}, SELECTED))
        self.assertTrue(attach_persisted_receipt(dest, {**row, "_source":EXACT_SOURCE}, SELECTED))
        self.assertTrue(dest["learning_features"]["old"])
        self.assertEqual(dest["learning_features"]["original_opening_quote"]["selected_at"], "2026-12-05T14:01:00+00:00")

    def test_production_arbitration_and_jsonb_save_with_mocked_requests(self):
        tree = get_tree("btts_bot.py")
        names = {"get_bet365_quote_any_source", "save_to_supabase"}
        chosen = {x.name:x for x in tree.body if isinstance(x,ast.FunctionDef) and x.name in names}
        posts = []
        ns = dict(Dict=Dict, List=List, Optional=Optional, Tuple=Tuple, SUPABASE_URL="https://unit.invalid",
                  SUPABASE_KEY="not-a-secret", requests=SimpleNamespace(post=lambda *a, **k:posts.append(k["json"]) or SimpleNamespace(ok=True)),
                  log_tip_for_ml=lambda *a: True,
                  get_pinnacle_quote_for_market=lambda *a:1.81)
        exec(compile(ast.Module(body=list(chosen.values()),type_ignores=[]),"btts-extracted","exec"),ns)
        tip = dict(match="Home vs Away",market="1x2",tip="1",_kickoff=KICKOFF,oddsYes="1.81",
                   _original_pinnacle_quote=proof())
        exact = ns["get_bet365_quote_any_source"](tip)
        self.assertEqual(exact, (1.81,EXACT_SOURCE))
        other = [{"home_team":"Home","away_team":"Away","bookmakers":[{"key":"bet365","markets":[{"key":"h2h",
                  "outcomes":[{"name":"Home","price":1.95}]}]}]}]
        self.assertEqual(ns["get_bet365_quote_any_source"](tip,other),(1.95,"bet365:odds_data"))
        tip["_source"] = exact[1]
        saved = dict(market="1x2",tip="1",odds="1.81")
        self.assertTrue(attach_persisted_receipt(saved,tip,SELECTED))
        self.assertTrue(ns["save_to_supabase"](saved))
        self.assertEqual(posts[0]["learning_features"],saved["learning_features"])
        settlement = get_tree("netrattler_settlement_v16_final.py")
        serialized = [v for x in ast.walk(settlement) if isinstance(x,ast.Dict) for k,v in zip(x.keys,x.values)
                      if isinstance(k,ast.Constant) and k.value=="tip_payload" and isinstance(v,ast.Name) and v.id=="tip"]
        self.assertTrue(serialized)
