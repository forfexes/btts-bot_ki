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

    def test_same_match_merges_to_one_row(self):
        out = g.build_canonical([fpl(), espn()])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["player_name"], "Erling Haaland")
        self.assertEqual(out[0]["tackles"], 1); self.assertEqual(out[0]["minutes"], 90)

    def test_fpl_only_dates_use_espn_name_via_player_id(self):
        old = fpl(match_id=2, match_date="2025-08-20")  # kein ESPN-Spiel an dem Tag
        out = g.build_canonical([fpl(), espn(), old])
        self.assertEqual({r["player_key"] for r in out}, {"erling haaland"})
        self.assertEqual(len(out), 2)

    def test_different_players_same_surname_not_merged(self):
        a = fpl(player_id=1, player_name="Silva", team="Chelsea")
        b = espn(player_name="Bernardo Silva", team="Manchester City")
        out = g.build_canonical([a, b])
        self.assertEqual(len(out), 2)


    def test_fpl_id_reuse_across_seasons_not_merged(self):
        other = fpl(player_id=355, player_name="Mykolenko", team="Everton", match_date="2025-09-01", match_id=50)
        out = g.build_canonical([fpl(match_date="2026-09-01"), espn(match_date="2026-09-01"), other])
        self.assertEqual({r["player_key"] for r in out}, {"erling haaland", "mykolenko"})

    def test_previous_season_short_name_mapped_by_name_and_team(self):
        prev = fpl(player_id=999, match_date="2025-09-01", match_id=77)
        cur = fpl(player_id=411, match_date="2026-09-01", match_id=78)
        out = g.build_canonical([prev, cur, espn(match_date="2026-09-01")])
        self.assertEqual({r["player_key"] for r in out}, {"erling haaland"})
        self.assertEqual(len(out), 2)


    def test_initial_short_name(self):
        a = fpl(player_name="B.Fernandes", team="Man Utd", match_date="2026-09-01")
        b = espn(player_name="Bruno Fernandes", team="Manchester United", match_date="2026-09-01")
        out = g.build_canonical([a, b])
        self.assertEqual(len(out), 1); self.assertEqual(out[0]["player_key"], "bruno fernandes")


    def test_trim_keeps_last_n_and_active_only(self):
        from datetime import date
        rows = [{"player_key": "a", "match_date": f"2026-10-{d:02d}"} for d in range(1, 21)]
        rows += [{"player_key": "b", "match_date": "2026-05-01"}]
        out = g.trim_rows(rows, max_games=5, active_days=60, today=date(2026, 10, 26))
        self.assertEqual(len(out), 5)
        self.assertTrue(all(r["player_key"] == "a" for r in out))
        self.assertEqual(max(r["match_date"] for r in out), "2026-10-20")

    def test_plan_writes_delta_only_new_and_recent(self):
        out = [{"event_id": "2026-10-01:a", "match_date": "2026-10-01"},   # unveraendert, alt -> skip
               {"event_id": "2026-11-30:a", "match_date": "2026-11-30"},   # juengst -> refresh
               {"event_id": "2026-10-05:b", "match_date": "2026-10-05"}]   # neu -> schreiben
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

    def test_sync_refresh_omits_unobserved_shots_not_measured_zero(self):
        from unittest.mock import Mock, patch
        a = g.to_log_row(fpl(player_name="One Player", source="apif",
                              match_id="apif:5", shots=None, shots_on=None))
        b = g.to_log_row(fpl(player_name="Two Player", source="apif",
                              match_id="apif:5", shots=0, shots_on=0))
        c = g.to_log_row(fpl(player_name="Three Player", source="apif",
                              match_id="apif:5", shots=3))
        store = {a["event_id"]: {"shots": 0}, b["event_id"]: {"shots": 4}}
        def merge(*args, **kwargs):
            rows = kwargs["json"]
            self.assertTrue(all(set(r) == set(rows[0]) for r in rows))
            self.assertIn("resolution=merge-duplicates", kwargs["headers"]["Prefer"])
            for row in rows:
                store.setdefault(row["event_id"], {}).update(row)
            return Mock(ok=True)
        with patch.object(g.requests, "post", side_effect=merge) as post:
            self.assertEqual(g.sync_update([a, b, c]), (3, 0))
            self.assertEqual(post.call_count, 2)
            self.assertEqual(sum(len(call.kwargs["json"]) for call in post.call_args_list), 3)
            self.assertTrue(all("shots" not in r for call in post.call_args_list
                                for r in call.kwargs["json"] if r["event_id"] == a["event_id"]))
        self.assertEqual(store[a["event_id"]]["shots"], 0)
        self.assertEqual(store[b["event_id"]]["shots"], 0)
        self.assertEqual(store[c["event_id"]]["shots"], 3)
        self.assertIsNone(a["shots"])  # no mutation of source row or other NULL semantics
        self.assertIsNone(store[a["event_id"]]["sot"])

    def test_failed_write_stops_without_retry(self):
        from unittest.mock import Mock, patch
        a = g.to_log_row(fpl(player_name="Unknown", shots=None))
        b = g.to_log_row(fpl(player_name="Observed", shots=0))
        with patch.object(g.requests, "post", return_value=Mock(ok=False, status_code=402, json=lambda: {})) as post:
            self.assertEqual(g.sync_update([a,b]), (0,75))
            self.assertEqual(post.call_count,1)
