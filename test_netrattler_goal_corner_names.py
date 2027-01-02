"""Offline regression for approved new Goal/Corner names-only source records."""
import copy
import io
import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import patch
from PIL import Image, ImageChops, ImageDraw

import netrattler_candidate_dispatch as dispatcher
import netrattler_candidate_production as production
from netrattler_bright_background import load_bright_master

NOW=datetime(2026,12,27,17,0,tzinfo=timezone.utc)

def fixture(family):
    row=dict(fixture_id="101",home_id="22",away_id="33",home="Alpha Club",away="Beta Club",
             match="Alpha Club vs Beta Club",quote_id="quote-101",bookmaker="Pinnacle",bookmaker_odds=2.1,
             odds=2.1,probability=55,quote_observed=True,price_estimated=False,quote_observed_at=NOW.isoformat(),
             kickoff=(NOW+timedelta(hours=1)).isoformat(),ticket_id="test-card")
    if family=="goal":
        row.update(player_id="44",player_name="Player Alpha",player="Player Alpha",
                   player_team="Alpha Club",team="Alpha Club",player_team_id="22",
                   market="scorer",selection="SPIELER TRIFFT")
    else:
        row.update(market="CORNER",selection="OVER 8.5",home_avg_corners=5,away_avg_corners=4,
                   home_avg_corners_against=4,away_avg_corners_against=5,expected_corners=9,
                   corner_history_home_games=15,corner_history_away_games=15)
    return row

def asset(color):
    im=Image.new("RGBA",(120,120));ImageDraw.Draw(im).ellipse((10,10,109,109),fill=color)
    out=io.BytesIO();im.save(out,format="PNG");return out.getvalue()

def peek(raw):
    return Image.open(io.BytesIO(raw)).convert("RGB")

class Cards:
    def __init__(self, *, full=False, provenance=None):
        self.full=full;self.provenance=provenance;self.loads=[];self.sent=[];self.edits=[]
    def _badge_bytes(self,name):
        self.loads.append(("crest",name))
        if self.full or name=="Beta Club":return asset((10,20,240,255) if name=="Beta Club" else (240,20,10,255))
        return None
    def _player_photo(self,name,team):
        self.loads.append(("photo",name,team))
        return asset((20,240,10,255)) if self.full else None
    def player_photo_source(self,*args):return self.provenance
    def _send_photo(self,token,chat,caption,payload,log):
        self.sent.append(payload);return 123
    def _edit_photo(self,token,chat,message_id,payload,log):
        self.edits.append(payload);return True

class GoalCornerNamesOnlyTests(unittest.TestCase):
    def setUp(self):
        for target in ("netrattler_candidate_dispatch.require_release",
                       "netrattler_candidate_production.require_release"):
            m=patch(target,return_value="pinned-owner-qa");m.start();self.addCleanup(m.stop)
        deny=patch("requests.sessions.Session.request",side_effect=AssertionError("network forbidden"));deny.start();self.addCleanup(deny.stop)
    def record(self,family,cards=None,row=None):
        return dispatcher.single_record(cards or Cards(),row or fixture(family),family,"2026-12-27",now=NOW)
    def test_names_only_success_does_not_log_deferred(self):
        for family in ("goal","corner"):
            log=[]
            row=dispatcher.single_record(Cards(),fixture(family),family,"2026-12-27",now=NOW,asset_failure_log=log.append)
            self.assertTrue(row["names_only_home_crest"])
            self.assertTrue(any("CANDIDATE_ASSET_NAMES_ONLY" in line for line in log))
            self.assertFalse(any("DEFERRED" in line for line in log))
        log=[]
        bad=fixture("corner");bad["fixture_id"]="wrong"
        with self.assertRaises(ValueError):
            dispatcher.single_record(Cards(),bad,"corner","2026-12-27",now=NOW,asset_failure_log=log.append)
        self.assertTrue(any("CANDIDATE_ASSET_IDENTITY_DEFERRED" in line for line in log))
    def test_exact_markers_and_receipts(self):
        for family in ("goal","corner"):
            with self.subTest(family=family):
                original=fixture(family)
                original["names_only_away_crest"]=True
                row=self.record(family,row=original)
                self.assertIsNone(row["home_crest"]);self.assertIs(row["names_only_home_crest"],True)
                self.assertNotIn("names_only_away_crest",row);self.assertIsInstance(row["away_crest"],Image.Image)
                for key in ("fixture_id","home_id","away_id","quote_id","bookmaker_odds"):
                    self.assertEqual(row[key],original[key])
                if family=="goal":
                    self.assertIsNone(row["player_photo"]);self.assertIs(row["names_only_player_photo"],True)
                    self.assertEqual(row["player_id"],original["player_id"])
                production.validate_release_and_data(family,row,now=NOW)
    def test_wrong_identity_and_price_fail(self):
        for family in ("goal","corner"):
            for key,value in (("fixture_id","unknown"),("home_id","33"),("home_id",False),("quote_observed",False),("price_estimated",True)):
                data=fixture(family);data[key]=value
                with self.subTest(family=family,key=key),self.assertRaises(ValueError):
                    production.validate_release_and_data(family,self.record(family,row=data),now=NOW)
        for key,value in (("player_id","bad"),("player_team_id","33"),("player_team_id","0"),("player_team","Beta Club")):
            data=fixture("goal");data[key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):
                production.validate_release_and_data("goal",self.record("goal",row=data),now=NOW)
    def test_loaded_photo_requires_provenance(self):
        row=self.record("goal",Cards(full=True))
        self.assertIs(row["names_only_player_photo"],True);self.assertIsNone(row["player_photo"])
        row=self.record("goal",Cards(full=True,provenance="verified-source"))
        self.assertNotIn("names_only_player_photo",row);self.assertIsInstance(row["player_photo"],Image.Image)
        production.validate_release_and_data("goal",row,now=NOW)
    def test_actual_send_and_exact_settlement_restore(self):
        for family in ("goal","corner"):
            with self.subTest(family=family):
                cards=Cards();row=self.record(family,cards)
                states=[]
                mid=production.send(cards,"dummy","123",family,row,reserve=lambda state:True,
                        confirm=lambda state: states.append(state) or True,now=NOW)
                self.assertEqual(mid,123);self.assertEqual(len(states),1);self.assertEqual(len(cards.sent),1)
                state=states[0]
                self.assertTrue(state["original"]["names_only_home_crest"])
                cards.loads.clear();restored=dispatcher.restore_record(cards,state)
                self.assertEqual(cards.loads,[("crest","Beta Club")])
                self.assertEqual(state["original"],production.snapshot(family,restored,NOW,"123")["original"])
                verdict={"verified":True,"legs":[dict(fixture_id="101",quote_id="quote-101",source="test",status="won")]}
                self.assertTrue(production.edit(cards,"dummy",state,restored,verdict))
                before,after=peek(cards.sent[0]),peek(cards.edits[0]);master=load_bright_master().convert("RGB")
                self.assertEqual(before.size,(1122,1402))
                self.assertIsNone(ImageChops.difference(master.crop((0,0,1122,245)),before.crop((0,0,1122,245))).getbbox())
                self.assertIsNotNone(ImageChops.difference(before,after).getbbox())
                corrupt=copy.deepcopy(state);corrupt["original"].pop("names_only_home_crest")
                self.assertRaises((ValueError,TypeError,AttributeError),dispatcher.restore_record,Cards(),corrupt)
                corrupt=copy.deepcopy(state);corrupt["original"]["home_id"]="33"
                self.assertRaises(ValueError,dispatcher.restore_record,Cards(),corrupt)
                corrupt=dict(restored, names_only_home_crest=False)
                self.assertRaises(ValueError,production.edit,cards,"dummy",state,corrupt,verdict)
    def test_legacy_real_crest_snapshot_does_not_fallback(self):
        row=self.record("corner",Cards(full=True))
        self.assertNotIn("names_only_home_crest",row)
        state=production.snapshot("corner",row,NOW,"123")
        self.assertRaises(ValueError,dispatcher.restore_record,Cards(),state)
        restored=dispatcher.restore_record(Cards(full=True),state)
        self.assertEqual(production.snapshot("corner",restored,NOW,"123"),state)
    def test_no_unmarked_or_contradictory_omission_in_validator(self):
        for family in ("goal","corner"):
            row=self.record(family)
            for updates in (dict(names_only_home_crest=False),dict(home_crest=Image.open(io.BytesIO(asset((240,10,10,255))))),dict(home_id="33"),dict(home_id="0")):
                with self.subTest(family=family,updates=tuple(updates)),self.assertRaises((ValueError,TypeError,AttributeError)):
                    production.validate_release_and_data(family,dict(row,**updates),now=NOW)
        row=self.record("goal")
        with self.assertRaises((ValueError,TypeError,AttributeError)):
            production.validate_release_and_data("goal",dict(row,names_only_player_photo=False),now=NOW)
    def test_provider_exception_not_treated_as_missing_media(self):
        for family in ('goal','corner'):
            for error in (ValueError('missing bytes'),OSError('provider transport unavailable'),RuntimeError('provider refusal')):
                cards=Cards();log=[]
                with self.subTest(family=family,error=type(error).__name__),patch.object(cards,'_badge_bytes',side_effect=error),self.assertRaises(type(error)):
                    dispatcher.single_record(cards,fixture(family),family,'2026-12-27',now=NOW,asset_failure_log=log.append)
                self.assertFalse(any('CANDIDATE_ASSET_NAMES_ONLY' in s for s in log))

    def test_exact_combo_photo_missing_does_not_block_verified_formulas(self):
        from netrattler_combo_four_card import LAYOUT_V2 as FOUR_LAYOUT
        from netrattler_combo_scalable_card import LAYOUT_V2 as SCALABLE_LAYOUT
        for count, layout in ((3, SCALABLE_LAYOUT), (4, FOUR_LAYOUT)):
            with self.subTest(legs=count):
                rows=[]
                for index in range(count):
                    row=fixture("corner")
                    row.update(fixture_id=str(201+index),
                               quote_id="combo-quote-"+str(index),
                               market="btts", selection="YES")
                    rows.append(row)
                cards=Cards()
                logs=[]
                ticket=dispatcher.combo_record(cards, {"tips":rows}, "combo-test", "2026-12-27",
                                               now=NOW, asset_failure_log=logs.append)
                self.assertTrue(ticket["formula_only"])
                self.assertTrue(all(leg["names_only_home_crest"] is True
                                    and leg["home_crest"] is None for leg in ticket["legs"]))
                self.assertTrue(all(isinstance(leg["away_crest"], Image.Image)
                                    for leg in ticket["legs"]))
                self.assertTrue(any("CANDIDATE_ASSET_NAMES_ONLY combo home" in s for s in logs))
                self.assertFalse(any("DEFERRED" in s for s in logs))
                production.validate_release_and_data("combo", ticket, now=NOW)
                receipts=[]
                self.assertEqual(production.send(cards, "offline", "qa-chat", "combo", ticket,
                                                 now=NOW, reserve=lambda _:True,
                                                 confirm=lambda state:receipts.append(state) or True),123)
                self.assertEqual(len(cards.sent),1)
                self.assertEqual(receipts[0]["original"]["combo_layout"],layout)
                with Image.open(io.BytesIO(cards.sent[0])) as image:
                    self.assertEqual(image.size,(1122,1402))
                    image.verify()
                restored=dispatcher.restore_record(cards,receipts[0])
                self.assertTrue(all(leg["names_only_home_crest"] is True for leg in restored["legs"]))

    def test_combo_media_omission_never_bypasses_bad_native_identity(self):
        bad=fixture("corner")
        bad.update(market="btts",selection="YES",home_id="33")
        with self.assertRaises(ValueError):
            dispatcher.single_record(Cards(),bad,"combo","2026-12-27",now=NOW)

if __name__=="__main__":
    unittest.main()
