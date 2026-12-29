"""Offline corner-entrypoint regression: exact fixture evidence, no invented values."""
import ast
import json
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
from netrattler_corner_history import team_corner_profile, corner_card_history, api_corner_row
from netrattler_apif_history import Importer, corner_row

BOT_SOURCE = Path("btts_bot.py").read_text(encoding="utf-8")


def bot_functions():
    names = {"analyze_corners_tip", "get_team_corner_history", "get_team_corner_stats"}
    tree = ast.parse(BOT_SOURCE)
    subset = ast.Module(body=[n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names], type_ignores=[])
    scope = dict(date=date, datetime=datetime, timezone=timezone, CORNERS_CACHE={}, log=Mock(), json=json,
                 API_FOOTBALL_LEAGUES={"L": 39}, CORNER_MIN_PROB=0, CORNER_MIN_ODDS=1,
                 CORNER_MIN_EDGE=0, env=lambda k,d: d,
                 _is_market_value_bet=lambda quote, prob, *args: quote > 1,
                 _ntr_observed_corner_quotes=lambda *a: {6.5: (1.6,"book")},
                 _fd_co_uk_load_csv=lambda league: [], _af_request=Mock(return_value=[]))
    exec(compile(subset, "<actual bot corner functions>", "exec"), scope)
    return scope


def fixture(i, swap=False, hc=6, ac=4):
    # Alternating team venue, consistent exact provider IDs and final score.
    a, b = ({"id":10,"name":"Arsenal"}, {"id":20,"name":"Chelsea"})
    h, v = (b,a) if swap else (a,b)
    return dict(fixture={"id": i+1,"date":(date.today()-timedelta(days=i+1)).isoformat()+"T18:00:00Z",
                         "status":{"short":"FT"}},
                league={"id":39,"name":"L","season":date.today().year},
                goals={"home":1,"away":2}, teams={"home":h,"away":v},
                statistics=[{"team":{"id":h["id"]},"statistics":[{"type":"Corner Kicks","value":hc}]},
                            {"team":{"id":v["id"]},"statistics":[{"type":"Corner Kicks","value":ac}]}])


def rows(n):
    result=[]
    for i in range(n):
        f=fixture(i, swap=(i%2==1))
        result.append(dict(api_corner_row(f["statistics"],f), source="api-football"))
    return result


MATCH={"home":"Arsenal","away":"Chelsea","home_id":10,"away_id":20}


class CornerMeasured(unittest.TestCase):
    def test_full_model_and_grid_same_evidence(self):
        scope=bot_functions()
        scope["_fd_co_uk_load_csv"]=lambda league: rows(40)
        tip=scope["analyze_corners_tip"](MATCH,"L")
        self.assertIsNotNone(tip)
        self.assertEqual(tip["corner_history_home_games"],15)
        self.assertEqual(tip["corner_history_away_games"],15)
        self.assertEqual(tip["home_venue_corners_l15"],6)
        self.assertEqual(tip["away_venue_corners_l15"],4)
        self.assertEqual(tip["h2h_matches"],15)
        self.assertEqual(tip["h2h_avg_corners"],10)

    def test_partial_windows_are_not_fabricated(self):
        scope=bot_functions()
        scope["_fd_co_uk_load_csv"]=lambda league: rows(12)
        tip=scope["analyze_corners_tip"](MATCH,"L")
        self.assertEqual(tip["corner_history_home_games"],12)
        self.assertEqual(tip["corner_history_away_games"],12)
        self.assertIn("home_corners_l10",tip)
        self.assertNotIn("home_corners_l15",tip)
        self.assertNotIn("home_venue_corners_l10",tip)
        self.assertNotIn("away_venue_corners_l10",tip)

    def test_unplayed_conflict_and_fraction_not_used_by_model_or_grid(self):
        data=rows(10)
        conflict=dict(data[0],home_corners=24)
        unplayed=dict(rows(12)[10],status="PST")
        fraction=dict(rows(12)[11],away_corners=4.9)
        raw=data+[conflict,unplayed,fraction]
        model=team_corner_profile(raw,"Arsenal")
        grid=corner_card_history(raw,"Arsenal","Chelsea")
        self.assertEqual(model["games"],9)
        self.assertEqual(grid["h2h_matches"],9)
        self.assertNotIn("home_corners_l10",grid)

    def test_api_parser_requires_exact_ft_paired_counts(self):
        f=fixture(1)
        self.assertEqual(corner_row(f["statistics"],f)["home_corners"],6)
        for bad in (None, "", True, 3.4, -1, "NaN"):
            malformed=deepcopy(f)
            malformed["statistics"][0]["statistics"][0]["value"]=bad
            self.assertIsNone(corner_row(malformed["statistics"], malformed))
        only_home=f["statistics"][:1]
        self.assertIsNone(corner_row(only_home,f))
        duplicate=f["statistics"]+[deepcopy(f["statistics"][0])]
        self.assertIsNone(corner_row(duplicate,f))
        foreign=deepcopy(f)
        foreign["statistics"][1]["team"]["id"]=999
        self.assertIsNone(corner_row(foreign["statistics"],foreign))
        postponed=deepcopy(f)
        postponed["fixture"]["status"]["short"]="PST"
        self.assertIsNone(corner_row(postponed["statistics"],postponed))

    def test_actual_live_fallback_shares_measured_rows_and_40_window(self):
        scope=bot_functions()
        evidence=[fixture(i,swap=i%2==1) for i in range(40)]
        wrong=fixture(0); wrong["league"]["id"]=999
        # A wrong league arrives among the bounded response; not a measurement.
        scope["_af_request"] = Mock(return_value=[wrong]+evidence[:39])
        tip=scope["analyze_corners_tip"](MATCH,"L")
        self.assertIsNotNone(tip)
        self.assertEqual(tip["home_venue_corners_l15"],6)
        self.assertEqual(tip["away_venue_corners_l15"],4)
        for call in scope["_af_request"].call_args_list:
            self.assertEqual(call.args[0],"/fixtures")
            self.assertEqual(call.args[1]["last"],40)
            self.assertEqual(call.args[1]["status"],"FT")
        self.assertEqual(scope["_af_request"].call_count,2)

    def test_actual_live_fallback_missing_opponent_is_not_zero_or_average(self):
        scope=bot_functions()
        data=[fixture(i) for i in range(12)]
        for f in data:
            f["statistics"] = f["statistics"][:1]
            f["statistics"][0]["statistics"][0]["value"]=None
        scope["_af_request"] = Mock(return_value=data)
        self.assertIsNone(scope["analyze_corners_tip"](MATCH,"L"))
        # Old env override cannot re-enable made-up 4.8/4.5 values.
        scope["env"]=lambda k,d: "false" if "REQUIRE_TEAM_STATS" in k else d
        self.assertIsNone(scope["analyze_corners_tip"](MATCH,"L"))

    def test_missing_history_log_is_bounded_and_exact(self):
        scope=bot_functions()
        scope["_fd_co_uk_load_csv"]=lambda league: rows(12)
        scope["_ntr_observed_corner_quotes"]=Mock()
        examples=[]
        for i in range(13):
            match=dict(MATCH, match_id=9000+i, source="api-football")
            missing="home" if i%2==0 else "away"
            match[missing]=f"Unknown {i}"
            match[f"{missing}_id"]=1000+i
            examples.append(dict(league="L", home=match["home"], away=match["away"],
                                 fixture_id=str(match["match_id"]), source="api-football",
                                 home_id=str(match["home_id"]), away_id=str(match["away_id"]),
                                 missing=missing))
            self.assertIsNone(scope["analyze_corners_tip"](match,"L"))
        self.assertEqual(scope["analyze_corners_tip"].diagnostics, {
            "missing_team_history": 13,
            "measured_history_cohorts": 13,
            "measured_history_candidate_keys": 156,
            "measured_history_conflict_keys": 0,
            "measured_history_ambiguous_keys": 0,
            "measured_history_accepted_keys": 156,
        })
        self.assertEqual(scope["log"].call_count,12)
        self.assertEqual([json.loads(call.args[0].split(": ",1)[1])
                          for call in scope["log"].call_args_list], examples[:12])
        self.assertEqual(scope["_af_request"].call_count,13)
        self.assertEqual([call.args[1]["team"] for call in scope["_af_request"].call_args_list],
                         list(range(1000,1013)))
        scope["_ntr_observed_corner_quotes"].assert_not_called()

    def test_actual_bounded_importer_expands_only_corners(self):
        imp=Importer.__new__(Importer)
        imp.calls=0
        imp.max_calls=200
        imp.initial_mb=10
        upcoming=fixture(0)
        upcoming["fixture"]["status"]["short"]="NS"
        upcoming["fixture"]["id"]=41
        upcoming["fixture"]["date"]=datetime.now(timezone.utc).isoformat()
        history=[fixture(i,swap=i%2==1) for i in range(40)]
        def api(path, params):
            imp.calls+=1
            if path=="/fixtures":
                if "team" in params:
                    self.assertEqual(params["last"],40)
                    return history[::-1] # provider order not trusted
                return [upcoming]
            if path=="/fixtures/statistics":
                return history[params["fixture"]-1]["statistics"]
            return []
        imp.api=Mock(side_effect=api)
        imp.rest=Mock(return_value=[])
        imp.save=Mock(side_effect=lambda table,data,conflict: len(data))
        imp.capacity=Mock(return_value=10)
        with patch.dict("os.environ",{"APIF_HISTORY_MAX_TEAMS":"16","APIF_HISTORY_MAX_PLAYER_ROWS":"2400"}):
            report=imp.run()
        self.assertEqual(report["available_player_fixtures"],15)
        self.assertEqual(report["available_corner_fixtures"],40)
        self.assertEqual(report["player_calls"],15)
        self.assertEqual(report["corner_calls"],40)
        self.assertEqual(report["inserted_corners"],40)
        self.assertLessEqual(report["api_calls"],imp.max_calls)

    def test_actual_importer_remains_capacity_guarded(self):
        # The existing save path must still reject before POSTing data when full.
        imp=Importer.__new__(Importer)
        imp.sb="https://offline.invalid"
        imp.h={}
        imp.ceiling=430
        response=Mock(status_code=200)
        response.json.return_value={"mb":430}
        with patch("netrattler_apif_history.requests.post",return_value=response) as post:
            with self.assertRaisesRegex(RuntimeError,"capacity"):
                imp.save("netrattler_api_corner_history",[{"fixture_id":1}],"fixture_id")
            self.assertEqual(post.call_count,1)


if __name__=="__main__":
    unittest.main()
