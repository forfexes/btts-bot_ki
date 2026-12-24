"""Corner V4 offline-only synthetic fixture regression (no live sends)."""
from datetime import datetime,timedelta,timezone
from io import BytesIO
from unittest.mock import patch
from pathlib import Path
import unittest
from PIL import Image,ImageDraw,ImageChops
import netrattler_corner_premium_v4 as V
import netrattler_corner_owner_card as owner
import netrattler_candidate_production as prod
from netrattler_stadium_portrait import load_master
from netrattler_telegram_safe_zone import append_safe_margin,assert_safe_margin

NOW=datetime(2026,12,23,10,0,tzinfo=timezone.utc)
def art(color, letter):
    im=Image.new("RGBA",(200,220));d=ImageDraw.Draw(im)
    d.polygon([(21,10),(179,10),(191,65),(165,170),(100,213),(35,170),(9,65)],fill=color,outline="#f5f2df",width=6)
    d.polygon([(37,25),(163,25),(173,66),(150,158),(100,191),(50,158),(27,66)],outline="#15394e",width=4)
    from netrattler_master_cards import _font
    d.text((100,98),letter,fill="#ffffff",font=_font(65),anchor="mm")
    return im

def row():
    result=dict(fixture_id="synthetic-offline",home_id="test-h",away_id="test-a",home="Beispiel FC",away="Test United",
        ticket_id="offline-test-not-send",home_crest=art("#bf334e","A"),away_crest=art("#2875c5","B"),
        league="SANDBOX · KEIN TIPP",market="ECKEN",selection="Über 9.5 Ecken",bookmaker="Pinnacle",bookmaker_odds=1.83,
        probability=0.642,stake=1.00,kickoff=NOW+timedelta(hours=2),quote_id="test-only-quote",
        quote_observed_at=NOW-timedelta(minutes=2),quote_observed=True,price_estimated=False,
        corner_layout=V.LAYOUT_V4,h2h_matches=5,h2h_avg_corners=10.2)
    for side in ("home","away"):
        for stem in ("corners","venue_corners"):
            for n in (10,15):
                result[f"{side}_{stem}_l{n}"]=6.8 if side=="home" else 4.2
    return result

def render(record=None,settlement=None):
    # The requested new layout is NOT released: simulate only the release
    # lookup for this synthetic fixture, never transport or persistence.
    with patch.object(prod,"require_release",return_value="offline-only"):
        return prod.render("corner",row() if record is None else record,now=NOW,settlement=settlement)
class TestCornerPremium(unittest.TestCase):
    def test_actual_versioned_dispatch_matches_same_pinned_btts_background(self):
        png=render()
        pic=Image.open(BytesIO(png)).convert("RGB")
        self.assertEqual(pic.size,(1122,1402))
        self.assertIsNone(ImageChops.difference(pic.crop((0,0,1122,248)),load_master().crop((0,0,1122,248))).getbbox())
        safe=append_safe_margin(png);assert_safe_margin(png,safe)
    def test_btts_corner_background_pixel_parity(self):
        import netrattler_one_x_two_card as B
        import netrattler_stadium_portrait as S
        frames = {}
        gold, line = V.master._gold, B._line
        def capture_corner(im, *a, **k):
            if "corner" not in frames:
                frames["corner"] = im.copy().convert("RGB")
            return gold(im, *a, **k)
        def capture_btts(im, *a, **k):
            if "btts" not in frames:
                frames["btts"] = im.copy().convert("RGB")
            return line(im, *a, **k)
        r = row()
        with patch.object(V.master, "_gold", side_effect=capture_corner), patch.object(B, "_line", side_effect=capture_btts):
            corner = Image.open(BytesIO(render())).convert("RGB")
            btts = Image.open(BytesIO(S.render_regular("btts", "YES", dict(league=r["league"]), r["home"], r["away"], r["home_crest"], r["away_crest"], r["bookmaker_odds"]))).convert("RGB")
        self.assertEqual(corner.size, (1122, 1402))
        self.assertEqual(btts.size, (1122, 1122))
        self.assertEqual(frames["corner"].size, frames["btts"].size)
        self.assertIsNone(ImageChops.difference(frames["corner"], frames["btts"]).getbbox())
    def test_complete_and_partial_history_never_invent_values(self):
        r=row();self.assertEqual(V._measured_values(r)[1],5)
        r.pop("away_corners_l15");r.pop("home_venue_corners_l15");r.pop("h2h_matches")
        rows,count=V._measured_values(r)
        self.assertEqual(count,2)
        self.assertIn("—",rows[0][3]);self.assertIn("—",rows[1][2])
        self.assertEqual(rows[2][2:],("—","—"));self.assertTrue(render(r))
    def test_actual_label_draw_calls_quote_once_and_no_fake_confidence(self):
        drawn=[]
        original=V._text
        def track(im,xy,value,width,size,color=V.WHITE,min_size=15):
            drawn.append(str(value));return original(im,xy,value,width,size,color,min_size)
        with patch.object(V,"_text",side_effect=track):
            render()
        self.assertEqual(drawn.count("QUOTE"),1);self.assertEqual(drawn.count("1,83"),1)
        self.assertNotIn("GESAMTQUOTE",drawn);self.assertTrue(any(x.startswith("DATENBASIS") for x in drawn))
        self.assertIn("AUSWERTUNG",drawn);self.assertIn("OFFEN",drawn)
    def test_exact_verified_grade_changes_only_result_band(self):
        r=row();settlement={"verified":True,"legs":[{"fixture_id":r["fixture_id"],"quote_id":r["quote_id"],"source":"offline","status":"won","corners_total":11}]}
        first=Image.open(BytesIO(render(r))).convert("RGB")
        second=Image.open(BytesIO(render(r,settlement))).convert("RGB")
        self.assertIsNone(ImageChops.difference(first.crop((0,0,1122,1223)),second.crop((0,0,1122,1223))).getbbox())
        self.assertIsNotNone(ImageChops.difference(first.crop((80,1223,1042,1295)),second.crop((80,1223,1042,1295))).getbbox())
        settlement["legs"][0]["quote_id"]="wrong"
        with self.assertRaises(ValueError):render(r,settlement)
    def test_invalid_stale_and_synthetic_candidate_rejected(self):
        for changes in ({"quote_observed_at":NOW-timedelta(hours=13)},{"synthetic":True},{"bookmaker_odds":0},{"home_id":"test-a"}):
            r=row();r.update(changes)
            with self.assertRaises(ValueError):render(r)
    def test_older_layout_dispatch_unchanged(self):
        self.assertEqual(owner.LAYOUT,"owner-original-single-quote-v3")
        r=row();r["corner_layout"]=owner.LAYOUT_V1
        with patch.object(owner,"_render_owner_corner_v1",return_value=b"legacy-v1") as old:
            self.assertEqual(owner.render_owner_corner(r,NOW),b"legacy-v1");old.assert_called_once()
if __name__=="__main__":
    unittest.main()

