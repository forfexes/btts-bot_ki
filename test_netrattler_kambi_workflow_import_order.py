"""Offline replay of the Kambi-relevant import order in both real workflow commands.

Never execute shell/YAML text or btts_bot.main. The YAML AST identifies the
three relevant actions; only the allowlisted Python operations below run.
Other deployment installs and btts_bot are deliberately not executed.
"""
import ast
import importlib
import os
from pathlib import Path
import shlex
import subprocess
import sys
import re
import types
from datetime import datetime
from contextlib import ExitStack
from unittest.mock import patch

import unittest
import yaml

ROOT = Path(__file__).resolve().parent
WORKFLOWS = ("btts_tips.yml", "netrattler_ai_master_v35.yml")


def workflow_actions(filename):
    workflow = yaml.load((ROOT / ".github/workflows" / filename).read_text(), Loader=yaml.BaseLoader)
    commands = []
    for job in workflow["jobs"].values():
        for step in job.get("steps", []):
            for line in step.get("run", "").splitlines():
                line = line.strip()
                if line.startswith("python -c ") and "guard.main()" in line:
                    args = shlex.split(line)
                    assert args[:2] == ["python", "-c"] and len(args) == 3
                    commands.append(ast.parse(args[2]).body)
    assert len(commands) == 1, filename
    nodes = commands[0]
    aliases = {}
    actions = []
    positions = {}
    for index, node in enumerate(nodes):
        if isinstance(node, ast.Import):
            for entry in node.names:
                assert entry.asname or "." not in entry.name
                aliases[entry.asname or entry.name] = entry.name
                if entry.name in {"netrattler_runtime_patch", "netrattler_builder_guard", "btts_bot"}:
                    assert entry.name not in positions
                    positions[entry.name] = index
                    actions.append(entry.name)
        elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            call = node.value
            if isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name):
                module = aliases.get(call.func.value.id)
                if module == "netrattler_runtime_patch" and call.func.attr == "install_pre_guard":
                    assert not call.args and not call.keywords
                    assert "install_pre_guard" not in positions
                    positions["install_pre_guard"] = index
                    actions.append("install_pre_guard")
    assert actions == ["netrattler_runtime_patch", "install_pre_guard", "btts_bot", "netrattler_builder_guard"], filename
    return actions


class WorkflowImportChain(unittest.TestCase):
    def test_both_workflow_import_chains(self):
        for filename in WORKFLOWS:
            with self.subTest(filename=filename):
                workflow_actions(filename)
                # Fresh interpreter prevents another test importing guard too early.
                proc = subprocess.run([sys.executable, str(Path(__file__).resolve()), filename],
                                      cwd=ROOT, env={"PATH": os.environ.get("PATH", ""), "PYTHONNOUSERSITE":"1"},
                                      capture_output=True, text=True, timeout=30)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


def replay(filename):
    # Explicitly refuse network even if imported modules acquire one in future.
    import socket
    def no_network(*args, **kwargs):
        raise AssertionError("Unexpected network call in offline workflow QA")
    with ExitStack() as stack:
        stack.enter_context(patch.object(socket.socket, "connect", no_network))
        stack.enter_context(patch.object(socket.socket, "connect_ex", no_network))
        stack.enter_context(patch.object(socket, "create_connection", no_network))
        stack.enter_context(patch("requests.sessions.Session.request", side_effect=no_network))
        runtime = guard = None
        for action in workflow_actions(filename):
            if action == "netrattler_runtime_patch":
                runtime = importlib.import_module(action)
            elif action == "install_pre_guard":
                assert "netrattler_builder_guard" not in sys.modules
                runtime.install_pre_guard()
            elif action == "btts_bot":
                # Deliberately never import/execute the production monolith.
                continue
            elif action == "netrattler_builder_guard":
                guard = importlib.import_module(action)
        import netrattler_prop_sources as sources
        assert guard._orig_fetch_kambi_player_props is runtime.fetch_kambi_player_props_rich
        assert sources.fetch_kambi_player_props is guard.fetch_kambi_player_props_safe

        from test_netrattler_kambi_builder_receipt import EVENT, OFFER, START, SEEN, NOW, api, same
        from netrattler_kambi_builder_receipt import attach_kambi_receipts
        for name, value in {"_KAMBI_HOSTS":["https://example.test"], "_KAMBI_BRANDS":["ub"],
                            "_KAMBI_LIST_CACHE":{}, "X1_SNAPSHOT":[]}.items():
            stack.enter_context(patch.object(sources,name,value))
        from test_netrattler_kambi_builder_receipt import OUTCOME
        import netrattler_builder_engine as builder
        # Three independently scoped native outcomes from the existing test-only
        # envelope; IDs/markets for booking and saves are synthetic variants.
        offers = [OFFER,
                  {**OFFER, "id":112, "criterion":{"label":"To Be Booked"},
                   "outcomes":[{**OUTCOME,"id":113,"betOfferId":112}]},
                  {**OFFER, "id":122, "criterion":{"label":"Player Saves"},
                   "outcomes":[{**OUTCOME,"id":123,"betOfferId":122,
                                "label":"Over 2.5","type":"OT_OVER","line":2500}]}]
        for name, value in {"_get_json":{"events":[{"event":EVENT}]},
                            "_kambi_prop_offer":({"events":[EVENT],"betOffers":offers},SEEN),
                            "fetch_1xbet_player_props":[], "fetch_oddspedia_player_props":[],
                            "fetch_footymetrics_player_props":[]}.items():
            stack.enter_context(patch.object(sources,name,return_value=value))
        stack.enter_context(patch.dict(os.environ,{"NETRATTLER_PROP_WORKERS":"1"},clear=True))
        fx=[{"home":"Pafos FC","away":"Hearts","kickoff":START}]
        observed=[]
        expected={"score":("Anytime Goalscorer",.5,"kambi:ub:101:102:103:104"),
                  "yellow_cards":("To Be Booked",.5,"kambi:ub:101:112:113:104"),
                  "saves":("Player Saves",2.5,"kambi:ub:101:122:123:104")}
        def prepare(rows):
            assert len(rows)==3
            for row in rows:
                assert all(row[field]==row["_kambi_observation"][field] for field in ("category","market","line","odds"))
                assert (row["market"],row["line"])==expected[row["category"]][:2]
            observed.append(attach_kambi_receipts(rows,get=api(),same_club=same,now=NOW))
        rows=sources.collect_extra_player_props(fx,prepare_receipts=prepare)
        assert len(rows)==3 and observed==[{"resolved":3,"requests":3,"rejected":{}}]
        for row in rows:
            assert row["quote_id"]==expected[row["category"]][2] and "_kambi_observation" not in row
        assert {r["category"]:guard._sanitize_row(r)["category"] for r in rows}=={"score":"score","yellow_cards":"yellow_cards","saves":"goalkeeper_saves"}
        assert {r["category"]:guard._sanitize_row(r)["market"] for r in rows}=={"score":"To Score","yellow_cards":"To Get a Card","saves":"Player Saves"}

        # Actual pool bridge functions, loaded without the production bot startup.
        dispatch=types.ModuleType("netrattler_candidate_dispatch")
        tree=ast.parse((ROOT/"netrattler_candidate_dispatch.py").read_text())
        nodes=[n for n in tree.body if
               (isinstance(n,ast.Assign) and any(isinstance(k,ast.Name) and k.id=="RECEIPT_FIELDS" for k in n.targets))
               or (isinstance(n,ast.FunctionDef) and n.name=="receipt_fields")]
        exec(compile(ast.Module(body=nodes,type_ignores=[]),"<receipt fields>","exec"),dispatch.__dict__)
        stack.enter_context(patch.dict(sys.modules,{"netrattler_candidate_dispatch":dispatch}))
        tree=ast.parse((ROOT/"btts_bot.py").read_text())
        names={"_ntr_market_line","_ntr_collect_prop","_ntr_ingest_provider_prop","run_pinnacle_props_bot"}
        defs={n.name:n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names}
        converter=next(n for n in ast.walk(defs.pop("run_pinnacle_props_bot"))
                       if isinstance(n,ast.FunctionDef) and n.name=="_convert_extra_prop")
        pool=[]
        ns={"re":re,"receipt_fields":dispatch.receipt_fields,"_NTR_BUILDER_PROP_POOL":pool,
            "_ntr_pool_norm":lambda value:str(value or "").casefold()}
        exec(compile(ast.Module(body=[*defs.values(),converter],type_ignores=[]),"<actual pool>","exec"),ns)
        for row in rows:
            converted=ns["_convert_extra_prop"](row)
            converted["_cat"]=row["category"]
            ns["_ntr_ingest_provider_prop"](converted)
        assert len(pool)==3
        for row in pool:
            assert row["quote_id"]==expected[row["category"]][2]
            assert row["line"]==int(expected[row["category"]][1])+1
            assert guard.normalize_prop_safe(row) is None
            assert builder._LAST_REJECT[0]=="g_unmodelled"
        stats={}
        model_lines={}
        chosen=builder.select_player_enrichment_candidates(pool,3,lambda x:str(x).casefold(),
            now=datetime.fromisoformat(NOW.replace("Z","+00:00")),stats=stats,model_lines=model_lines)
        assert len(chosen)==3 and stats["receipt_candidates"]==stats["receipt_selected"]==3
        assert model_lines=={}  # No new model target granted in this patch
        # A synthetic independent probability only tests existing normalization;
        # it is not a measured history, not production model or card evidence.
        for row in chosen:
            leg=guard.normalize_prop_safe(dict(row, model_prob=.5, games=15))
            assert leg and leg.quote_id==row["quote_id"] and leg.odds==row["odds"]
            assert leg.category=={"score":"score","yellow_cards":"yellow_cards","saves":"goalkeeper_saves"}[row["category"]]
            if row["category"]!="saves":
                assert leg.line==.5
                assert leg.market=={"score":"To Score","yellow_cards":"To Get a Card"}[row["category"]]
            else:
                assert leg.line==3
        # Known bad binary contracts still fail before receipt attachment.
        from test_netrattler_kambi_builder_receipt import ROW, receipt
        native=dict(ROW,**receipt())
        for change in ({"market":"First half Anytime Goalscorer"},
                       {"market":"Anytime Goalscorer 2+"},{"side":"No"},
                       {"player":"Over 0.5"}):
            assert guard._sanitize_row(dict(native,**change)) is None
        for change in ({"market":"To Score"},{"line":1.0},{"odds":2.7}):
            candidate=guard._sanitize_row(dict(native,**change))
            assert candidate is not None
            result=attach_kambi_receipts([candidate],get=api(),same_club=same,now=NOW)
            assert result=={"resolved":0,"requests":0,"rejected":{"normalized_row_mismatch":1}}
        # Already bound ID and legacy no-observation behavior are unchanged.
        assert guard._sanitize_row(dict(native,fixture_id="801"))["market"]=="To Score"
        assert guard._sanitize_row(ROW)["market"]=="To Score"
        for row in chosen:
            assert guard.normalize_prop_safe(dict(row, model_prob=.5,games=15,price_estimated=True)) is None
            assert guard.normalize_prop_safe(dict(row, model_prob=.5,games=15,odds=1.0)) is None
        # Missing observed proof cannot be repaired by the label change.
        blocked=[]
        sources.collect_extra_player_props(fx,prepare_receipts=lambda rr:blocked.extend(rr) or
            attach_kambi_receipts(rr,get=api(fixtures=[]),same_club=same,now=NOW))
        assert len(blocked)==3 and all("quote_id" not in r for r in blocked)


if __name__ == "__main__":
    replay(sys.argv[1])
