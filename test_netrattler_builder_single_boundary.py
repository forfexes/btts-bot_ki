"""Offline selection/delivery contract: compatibility singles are not Builders."""
import copy
from unittest import TestCase,main
from unittest.mock import Mock,patch
from dataclasses import replace
import netrattler_builder_engine as E
import netrattler_builder_styles as S
import netrattler_builder_limit as L

DAY="2099-12-29"
ROW={"player":"Synthetic Player","team":"Home","match":"Home vs Away","league":"Test",
     "market":"1+ SOT","category":"sot","line":.5,"odds":1.9,"source":"kambi_ub",
     "model_prob":.65,"probability":.65,"hit_rate":.8,"games":15,"fixture_id":"101",
     "player_id":"10","player_team_id":"1","home_id":"1","away_id":"2","quote_id":"synthetic",
     "quote_observed":True,"odds_observed":True,"price_estimated":False,
     "quote_observed_at":"2099-12-29T10:00:00Z","kickoff":"2099-12-29T18:00:00Z"}

class SingleBoundary(TestCase):
    def test_actual_compat_generation_remains_but_single_never_delivered(self):
        raw=[dict(ROW)]; orig=copy.deepcopy(raw)
        text=Mock(return_value=None); photo=Mock(return_value=None); logs=[]
        with patch.dict(E.os.environ,{"NETRATTLER_BUILDER_STRICT_EDGE":"false",
                 "NETRATTLER_PROP_PROB_SHRINK":"1","NETRATTLER_BUILDER_MIN_GAMES":"0"},clear=True), \
             patch.dict(E.LEG_HISTORY,{(E.norm(ROW["player"]),"sot"):[1]*15},clear=True), \
             patch.dict(E._STYLE_HEALTH_CACHE,{},clear=True), \
             patch.object(E.requests,"get",side_effect=AssertionError("offline")), \
             patch.object(E.requests,"post",side_effect=AssertionError("offline")), \
             patch.object(E,"build_builder_picks",S.build_builder_picks), \
             patch.object(L,"at_limit",return_value=False) as limit,patch.object(E,"builder_pick_exists",return_value=False) as exists, \
             patch.object(E,"persist_builder_pick") as persist,patch.object(E,"format_builder_message",return_value="synthetic") as formatter:
            single=S.build_builder_picks(raw,match_date=DAY)
            self.assertEqual([(p.style,p.variant,p.leg_count) for p in single],
                             [("EINZELWETTE SCHUSS AUFS TOR","1 LEG",1)])
            sent,out=E.run_builder_engine(raw,text,match_date=DAY,send_pick=photo,
                       logger=logs.append,leg_filter=lambda leg:True)
            for m in (limit,exists,persist,formatter,text,photo):m.assert_not_called()
            self.assertEqual((sent,out),(0,[]))
        self.assertEqual(raw,orig)
        self.assertEqual(E.FUNNEL["single_prop_candidates_not_builder"],1)
        self.assertEqual(E.FUNNEL["generated"]["_single_prop_tips"],1)
        self.assertTrue(any("generated=0 · single_prop_candidates_not_builder=1" in line for line in logs))
        self.assertTrue(any("card-gate passed=1" in line for line in logs))
    def test_valid_multi_pick_path_and_order_unchanged_malformed_excluded(self):
        a=E.PropLeg("A","Home","Home vs Away","Test","1+ shots","shots",.5,1.9,.65,"kambi_ub",hit_rate=.9)
        b=replace(a,player="B")
        c=replace(a,player="C",match="Other vs Opponent",hit_rate=.8)
        d=replace(c,player="D")
        good1=E.BuilderPick("first","TEST","2L",[a,b],3.61,.1,False,DAY)
        good2=E.BuilderPick("second","TEST","2L",[c,d],3.61,.1,False,DAY)
        single=replace(good1,builder_id="single",style="EINZELWETTE",legs=[a])
        empty=replace(good1,builder_id="empty",legs=[])
        malformed=[replace(good1,builder_id="bad1",legs=None),replace(good1,builder_id="bad2",legs="xx"),
                   replace(good1,builder_id="bad3",legs=[None,None]),{"legs":[a,b]}]
        def replay(picks):
            photo=Mock(return_value=123); logs=[]
            with patch.object(E,"deduplicate_props",return_value=[]), \
                 patch.object(E,"build_builder_picks",return_value=picks) as selection, \
                 patch.object(L,"at_limit",return_value=False) as limit, \
                 patch.object(E,"builder_pick_exists",return_value=False) as exists, \
                 patch.object(E,"persist_builder_pick",return_value=True) as persist, \
                 patch.object(E,"format_builder_message",side_effect=lambda p:p.builder_id) as formatter:
                result=E.run_builder_engine([],Mock(),match_date=DAY,send_pick=photo,logger=logs.append)
            selection.assert_called_once_with([],None,DAY)
            return result,[m.call_args_list for m in (limit,exists,persist,formatter,photo)],logs,dict(E.FUNNEL)
        baseline=replay([good2,good1])
        mixed=replay([single,good2,empty,*malformed,good1])
        self.assertEqual(baseline[:2],mixed[:2])
        self.assertEqual(mixed[0],(2,[good1,good2]))
        self.assertEqual(mixed[3]["single_prop_candidates_not_builder"],1)
        self.assertEqual(mixed[3]["empty_candidates_not_builder"],1)
        self.assertEqual(mixed[3]["malformed_candidates_not_builder"],4)
        self.assertTrue(any("generated=2 · single_prop_candidates_not_builder=1" in line for line in mixed[2]))
if __name__=="__main__":main()
