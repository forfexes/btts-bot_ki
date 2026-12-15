import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

import netrattler_telegram_demo as demo


class DemoTransportTests(unittest.TestCase):
    def plan(self, cards, env):
        folder = Mock()
        files = {}

        def item(name):
            if name not in files:
                f = Mock(name=name)
                f.name = name
                f.is_symlink.return_value = False
                f.is_file.return_value = True
                f.stat.return_value.st_size = 1200
                f.read_bytes.return_value = name.encode()
                f.open.side_effect = lambda *_: io.BytesIO(b"PNG")
                files[name] = f
            return files[name]

        folder.__truediv__ = lambda _, name: item(name)
        item("manifest.json").read_text.return_value = demo.json.dumps(
            {"version": 1, "cards": [{"family": f, "file": name} for f, name in cards]}
        )
        with patch.object(demo.Image, "open") as open_image:
            open_image.return_value.__enter__.return_value.format = "PNG"
            open_image.return_value.__enter__.return_value.size = (1080, 1350)
            return demo.build_plan(folder, env)

    def test_dedup_uses_actual_destination_and_prioritizes_booking(self):
        plan, skipped = self.plan(
            [("player_props", "props.png"), ("fouls_cards", "booking.png"),
             ("builder", "builder.png")],
            {"TELEGRAM_GROUP_PLAYER_PROPS": "-100001",
             "TELEGRAM_GROUP_BUILDER": "-100002"},
        )
        self.assertEqual(["fouls_cards", "builder"], [row[0] for row in plan])
        self.assertEqual("Gruppe bereits vertreten", skipped["player_props"])

    def test_missing_route_does_not_fall_back_to_main(self):
        plan, skipped = self.plan(
            [("btts", "btts.png"), ("match_result", "result.png")],
            {"TELEGRAM_CHAT_ID": "-100009", "TELEGRAM_GROUP_LATE_GOALS": "-100001"},
        )
        self.assertEqual(["match_result"], [row[0] for row in plan])
        self.assertEqual("keine bestätigte Gruppenroute", skipped["btts"])

    def test_audited_route_aliases_and_distinct_combos(self):
        plan, skipped = self.plan(
            [("match_result", "match.png"), ("last_minute_goal", "last.png"),
             ("combo", "combo.png"), ("combo_btts", "same.png"),
             ("cross_mix", "cross.png"), ("fouls_cards", "cards.png")],
            {"TELEGRAM_GROUP_LATE_GOALS": "-100001", "TELEGRAM_GROUP_COMBOS": "-100002",
             "TELEGRAM_GROUP_COMBO": "-100003", "TELEGRAM_GROUP_PROPS": "-100004",
             "TELEGRAM_CHAT_ID": "-100009"},
        )
        self.assertEqual(["last_minute_goal", "combo", "combo_btts"], [row[0] for row in plan])
        self.assertEqual("Gruppe bereits vertreten", skipped["match_result"])
        self.assertEqual("keine bestätigte Gruppenroute", skipped["cross_mix"])
        self.assertEqual("keine bestätigte Gruppenroute", skipped["fouls_cards"])

    def test_rejects_paths_duplicates_and_private_recipients(self):
        for cards, env in (
            ([("btts", "../card.png")], {}),
            ([("btts", "a.png"), ("btts", "b.png")], {}),
            ([("btts", "a.png")], {"TELEGRAM_GROUP_BTTS": "100023"}),
        ):
            with self.assertRaises(demo.DemoError):
                self.plan(cards, env)

    @staticmethod
    def reply(result):
        reply = Mock(ok=True)
        reply.json.return_value = {"ok": True, "result": result}
        return reply

    def test_all_targets_checked_then_stops_on_uncertain_edit(self):
        p, _ = self.plan(
            [("fouls_cards", "booking.png"), ("corner", "corner.png"),
             ("goal", "goal.png")],
            {"TELEGRAM_GROUP_PLAYER_PROPS": "-100001",
             "TELEGRAM_GROUP_CORNERS": "-100002",
             "TELEGRAM_GROUP_LATE_GOALS": "-100003"},
        )
        session = Mock()
        session.post.side_effect = [
            self.reply({"id": -100001, "type": "supergroup"}),
            self.reply({"id": -100002, "type": "supergroup"}),
            self.reply({"id": -100003, "type": "channel"}),
            self.reply({"chat": {"id": -100001}, "message_id": 27,
                        "photo": [{}], "caption": demo.MARK}),
            self.reply({"chat": {"id": -100003}, "message_id": 28,
                        "photo": [{}], "caption": demo.MARK}),
        ]
        confirmed = []
        with self.assertRaisesRegex(demo.DemoError, "Bereits bestätigt: 1"):
            demo.send_plan(p, "secret", session=session, pause=lambda _: None,
                           output=confirmed.append)
        self.assertEqual(["BESTÄTIGT: fouls_cards"], confirmed)
        self.assertEqual(["getChat"] * 3 + ["sendPhoto"] * 2,
                         [c.args[0].rsplit("/", 1)[1] for c in session.post.call_args_list])

    def test_wrong_preflight_destination_blocks_every_send(self):
        p, _ = self.plan([("corner", "a.png")], {"TELEGRAM_GROUP_CORNERS": "-100001"})
        session = Mock()
        session.post.return_value = self.reply({"id": -100002, "type": "group"})
        with self.assertRaisesRegex(demo.DemoError, "Nichts gesendet"):
            demo.send_plan(p, "secret", session=session)
        self.assertEqual(1, session.post.call_count)

    def test_approval_digest_binds_routes_photos_and_token(self):
        p, _ = self.plan([("corner", "a.png")], {"TELEGRAM_GROUP_CORNERS": "-100001"})
        d = demo.approval_digest(p, "secret")
        self.assertNotEqual(d, demo.approval_digest(p, "other"))
        p2, _ = self.plan([("corner", "b.png")], {"TELEGRAM_GROUP_CORNERS": "-100001"})
        self.assertNotEqual(d, demo.approval_digest(p2, "secret"))


if __name__ == "__main__":
    unittest.main()
