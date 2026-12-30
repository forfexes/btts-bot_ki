import ast
from contextlib import redirect_stdout
import copy
import io
import socket
import unittest
from unittest.mock import patch, Mock

import netrattler_espn_player_import as importer


def player(pid, candidates=(), *, starter=False, appears=1, **kwargs):
    return {"athlete":{"id":pid,"displayName":"test"}, "starter":starter,
            "stats":[{"name":"appearances","value":appears},{"name":"totalShots","value":2}]
            + [{"name":k,"value":v} for k,v in candidates], **kwargs}


EVENT = {"id":"123", "date":"2026-12-29T00:00:00Z",
         "status":{"type":{"completed":True}}}


def summary(players):
    return {"rosters":[{"team":{"displayName":"home","id":"1"}, "homeAway":"home",
                        "roster":players},
                       {"team":{"displayName":"away","id":"2"}, "homeAway":"away",
                        "roster":[]}],
            "keyEvents":[]}


class TestExplicitMinuteDiagnostic(unittest.TestCase):
    def test_exact_named_shape_and_zero_not_guessed(self):
        d = importer.ExplicitMinuteDiagnostic()
        for i,candidates in enumerate([
            [("minutesPlayed", 0)], [("minutes", "90")], [("minutes","0.5")],
            [("minutes",True)], [("minutes",float("nan"))], [("minutes",float("inf"))],
            [("minutes",10**5000)], [("minutes",-1)], [("minutes",131)],
            [("minutes",None)], [("minutes",{})], [("Minutes",90)],
            [("minutes_played",90)], [("minutesPlayed",90.0)], [("minutes", "９０")],
        ], 1):
            d.observe("123",player(str(i), candidates))
        r = d.report()
        self.assertEqual(r["semantics"], "UNVERIFIED")
        self.assertEqual(r["unverified_single_candidate"],3)
        self.assertEqual(r["unverified_zero_candidate"],1)
        self.assertEqual(r["no_explicit_field"],2)
        self.assertEqual(r["held_malformed_values"],10)
        self.assertEqual(r["observed_minutesPlayed_fields"],2)
        self.assertEqual(r["observed_minutes_fields"],11)

    def test_duplicate_identity_and_alias_cases_never_last_wins(self):
        d = importer.ExplicitMinuteDiagnostic()
        for p in (
            player("1",[("minutes",30),("minutes",30)]),
            player("2",[("minutes",90),("minutesPlayed",45)]),
            player("3",[("minutes",60)]),
            player(3,[],appears=0),
            player("4",[("minutes",60)]),
            player(4,[("minutes",61)]),
            player("5",[("minutes",90),("minutes",None)]),
            player(True,[("minutes",90)]),
            player("7",[("minutes",80),("minutesPlayed",80)]),
        ):
            d.observe("123",p)
        d.observe("0042",player("7",[("minutes",90)]))
        r=d.report()
        self.assertEqual(r["unverified_single_candidate"],0)
        self.assertEqual(r["held_duplicate_observations"],4)
        self.assertEqual(r["held_conflicting_values"],2)
        self.assertEqual(r["duplicate_native_identities"],2)
        self.assertEqual(r["held_invalid_identity_entries"],2)

    def test_summary_parity_and_no_source_mutation(self):
        js = summary([player("1",[("minutes",15)],starter=True),
                      player("2",[("minutesPlayed",0)]),
                      player("3",[("minutes",45)],appears=0),
                      player("4",[],subbedIn=True,plays=[{"substitution":True,"clock":{"displayValue":"90'"}}])])
        before=copy.deepcopy(js)
        d=importer.ExplicitMinuteDiagnostic()
        ordinary=importer.rows_from_summary(js,EVENT,"League")
        observed=importer.rows_from_summary(js,EVENT,"League",d)
        self.assertEqual(observed,ordinary)
        self.assertEqual(js,before)
        self.assertEqual(observed[0]["minutes"],90)
        self.assertNotIn("minutes",observed[1])
        self.assertEqual(observed[2]["minutes"],0)
        r=d.report()
        self.assertEqual((r["derived_rows"],r["derived_zero_rows"],r["derived_missing_rows"]),(2,1,1))
        self.assertEqual(r["unverified_single_candidate"],3)
        self.assertEqual(r["unverified_zero_candidate"],1)

    def test_real_main_transport_parity_and_log_only(self):
        js = summary([player("1",[("minutes",15)],starter=True),player("2",[("minutes",0)])])
        scoreboard={"events":[EVENT,{"id":"999","status":{"type":{"completed":False}}}]}
        expected=importer.rows_from_summary(js,EVENT,"League")
        get_calls,post_calls=[],[]

        def get(url,**kwargs):
            get_calls.append((url,kwargs))
            response=Mock(status_code=200)
            response.json.return_value = scoreboard if url.endswith("/scoreboard") else js
            return response

        def post(url,**kwargs):
            post_calls.append((url,kwargs["json"]))
            return Mock(status_code=201)

        def blocked(*args,**kwargs):
            raise AssertionError("Unexpected network")
        buf=io.StringIO()
        with patch.multiple(importer,SB="https://example.invalid",SK="dummy",DAYS=1,START=0,
                            LEAGUES={"test":"League"},PAUSE=0), patch.object(importer.sys,"argv",["main"]), \
             patch.object(importer.requests,"get",side_effect=get), patch.object(importer.requests,"post",side_effect=post), \
             patch.object(importer.requests.sessions.Session,"request",side_effect=blocked), \
             patch.object(socket,"create_connection",side_effect=blocked), redirect_stdout(buf):
            importer.main()
        self.assertEqual(len(get_calls),2)
        self.assertTrue(get_calls[0][0].endswith("/scoreboard"))
        self.assertEqual(get_calls[1][1]["params"],{"event":"123"})
        self.assertEqual(len(post_calls),3)
        self.assertEqual(post_calls[0][1]+post_calls[1][1],expected)
        receipt={"probe":"espn_player_import","events":1,"rows":2,"written":2,"blocked":None}
        self.assertEqual(post_calls[2][1],{"info":receipt})
        logs=[ast.literal_eval(line) for line in buf.getvalue().splitlines()]
        self.assertEqual(logs[0],receipt)
        self.assertEqual(logs[1]["unverified_single_candidate"],2)
        self.assertEqual(logs[1]["derived_rows"],1)
        self.assertFalse(logs[1]["blocked"])

    def test_blocked_partial_scope(self):
        get_calls=[]
        def get(url,**kwargs):
            get_calls.append(url)
            return Mock(status_code=403)
        buf=io.StringIO()
        with patch.multiple(importer,SB="",SK="",DAYS=1,START=0,LEAGUES={"test":"League"},PAUSE=0), \
             patch.object(importer.sys,"argv",["main"]), patch.object(importer.requests,"get",side_effect=get), \
             patch.object(importer.requests,"post") as post, redirect_stdout(buf):
            importer.main()
        self.assertEqual(len(get_calls),1)
        post.assert_not_called()
        log=ast.literal_eval(buf.getvalue().splitlines()[-1])
        self.assertTrue(log["blocked"])
        self.assertEqual(log["events_requested"],0)


if __name__ == "__main__":
    unittest.main()
