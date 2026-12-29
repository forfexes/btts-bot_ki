"""Offline replay of exact live and training player model-role feature blocks."""
import ast, math, re, unicodedata, unittest
from datetime import datetime
from pathlib import Path
from bisect import bisect_left
from unittest.mock import patch
import pandas as pd
import netrattler_ml_player as ml
import netrattler_role_context as rc

def load_tree(path):
    return ast.parse(Path(path).read_text(encoding="utf-8"))
def fn(tree,name):
    return next(n for n in ast.walk(tree) if isinstance(n,ast.FunctionDef) and n.name==name)
def assign(node,name):
    return isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id==name for t in node.targets)
def block(tree,function,start,end):
    node=fn(tree,function)
    for block_node in ast.walk(node):
        body=getattr(block_node,"body",[])
        if not isinstance(body,list): continue
        for i,st in enumerate(body):
            if assign(st,start):
                for j in range(i+1,len(body)):
                    if end(body[j]):
                        return body[i:j]
    raise AssertionError(start)
def exe(nodes,env):
    exec(compile(ast.Module(body=nodes,type_ignores=[]),"actual_role_block","exec"),env)

def training(tree,row,fixtures):
    root=fn(tree,"load_player_prop_training_frame")
    env=dict(pd=pd,unicodedata=unicodedata,re=re,datetime=datetime,bisect_left=bisect_left,
             ELO_BASE=1500,_elo_map={},dfp=pd.DataFrame(fixtures),row=row,feat={})
    exe([fn(tree,"_parse_match_date"),fn(root,"_nt"),fn(root,"_asof_elo"),fn(root,"_event_key")],env)
    for i,st in enumerate(root.body):
        if assign(st,"_event_observations"):
            exe(root.body[i:i+4],env)
            break
    exe(block(tree,"load_player_prop_training_frame","_team",lambda n:isinstance(n,ast.Expr) and isinstance(n.value,ast.Call) and isinstance(n.value.func,ast.Attribute) and n.value.func.attr=="append"),env)
    return env["feat"]

def live(tree,row,*,proven=False,ratings=None,marked=True,category='shots',selected_model=None):
    row=dict(row,category=category,line=1.5)
    name=selected_model or ml.model_for(category,1.5)
    stub=OfflineModel()
    env=dict(row=row,team_elo=rc.team_elo,favorite=rc.favorite,normalize_team_name=None,
             neutral_elo_model_context=getattr(ml,"neutral_elo_model_context",None),
             model_uses_neutral_elo=ml.model_uses_neutral_elo,predict_player_prop=ml.predict_player_prop,
             native_model_lines={id(row):1.5} if proven else {},re=re,
             planned_models={id(row):(name,1.5)},avg_stats={"minutes":{"avg":80,"games":15}})
    exe([fn(tree,"normalize_team_name")],env)
    from contextlib import ExitStack
    with ExitStack() as stack:
        stack.enter_context(patch.object(rc,"_ELO",ratings or {}))
        if marked is not None:
            stack.enter_context(patch.object(ml,"_MODEL_CACHE",{name:stub}))
            stack.enter_context(patch.object(ml,"_NEUTRAL_ELO_MODELS",{name:stub} if marked else {}))
        exe(block(tree,"_ntr_enrich_prop_pool_with_player_ml","match",
                  lambda n:isinstance(n,ast.Try) and any(assign(s,"empirical_p") for s in n.body)),env)
    model_vec=ml.build_player_features(env["avg_stats"],env["context"])[-4:]
    return env["context"],model_vec

class OfflineModel:
    def predict_proba(self,features):
        self.last_features=features[0]
        return [[0.4,0.6]]


class PlayerRoleParity(unittest.TestCase):
    def test_registry_column_order_and_neutral_role_vectors(self):
        train,bot=load_tree("train_model.py"),load_tree("btts_bot.py")
        cols=next(n for n in train.body if assign(n,"PLAYER_FEATURE_COLS"))
        self.assertEqual(ast.literal_eval(cols.value),ml.PLAYER_FEATURE_COLS)
        for team,expected in (("Arsenal",[0,1500,1,1]),("Chelsea",[0,1500,0,0]),("Unknown",[0,1500,.5,.5]),("Arsenal Women",[0,1500,.5,.5])):
            row={"team":team,"match":"Arsenal vs Chelsea","event_id":"123","match_date":pd.Timestamp("2026-12-20"),
                 "league":"League","home_team":"Arsenal","away_team":"Chelsea"}
            ref=training(train,row,[row]);ctx,vec=live(bot,row)
            self.assertEqual([ref[k] for k in ml.PLAYER_FEATURE_COLS[-4:]],expected)
            self.assertEqual(vec,expected)
    def test_verified_native_side_and_contradictory_or_partial_tuple(self):
        bot=load_tree("btts_bot.py")
        row={"team":"Arsenal","match":"Arsenal FC vs Chelsea","home_id":"802","away_id":"803","player_team_id":"802"}
        self.assertEqual(live(bot,row,proven=True)[1],[0,1500,1,1])
        self.assertEqual(live(bot,{**row,"player_team_id":"803"},proven=False)[1],[0,1500,.5,.5])
        self.assertEqual(live(bot,{**row,"player_team_id":None},proven=False)[1],[0,1500,.5,.5])
    def test_preserve_known_or_partial_legacy_rating_context(self):
        bot=load_tree("btts_bot.py")
        row={"team":"Arsenal","match":"Arsenal vs Chelsea"}
        self.assertEqual(live(bot,row,ratings={rc._norm("Arsenal"):1600,rc._norm("Chelsea"):1400})[1],[200,1400,1,1])
        self.assertEqual(live(bot,row,ratings={rc._norm("Chelsea"):1400})[1],[100,1400,1,0])

    def test_actual_native_selector_drives_model_side_without_guessing(self):
        import os
        from datetime import timezone
        from typing import Any, Dict, Iterable
        bot=load_tree("btts_bot.py");builder=load_tree("netrattler_builder_engine.py")
        ns=dict(os=os,re=re,math=math,unicodedata=unicodedata,Any=Any,Dict=Dict,Iterable=Iterable)
        exe([fn(builder,n) for n in ("norm","as_float","is_bookmaker_source","builder_pool_quote_counts","select_player_enrichment_candidates")],ns)
        exe([fn(bot,"normalize_team_name")],ns)
        base=dict(player="Example Player",team="Arsenal",match="Arsenal vs Chelsea",
                  market="Example Player Shots Over 1.5",category="shots",line=2,odds=1.8,
                  source="kambi_ub",fixture_provider="apifootball",fixture_id="100",
                  home_id="10",away_id="11",player_id="21",player_team_id="10",
                  quote_id="kambi:ub:40:41:42:43",quote_observed=True,odds_observed=True,
                  price_estimated=False,quote_observed_at="2099-12-25T15:50:00Z",
                  kickoff="2099-12-25T18:00:00Z",games=15)
        for change,expected in (({},[0,1500,1,1]),({"player_team_id":"11"},[0,1500,.5,.5])):
            row={**base,**change};plan={}
            selected=ns["select_player_enrichment_candidates"]([row],1,ns["normalize_team_name"],
                         now=datetime(2099,12,25,15,51,tzinfo=timezone.utc),model_lines=plan)
            self.assertIs(selected[0],row)
            self.assertEqual(id(row) in plan, not change)
            self.assertEqual(live(bot,row,proven=id(row) in plan)[1],expected)

    def test_legacy_unmarked_model_keeps_existing_numeric_vectors(self):
        bot=load_tree("btts_bot.py")
        for team,expected in (("Arsenal",[0,1500,1,0]),("Chelsea",[0,1500,0,0]),("Unknown",[0,1500,0,0])):
            self.assertEqual(live(bot,{"team":team,"match":"Arsenal vs Chelsea"},marked=False)[1],expected)

class ModelMarkerRoundtrip(unittest.TestCase):
    def training_scope(self, ratings):
        import copy, os, io, base64, pickle, json, numpy as np
        from datetime import timezone
        from unittest.mock import Mock
        from types import SimpleNamespace
        tree=load_tree("train_model.py")
        days=pd.date_range("2026-01-01",periods=110)
        players=[{"source":"qa","event_id":str(i),"match_date":day.date().isoformat(),"league":"qa",
                  "team":"Arsenal","player_id":"1","player_name":"Player QA","minutes":90,
                  "shots":i%2*2,"yellow_cards":0,"home_team":"Arsenal","away_team":"Chelsea"}
                 for i,day in enumerate(days)]
        get=Mock(side_effect=lambda table,*a,**kw:copy.deepcopy(players if table=="player_game_log" else ratings))
        model=OfflineModel()
        env=dict(pd=pd,np=np,os=os,io=io,base64=base64,pickle=pickle,json=json,datetime=datetime,timezone=timezone,
                 re=re,math=math,unicodedata=unicodedata,ELO_BASE=1500,_safe_rest_get=get,
                 TrainingReadError=RuntimeError,_TRAINING_FINGERPRINT="qa-fingerprint",FEATURE_COLS=["legacy_outer_team_cols"],
                 xgb=SimpleNamespace(XGBClassifier=Mock(return_value=model)),
                 _honest_holdout=Mock(return_value=(.15,.75,22)),
                 _safe_fit_classifier=Mock(return_value=model),_keep_existing_model=Mock(return_value=False),
                 SUPABASE_URL="https://example.invalid",SUPABASE_KEY="qa",requests=SimpleNamespace(post=Mock(return_value=Mock(ok=True))))
        constants=[n for n in tree.body if assign(n,"PLAYER_STAT_ALIASES") or assign(n,"PLAYER_FEATURE_COLS")]
        exe(constants+[fn(tree,n) for n in ("_parse_match_date","_ordered_fixture_days","_day_holdout_split","_valid_temporal_evaluation","_skill_meta",
                "load_player_prop_training_frame","train_player_prop_model","save_model_to_supabase")],env)
        frame=env["load_player_prop_training_frame"]()
        self.assertEqual([x.args[0] for x in get.call_args_list],["player_game_log","team_elo_history"])
        return env,frame

    def test_training_frame_and_exact_fitted_subset_marker(self):
        for ratings,wanted in ((None,True),([],True),([{"team_name":"A","rating_date":"bad","elo":1500}],True),
                               ([{"team_name":"Unrelated","rating_date":"2025-01-01","elo":1600}],False)):
            with self.subTest(ratings=ratings):
                env,frame=self.training_scope(ratings)
                self.assertEqual(frame.attrs.get("elo_context")=="neutral_absent",wanted)
                model,meta=env["train_player_prop_model"](frame,"shots",1.5,"player_shots_over15_model")
                self.assertIsNotNone(model)
                self.assertEqual(meta.get("elo_context")=="neutral_absent",wanted)
                if wanted:
                    bad=frame.copy()
                    bad.loc[1,"is_favorite"]=.5
                    _,bad_meta=env["train_player_prop_model"](bad,"shots",1.5,"player_shots_over15_model")
                    self.assertNotIn("elo_context",bad_meta)

    def test_exact_save_load_metadata_and_selected_model_only(self):
        import sys, json, pickle, base64, types
        from unittest.mock import Mock
        env,frame=self.training_scope(None)
        name="player_shots_over15_model"; other="player_sot_over15_model"
        model,meta=env["train_player_prop_model"](frame,"shots",1.5,name)
        # Actual saver embeds metadata in both the documented registry string and model payload.
        with patch.dict(sys.modules,{"netrattler_model_registry_v37":types.SimpleNamespace(register_model=Mock(return_value=False))}):
            env["save_model_to_supabase"](model,meta)
        env["requests"].post.assert_called_once()
        row=env["requests"].post.call_args.kwargs["json"]
        self.assertEqual(json.loads(row["meta"])["elo_context"],"neutral_absent")
        self.assertEqual(pickle.loads(base64.b64decode(row["model_data"]))["meta"],meta)
        legacy={**meta,"model_name":other};legacy.pop("elo_context")
        def model_row(n,db,embedded):
            return {"model_name":n,"meta":json.dumps(db),
                    "model_data":base64.b64encode(pickle.dumps({"model":OfflineModel(),"meta":embedded})).decode()}
        legacy_row=model_row(other,legacy,legacy)
        response=Mock(ok=True,json=lambda:[row,legacy_row])
        with patch.object(ml,"_MODEL_CACHE",{}),patch.object(ml,"_NEUTRAL_ELO_MODELS",{}),patch.object(ml,"_REJECTED",{}), \
             patch.object(ml,"requests",types.SimpleNamespace(get=Mock(return_value=response))):
            self.assertEqual(ml.load_player_models("https://example.invalid","qa",model_names=[name,other]),2)
            ml.requests.get.assert_called_once()
            self.assertTrue(ml.model_uses_neutral_elo(name))
            self.assertFalse(ml.model_uses_neutral_elo(other))
            bot=load_tree("btts_bot.py"); row_feature={"team":"Arsenal","match":"Arsenal vs Chelsea"}
            self.assertEqual(live(bot,row_feature,marked=None,category="shots")[1],[0,1500,1,1])
            self.assertEqual(live(bot,row_feature,marked=None,category="sot")[1],[0,1500,1,0])
            self.assertEqual(ml._MODEL_CACHE[name].last_features[-4:],[0,1500,1,1])
            self.assertEqual(ml._MODEL_CACHE[other].last_features[-4:],[0,1500,1,0])
            # Replacing a selected model with mismatched or absent marker clears its old evidence.
            shadow={**meta};shadow.pop("elo_context")
            for db,embedded in ((meta,shadow),(shadow,meta),({**meta,"model_name":other},meta),
                                ({**meta,"feature_cols":["invalid"]},meta),(shadow,shadow)):
                response.json=lambda:[model_row(name,db,embedded)]
                ml.load_player_models("https://example.invalid","qa",model_names=[name],force=True)
                self.assertFalse(ml.model_uses_neutral_elo(name))
                self.assertEqual(live(bot,row_feature,marked=None,category="shots")[1],[0,1500,1,0])

            # Stale in-memory metadata cannot transfer to another object.
            ml._NEUTRAL_ELO_MODELS[name]=OfflineModel()
            self.assertFalse(ml.model_uses_neutral_elo(name))
            # The existing quality rejection remains decisive and cannot load a marker.
            invalid={**meta,"no_skill":True}
            response.json=lambda:[model_row(name,invalid,invalid)]
            ml.load_player_models("https://example.invalid","qa",model_names=[name],force=True)
            self.assertFalse(ml.model_uses_neutral_elo(name))
            self.assertNotIn(name,ml._MODEL_CACHE)
            self.assertIn(name,ml._REJECTED)
