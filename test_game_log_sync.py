import unittest
import netrattler_game_log_sync as g


def fpl(**k):
    r = {"match_id": 1, "player_id": 355, "player_name": "Haaland", "team": "Man City", "match_date": "2025-09-01",
         "minutes": 90, "shots": 4, "shots_on": 2, "tackles": 1, "xg": 0.9, "source": None}
    r.update(k); return r

def espn(**k):
    r = {"match_id": 900, "player_id": 77, "player_name": "Erling Haaland", "team": "Manchester City",
         "match_date": "2025-09-01", "minutes": None, "shots": 4, "shots_on": 2, "tackles": None, "xg": None, "source": "espn"}
    r.update(k); return r


class T(unittest.TestCase):
    def test_maps_fields(self):
        r = g.to_log_row({"match_id": 5, "player_id": 9, "player_name": "Chase Adams", "match_date": "2026-10-14",
                          "minutes": 80, "shots": 2, "shots_on": 1, "fouls_drawn": 3, "yellow": 1, "source": "espn"})
        self.assertEqual(r["player_key"], "chase adams"); self.assertEqual(r["sot"], 1)
        self.assertEqual(r["fouls_won"], 3); self.assertEqual(r["event_id"], "2026-10-14:chase adams")

    def test_skips_no_minutes(self):
        self.assertIsNone(g.to_log_row({"match_id": 1, "player_name": "A", "match_date": "2026-01-01", "minutes": 0}))
        self.assertIsNone(g.to_log_row({"match_id": 1, "player_name": "", "match_date": "2026-01-01", "minutes": 90}))

    def test_espn_without_minutes_kept(self):
        self.assertIsNotNone(g.to_log_row(espn(player_name="B")))

    def test_legacy_cross_provider_name_alias_is_unbound(self):
        out = g.build_canonical([fpl(), espn()])
        self.assertEqual(out, [])  # names and club similarity cannot prove a native crosswalk

    def test_fpl_only_dates_use_espn_name_via_player_id(self):
        old = fpl(match_id=2, match_date="2025-08-20")  # kein ESPN-Spiel an dem Tag
        out = g.build_canonical([fpl(), espn(), old])
        self.assertEqual({r["player_key"] for r in out}, {"erling haaland"})
        self.assertEqual(len(out), 1)  # only independent historical observation

    def test_different_players_same_surname_not_merged(self):
        a = fpl(player_id=1, player_name="Silva", team="Chelsea")
        b = espn(player_name="Bernardo Silva", team="Manchester City")
        out = g.build_canonical([a, b])
        self.assertEqual(len(out), 2)


    def test_fpl_id_reuse_across_seasons_not_merged(self):
        other = fpl(player_id=355, player_name="Mykolenko", team="Everton", match_date="2025-09-01", match_id=50)
        out = g.build_canonical([fpl(match_date="2026-09-01"), espn(match_date="2026-09-01"), other])
        self.assertEqual({r["player_key"] for r in out}, {"mykolenko"})

    def test_previous_season_short_name_mapped_by_name_and_team(self):
        prev = fpl(player_id=999, match_date="2025-09-01", match_id=77)
        cur = fpl(player_id=411, match_date="2026-09-01", match_id=78)
        out = g.build_canonical([prev, cur, espn(match_date="2026-09-01")])
        self.assertEqual({r["player_key"] for r in out}, {"erling haaland"})
        self.assertEqual(len(out), 1)  # only independent historical observation


    def test_initial_short_name(self):
        a = fpl(player_name="B.Fernandes", team="Man Utd", match_date="2026-09-01")
        b = espn(player_name="Bruno Fernandes", team="Manchester United", match_date="2026-09-01")
        out = g.build_canonical([a, b])
        self.assertEqual(out, [])  # no native FPLCI→ESPN fixture/athlete bridge


    def test_trim_keeps_last_n_and_active_only(self):
        from datetime import date
        rows = [{"player_key": "a", "match_date": f"2026-10-{d:02d}"} for d in range(1, 21)]
        rows += [{"player_key": "b", "match_date": "2026-05-01"}]
        out = g.trim_rows(rows, max_games=5, active_days=60, today=date(2026, 10, 26))
        self.assertEqual(len(out), 5)
        self.assertTrue(all(r["player_key"] == "a" for r in out))
        self.assertEqual(max(r["match_date"] for r in out), "2026-10-20")

    def test_plan_writes_delta_only_new_and_recent(self):
        out = [{"player_key": "a", "event_id": "2026-10-01:a", "match_date": "2026-10-01"},   # unveraendert, alt -> skip
               {"player_key": "a", "event_id": "2026-11-30:a", "match_date": "2026-11-30"},   # juengst -> refresh
               {"player_key": "b", "event_id": "2026-10-05:b", "match_date": "2026-10-05"}]   # neu -> schreiben
        existing = {"2026-10-01:a": ("a", "2026-10-01"), "2026-11-30:a": ("a", "2026-11-30"),
                    "2026-09-01:c": ("c", "2026-09-01"), "legacyc": ("c", "2026-09-01")}
        write, stale = g.plan_writes(out, existing, today="2026-12-03", refresh_days=7)
        self.assertEqual({o["event_id"] for o in write}, {"2026-11-30:a", "2026-10-05:b"})
        self.assertEqual(stale, ["2026-09-01:c", "legacyc"])

    def test_plan_writes_unknown_existing_falls_back_to_full_write(self):
        out = [{"event_id": "x", "match_date": "2026-01-01"}]
        write, stale = g.plan_writes(out, None, today="2026-12-03")
        self.assertEqual(write, out)
        self.assertEqual(stale, [])


if __name__ == "__main__":
    unittest.main()


class HomeAwayTests(unittest.TestCase):
    def test_home_flag_sets_both_teams_and_unknown_stays_absent(self):
        import netrattler_game_log_sync as g
        base = {"match_id": 5, "player_id": 9, "player_name": "Chase Adams", "match_date": "2026-10-14",
                "minutes": 90, "team": "Leeds", "opponent": "Bury"}
        a = g.to_log_row({**base, "is_home": False})
        self.assertEqual((a["home_team"], a["away_team"]), ("Bury", "Leeds"))
        b = g.to_log_row({**base, "is_home": True})
        self.assertEqual((b["home_team"], b["away_team"]), ("Leeds", "Bury"))
        c = g.to_log_row({**base, "is_home": None})
        self.assertNotIn("home_team", c)


class ApifMeasuredShotsTests(unittest.TestCase):
    def test_both_native_parsers_and_log_preserve_measured_zero(self):
        from netrattler_apifootball_players import parse_players
        from netrattler_apif_history import player_rows
        fx = {"fixture": {"id": 42, "date": "2025-09-01T15:00:00+00:00"},
              "league": {"id": 39, "name": "Premier League"},
              "teams": {"home": {"id": 10, "name": "Home"}, "away": {"id": 20, "name": "Away"}}}
        for shots, expected in (({"total": 0}, 0), ({"total": "0"}, 0),
                                ({"total": 2}, 2), ({"total": None}, None),
                                ({}, None), ({"total": False}, None)):
            with self.subTest(shots=shots):
                payload = [{"team": {"id": 10, "name": "Home"}, "players": [
                    {"player": {"id": 123, "name": "Exact Player"},
                     "statistics": [{"games": {"minutes": 75}, "shots": shots}]}]}]
                direct = parse_players(payload, fx)[0]
                history = player_rows(payload, fx)[0]
                self.assertEqual(direct["shots"], expected)
                self.assertEqual(history["shots"], expected)
                self.assertEqual(g.to_log_row(history)["shots"], expected)

    def test_insert_only_omits_unobserved_shots_not_measured_zero(self):
        from unittest.mock import Mock, patch
        a = g.to_log_row(fpl(player_name="One Player", source="apif",
                              match_id="apif:5", shots=None, shots_on=None))
        b = g.to_log_row(fpl(player_name="Two Player", source="apif",
                              match_id="apif:5", shots=0, shots_on=0))
        c = g.to_log_row(fpl(player_name="Three Player", source="apif",
                              match_id="apif:5", shots=3))
        d = g.to_log_row(fpl(player_name="Four Player", source="apif",
                              match_id="apif:5", shots=0, shots_on=0))
        store = {a["event_id"]: {"shots": 0, "sot": 2}, b["event_id"]: {"shots": 4}}
        def insert_only(*args, **kwargs):
            rows = kwargs["json"]
            self.assertTrue(all(set(r) == set(rows[0]) for r in rows))
            self.assertEqual(kwargs["headers"]["Prefer"], "resolution=ignore-duplicates,return=minimal")
            for row in rows:
                store.setdefault(row["event_id"], dict(row))
            return Mock(ok=True)
        with patch.object(g.requests, "post", side_effect=insert_only) as post:
            self.assertEqual(g.sync_update([a, b, c, d]), (4, 0))
            self.assertEqual(post.call_count, 2)
            self.assertEqual(sum(len(call.kwargs["json"]) for call in post.call_args_list), 4)
            self.assertTrue(all("shots" not in r for call in post.call_args_list
                                for r in call.kwargs["json"] if r["event_id"] == a["event_id"]))
        self.assertEqual(store[a["event_id"]]["shots"], 0)
        self.assertEqual(store[b["event_id"]]["shots"], 4)
        self.assertEqual(store[c["event_id"]]["shots"], 3)
        self.assertEqual(store[d["event_id"]]["shots"], 0)
        self.assertEqual(store[d["event_id"]]["sot"], 0)
        self.assertIsNone(a["shots"])  # no mutation of source row or other NULL semantics
        self.assertEqual(store[a["event_id"]]["sot"], 2)

    def test_actual_main_existing_synthetic_keys_are_untouched_even_on_native_collision(self):
        import copy
        from contextlib import redirect_stdout
        from datetime import datetime, timezone
        from io import StringIO
        from unittest.mock import Mock, patch
        day = datetime.now(timezone.utc).date().isoformat()

        def raw(name, pid, fixture, **extra):
            return fpl(source="apif", match_date=day, player_name=name,
                       player_id=pid, match_id=f"apif:{fixture}", **extra)

        previous = [
            raw("Missing Stats", 1, 1, shots=3, shots_on=2),
            raw("Legit Correction", 2, 2, shots=3, shots_on=2),
            raw("Native Collision", 3, 3, shots=3, shots_on=2),
        ]
        incoming = [
            raw("Missing Stats", 1, 1, shots=None, shots_on=None),
            raw("Legit Correction", 2, 2, shots=4, shots_on=3),
            raw("Native Collision", 99, 103, team="Different Club", shots=2, shots_on=1),
            raw("Fresh Player", 4, 4, shots=0, shots_on=0),
        ]
        old = {r["event_id"]: dict(r, passes=32, updated_at="original")
               for r in g.build_canonical(previous)}
        store = copy.deepcopy(old)

        def insert_only(url, **kwargs):
            self.assertIn("on_conflict=player_key,event_id", url)
            self.assertEqual(kwargs["headers"]["Prefer"], "resolution=ignore-duplicates,return=minimal")
            for row in kwargs["json"]:
                store.setdefault(row["event_id"], copy.deepcopy(row))
            return Mock(ok=True, status_code=201, content=b"")

        output = StringIO()
        with patch.multiple(g, SB="https://example.invalid", SK="mock",
                            fetch_all=Mock(return_value=incoming)), \
             patch.dict(g.os.environ, {"GAME_LOG_REPAIR_PASSES":"1", "GAME_LOG_REFRESH_DAYS":"7"}), \
             patch.object(g.requests, "get") as get, patch.object(g.requests, "post", side_effect=insert_only) as post, \
             patch.object(g.requests, "delete") as delete, \
             patch.object(g, "repair_recent_passes") as repair, redirect_stdout(output):
            self.assertEqual(g.main(), 0)
            get.assert_not_called()  # recent inventory was and remains unqueried
            delete.assert_not_called()
            repair.assert_called_once()  # independently bounded exact NULL bridge remains available
            self.assertEqual(sum(len(c.kwargs["json"]) for c in post.call_args_list), 4)
        self.assertEqual({k: store[k] for k in old}, old)
        self.assertEqual(store[day+":fresh player"]["shots"], 0)
        self.assertEqual(store[day+":fresh player"]["sot"], 0)
        self.assertEqual(len(store), 4)
        self.assertIn("4/4 Insert-Versuche bestaetigt", output.getvalue())
        self.assertIn("Anzahl neuer Zeilen unbekannt", output.getvalue())
        self.assertNotIn("Zeilen geschrieben", output.getvalue())

    def test_failed_write_stops_without_retry(self):
        from unittest.mock import Mock, patch
        a = g.to_log_row(fpl(player_name="Unknown", shots=None))
        b = g.to_log_row(fpl(player_name="Observed", shots=0))
        with patch.object(g.requests, "post", return_value=Mock(ok=False, status_code=402, json=lambda: {})) as post:
            self.assertEqual(g.sync_update([a,b]), (0,75))
            self.assertEqual(post.call_count,1)


class BoundedInventoryTests(unittest.TestCase):
    def setUp(self):
        from datetime import date
        self.today = date(2026, 12, 25)

    def row(self, player, day):
        return {"player_key": player, "event_id": f"{day}:{player}", "match_date": day}

    def test_bounds_follow_key_not_stored_date_and_exact_pair(self):
        from unittest.mock import Mock, patch
        old = self.row("alpha", "2026-10-01")
        other = self.row("beta", "2026-10-02")
        recent = self.row("recent", "2026-12-20")
        response = [
            [{"player_key": "unrelated", "event_id": "2026-10-01:unrelated"}],
            [{"player_key": "alpha", "event_id": old["event_id"], "match_date": None}],
            [],
        ]
        with patch.object(g.requests, "get", side_effect=[Mock(ok=True, json=lambda rows=r: rows) for r in response]) as get:
            inventory = g.fetch_existing_keys([old, other, recent], self.today, 7)
        self.assertEqual(inventory, {old["event_id"]: ("alpha", "2026-10-01")})
        for i, call in enumerate(get.call_args_list):
            params = call.kwargs["params"]
            self.assertEqual(params["select"], "player_key,event_id")
            self.assertEqual(params["and"], "(event_id.gte.2026-10-01,event_id.lt.2026-10-03)")
            self.assertNotIn("match_date", params)
            self.assertEqual(params["order"], "event_id.asc,player_key.asc")
            self.assertEqual(params["offset"], str(i))
        write, _ = g.plan_writes([old, other, recent], inventory, today=self.today, refresh_days=7)
        self.assertEqual(write, [other, recent])
        collision = {other["event_id"]: ("wrong player", other["match_date"])}
        with self.assertRaises(ValueError):
            g.plan_writes([other], collision, today=self.today, refresh_days=7)

    def test_only_recent_no_inventory_network_call(self):
        from unittest.mock import patch
        rows = [self.row("today", "2026-12-25"), self.row("cutoff", "2026-12-18")]
        with patch.object(g.requests, "get") as get:
            self.assertEqual(g.fetch_existing_keys(rows, self.today, 7), {})
            get.assert_not_called()
        self.assertEqual(g.plan_writes(rows, {}, today=self.today, refresh_days=7)[0], rows)

    def test_bad_canonical_identity_no_inventory_request(self):
        from unittest.mock import patch
        with patch.object(g.requests, "get") as get:
            row = dict(self.row("real", "2026-10-01"), event_id="2026-10-01:wrong")
            self.assertIsNone(g.fetch_existing_keys([row], self.today, 7))
            get.assert_not_called()

    def test_bad_inventory_and_duplicate_page_fail_closed(self):
        from unittest.mock import Mock, patch
        old = self.row("alpha", "2026-10-01")
        for resp in ([Mock(ok=False, status_code=402)],
                     [Mock(ok=True, json=lambda: {"error": "not a list"})],
                     [Mock(ok=True, json=lambda: [dict(old, player_key="wrong identity")])],
                     [Mock(ok=True, json=lambda: [old]), Mock(ok=True, json=lambda: [old])]):
            with self.subTest(resp=resp), patch.object(g.requests, "get", side_effect=resp):
                self.assertIsNone(g.fetch_existing_keys([old], self.today, 7))

    def test_main_actual_bounded_inventory_never_rewrites_known_old_key(self):
        from datetime import datetime, timedelta, timezone
        from unittest.mock import Mock, patch
        day = datetime.now(timezone.utc).date()
        old_day = (day - timedelta(days=10)).isoformat()
        recent_day = day.isoformat()
        raw = [fpl(player_name="Old Alpha", match_date=old_day, match_id="1"),
               fpl(player_name="Old Alpha", match_date=recent_day, match_id="2", shots=None),
               fpl(player_name="Old Beta", player_id=356, match_date=old_day, match_id="1"),
               fpl(player_name="Old Beta", player_id=356, match_date=recent_day, match_id="2")]
        old = self.row("old alpha", old_day)
        with patch.multiple(g, SB="https://example.invalid", SK="mock",
                            fetch_all=Mock(return_value=raw)), patch.dict("os.environ", {"GAME_LOG_REFRESH_DAYS": "7"}), \
             patch.object(g.requests, "get", side_effect=[Mock(ok=True, json=lambda: [old]), Mock(ok=True, json=lambda: [])]) as get, \
             patch.object(g.requests, "post", return_value=Mock(ok=True)) as post, patch.object(g.requests, "delete") as delete:
            self.assertEqual(g.main(), 0)
        written = [row for call in post.call_args_list for row in call.kwargs["json"]]
        self.assertEqual({row["event_id"] for row in written}, {f"{old_day}:old beta", f"{recent_day}:old alpha", f"{recent_day}:old beta"})
        self.assertNotIn("shots", next(row for row in written if row["event_id"] == f"{recent_day}:old alpha"))
        self.assertEqual(get.call_count, 2)
        self.assertEqual(get.call_args_list[0].kwargs["params"]["and"], f"(event_id.gte.{old_day},event_id.lt.{(day - timedelta(days=9)).isoformat()})")
        delete.assert_not_called()


class PassBridgeTests(unittest.TestCase):
    def setUp(self):
        from datetime import datetime,timedelta,timezone
        self.today=datetime.now(timezone.utc).date()
        self.day=(self.today-timedelta(days=1)).isoformat()

    def raw(self,**extra):
        row={"source":"apif","match_id":"apif:92","player_id":15630,"player_name":"K. Mendoza",
             "team":"Home","league":"League","match_date":self.day,"minutes":90}
        row.update(extra)
        return row

    def target(self,**extra):
        row=dict(g.to_log_row(self.raw()),passes=None)
        row.update(extra)
        return row

    def source(self,**extra):
        row={"fixture_id":92,"player_id":15630,"player_name":"K. Mendoza","team":"Home",
             "match_date":self.day,"minutes":90,"passes":0}
        row.update(extra)
        return row

    def page(self,rows,status=200,cr=None):
        from unittest.mock import Mock
        headers={"Content-Range":cr} if cr else {}
        return Mock(status_code=status,headers=headers,json=lambda:rows)

    def run_bridge(self,targets,raw,source,returned,canonical=None,source_cr=None,source_status=200,patch_status=200,native=None):
        from unittest.mock import patch
        if canonical is None: canonical=g.build_canonical(raw)
        cr=source_cr or (f"0-{len(source)-1}/{len(source)}" if source else "*/0")
        native=[self.raw()] if native is None else native
        native_cr=f"0-{len(native)-1}/{len(native)}" if native else "*/0"
        with patch.multiple(g,SB="https://example.invalid",SK="fake"), \
             patch.object(g,"_pass_windows",return_value=[(self.day,self.day)]), \
             patch.object(g.requests,"get",side_effect=[self.page(targets),self.page(native,cr=native_cr),self.page(source,source_status,cr)]) as get, \
             patch.object(g.requests,"patch",return_value=self.page(returned,patch_status)) as write, \
             patch.object(g.requests,"post") as post:
            n=g.repair_recent_passes(raw,canonical,self.today)
        post.assert_not_called()
        return n,get,write

    def test_exact_measured_zero_and_positive_minimal_null_only_patch(self):
        for passes in (0,37):
            with self.subTest(passes=passes):
                target=self.target()
                n,get,write=self.run_bridge([target],[self.raw()],[self.source(passes=passes)],
                                            [dict(target,passes=float(passes))])
                self.assertEqual(n,1)
                self.assertEqual(get.call_count,3); write.assert_called_once()
                params=get.call_args_list[2].kwargs["params"]
                self.assertEqual(params["match_date"],"eq."+self.day)
                self.assertEqual(params["player_id"],"in.(15630)")
                self.assertNotIn("fixture_id",params) # detect same-day second fixture
                self.assertEqual(get.call_args_list[2].kwargs["headers"]["Prefer"],"count=exact")
                self.assertEqual(write.call_args.kwargs["json"],{"passes":passes})
                filters=write.call_args.kwargs["params"]
                self.assertEqual(filters,{"player_key":"eq.k mendoza","event_id":"eq."+self.day+":k mendoza",
                    "player_id":"eq.15630","player_name":"eq.K. Mendoza","source":"eq.apif","match_date":"eq."+self.day,
                    "team":"eq.Home","league":"eq.League","minutes":"eq.90","passes":"is.null","select":g.PASS_TARGET_FIELDS})
                self.assertEqual(write.call_args.kwargs["headers"]["Prefer"],"return=representation")

    def test_raw_or_canonical_same_day_identity_conflicts_never_query_source(self):
        original=self.raw(); target=self.target()
        cases=[
            [original,self.raw(match_id="apif:999")],
            [original,self.raw(player_id=2)],
            [original,self.raw(source="espn",match_id="espn:12",player_id=23)],
            [original,self.raw(match_id="apif:5",player_name="Different Name")],
            [self.raw(match_id="unknown:92")],
            [self.raw(team="Other")],
            [self.raw(minutes=70)],
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                n,get,write=self.run_bridge([target],raw,[self.source()],[])
                self.assertEqual(n,0); get.assert_called_once(); write.assert_not_called()
        n,get,write=self.run_bridge([target],[original],[self.source()],[],
                                    canonical=[dict(target,source="apif+history")])
        self.assertEqual(n,0); get.assert_called_once(); write.assert_not_called()

    def test_native_history_recheck_rejects_new_conflict_or_missing_row(self):
        target=self.target()
        for native in ([],[self.raw(match_id="apif:999")],[self.raw(),self.raw(match_id="apif:999")],
                       [self.raw(team="Other")],[self.raw(minutes=89)]):
            n,get,write=self.run_bridge([target],[self.raw()],[self.source()],[],native=native)
            self.assertEqual(n,0); self.assertEqual(get.call_count,2); write.assert_not_called()

    def test_source_missing_wrong_fixture_id_or_same_day_duplicate_never_patch(self):
        target=self.target()
        for source in ([],[self.source(fixture_id=12)],[self.source(player_id=8)],
                       [self.source(team="Other")],[self.source(minutes=80)],
                       [self.source(passes=None)],[self.source(passes=False)],[self.source(passes=-1)],
                       [self.source(),self.source(fixture_id=999)]):
            with self.subTest(source=source):
                n,get,write=self.run_bridge([target],[self.raw()],source,[])
                self.assertEqual(n,0); write.assert_not_called()

    def test_incomplete_source_scan_denial_and_patch_readback_race(self):
        target=self.target()
        for cr,status in (("0-0/2",206),("0-0/*",206),("0-0/1",402)):
            with self.subTest(cr=cr,status=status):
                n,get,write=self.run_bridge([target],[self.raw()],[self.source()],[],
                                            source_cr=cr,source_status=status)
                self.assertEqual(n,0); write.assert_not_called()
        for returned,status in (([],200),([dict(target,passes=1)],200),([],402)):
            n,get,write=self.run_bridge([target],[self.raw()],[self.source()],returned,patch_status=status)
            self.assertEqual(n,0); write.assert_called_once()
        # A stored measurement fails the candidate predicate; never overwritten.
        n,get,write=self.run_bridge([dict(target,passes=12)],[self.raw()],[self.source()],[])
        self.assertEqual(n,0); get.assert_called_once(); write.assert_not_called()

    def test_missing_identity_candidate_does_not_block_other_valid_target(self):
        target=self.target()
        missing=dict(target,event_id=self.day+":other",player_key="other",player_name="Other",league=None)
        n,get,write=self.run_bridge([missing,target],[self.raw()],[self.source()],[dict(target,passes=0)])
        self.assertEqual(n,1); write.assert_called_once()

    def test_actual_main_schedule_runs_bridge_after_successful_normal_sync(self):
        from unittest.mock import Mock,patch
        row=self.raw(); target=self.target()
        with patch.multiple(g,SB="https://example.invalid",SK="fake",fetch_all=Mock(return_value=[row]),
                            fetch_existing_keys=Mock(return_value={}),sync_update=Mock(return_value=(1,0))), \
             patch.dict(g.os.environ,{"GAME_LOG_REPAIR_PASSES":"1"}), \
             patch.object(g,"_pass_windows",return_value=[(self.day,self.day)]), \
             patch.object(g.requests,"get",side_effect=[self.page([target]),self.page([row],cr="0-0/1"),self.page([self.source()],cr="0-0/1")]) as get, \
             patch.object(g.requests,"patch",return_value=self.page([dict(target,passes=0)])) as write:
            self.assertEqual(g.main(),0)
            self.assertNotIn("passes",g.sync_update.call_args.args[0][0])
        self.assertEqual(get.call_count,3); write.assert_called_once()
        with patch.multiple(g,SB="https://example.invalid",SK="fake",fetch_all=Mock(return_value=[row]),
                            fetch_existing_keys=Mock(return_value={}),sync_update=Mock(return_value=(0,75))), \
             patch.dict(g.os.environ,{"GAME_LOG_REPAIR_PASSES":"1"}), patch.object(g,"repair_recent_passes") as repair:
            self.assertEqual(g.main(),75); repair.assert_not_called()

    def test_caps_count_attempts_and_native_fixture_limit(self):
        from unittest.mock import patch
        # First run: 51 players, one native fixture. Race removes all matching NULLs:
        # cap attempts, not just acknowledged writes.
        raw=[]; target=[]; daily=[]
        for i in range(51):
            name=f"Player {chr(65+i//26)}{chr(65+i%26)}"
            r=self.raw(player_id=100+i,player_name=name)
            raw.append(r); target.append(dict(g.to_log_row(r),passes=None))
            daily.append(self.source(player_id=100+i,player_name=name))
        with patch.multiple(g,SB="https://example.invalid",SK="fake"), \
             patch.object(g,"_pass_windows",return_value=[(self.day,self.day)]), \
             patch.object(g.requests,"get",side_effect=[self.page(target),self.page(raw,cr="0-50/51"),
                                                        self.page(daily,cr="0-50/51")]) as get, \
             patch.object(g.requests,"patch",return_value=self.page([])) as write:
            self.assertEqual(g.repair_recent_passes(raw,g.build_canonical(raw),self.today),0)
        self.assertEqual(get.call_count,3); self.assertEqual(write.call_count,50)
        # Second run: six distinct fixtures; only first five are confirmed/queried.
        raw=[];target=[];daily=[]
        for i in range(6):
            name=f"Player {chr(65+i)}"
            r=self.raw(player_id=100+i,match_id=f"apif:{92+i}",player_name=name)
            raw.append(r);target.append(dict(g.to_log_row(r),passes=None))
            daily.append(self.source(player_id=100+i,fixture_id=92+i,player_name=name))
        with patch.multiple(g,SB="https://example.invalid",SK="fake"), \
             patch.object(g,"_pass_windows",return_value=[(self.day,self.day)]), \
             patch.object(g.requests,"get",side_effect=[self.page(target),self.page(raw[:5],cr="0-4/5"),
                                                        self.page(daily[:5],cr="0-4/5")]) as get, \
             patch.object(g.requests,"patch",return_value=self.page([])) as write:
            self.assertEqual(g.repair_recent_passes(raw,g.build_canonical(raw),self.today),0)
        self.assertEqual(write.call_count,5)
        self.assertEqual(get.call_args_list[1].kwargs["params"]["player_id"],"in.(100,101,102,103,104)")

    def test_rotating_windows_cover_each_recent_day(self):
        from datetime import date,timedelta
        starts=[]
        for i in range(14):
            today=self.today+timedelta(days=i)
            windows=list(g._pass_windows(today))
            starts.append((date.fromisoformat(windows[0][0])-(today-timedelta(days=14))).days)
            days=[]
            for low,high in windows:
                a,b=date.fromisoformat(low),date.fromisoformat(high)
                days.extend(a+timedelta(days=j) for j in range((b-a).days+1))
            self.assertEqual(sorted(days),[today-timedelta(days=j) for j in range(14,0,-1)])
        self.assertEqual(set(starts),set(range(14)))

    def test_sync_unknown_passes_never_sent_as_null(self):
        from unittest.mock import Mock,patch
        target=self.target()
        with patch.object(g.requests,"post",return_value=Mock(ok=True)) as post:
            self.assertEqual(g.sync_update([target]),(1,0))
        self.assertNotIn("passes",post.call_args.kwargs["json"][0])
        self.assertIsNone(target["passes"])


class PassRepairQuotaScopeTests(unittest.TestCase):
    def test_real_wrapper_scoped_single_transport_and_restored_normal_retry(self):
        from unittest.mock import Mock,patch
        import netrattler_quota_retry as q
        for method in ("GET","PATCH"):
            with self.subTest(method=method), \
                 patch.dict(q.os.environ,{"NETRATTLER_QUOTA_RETRY":"1","NETRATTLER_QUOTA_RETRIES":"1"}), \
                 patch.object(q,"_INSTALLED",False),patch.object(q,"_FAILED_ROUNDS",0), \
                 patch.object(q.time,"sleep") as sleep, \
                 patch.object(g.requests.sessions.Session,"send",side_effect=[
                    Mock(status_code=402),Mock(status_code=402),Mock(status_code=200)]) as send:
                self.assertTrue(q.install())
                request=Mock(method=method,url="https://example.invalid/rest/v1/player_game_log")
                # Exception still restores default wrapper policy.
                with self.assertRaises(ValueError):
                    with q.without_retries():
                        self.assertEqual(g.requests.sessions.Session().send(request).status_code,402)
                        send.assert_called_once(); sleep.assert_not_called()
                        raise ValueError("test")
                self.assertEqual(g.requests.sessions.Session().send(request).status_code,200)
                self.assertEqual(send.call_count,3); sleep.assert_called_once()

class SurnameIndexParityTests(unittest.TestCase):
    @staticmethod
    def legacy_index(rows):
        # Reference former full same-day scan, retaining even tokenless names.
        from collections import defaultdict
        day = defaultdict(list)
        for row in rows:
            if row.get("source") == "espn" and row.get("player_name"):
                day[row["match_date"]].append(row)
        class FullDay:
            def get(self, key, default):
                return [(row, g.norm_name(row["player_name"])) for row in day.get(key[0], [])]
        return FullDay()

    def sample(self, old_day, day):
        return [
            fpl(player_name="B. Fernandes", team="Man Utd", match_date=day, match_id="fp:1",
                player_id=1, shots=None, opponent="Away", is_home=True),
            espn(player_name="Bruno Fernandes", team="Manchester United", match_date=day, match_id="es:1", player_id=31),
            fpl(player_name="Sørensen", team="Leeds", match_date=day, match_id="fp:2", player_id=2),
            espn(player_name="Bo Sørensen", team="Leeds", match_date=day, match_id="es:2", player_id=32),
            fpl(player_name="Silva", team="Chelsea", match_date=day, match_id="fp:3", player_id=3),
            espn(player_name="Bernardo Silva", team="Man City", match_date=day, match_id="es:3", player_id=33),
            espn(player_name="André Silva", team="Chelsea", match_date=day, match_id="es:4", player_id=34),
            espn(player_name="André Silva", team="Chelsea", match_date=day, match_id="es:4", player_id=34),
            fpl(player_name="Fernandes", team="Man Utd", match_date=old_day, match_id="fp:0", player_id=1),
            fpl(player_name="Other", team="Man Utd", match_date=old_day, match_id="fp:9", player_id=9),
            espn(player_name="Different Other", team="Man Utd", match_date=day, match_id="es:9", player_id=39),
            fpl(player_name="Pelé", team="Santos", match_date=day, match_id="fp:11", player_id=11),
            espn(player_name="Pelé", team="Santos", match_date=day, match_id="es:11", player_id=41),
            espn(player_name="!!!", match_date=day, match_id="es:12", player_id=42),
            espn(player_name="", match_date=day, match_id="es:13", player_id=43),
            espn(player_name=None, match_date=day, match_id="es:14", player_id=44),
            fpl(player_name=1234, match_date=day, match_id="fp:15", player_id=15),
        ]

    def test_exact_canonical_and_persisted_main_payload_parity(self):
        import copy, random
        from datetime import datetime, timezone, timedelta
        from unittest.mock import Mock, patch
        today = datetime.now(timezone.utc).date()
        old_day, day = (today - timedelta(days=10)).isoformat(), today.isoformat()
        raw = self.sample(old_day, day)
        saved = copy.deepcopy(raw)
        for seed in range(10):
            rows = list(raw); random.Random(seed).shuffle(rows)
            actual = g.build_canonical(rows)
            with patch.object(g, "_espn_surname_index", self.legacy_index):
                legacy = g.build_canonical(rows)
            self.assertEqual(actual, legacy)
        self.assertEqual(saved, raw)
        by_key = {o["event_id"]: o for o in g.build_canonical(raw)}
        self.assertIn(day+":silva", by_key)  # duplicate ESPN records cannot manufacture uniqueness
        self.assertNotIn(day+":pele", by_key)  # conflicting provider identities are unbound
        self.assertNotIn(day+":bruno fernandes", by_key)
        # Tokenless names retain their old canonical behavior; main fails closed
        # on their empty identity. Use the same valid subset for persisted parity.
        raw = [r for r in raw if g.norm_name(r.get("player_name"))]
        def entry(index):
            # Actual main, canonicalization, trim, inventory, plan, sync_update;
            # mock only network and raw inventory. Pass bridge receives untouched inputs.
            with patch.multiple(g, SB="https://example.invalid", SK="mock", fetch_all=Mock(return_value=raw),
                                _espn_surname_index=index), patch.dict(g.os.environ, {
                "GAME_LOG_REFRESH_DAYS":"7","GAME_LOG_REPAIR_PASSES":"1",
                "GAME_LOG_ACTIVE_DAYS":"60","GAME_LOG_MAX_GAMES":"25"}), \
                 patch.object(g.requests, "get", side_effect=[Mock(ok=True, json=lambda: [
                    {"player_key":"bruno fernandes","event_id":old_day+":bruno fernandes"}]),
                    Mock(ok=True, json=lambda: [])]) as get, \
                 patch.object(g.requests, "post", return_value=Mock(ok=True)) as post, \
                 patch.object(g.requests, "delete") as delete, \
                 patch.object(g, "repair_recent_passes") as repair:
                self.assertEqual(g.main(), 0)
                delete.assert_not_called()
                self.assertEqual(repair.call_args.args[0], raw)
                payload = [[{k:v for k,v in row.items() if k!="updated_at"} for row in call.kwargs["json"]]
                           for call in post.call_args_list]
                bridge_rows = [{k:v for k,v in row.items() if k!="updated_at"} for row in repair.call_args.args[1]]
                return payload, [call.kwargs["params"] for call in get.call_args_list], bridge_rows
        current = g._espn_surname_index
        self.assertEqual(entry(current), entry(self.legacy_index))

    def test_surname_index_reduces_predicate_calls_not_matches(self):
        from unittest.mock import patch
        import string
        rows = []
        for i, a in enumerate(string.ascii_lowercase):
            for j, b in enumerate(string.ascii_lowercase[:10]):
                surname = "Name"+a+b
                n = i*10+j
                rows.append(fpl(player_name=surname, player_id=n, match_id="fp:"+str(n)))
                rows.append(espn(player_name="Given "+surname, player_id=n+1000, match_id="es:"+str(n)))
        with patch.object(g, "name_covers", wraps=g.name_covers) as predicate:
            actual = g.build_canonical(rows)
            evaluated = predicate.call_count
        with patch.object(g, "_espn_surname_index", self.legacy_index), \
             patch.object(g, "name_covers", wraps=g.name_covers) as predicate:
            expected = g.build_canonical(rows)
            original_evaluated = predicate.call_count
        self.assertEqual(actual, expected)
        self.assertEqual((evaluated, original_evaluated), (260, 67600))

class CanonicalIdentityQuarantineTests(unittest.TestCase):
    def setUp(self):
        from datetime import datetime, timezone
        self.day = datetime.now(timezone.utc).date().isoformat()

    def row(self, **extra):
        raw = dict(source="apif", match_id="apif:123", player_id=42,
                   player_name="Shared Name", team="Home", league="League",
                   opponent="Away", is_home=True, match_date=self.day,
                   minutes=90, shots=None, shots_on=0)
        raw.update(extra)
        return raw

    def test_same_native_partial_values_zero_and_provider_provenance_preserved(self):
        for source, fixture in (("apif", "apif:123"), ("espn", "espn-123"),
                                ("fplci", f"{g.season_of(self.day) % 100:02d}-{(g.season_of(self.day)+1) % 100:02d}-prem-home-vs-away")):
            a = self.row(source=source, match_id=fixture, player_id=42, shots=None,
                         xg=0.0, tackles=None)
            b = self.row(source=source, match_id=fixture, player_id="42", shots=0,
                         xg=None, tackles=2, opponent=None, is_home=None)
            with self.subTest(source=source):
                for rows in ([a, b], [b, a]):
                    [out] = g.build_canonical(rows)
                    self.assertEqual(out["source"], source)
                    self.assertEqual((out["shots"], out["sot"], out["xg"], out["tackles"]), (0, 0, 0.0, 2))
                    self.assertEqual((out["home_team"], out["away_team"]), ("Home", "Away"))

    def test_conflicting_native_id_and_context_quarantine_for_all_orders(self):
        import itertools
        from contextlib import redirect_stdout
        from io import StringIO
        first = self.row()
        for change, reason in (
            ({"match_id":"apif:456"}, "native_fixture_conflict"),
            ({"player_id":43}, "native_player_conflict"),
            ({"team":"Other Club"}, "context_conflict"),
            ({"league":"Other League"}, "context_conflict"),
            ({"opponent":"Other Opponent"}, "context_conflict"),
            ({"is_home":False}, "context_conflict"),
        ):
            second = dict(first, **change)
            third = dict(first, shots=5)
            with self.subTest(change=change):
                for order in itertools.permutations((first, second, third)):
                    log = StringIO()
                    with redirect_stdout(log):
                        self.assertEqual(g.build_canonical(list(order)), [])
                    self.assertIn("1 synthetic keys withheld", log.getvalue())
                    self.assertIn(reason+"=1", log.getvalue())

    def test_same_native_measurement_conflicts_withhold_all_orders(self):
        import itertools
        from contextlib import redirect_stdout
        from io import StringIO
        year = g.season_of(self.day)
        for source, fixture in (("apif", "apif:123"), ("espn", "espn-123"),
                                ("fplci", f"{year%100:02d}-{(year+1)%100:02d}-prem-home-vs-away")):
            a = self.row(source=source, match_id=fixture, shots=0, goals=0, xg=0.0, tackles=0,
                         assists=0, fouls_committed=0, fouls_drawn=0, yellow=0, red=0, saves=0)
            for field, value in (("minutes",75), ("shots",1), ("shots_on",1), ("goals",1),
                                 ("xg",1), ("tackles",1), ("assists",1), ("fouls_committed",1),
                                 ("fouls_drawn",1), ("yellow",1), ("red",1), ("saves",1)):
                b = dict(a, **{field:value})
                for rows in itertools.permutations((a,b,dict(a))):
                    with self.subTest(source=source, field=field), redirect_stdout(StringIO()) as log:
                        self.assertEqual(g.build_canonical(rows), [])
                    self.assertIn("native_measurement_conflict=1", log.getvalue())
            b = dict(a, shots=2)
            for rows in itertools.permutations((a,b,dict(a,player_id=43))):
                with redirect_stdout(StringIO()) as log:
                    self.assertEqual(g.build_canonical(rows), [])
                self.assertIn("native_player_conflict=1", log.getvalue())
            independent = dict(a, player_name="Other Player", player_id=55)
            for rows in itertools.permutations((a,b,independent)):
                with redirect_stdout(StringIO()):
                    self.assertEqual(g.build_canonical(rows), [g.to_log_row(independent)])

    def test_native_measurement_conflict_cannot_be_salvaged_across_providers(self):
        import itertools
        from contextlib import redirect_stdout
        from io import StringIO
        a = self.row(shots=0)
        b = dict(a, shots=1)
        other = dict(a, source="espn", match_id="espn-123", player_id=1234)
        for rows in itertools.permutations((a,b,other)):
            with redirect_stdout(StringIO()) as log:
                self.assertEqual(g.build_canonical(rows), [])
            self.assertIn("cross_provider_unbound=1", log.getvalue())
            self.assertNotIn("CANONICAL_STANDALONE_FALLBACK", log.getvalue())

    def test_native_measurement_types_preserve_zero_null_and_exact_numeric_values(self):
        from contextlib import redirect_stdout
        from io import StringIO
        huge = 10**1000
        equal_or_partial = [(0,None), (None,0), (0,0.0), (2,2.0), (huge,huge),
                            ("bad","bad"), (True,True), (float("inf"),float("inf"))]
        conflicts = [(0,1), (True,1), (False,0.0), ("0",0), ("bad","other"),
                     ([],{}), ([1],[2]), (huge,1.0), (huge,huge+1),
                     (2**53+1,float(2**53)), (float("nan"),float("nan")),
                     (float("inf"),float("-inf")), (float("inf"),0)]
        for (left,right), expected in ([(p,False) for p in equal_or_partial] +
                                       [(p,True) for p in conflicts]):
            a,b = self.row(shots=left),self.row(shots=right)
            for rows in ([a,b],[b,a]):
                with self.subTest(expected=expected, types=(type(left), type(right))), redirect_stdout(StringIO()) as log:
                    out = g.build_canonical(rows)
                    self.assertEqual(len(out), 0 if expected else 1)
                    if not expected:
                        self.assertEqual(out[0]["shots"], left if left is not None else right)
                self.assertEqual("native_measurement_conflict=1" in log.getvalue(), expected)

    def test_missing_or_malformed_native_identity_does_not_invent_a_merge(self):
        from contextlib import redirect_stdout
        from io import StringIO
        first = self.row()
        for change in ({"match_id":"unknown"}, {"player_id":None},
                       {"player_id":True}, {"player_id":"0"},
                       {"source":"unverified"}):
            second = dict(first, **change)
            with self.subTest(change=change), redirect_stdout(StringIO()) as log:
                # Independently projected observation remains unchanged;
                # the missing ID is not manufactured or compared as an alias.
                self.assertEqual(g.build_canonical([second]), [g.to_log_row(second)])
                self.assertEqual(g.build_canonical([second, first]), [])
                self.assertIn("native_identity_missing=1", log.getvalue())

    def test_equal_numeric_athlete_ids_across_provider_namespaces_never_prove_identity(self):
        from contextlib import redirect_stdout
        from io import StringIO
        a = self.row(source="apif", match_id="apif:123", player_id=42)
        b = self.row(source="espn", match_id="espn-123", player_id=42)
        with redirect_stdout(StringIO()) as log:
            self.assertEqual(g.build_canonical([a, b]), [])
            self.assertIn("cross_provider_unbound=1", log.getvalue())
        self.assertEqual(g.build_canonical([a]), [g.to_log_row(a)])
        self.assertEqual(g.build_canonical([b]), [g.to_log_row(b)])

    def test_actual_main_only_unambiguous_keys_are_submitted(self):
        from unittest.mock import Mock, patch
        a = self.row()
        b = self.row(player_id=43, team="Other Club")
        c = self.row(player_name="Independent Player", match_id="apif:999", player_id=99, shots=0)
        with patch.multiple(g, SB="https://example.invalid", SK="mock", fetch_all=Mock(return_value=[a,b,c])), \
             patch.dict(g.os.environ, {"GAME_LOG_REPAIR_PASSES":"0", "GAME_LOG_REFRESH_DAYS":"7"}), \
             patch.object(g.requests, "get") as get, patch.object(g.requests,"post",return_value=Mock(ok=True)) as post, \
             patch.object(g.requests,"delete") as delete:
            self.assertEqual(g.main(),0)
            get.assert_not_called()
            delete.assert_not_called()
            self.assertEqual(len(post.call_args.kwargs["json"]),1)
            self.assertEqual(post.call_args.kwargs["json"][0]["player_key"],"independent player")
            self.assertEqual(post.call_args.kwargs["json"][0]["shots"],0)

class CanonicalRewriteOnlyFallbackTests(unittest.TestCase):
    def setUp(self):
        from datetime import datetime, timezone
        self.day = datetime.now(timezone.utc).date().isoformat()

    def alias(self, **extra):
        year = g.season_of(self.day)
        row = dict(source="fplci", match_id=f"{year%100:02d}-{(year+1)%100:02d}-prem-liverpool-vs-away",
                   player_id=42, player_name="M. Salah", team="Liverpool", league="Premier League",
                   opponent="Away", is_home=True, match_date=self.day, minutes=90,
                   xg=0.8, tackles=3, shots=4, shots_on=2)
        row.update(extra)
        return row

    def native(self, **extra):
        row = dict(source="espn", match_id="espn-123", player_id=1234, player_name="Mohamed Salah",
                   team="Liverpool", league="Premier League", opponent="Away", is_home=True,
                   match_date=self.day, minutes=None, goals=1, shots_on=3)
        row.update(extra)
        return row

    def test_actual_rewrite_only_pair_emits_exact_original_native_observation(self):
        import copy
        from contextlib import redirect_stdout
        from io import StringIO
        alias, native = self.alias(), self.native()
        original = copy.deepcopy([alias,native])
        for rows in ([alias,native], [native,alias]):
            with redirect_stdout(StringIO()) as log:
                [out] = g.build_canonical(rows)
            self.assertEqual(out, g.to_log_row(native))
            self.assertEqual((out["source"],out["player_name"],out["player_id"]),("espn","Mohamed Salah","1234"))
            self.assertEqual((out["goals"],out["sot"]), (1,3))
            self.assertIsNone(out["xg"]); self.assertIsNone(out["tackles"]); self.assertIsNone(out["minutes"])
            self.assertIn("CANONICAL_STANDALONE_FALLBACK: rewrite_only_single=1",log.getvalue())
            self.assertNotIn("CANONICAL_IDENTITY_QUARANTINE",log.getvalue())
        self.assertEqual([alias,native], original)

    def test_two_original_names_still_quarantine_even_when_one_dominates(self):
        native = self.native(minutes=90, goals=1, shots_on=3, xg=0.8, tackles=3)
        other = self.alias(player_name="Mohamed Salah", minutes=90, goals=1, shots_on=3, xg=None, tackles=None, shots=None)
        self.assertEqual(g.build_canonical([native,other]),[])
        # Distinct raw display spelling but same normalized original key is not
        # evidence that a legacy rewrite actually created the collision.
        other = dict(other, player_name="Mohamed  Salah")
        self.assertEqual(g.build_canonical([other,native]),[])

    def test_rewrite_only_without_exact_context_or_valid_native_ids_is_quarantined(self):
        for alias in (self.alias(opponent=None),self.alias(opponent="   "),
                      self.alias(opponent="Liverpool"),self.alias(league="Other"),self.alias(is_home=False),
                      self.alias(match_id="unknown"),self.alias(player_id=None)):
            with self.subTest(alias=alias):
                self.assertEqual(g.build_canonical([alias,self.native()]),[])
        for native in (self.native(match_id="unknown"), self.native(player_id=None),
                       self.native(is_home=None), self.native(opponent=None)):
            with self.subTest(native=native):
                self.assertEqual(g.build_canonical([self.alias(),native]),[])

    def test_historical_name_rewrite_conflicting_labels_do_not_modify_native_row(self):
        from datetime import timedelta, date
        old_day = (date.fromisoformat(self.day)-timedelta(days=1)).isoformat()
        # Ensure previous fixture is in the same legacy season scope even on July 1.
        if g.season_of(old_day) != g.season_of(self.day):
            old_day = (date.fromisoformat(self.day)+timedelta(days=1)).isoformat()
            self.skipTest("season boundary fixture")
        old_a = self.alias(match_date=old_day)
        old_n = self.native(match_date=old_day,match_id="espn-777")
        conflicting = self.alias(team="Other Club")
        out = g.build_canonical([old_a,old_n,conflicting,self.native()])
        self.assertEqual({r["match_date"]:r for r in out},
                         {old_day:g.to_log_row(old_n),self.day:g.to_log_row(self.native())})

    def test_real_club_alias_labels_keep_only_natively_named_observation(self):
        from contextlib import redirect_stdout
        from io import StringIO
        for alias_team, native_team, alias_opp, native_opp in (
            ("Man City","Manchester City","Spurs","Tottenham Hotspur"),
            ("Spurs","Tottenham Hotspur","Man City","Manchester City"),
        ):
            alias = self.alias(team=alias_team,opponent=alias_opp)
            native = self.native(team=native_team,opponent=native_opp)
            with self.subTest(alias_team=alias_team):
                for rows in ([alias,native],[native,alias]):
                    with redirect_stdout(StringIO()) as log:
                        [out]=g.build_canonical(rows)
                    self.assertEqual(out,g.to_log_row(native))
                    self.assertEqual((out["team"],out["home_team"],out["away_team"]),
                                     (native_team,native_team,native_opp))
                    self.assertIsNone(out["minutes"]);self.assertIsNone(out["xg"])
                    self.assertIn("rewrite_only_single=1",log.getvalue())

    def test_different_opponent_label_discarded_and_own_context_preserved(self):
        native = self.native()
        [out] = g.build_canonical([self.alias(opponent="Other Opponent"),native])
        self.assertEqual(out,g.to_log_row(native))
        self.assertEqual(out["away_team"],"Away")

    def test_repeated_provider_and_same_provider_native_conflict_never_rescued(self):
        from itertools import permutations
        first = self.alias()
        for duplicate in (dict(first), self.alias(player_id=43),
                          self.alias(match_id=first["match_id"]+"-other")):
            for order in permutations((first,duplicate,self.native())):
                self.assertEqual(g.build_canonical(list(order)),[])

    def test_multiple_native_original_rows_and_alias_never_rescued(self):
        native = self.native()
        other = dict(native,source="apif",match_id="apif:456",player_id=456,minutes=90)
        self.assertEqual(g.build_canonical([self.alias(),native,other]),[])

    def test_actual_main_salvages_only_untouched_original_row_and_no_extra_reads(self):
        from unittest.mock import Mock,patch
        incoming=[self.alias(),self.native(),self.alias(player_name="Independent",player_id=99,shots=0)]
        with patch.multiple(g,SB="https://example.invalid",SK="mock",fetch_all=Mock(return_value=incoming)), \
             patch.dict(g.os.environ,{"GAME_LOG_REPAIR_PASSES":"0","GAME_LOG_REFRESH_DAYS":"7"}), \
             patch.object(g.requests,"get") as get,patch.object(g.requests,"post",return_value=Mock(ok=True)) as post,\
             patch.object(g.requests,"delete") as delete:
            self.assertEqual(g.main(),0)
            get.assert_not_called();delete.assert_not_called()
            rows=[r for call in post.call_args_list for r in call.kwargs["json"]]
            [salvaged]=[r for r in rows if r["player_key"]=="mohamed salah"]
            # Sparse insert payload intentionally omits unobserved shots only;
            # nothing from the discarded source is inherited.
            expected={k:v for k,v in g.to_log_row(incoming[1]).items()
                      if not (k in ("shots","passes") and v is None)}
            self.assertEqual({k:v for k,v in salvaged.items() if k!="updated_at"},expected)
            self.assertEqual(len(rows),2)
