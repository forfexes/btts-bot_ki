"""Real approved renders, intercepted outbound Telegram requests: no live sends."""
import json
from io import BytesIO
from unittest.mock import Mock, patch

import pytest
from PIL import Image

import netrattler_one_x_two_card as layout
import netrattler_premium_telegram_adapter as adapter
import netrattler_stats_match_cards as cards
from netrattler_telegram_safe_zone import has_artwork_handle, assert_safe_margin
from test_netrattler_stadium_portrait import _crest_bytes, _sample


@pytest.mark.parametrize("market,selection", [("btts", "YES"), ("over25", "OVER 2.5"), ("1x2", "1")])
def test_image_handle_is_not_a_second_caption(market, selection, monkeypatch):
    monkeypatch.setenv("NETRATTLER_ORIGINAL_ONLY", "1")
    day = "2099-12-09"
    tip = {**_sample(), "selection": selection, "tip_eligible": True,
           "commence_time": f"{day}T10:00:00Z"}
    entries = [(market, tip)]
    with patch.object(layout, "_text", wraps=layout._text) as text_calls:
        pending = adapter.render(entries, day, crest_provider=_crest_bytes)
        settled = adapter.render(entries, day, crest_provider=_crest_bytes,
                                 result={"marks": {"0": "win"}, "ft": "2-1"})
    assert has_artwork_handle(pending) and has_artwork_handle(settled)
    assert sum(c.args[2] == "@prophunter" for c in text_calls.call_args_list) == 2
    ok = Mock(ok=True, status_code=200)
    ok.json.return_value = {"ok": True, "result": {"message_id": 42}}
    with patch.object(cards.requests, "post", return_value=ok) as post:
        assert cards._send_photo("OFFLINE", "OFFLINE", "", pending, lambda _: None) == 42
        first = post.call_args.kwargs
        assert "caption" not in first["data"]
        assert_safe_margin(pending, first["files"]["photo"][1])
        assert cards._edit_photo("OFFLINE", "OFFLINE", 42, settled, lambda _: None,
                                 caption="@PropHunter")
        result = post.call_args.kwargs
        assert result["data"]["message_id"] == 42
        assert json.loads(result["data"]["media"])["caption"] == ""
        assert_safe_margin(settled, result["files"]["card"][1])


def test_caption_preserves_unbranded_default_and_real_text():
    image = BytesIO()
    Image.new("RGB", (600, 600)).save(image, "PNG")
    assert not has_artwork_handle(image.getvalue())
    assert cards._telegram_card_caption("") == "@prophunter"
    assert cards._telegram_card_caption("Ergebnis 2:1\n\n@prophunter", artwork_handle=True) == "Ergebnis 2:1"
    assert cards._telegram_card_caption("A" * 1024, artwork_handle=True) == "A" * 1024
    with pytest.raises(ValueError):
        cards._telegram_card_caption("A" * 1025, artwork_handle=True)
