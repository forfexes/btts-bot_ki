"""Tests for dynamic COMBO rows and no-placeholder crest policy."""
import io
import pytest
from PIL import Image, ImageDraw
from netrattler_combo_dynamic_cards import render_combo
from netrattler_combo_owner_original import W, H


@pytest.fixture(autouse=True)
def _offline_combo_artwork_review_only(monkeypatch):
    """Do not unlock screenshot repaint in live combo workflows."""
    monkeypatch.setenv("NETRATTLER_BLOCK_OVERPAINTED_MASTERS","0")

def badge(_):
    b = io.BytesIO()
    icon=Image.new("RGBA",(64,64),(0,0,0,0))
    ImageDraw.Draw(icon).ellipse((4,4,60,60),fill=(255,0,0,255))
    icon.save(b,"PNG")
    return b.getvalue()

def legs(n):
    return [{"home":f"Home {i}", "away":f"Away {i}",
             "market":"Over 2.5", "odds":1.8} for i in range(n)]

def owner_ticket(n):
    return {"combined_odds_observed":True,
            "combined_quote_id":"SYNTHETIC_QA_TICKET",
            "bookmaker":"TEST_BOOK_ONLY"} if n in (7,9) else {}

@pytest.mark.parametrize("n", range(3, 11))
def test_exact_rows_and_height(n):
    raw = render_combo(legs(n), combined_odds=3.2, probability=40.0,
                       ev=28.0, confidence="HIGH", crest_provider=badge,
                       **owner_ticket(n))
    assert Image.open(io.BytesIO(raw)).size == (W, H)

@pytest.mark.parametrize("n", [11, 12])
def test_more_than_ten_legs_are_rejected_on_the_master(n):
    with pytest.raises(ValueError):
        render_combo(legs(n), combined_odds=None, probability=40, ev=None,
                     confidence="HIGH", crest_provider=badge)

def _spy_text(monkeypatch):
    import netrattler_master_cards as M
    seen=[]
    real=M._text
    def spy(d,xy,text,*a,**k):
        seen.append(str(text)); return real(d,xy,text,*a,**k)
    monkeypatch.setattr(M,"_text",spy)
    return seen

@pytest.mark.parametrize("n", [3, 7, 9])
def test_actual_telegram_card_route_uses_master_combo(n, monkeypatch):
    import netrattler_stats_match_cards as cards
    monkeypatch.setattr(cards, "_badge_bytes", badge)
    entry = {
        "match": "Home 0 vs Away 0", "market": "combo", "probability": 40,
        "bookmaker": "TEST_QA_ONLY", "combined_odds_observed": True,
        "combined_quote_id": "SYNTHETIC_QA_ONLY",
        "combined_odds": 12.5, "stake": 0.5, "confidence": "HIGH",
        "legs": [{"match": f"Home {i} vs Away {i}", "market": "Over 2.5", "odds": 1.8}
                 for i in range(n)],
    }
    output = cards.render_card([("combo", entry)], "2026-11-21")
    assert Image.open(io.BytesIO(output)).size == (W, H)

def test_actual_telegram_combo_route_rejects_unconfirmed_ticket(monkeypatch):
    import netrattler_stats_match_cards as cards
    monkeypatch.setattr(cards, "_badge_bytes", badge)
    item = {
        "match": "Home 0 vs Away 0", "market": "combo",
        "probability": 40, "bookmaker": "TEST_QA_ONLY",
        "combined_odds": 12.5, "stake": 0.5, "confidence": "HIGH",
        "legs": legs(3),
    }
    with pytest.raises(ValueError, match="verified bookmaker ticket"):
        cards.render_card([("combo", item)], "2026-11-21")


@pytest.mark.parametrize("n", [0, 2, 13])
def test_reject_invalid_counts(n):
    with pytest.raises(ValueError):
        render_combo(legs(n), combined_odds=3.2, probability=40,
                     ev=28, confidence="HIGH", crest_provider=badge)

def test_missing_crest_fails_closed():
    with pytest.raises(ValueError, match="Wappen"):
        render_combo(legs(7), combined_odds=3.2, probability=40,
                     ev=28, confidence="HIGH", crest_provider=lambda _: None,
                     **owner_ticket(7))

def test_missing_odds_fails_closed():
    rows=legs(9)
    rows[0]["odds"]=None
    with pytest.raises(ValueError, match="Einzelquote"):
        render_combo(rows, combined_odds=3.2, probability=40,
                     ev=28, confidence="HIGH", crest_provider=badge,
                     **owner_ticket(9))

@pytest.mark.parametrize("n",range(3,11))
def test_combo_can_render_with_calculated_leg_odds(n, monkeypatch):
    seen=_spy_text(monkeypatch)
    image=render_combo(legs(n),combined_odds=None,probability=40,
                       ev=None,confidence="HIGH",crest_provider=badge)
    assert Image.open(io.BytesIO(image)).size == (W, H)
    assert any(t.startswith("BERECHNET") for t in seen)
    assert not any(t.startswith("GESAMTQUOTE") for t in seen)

@pytest.mark.parametrize("n",(3,4,5,6,8,10))
def test_original_only_mode_still_renders_master_combo(n,monkeypatch):
    monkeypatch.setenv("NETRATTLER_ORIGINAL_ONLY","1")
    raw=render_combo(legs(n),combined_odds=None,probability=40,
                     ev=None,confidence="HIGH",crest_provider=badge)
    assert Image.open(io.BytesIO(raw)).size==(W,H)

def test_owner_combo_infers_multigame_model_probability_from_leg_formulas(monkeypatch):
    data = legs(3)
    for row, p in zip(data, [0.8, 0.6, 0.5]):
        row["model_probability"] = p
    seen=_spy_text(monkeypatch)
    output = render_combo(data, combined_odds=None, probability=None,
                          ev=None, confidence="HIGH", crest_provider=badge)
    assert output.startswith(bytes((137,80,78,71,13,10,26,10)))
    assert any(t.startswith("MODELL") and "24%" in t for t in seen)
    assert any(t.startswith("BERECHNET") for t in seen)
    assert not any(t.startswith("GESAMTQUOTE") for t in seen)

def test_same_game_builder_needs_joint_or_conditional_evidence(monkeypatch):
    rows=legs(3)
    for row, p in zip(rows,[0.8,0.6,0.5]):
        row.update(home="Same Home",away="Same Away",model_probability=p)
    with pytest.raises(ValueError,match="joint or independent formula"):
        render_combo(rows,combined_odds=None,probability=None,
                     ev=None,confidence="HIGH",crest_provider=badge)
    rows[0]["conditional_probabilities"]=[0.7,0.6]
    seen=_spy_text(monkeypatch)
    output=render_combo(rows,combined_odds=None,probability=None,
                        ev=None,confidence="HIGH",crest_provider=badge)
    assert output.startswith(bytes((137,80,78,71,13,10,26,10)))
    assert any(t.startswith("MODELL") and "34%" in t for t in seen)

