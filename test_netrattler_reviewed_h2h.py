"""Reviewed H2H must reach first original-card send and survive scalar storage."""
import json
from datetime import datetime, timezone
from io import BytesIO
from unittest.mock import patch

from PIL import Image, ImageDraw
import netrattler_one_x_two_card as compact
import netrattler_reviewed_h2h as reviewed
import netrattler_stats_match_cards as cards
import netrattler_strict_delivery as gate


def _tip(**changes):
    return dict({"match":"Ascoli vs Juve Stabia", "league":"Italy - Serie B",
            "bookmaker":"Pinnacle", "oddsYes":1.79, "probability":59.27,
            "selection":"1", "tip":"1", "_kickoff":"2026-12-08T16:15:00+00:00"}, **changes)


def _crest(team):
    im = Image.new("RGBA", (100,100), (0,0,0,0))
    draw = ImageDraw.Draw(im)
    draw.polygon([(50,2),(97,48),(50,98),(2,48)], fill=(40,100,190,255))
    if team == "Juve Stabia":
        draw.rectangle((38,38,62,62),fill=(200,40,80,255))
    out = BytesIO()
    im.save(out, format="PNG")
    return out.getvalue()


class _Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026,12,8,12,0,tzinfo=tz)


def test_first_strict_send_prints_reviewed_serie_b_rows_and_settlement_keeps_them():
    sent = []
    stored = []
    class Ok:
        ok = True
    def save(url, **kwargs):
        stored.append(kwargs["json"])
        return Ok()
    def send(token, chat, caption, payload, log):
        assert gate.verified_regular_payload(payload)
        sent.append(payload)
        return 12
    with patch.dict("os.environ", {"NETRATTLER_BLOCK_OVERPAINTED_MASTERS":"1"}), \
            patch.object(cards,"_badge_bytes",side_effect=_crest), \
            patch.object(cards,"_send_photo",side_effect=send), \
            patch.object(cards,"_sb",return_value=("https://offline.invalid",{})), \
            patch.object(cards.requests,"post",side_effect=save), \
            patch.object(gate,"datetime",_Clock), \
            patch.object(compact,"_text",wraps=compact._text) as labels:
        assert gate.send_regular(cards,"OFFLINE","OFFLINE","1x2",_tip(),"2026-12-08") == 12
        first_words = {str(c.args[2]) for c in labels.call_args_list}
        assert {"07.02.2020","2:2","21.09.2019","5:1"} <= first_words
        assert any("SERIE B" in s and "H2H" in s for s in first_words)
        assert len(sent) == len(stored) == 1
        persisted = stored[0]["entries"]
        state = persisted[0][1][reviewed.FIELD]
        assert isinstance(state, str) and json.loads(state)["source"] == "Lega B"
        labels.reset_mock()
        settled = cards.render_card(persisted,"2026-12-08",result={"marks":{"0":"win"},"ft":"1-0"})
        assert gate.verified_regular_payload(settled)
        assert {"2:2","5:1","GEWONNEN · 1:0"} <= {str(c.args[2]) for c in labels.call_args_list}


def test_receipt_rejects_wrong_clubs_wrong_league_wrong_clock_and_tampering():
    tip = reviewed.attach(_tip())
    assert reviewed.visible(tip,"Ascoli","Juve Stabia")[1] == [("07.02.2020","2:2"),("21.09.2019","5:1")]
    assert reviewed.visible(tip,"Juve Stabia","Ascoli") is None
    for changed in (
        _tip(match="Ascoli U19 vs Juve Stabia"),
        _tip(league="Italy - Serie C"),
        _tip(_kickoff="2026-12-09T16:15:00+00:00"),
        _tip(_kickoff="2026-12-08T16:15:00"),
        _tip(commence_time="2026-12-08T17:15:00+00:00"),
    ):
        assert reviewed.FIELD not in reviewed.attach(changed)
    assert reviewed.visible({**tip,reviewed.FIELD:tip[reviewed.FIELD].replace("2019-09-21","2019-09-22")},
                            "Ascoli","Juve Stabia") is None


def test_existing_unsnapshotted_card_is_not_rewritten_by_settlement():
    item = _tip(h2h_btts="6/6",h2h_matches=6)
    with patch.dict("os.environ", {"NETRATTLER_BLOCK_OVERPAINTED_MASTERS":"1"}), \
            patch.object(cards,"_badge_bytes",side_effect=_crest), \
            patch.object(compact,"_text",wraps=compact._text) as labels:
        cards.render_card([("1x2",item)],"2026-12-08",result={"marks":{"0":"win"},"ft":"1-0"})
    assert not any("H2H" in str(c.args[2]) for c in labels.call_args_list)
