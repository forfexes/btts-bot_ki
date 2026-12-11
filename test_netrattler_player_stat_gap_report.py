import csv, os, tempfile, unittest
import netrattler_player_stat_gap_report as g


def row(mid, day, pid="1", minutes=90, **kw):
    base = {"match_id": mid, "player_id": pid, "player_name": "A B", "team": "T", "league": "Bundesliga",
            "match_date": day, "minutes": minutes, "source": "espn", "tackles": None, "tackles_won": None,
            "fouls_committed": 1, "fouls_drawn": 0, "shots": 2, "shots_on": 1}
    base.update(kw)
    return base


class GapReport(unittest.TestCase):
    def test_only_real_appearances_and_l15_does_not_pull_older_games(self):
        rows = [row(f"m{i}", f"2026-10-{i:02d}") for i in range(1, 21)] + [row("bank", "2026-11-01", minutes=0)]
        clear, _ = g.split_rows(rows)
        l15 = g.l15_rows(clear)
        self.assertEqual(len(l15), 15)
        self.assertEqual(l15[0][1]["match_id"], "m20")
        self.assertNotIn("m1", {r["match_id"] for _, r in l15})
        self.assertNotIn("bank", {r["match_id"] for _, r in l15})

    def test_zero_counts_only_when_source_has_zero_and_missing_stays_empty(self):
        out = list(g.long_rows(g.l15_rows([row("m1", "2026-10-01")])))
        by = {r["statistik"]: r for r in out}
        self.assertEqual(by["fouls_drawn"]["status"], "belegt")
        self.assertEqual(by["fouls_drawn"]["wert"], 0)
        self.assertEqual(by["tackles"]["status"], "offen")
        self.assertEqual(by["tackles"]["wert"], "")

    def test_unclear_assignments_are_separated(self):
        rows = [row("a", "2026-10-01"), row("b", "2026-10-01"), row("c", "2026-10-02", pid=None)]
        clear, unclear = g.split_rows(rows)
        self.assertEqual(clear, [])
        self.assertEqual({w for _, w in unclear}, {"mehrere_spiele_am_selben_tag", "ohne_spieler_id"})

    def test_writes_csv_per_league_and_summary(self):
        with tempfile.TemporaryDirectory() as d:
            g.main(rows=[row("m1", "2026-10-01"), row("m2", "2026-10-02", league="La Liga", pid="2")], outdir=d)
            self.assertTrue(os.path.exists(os.path.join(d, "liga_bundesliga.csv")))
            self.assertTrue(os.path.exists(os.path.join(d, "liga_la_liga.csv")))
            rows = list(csv.DictReader(open(os.path.join(d, "uebersicht.csv"), encoding="utf-8")))
            self.assertTrue(any(r["statistik"] == "tackles" and r["offen"] == "1" for r in rows))

    def test_season_label(self):
        self.assertEqual(g.season_of("2026-12-01"), "2026/27")
        self.assertEqual(g.season_of("2026-03-01"), "2025/26")


if __name__ == "__main__":
    unittest.main()
