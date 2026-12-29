"""Independent offline parity check on actual extracted main/candidate functions."""
import ast, contextlib, io, re, random, unittest
from pathlib import Path
from typing import Any, Dict

SRC=Path(__file__).with_name("scrape_player_stats.py").read_text()
NAMES={"_norm_entity_name","_league_wanted","_long_to_wide","_game_log_diagnostics","write_player_game_log"}
WIDE=("minutes","shots","sot","goals","assists","fouls_committed","fouls_won","tackles","yellow_cards","red_cards","saves","offsides","passes","xg","xa")
def ns():
    mod=ast.parse(SRC)
    node=ast.Module(body=[x for x in mod.body if isinstance(x,ast.FunctionDef) and x.name in NAMES],type_ignores=[])
    log=[]
    g={"Any":Any,"Dict":Dict,"re":re,"_WIDE_STATS":WIDE,
       "_LEAGUE_ALLOW":["premier league","liga portugal"],"_LEAGUE_EXCLUDE":("women","u19"),
       "_LEAGUE_COUNTRY":{"premier league":{"ENG"}},"_REJECTED_EVENTS":{"bad"},
       "PLAYERS_DB_URL":"https://invalid","PLAYERS_DB_KEY":"fake",
       "_sb_post":lambda table,rows,**kw:(log.append((table,rows,kw)) or len(rows))}
    exec(compile(node,"scraper-extract","exec"),g)
    return g,log
def row(**kw):
    r=dict(source="espn",event_id="1",player_name="Example",player_id="p1",team="T",league="English Premier League",home_team="T",away_team="U",stat_name="shots",stat_value=0,match_date="2026-12-28")
    r.update(kw);return r
class DiagTests(unittest.TestCase):
    def test_302_shape_synthetic(self):
        g,log=ns();rows=[row(event_id=str(i),league="Portuguese Primeira Liga" if i<600 else "Australian A-League Men") for i in range(864)]
        d=g["_game_log_diagnostics"](rows)
        self.assertEqual(d["reasons"],{"league_not_wanted":864})
        self.assertEqual(d["wide_candidates"],0)
        self.assertEqual(d["chosen"],"espn")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(g["write_player_game_log"](rows),0)
        self.assertEqual(log[0][1],[])
    def test_all_rejections(self):
        g,_=ns()
        rows=[row(),row(source="fotmob"),row(source="fotmob",player_name=""),row(source="fotmob",player_name="Unknown"),row(source="fotmob",league="Primeira Liga"),row(source="fotmob",event_id="bad"),row(source="fotmob",stat_value=None),row(source="fotmob",stat_name="other")]
        d=g["_game_log_diagnostics"](rows)
        self.assertEqual(len(d["reasons"]),8)
        self.assertEqual(sum(d["reasons"].values()),len(rows))
        self.assertEqual(d["wide_candidates"],len(g["_long_to_wide"](rows)))
    def test_randomized_parity(self):
        g,_=ns();rng=random.Random(42)
        for i in range(500):
            rows=[row(source=rng.choice(("espn","fotmob","sofascore",None)),event_id=rng.choice(("1","2","bad")),player_name=rng.choice(("A","B","Unknown","",None)),stat_name=rng.choice(("shots","sot","bad")),stat_value=rng.choice((0,2,None)),league=rng.choice(("Premier League","Liga Portugal","Primeira Liga",None))) for _ in range(rng.randrange(0,70))]
            d=g["_game_log_diagnostics"](rows)
            self.assertEqual(sum(d["reasons"].values()),len(rows))
            self.assertEqual(d["wide_candidates"],len(g["_long_to_wide"](rows)))
    def test_write_shape_unchanged(self):
        g,log=ns();rows=[row(),row(stat_name="sot",stat_value=1)]
        expect=g["_long_to_wide"](rows)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(g["write_player_game_log"](rows),len(expect))
        self.assertEqual(log,[("player_game_log",expect,{"conflict":"player_key,event_id","base_url":"https://invalid","api_key":"fake","ignore_duplicates":True})])

class DailyReturnContract(unittest.TestCase):
    def test_actual_daily_contract_eav_off_on_and_backfill(self):
        from concurrent.futures import ThreadPoolExecutor, as_completed
        from types import SimpleNamespace
        fn = next(x for x in ast.parse(SRC).body if isinstance(x, ast.FunctionDef)
                  and x.name == "scrape_player_stats")
        for mode, backfill in (("0", False), ("1", False), ("1", True)):
            with self.subTest(eav=mode, backfill=backfill):
                calls = []
                batch = [row()]
                env = {"PLAYER_EAV_WRITE": mode, "SUPABASE_URL": "https://example.invalid",
                       "SUPABASE_KEY": "fake", "DAILY_STATS_PARALLEL_WORKERS": "1"}
                g = dict(List=list, Dict=Dict,
                         os=SimpleNamespace(environ=env, getenv=env.get),
                         ThreadPoolExecutor=ThreadPoolExecutor, as_completed=as_completed,
                         USE_ODDSHARVESTER_STYLE=False, USE_STATSBOMB=False,
                         BACKFILL_ONLY_PLAYERS_DB=backfill,
                         fetch_identity_maps_for_normalization=lambda: 0,
                         scrape_sofascore_date=lambda _: [],
                         scrape_espn_players_date=lambda _: batch,
                         scrape_fotmob_date=lambda _: [],
                         scrape_github_player_datasets=lambda _: [],
                         scrape_fbref_playwright=lambda _: [],
                         scrape_soccerdata_fallback=lambda _: [],
                         _dedupe_rows=lambda rows, key: rows,
                         _sb_post=lambda table, rows, **kw: (calls.append(("eav", table, rows, kw)) or 9),
                         write_player_game_log=lambda rows: (calls.append(("wide", rows)) or 3),
                         requests=SimpleNamespace(post=lambda url, **kw: calls.append(("diag", url))),
                         _CORNER_PATCHES={}, _UNMAPPED_KEYS={})
                exec(compile(ast.Module(body=[fn], type_ignores=[]), "scraper-extract", "exec"), g)
                with contextlib.redirect_stdout(out := io.StringIO()):
                    self.assertEqual(g["scrape_player_stats"]("2026-12-28"), 3)
                active = mode == "1" and not backfill
                self.assertEqual([c[0] for c in calls], (["eav"] if active else []) + ["wide", "diag"])
                if active:
                    self.assertEqual(calls[0][1:], ("player_match_stats", batch,
                                     {"conflict": "source,event_id,player_id,stat_name"}))
                self.assertEqual(calls[-2], ("wide", batch))
                self.assertEqual(calls[-1], ("diag", "https://example.invalid/rest/v1/netrattler_card_diag"))
                self.assertIn(f"EAV player_match_stats: {9 if active else 0}", out.getvalue())
                self.assertIn("player_game_log: 3 Insert-Versuche bestätigt", out.getvalue())

if __name__=="__main__": unittest.main(verbosity=2)
