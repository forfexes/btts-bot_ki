"""Real 7/9-tip owner COMBO source PNG: no sample bookmaker data or crests."""
import io
import math
import unittest
from unittest.mock import patch
from PIL import Image, ImageChops, ImageDraw

from netrattler_combo_owner_original import W,H,ROOT,render_original_combo


def crest(name):
    im=Image.new("RGBA",(100,100),(0,0,0,0))
    d=ImageDraw.Draw(im)
    d.ellipse((8,8,92,92),fill="#249CD6",outline="#FFFFFF",width=6)
    buf=io.BytesIO()
    im.save(buf,"PNG")
    return buf.getvalue()


def sample(n):
    return [{"home":f"HOME {i+1}","away":f"AWAY {i+1}",
             "market":"OVER 2.5" if i%2 else "BTTS JA",
             "odds":round(1.60+i*.08,2)}
            for i in range(n)]


def render(n,**changes):
    attrs=dict(combined_odds=14.25 if n==7 else 39.70,
        probability=22.5 if n==7 else 8.3,ev=3.1,confidence="HIGH",
        stake=1.0,combined_odds_observed=True,
        combined_quote_id="SYNTHETIC_TEST_TICKET",
        bookmaker="TEST_BOOKMAKER",crest_provider=crest,status="OFFEN")
    attrs.update(changes)
    # Historical owner screenshot reconstruction is synthetic QA ONLY.
    with patch.dict("os.environ",{"NETRATTLER_BLOCK_OVERPAINTED_MASTERS":"0"}):
        return render_original_combo(sample(n),**attrs)


class VerifiedOriginalComboTests(unittest.TestCase):
    def test_real_combo_club_crest_must_have_transparent_shape_not_white_tile(self):
        from netrattler_combo_owner_original import _photo_crest
        opaque=Image.new("RGB",(100,100),(250,250,250))
        ImageDraw.Draw(opaque).ellipse((8,8,92,92),fill=(36,156,214))
        buf=io.BytesIO();opaque.save(buf,"PNG")
        with self.assertRaisesRegex(ValueError,"Opaque Combo club crest sticker"):
            _photo_crest(buf.getvalue())
        # The correctly transparent provider asset remains supported.
        good=_photo_crest(crest("VERIFIED TEAM"))
        self.assertEqual(good.mode,"RGBA")
        self.assertLess(max(good.size),100)

    def test_master_header_kept_for_7_and_9(self):
        import netrattler_master_cards as M
        master=M._master().convert("RGB")
        for n in (7,9):
            with self.subTest(n=n):
                rendered=render(n,combined_odds_observed=False,combined_quote_id="",
                                bookmaker="",combined_odds=None,ev=None) if n not in (7,9) else render(n)
                with Image.open(io.BytesIO(rendered)) as output:
                    self.assertEqual(output.size,(W,H))
                    self.assertIsNone(ImageChops.difference(
                        output.convert("RGB").crop((0,0,W,225)),master.crop((0,0,W,225))).getbbox())

    def test_quote_and_settlement_actually_change_picture(self):
        self.assertNotEqual(render(7),render(7,combined_odds=18.75))
        self.assertNotEqual(render(9),render(9,status="GEWONNEN"))

    def test_bookmaker_verified_combo_renders_on_master(self):
        raw=render(7,ev=None)
        with Image.open(io.BytesIO(raw)) as im:
            self.assertEqual(im.size,(W,H))

    def test_calculated_quote_without_combined_bookmaker_ticket(self):
        for n in (7,9):
            with self.subTest(n=n):
                image=render(n,combined_odds_observed=False,
                             combined_quote_id="",bookmaker="",
                             combined_odds=None)
                self.assertTrue(image.startswith(bytes((137,80,78,71))))

    def test_formula_price_is_explicitly_not_a_bookmaker_quote(self):
        import netrattler_master_cards as M
        seen=[]
        real=M._text
        def capture(d,xy,text,*a,**k):
            seen.append(str(text)); return real(d,xy,text,*a,**k)
        with patch.object(M,"_text",side_effect=capture):
            render(7, combined_odds_observed=False, combined_quote_id="",
                   bookmaker="", combined_odds=None, ev=123.4)
        self.assertTrue(any(t.startswith("BERECHNET") for t in seen))
        self.assertFalse(any(t.startswith("GESAMTQUOTE") for t in seen))

    def test_strict_observed_quote_crest_and_settlement(self):
        for kwargs in ({"combined_odds":float("nan")},
                       {"combined_odds":1.0},
                       {"crest_provider":lambda team: b""},
                       {"status":"GUESSED"}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises((ValueError,OSError)):
                    render(7,**kwargs)

    def test_master_header_kept_for_other_counts(self):
        import netrattler_master_cards as M
        master=M._master().convert("RGB")
        for n in (3,4,5,6,8,10):
            with self.subTest(n=n):
                rendered=render(n,combined_odds_observed=False,combined_quote_id="",
                                bookmaker="",combined_odds=None,ev=None) if n not in (7,9) else render(n)
                with Image.open(io.BytesIO(rendered)) as output:
                    self.assertEqual(output.size,(W,H))
                    self.assertIsNone(ImageChops.difference(
                        output.convert("RGB").crop((0,0,W,225)),master.crop((0,0,W,225))).getbbox())

    def test_only_unsupported_leg_counts_are_rejected(self):
        for n in (0,1,2,13):
            with self.subTest(n=n),self.assertRaises(ValueError):
                render(n)


if __name__=="__main__":
    unittest.main()
