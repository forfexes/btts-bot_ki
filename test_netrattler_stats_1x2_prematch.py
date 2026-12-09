"""No fresh Stats 1X2 photo after kick-off, including Telegram retries."""
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import netrattler_stats_match_cards as cards

KICKOFF = datetime(2026, 12, 8, 19, 0, tzinfo=timezone.utc)


def _candidate(**extra):
    return {
        "match": "Stevenage vs Gillingham", "tip": "1", "market": "1x2",
        "probability": 70, "odds": 1.82, "_source": "pinnacle",
        "_kickoff": KICKOFF.isoformat(), "quote_rechecked_at": (
            KICKOFF - timedelta(minutes=4)).isoformat(), **extra,
    }


def _response(status):
    response = MagicMock(ok=status == 200, status_code=status)
    response.json.return_value = (
        {"ok": True, "result": {"message_id": 77}} if status == 200
        else {"parameters": {"retry_after": 1}})
    return response


def _dispatch(tip, now, *, render=None, statuses=(200,), market="1x2"):
    clock = MagicMock(wraps=datetime)
    clock.now.side_effect = now
    with patch.dict(cards.os.environ, {"NETRATTLER_ORIGINAL_ONLY": "0",
            "NETRATTLER_BLOCK_OVERPAINTED_MASTERS": "0", "ENABLE_STATS_MATCH_CARDS": "1",
            "STATS_MATCH_CARDS_SEND_DELAY_SEC": "0", "SUPABASE_URL": ""},
            clear=False), patch.object(cards, "datetime", clock), \
         patch.object(cards, "_crest_cache_load"), patch.object(cards, "_crest_cache_save"), \
         patch.object(cards, "_badge_bytes"), patch.object(cards, "time") as delays, \
         patch.object(cards, "_existing_card_signatures", return_value=set()), \
         patch.object(cards, "render_card", side_effect=render, return_value=b"PNG"), \
         patch("netrattler_reviewed_h2h.attach", side_effect=lambda x: x), \
         patch.object(cards, "save_card") as save, \
         patch.object(cards.requests, "post", side_effect=[_response(x) for x in statuses]) as post:
        delays.time.return_value = 0
        result = cards.send_cards({market: [tip]}, "2026-12-08", "test", "stats", log=lambda *a: None)
    return result, post.call_count, save.call_count


def test_before_kickoff_posts_and_persists_confirmed_receipt():
    assert _dispatch(_candidate(), lambda _: KICKOFF - timedelta(seconds=1)) == (1, 1, 1)


def test_at_and_after_kickoff_do_not_even_attempt_telegram():
    for offset in (0, 1, 12 * 60):
        assert _dispatch(_candidate(), lambda _, s=offset: KICKOFF + timedelta(seconds=s)) == (0, 0, 0)


def test_post_kickoff_recheck_and_already_settled_candidate_cannot_publish():
    for bad in (_candidate(quote_rechecked_at="2026-12-08T19:04:22+00:00"),
                _candidate(result={"ft": "4-2", "marks": {"1x2": "win"}})):
        assert _dispatch(bad, lambda _: KICKOFF - timedelta(seconds=1)) == (0, 0, 0)


def test_unknown_naive_conflicting_kickoff_and_quote_fail_closed():
    for bad in (_candidate(_kickoff=None), _candidate(_kickoff="2026-12-08 19:00:00"),
                _candidate(commence_time="2026-12-08T19:30:00+00:00"),
                _candidate(quote_rechecked_at=None),
                _candidate(quote_rechecked_at="2026-12-08T18:56:00"),
                _candidate(quote_observed_at="2026-12-08T19:01:00+00:00")):
        assert _dispatch(bad, lambda _: KICKOFF - timedelta(seconds=1)) == (0, 0, 0)


def test_kickoff_during_render_or_retry_blocks_the_outbound_attempt():
    times = iter([KICKOFF - timedelta(seconds=1), KICKOFF])
    assert _dispatch(_candidate(), lambda _: next(times)) == (0, 0, 0)
    times = iter([KICKOFF - timedelta(seconds=2), KICKOFF - timedelta(seconds=1), KICKOFF])
    assert _dispatch(_candidate(), lambda _: next(times), statuses=(429, 200)) == (0, 1, 0)


def test_unrelated_stats_market_behavior_is_unchanged():
    assert _dispatch(_candidate(tip="YES", market="over25"),
                     lambda _: KICKOFF + timedelta(minutes=12), market="over25") == (1, 1, 1)
