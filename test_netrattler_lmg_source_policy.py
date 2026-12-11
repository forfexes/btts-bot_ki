"""Offline-only source-selection QA. No network, database or Telegram."""
import unittest
from netrattler_lmg_source_policy import (
    DECISIONS, decision, may_provide_live_tip_data, may_provide_shadow_discovery,
    shared_upstream_risk, UPSTREAM_EVIDENCE, reference_links, REFERENCE_URLS,
)


class GoalHunterSourcePolicyTests(unittest.TestCase):
    def test_all_nine_supplied_service_categories_classified(self):
        named={"sofascore","flashscore","fotmob","onefootball","espn",
               "sporteden","iscore_sports","scoreholio","keepthescore"}
        self.assertTrue(named <= set(DECISIONS))

    def test_unlicensed_consumer_sources_cannot_enter_live_tips(self):
        for source in ("sofascore","flashscore","onefootball","sporteden"):
            with self.subTest(source=source):
                self.assertFalse(may_provide_live_tip_data(source))
                self.assertFalse(may_provide_shadow_discovery(source))

    def test_operator_scoreboards_cannot_enter_live_discovery(self):
        for source in ("iscore_sports","scoreholio","keepthescore"):
            with self.subTest(source=source):
                self.assertFalse(may_provide_live_tip_data(source))
                self.assertFalse(may_provide_shadow_discovery(source))

    def test_existing_adapters_and_sportscore_shadow_only(self):
        for source in ("espn","fotmob"):
            self.assertTrue(may_provide_live_tip_data(source))
        self.assertTrue(may_provide_shadow_discovery("sportscore"))
        self.assertFalse(may_provide_live_tip_data("sportscore"))

    def test_opta_apps_are_not_mistaken_for_independent_proof(self):
        risk=shared_upstream_risk("FotMob","FLASHScore","OneFootball")
        self.assertEqual(set(risk["possible_common_suppliers"]["opta"]),
                         {"fotmob","flashscore","onefootball"})
        self.assertEqual(risk["confirmed_independent_feeds"],0)
        for key in ("fotmob","flashscore","onefootball","sofascore"):
            self.assertTrue(UPSTREAM_EVIDENCE[key]["url"].startswith("https://"))

    def test_sometimes_opta_means_possible_overlap_not_all_sofascore_stats(self):
        result=shared_upstream_risk("sofascore","flashscore")
        self.assertEqual(result["possible_common_suppliers"]["opta"],
                         ["sofascore","flashscore"])
        self.assertIn("NOT all stats",UPSTREAM_EVIDENCE["sofascore"]["scope"])

    def test_unknown_upstream_is_not_claimed_independent(self):
        risk=shared_upstream_risk("espn","flashscore","sportscore")
        self.assertEqual(risk["possible_common_suppliers"],{})
        self.assertEqual(risk["confirmed_independent_feeds"],0)
        self.assertEqual(set(risk["unknown_lineage"]),{"espn","sportscore"})

    def test_new_reference_links_are_never_feed_or_shadow_sources(self):
        for source in ("Opta", "StatMuse FC", "RotoWire Soccer"):
            with self.subTest(source=source):
                self.assertEqual(decision(source).goal_hunter, "reference_only")
                self.assertTrue(reference_links(source))
                self.assertTrue(all(url.startswith("https://") for url in reference_links(source)))
                self.assertFalse(may_provide_live_tip_data(source))
                self.assertFalse(may_provide_shadow_discovery(source))
        self.assertEqual(
            set(REFERENCE_URLS),
            {key for key, value in DECISIONS.items() if value.goal_hunter == "reference_only"},
        )

    def test_unverified_football_products_are_not_sources(self):
        for source in ("bigdataball_soccer", "swish_analytics", "fantasy_team_advice"):
            with self.subTest(source=source):
                self.assertFalse(reference_links(source))
                self.assertFalse(may_provide_live_tip_data(source))
                self.assertFalse(may_provide_shadow_discovery(source))

    def test_unknown_source_fails_closed(self):
        with self.assertRaisesRegex(ValueError,"unreviewed_source"):
            decision("unverified_new_scores_api")
        with self.assertRaisesRegex(ValueError, "unreviewed_source"):
            reference_links("unverified_new_scores_api")


if __name__=="__main__":
    unittest.main()
