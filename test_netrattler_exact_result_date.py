import ast
from pathlib import Path
from unittest.mock import Mock

def test_exact_finished_match_results_schema_and_conflict():
    raw = Path(__file__).with_name("btts_bot.py").read_text(encoding="utf-8")
    tree = ast.parse(raw)
    funcs = [n for n in tree.body if isinstance(n, ast.FunctionDef)
             and n.name in ("_rr_supabase", "_rr_make_result")]
    requests = Mock(RequestException=OSError)
    ns = {"requests": requests, "SUPABASE_URL": "https://example.invalid",
          "SUPABASE_KEY": "fixture", "_rr_find_in_list": Mock(return_value=None)}
    exec(compile(ast.Module(body=funcs, type_ignores=[]), "<resolver>", "exec"), ns)
    day, home, away = "2026-12-19", "Melbourne City", "Melbourne Victory"
    matched = dict(match_date=day, home_team=home, away_team=away, status="finished",
                   home_score=0, away_score=0, ht_home=0, ht_away=0)
    requests.get.return_value.json.return_value = [
        matched, dict(matched, ht_home=None, ht_away=None),
        dict(matched, home_team=away, away_team=home, home_score=9),
        dict(matched, status="live", home_score=4)]
    result = ns["_rr_supabase"](home, away, day)
    assert result["_source"] == "supabase_match_results"
    assert result["total_goals"] == 0 and result["btts"] is False
    params = requests.get.call_args.kwargs["params"]
    assert "date" not in params and params["match_date"] == f"eq.{day}"
    assert params["status"] == "eq.finished"
    requests.get.return_value.json.return_value = [matched, dict(matched, away_score=1)]
    assert ns["_rr_supabase"](home, away, day) == {}
    requests.get.return_value.json.return_value = [dict(matched, ht_home=None, ht_away=None)]
    assert ns["_rr_supabase"](home, away, day) == {}
