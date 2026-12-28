import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock
from PIL import Image
import netrattler_builder_test_demo as demo
import netrattler_telegram_demo as transport


class BuilderTestDemoTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.counter=0
        self.env={"TELEGRAM_TOKEN":"synthetic_secret","TELEGRAM_GROUP_BUILDER":"-100001",
                  "TELEGRAM_GROUP_COMBOS":"-100002","TELEGRAM_CHAT_ID":"-100003",
                  "GITHUB_REF":"refs/heads/main","GITHUB_EVENT_NAME":"workflow_dispatch",
                  "GITHUB_RUN_ATTEMPT":"1","GITHUB_REPOSITORY_OWNER":"forfexes","GITHUB_ACTOR":"forfexes",
                  "GITHUB_TRIGGERING_ACTOR":"forfexes","GITHUB_SHA":"a"*40}
        self.photo={"message_id":21,"chat":{"id":-100001},"photo":[{"file_id":"fixture","file_unique_id":"fixture-unique","width":1122,"height":1402}],
                    "caption":transport.MARK}
        self.chat={"id":-100001,"type":"supergroup","title":"PROP BUILDER"}

    def run_demo(self,env,session=None):
        self.counter+=1
        logs=[]
        factory=MagicMock()
        factory.return_value.__enter__.return_value=session
        demo.run(self.root/str(self.counter),env,session_factory=factory,output=logs.append)
        return logs,factory

    def approve(self):
        logs,factory=self.run_demo(self.env)
        self.assertFalse(factory.called)
        digest=next(s.split("=",1)[1] for s in logs if s.startswith("VORSCHAU_SHA256="))
        return {**self.env,"NETRATTLER_DEMO_APPLY":"true","NETRATTLER_DEMO_DIGEST":digest}

    @staticmethod
    def reply(result,status=200,ok=True):
        return Mock(status_code=status,ok=ok,json=Mock(return_value={"ok":True,"result":result}))

    def test_preview_pinned_crown_and_no_betting_fields(self):
        logs,factory=self.run_demo(self.env)
        self.assertFalse(factory.called)
        directory=self.root/str(self.counter)
        plan,_=transport.build_plan(directory,self.env)
        self.assertEqual([(r[0],r[1],r[2]) for r in plan],[("builder",demo.ROUTE,-100001)])
        with Image.open(io.BytesIO(demo.render_test())) as result,Image.open(demo.ASSET) as original:
            self.assertEqual(result.size,(1122,1402))
            self.assertEqual(result.crop((0,0,1122,260)).tobytes(),
                             original.convert("RGB").crop((0,0,1122,260)).tobytes())
        self.assertEqual(demo.LABELS.count("TEST – KEIN TIPP"),2)
        self.assertIn("KEINE QUOTE · KEIN EINSATZ",demo.LABELS)
        self.assertNotIn("Pinnacle"," ".join(demo.LABELS))
        self.assertTrue(any("Nichts gesendet" in line for line in logs))

    def test_owner_one_photo_exact_ack_and_no_redirect(self):
        approved=self.approve()
        session=Mock()
        session.post.side_effect=[self.reply(self.chat),self.reply(self.photo)]
        logs,factory=self.run_demo(approved,session)
        self.assertEqual(factory.call_count,1)
        self.assertEqual([c.args[0] for c in session.mount.call_args_list],["https://","http://"])
        self.assertTrue(all(c.args[1].max_retries.total==0 for c in session.mount.call_args_list))
        calls=session.post.call_args_list
        self.assertEqual([c.args[0].rsplit("/",1)[1] for c in calls],["getChat","sendPhoto"])
        self.assertTrue(all(c.kwargs["allow_redirects"] is False for c in calls))
        self.assertEqual(calls[0].kwargs["json"],{"chat_id":-100001})
        self.assertEqual(calls[1].kwargs["data"],{"chat_id":-100001,"caption":transport.MARK,
                                                "disable_notification":"true"})
        self.assertEqual(calls[1].kwargs["files"]["photo"][0],"builder-test.png")
        self.assertEqual(logs[-1],"BESTÄTIGT: builder")
        self.assertFalse(any("-100001" in line or "synthetic_secret" in line for line in logs))

    def test_documented_downscaled_photo_ack(self):
        approved=self.approve();session=Mock()
        photo={**self.photo,'chat':self.chat,'photo':[{'file_id':'small','file_unique_id':'small-u','width':90,'height':112},{'file_id':'big','file_unique_id':'big-u','width':1024,'height':1280}]}
        session.post.side_effect=[self.reply(self.chat),self.reply(photo)]
        logs,_=self.run_demo(approved,session)
        self.assertEqual(logs[-1], 'BESTÄTIGT: builder')
        self.assertEqual(session.post.call_count,2)

    def test_rejects_wrong_route_or_title_before_send(self):
        approved=self.approve()
        for bad in ({**self.chat,"title":"PROP BUILDER COPY"},{**self.chat,"title":"COMBOS"},
                    {**self.chat,"id":-100003},{**self.chat,"type":"private"},
                    {**self.chat,"title":None},{**self.chat,"title":"prop builder"},{**self.chat,"type":"channel"}):
            with self.subTest(bad=bad):
                session=Mock();session.post.return_value=self.reply(bad)
                with self.assertRaises(transport.DemoError):self.run_demo(approved,session)
                self.assertEqual(session.post.call_count,1)

    def test_rejects_redirect_and_uncertain_send_never_retries(self):
        approved=self.approve()
        for reply in [self.reply(self.chat,status=301),RuntimeError("transport unavailable")]:
            session=Mock();session.post.side_effect=[reply]
            with self.assertRaises(transport.DemoError):self.run_demo(approved,session)
            self.assertEqual(session.post.call_count,1)
        for reply in [self.reply(self.photo,status=429,ok=False),self.reply(self.photo,status=302),
                      self.reply({**self.photo,"message_id":True}),self.reply({**self.photo,"caption":"wrong"}),
                      self.reply({**self.photo,"chat":{"id":-100003}}),
                      self.reply({**self.photo,"photo":[{}]}),self.reply({**self.photo,"photo":[{"file_id":"x","file_unique_id":"y","width":True,"height":300}]}),self.reply({**self.photo,"photo":[{"file_id":"x","file_unique_id":"y","width":10,"height":10}]}),self.reply({**self.photo,"photo":[{"file_id":"x","file_unique_id":"y","width":1100,"height":1280}]}),self.reply({**self.photo,"photo":[{"file_id":"x","width":1024,"height":1280}]}),self.reply({**self.photo,"chat":{"id":-100001,"title":"OTHER"}}),self.reply({**self.photo,"chat":{"id":-100001,"type":"channel"}}),RuntimeError("timeout")]:
            session=Mock();session.post.side_effect=[self.reply(self.chat),reply]
            with self.assertRaises(transport.DemoError):self.run_demo(approved,session)
            self.assertEqual(session.post.call_count,2)

    def test_rejects_non_owner_rerun_branch_event_digest_or_missing_route(self):
        approved=self.approve()
        for change in [{"GITHUB_ACTOR":"other"},{"GITHUB_TRIGGERING_ACTOR":"other"},
                       {"GITHUB_REPOSITORY_OWNER":"other"},{"GITHUB_RUN_ATTEMPT":"2"},
                       {"GITHUB_REF":"refs/heads/qa"},{"GITHUB_EVENT_NAME":"push"},
                       {"NETRATTLER_DEMO_DIGEST":"wrong"},{"GITHUB_SHA":"b"*40},{"TELEGRAM_GROUP_BUILDER":""},
                       {"TELEGRAM_GROUP_BUILDER":"100001"}]:
            session=Mock()
            with self.subTest(change=change),self.assertRaises(transport.DemoError):
                self.run_demo({**approved,**change},session)
            session.post.assert_not_called()
    def test_bad_asset_and_non_builder_plan_fail_closed(self):
        path=self.root/"fake.png";path.write_bytes(b"fake")
        with self.assertRaises(transport.DemoError):demo.render_test(path)
        session=Mock()
        with self.assertRaises(transport.DemoError):
            demo.SingleBuilderTransport(session,-100001).post("https://example.invalid/sendPhoto",data={"chat_id":-100002})
        session.post.assert_not_called()

if __name__=="__main__":
    unittest.main()
