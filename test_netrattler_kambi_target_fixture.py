"""Exact requested Kambi target fixture binding. All provider I/O mocked."""
import ast
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from contextlib import ExitStack
import os
from copy import deepcopy

import netrattler_prop_sources as sources
from netrattler_kambi_builder_receipt import attach_kambi_receipts
from netrattler_identity_hub import normalize_team_name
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
    env = dict(fixtures_cache=fixtures, normalize_team_name=normalize_team_name,
               kambi_target_context=sources.kambi_target_context,
               merge_kambi_target_context=sources.merge_kambi_target_context)
    exec(compile(ast.Module(body=branch.body[index:index+3], type_ignores=[]), "btts_bot_target", "exec"), env)
    return env["_fx"]


class KambiRequestedFixture(TestCase):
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
