import importlib.util
import pathlib
import unittest
import os
os.environ["SETTLEMENT_TG_TEXT_SUMMARY"]="1"
from unittest.mock import patch

MODULE_PATH = pathlib.Path(__file__).resolve().parent / "netrattler_settlement_v16_final.py"
spec = importlib.util.spec_from_file_location("settlement_v21", MODULE_PATH)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

class FakeResponse:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status
        self.ok = 200 <= status < 300
        self.text = ""
    def json(self):
        return self._payload

class SettlementV21Tests(unittest.TestCase):
    def test_missing_original_receipt_has_specific_failure_reason(self):
        base = {"status": "win", "market_group": "btts",
                "profit": 0.5, "match_result": {},
                "tip_payload": {"message_text": "Original", "match": "A vs B"}}
        with patch.object(mod, "TG_TOKEN", "TEST_BOT_TOKEN"), \
             patch.object(mod, "telegram_edit") as edit:
            self.assertFalse(mod.edit_original_tip(base))
            self.assertEqual(mod._LAST_EDIT_ERROR.get("last"),
                             "missing original telegram message id")
            edit.assert_not_called()
            has_id = {**base, "tip_payload":
                      {"telegram_msg_id": 44, "telegram_chat_id": "123",
                       "match": "A vs B"}}
            self.assertFalse(mod.edit_original_tip(has_id))
            self.assertEqual(mod._LAST_EDIT_ERROR.get("last"),
                             "missing preserved original text or caption")
            edit.assert_not_called()

    def test_original_only_mode_never_posts_new_telegram_result(self):
        with patch.dict(os.environ, {"SETTLEMENT_TG_ORIGINAL_EDIT_ONLY": "1"}), \
             patch.object(mod, "TG_TOKEN", "TEST_BOT_TOKEN"), \
             patch.object(mod.requests, "post") as send:
            self.assertFalse(mod.telegram_send("123", "Not a new post"))
            send.assert_not_called()

    def test_existing_photo_is_edited_as_caption_not_new_message(self):
        calls = []
        def edit(url, **kwargs):
            calls.append(url.rsplit("/", 1)[-1])
            if url.endswith("/editMessageText"):
                result = FakeResponse({"ok": False}, status=400)
                result.text = "Bad Request: there is no text in the message to edit"
                return result
            assert url.endswith("/editMessageCaption"), url
            assert "caption" in kwargs["json"]
            return FakeResponse({"ok": True, "result":{"message_id":44}}, status=200)
        with patch.dict(os.environ, {"SETTLEMENT_TG_EDIT_GAP_SEC": "0",
                                      "SETTLEMENT_TG_ORIGINAL_EDIT_ONLY": "1"}), \
             patch.object(mod, "TG_TOKEN", "TEST_BOT_TOKEN"), \
             patch.object(mod.requests, "post", side_effect=edit):
            self.assertTrue(mod.telegram_edit("123", 44, "Original tip\\n\\n⸻⸻ Match Summary ⸻⸻\\n✅ V"))
        self.assertEqual(calls, ["editMessageText", "editMessageCaption"])
        self.assertEqual(mod._LAST_EDIT_SURFACE.get("last"),"caption")

    def test_caption_edit_is_not_falsely_reported_as_changed_image_pixels(self):
        settlement={"settlement_id":"QA_RECORD","status":"win","raw":{}}
        mod._LAST_EDIT_SURFACE["last"]="caption"
        with patch.object(mod,"sb_patch",return_value=True) as saved:
            mod._save_tip_edit_receipt(settlement,True)
        raw=settlement["raw"]
        self.assertTrue(raw["telegram_edit_ok"])
        self.assertEqual(raw["telegram_edit_surface"],"caption")
        self.assertFalse(raw["telegram_image_result_verified"])
        self.assertNotIn("telegram_edit_error",raw)
        self.assertEqual(saved.call_args.args[0:3],
                         ("netrattler_settlements","settlement_id","QA_RECORD"))
        # Same tip may have a confirmed text edit. Neither type proves the
        # result text is actually part of the PHOTO's pixel layer.
        mod._LAST_EDIT_SURFACE["last"]="text"
        with patch.object(mod,"sb_patch",return_value=True):
            mod._save_tip_edit_receipt(settlement,True)
        self.assertEqual(settlement["raw"]["telegram_edit_surface"],"text")
        self.assertFalse(settlement["raw"]["telegram_image_result_verified"])

    def test_oversized_original_photo_caption_is_never_truncated_or_uploaded(self):
        original = "PREMIUM WETTE " + ("ORIGINAL-QUOTE-1.95 " * 65)
        settlement = "⸻⸻ Match Summary ⸻⸻\n✅ V"
        with self.assertRaisesRegex(ValueError, "cannot_fit_settlement_without_truncation"):
            mod._photo_caption_from_settled_text(original + "\n\n" + settlement)
        no_photo_text = FakeResponse({"ok": False}, status=400)
        no_photo_text.text = "Bad Request: there is no text in the message to edit"
        with patch.object(mod, "TG_TOKEN", "QA_ONLY"), \
             patch.dict(os.environ, {"SETTLEMENT_TG_EDIT_GAP_SEC": "0"}), \
             patch.object(mod.requests, "post", return_value=no_photo_text) as post:
            self.assertFalse(mod.telegram_edit("123", 42, original + "\n\n" + settlement))
            self.assertEqual(post.call_count, 1)
            self.assertIn("cannot_fit_settlement_without_truncation",
                          mod._LAST_EDIT_ERROR.get("last", ""))
            self.assertTrue(post.call_args.args[0].endswith("/editMessageText"))

    def test_normal_photo_caption_retains_original_without_shortening(self):
        original = "ORIGINAL PREMIUM QUOTE @2.05\nL5 4/5 L10 7/10 L15 12/15"
        summary = "⸻⸻ Match Summary ⸻⸻\n✅ V"
        value = mod._photo_caption_from_settled_text(original + "\n\n" + summary)
        self.assertTrue(value.startswith(original))
        self.assertIn("\n\n⸻⸻", value)
        self.assertIn("✅ V", value)

    def test_same_message_text_edit_never_truncates_original_tip(self):
        too_long = "ORIGINAL PREMIUM TIP " + ("REAL MARKET @1.95 " * 250)
        self.assertGreater(len(too_long), 4096)
        with patch.object(mod, "TG_TOKEN", "QA_TOKEN"), \
             patch.object(mod.requests, "post") as post:
            self.assertFalse(mod.telegram_edit("123", 55, too_long))
            post.assert_not_called()
        self.assertEqual(mod._LAST_EDIT_ERROR.get("last"),
                         "original_telegram_text_exceeds_4096_no_truncation")
        full_text = "Q" * 3950
        with patch.object(mod, "TG_TOKEN", "QA_TOKEN"), \
             patch.dict(os.environ, {"SETTLEMENT_TG_EDIT_GAP_SEC": "0"}), \
             patch.object(mod.requests, "post",
                          return_value=FakeResponse({"ok":True,"result":{"message_id":55}})) as post:
            self.assertTrue(mod.telegram_edit("123", 55, full_text))
            self.assertEqual(mod._LAST_EDIT_SURFACE.get("last"),"text")
            self.assertEqual(post.call_args.kwargs["json"]["text"], full_text)

    def test_telegram_edit_rejects_success_for_wrong_original_message(self):
        for result in ({"ok":True,"result":{"message_id":56}},
                       {"ok":True}, {"ok":False,"result":{"message_id":55}}):
            with self.subTest(result=result), \
                 patch.object(mod, "TG_TOKEN", "QA_TOKEN"), \
                 patch.dict(os.environ, {"SETTLEMENT_TG_EDIT_GAP_SEC":"0"}), \
                 patch.object(mod.requests, "post",
                              return_value=FakeResponse(result)) as post:
                self.assertFalse(mod.telegram_edit("123",55,"Exact original"))
                self.assertEqual(post.call_count,1)
                self.assertEqual(mod._LAST_EDIT_ERROR.get("last"),
                                 "telegram_edit_ack_unverified_original_message_id")

    def test_double_chance_routes_to_1x2_original_settlement(self):
        for choice in ("1X", "X2", "12"):
            self.assertEqual(mod.group_of({"market_group": "double_chance",
                                           "selection": choice}), "1x2")
            self.assertEqual(mod.group_of({"category": "double_chance",
                                           "tip": choice}), "1x2")
            self.assertEqual(mod.group_of({"market": f"Double Chance {choice}"}),
                             "1x2")

    def test_similarity_normalizes_club_tokens(self):
        self.assertGreaterEqual(mod.similarity("FC Bayern München", "Bayern Munich"), 0.5)

    def test_stable_settlement_id(self):
        tip = {"id": 12, "_table": "tips", "match_date": "2026-07-01"}
        self.assertEqual(mod.stable_settlement_id(tip), mod.stable_settlement_id(tip))

    def test_combo_is_one_tip(self):
        tip = {"id": 1, "_table": "tips", "market_group": "combo", "match_date": "2026-07-01",
               "match": "A vs B", "total_odds": 3.0, "stake": 0.5,
               "legs": [{"match": "A vs B", "market": "BTTS"}]}
        result = {"home_team": "A", "away_team": "B", "home_score": 1, "away_score": 1, "match_date": "2026-07-01"}
        settled = mod.settle_tip(tip, [result], [])
        self.assertEqual(settled["status"], "win")
        self.assertEqual(settled["leg_count"], 1)
        self.assertAlmostEqual(settled["profit"], 1.0)

    def test_builder_team_markets_settle_from_enriched_match_stats(self):
        result = {
            "home_team": "A", "away_team": "B", "home_score": 2, "away_score": 1,
            "match_date": "2026-07-01",
            "raw": {
                "home_corners": 7, "away_corners": 4,
                "home_cards": 2, "away_cards": 1,
                "home_shots": 15, "away_shots": 8,
                "home_sot": 6, "away_sot": 3,
                "home_score_ht": 1, "away_score_ht": 0,
            },
        }
        checks = [
            ({"match": "A vs B", "match_date": "2026-07-01", "player": "A", "market": "Team Corners 5+", "category": "team_corners", "line": 5}, "win"),
            ({"match": "A vs B", "match_date": "2026-07-01", "player": "Total", "market": "Match Corners 10+", "category": "match_corners", "line": 10}, "win"),
            ({"match": "A vs B", "match_date": "2026-07-01", "player": "Both Teams", "market": "Both Teams to Receive a Card", "category": "team_cards", "line": 1}, "win"),
            ({"match": "A vs B", "match_date": "2026-07-01", "player": "Total", "market": "Match SOT 8+", "category": "match_sot", "line": 8}, "win"),
            ({"match": "A vs B", "match_date": "2026-07-01", "player": "Total", "market": "2nd Half Goals 2+", "category": "half_goals_2nd", "line": 2}, "win"),
            ({"match": "A vs B", "match_date": "2026-07-01", "player": "1X", "market": "Double Chance 1X", "category": "double_chance", "line": 0.5}, "win"),
        ]
        for leg, expected in checks:
            with self.subTest(category=leg["category"]):
                status, _ = mod.settle_player_market(leg, [], result)
                self.assertEqual(status, expected)

    def test_multi_combo_summary_keeps_all_eleven_legs(self):
        settlement = {
            "status": "win", "market_group": "combo_multi", "profit": 2.0,
            "match_result": {},
            "legs_payload": [
                {"status": "win", "leg": {"market": f"Leg {i}"}, "reason": "ok"}
                for i in range(1, 12)
            ],
        }
        text = mod.format_direct_summary(settlement)
        self.assertIn("Leg 11", text)

    def test_sofascore_parser(self):
        payload = {"events": [{"status": {"type": "finished"}, "homeTeam": {"name": "A"}, "awayTeam": {"name": "B"},
                                "homeScore": {"current": 2, "period1": 1}, "awayScore": {"current": 1, "period1": 0}}]}
        with patch.object(mod, "RESULT_USE_SOFASCORE", True), \
             patch.object(mod.requests, "get", return_value=FakeResponse(payload)):
            rows = mod._sofascore_results("2026-07-01")
        self.assertEqual((rows[0]["home_score"], rows[0]["away_score"]), (2, 1))

    def test_same_post_success_edits_original_with_vx_result(self):
        settlement = {
            "tip_id": "t-success", "status": "win", "market_group": "btts",
            "profit": 0.8, "profit_units": 0.8, "reason": "BTTS getroffen",
            "tip_payload": {
                "market": "btts", "match": "A vs B",
                "telegram_chat_id": "123", "telegram_msg_id": 44,
                "message_text": "Original tip",
            },
            "match_result": {"home_score": 1, "away_score": 1, "raw": {}},
        }
        calls = []
        def fake_edit(chat_id, message_id, text):
            calls.append((str(chat_id), int(message_id), text))
            return True
        with patch.dict(os.environ, {"SETTLEMENT_ALLOW_SEPARATE_RESULT_UPDATE": "false"}), \
             patch.dict(mod.GROUPS, {"btts": "123"}), \
             patch.object(mod, "telegram_edit", side_effect=fake_edit), \
             patch.object(mod, "telegram", return_value=True) as send_mock:
            self.assertTrue(mod.edit_original_tip(settlement))
            send_mock.assert_not_called()
        self.assertEqual(calls[0][0:2], ("123", 44))
        self.assertIn("Original tip", calls[0][2])
        self.assertTrue("✅" in calls[0][2] or " V" in calls[0][2])

    def test_same_post_default_does_not_send_separate_result(self):
        settlement = {
            "tip_id": "t-1", "status": "win", "market_group": "btts",
            "profit": 0.8, "profit_units": 0.8, "reason": "BTTS getroffen",
            "tip_payload": {
                "market": "btts", "match": "A vs B",
                "telegram_chat_id": "123", "telegram_msg_id": 44,
                "message_text": "Original tip",
            },
            "match_result": {"home_score": 1, "away_score": 1, "raw": {}},
        }
        with patch.dict(os.environ, {"SETTLEMENT_ALLOW_SEPARATE_RESULT_UPDATE": "false"}), \
             patch.dict(mod.GROUPS, {"btts": "123"}), \
             patch.object(mod, "telegram_edit", return_value=False), \
             patch.object(mod, "telegram", return_value=True) as send_mock:
            self.assertFalse(mod.edit_original_tip(settlement))
            send_mock.assert_not_called()

    def test_recovered_summary_preserves_scores_from_json_text(self):
        import json
        row = {
            "status": "loss", "market_group": "over25", "profit": -1.0,
            "match_result": json.dumps({
                "home_score": 1, "away_score": 0,
                "raw": {"home_score_ht": 0, "away_score_ht": 0},
            }),
        }
        summary = mod.format_direct_summary(row)
        self.assertIn("Full-Time Score: <b>1-0</b>", summary)
        self.assertIn("Half-Time Score: <b>0-0</b>", summary)
        self.assertIn("❌ X", summary)

    def test_rate_limited_edit_waits_for_telegram_and_retries(self):
        throttled = FakeResponse({"parameters": {"retry_after": 4}}, status=429)
        success = FakeResponse({"ok": True, "result":{"message_id":55}})
        with patch.object(mod, "TG_TOKEN", "test-token"), \
             patch.dict(os.environ, {"SETTLEMENT_TG_EDIT_GAP_SEC": "0"}), \
             patch.object(mod.requests, "post", side_effect=[throttled, success]) as post, \
             patch.object(mod.time, "sleep") as sleep:
            self.assertTrue(mod.telegram_edit("-1001", 55, "Original + ✅ V"))
        self.assertEqual(post.call_count, 2)
        sleep.assert_any_call(5)

    def test_idempotent_original_edit_counts_not_modified_as_success(self):
        unchanged = FakeResponse({}, status=400)
        unchanged.text = '{"description":"Bad Request: message is not modified"}'
        with patch.object(mod, "TG_TOKEN", "test-token"), \
             patch.dict(os.environ, {"SETTLEMENT_TG_EDIT_GAP_SEC": "0"}), \
             patch.object(mod.requests, "post", return_value=unchanged):
            self.assertTrue(mod.telegram_edit("-1001", 55, "Already settled"))

    def test_recover_recent_settled_originals_not_only_newly_closed(self):
        def old(tid, raw=None, mid=44):
            return {
                "settlement_id": tid, "status": "win", "market_group": "over25",
                "tip_date": mod.TODAY_S, "settled_at": mod.NOW.isoformat(),
                "raw": raw or {"result_source": "test"},
                "profit": 1.0, "reason": "Over 2.5",
                "tip_payload": {
                    "match": "A vs B", "message_text": "Original Tip",
                    "telegram_chat_id": "123", "telegram_msg_id": mid,
                },
            }
        needs_replay = old("retry-me")
        already_edited = old("done", {"telegram_edit_ok": True})
        no_message = old("no-message", mid=None)
        fresh = old("fresh")
        patch_log = []
        with patch.dict(os.environ, {"SETTLEMENT_TG_REPLAY_MAX": "10"}), \
             patch.object(mod, "edit_original_tip", return_value=True) as edit, \
             patch.object(mod, "sb_patch", side_effect=lambda *args: patch_log.append(args) or True):
            successes, attempted = mod.retry_unedited_originals(
                [needs_replay, already_edited, no_message, fresh], [fresh])
        self.assertEqual((successes, attempted), (1, 1))
        self.assertEqual(edit.call_count, 1)
        self.assertTrue(needs_replay["raw"]["telegram_edit_ok"])
        self.assertEqual(needs_replay["raw"]["telegram_edit_attempts"], 1)
        self.assertEqual(needs_replay["raw"]["result_source"], "test")
        self.assertEqual(len(patch_log), 1)

    def test_failed_edit_is_retryable_and_attempt_count_is_durable(self):
        row = {
            "settlement_id": "failed", "status": "loss", "market_group": "btts",
            "tip_date": mod.TODAY_S, "settled_at": mod.NOW.isoformat(),
            "raw": {"telegram_edit_attempts": 2},
            "tip_payload": {
                "match": "A vs B", "message_text": "Original",
                "telegram_chat_id": "123", "telegram_msg_id": 55,
            },
        }
        with patch.object(mod, "edit_original_tip", return_value=False), \
             patch.object(mod, "sb_patch", return_value=True):
            self.assertEqual(mod.retry_unedited_originals([row], []), (0, 1))
        self.assertEqual(row["raw"]["telegram_edit_attempts"], 3)
        self.assertFalse(row["raw"].get("telegram_edit_ok"))

    def test_disabled_bot_token_exhaustion_gets_only_two_safe_retries(self):
        base = {
            "settlement_id": "legacy-no-token",
            "status": "loss", "market_group": "btts",
            "tip_date": mod.TODAY_S, "settled_at": mod.NOW.isoformat(),
            "tip_payload": {"match": "A vs B", "message_text": "Original",
                            "telegram_chat_id": "123", "telegram_msg_id": 55},
            "raw": {"telegram_edit_attempts": 4,
                    "telegram_edit_error": "missing Telegram token/chat/message id"},
        }
        with patch.object(mod, "TG_TOKEN", "TEST_BOT_TOKEN"), \
             patch.object(mod, "edit_original_tip", return_value=True) as edit, \
             patch.object(mod, "sb_patch", return_value=True):
            self.assertEqual(mod.retry_unedited_originals([base], []), (1, 1))
            edit.assert_called_once()
        self.assertTrue(base["raw"]["telegram_edit_ok"])
        base["raw"] = {"telegram_edit_attempts": 6,
                       "telegram_edit_error": "missing Telegram token/chat/message id"}
        with patch.object(mod, "TG_TOKEN", "TEST_BOT_TOKEN"), \
             patch.object(mod, "edit_original_tip") as edit:
            self.assertEqual(mod.retry_unedited_originals([base], []), (0, 0))
            edit.assert_not_called()
        base["raw"] = {"telegram_edit_attempts": 4,
                       "telegram_edit_error": "400 message to edit not found"}
        with patch.object(mod, "TG_TOKEN", "TEST_BOT_TOKEN"), \
             patch.object(mod, "edit_original_tip") as edit:
            self.assertEqual(mod.retry_unedited_originals([base], []), (0, 0))
            edit.assert_not_called()

    @staticmethod
    def _legacy_prop_builder(*, estimated=False, sent=True, message_id="321"):
        legs = [
            {"player": "Player A", "team": "A", "match": "A vs B",
             "league": "Test", "market": "1+ shots", "category": "shots",
             "line": 1, "odds": 1.72, "probability": 0.7, "source": "pinnacle"},
            {"player": "Player B", "team": "B", "match": "A vs B",
             "league": "Test", "market": "1+ SOT", "category": "sot",
             "line": 1, "odds": 1.75, "probability": 0.7, "source": "pinnacle"},
        ]
        return {
            "source": "NETRATTLER_BUILDER_ENGINE", "telegram_sent": sent,
            "telegram_msg_id": message_id,
            "builder_id": "old-master-builder",
            "style": "PLAYER PROP BUILDER", "variant": "2L",
            "market_group": "builder", "match_date": mod.TODAY_S,
            "estimated_odds": estimated, "total_odds": 0 if estimated else 3.01,
            "stake": 0 if estimated else 0.5,
            "leg_count": len(legs), "legs": legs,
        }

    def test_legacy_master_builder_text_can_be_recovered_with_real_legs(self):
        original = mod.recover_legacy_builder_text(self._legacy_prop_builder())
        self.assertIn("Player A", original)
        self.assertIn("Player B", original)
        self.assertIn("live beim Bookmaker prüfen", original)
        self.assertNotIn("Gesamt-Quote: <b>3.01", original)
        self.assertIn("\n", original)

    def test_cross_match_builder_retains_observed_combined_quote(self):
        payload = self._legacy_prop_builder()
        payload["legs"][1]["match"] = "C vs D"
        original = mod.recover_legacy_builder_text(payload)
        self.assertIn("Player A", original)
        self.assertIn("Player B", original)
        self.assertIn("3.01", original)

    def test_legacy_same_game_builder_does_not_invent_combo_price(self):
        original = mod.recover_legacy_builder_text(self._legacy_prop_builder(estimated=True))
        self.assertIn("Player A", original)
        self.assertIn("live beim Bookmaker prüfen", original)
        self.assertNotIn("0.00", original)
        self.assertNotIn("Gesamt-Quote: <b>3.01", original)
        self.assertIn("\n", original)

    def test_unsent_or_unverified_legacy_builder_is_not_reconstructed(self):
        self.assertEqual(mod.recover_legacy_builder_text(self._legacy_prop_builder(sent=False)), "")
        self.assertEqual(mod.recover_legacy_builder_text(self._legacy_prop_builder(message_id="")), "")
        missing_leg = self._legacy_prop_builder()
        missing_leg["legs"][0].pop("source")
        self.assertEqual(mod.recover_legacy_builder_text(missing_leg), "")

    def test_legacy_builder_original_message_is_edited_with_result(self):
        payload = self._legacy_prop_builder()
        settlement = {
            "tip_id": payload["builder_id"], "status": "loss",
            "market_group": "builder", "profit": -0.5,
            "tip_payload": payload, "reason": "1 Leg verloren",
            "match_result": {"home_score": 1, "away_score": 0},
            "legs_payload": [
                {"status": "win", "leg": payload["legs"][0], "reason": "getroffen"},
                {"status": "loss", "leg": payload["legs"][1], "reason": "verfehlt"},
            ],
        }
        edits = []
        with patch.dict(mod.GROUPS, {"builder": "-100123"}), \
             patch.object(mod, "telegram_edit", side_effect=lambda *args: edits.append(args) or True), \
             patch.object(mod, "telegram") as send:
            self.assertTrue(mod.edit_original_tip(settlement))
        send.assert_not_called()
        self.assertEqual(edits[0][:2], ("-100123", "321"))
        self.assertIn("Player A", edits[0][2])
        self.assertIn("Player B", edits[0][2])
        self.assertIn("Leg-Auswertung", edits[0][2])
        self.assertIn("❌ X", edits[0][2])

    def test_legacy_builder_recovery_is_eligible_on_later_run(self):
        payload = self._legacy_prop_builder()
        old = {
            "settlement_id": "old-legacy-builder", "status": "win",
            "market_group": "builder", "tip_date": mod.TODAY_S,
            "settled_at": mod.NOW.isoformat(), "profit": 0.5,
            "tip_payload": payload, "raw": {},
        }
        with patch.object(mod, "BUILDER_RESULT_IN_TIP", True), \
             patch.object(mod, "edit_original_tip", return_value=True) as edit, \
             patch.object(mod, "sb_patch", return_value=True):
            self.assertEqual(mod.retry_unedited_originals([old], []), (1, 1))
        edit.assert_called_once()
        self.assertTrue(old["raw"]["telegram_edit_ok"])

    def test_recent_player_game_log_is_used_for_builder_settlement(self):
        tip = {
            "market_group": "builder", "match_date": mod.TODAY_S,
            "legs": [{"player": "Player A", "match": "A vs B",
                      "market": "1+ shots", "category": "shots", "line": 1}],
        }
        real_row = {
            "match_date": mod.TODAY_S, "player_name": "Player A",
            "home_team": "A", "away_team": "B", "shots": 2,
            "minutes": 90, "source": "confirmed-game-log",
        }
        queried = []
        def table_rows(table, params, **_kwargs):
            queried.append(table)
            return [dict(real_row)] if table == "player_game_log" else []
        with patch.object(mod, "sb_get_paged", side_effect=table_rows):
            rows = mod.load_player_stats([tip])
        self.assertIn("player_game_log", queried)
        self.assertEqual(len(rows), 1)
        leg = dict(tip["legs"][0], match_date=mod.TODAY_S)
        self.assertEqual(mod.settle_player_market(leg, rows, None)[0], "win")

    def test_player_stats_missing_metric_must_not_be_scored_zero(self):
        leg = {
            "match_date": mod.TODAY_S, "match": "A vs B",
            "player": "Player A", "market": "Shots 1+",
            "category": "shots", "line": 1,
        }
        missing = {
            "match_date": mod.TODAY_S, "player_name": "Player A",
            "home_team": "A", "away_team": "B", "sot": 2, "shots": None,
            "minutes": 80,
        }
        self.assertEqual(mod.settle_player_market(leg, [missing], None)[0], "pending")
        missing["shots"] = 0
        self.assertEqual(mod.settle_player_market(leg, [missing], None)[0], "loss")
        missing["minutes"] = 0
        self.assertEqual(mod.settle_player_market(leg, [missing], None)[0], "pending")

    def test_player_stats_require_exact_fixture_or_verifiable_match(self):
        leg = {
            "match_date": mod.TODAY_S, "match": "A vs B",
            "player": "Player A", "market": "Shots 1+",
            "category": "shots", "line": 1,
        }
        unverifiable = {
            "match_date": mod.TODAY_S, "player_name": "Player A",
            "shots": 2, "minutes": 90,
        }
        self.assertIsNone(mod.find_player_stat(leg, [unverifiable]))
        wrong_fixture = dict(unverifiable, home_team="C", away_team="D")
        self.assertIsNone(mod.find_player_stat(leg, [wrong_fixture]))

    def test_score_assist_needs_both_stats_to_declare_loss(self):
        leg = {
            "match_date": mod.TODAY_S, "match": "A vs B",
            "player": "Player A", "category": "score_assist",
            "market": "Goal or assist 1+", "line": 1,
        }
        row = {
            "match_date": mod.TODAY_S, "player_name": "Player A",
            "home_team": "A", "away_team": "B", "minutes": 90,
            "goals": 0, "assists": None,
        }
        self.assertEqual(mod.settle_player_market(leg, [row], None)[0], "pending")
        row["goals"] = 1
        self.assertEqual(mod.settle_player_market(leg, [row], None)[0], "win")
        row["goals"], row["assists"] = 0, 0
        self.assertEqual(mod.settle_player_market(leg, [row], None)[0], "loss")

    def test_unpriced_same_game_builder_has_leg_result_but_no_fake_stake_or_roi(self):
        date = mod.TODAY_S
        tip = {
            "builder_id": "no-quoted-sgp", "market_group": "builder",
            "match_date": date, "match": "A vs B", "estimated_odds": True,
            "total_odds": 0, "stake": 0,
            "legs": [
                {"match_date": date, "match": "A vs B", "player": "Player A",
                 "market": "Shots 1+", "category": "shots", "line": 1},
                {"match_date": date, "match": "A vs B", "player": "Player B",
                 "market": "Shots 1+", "category": "shots", "line": 1},
            ],
        }
        stats = [
            {"match_date": date, "home_team": "A", "away_team": "B",
             "player_name": "Player A", "shots": 0, "minutes": 90},
            {"match_date": date, "home_team": "A", "away_team": "B",
             "player_name": "Player B", "shots": 2, "minutes": 90},
        ]
        settled = mod.settle_tip(tip, [], stats)
        self.assertEqual(settled["status"], "loss")
        self.assertEqual([leg["status"] for leg in settled["legs_payload"]], ["loss", "win"])
        self.assertEqual(settled["stake"], 0.0)
        self.assertIsNone(settled["profit"])
        self.assertIn("nicht verfügbar", mod.format_direct_summary(settled))
        report = mod.format_settlement(settled)
        self.assertIn("BUILDER", report)
        self.assertNotIn("Profit: n/a", report)
        self.assertIn("Nicht im ROI", report)
        perf = mod.summary([settled], "builder", "today")
        self.assertEqual(perf["bets"], 1)
        self.assertEqual(perf["stake"], 0)
        self.assertEqual(perf["profit"], 0)

    def test_only_confirmed_sent_builders_are_loaded_as_tips(self):
        base = {"market_group": "builder", "match_date": mod.TODAY_S,
                "status": "pending", "legs": [{"player": "A", "match": "A vs B"}]}
        rows = [
            dict(base, builder_id="actual", telegram_sent=True,
                 telegram_msg_id="1234"),
            dict(base, builder_id="dryrun", telegram_sent=False,
                 telegram_msg_id=""),
            dict(base, builder_id="no-receipt", telegram_sent=True,
                 telegram_msg_id=""),
        ]
        with patch.object(mod, "TIP_TABLES", ["netrattler_builder_picks"]), \
             patch.object(mod, "sb_get_paged", return_value=rows):
            received = mod.load_tips()
        self.assertEqual([r["builder_id"] for r in received], ["actual"])

    def test_historical_unsent_builders_do_not_distort_roi(self):
        base = {"source_table": "netrattler_builder_picks",
                "market_group": "builder", "status": "loss",
                "tip_date": mod.TODAY_S, "odds": 2.0,
                "stake": 1.0, "profit": -1.0}
        unsent = dict(base, settlement_id="skip", tip_id="skip",
                      tip_payload={"telegram_sent": False})
        sent = dict(base, settlement_id="count", tip_id="count",
                    tip_payload={"telegram_sent": True, "telegram_msg_id": "4567"})
        report = mod.summary([unsent, sent], "builder", "today")
        self.assertEqual(report["bets"], 1)
        self.assertEqual(report["losses"], 1)
        self.assertEqual(report["stake"], 1.0)

    def test_player_stats_combines_two_observed_source_tables(self):
        day = mod.TODAY_S
        tip = {"market_group": "builder", "match_date": day,
               "legs": [
                   {"match": "A vs B", "player": "Player A",
                    "category": "shots", "market": "Shots"},
                   {"match": "A vs B", "player": "Player B",
                    "category": "sot", "market": "SOT"},
               ]}
        records = {
            "player_match_stats": [{"player_name": "Player A", "shots": 2}],
            "player_game_log": [{"player_name": "Player B", "sot": 1}],
        }
        def get_rows(table, params, **_kwargs):
            return [dict(r, match_date=day, home_team="A", away_team="B")
                    for r in records.get(table, [])]
        with patch.object(mod, "sb_get_paged", side_effect=get_rows):
            values = mod.load_player_stats([tip])
        self.assertEqual({r["player_name"] for r in values}, {"Player A", "Player B"})

    def test_cross_match_legs_do_not_borrow_other_fixtures_score(self):
        day = mod.TODAY_S
        tip = {
            "market_group": "builder", "match_date": day,
            "match": "A vs B", "builder_id": "cross-123",
            "total_odds": 2.5, "stake": 1.0,
            "legs": [
                {"market": "BTTS", "category": "btts",
                 "match": "A vs B", "match_date": day},
                {"market": "BTTS", "category": "btts",
                 "match": "C vs D", "match_date": day},
            ],
        }
        actual = {"home_team": "A", "away_team": "B",
                  "home_score": 2, "away_score": 1,
                  "match_date": day}
        settled = mod.settle_tip(tip, [actual], [])
        self.assertEqual(settled["status"], "pending")
        self.assertEqual([r["status"] for r in settled["legs_payload"]],
                         ["win", "pending"])

    def test_photo_tip_edit_uses_caption_in_same_message(self):
        original = "⚽ <b>A vs B</b>\n\n⸻⸻ <b>Builder Summary</b> ⸻⸻\n"
        original += "❌ Miss  ❌ X\nLeg-Auswertung:\n" + "\n".join(
            f"❌ Player {i} SOT — verified result" for i in range(1, 12))
        not_text = FakeResponse({}, status=400)
        not_text.text = '{"description":"Bad Request: there is no text in the message to edit"}'
        ok = FakeResponse({"ok": True, "result":{"message_id":8765}}, status=200)
        with patch.object(mod, "TG_TOKEN", "test-token"), \
             patch.dict(os.environ, {"SETTLEMENT_TG_EDIT_GAP_SEC": "0"}), \
             patch.object(mod.requests, "post", side_effect=[not_text, ok]) as post:
            self.assertTrue(mod.telegram_edit("-100321", 8765, original))
        self.assertEqual(post.call_count, 2)
        self.assertIn("/editMessageText", post.call_args_list[0].args[0])
        self.assertIn("/editMessageCaption", post.call_args_list[1].args[0])
        caption = post.call_args_list[1].kwargs["json"]["caption"]
        self.assertLessEqual(len(caption), 1024)
        self.assertIn("❌ X", caption)
        self.assertIn("Leg-Auswertung:", caption)
        self.assertNotIn("<b>", caption)

    def test_espn_parser(self):
        payload = {"events": [{"competitions": [{"status": {"type": {"completed": True, "state": "post"}}, "competitors": [
            {"homeAway": "home", "score": "3", "team": {"displayName": "Home"}},
            {"homeAway": "away", "score": "0", "team": {"displayName": "Away"}}]}]}]}
        with patch.object(mod.requests, "get", return_value=FakeResponse(payload)):
            rows = mod._espn_results("2026-07-01")
        self.assertEqual(rows[0]["_result_table"], "ESPN")
        self.assertEqual(rows[0]["home_score"], 3)

    @staticmethod
    def _oldb_fixture(**changes):
        return {
            "matchID": 81234, "matchDateTime": "2026-07-01T15:00:00",
            "matchIsFinished": True,
            "team1": {"teamId": 1, "teamName": "A"},
            "team2": {"teamId": 2, "teamName": "B"},
            "matchResults": [{"resultTypeID": 2, "pointsTeam1": 1, "pointsTeam2": 2}],
            **changes,
        }

    def _oldb_rows(self, payload):
        with patch.object(mod, "RESULT_USE_OPENLIGADB", True), \
             patch.object(mod.requests, "get", return_value=FakeResponse(payload)) as get:
            rows = mod._openligadb_results("2026-07-01")
        get.assert_called_once()
        return rows

    def test_openligadb_parser(self):
        fixture = self._oldb_fixture(matchResults=[
            {"resultTypeID": 2, "pointsTeam1": 1, "pointsTeam2": 2},
            {"resultTypeID": 1, "pointsTeam1": 0, "pointsTeam2": 0},
        ])
        rows = self._oldb_rows([fixture])
        self.assertEqual((rows[0]["home_score"], rows[0]["away_score"]), (1, 2))
        self.assertEqual(rows[0]["_result_table"], "OpenLigaDB")
        self.assertEqual(rows[0]["raw"]["matchID"], 81234)
        self.assertEqual(rows[0]["match_date"], "2026-07-01")

    def test_openligadb_requires_unique_regulation_result(self):
        ht = {"resultTypeID": 1, "pointsTeam1": 0, "pointsTeam2": 0}
        ft = {"resultTypeID": 2, "pointsTeam1": 1, "pointsTeam2": 2}
        for results in ([ht], [{**ht, "resultName": "Endergebnis"}], [ft, dict(ft)],
                        [{**ft, "resultTypeID": "2"}], [None, ft], {}, [],
                        [ft, {**ft, "resultTypeID": 3}], [ft, {"pointsTeam1": 3, "pointsTeam2": 2}],
                        [{**ft, "resultName": "Halbzeit"}],
                        [{**ft, "resultName": "Endergebnis nach Verlängerung"}],
                        [{**ft, "resultName": "nach Elfmeterschießen"}]):
            with self.subTest(results=results):
                self.assertEqual(self._oldb_rows([self._oldb_fixture(matchResults=results)]), [])

    def test_openligadb_authoritative_result_kind(self):
        after90 = {"resultTypeID": 3, "resultTypeKind": "After90Minutes",
                   "pointsTeam1": 0, "pointsTeam2": 0}
        penalties = {"resultTypeID": 2, "resultTypeKind": "AfterPenalties",
                     "pointsTeam1": 4, "pointsTeam2": 3}
        rows = self._oldb_rows([self._oldb_fixture(matchResults=[penalties, after90])])
        self.assertEqual((rows[0]["home_score"], rows[0]["away_score"]), (0, 0))
        extra_time = {**penalties, "resultTypeKind": "AfterExtraTime"}
        for results in ([penalties], [extra_time], [{**penalties, "resultTypeKind": "Unknown"}],
                        [penalties, after90, dict(after90)],
                        [penalties, {"resultTypeID": 2, "pointsTeam1": 3, "pointsTeam2": 1}]):
            with self.subTest(results=results):
                self.assertEqual(self._oldb_rows([self._oldb_fixture(matchResults=results)]), [])

    def test_openligadb_requires_exact_finished_fixture(self):
        for changes in (
            {"matchIsFinished": False}, {"matchIsFinished": "true"}, {"matchIsFinished": 1},
            {"matchID": None}, {"matchID": True}, {"matchID": "81234"},
            {"matchDateTime": "2026-07-02T15:00:00"}, {"matchDateTime": "2026-07-01"},
            {"team1": {"teamName": "A"}}, {"team2": {"teamId": 1, "teamName": "B"}},
            {"team2": {"teamId": 2, "teamName": " "}},
        ):
            with self.subTest(changes=changes):
                self.assertEqual(self._oldb_rows([self._oldb_fixture(**changes)]), [])

    def test_openligadb_rejects_invalid_scores_and_duplicate_fixtures(self):
        for value in (None, True, False, -1, 1.5, "1"):
            with self.subTest(value=value):
                fixture = self._oldb_fixture(matchResults=[
                    {"resultTypeID": 2, "pointsTeam1": value, "pointsTeam2": 0},
                ])
                self.assertEqual(self._oldb_rows([fixture]), [])
        duplicate = self._oldb_fixture(matchIsFinished=False)
        independent = self._oldb_fixture(matchID=81235)
        for payload in ([self._oldb_fixture(), duplicate, independent],
                        [duplicate, self._oldb_fixture(), independent]):
            self.assertEqual([r["raw"]["matchID"] for r in self._oldb_rows(payload)], [81235])

    def test_settlement_push_only_runs_no_secret_regressions(self):
        # The workflow has no PyYAML dependency. Inspect its fixed indentation
        # and step boundaries without executing any workflow or network call.
        import re
        path = MODULE_PATH.parent / ".github/workflows/netrattler_settlement_v16_final.yml"
        workflow = path.read_text(encoding="utf-8")
        steps_body, global_env = workflow.split("\n# Route player tables", 1)
        self.assertNotIn("secrets.", global_env)
        self.assertIn('branches: [main]', steps_body)
        self.assertIn('cron: "20 13 * * *"', steps_body)
        self.assertIn('cron: "20 23 * * *"', steps_body)
        steps = re.split(r"(?m)^      - ", steps_body)[1:]
        production_commands = {
            "netrattler_pending_result_backfill.py",
            "netrattler_espn_ht_backfill.py",
            "netrattler_settlement_runner.py",
            "netrattler_stale_pending_void.py",
            "netrattler_clv.py",
            "netrattler_learning_engine.py",
            "netrattler_autolearn_v36.py --train",
        }
        found = set()
        for step in steps:
            command = re.search(r"(?m)^        run: python (.+)$", step)
            if command and command.group(1) in production_commands:
                found.add(command.group(1))
                mode = "always()" if command.group(1) in {
                    "netrattler_stale_pending_void.py", "netrattler_clv.py",
                } else "success()"
                expected = ("        if: ${{ " + mode +
                            " && github.ref == 'refs/heads/main' && "
                            "(github.event_name == 'schedule' || github.event_name == 'workflow_dispatch') }}")
                self.assertIn(expected, step.splitlines())
                self.assertIn("secrets.V2_SUPABASE_URL", step)
                self.assertIn("secrets.V2_SUPABASE_SERVICE_KEY", step)
            else:
                self.assertNotIn("secrets.", step)
                self.assertNotIn("github.event_name", step)
        self.assertEqual(found, production_commands)
        self.assertIn("python test_netrattler_settlement_v21.py", steps_body)

    def test_repeat_upsert_preserves_original_edit_receipt(self):
        old = {
            "settlement_id": "same", "tip_id": "t-1", "status": "win",
            "telegram_msg_id": 45, "telegram_chat_id": "-100",
            "raw": {"telegram_edit_ok": True, "telegram_edit_attempts": 2,
                    "telegram_edited_at": "2026-10-23T10:00:00Z",
                    "result_source": "old"},
        }
        new = {
            "settlement_id": "same", "tip_id": "t-1", "status": "win",
            "telegram_msg_id": 45, "telegram_chat_id": "-100",
            "raw": {"result_source": "new", "strict_match": True},
        }
        self.assertEqual(mod.preserve_telegram_edit_receipts([new], [old]), 1)
        self.assertTrue(new["raw"]["telegram_edit_ok"])
        self.assertEqual(new["raw"]["telegram_edit_attempts"], 2)
        self.assertEqual(new["raw"]["result_source"], "new")
        self.assertEqual(old["raw"]["result_source"], "old")

    def test_repeat_upsert_preserves_image_proof_without_elevating_caption(self):
        base = {"settlement_id": "image-test", "tip_id": "same-tip",
                "status": "win", "telegram_msg_id": 45, "telegram_chat_id": "-100"}
        for surface, verified in (("image", True), ("caption", False),
                                  ("already_unchanged", False)):
            with self.subTest(surface=surface):
                old = dict(base, raw={"telegram_edit_ok": True,
                                     "telegram_edit_surface": surface,
                                     "telegram_image_result_verified": verified})
                new = dict(base, raw={"result_source": "fixture-regression"})
                self.assertEqual(mod.preserve_telegram_edit_receipts([new], [old]), 1)
                self.assertEqual(new["raw"]["telegram_edit_surface"], surface)
                self.assertIs(new["raw"]["telegram_image_result_verified"], verified)
                for change in ({"telegram_msg_id": 46}, {"reason": "changed outcome evidence"}):
                    moved = dict(base, raw={}, **change)
                    self.assertEqual(mod.preserve_telegram_edit_receipts([moved], [old]), 0)
                    self.assertNotIn("telegram_image_result_verified", moved["raw"])

    def test_failed_edit_retry_budget_survives_repeat_upsert(self):
        old = {
            "settlement_id": "retry", "tip_id": "t-2", "status": "loss",
            "telegram_msg_id": 88, "telegram_chat_id": "-100",
            "raw": {"telegram_edit_attempts": 4, "telegram_edit_error": "HTTP 400"},
        }
        new = dict(old, raw={"result_source": "new"})
        self.assertEqual(mod.preserve_telegram_edit_receipts([new], [old]), 1)
        self.assertEqual(new["raw"]["telegram_edit_attempts"], 4)
        self.assertEqual(new["raw"]["telegram_edit_error"], "HTTP 400")

    def test_receipt_not_carried_to_changed_tip_status_or_message(self):
        old = {
            "settlement_id": "same", "tip_id": "t-3", "status": "win",
            "telegram_msg_id": 45, "telegram_chat_id": "-100",
            "raw": {"telegram_edit_ok": True},
        }
        for changed in (
            {"status": "loss"}, {"status": "pending"}, {"status": "void"},
            {"tip_id": "another"}, {"telegram_msg_id": 46},
            {"telegram_chat_id": "-101"},
        ):
            new = dict(old, raw={"result_source": "new"}, **changed)
            self.assertEqual(mod.preserve_telegram_edit_receipts([new], [old]), 0)
            self.assertNotIn("telegram_edit_ok", new["raw"])

    def test_invalid_odds_void_is_not_reopened(self):
        rows = [{
            "status": "void", "reason": "unplausible odds 9.0",
            "tip_id": "bad-odds", "settlement_id": "s-bad-odds",
            "source_table": "tips", "tip_payload": {"id": 42},
        }]
        with patch.object(mod, "sb_patch_in") as patched_write:
            self.assertEqual(mod.repair_legacy_false_voids(rows), 0)
            patched_write.assert_not_called()
        self.assertEqual(rows[0]["status"], "void")
        self.assertTrue(mod._genuine_void_reason("unplausible odds 6.25"))

    def test_missing_stats_legacy_void_can_still_reopen(self):
        rows = [{
            "status": "void", "reason": "Score fehlt",
            "tip_id": "missing-stats", "settlement_id": "s-missing-stats",
            "source_table": "tips", "tip_payload": {"id": 43},
        }]
        with patch.object(mod, "sb_patch_in", return_value=1) as patched_write:
            self.assertEqual(mod.repair_legacy_false_voids(rows), 1)
            self.assertEqual(patched_write.call_count, 2)
        self.assertEqual(rows[0]["status"], "pending")


    def test_missing_opponent_roster_must_not_void_player(self):
        # Regression: 15 Fiorentina players but no Atalanta players were enough
        # to mark an Atalanta leg VOID in the 2026-10-29 settlement.
        day = "2026-10-29"
        leg = {"match": "Fiorentina vs Atalanta", "match_date": day,
               "player": "Gianluca Scamacca", "category": "fouls",
               "market": "Gianluca Scamacca 1+ Fouls", "line": 1}
        fixture_row = {"match_date": day, "home_team": "Fiorentina",
                       "away_team": "Atalanta", "team": "Fiorentina",
                       "player_name": "Unrelated Player"}
        with patch.object(mod, "_TEAM_ROW_COUNTS",
                          {day: {"Fiorentina": {f"home{i}" for i in range(15)}}}):
            self.assertFalse(mod._match_covered_player_absent(leg, [fixture_row]))
            status, reason = mod.settle_player_market(leg, [fixture_row], None)
            self.assertEqual(status, "pending")
            self.assertIn("fehlen", reason)

    def test_absent_player_requires_exact_fixture_and_both_rosters(self):
        day = "2026-10-29"
        leg = {"match": "Benfica vs Gil Vicente", "match_date": day,
               "player": "Leandro Barreiro", "category": "fouls",
               "market": "Leandro Barreiro 1+ Fouls", "line": 1}
        rosters = {day: {"Benfica": {f"benfica{i}" for i in range(15)},
                         "Gil Vicente": {f"gil{i}" for i in range(15)}}}
        correct = {"match_date": day, "home_team": "Benfica",
                   "away_team": "Gil Vicente", "team": "Benfica",
                   "player_name": "Other Player"}
        unrelated = dict(correct, away_team="Porto")
        with patch.object(mod, "_TEAM_ROW_COUNTS", rosters):
            self.assertFalse(mod._match_covered_player_absent(leg, []))
            self.assertFalse(mod._match_covered_player_absent(leg, [unrelated]))
            self.assertTrue(mod._match_covered_player_absent(leg, [correct]))
            rosters[day]["Gil Vicente"].add(mod.norm("Leandro Barreiro"))
            self.assertFalse(mod._match_covered_player_absent(leg, [correct]))

if __name__ == "__main__":
    unittest.main()


class NoTextUnderTipTests(unittest.TestCase):
    def test_default_adds_no_summary_text(self):
        import netrattler_settlement_v16_final as S
        old = os.environ.pop("SETTLEMENT_TG_TEXT_SUMMARY", None)
        try:
            self.assertFalse(S._text_summary_enabled())
        finally:
            if old is not None:
                os.environ["SETTLEMENT_TG_TEXT_SUMMARY"] = old
