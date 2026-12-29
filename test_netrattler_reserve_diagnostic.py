"""Offline: preserve every legacy reservation outcome and exact POST contract."""
import contextlib
import io
from types import SimpleNamespace
from unittest import TestCase,main
from unittest.mock import Mock,patch
import requests
import netrattler_candidate_dispatch as dispatch

STATE={"family":"goal","chat_id":"synthetic-private-chat","ticket_id":"synthetic-private-ticket",
       "original":{"kickoff":"2026-12-29T20:00:00Z","home":"synthetic-private-home","away":"synthetic-private-away"}}
EXPECTED_URL="https://example.invalid/rest/v1/cards"
HEADERS={"apikey":"synthetic-secret"}

class Reserve(TestCase):
    def test_contract_and_fixed_labels(self):
        card=dispatch._card_id(STATE)
        good={"card_id":card,"message_id":0}
        cases=[
            (201,True,[good],True,"reservation_acknowledged"),
            (200,True,[{**good,"message_id":False}],True,"response_unconfirmed"),
            (200,True,[{**good,"message_id":0.0}],True,"response_unconfirmed"),
            (200,True,[{**good,"message_id":"0"}],False,"response_unconfirmed"),
            (200,True,[{**good,"message_id":True}],False,"response_unconfirmed"),
            (200,True,[{**good,"message_id":None}],False,"response_unconfirmed"),
            (200,True,[{"card_id":"other","message_id":0}],False,"response_unconfirmed"),
            (200,True,[good,good],False,"response_unconfirmed"),
            (201,True,[],False,"existing_card_id"),
            (200,True,[],False,"existing_card_id"),
            (204,True,[],False,"response_unconfirmed"),
            (202,True,[good],True,"response_unconfirmed"),
            (204,True,[good],True,"response_unconfirmed"),
            (200,False,[],False,"response_unconfirmed"),
            (302,True,[good],True,"response_unconfirmed"),
            (302,True,[],False,"response_unconfirmed"),
            (302,False,[],False,"response_unconfirmed"),
            (200,True,{},False,"response_unconfirmed"),
            (200,True,good,False,"response_unconfirmed"),
            (200,True,True,False,"response_unconfirmed"),
            (200,True,None,False,"response_unconfirmed"),
            (200,True,[None],False,"response_unconfirmed"),
            (200,True,[False],False,"response_unconfirmed"),
            (200,True,[{}],False,"response_unconfirmed"),
            (200,True,ValueError("synthetic-private-json"),False,"response_unconfirmed"),
            (400,False,[],False,"http_rejected"),
            (409,False,[],False,"http_rejected"),
            (429,False,[],False,"http_rejected"),
            (500,False,[],False,"transport_or_response_unknown"),
            (503,False,[],False,"transport_or_response_unknown"),
            (None,True,[good],True,"transport_or_response_unknown"),
        ]
        for status,ok,body,expected,label in cases:
            with self.subTest(status=status,ok=ok,body_type=type(body).__name__):
                response=Mock(status_code=status,ok=ok)
                if isinstance(body,Exception): response.json.side_effect=body
                else:response.json.return_value=body
                output=io.StringIO()
                ledger=dispatch.Ledger(SimpleNamespace(_sb=lambda:(EXPECTED_URL,HEADERS)))
                with patch.object(dispatch.requests,"post",return_value=response) as send,contextlib.redirect_stdout(output):
                    self.assertIs(ledger.reserve(STATE),expected)
                send.assert_called_once_with(EXPECTED_URL,headers={**HEADERS,"Prefer":"resolution=ignore-duplicates,return=representation"},
                    params={"on_conflict":"card_id"},json={"card_id":card,"chat_id":STATE["chat_id"],"message_id":0,
                    "match":STATE["original"]["home"]+" vs "+STATE["original"]["away"],"match_key":card,"card_date":"2026-12-29",
                    "entries":[["candidate_v1",{"state":STATE}]]},timeout=15)
                self.assertEqual(response.json.call_count,int(ok))
                self.assertEqual(output.getvalue(),"CANDIDATE_RESERVE_DIAGNOSTIC="+label+"\n")
    def test_transport_and_unexpected_exception_parity(self):
        ledger=dispatch.Ledger(SimpleNamespace(_sb=lambda:(EXPECTED_URL,HEADERS)))
        for error in (requests.Timeout("synthetic-private"),ValueError("synthetic-private"),TypeError("synthetic-private"),AttributeError("synthetic-private")):
            with self.subTest(error=type(error).__name__),patch.object(dispatch.requests,"post",side_effect=error) as send,contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertIs(ledger.reserve(STATE),False)
                send.assert_called_once()
                self.assertEqual(output.getvalue(),"CANDIDATE_RESERVE_DIAGNOSTIC=transport_or_response_unknown\n")
        with patch.object(dispatch.requests,"post",side_effect=RuntimeError("old-unhandled")) as send:
            with self.assertRaisesRegex(RuntimeError,"old-unhandled"):ledger.reserve(STATE)
            send.assert_called_once()
    def test_diagnostic_failure_nonblocking(self):
        ledger=dispatch.Ledger(SimpleNamespace(_sb=lambda:(EXPECTED_URL,HEADERS)))
        good=Mock(status_code=201,ok=True)
        good.json.return_value=[{"card_id":dispatch._card_id(STATE),"message_id":0}]
        with patch.object(dispatch.requests,"post",return_value=good) as send,patch.object(dispatch,"_reserve_diagnostic",side_effect=RuntimeError("synthetic-private")):
            self.assertIs(ledger.reserve(STATE),True)
            send.assert_called_once()
        with patch.object(dispatch.requests,"post",return_value=good) as send,patch("builtins.print",side_effect=OSError("synthetic-private")):
            self.assertIs(ledger.reserve(STATE),True)
            send.assert_called_once()
if __name__=="__main__":main()
