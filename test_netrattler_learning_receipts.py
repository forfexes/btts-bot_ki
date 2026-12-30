"""Native learning receipt retention; original UI/result routing unchanged."""
import copy
import unittest
from datetime import datetime,timedelta,timezone
from unittest.mock import patch,Mock
import netrattler_learning_receipts as receipt
import netrattler_apif_settlement as api
import netrattler_apif_result_transport as transport
import netrattler_settlement_v16_final as settle
import netrattler_learning_engine as learning
import netrattler_autolearn_v36 as auto

DAY=(datetime.now(timezone.utc).date()-timedelta(days=2)).isoformat()
KICKOFF=DAY+"T12:00:00+00:00"
ISSUED=DAY+"T09:00:00+00:00"
QUOTE=DAY+"T08:00:00+00:00"

def fixture(fid=42,home_id=1,away_id=2,status="FT"):
    return {"fixture":{"id":fid,"date":KICKOFF,"status":{"short":status}},
            "teams":{"home":{"id":home_id,"name":"Alpha"},"away":{"id":away_id,"name":"Beta"}},
            "goals":{"home":2,"away":1},"score":{"halftime":{"home":1,"away":0}}}

def tip(fid="42"):
    return {"id":"test-pick","match":"Alpha vs Beta","date":DAY,"match_date":DAY,
            "market":"btts","category":"btts","tip":"BTTS YES","selection":"YES","odds":2.0,"probability":.65,
            "source":"synthetic","fixture_provider":"api-football","fixture_id":fid,
            "home_id":"1","away_id":"2","kickoff":KICKOFF,
            "quote_id":"quote-proof","quote_observed_at":QUOTE,"created_at":ISSUED,"issued_at":ISSUED,
            "bookmaker":"pinnacle","quote_observed":True,"price_estimated":False}

def result(fid=42):
    proof=receipt.native_apif_receipt(fixture(fid,3,4) if fid==43 else fixture(fid))
    return {"home":"Gamma" if fid==43 else "Alpha","away":"Delta" if fid==43 else "Beta","home_score":2,"away_score":1,
            "home_score_ht":1,"away_score_ht":0,"result_source":"apifootball_settlement",
            "raw":{"source":"apifootball_settlement","event_id":str(fid),"_native_learning_result":proof,
                   "home_score":2,"away_score":1,"home_score_ht":1,"away_score_ht":0}}

class T(unittest.TestCase):
    def test_actual_collector_preserves_native_ids_no_extra_requests(self):
        def response(body,remaining):
            res=Mock(ok=True,status_code=200,headers={
                'x-ratelimit-requests-limit':'75000','x-ratelimit-requests-remaining':str(remaining),
                'x-ratelimit-limit':'450','x-ratelimit-remaining':str(449-(70000-remaining))})
            res.json.return_value=body
            return res
        status=response({'get':'status','errors':[],'response':{'requests':{'current':5000,'limit_day':75000},'subscription':{'active':True}}},70000)
        payload=response({'errors':[],'response':[fixture()]},69999)
        with patch.dict(api.os.environ,{"API_FOOTBALL_KEYS":"test","SETTLEMENT_APIF_ADJACENT_DAYS":"0","SETTLEMENT_APIF_MAX_CALLS":"150"}), \
             patch.object(transport.requests,"get",side_effect=[status,payload]) as get:
            rows,players=api.collect([tip()],settle.match_parts,settle.row_date,lambda a,b:a==b,lambda *a:None)
        self.assertEqual(get.call_count,2);self.assertEqual(players,[])
        self.assertEqual([c.args[0].rsplit('/',1)[-1] for c in get.call_args_list],['status','fixtures'])
        self.assertEqual(rows[0]["_native_learning_result"],receipt.native_apif_receipt(fixture()))

    def test_single_original_card_legs_unchanged_but_learning_proof_retained(self):
        with patch.object(settle,"find_result",return_value=result()),patch.object(settle,"group_of",return_value="btts"):
            row=settle.settle_tip(tip(),[],[])
        self.assertEqual(row["status"],"win");self.assertEqual(row["legs_payload"],[])
        self.assertTrue(receipt.valid_learning_leg(row["raw"]["learning_result_leg"]))
        learned=learning.settlement_as_tip(row)
        self.assertEqual(len(learned["legs_payload"]),1)
        ev=learning.build_learning_events([learned],[])[0]
        self.assertIsNotNone(auto._canonical_event(ev)["promotion_receipt"])
        changed=copy.deepcopy(row);changed["tip_payload"]["fixture_id"]="99"
        self.assertEqual(learning.settlement_as_tip(changed)["legs_payload"],[])

    def test_exact_combo_leg_proof_retained_on_existing_leg(self):
        base={"id":"combo","date":DAY,"match":"Alpha vs Beta","market":"combo_multi","odds":4,
              "probability":.6,"created_at":ISSUED,"legs":[tip("42"),{**tip("43"),"match":"Gamma vs Delta","home_id":"3","away_id":"4"}]}
        def pick(row,_):
            return result(int(row.get("fixture_id") or "42"))
        with patch.object(settle,"find_result",side_effect=pick),patch.object(settle,"group_of",return_value="combo_multi"):
            row=settle.settle_tip(base,[],[])
        self.assertEqual(row["status"],"win");self.assertEqual(len(row["legs_payload"]),2)
        self.assertTrue(all("result_native_receipt" not in x for x in row["legs_payload"]))
        self.assertEqual(len(row["raw"]["learning_result_legs"]),2)
        learned=learning.settlement_as_tip(row)
        self.assertTrue(all(receipt.valid_learning_leg(x) for x in learned["legs_payload"]))
        self.assertTrue(all("result_native_receipt" not in x for x in row["legs_payload"]))
        old=copy.deepcopy(row);old["raw"].pop("learning_result_legs")
        self.assertEqual(settle.changed_settlements([row],[old]),[])
        ev=learning.build_learning_events([learned],[])[0]
        self.assertIsNone(auto._canonical_event(ev)["promotion_receipt"])  # formula/combined not observed

    def test_player_market_and_missing_or_wrong_original_identity_never_get_receipt(self):
        for variant in ("missing","wrong_id","wrong_team","wrong_time","late_quote","generic","player"):
            orig=tip(); r=result(); group="btts"
            if variant=="missing": orig.pop("quote_id")
            if variant=="wrong_id": orig["fixture_id"]="43"
            if variant=="wrong_team": orig["away_id"]="9"
            if variant=="wrong_time": orig["kickoff"]=DAY+"T13:00:00+00:00"
            if variant=="late_quote": orig["quote_observed_at"]=KICKOFF
            if variant=="generic": r["result_source"]="match_results"
            if variant=="player": orig.update(category="shots",market="2+ shots",player="P");group="props"
            with self.subTest(variant=variant),patch.object(settle,"find_result",return_value=r),patch.object(settle,"group_of",return_value=group),patch.object(settle,"settle_player_market",return_value=("win","observed grading")):
                row=settle.settle_tip(orig,[],[])
                self.assertEqual(row["status"],"win")
                self.assertNotIn("learning_result_leg",row["raw"])
                self.assertEqual(learning.settlement_as_tip(row)["legs_payload"],[])

    def test_exact_score_contract_regraded_not_fuzzy(self):
        r=result()
        for category,selection,status in (("result","1","win"),("result","X","loss"),("double_chance","1X","win"),("btts","YES","win")):
            with self.subTest(category=category,selection=selection):
                a={**tip(),"category":category,"selection":selection}
                proof=receipt.learning_leg_from_result(a,r,status,"score")
                self.assertTrue(receipt.valid_learning_leg(proof))
                proof["status"]="loss" if status=="win" else "win"
                self.assertFalse(receipt.valid_learning_leg(proof))
        for category,selection in (("result","home win"),("double_chance","home draw"),("","YES"),("unknown","YES")):
            a={**tip(),"category":category,"selection":selection}
            self.assertIsNone(receipt.learning_leg_from_result(a,r,"win","score"))

    def test_only_explicit_match_totals_never_fuzzy_team_total(self):
        r=result();r["raw"].update(home_corners=3,away_corners=5)
        a={**tip(),"category":"match_corners","side":"over","line":7.5,"selection":"Over 7.5"}
        proof=receipt.learning_leg_from_result(a,r,"win","team_stat")
        self.assertTrue(receipt.valid_learning_leg(proof))
        for category in ("corners","team_corners","team_cards","team_shots",""):
            b={**a,"category":category,"team":"Unknown Club"}
            self.assertIsNone(receipt.learning_leg_from_result(b,r,"win","team_stat"))
        for variant in ({**a,"line":8.0,"selection":"Over 8"}, {**a,"selection":"Over 9.5"}, {**a,"side":"under"}):
            self.assertIsNone(receipt.learning_leg_from_result(variant,r,"win","team_stat"))
        r["raw"].pop("away_corners")
        self.assertIsNone(receipt.learning_leg_from_result(a,r,"win","team_stat"))

    def test_estimated_or_conflicting_quote_never_qualifies(self):
        for change in ({"quote_observed":False},{"price_estimated":True},{"bookmaker":"model"},{"formula_only":True},
                       {"bookmaker_odds":3.0},{"odds_observed":False}):
            self.assertIsNone(receipt.learning_leg_from_result({**tip(),**change},result(),"win","score"))

    def test_nonregulation_native_status_not_proof(self):
        for status in ("AET","PEN","NS"):
            self.assertIsNone(receipt.native_apif_receipt(fixture(status=status)))
        self.assertIsNone(receipt.native_apif_receipt(fixture(home_id=1,away_id=1)))
        f=fixture();f["fixture"]["date"]=DAY+"T12:00:00"
        self.assertIsNone(receipt.native_apif_receipt(f))

if __name__=="__main__":
    unittest.main()
