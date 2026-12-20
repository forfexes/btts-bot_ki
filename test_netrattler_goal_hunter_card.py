from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image

import netrattler_candidate_production as prod
import netrattler_goal_hunter_card as renderer
from netrattler_player_form import recent_form
from test_netrattler_five_owner_dynamic_qa import NOW, crest, one


def goal():
    return {
        **one(), "ticket_id": "test-only-goal", "market": "GOAL SCORER",
        "selection": "SPIELER TRIFFT", "bookmaker": "Pinnacle",
        "player_name": "Test Mbappé", "player_id": "900", "confirmed_starter": True,
        "player_team_id": "H1", "player_photo_source": "test-only",
        "player_photo": crest((44, 88, 66, 255)), "probability": 58,
    }


def test_exact_reported_windows_dont_compress_missing_observations():
    base = [1]*6 + [0]*4
    assert recent_form({"series": base})["l10_series"] == base
    payload = recent_form({"series": base + [None, 0, 0, 0, 0]})
    assert payload["l15_series"] == [] and payload["l10_series"] == base
    assert recent_form({"series": base[:9] + [None, 0, 0, 0, 0, 0]})["l10_series"] == []
    assert renderer.goal_window([1.5]*15, 15) is None
    assert renderer.goal_window([True]*10, 10) is None


@pytest.mark.parametrize(("series15","series10","expected_labels"), [
    ([2,2,1,1,1,1]+[0]*9, [1]*10,
     {"6/15", "0,53", "MIT TOR · L15", "TORE/SPIEL · L15"}),
    ([], [2]+[0]*9, {"1/10", "0,20", "MIT TOR · L10", "TORE/SPIEL · L10"}),
    ([], [0]*9, {"–", "MIT TOR", "TORE/SPIEL"}),
])
def test_new_goal_payload_real_route_has_no_fake_stats(monkeypatch,series15,series10,expected_labels):
    monkeypatch.setattr(prod, "require_release", lambda family: "offline-test")
    original = goal()
    original.update(form_goal_l15_series=series15, form_goal_l10_series=series10)
    old = prod.render("goal",original,now=NOW)
    text=[]
    original_text=renderer._text
    def capture(draw, value, *args, **kwargs):
        text.append(str(value))
        return original_text(draw,value,*args,**kwargs)
    monkeypatch.setattr(renderer,"_text",capture)
    transport=Mock()
    transport._send_photo.return_value=717
    transport._edit_photo.return_value=True
    saved=[]
    assert prod.send(transport,"offline","123","goal",original,now=NOW,
          reserve=lambda state: True,confirm=lambda state: saved.append(state) or True)==717
    assert "goal_layout" not in original
    assert saved[0]["original"]["goal_layout"] == renderer.GOAL_LAYOUT
    sent=transport._send_photo.call_args.args[3]
    assert sent != old
    with Image.open(BytesIO(sent)) as pic:
        assert pic.size == (1122, 1402)
    assert expected_labels | {"58 %", "Mbappé trifft", "@prophunter", "OFFEN"} <= set(text)
    assert not any("FAIRE" in value for value in text)
    grade={"verified":True,"legs":[{"fixture_id":original["fixture_id"],
           "quote_id":original["quote_id"],"status":"won","source":"offline"}]}
    restored={**original,"goal_layout":saved[0]["original"]["goal_layout"]}
    assert prod.edit(transport,"offline",saved[0],restored,grade)
    assert transport._edit_photo.call_args.args[2]==717
    assert "GEWONNEN" in text


@pytest.mark.parametrize(("l15","l10","text"), [
    ([1]*5+[0]*10, [1]*10, ("MIT GELB · L15","5/15","0,33")),
    ([], [1]*3+[0]*7, ("MIT GELB · L10","3/10","0,30")),
    ([None]*15, [0]*9, ("MIT GELB","GELBE/SPIEL","–")),
])
def test_booking_send_and_settlement(monkeypatch,l15,l10,text):
    monkeypatch.setattr(prod, "require_release", lambda family: "offline-test")
    row = dict(goal(), player_name="Mbappé", category="yellow_cards", line=.5,
               selection="Mbappé wird verwarnt", market="Mbappé Will Get Yellow Card - Yes",
               form_yellow_l15_series=l15, form_yellow_l10_series=l10)
    assert not renderer.yellow_card_selection(dict(row, market="Mbappé Total Cards Over 0.5"))
    assert not renderer.yellow_card_selection(dict(row, line=1.5))
    assert not renderer.yellow_card_selection(dict(row, player_name="Another player"))
    labels = []
    original_text = renderer._text
    def capture(draw, value, *args, **kwargs):
        labels.append(str(value))
        return original_text(draw, value, *args, **kwargs)
    monkeypatch.setattr(renderer,"_text",capture)
    transport=Mock()
    transport._send_photo.return_value=717
    transport._edit_photo.return_value=True
    saved=[]
    assert prod.send(transport,"offline","123","fouls_cards",row,now=NOW,
          reserve=lambda _: True,confirm=lambda state: saved.append(state) or True)==717
    assert set(text) | {"KARTE","Mbappé wird verwarnt","@prophunter"} <= set(labels)
    assert saved[0]["original"]["booking_layout"] == "floating-l15-v1"
    assert "booking_layout" not in row
    grade={"verified":True,"legs":[{"fixture_id":row["fixture_id"],
           "quote_id":row["quote_id"],"status":"won","source":"offline"}]}
    assert prod.edit(transport,"offline",saved[0],dict(row,booking_layout="floating-l15-v1"),grade)
    assert transport._edit_photo.call_args.args[2]==717


def test_new_goal_visual_palette_and_legacy_receipt(monkeypatch):
    monkeypatch.setattr(prod, "require_release", lambda family: "offline-test")
    row=goal()
    v1 = dict(row,goal_layout=renderer.GOAL_LAYOUT_V1)
    v2 = dict(row,goal_layout=renderer.GOAL_LAYOUT)
    with Image.open(BytesIO(prod.render("goal",v2,now=NOW))) as new, Image.open(BytesIO(
        prod.render("goal",v1,now=NOW))) as old:
        assert new.getpixel((390,205))[:3] == (255,211,91)  # filled gold banner
        assert old.getpixel((390,205)) != new.getpixel((390,205))
        assert new.getpixel((430,968))[:3] == (84,255,145)  # green model frame
    transport=Mock()
    transport._edit_photo.return_value=True
    grade={"verified":True,"legs":[{"fixture_id":row["fixture_id"],
           "quote_id":row["quote_id"],"status":"won","source":"offline"}]}
    history=prod.snapshot("goal",v1,NOW,"123")
    history["message_id"]=718
    assert prod.edit(transport,"offline",history,v1,grade)
    assert transport._edit_photo.call_args.args[3] == prod.render("goal",v1,now=NOW,settlement=grade)
