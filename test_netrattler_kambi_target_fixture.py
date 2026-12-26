"""Exact requested Kambi target fixture binding. All provider I/O mocked."""
import ast
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from contextlib import ExitStack
import os
import re
from copy import deepcopy

import netrattler_prop_sources as sources
from netrattler_kambi_builder_receipt import attach_kambi_receipts
from netrattler_crest_identity import same_club
from netrattler_runtime_patch import fetch_kambi_player_props_rich

SEEN = "2026-12-20T14:50:00Z"
NOW = "2026-12-20T14:55:00Z"
START = "2026-12-20T15:30:00Z"
WRONG_START = "2026-12-21T15:30:00Z"
HOME, AWAY = "Pafos FC", "Hearts"
EVENT = {"id": 101, "homeName": HOME, "awayName": AWAY, "start": START, "state": "NOT_STARTED"}
WRONG = {**EVENT, "id": 109, "start": WRONG_START}
OUTCOME = {"id": 103, "betOfferId": 102, "eventParticipantId": 104, "participant": "Sabah Kerjota",
           "status": "OPEN", "changedDate": "2026-12-20T10:00:00Z", "label": "Yes", "type": "OT_YES",
           "odds": 2600}
OFFER = {"id": 102, "eventId": 101, "criterion": {"label": "Anytime Goalscorer"}, "outcomes": [OUTCOME]}
FIXTURE = {"fixture": {"id": 801, "date": START, "status": {"short": "NS"}},
           "teams": {"home": {"id": 802, "name": HOME}, "away": {"id": 803, "name": AWAY}},
           "league": {"id": 39, "season": 2026}}
TARGET = {"home": HOME, "away": AWAY, "source": "api-football", "time_utc": START,
          "match_id": 801, "home_id": 802, "away_id": 803, "league_id": 39, "season": 2026}


def official(fix, calls):
    def get(path, params):
        calls.append((path, params))
        if path == "/fixtures":
            return [fix]
        tid = params["team"]
        return [{"team": {"id": int(tid)}, "players": [{"id": 902, "name": "Other Player"}]
                  if tid == "802" else [{"id": 901, "name": "Sabah Kerjota"}]}]
    return get


def target_block(fixtures):
    """Execute the actual production supplement context extraction (no main import)."""
    tree = ast.parse(Path("btts_bot.py").read_text(encoding="utf-8"))
    func = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "run_pinnacle_props_bot")
    branch = next(n for n in func.body if isinstance(n, ast.Try) and any(
        isinstance(st, ast.Assign) and isinstance(st.targets[0], ast.Tuple)
        and [getattr(x, "id", "") for x in st.targets[0].elts] == ["_fx", "_seen_fx"] for st in n.body))
    index = next(i for i, st in enumerate(branch.body) if isinstance(st, ast.Assign)
                 and isinstance(st.targets[0], ast.Tuple)
                 and [getattr(x, "id", "") for x in st.targets[0].elts] == ["_fx", "_seen_fx"])
    norm = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "normalize_team_name")
    env = dict(fixtures_cache=fixtures, re=re, same_club=same_club,
               kambi_target_context=sources.kambi_target_context,
               merge_kambi_target_context=sources.merge_kambi_target_context)
    exec(compile(ast.Module(body=[norm, *branch.body[index:index+3]], type_ignores=[]), "btts_bot_target", "exec"), env)
    return env["_fx"]



def install_actual_guard_wrapper():
    """Execute the production guard's source-wrapper install, not its later bot hooks."""
    tree = ast.parse(Path("netrattler_builder_guard.py").read_text(encoding="utf-8"))
    prefix = []
    for node in tree.body:
        if isinstance(node, ast.Import) and any(a.name in ("netrattler_builder_engine", "netrattler_ml_player") for a in node.names):
            continue
        if isinstance(node, ast.ImportFrom) and node.module == "netrattler_pinnacle_native_odds":
            continue
        prefix.append(node)
        if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Attribute) and target.attr == "fetch_kambi_player_props"
                for target in node.targets):
            break
    from types import SimpleNamespace
    builder_tree = ast.parse(Path("netrattler_builder_engine.py").read_text(encoding="utf-8"))
    categories = next(n for n in builder_tree.body if isinstance(n, ast.Assign)
                      and any(isinstance(target, ast.Name) and target.id == "PLAYER_CATEGORIES" for target in n.targets))
    env = {"builder": SimpleNamespace(PLAYER_CATEGORIES=ast.literal_eval(categories.value))}
    exec(compile(ast.Module(body=prefix, type_ignores=[]), "actual_guard_install", "exec"), env)
    return env

class KambiRequestedFixture(TestCase):
    def test_actual_guard_install_preserves_requested_target_through_rich_source(self):
        import sys
        import netrattler_runtime_patch as runtime
        from unittest.mock import Mock
        target=target_block({"League":[TARGET]})
        sot_outcome={**OUTCOME,"type":"OT_OVER","label":"Over 1.5","line":1500}
        sot_offer={**OFFER,"criterion":{"label":"Player Shots on Target"},"outcomes":[sot_outcome]}
        with ExitStack() as stack:
            stack.enter_context(patch.object(runtime,"_PRE_INSTALLED",False))
            stack.enter_context(patch.object(sources,"fetch_kambi_player_props",sources.fetch_kambi_player_props))
            stack.enter_context(patch.object(sys.modules[__name__],"OFFER",sot_offer))
            runtime.install_pre_guard()
            guard=install_actual_guard_wrapper()
            self.assertIs(sources.fetch_kambi_player_props,guard["fetch_kambi_player_props_safe"])
            rows,calls,reports,detail=self.run_collector(target,[WRONG,EVENT])
            self.assertEqual(detail,1)
            self.assertEqual([path for path,_ in calls],["/fixtures","/players/squads","/players/squads"])
            self.assertEqual(rows[0]["quote_id"],"kambi:ub:101:102:103:104")
            self.assertEqual(rows[0]["category"],"sot")
            self.assertEqual(reports[0]["resolved"],1)
            self.assertEqual(self.run_collector(target,[WRONG]),([],[],[],0))
            self.assertEqual(self.run_collector([{"home":HOME,"away":AWAY}],[EVENT]),([],[],[],0))
            original=Mock(return_value=[])
            guard["_orig_fetch_kambi_player_props"]=original
            sources.fetch_kambi_player_props(HOME,AWAY,brand="ub")
            original.assert_called_once_with(HOME,AWAY,brand="ub")
            original.reset_mock()
            sources.fetch_kambi_player_props(HOME,AWAY,brand="ub",expected_kickoff="bad")
            original.assert_called_once_with(HOME,AWAY,brand="ub",expected_kickoff="bad")

    def test_actual_production_target_block_retains_native_fields_and_rejects_conflict(self):
        one = target_block({"League": [TARGET]})[0]["_kambi_target"]
        self.assertEqual(one, {"kickoff": "2026-12-20T15:30:00+00:00", "native": {
            "fixture_id": "801", "home_id": "802", "away_id": "803", "league_id": "39", "season": "2026"}})
        other = {"home": HOME, "away": AWAY, "source": "pinnacle", "kickoff": WRONG_START}
        self.assertIsNone(target_block({"League": [TARGET, other]})[0]["_kambi_target"])
        equiv = {**other, "kickoff": "2026-12-20T16:30:00+01:00"}
        self.assertEqual(target_block({"League": [equiv, TARGET]})[0]["_kambi_target"], one)
        for change in ({"time_utc":"2026-12-20T15:30:00"}, {"kickoff":WRONG_START}, {"home_id":None},
                       {"fixture_id":999}, {"season":0}):
            self.assertIsNone(sources.kambi_target_context(dict(TARGET,**change)))

    def test_actual_selector_and_detail_wrong_event_old_path_reproduced(self):
        wrong_offer={**OFFER, "eventId": 109}
        with patch.object(sources, "_KAMBI_HOSTS", ["https://example.test"]), \
             patch.object(sources, "_KAMBI_LIST_CACHE", {}), \
             patch.object(sources, "_get_json", return_value={"events":[{"event":WRONG}]}), \
             patch.object(sources, "_kambi_prop_offer", return_value=({"events":[WRONG],"betOffers":[wrong_offer]},SEEN)) as detail:
            old=sources.fetch_kambi_player_props(HOME,AWAY,brand="ub")
            self.assertEqual(old[0]["_kambi_observation"]["event_id"],"109")
            detail.reset_mock()
            self.assertEqual(sources.fetch_kambi_player_props(HOME,AWAY,brand="ub",expected_kickoff=START),[])
            detail.assert_not_called()
        # Two separate matches share ordered names: select precisely by UTC instant.
        with patch.object(sources, "_KAMBI_HOSTS", ["https://example.test"]), \
             patch.object(sources, "_KAMBI_LIST_CACHE", {}), \
             patch.object(sources, "_get_json", return_value={"events":[{"event":WRONG},{"event":EVENT}]}), \
             patch.object(sources, "_kambi_prop_offer", return_value=({"events":[EVENT],"betOffers":[OFFER]},SEEN)) as detail:
            self.assertEqual(sources.fetch_kambi_player_props(HOME,AWAY,brand="ub"),[])
            rows=sources.fetch_kambi_player_props(HOME,AWAY,brand="ub",expected_kickoff="2026-12-20T16:30:00+01:00")
            self.assertEqual(rows[0]["_kambi_observation"]["event_id"],"101")
            self.assertEqual(detail.call_count,1)

    def run_collector(self,target,events,fixture=FIXTURE):
        calls=[]; reports=[]
        with ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ,{"NETRATTLER_PROP_WORKERS":"1"},clear=True))
            for name,value in {"_KAMBI_HOSTS":["https://example.test"],"_KAMBI_BRANDS":["ub"],
                               "_KAMBI_LIST_CACHE":{},"X1_SNAPSHOT":[]}.items():
                stack.enter_context(patch.object(sources,name,value))
            stack.enter_context(patch.object(sources,"_get_json",return_value={"events":[{"event":e} for e in events]}))
            detail=stack.enter_context(patch.object(sources,"_kambi_prop_offer",return_value=({"events":[EVENT],"betOffers":[OFFER]},SEEN)))
            for name in ("fetch_1xbet_player_props","fetch_oddspedia_player_props","fetch_footymetrics_player_props"):
                stack.enter_context(patch.object(sources,name,return_value=[]))
            rows=sources.collect_extra_player_props(target,prepare_receipts=lambda vals:reports.append(
                attach_kambi_receipts(vals,get=official(fixture,calls),same_club=lambda a,b:a==b,now=NOW)))
            return rows,calls,reports,detail.call_count

    def test_actual_wrapper_chain_reuses_one_exact_day_and_two_squads(self):
        target=target_block({"League":[TARGET]})
        rows,calls,reports,detail=self.run_collector(target,[WRONG,EVENT])
        self.assertEqual(detail,1)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["quote_id"],"kambi:ub:101:102:103:104")
        self.assertNotIn("_kambi_target",rows[0])
        self.assertEqual([path for path,_ in calls],["/fixtures","/players/squads","/players/squads"])
        self.assertEqual(reports[0]["resolved"],1)
        for edit in ({"fixture":{"id":999,"date":START,"status":{"short":"NS"}}}, {"league":{"id":40,"season":2026}},
                     {"league":{"id":39,"season":2025}}):
            rows,calls,reports,detail=self.run_collector(target,[EVENT],{**FIXTURE,**edit})
            self.assertEqual([path for path,_ in calls],["/fixtures"])
            self.assertEqual(reports[0]["rejected"],{"requested_fixture_native_identity_mismatch":1})
            self.assertNotIn("quote_id",rows[0])

    def test_missing_or_wrong_target_never_requests_detail_or_native_receipt(self):
        for target,events in (([{"home":HOME,"away":AWAY}], [EVENT]),
                              (target_block({"League":[TARGET]}), [WRONG])):
            rows,calls,reports,detail=self.run_collector(target,events)
            self.assertEqual((rows,calls,reports,detail),([],[],[],0))

    def test_no_match_shape_evidence_uses_same_single_daily_payload(self):
        target=target_block({"League":[TARGET]})
        examples=(
            ({"fixture":{"id":801,"date":START,"status":{"short":"P"}}},"ordered_pair_exact_time_non_ns"),
            ({"fixture":{"id":801,"date":WRONG_START,"status":{"short":"NS"}}},"ordered_pair_other_time"),
            ({"teams":{"home":{"id":802,"name":HOME},"away":{"id":803,"name":"Different FC"}}},"one_ordered_club_at_exact_time"),
            ({"teams":{"home":{"id":802,"name":"Other FC"},"away":{"id":803,"name":"Different FC"}}},"no_ordered_pair_or_one_club_at_time"),
        )
        for edit,shape in examples:
            rows,calls,reports,_=self.run_collector(target,[EVENT],{**FIXTURE,**edit})
            self.assertEqual([path for path,_ in calls],["/fixtures"])
            self.assertEqual(reports[0]["official_fixture_no_match_shape"],{shape:1})
            self.assertNotIn("quote_id",rows[0])

    def test_actual_runtime_installed_rich_provider_uses_same_bound_target(self):
        target=target_block({"League":[TARGET]})
        with patch.object(sources,"fetch_kambi_player_props",fetch_kambi_player_props_rich):
            rows,calls,reports,detail=self.run_collector(target,[WRONG,EVENT])
            self.assertEqual(detail,1)
            self.assertEqual([path for path,_ in calls],["/fixtures","/players/squads","/players/squads"])
            self.assertEqual(rows[0]["quote_id"],"kambi:ub:101:102:103:104")
            rows,calls,reports,detail=self.run_collector(target,[WRONG])
            self.assertEqual((rows,calls,reports,detail),([],[],[],0))

    def test_malformed_no_match_diagnostic_does_not_add_failure(self):
        # Different kickoff means the original matching gate never accesses
        # the malformed home field. The optional diagnostic must not crash.
        malformed={**FIXTURE,"fixture":{"id":801,"date":WRONG_START,"status":{"short":"NS"}},
                   "teams":{"home":["bad"],"away":{"id":803,"name":AWAY}}}
        rows,calls,reports,_=self.run_collector(target_block({"League":[TARGET]}),[EVENT],malformed)
        self.assertEqual([path for path,_ in calls],["/fixtures"])
        self.assertEqual(reports[0]["official_fixture_no_match_shape"],{"malformed_rows_unclassified":1})
        self.assertNotIn("quote_id",rows[0])
        valid,calls,reports,_=self.run_collector(target_block({"League":[TARGET]}),[EVENT])
        self.assertEqual(valid[0]["quote_id"],"kambi:ub:101:102:103:104")
        self.assertEqual([path for path,_ in calls],["/fixtures","/players/squads","/players/squads"])

    def test_invalid_explicit_target_stops_both_parsers_before_list_lookup(self):
        for parser in (sources.fetch_kambi_player_props,fetch_kambi_player_props_rich):
            with patch.object(sources,"_get_json") as get, patch.object(sources,"_kambi_prop_offer") as detail:
                self.assertEqual(parser(HOME,AWAY,brand="ub",expected_kickoff="2026-12-20T15:30:00"),[])
                get.assert_not_called()
                detail.assert_not_called()

    def test_colliding_display_key_cannot_choose_between_native_targets(self):
        target=[dict(TARGET),dict(TARGET,match_id=999)]
        rows,calls,reports,_=self.run_collector(target,[EVENT])
        self.assertEqual((rows,calls,reports),([],[],[]))

    def test_known_date_only_placeholders_do_not_veto_real_aware_target(self):
        real={"home":HOME,"away":AWAY,"source":"pinnacle","kickoff":START}
        expected={"kickoff":"2026-12-20T15:30:00+00:00"}
        placeholders=[
            {"home":HOME,"away":AWAY,"source":"sofascore_pw","time_local":"TBD","time_utc":"2026-12-20T12:00:00Z"},
            {"home":HOME,"away":AWAY,"source":"martj42","match_id":"m42_42","time_local":"TBD","time_utc":"2026-12-20T18:00:00Z"},
            {"home":HOME,"away":AWAY,"source":"api-football","time":"2026-12-20 15:30"},
            {"home":HOME,"away":AWAY,"source":"pinnacle","kickoff":"TBD"},
        ]
        for unknown in placeholders:
            self.assertEqual(sources.kambi_target_context(unknown),{"unknown":True})
            for pair in ([unknown,real],[real,unknown]):
                self.assertEqual(target_block({"League":pair})[0]["_kambi_target"],expected)
            rows,calls,reports,detail=self.run_collector(target_block({"League":[unknown]}),[EVENT])
            self.assertEqual((rows,calls,reports,detail),([],[],[],0))
        # A literal TBD is unknown, not a contradiction of another actual
        # field. A malformed explicit timestamp remains fail-closed.
        self.assertEqual(sources.kambi_target_context(dict(real,kickoff="TBD",time_utc=START)),expected)
        self.assertIsNone(sources.kambi_target_context(dict(real,kickoff="broken",time_utc=START)))
        self.assertIsNone(sources.kambi_target_context(dict(real,kickoff="2026-12-20T15:30:00",time_utc=START)))
        self.assertIsNone(sources.kambi_target_context(dict(real,time_utc=WRONG_START)))

    def test_source_proven_fallback_sidecar_is_object_and_value_bound(self):
        fallback={"home":HOME,"away":AWAY,"source":"sofascore","time_utc":"2026-12-20T00:00:00Z","time_local":"01:00"}
        real={"home":HOME,"away":AWAY,"source":"pinnacle","kickoff":START}
        with patch.object(sources,"_KAMBI_PLACEHOLDER_ROWS",{}), patch.object(sources,"_KAMBI_PLACEHOLDER_MAX",2):
            before=deepcopy(fallback)
            sources.remember_kambi_placeholder(fallback)
            self.assertEqual(fallback,before) # ordinary fixture row unchanged
            self.assertEqual(sources.kambi_target_context(fallback),{"unknown":True})
            self.assertIsNone(target_block({"League":[deepcopy(fallback),real]})[0]["_kambi_target"])
            self.assertEqual(target_block({"League":[fallback,real]})[0]["_kambi_target"],{"kickoff":"2026-12-20T15:30:00+00:00"})
            malformed=dict(fallback)
            sources.remember_kambi_placeholder(malformed,malformed=True)
            self.assertIsNone(sources.kambi_target_context(malformed))
            fallback["time_utc"]=START
            self.assertEqual(sources.kambi_target_context(fallback),{"kickoff":"2026-12-20T15:30:00+00:00"})
            for index in range(4):
                sources.remember_kambi_placeholder(dict(before,tag=index))
            self.assertLessEqual(len(sources._KAMBI_PLACEHOLDER_ROWS),2)

    def test_real_placeholder_hour_and_native_unknown_conflicts_are_not_ignored(self):
        real={"home":HOME,"away":AWAY,"source":"pinnacle","kickoff":START}
        real_noon={"home":HOME,"away":AWAY,"source":"sofascore_pw","time_local":"TBD",
                   "time_utc":"2026-12-20T12:00:00Z","home_id":802,"away_id":803}
        self.assertIsNone(target_block({"League":[real,real_noon]})[0]["_kambi_target"])
        unknown_native=dict(TARGET,time_utc="TBD",match_id=999)
        self.assertIsNone(target_block({"League":[real,unknown_native]})[0]["_kambi_target"])
        self.assertIsNone(target_block({"League":[TARGET,unknown_native]})[0]["_kambi_target"])
        matching_native=dict(TARGET,time_utc="TBD")
        self.assertEqual(target_block({"League":[TARGET,matching_native]})[0]["_kambi_target"],
                         sources.kambi_target_context(TARGET))
        womens={"home":HOME+" Women","away":AWAY+" Women","source":"martj42","match_id":"m42_42",
                "time_local":"TBD","time_utc":"2026-12-20T18:00:00Z"}
        separate=target_block({"League":[womens,real]})
        self.assertIn(separate[0]["_kambi_target"],(None,{"unknown":True}))
        if len(separate)==2:
            self.assertEqual(separate[1]["_kambi_target"],sources.kambi_target_context(real))

    def test_rich_wrapper_after_known_placeholder_uses_real_target_only(self):
        unknown={"home":HOME,"away":AWAY,"source":"sofascore_pw","time_local":"TBD","time_utc":"2026-12-20T12:00:00Z"}
        target=target_block({"League":[unknown,TARGET]})
        self.assertEqual(target[0]["_kambi_target"],sources.kambi_target_context(TARGET))
        with patch.object(sources,"fetch_kambi_player_props",fetch_kambi_player_props_rich):
            rows,calls,reports,detail=self.run_collector(target,[WRONG,EVENT])
            self.assertEqual((detail,[path for path,_ in calls]),(1,["/fixtures","/players/squads","/players/squads"]))
            self.assertEqual(rows[0]["quote_id"],"kambi:ub:101:102:103:104")

    def test_actual_sofascore_constructor_marks_only_generated_midnight(self):
        from datetime import datetime, timedelta, timezone
        from types import SimpleNamespace
        from unittest.mock import Mock
        tree=ast.parse(Path("btts_bot.py").read_text(encoding="utf-8"))
        node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="fetch_sofascore_fixtures")
        future=(datetime.now(timezone.utc)+timedelta(days=2)).date()
        actual_midnight=datetime.combine(future,datetime.min.time(),tzinfo=timezone.utc)
        common={"homeTeam":{"name":HOME,"id":802},"awayTeam":{"name":AWAY,"id":803},
                "tournament":{},"status":{"type":"notstarted"}}
        fake_session=SimpleNamespace(headers={},get=Mock(return_value=Mock(status_code=200,ok=True,
            json=Mock(return_value={"events":[dict(common,id=1),dict(common,id=2,startTimestamp=int(actual_midnight.timestamp()))]}))))
        env=dict(SOFASCORE_BLOCKED=False,SOFASCORE_CACHE={},SOFASCORE_SLUG_MAP={},
                 PLAYWRIGHT_AVAILABLE=False,requests=SimpleNamespace(Session=lambda:fake_session),
                 datetime=datetime,timezone=timezone,get_local_time=lambda stamp:"01:00",log=lambda *_:None)
        with patch.object(sources,"_KAMBI_PLACEHOLDER_ROWS",{}):
            exec(compile(ast.Module(body=[node],type_ignores=[]),"btts_bot_sofa","exec"),env)
            rows=env["fetch_sofascore_fixtures"]("League",future)
            self.assertEqual(len(rows),2)
            self.assertEqual(rows[0]["time_utc"],rows[1]["time_utc"])
            self.assertEqual(set(rows[0]),set(rows[1])) # no ordinary row-shape change
            self.assertEqual(sources.kambi_target_context(rows[0]),{"unknown":True})
            self.assertEqual(sources.kambi_target_context(rows[1]),{"kickoff":actual_midnight.isoformat()})
            self.assertEqual(fake_session.get.call_count,2)
