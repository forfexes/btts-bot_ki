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
            patch.object(cards,"_prime_exact_crest_cache"), \
            patch.object(cards,"_send_photo",side_effect=send), \
            patch.object(cards,"_sb",return_value=("https://offline.invalid",{})), \
            patch.object(cards.requests,"post",side_effect=save), \
            patch.object(gate,"datetime",_Clock), \
            patch.object(compact,"_text",wraps=compact._text) as labels:
        assert gate.send_regular(cards,"OFFLINE","OFFLINE","1x2",_tip(),"2026-12-08") == 12
        first_words = {str(c.args[2]) for c in labels.call_args_list}
        assert {"07.02.2020","2:2","21.09.2019","5:1","16.03.2013","1:1"} <= first_words
        assert any("SERIE B" in s and "H2H" in s for s in first_words)
        assert "05.08.2017" not in first_words
        day_y = {str(c.args[2]):c.args[1][1] for c in labels.call_args_list
                 if str(c.args[2]) in {"07.02.2020","21.09.2019","16.03.2013"}}
        # All three date rows are distinct and above the settlement panel.
        assert 865 < day_y["07.02.2020"] < day_y["21.09.2019"] < day_y["16.03.2013"] <= 1190
        assert all(b - a >= 39 for a,b in zip(sorted(day_y.values()), sorted(day_y.values())[1:]))
        assert len(sent) == len(stored) == 1
        persisted = stored[0]["entries"]
        state = persisted[0][1][reviewed.FIELD]
        assert isinstance(state, str) and json.loads(state)["source"] == "Lega B / La Gazzetta dello Sport"
        labels.reset_mock()
        settled = cards.render_card(persisted,"2026-12-08",result={"marks":{"0":"win"},"ft":"1-0"})
        assert gate.verified_regular_payload(settled)
        assert {"2:2","5:1","1:1","GEWONNEN · 1:0"} <= {str(c.args[2]) for c in labels.call_args_list}


def test_receipt_rejects_wrong_clubs_wrong_league_wrong_clock_and_tampering():
    tip = reviewed.attach(_tip())
    assert reviewed.visible(tip,"Ascoli","Juve Stabia")[1] == [("07.02.2020","2:2"),("21.09.2019","5:1"),("16.03.2013","1:1")]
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
            patch.object(cards,"_prime_exact_crest_cache"), \
            patch.object(compact,"_text",wraps=compact._text) as labels:
        cards.render_card([("1x2",item)],"2026-12-08",result={"marks":{"0":"win"},"ft":"1-0"})
    assert not any("H2H" in str(c.args[2]) for c in labels.call_args_list)


def test_published_two_row_receipt_retains_exact_proof_after_source_expands():
    # Reproduce the old serialized receipt, independent of the legacy switch.
    new = reviewed.attach(_tip())
    legacy = json.loads(new[reviewed.FIELD])
    assert len(legacy["games"]) == 3
    legacy["games"].pop()
    legacy["source"] = "Lega B"
    old = {**new, reviewed.FIELD:json.dumps(legacy,separators=(",",":"),ensure_ascii=True)}
    assert reviewed.visible(old,"Ascoli","Juve Stabia")[1] == [("07.02.2020","2:2"),("21.09.2019","5:1")]
    with patch.dict("os.environ", {"NETRATTLER_BLOCK_OVERPAINTED_MASTERS":"1"}), \
            patch.object(cards,"_badge_bytes",side_effect=_crest), \
            patch.object(cards,"_prime_exact_crest_cache"), \
            patch.object(compact,"_text",wraps=compact._text) as labels:
        settled = cards.render_card([("1x2",old)],"2026-12-08",result={"marks":{"0":"win"},"ft":"1-0"})
    assert gate.verified_regular_payload(settled)
    words = {str(c.args[2]) for c in labels.call_args_list}
    assert {"2:2","5:1","GEWONNEN · 1:0"} <= words
    assert "16.03.2013" not in words
    legacy["games"][1][3] = 4
    old[reviewed.FIELD] = json.dumps(legacy,separators=(",",":"),ensure_ascii=True)
    assert reviewed.visible(old,"Ascoli","Juve Stabia") is None


def test_exact_cup_history_reaches_original_card_and_survives_settlement():
    samples = (
        ("Vissel Kobe vs Shimizu S-Pulse", "Japan - Cup",
         "2026-12-09T10:00:00+00:00", "EMPEROR'S CUP", [("21.12.2019", "3:1")]),
        ("Stevenage vs Gillingham", "England - EFL Trophy",
         "2026-12-08T19:00:00+00:00", "EFL TROPHY", [("12.11.2024", "1:1"), ("02.09.2014", "0:1")]),
    )
    for match, league, kickoff, scope, expected in samples:
        item = _tip(match=match, league=league, _kickoff=kickoff, h2h_matches=20)
        home, away = match.split(" vs ")
        stored = []
        photos = []

        def send(token, chat, caption, payload, log):
            assert gate.verified_regular_payload(payload)
            photos.append(payload)
            return 30

        def save(_url, **kwargs):
            stored.append(kwargs["json"]["entries"])
            return type("Success", (), {"ok": True})()

        def crest_source(team):
            return _crest("Juve Stabia" if team == away else "Ascoli")

        with patch.dict("os.environ", {"NETRATTLER_BLOCK_OVERPAINTED_MASTERS":"1"}), \
                patch.object(cards, "_badge_bytes", side_effect=crest_source), \
                patch.object(cards, "_prime_exact_crest_cache"), \
                patch.object(cards, "_send_photo", side_effect=send), \
                patch.object(cards, "_sb", return_value=("https://offline.invalid", {})), \
                patch.object(cards.requests, "post", side_effect=save), \
                patch.object(gate, "datetime", _Clock), \
                patch.object(compact, "_text", wraps=compact._text) as labels:
            assert gate.send_regular(cards, "OFFLINE", "OFFLINE", "1x2", item, kickoff[:10]) == 30
            assert len(stored) == len(photos) == 1
            persisted = stored[0]
            scalar = persisted[0][1][reviewed.FIELD_V2]
            assert isinstance(scalar, str)
            title, rows = reviewed.visible(persisted[0][1], home, away)
            assert scope in title and f"{len(expected)} BELEGT" in title and rows == expected
            words = {str(c.args[2]) for c in labels.call_args_list}
            assert {word for pair in expected for word in pair} <= words
            assert not {"21.02.2026","02.01.2023","4:5","5:6"} & words
            assert "NICHT BELEGT" not in words
            labels.reset_mock()
            payload = cards.render_card(persisted, kickoff[:10], result={"marks":{"0":"win"},"ft":"4-2"})
            assert gate.verified_regular_payload(payload)
            assert {word for pair in expected for word in pair} <= {str(c.args[2]) for c in labels.call_args_list}


def test_audited_fixture_identity_and_unavailable_snapshot_fail_closed():
    item = _tip(match="Stevenage vs Gillingham", league="England - EFL Trophy",
                _kickoff="2026-12-08T19:00:00+00:00", h2h_matches=6)
    known = reviewed.attach(item)
    raw = known[reviewed.FIELD_V2]
    assert reviewed.visible(known, "Gillingham", "Stevenage") is None
    assert reviewed.visible({**known, "league":"England - League Two"}, "Stevenage", "Gillingham") is None
    assert reviewed.visible({**known, reviewed.FIELD_V2:raw.replace("2014-09-02","2014-09-12")},
                            "Stevenage","Gillingham") is None
    unknown = reviewed.attach({**item, "league":"England - League Two", reviewed.FIELD_V2:raw})
    assert reviewed.unavailable(unknown,"Stevenage","Gillingham")
    assert reviewed.visible(unknown,"Stevenage","Gillingham") is None
    assert not reviewed.unavailable({**unknown, "commence_time":"2026-12-08T20:00:00+00:00"},
                                    "Stevenage","Gillingham")
    def crest_source(team):
        return _crest("Juve Stabia" if team == "Gillingham" else "Ascoli")
    with patch.dict("os.environ", {"NETRATTLER_BLOCK_OVERPAINTED_MASTERS":"1"}), \
            patch.object(cards,"_badge_bytes",side_effect=crest_source), \
            patch.object(cards,"_prime_exact_crest_cache"), \
            patch.object(compact,"_text",wraps=compact._text) as labels:
        cards.render_card([("1x2",unknown)], "2026-12-08")
        words = {str(c.args[2]) for c in labels.call_args_list}
        assert {"H2H · DATENLAGE", "NICHT BELEGT"} <= words
        assert not {"0","6","12.11.2024","02.09.2014"} & words
        labels.reset_mock()
        cards.render_card([("1x2",item)], "2026-12-08", result={"marks":{"0":"win"},"ft":"4-2"})
        assert not any("H2H" in str(c.args[2]) for c in labels.call_args_list)
