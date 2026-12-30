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


class NativeCollisionTests(unittest.TestCase):
    def test_same_storage_key_distinct_ids_hold_all_rows_in_either_order(self):
        g,_=ns()
        batch=[row(player_id="1",stat_name="shots",stat_value=2),
               row(player_id="2",player_name=" example ",team=" t ",stat_name="sot",stat_value=1)]
        for conflict in (batch,batch[::-1]):
            rows=conflict+[row(event_id="2",player_id="3")]
            out=g["_long_to_wide"](rows)
            self.assertEqual([r["event_id"] for r in out],["2"])
            d=g["_game_log_diagnostics"](rows)
            self.assertEqual(d["reasons"],{"accepted":1,"conflicting_player_id":2})
            self.assertEqual((d["wide_candidates"],d["held_conflict_keys"]),(1,1))

    def test_missing_id_does_not_mask_two_known_ids_or_infer_one(self):
        g,_=ns()
        prefix=row(player_id=None,stat_name="minutes",stat_value=90)
        tail=row(player_id="1",stat_name="shots",stat_value=2)
        safe=g["_long_to_wide"]([prefix,tail])
        self.assertEqual(len(safe),1)
        self.assertIsNone(safe[0]["player_id"])  # unchanged legacy output
        self.assertEqual(safe[0]["shots"],2)
        self.assertEqual(g["_long_to_wide"]([prefix,tail,row(player_id="2",stat_name="goals")]),[])

    def test_divergent_stat_is_not_last_write_wins(self):
        g,_=ns()
        for values in ((0,2),(2,0),(True,1)):
            rows=[row(stat_value=values[0]),row(stat_value=values[1]),
                  row(stat_name="minutes",stat_value=90)]
            self.assertEqual(g["_long_to_wide"](rows),[])
            d=g["_game_log_diagnostics"](rows)
            self.assertEqual(d["reasons"],{"conflicting_stat_value":3})
            self.assertEqual((d["wide_candidates"],d["held_conflict_keys"]),(0,1))

    def test_duplicate_equal_observation_keeps_valid_shape(self):
        g,_=ns()
        rows=[row(player_id=7,stat_value=0),row(player_id="7",stat_value=0.0),
              row(player_id=7,stat_name="sot",stat_value=0)]
        out=g["_long_to_wide"](rows)
        self.assertEqual(len(out),1)
        self.assertEqual(out[0]["player_key"],"example|t")
        self.assertEqual(out[0]["player_id"],7)
        self.assertEqual(out[0]["shots"],0)
        self.assertEqual(out[0]["sot"],0)
        self.assertIsNone(out[0]["minutes"])
        self.assertTrue(all(s in out[0] for s in WIDE))
        d=g["_game_log_diagnostics"](rows)
        self.assertEqual(d["reasons"],{"accepted":3})
        self.assertEqual(d["wide_candidates"],1)
        self.assertEqual(d["held_conflict_keys"],0)

    def test_selected_source_conflict_cannot_promote_other_source(self):
        g,_=ns()
        rows=[row(source="espn"),row(source="fotmob",player_id="1"),
              row(source="fotmob",player_id="2")]
        self.assertEqual(g["_long_to_wide"](rows),[])
        d=g["_game_log_diagnostics"](rows)
        self.assertEqual(d["chosen"],"fotmob")
        self.assertEqual(d["reasons"],{"conflicting_player_id":2,"other_source":1})

    def test_actual_module_writer_only_submits_nonconflicted_keys(self):
        from unittest.mock import patch
        import requests, socket
        def blocked(*args,**kwargs):
            raise AssertionError("network forbidden in offline writer regression")
        with patch.object(requests.sessions.Session,"request",side_effect=blocked), \
             patch.object(socket,"create_connection",side_effect=blocked):
            import scrape_player_stats as actual
            rows=[row(player_id="1",stat_name="shots",stat_value=2),
                  row(player_id="2",stat_name="sot",stat_value=1),
                  row(event_id="2",stat_value=1),row(event_id="2",stat_value=4),
                  row(event_id="3",stat_value=0),row(event_id="3",stat_name="minutes",stat_value=90)]
            with patch.object(actual,"_league_wanted",return_value=True), \
                 patch.object(actual,"PLAYERS_DB_URL","https://invalid"), \
                 patch.object(actual,"PLAYERS_DB_KEY","fake"), \
                 patch.object(actual,"_sb_post",side_effect=lambda _,rs,**kw:len(rs)) as post, \
                 contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(actual.write_player_game_log(rows),1)
            self.assertEqual(post.call_count,1)
            args,kw=post.call_args
            self.assertEqual(args[0],"player_game_log")
            self.assertEqual([r["event_id"] for r in args[1]],["3"])
            self.assertEqual(kw,{"conflict":"player_key,event_id","base_url":"https://invalid","api_key":"fake","ignore_duplicates":True})

    def test_actual_daily_preserves_pre_dedupe_conflict_evidence(self):
        from unittest.mock import patch
        import requests, socket
        def blocked(*args,**kwargs):
            raise AssertionError("network forbidden in offline daily regression")
        with patch.object(requests.sessions.Session,"request",side_effect=blocked), \
             patch.object(socket,"create_connection",side_effect=blocked):
            import scrape_player_stats as actual
            rows=[row(player_id="7",event_id="conflict",stat_value=1),
                  row(player_id="7",event_id="conflict",stat_value=3),
                  row(player_id="7",event_id="safe",stat_value=0)]
            # Demonstrate that ordinary EAV deduplication alone would conceal
            # the conflicting first value. Keep that EAV contract unchanged.
            clean=actual._dedupe_rows(rows,"source,event_id,player_id,stat_name")
            self.assertEqual([r["stat_value"] for r in clean],[3,0])
            with patch.object(actual,"fetch_identity_maps_for_normalization",return_value=0), \
                 patch.object(actual,"USE_ODDSHARVESTER_STYLE",False), \
                 patch.object(actual,"USE_STATSBOMB",False), \
                 patch.object(actual,"BACKFILL_ONLY_PLAYERS_DB",False), \
                 patch.object(actual,"scrape_espn_players_date",return_value=rows), \
                 patch.object(actual,"scrape_sofascore_date",return_value=[]), \
                 patch.object(actual,"scrape_fotmob_date",return_value=[]), \
                 patch.object(actual,"scrape_github_player_datasets",return_value=[]), \
                 patch.object(actual,"scrape_fbref_playwright",return_value=[]), \
                 patch.object(actual,"scrape_soccerdata_fallback",return_value=[]), \
                 patch.object(actual,"PLAYERS_DB_URL","https://invalid"), \
                 patch.object(actual,"PLAYERS_DB_KEY","fake"), \
                 patch.object(actual,"SUPABASE_URL",""), \
                 patch.object(actual,"SUPABASE_KEY",""), \
                 patch.object(actual,"_league_wanted",return_value=True), \
                 patch.dict(actual.os.environ,{"PLAYER_EAV_WRITE":"0","DAILY_STATS_PARALLEL_WORKERS":"1"}), \
                 patch.object(actual,"_sb_post",side_effect=lambda _,rs,**kw:len(rs)) as post, \
                 contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(actual.scrape_player_stats("2026-12-28"),1)
            self.assertEqual(post.call_count,1)
            self.assertEqual([r["event_id"] for r in post.call_args.args[1]],["safe"])
            self.assertIn("Konflikt-Schlüssel=1",output.getvalue())
            self.assertIn("conflicting_stat_value",output.getvalue())

    def test_actual_history_collector_preserves_pre_dedupe_evidence(self):
        from unittest.mock import patch
        import requests, socket, os
        def blocked(*args,**kwargs):
            raise AssertionError("network forbidden in offline history regression")
        with patch.object(requests.sessions.Session,"request",side_effect=blocked), \
             patch.object(socket,"create_connection",side_effect=blocked), \
             patch.dict(os.environ,{}):
            import netrattler_player_history as history
            actual=history.scraper
            rows=[row(source="fotmob",player_id="7",event_id="conflict",stat_value=1),
                  row(source="fotmob",player_id="7",event_id="conflict",stat_value=3),
                  row(source="fotmob",player_id="7",event_id="safe",stat_value=0)]
            with patch.object(actual,"USE_FOTMOB",True), \
                 patch.object(actual,"USE_SOFASCORE",False), \
                 patch.object(actual,"scrape_fotmob_date",return_value=rows), \
                 patch.object(actual,"PLAYERS_DB_URL","https://invalid"), \
                 patch.object(actual,"PLAYERS_DB_KEY","fake"), \
                 patch.object(actual,"_league_wanted",return_value=True), \
                 patch.object(actual,"_sb_post",side_effect=lambda _,rs,**kw:len(rs)) as post, \
                 contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(history.collect_date("2026-12-28"),1)
            self.assertEqual(post.call_count,1)
            self.assertEqual([r["event_id"] for r in post.call_args.args[1]],["safe"])
            self.assertIn("Konflikt-Schlüssel=1",output.getvalue())
            self.assertIn("conflicting_stat_value",output.getvalue())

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
                         write_player_game_log=lambda rows, **kw: (calls.append(("wide", rows, kw)) or 3),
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
                self.assertEqual(calls[-2], ("wide", batch, {"_pre_dedupe_rows": batch}))
                self.assertEqual(calls[-1], ("diag", "https://example.invalid/rest/v1/netrattler_card_diag"))
                self.assertIn(f"EAV player_match_stats: {9 if active else 0}", out.getvalue())
                self.assertIn("player_game_log: 3 Insert-Versuche bestätigt", out.getvalue())

if __name__=="__main__": unittest.main(verbosity=2)
