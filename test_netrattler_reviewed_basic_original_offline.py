from decimal import Decimal, ROUND_HALF_UP
from netrattler_reviewed_basic_original_offline import review_basic_original, confirmed_original_media_ack
from copy import deepcopy
import unittest

class ReviewedBasicTests(unittest.TestCase):
    def fixture(self, market="btts", price="1.862", chat="-100123456", msg=100):
        tip = dict(tip_id="synthetic-1", date="2026-12-23", market=market, match="Home FC vs Away FC",
                   league="Example Cup", time="11:00", tip="YES", status="pending",
                   telegram_chat_id=chat, telegram_msg_id=msg, odds=price)
        entry=dict(market=market, tip="YES", date=tip["date"], league=tip["league"], match=tip["match"],
                   time=tip["time"], odds=price, oddsYes=price, _kickoff="2026-12-23T10:00:00+00:00",
                   commence_time="2026-12-23T10:00:00Z",card_template_version="example-owner-plate")
        card=dict(chat_id=chat,message_id=msg,match=tip["match"],card_date=tip["date"],result=None,entries=[[market,entry]])
        visual=dict(reviewed=True,chat_id=chat,message_id=msg,tip_id=tip["tip_id"],date=tip["date"],
                    time=tip["time"],league=tip["league"],match=tip["match"],market=market,selection="YES",
                    status="pending", caption="@prophunter",
                    display_odds=str(Decimal(price).quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)))
        official=dict(reviewed=True,status="FT",league=tip["league"],home="Home FC",away="Away FC",
                      kickoff="2026-12-23T19:00:00+09:00",home_score=0,away_score=2,
                      url="https://example.invalid/official-match-report")
        return tip,card,visual,official

    def test_same_match_separate_market_identities(self):
        for market,price,chat,msg in [("btts","1.862","-100123456",100),("over25","1.76","-123456789",200)]:
            data=self.fixture(market,price,chat,msg)
            p=review_basic_original(*data)
            self.assertEqual(p["sporting_status"],"loss")
            self.assertEqual((p["chat_id"],p["message_id"],p["market"]), (chat,msg,market))
            self.assertNotIn("fixture_id",p)

    def test_hard_rejections(self):
        cases=[(0,"status","win"),(0,"telegram_msg_id",101),(0,"tip","NO"),
               (1,"result",{}),(1,"chat_id","-888"),(1,"message_id",101),(1,"card_date","2026-12-24"),
               (2,"chat_id","-888"),(2,"message_id",101),(2,"selection","NO"),(2,"market","over25"),
               (2,"league","Other Cup"),(2,"date","2026-12-24"),(2,"display_odds","1.87"),
               (2,"caption","different"),(2,"status","loss"),(2,"reviewed",False),(2,"reviewed",1),
               (3,"home","Away FC"),(3,"away","Home FC"),(3,"status","HT"),(3,"kickoff","2026-12-23T10:01:00Z"),
               (3,"home_score",True),(3,"away_score",-1),(3,"url","http://example.invalid/report")]
        for i,key,value in cases:
            with self.subTest(i=i, key=key):
                data=self.fixture()
                data[i][key]=value
                self.assertIsNone(review_basic_original(*data))
        for key,value in [("market","over25"),("tip","NO"),("odds","1.87"),("commence_time","2026-12-23T10:01:00Z"),("card_template_version","")]:
            data=self.fixture()
            data[1]["entries"][0][1][key]=value
            self.assertIsNone(review_basic_original(*data))

    def test_conflicted_result(self):
        data=self.fixture()
        other=deepcopy(data[3]);other["home_score"]=1
        self.assertIsNone(review_basic_original(*data, alternatives=[other]))
        self.assertIsNotNone(review_basic_original(*data, alternatives=[data[3]]))

    def test_transport_ack(self):
        p=review_basic_original(*self.fixture())
        ack={"ok":True,"result":{"chat":{"id":int(p["chat_id"])},"message_id":p["message_id"],"caption":"@prophunter","photo":[{"file_id":"synthetic-photo"}]}}
        self.assertTrue(confirmed_original_media_ack(p,ack))
        for k,v in [("chat",{}),("chat",{"id":-2}),("message_id",101),("photo",[]),("photo",None),
                    ("photo",[{}]),("caption","different")]:
            broken=deepcopy(ack)
            broken["result"][k]=v
            self.assertFalse(confirmed_original_media_ack(p,broken))
        self.assertFalse(confirmed_original_media_ack(p,{"ok":True}))
        self.assertFalse(confirmed_original_media_ack(p,{"ok":False,"result":ack["result"]}))

if __name__=="__main__":
    unittest.main()
