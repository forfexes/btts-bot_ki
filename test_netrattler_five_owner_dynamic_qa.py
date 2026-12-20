"""Offline original-family dynamic cards: exact leg counts, photos/logos and quote guards.

All fixture/team/crest content is synthetic, marked SANDBOX and NEVER sent.
"""
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
import os

import pytest
from PIL import Image, ImageDraw, ImageChops

from netrattler_clean_master_builder import W, H
from netrattler_five_owner_dynamic_qa import render_owner_reference_qa, ROW_H, BODY_END, BODY_TOP

NOW = datetime(2026, 11, 23, 16, 0, tzinfo=timezone.utc)


def crest(color=(255, 42, 58, 255)):
    im = Image.new("RGBA", (150, 150), (0, 0, 0, 0))
    ImageDraw.Draw(im).polygon([(75, 10), (138, 47), (108, 127),
                                 (44, 140), (14, 49)], fill=color)
    return im


def one(fixture_id="QA-001", suffix=1):
    return {
        "fixture_id": fixture_id, "home_id": f"H{suffix}",
        "away_id": f"A{suffix}", "home": f"TEST HOME {suffix}",
        "away": f"TEST AWAY {suffix}", "home_crest": crest(),
        "away_crest": crest((31, 202, 244, 255)),
        "market": "BTTS", "selection": "YES",
        "bookmaker": "OFFLINE-QA-BOOK", "bookmaker_odds": 1.81,
        "quote_id": f"QA-Q-{suffix}", "quote_observed": True,
        "price_estimated": False,
        "quote_observed_at": NOW - timedelta(seconds=25),
        "kickoff": NOW + timedelta(minutes=46),
        "stats": {"stat_1": {"value": "8/10", "source": "fixture-source",
                           "event_id": fixture_id,
                           "observed_at": NOW - timedelta(minutes=2)}}
    }


def ticket(family, n, same_game=False):
    legs = []
    for i in range(1, n+1):
        leg = one(f"QA-{i}" if not same_game else "QA-001",
                  i if not same_game else 1)
        leg["market"] = "OVER 2.5" if i % 2 else "BTTS"
        leg["selection"] = f"OVER {i}.5" if i % 2 else "YES"
        leg["bookmaker_odds"] = 1.77 + i/100
        legs.append(leg)
    return {
        "bookmaker": "OFFLINE-QA-BOOK", "combined_quote_id": f"OFFLINE-TKT-{n}",
        "combined_odds": 5.93, "combined_odds_observed": True,
        "price_estimated": False, "quote_observed_at": NOW - timedelta(seconds=30),
        "kickoff": NOW + timedelta(minutes=46), "legs": legs,
    }


@pytest.mark.parametrize("family,market,selection", [
    ("btts", "BTTS", "YES"), ("goal", "GOALS OVER 2.5", "OVER 2.5"),
    ("corner", "CORNERS OVER 9.5", "OVER 9.5"),
])
def test_three_single_owner_families(family,market,selection):
    row = one()
    row.update(market=market,selection=selection)
    png = render_owner_reference_qa(family,row,now=NOW)
    with Image.open(BytesIO(png)) as im:
        assert im.format == "PNG" and im.size == (W,H)
        im.verify()
    output_dir = os.environ.get("NETRATTLER_FIVE_DYNAMIC_QA")
    if output_dir:
        root = Path(output_dir)
        root.mkdir(parents=True, exist_ok=True)
        (root / f"{family}_SANDBOX_DYNAMIC.png").write_bytes(png)


@pytest.mark.parametrize("family,count", [
    (family, count) for family in ("builder", "combo")
    for count in range(2, 11)
])
def test_every_multi_leg_remains_visible_and_poster_extends(family,count):
    png = render_owner_reference_qa(family,ticket(family,count),now=NOW)
    extra = max(0,count*ROW_H+36-(BODY_END-BODY_TOP))
    with Image.open(BytesIO(png)) as im:
        assert im.format == "PNG" and im.size == (W,H+extra)
        im.verify()
    with Image.open(BytesIO(png)) as im:
        assert im.convert("RGB").getbbox() is not None
    output_dir = os.environ.get("NETRATTLER_FIVE_DYNAMIC_QA")
    if output_dir:
        root = Path(output_dir)
        root.mkdir(parents=True, exist_ok=True)
        (root / f"{family}_{count}_SANDBOX_DYNAMIC.png").write_bytes(png)


def test_sg_builder_uses_one_match_not_fake_multi_match():
    result1=render_owner_reference_qa("builder",ticket("builder",3,True),now=NOW)
    result2=render_owner_reference_qa("builder",ticket("builder",3,False),now=NOW)
    with Image.open(BytesIO(result1)) as a, Image.open(BytesIO(result2)) as b:
        # Distinct fixture count changes the *visible* caption.
        assert ImageChops.difference(a.convert("RGB").crop((300,396,830,449)),
                                     b.convert("RGB").crop((300,396,830,449))).getbbox()


def test_no_unverified_single_market_or_odds():
    row=one()
    for edited in (
        {"market":"CORNER OVER"}, {"bookmaker_odds":float("nan")},
        {"price_estimated":True}, {"quote_id":""},
        {"quote_observed":False},
        {"quote_observed_at":NOW-timedelta(minutes=721)},
        {"kickoff":NOW-timedelta(minutes=1)},
        {"home_id":row["away_id"]},
        {"away_crest":None},
    ):
        with pytest.raises((ValueError,TypeError)):
            render_owner_reference_qa("btts",{**row,**edited},now=NOW)


def test_no_fake_combined_ticket_and_no_hidden_legs():
    original=ticket("builder",4)
    for change in (
        {"combined_odds_observed":False},
        {"combined_quote_id":""},
        {"price_estimated":True},
        {"combined_odds":float("inf")},
        {"legs":original["legs"]*3},
        {"quote_observed_at":NOW-timedelta(minutes=721)},
    ):
        with pytest.raises((ValueError,TypeError)):
            render_owner_reference_qa("builder",{**original,**change},now=NOW)
    bad_leg={**original["legs"][0],"quote_observed":False}
    with pytest.raises(ValueError):
        render_owner_reference_qa("builder",{**original,"legs":[bad_leg,*original["legs"][1:]]},now=NOW)



def test_large_ticket_extends_actual_stadium_rails_not_black_rectangle():
    for family, count in (("builder",10), ("combo",10)):
        rendered=render_owner_reference_qa(family,ticket(family,count),now=NOW)
        with Image.open(BytesIO(rendered)) as image:
            pic=image.convert("RGB")
            extra=max(0,count*ROW_H+36-(BODY_END-BODY_TOP))
            assert extra > 0
            # Cyan stadium border and grid must continue throughout
            # the inserted body; a solid strip (3,16,29) is forbidden.
            for y in (BODY_END+19, BODY_END+extra//2, BODY_END+extra-17):
                r,g,b=pic.getpixel((95,y))
                assert g > 100 and b > 130, (family,count,y,(r,g,b))
                assert pic.getpixel((0,y)) != (3,16,29), (family,count,y)
            for x in (0, 28, 55):
                # The left stadium glow must connect to its owner source
                # both above and below the inserted blank arena extension.
                for before, after in ((BODY_END-1, BODY_END),
                                      (BODY_END+extra-1, BODY_END+extra)):
                    a=pic.getpixel((x,before))
                    b=pic.getpixel((x,after))
                    assert max(abs(t-u) for t,u in zip(a,b)) <= 4, (family,count,x,a,b)


def test_cross_match_kickoff_and_brand_provenance_are_explicit():
    from unittest.mock import patch
    from pathlib import Path
    import netrattler_five_owner_dynamic_qa as module
    with patch.object(module,"_text",wraps=module._text) as draw_text:
        render_owner_reference_qa("combo",ticket("combo",7),now=NOW)
        strings=[str(call.args[1]) for call in draw_text.call_args_list]
    assert sum(s.endswith("UTC") for s in strings)==7
    assert "7 AUSWAHLEN · ECHTE GESAMTQUOTE" in strings
    # No source-derived football poster may leak another bot's handle.
    source=(Path(__file__).resolve().parent /
            "netrattler_clean_master_builder.py").read_text(encoding="utf-8")
    assert 'draw.text((561, 1347), "NETRATTLER AI"' in source
    assert 'draw.text((561, 1347), "@prophunter"' not in source


@pytest.mark.parametrize("family", ("builder", "combo"))
def test_multi_rejects_11_legs_instead_of_truncating_to_10(family):
    with pytest.raises(ValueError):
        render_owner_reference_qa(family,ticket(family,11),now=NOW)


def test_unapproved_categories_do_not_silently_reuse_owner_art():
    for category in ("var","cross_mix","last_minute_goal","fake"):
        with pytest.raises(ValueError,match="five"):
            render_owner_reference_qa(category,one(),now=NOW)


@pytest.mark.parametrize("family", ("builder", "combo", "cross_mix"))
def test_formula_only_qa_uses_observed_legs_not_bookmaker_ticket(family):
    import math
    from unittest.mock import patch
    import netrattler_five_owner_dynamic_qa as module
    from netrattler_clean_card_renderer import render_cross_mix_qa
    record = ticket(family, 3)
    for field in ("combined_quote_id", "combined_odds", "bookmaker"):
        record.pop(field)
    record.update(formula_only=True, combined_odds_observed=False)
    record["legs"][1]["bookmaker"] = "SECOND QA SOURCE"
    def render(row):
        if family == "cross_mix":
            return render_cross_mix_qa(row, now=NOW)
        return render_owner_reference_qa(family, row, now=NOW)
    with patch.object(module, "_text", wraps=module._text) as drawn:
        png = render(record)
        labels = [str(c.args[1]) for c in drawn.call_args_list]
    assert png.startswith(bytes((137,80,78,71)))
    expected = math.prod(leg["bookmaker_odds"] for leg in record["legs"])
    assert any("FORMELQUOTE · KEINE BUCHMACHERQUOTE" in label for label in labels)
    assert any(f"BERECHNET {expected:.2f}" in label for label in labels)
    assert not any("ECHTE GESAMTQUOTE" in label for label in labels)
    with pytest.raises(ValueError):
        render(dict(record, combined_quote_id="STALE-ID"))
    record["legs"][0]["quote_observed"] = False
    with pytest.raises(ValueError):
        render(record)


def test_builder_renders_each_verified_player_name_and_alpha_photo():
    from unittest.mock import patch
    import netrattler_five_owner_dynamic_qa as module
    record = ticket("builder", 2, True)
    for i, leg in enumerate(record["legs"]):
        leg.update(player_name=f"QA PLAYER {i}", player_id=f"P{i}",
                   player_photo=crest((250, 220, 15, 255)))
    with patch.object(module, "_text", wraps=module._text) as drawn:
        png = render_owner_reference_qa("builder", record, now=NOW)
        labels = [str(c.args[1]) for c in drawn.call_args_list]
    assert all(any(f"QA PLAYER {i}" in label for label in labels) for i in range(2))
    with Image.open(BytesIO(png)) as im:
        assert im.getpixel((300, BODY_TOP+15+48))[:3] == (250,220,15)


def test_compact_corner_send_uses_verified_values_and_old_art_still_renders(monkeypatch):
    from types import SimpleNamespace
    import netrattler_candidate_production as prod
    import netrattler_five_owner_dynamic_qa as cards
    import netrattler_master_cards as master

    import netrattler_corner_owner_card as owner
    monkeypatch.setattr(owner, "LAYOUT", "compact-v2")  # legacy layout regression
    monkeypatch.setattr(owner, "render_owner_corner",
                        lambda row, now, settlement: cards._compact_corner(row, now, settlement))

    # A production-path render with an isolated test release and transport.
    monkeypatch.setattr(prod, "require_release", lambda family: "test-release")
    row = dict(one(), ticket_id="corner-unit-test", market="corners",
               selection="Über 9,5 Ecken", bookmaker="Pinnacle", league="Testliga",
               home_corners_l10=5.8, away_corners_l10=5.6,
               home_corners_l15=5.5, away_corners_l15=5.3)
    old = prod.render("corner", row, now=NOW)
    seen = []
    saved = []
    text = []
    original_text = cards._text

    def capture(*args, **kwargs):
        text.append(str(args[1]))
        return original_text(*args, **kwargs)

    monkeypatch.setattr(cards, "_text", capture)
    transport = SimpleNamespace(_send_photo=lambda _t, _c, _cap, png, _log: seen.append(png) or 123)
    assert prod.send(transport, "offline", "123", "corner", row, now=NOW,
                     reserve=lambda state: saved.append(state) or True,
                     confirm=lambda state: state["message_id"] == 123) == 123
    assert old != seen[0]
    assert saved[0]["original"]["corner_layout"] == "compact-v2"
    assert "corner_layout" not in row
    row["corner_layout"] = "compact-v2"  # layout from the persisted new receipt
    assert {"5,8", "5,6", "5,5", "5,3", "1,81", "OFFEN",
            "Testliga · 23.11.2026 · 17:46 Uhr"} <= set(text)
    assert row["fixture_id"] not in text
    assert not any("DEMO" in value or "—" in value or "@prophunter" in value for value in text)
    with Image.open(BytesIO(seen[0])) as result:
        assert result.size == (W, H)
        assert ImageChops.difference(result.crop((0, 0, W, 255)).convert("RGB"),
                master._master().crop((0, 0, W, 255)).convert("RGB")).getbbox() is None
    preview_dir = os.environ.get("NETRATTLER_FIVE_DYNAMIC_QA")
    if preview_dir:
        (Path(preview_dir) / "corner_compact_offline.png").write_bytes(seen[0])
    settlement = {"verified": True, "legs": [{"fixture_id": row["fixture_id"],
                  "quote_id": row["quote_id"], "status": "won", "source": "test"}]}
    assert prod.render("corner", row, now=NOW, settlement=settlement) != seen[0]
    assert "GEWONNEN" in text
    settlement["legs"][0]["corners_total"] = 11
    prod.render("corner", row, now=NOW, settlement=settlement)
    assert "11 Ecken · Gewonnen" in text
    old_v1 = prod.render("corner", {**row, "corner_layout": "compact-v1"}, now=NOW)
    with Image.open(BytesIO(seen[0])) as v2, Image.open(BytesIO(old_v1)) as v1:
        # At the top of the new gold quote row, the old design used cyan.
        assert v2.getpixel((561, 645)) == (255, 208, 100)
        assert v1.getpixel((561, 645)) != (255, 208, 100)
    text.clear()
    bare = {k: v for k, v in row.items() if "_corners_l" not in k}
    prod.render("corner", bare, now=NOW)
    assert "ECKENPROFIL" not in text
    with pytest.raises(ValueError):
        prod.render("corner", {**row, "quote_observed_at": NOW-timedelta(minutes=721)}, now=NOW)

def test_owner_corner_production_send_renders_one_quote_and_retains_original_layout(monkeypatch):
    from types import SimpleNamespace
    import netrattler_candidate_production as prod
    import netrattler_corner_owner_card as owner

    monkeypatch.setattr(prod, "require_release", lambda family: "test-release")
    row = dict(one(), ticket_id="corner-owner-test", market="corners",
               selection="Über 9,5 Ecken", bookmaker="Pinnacle", league="Testliga",
               home_corners_l10=5.8, away_corners_l10=5.6,
               home_corners_l15=5.5, away_corners_l15=5.3, probability=.65, stake=1)
    labels, saved, sent, edited = [], [], [], []
    original_text = owner._text

    def capture(draw, value, *args, **kwargs):
        labels.append(value)
        return original_text(draw, value, *args, **kwargs)

    monkeypatch.setattr(owner, "_text", capture)
    transport = SimpleNamespace(
        _send_photo=lambda _t, _c, _cap, png, _log: sent.append(png) or 123,
        _edit_photo=lambda _t, c, n, png, _log: edited.append((c,n,png)) or True)
    assert prod.send(transport, "offline", "123", "corner", row, now=NOW,
                     reserve=lambda state: True,
                     confirm=lambda state: saved.append(state) or True) == 123
    assert saved[0]["original"]["corner_layout"] == owner.LAYOUT
    assert labels.count("1,81") == labels.count("QUOTE") == 1
    assert {"Testliga", "5,8  |  5,5", "5,6  |  5,3", "OFFEN"} <= set(labels)
    assert not any("Barcelona" in str(x) or "Chelsea" in str(x) or "GESAMTQUOTE" in str(x) for x in labels)
    with Image.open(BytesIO(sent[0])) as im:
        assert im.size == (1199, 1312)
        with Image.open(owner.CHROME) as chrome:
            assert ImageChops.difference(im.convert("RGB").crop((0,0,1199,220)),
                                         chrome.convert("RGB").crop((0,0,1199,220))).getbbox() is None
    settlement = {"verified": True, "legs": [{"fixture_id": row["fixture_id"],
        "quote_id": row["quote_id"], "status": "won", "source": "test", "corners_total":11}]}
    assert prod.edit(transport, "offline", saved[0], dict(row, corner_layout=owner.LAYOUT), settlement)
    assert edited[0][:2] == ("123", 123) and edited[0][2] != sent[0]
    assert "11 Ecken · Gewonnen" in labels
    legacy = prod.render("corner", dict(row, corner_layout=owner.LAYOUT_V1), now=NOW)
    assert sent[0] != legacy
    assert "Ø Ecken · L10" in labels


def test_corner_production_grid_keeps_reference_rows_when_history_is_partial(monkeypatch):
    from types import SimpleNamespace
    import netrattler_candidate_production as prod
    import netrattler_corner_owner_card as owner

    monkeypatch.setattr(prod, "require_release", lambda family: "test-release")
    row = dict(one(), ticket_id="corner-owner-partial", market="corners",
               selection="Über 9,5 Ecken", bookmaker="Pinnacle", league="Testliga",
               home_avg_corners=4.0, away_avg_corners=6.1,
               corner_history_home_games=15, corner_history_away_games=13,
               away_venue_corners_l10=5.5, expected_corners=10.8, probability=.64, stake=1)
    labels, saved = [], []
    original_text = owner._text

    def capture(draw, value, *args, **kwargs):
        labels.append(value)
        return original_text(draw, value, *args, **kwargs)

    monkeypatch.setattr(owner, "_text", capture)
    transport = SimpleNamespace(_send_photo=lambda *a: 124)
    assert prod.send(transport, "offline", "123", "corner", row, now=NOW,
                     reserve=lambda state: True,
                     confirm=lambda state: saved.append(state) or True) == 124
    assert saved[0]["original"]["corner_layout"] == owner.LAYOUT
    assert {"Ø Ecken · L10 / L15", "Ø Heim / Auswärts", "H2H · Ecken",
            "—  |  4,0", "5,5  |  —", "—  |  —"} <= set(labels)
    assert not any("6,1" in value or "10,8" in value or "GESAMTQUOTE" in value for value in labels)
    assert labels.count("1,81") == labels.count("QUOTE") == 1
    labels.clear()
    legacy = dict(row, corner_layout=owner.LAYOUT_V2)
    assert prod.render("corner", legacy, now=NOW)
    assert {"Ecken Ø · Historie", "Modell · erwartete Ecken"} <= set(labels)
    assert "Ø Heim / Auswärts" not in labels
