"""Daily image QA scans every name over time without repeating one fixed sample."""
import unittest
from asset_coverage_audit import select_batch, fallback_club, full_chain_budget


class CoverageRotation(unittest.TestCase):
    def test_fixed_priority_and_daily_progress(self):
        items = list(range(55))
        first, meta = select_batch(items, 10, rotate=True, anchor=2, ordinal=0)
        second, meta2 = select_batch(items, 10, rotate=True, anchor=2, ordinal=1)
        self.assertEqual(first[:2], [0, 1])
        self.assertEqual(second[:2], [0, 1])
        self.assertEqual(first[2:], list(range(2, 10)))
        self.assertEqual(second[2:], list(range(10, 18)))
        self.assertEqual(meta["mode"], "daily_rotation")
        self.assertEqual(meta["slices"], meta2["slices"])

    def test_all_names_eventually_scanned(self):
        items = list(range(55))
        covered = set()
        for day in range(12):
            selected, meta = select_batch(items, 10, rotate=True, anchor=2, ordinal=day)
            self.assertEqual(len(selected), len(set(selected)))
            covered.update(selected)
        self.assertEqual(covered, set(items))

    def test_small_rotating_batch_respects_cap_and_covers_roster(self):
        items = list(range(9))
        covered = set()
        for day in range(9):
            selected, _ = select_batch(items, 2, rotate=True, anchor=20, ordinal=day)
            self.assertLessEqual(len(selected), 2)
            covered.update(selected)
        self.assertEqual(covered, set(items))

    def test_full_chain_budget_all_is_bounded_by_batch(self):
        self.assertEqual(full_chain_budget("all", 100), 100)
        self.assertEqual(full_chain_budget("ALL", 0), 0)
        self.assertEqual(full_chain_budget("16", 8), 8)
        self.assertEqual(full_chain_budget("100", 100), 30)
        self.assertEqual(full_chain_budget("-1", 100), 0)

    def test_priority_mode_backwards_compatible(self):
        selected, meta = select_batch(list(range(12)), 5)
        self.assertEqual(selected, [0, 1, 2, 3, 4])
        self.assertEqual(meta["mode"], "priority")

    def test_empty_and_small_rosters(self):
        self.assertEqual(select_batch([], 10, rotate=True)[0], [])
        self.assertEqual(select_batch([1, 2, 3], 10, rotate=True)[0], [1, 2, 3])


    def test_tip_club_resolves_historical_transfer_for_probe(self):
        self.assertEqual(fallback_club({"teams": {"Old Club", "New Club"},
                                       "tip_teams": {"New Club"}}), "New Club")

    def test_conflicting_tip_clubs_are_not_guessed(self):
        self.assertIsNone(fallback_club({"teams": {"A", "B"}, "tip_teams": {"A", "B"}}))

    def test_no_tip_club_requires_unique_historical_club(self):
        self.assertEqual(fallback_club({"teams": {"Only Club"}}), "Only Club")
        self.assertIsNone(fallback_club({"teams": {"A", "B"}}))
        self.assertIsNone(fallback_club({"teams": set()}))


class AssetInventoryDiagnostics(unittest.TestCase):
    def _audit(self, tables, *, photos=None, badges=None):
        import contextlib
        import io
        import json
        import sys
        import types
        from unittest.mock import MagicMock, patch
        import asset_coverage_audit as audit
        calls = []
        def endpoint(url, key, table, columns):
            calls.append((table, columns))
            return iter(tables.get(table, []))
        card = types.SimpleNamespace(STATS={}, _player_photo=lambda n, c: (photos or {}).get(n),
                                     _badge_bytes=lambda n: (badges or {}).get(n))
        portraits = types.SimpleNamespace(photo_url=lambda n: None)
        identity = types.SimpleNamespace(named_crest_url_matches_club=lambda n,u: None)
        out = MagicMock()
        resp = MagicMock(ok=False)
        with patch.dict(sys.modules, {"netrattler_stats_match_cards": card,
                                      "netrattler_player_photos": portraits,
                                      "netrattler_crest_identity": identity}), \
             patch.object(audit, "endpoint", endpoint), patch.object(audit, "OUT", out), \
             patch.object(audit.SESSION, "get", return_value=resp), \
             patch.object(sys, "argv", ["audit", "--bot", "netrattler"]), \
             patch.dict("os.environ", {"ASSET_FULL_CHAIN_SAMPLE": "all"}), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(audit.main(), 0)
        return json.loads(out.write_text.call_args.args[0]), calls

    def test_role_counts_and_legacy_candidate_admission(self):
        tables = {
            "player_game_log": [{"player_name": None, "team": None},
                                {"player_name":"Jo", "team":"unknown"},
                                {"player_name":"!!!", "team":"!!!"},
                                {"player_name":"N/A", "team":"home"}],
            "fplci_player_match": [{"player_name":"Real Player's", "team":"Club A"}],
            "apif_player_match": [{"player_name":"Shots Over", "team":"Club A"}],
            "tips": [{"player_name":None, "player_team":None},
                     {"player_name":"None", "player_team":"null"}],
            "netrattler_builder_picks": [{"legs":[{"match":"Club A vs Club B"},
                                                {"player":"Test Name","team":"Club A"}]}],
        }
        report, calls = self._audit(tables)
        self.assertEqual(report["quality_flags"], {"invalid_player":6, "invalid_team":6,
            "trimmed_player_possessive_suffix":1,"malformed_market_in_player_field":1})
        self.assertEqual(report["unique_players"], 3)  # existing 'None' admission unchanged
        self.assertEqual(report["unique_team_variants"], 3)  # existing 'null' admission unchanged
        self.assertEqual(report["field_quality_occurrences"], {
            "player_game_log.player_name":{"missing":1,"short_nonempty":1,
                                          "nonempty_no_normalized_text":1,"explicit_placeholder":1},
            "player_game_log.team":{"missing":1,"explicit_placeholder":2,"nonempty_no_normalized_text":1},
            "fplci_player_match.player_name":{"trimmed_possessive_suffix":1},
            "apif_player_match.player_name":{"market_text_pattern":1},
            "tips.player_name":{"missing":1,"explicit_placeholder":1},
            "tips.player_team":{"missing":1,"explicit_placeholder":1},
            "netrattler_builder_picks.legs.player":{"missing":1},
            "netrattler_builder_picks.legs.team":{"missing":1},
        })
        self.assertIn(("tips","player_name,player_team"), calls)
        self.assertIn(("netrattler_builder_picks","legs"), calls)
        self.assertEqual(len(calls), 6)
        self.assertNotIn("Real Player", str(report["field_quality_occurrences"]))

    @staticmethod
    def _png(alpha):
        import io
        from PIL import Image
        im = Image.new("RGBA", (80,80), (255,0,0,alpha))
        if alpha == 127:
            im.putpixel((0,0), (0,0,0,0))
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        return buf.getvalue()

    def test_http_image_alpha_requires_visible_pixels(self):
        from unittest.mock import MagicMock, patch
        import asset_coverage_audit as audit
        for value, normal, transparent in [(0,False,False),(127,True,True),(255,True,False)]:
            with self.subTest(alpha=value):
                response=MagicMock(status_code=200)
                response.__enter__.return_value=response
                response.iter_content.return_value=[self._png(value)]
                with patch.object(audit.SESSION, "get", return_value=response):
                    url="https://media.api-sports.io/test.png"
                    self.assertEqual(audit.image_ok(url),normal)
                    self.assertEqual(audit.image_ok(url,transparent=True),transparent)

    def test_actual_main_crest_and_renderer_fallback_visibility(self):
        rows=[{"player_name":n,"team":n+" Club"} for n in ("Invisible","Partial","Opaque")]
        photos={n:self._png(a) for n,a in zip(("Invisible","Partial","Opaque"),(0,127,255))}
        badges={n+" Club":p for n,p in photos.items()}
        report,_ = self._audit({"player_game_log":rows},photos=photos,badges=badges)
        self.assertEqual(report["photo_checked"],3)
        self.assertEqual(report["production_photo_fallback_checked"],3)
        self.assertEqual(report["production_photo_renderable_candidates"],2)
        self.assertEqual(report["production_photo_fallback_missing"],1)
        self.assertEqual(report["crest_checked"],3)
        self.assertEqual(report["verified_crests"],1)
        self.assertEqual(report["missing_or_unverified_crests"],2)
        self.assertEqual(report["visible_alpha_coverage"], {
            "crest_fallback":{"zero":1,"gt_10pct":2},
            "renderer_sample":{"zero":1,"gt_10pct":2},
        })

    def test_image_modes_and_bounded_alpha_coverage_without_new_threshold(self):
        import collections
        import io
        from PIL import Image, features
        from unittest.mock import MagicMock, patch
        import asset_coverage_audit as audit

        palette=Image.new("P",(80,80),0)
        palette.putpalette([0,0,0,255,0,0] + [0,0,0]*254)
        palette.info["transparency"]=0
        single=palette.copy()
        single.putpixel((0,0),1)
        gray_transparent=Image.new("LA",(80,80),(127,0))
        gray_partial=Image.new("LA",(80,80),(127,128))
        rgb=Image.new("RGB",(80,80),(255,0,0))
        sparse=Image.new("RGBA",(80,80),(255,0,0,0))
        for x in range(8):
            for y in range(8):
                sparse.putpixel((x,y),(255,0,0,255))
        tenpct=Image.new("RGBA",(80,80),(255,0,0,0))
        for x in range(8):
            for y in range(80):
                tenpct.putpixel((x,y),(255,0,0,255))
        fixtures=[("palette_zero",palette,"PNG",False,False,"zero"),
                  ("palette_single",single,"PNG",True,True,"le_1pct"),
                  ("LA_zero",gray_transparent,"PNG",False,False,"zero"),
                  ("LA_partial",gray_partial,"PNG",True,True,"gt_10pct"),
                  ("RGB_opaque",rgb,"PNG",True,False,"gt_10pct"),
                  ("RGBA_onepct",sparse,"PNG",True,True,"le_1pct"),
                  ("RGBA_tenpct",tenpct,"PNG",True,True,"le_10pct")]
        if features.check("webp"):
            fixtures.extend([("WebP_zero",Image.new("RGBA",(80,80),(255,0,0,0)),"WEBP",False,False,"zero"),
                             ("WebP_partial",Image.new("RGBA",(80,80),(255,0,0,127)),"WEBP",True,True,"gt_10pct")])
        counts=collections.Counter()
        expected=collections.Counter()
        for name,im,fmt,normal,transparent,bucket in fixtures:
            with self.subTest(mode=name):
                buf=io.BytesIO()
                im.save(buf,format=fmt, **({"lossless":True} if fmt=="WEBP" else {}))
                response=MagicMock(status_code=200)
                response.__enter__.return_value=response
                response.iter_content.return_value=[buf.getvalue()]
                with patch.object(audit.SESSION,"get",return_value=response):
                    url="https://media.api-sports.io/test.png"
                    self.assertEqual(audit.image_ok(url,coverage=counts),normal)
                    self.assertEqual(audit.image_ok(url,transparent=True,coverage=counts),transparent)
                expected[bucket] += 2
        self.assertEqual(counts,expected)
        self.assertEqual(set(counts),{"zero","le_1pct","le_10pct","gt_10pct"})

if __name__ == "__main__":
    unittest.main()
