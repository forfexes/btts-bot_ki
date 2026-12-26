import os, unittest
import netrattler_builder_guard as g

def row(**k):
    r = {"player": "Test Spieler", "market": "Player Shots Over 0.5", "category": "shots", "line": 0.5, "odds": 1.5,
         "match": "A vs B", "source": "kambi_ub", "probability": 0.8}
    r.update(k); return r

class T(unittest.TestCase):
    def setUp(self):
        os.environ.pop('NETRATTLER_BUILDER_ALLOW_UNMODELLED', None)
    def test_unmodelled_player_leg_rejected(self):
        self.assertIsNone(g.normalize_prop_safe(row()))
    def test_modelled_leg_accepted(self):
        leg = g.normalize_prop_safe(row(model_prob=0.80, probability=0.80, probability_source="player_history", games=8))
        self.assertIsNotNone(leg); self.assertGreater(leg.edge, 0)
    def test_garbage_player_label(self):
        self.assertTrue(g._is_generic_player_label("Same amount of goals"))
        self.assertTrue(g._is_generic_player_label("Chase Adams Player's"))
        self.assertFalse(g._is_generic_player_label("Mamadou Sangare"))
def test_structural_receipt_funnel_distinguishes_guard_and_dedup():
    from unittest.mock import patch
    import netrattler_builder_engine as e
    config = {
        "NETRATTLER_BUILDER_ALLOW_UNMODELLED": "0",
        "NETRATTLER_BUILDER_STRICT_EDGE": "false",
        "NETRATTLER_BUILDER_MIN_GAMES": "3",
        "NETRATTLER_PROP_BUILDER_MIN_EDGE": "0.02",
        "NETRATTLER_PROP_PROB_SHRINK": "0.4",
        "NETRATTLER_PROP_BUILDER_MAX_ABS_EDGE": "0.30",
        "NETRATTLER_PROP_BUILDER_MAX_MODEL_MARKET_RATIO": "4.0",
    }
    r = dict(player="Test Player", team="Alpha", match="Alpha vs Beta",
             market="Shots 2+", category="shots", line=1.5, odds=2,
             source="kambi_ub", fixture_provider="apifootball",
             fixture_id="native_fixture", home_id="h", away_id="a",
             player_id="p", player_team_id="h", quote_id="q",
             quote_observed_at="2099-12-25T12:00:00Z", quote_observed=True,
             odds_observed=True, price_estimated=False,
             kickoff="2099-12-25T19:00:00Z", games=15, model_prob=0.7)
    rows = [r, dict(r), dict(r, quote_id="q2", odds=1.9),
            dict(r, quote_id="q3", model_prob=0),
            dict(r, quote_id="q4", model_prob=0.5),
            dict(r, quote_id="q5", games=0), dict(r, quote_id=""),
            dict(r, player="Over 2.5", quote_id="q6")]
    def forbidden_send(*args):
        raise AssertionError("unexpected send")
    def execute(logger):
        seen = []
        def reject_card(leg):
            seen.append(leg)
            return False
        assert e.run_builder_engine(rows, forbidden_send, match_date="2099-12-25",
                                    logger=logger, leg_filter=reject_card) == (0, [])
        return seen
    with patch.dict(os.environ, config):
        logs = []
        actual = execute(logs.append)
        assert actual == execute(None)
        assert len(actual) == 1 and actual[0].quote_id == "q"
        assert [x for x in logs if "structural receipt funnel" in x] == [
            "MASTER BUILDER structural receipt funnel: input_rows=7, "
            "min_edge_raw_pp_shots_0_to_lt2=1, min_edge_shrunk_pp_shots_0_to_lt2=1, "
            "normalize_g_min_edge=1, normalize_g_no_history=1, normalize_g_sanitize=1, "
            "normalize_g_unmodelled=1, normalized_identity_absent=1, "
            "normalized_identity_present=2"]
        assert all("native_fixture" not in x and "Test Player" not in x
                   for x in logs if "structural receipt funnel" in x)


def test_structural_receipt_projection_loss_and_diagnostic_failure_are_observational():
    from dataclasses import replace
    from unittest.mock import patch
    import netrattler_builder_engine as e
    cfg = {"NETRATTLER_BUILDER_ALLOW_UNMODELLED": "0",
           "NETRATTLER_BUILDER_STRICT_EDGE": "false",
           "NETRATTLER_BUILDER_MIN_GAMES": "3",
           "NETRATTLER_PROP_BUILDER_MIN_EDGE": "0.02",
           "NETRATTLER_PROP_PROB_SHRINK": "0.4"}
    r = dict(player="Test Player", team="Alpha", match="Alpha vs Beta",
             market="Shots 2+", category="shots", line=1.5, odds=2,
             source="kambi_ub", fixture_provider="apifootball",
             fixture_id="native_fixture", home_id="h", away_id="a",
             player_id="p", player_team_id="h", quote_id="q",
             quote_observed_at="2099-12-25T12:00:00Z", quote_observed=True,
             odds_observed=True, price_estimated=False,
             kickoff="2099-12-25T19:00:00Z", games=15, model_prob=0.7)
    original = e.normalize_prop

    def strip_receipt(row):
        leg = original(row)
        return replace(leg, quote_id="") if leg is not None else None

    def forbidden_send(*args):
        raise AssertionError("unexpected send")

    def execute(logger):
        seen = []
        def reject_card(leg):
            seen.append(leg)
            return False
        assert e.run_builder_engine([r], forbidden_send, match_date="2099-12-25",
                                    logger=logger, leg_filter=reject_card) == (0, [])
        return seen

    with patch.dict(os.environ, cfg), patch.object(e, "normalize_prop", strip_receipt):
        logs = []
        actual = execute(logs.append)
        assert actual == execute(None)
        assert len(actual) == 1 and actual[0].quote_id == ""
        assert [x for x in logs if "structural receipt funnel" in x] == [
            "MASTER BUILDER structural receipt funnel: input_rows=1, normalized_receipt_fields_missing=1"]
        logs.clear()
        with patch.object(e, "builder_pool_quote_counts", side_effect=RuntimeError("private payload")):
            assert execute(logs.append) == actual
        assert [x for x in logs if "structural receipt funnel" in x] == [
            "MASTER BUILDER structural receipt funnel: unavailable=1"]
        assert not any("private payload" in x for x in logs)


if __name__ == "__main__":
    unittest.main()
