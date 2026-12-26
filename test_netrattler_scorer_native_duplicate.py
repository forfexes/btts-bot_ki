"""Offline scorer duplicate regression, derived from real guard and scorer code.

Covers the #271 native/raw and anonymous/canonical alias collision.
No cards or production data are used.
"""
import ast
import re
from pathlib import Path
import unittest
from unittest.mock import patch

from test_netrattler_kambi_builder_receipt import ROW, OUTCOME, receipt
import netrattler_prop_sources as sources
import netrattler_builder_guard as guard

ROOT = Path(__file__).resolve().parent

def scorer():
    tree=ast.parse((ROOT/"btts_bot.py").read_text())
    nodes=[n for n in tree.body if
           (isinstance(n,ast.Assign) and any(isinstance(k,ast.Name) and
              k.id in {"_SCORER_EXCLUDE_RE","_NTR_MULTI_GOAL_RE"} for k in n.targets))
           or (isinstance(n,ast.FunctionDef) and n.name in
               {"_ntr_kambi_scorer_props","_ntr_history_scorers_from_quotes"})]
    seen=[]
    def history(player):
        seen.append(player)
        return {"goals":{"avg":.5,"games":15}}
    ns={"re":re,"env":lambda k,d:"ub","normalize_team_name":lambda x:str(x).casefold(),
        "get_supabase_player_avg_stats":history}
    exec(compile(ast.Module(body=nodes,type_ignores=[]),"<actual scorer funcs>","exec"),ns)
    return ns,seen

class ScorerNativeDuplicate(unittest.TestCase):
    def run_rows(self, rows, *, use_guard=True):
        ns,history_calls=scorer()
        with patch.object(guard,"_orig_fetch_kambi_player_props",return_value=rows), \
             patch.object(sources,"fetch_kambi_player_props",
                          side_effect=guard.fetch_kambi_player_props_safe if use_guard
                          else lambda *args,**kwargs:rows):
            state={}
            result=ns["_ntr_kambi_scorer_props"]([{"home":"Pafos FC","away":"Hearts"}],state,1)
        self.assertEqual(state["matches"],1)
        self.assertTrue(all("quote_id" not in row and "fixture_id" not in row for row in result))
        histories=ns["_ntr_history_scorers_from_quotes"](result,limit=10)
        return result,history_calls,histories

    def test_current_exact_native_keys(self):
        native=dict(ROW,**receipt())
        distinct=dict(ROW,**receipt(outcome={**OUTCOME,"id":105}))
        legacy=dict(ROW)
        result,_,_=self.run_rows([native,native])
        self.assertEqual([r["_kambi_observation"]["outcome_id"] for r in result],["103"])
        result,_,_=self.run_rows([native,distinct])
        self.assertEqual([r["_kambi_observation"]["outcome_id"] for r in result],["103","105"])
        result,_,_=self.run_rows([native,dict(native,team="wrong")])
        self.assertEqual(result,[])
        result,_,_=self.run_rows([legacy,legacy])
        self.assertEqual(len(result),1)
        self.assertNotIn("_kambi_observation",result[0])
        # The unguarded scorer exact-raw duplicate key suppresses the anonymous row.
        result,_,_=self.run_rows([native,legacy],use_guard=False)
        self.assertEqual(len(result),1)
        self.assertIn("_kambi_observation",result[0])

    def test_already_bound_native_never_mints_scorer_receipt(self):
        native=dict(ROW,**receipt())
        result,_,_=self.run_rows([dict(native,fixture_id="801",quote_id="fake")])
        self.assertEqual(len(result),1)
        self.assertNotIn("_kambi_observation",result[0])

    def test_guard_native_and_legacy_same_source_offer_must_not_duplicate(self):
        native=dict(ROW,**receipt())
        legacy=dict(ROW)
        result,calls,histories=self.run_rows([native,legacy])
        self.assertEqual(len(calls),1)
        self.assertEqual(len(histories),1)
        # Regression: preserve native proof and suppress only the semantically
        # equivalent anonymous copy.
        self.assertEqual(len(result),1)
        self.assertIn("_kambi_observation",result[0])

    def test_conflicting_native_cannot_be_resurrected_by_legacy_alias(self):
        native=dict(ROW,**receipt())
        result,_,_=self.run_rows([native,dict(native,team="wrong"),ROW])
        # An anonymous canonical alias cannot bypass native conflict suppression.
        self.assertEqual(result,[])


    def test_alias_suppression_is_exact_not_fuzzy(self):
        native=dict(ROW,**receipt())
        for change in ({"odds":2.7},{"side":"yes"},{"player":"Boris Petrov"},{"source":"kambi_paf"}):
            with self.subTest(change=change):
                result,_,_=self.run_rows([native,dict(ROW,**change)])
                self.assertEqual(len(result),2)
                self.assertEqual(result[0]["_kambi_observation"]["outcome_id"],"103")
                self.assertNotIn("_kambi_observation",result[1])
        for change in ({"side":"no"},{"market":"Anytime Goalscorer 2+"},
                       {"market":"First half Anytime Goalscorer"}):
            with self.subTest(change=change):
                result,_,_=self.run_rows([native,dict(ROW,**change)])
                self.assertEqual(len(result),1)
                self.assertEqual(result[0]["_kambi_observation"]["outcome_id"],"103")
