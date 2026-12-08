import unittest
import netrattler_scorer_fields as F


class T(unittest.TestCase):
    def test_tip_id_parse(self):
        self.assertEqual(F.player_from_tip_id("scorer_Mexx_Meerdink_Ajax_vs_AZ_Alkmaar_2026-10-31", "Ajax vs AZ Alkmaar"), "Mexx Meerdink")
        self.assertEqual(F.player_from_tip_id("scorer_X_Y_vs_Z_2026-10-31", "Other vs Match"), "")

    def test_priority_and_text(self):
        f = F.scorer_fields({"player": "A B", "team": "T", "match": "M vs N"})
        self.assertEqual((f["player_name"], f["player_team"], f["prop_market"]), ("A B", "T", "score"))
        g = F.scorer_fields({"match": "M vs N"}, message_text="👤 Spieler: <b>Paul Smyth</b>\n🏟️ Team: \n")
        self.assertEqual(g["player_name"], "Paul Smyth"); self.assertIsNone(g["player_team"])
        k = F.scorer_fields({"match": "M vs N"}, message_text="👤 Spieler: <b>P</b>\n🏟️ Team: \n📊 Tore/Spiel: <b>0.5</b>")
        self.assertIsNone(k["player_team"])
        h = F.scorer_fields({"match": "Ajax vs AZ"}, tip_id="scorer_Q_R_Ajax_vs_AZ_2026-01-01")
        self.assertEqual(h["player_name"], "Q R")


if __name__ == "__main__":
    unittest.main()
