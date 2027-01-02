"""Offline contract for pinned owner stadium and strict regular rendering."""
import io
from pathlib import Path
from unittest.mock import patch
import pytest
from PIL import Image, ImageDraw
import netrattler_stadium_portrait as stadium
import netrattler_premium_telegram_adapter as adapter

def fixture_crest():
    im=Image.new("RGBA",(100,100),(0,0,0,0))
    ImageDraw.Draw(im).polygon([(50,2),(97,48),(50,98),(2,48)],fill=(40,100,190,255))
    return im

def test_master_is_exact_and_missing_fails(tmp_path):
    with pytest.raises(ValueError,match="master_missing"):
        stadium.load_master(tmp_path/"missing.png")
    fake=tmp_path/"fake.png"
    Image.new("RGB",stadium.DIMENSIONS).save(fake)
    with pytest.raises(ValueError,match="sha256_mismatch"):
        stadium.load_master(fake)

@pytest.mark.parametrize("market",sorted(stadium.REGULAR))
@pytest.mark.parametrize("prob",[60,None])
def test_layout_keeps_header_and_passes_gate(market,prob):
    import netrattler_strict_delivery as gate
    tip={"commence_time":"2026-11-25T18:00:00Z","league":"QA LIGA"}
    if prob is not None:
        tip["probability"]=prob
    payload=stadium.render_regular(market,"QA - KEIN ECHTER TIPP",tip,
        "QA HOME","QA AWAY",fixture_crest(),fixture_crest(),1.8)
    with Image.open(io.BytesIO(payload)) as im:
        expected = stadium.TIGHT_DIMENSIONS if market in stadium.TIGHT_CARD_VERSIONS else stadium.DIMENSIONS
        assert im.size == expected
        assert im.convert("RGB").crop((0,0,1122,225)).tobytes()==stadium.load_master().crop((0,0,1122,225)).tobytes()
    assert gate.verified_regular_payload(payload)

def test_strict_adapter_never_fetches_assets_when_master_missing():
    with patch.dict("os.environ",{"NETRATTLER_BLOCK_OVERPAINTED_MASTERS":"1"}), patch.object(stadium,"master_ready",return_value=False):
        with pytest.raises(ValueError,match="not_visually_approved"):
            adapter.render([("btts",{})],"2026-11-25",crest_provider=lambda _: pytest.fail("Unexpected fetch"))

def test_real_master_if_uploaded():
    if not stadium.MASTER.is_file():
        pytest.skip("Exact owner PNG still needs repository upload")
    assert stadium.load_master().size==stadium.DIMENSIONS


def _sample():
    return {"match":"QA HOME vs QA AWAY","league":"OFFLINE TEST - KEIN ECHTER TIPP",
            "bookmaker":"QA_TEST_SOURCE","oddsYes":1.8,"odds_observed":True,
            "probability":0.643,"commence_time":"2026-11-25T18:00:00Z"}

def _crest_bytes(team):
    out=io.BytesIO()
    im=fixture_crest()
    if team == "QA AWAY":
        ImageDraw.Draw(im).rectangle((38,38,62,62),fill=(200,40,80,255))
    im.save(out,format="PNG")
    return out.getvalue()

@pytest.mark.parametrize("market",sorted(stadium.REGULAR))
def test_strict_actual_master_adapter_and_settlement(market,monkeypatch):
    import netrattler_strict_delivery as gate
    assert stadium.master_ready(), "Exact source image required"
    monkeypatch.setenv("NETRATTLER_BLOCK_OVERPAINTED_MASTERS","1")
    item={**_sample(),"selection":"1" if market=="1x2" else "YES",
          "tip_eligible":True,"settlement_rule_verified":True,
          "card_template_version":stadium.regular_card_version(market)}
    with patch.object(adapter,"render_verified_png",side_effect=AssertionError("legacy artwork")):
        raw=adapter.render([(market,item)],"2026-11-25",crest_provider=_crest_bytes)
        closed=adapter.render([(market,item)],"2026-11-25",crest_provider=_crest_bytes,result={"marks":{"0":"won"},"ft":"2-1"})
    assert gate.verified_regular_payload(raw) and gate.verified_regular_payload(closed)
    assert raw!=closed

@pytest.mark.parametrize("market", sorted(stadium.REGULAR))
def test_regular_presentation_scope(market, monkeypatch):
    import netrattler_master_cards as master
    monkeypatch.setenv("NETRATTLER_BLOCK_OVERPAINTED_MASTERS", "1")
    item={**_sample(),"selection":"1" if market=="1x2" else "YES",
          "tip_eligible":True,"settlement_rule_verified":True}
    item["card_template_version"] = stadium.VERSION
    with patch.object(master, "_text", wraps=master._text) as labels:
        adapter.render([(market,item)],"2026-11-25",crest_provider=_crest_bytes,
                       result={"marks":{"0":"won"},"ft":"2-1"})
    drawn=[(call.args[1], call.args[2]) for call in labels.call_args_list]
    if market in {"btts", "over25", "btts_ht", "over15_ht"}:
        assert ((561, 562), "25.11.2026 · 19:00") in drawn
        assert ((561, 1304), "@prophunter") in drawn
        assert ((561, 1234), "AUSWERTUNG  GEWONNEN") in drawn
    else:
        assert ((561, 1304), "NETRATTLER AI") in drawn

def test_unverified_naive_time_never_rendered():
    assert not stadium._verified_time({"commence_time":"2026-11-25T18:00:00"})


def test_one_x_two_structured_history_only():
    rows = [{"date":"2026-11-25","home_goals":9,"away_goals":9},
            {"date":"2026-11-22","home_goals":1,"away_goals":0},
            {"date":"2026-11-22","home_goals":0,"away_goals":1},
            {"date":"2026-11-21","home_goals":2,"away_goals":0},
            {"date":"2026-11-21","home_goals":2,"away_goals":0},
            {"date":"2026-11-20","home_goals":False,"away_goals":1}]
    tip = {"h2h_recent":rows,"h2h_source":"verified_history"}
    fixture = ("25.11.2026 · 19:00", "Freiburg", "Hoffenheim")
    assert stadium._h2h_rows(tip, *fixture) == []
    assert stadium._h2h_rows({**tip,"h2h_evidence_order":["Hoffenheim","Freiburg"]}, *fixture) == []
    assert stadium._h2h_rows({**tip,"h2h_evidence_order":["Freiburg","Hoffenheim"]}, *fixture) == [("21.11.2026","2:0")]


def test_one_x_two_settlement_keeps_selected_layout(monkeypatch):
    from netrattler_master_cards import render_match
    import netrattler_master_cards as legacy
    import netrattler_one_x_two_card as compact
    monkeypatch.setenv("NETRATTLER_BLOCK_OVERPAINTED_MASTERS", "1")
    tip = {**_sample(), "selection":"1", "tip_eligible":True}
    result = {"marks":{"0":"won"},"ft":"2-1"}
    with patch.object(legacy,"render_match",wraps=render_match) as before, \
         patch.object(compact,"render",wraps=compact.render) as after:
        old = adapter.render([("1x2",{**tip,"card_template_version":stadium.VERSION})],
                             "2026-11-25",crest_provider=_crest_bytes,result=result)
        new = adapter.render([("1x2",{**tip,"card_template_version":stadium.ONE_X_TWO_VERSION})],
                             "2026-11-25",crest_provider=_crest_bytes,result=result)
    before.assert_called_once()
    after.assert_called_once()
    assert before.call_args.args[0]["result"] == "GEWONNEN"
    assert after.call_args.args[0]["final_score"] == "2:1"
    assert old != new
    for version in (stadium.VERSION, stadium.ONE_X_TWO_VERSION):
        assert stadium.can_edit_regular_layout("1x2", version)
    assert not stadium.can_edit_regular_layout("1x2", None)
    assert not stadium.can_edit_regular_layout("1x2", "unknown")
    assert not stadium.can_edit_regular_layout("over25", stadium.ONE_X_TWO_VERSION)
    assert stadium.can_edit_regular_layout("over25", stadium.VERSION)


def test_btts_compact_receipt_and_legacy_settlement(monkeypatch):
    import netrattler_one_x_two_card as compact
    import netrattler_master_cards as legacy
    import netrattler_strict_delivery as gate
    monkeypatch.setenv("NETRATTLER_BLOCK_OVERPAINTED_MASTERS", "1")
    tip={**_sample(),"bookmaker":"Pinnacle","oddsYes":2.45,"probability":0.54,
         "commence_time":"2026-12-07T00:00:00Z","selection":"YES","tip_eligible":True}
    with patch.object(compact, "_text", wraps=compact._text) as labels:
        raw=adapter.render([("btts",tip)], "2026-12-07", crest_provider=_crest_bytes)
    words={str(call.args[2]) for call in labels.call_args_list}
    assert {"Pinnacle","2.45","JA · BEIDE TREFFEN","07.12.2026 · 01:00","@prophunter","OFFEN"} <= words
    assert gate.verified_regular_payload(raw)
    result={"marks":{"0":"won"},"ft":"2-1"}
    with patch.object(legacy, "render_match", wraps=legacy.render_match) as old_path:
        legacy_body=adapter.render([("btts",{**tip,"card_template_version":stadium.VERSION})],
                                   "2026-12-07",crest_provider=_crest_bytes,result=result)
    assert old_path.call_count==1 and old_path.call_args.args[0]["result"]=="GEWONNEN"
    with patch.object(compact, "_text", wraps=compact._text) as labels:
        new_body=adapter.render([("btts",{**tip,"card_template_version":stadium.BTTS_VERSION})],
                                "2026-12-07",crest_provider=_crest_bytes,result=result)
    assert "GEWONNEN · 2:1" in {str(call.args[2]) for call in labels.call_args_list}
    assert legacy_body != new_body
    assert stadium.regular_card_version("btts")==stadium.BTTS_VERSION+"-bright-20261224"
    assert stadium.can_edit_regular_layout("btts",stadium.VERSION)
    assert stadium.can_edit_regular_layout("btts",stadium.BTTS_VERSION)
    assert not stadium.can_edit_regular_layout("btts","unknown")
    assert not stadium.can_edit_regular_layout("btts_ht",stadium.BTTS_VERSION)


@pytest.mark.parametrize("market,title,pick,settled", [
    ("over25","OVER 2.5 · SPIEL","ÜBER 2.5 TORE","GEWONNEN · 2:1"),
    ("btts_ht","BTTS · 1. HALBZEIT","JA · BEIDE TREFFEN IN HZ 1","GEWONNEN · HZ 1:1"),
    ("over15_ht","OVER 1.5 · 1. HALBZEIT","ÜBER 1.5 TORE IN HZ 1","GEWONNEN · HZ 1:1"),
    ("var","VAR · EINGRIFF","JA · VAR-EINGRIFF","GEWONNEN")])
def test_new_regular_markets_keep_quote_and_legacy(market,title,pick,settled,monkeypatch):
    import netrattler_one_x_two_card as compact
    import netrattler_master_cards as legacy
    import netrattler_strict_delivery as gate
    monkeypatch.setenv("NETRATTLER_BLOCK_OVERPAINTED_MASTERS","1")
    item={**_sample(),"bookmaker":"Pinnacle","tip_eligible":True,"settlement_rule_verified":True,
          "selection":"YES","card_template_version":stadium.regular_card_version(market)}
    if market != "var":
        item["_kickoff"] = item.pop("commence_time")  # actual Stats gallery receipt field
    result={"marks":{"0":"won"},"ft":"2-1","ht":"1-1"}
    with patch.object(compact,"_text",wraps=compact._text) as labels:
        raw=adapter.render([(market,item)],"2026-11-25",crest_provider=_crest_bytes,result=result)
    words={str(call.args[2]) for call in labels.call_args_list}
    assert {title,pick,settled,"Pinnacle","1.80","25.11.2026 · 19:00","@prophunter"} <= words
    assert gate.verified_regular_payload(raw)
    with patch.object(legacy,"render_match",wraps=legacy.render_match) as old:
        legacy_raw=adapter.render([(market,{**item,"card_template_version":stadium.VERSION})],
                                  "2026-11-25",crest_provider=_crest_bytes,result=result)
    assert old.call_count == 1 and legacy_raw != raw
    assert stadium.can_edit_regular_layout(market,stadium.VERSION)
    assert not stadium.can_edit_regular_layout(market,stadium.BTTS_VERSION)


def test_new_regular_var_and_quote_gates_unchanged(monkeypatch):
    monkeypatch.setenv("NETRATTLER_BLOCK_OVERPAINTED_MASTERS","1")
    with pytest.raises(ValueError):
        adapter.render([("var",{**_sample(),"selection":"YES","tip_eligible":True})],
                       "2026-11-25",crest_provider=_crest_bytes)
    with pytest.raises(ValueError):
        adapter.render([("over25",{**_sample(),"bookmaker":"", "odds_observed":False})],
                       "2026-11-25",crest_provider=_crest_bytes)


def _visible_words(market, item, result=None):
    import netrattler_one_x_two_card as compact
    import netrattler_stats_match_cards as cards
    import netrattler_strict_delivery as gate

    with patch.dict("os.environ", {"NETRATTLER_BLOCK_OVERPAINTED_MASTERS": "1"}), \
         patch.object(cards, "_badge_bytes", side_effect=_crest_bytes), \
         patch.object(compact, "_text", wraps=compact._text) as labels:
        raw = cards.render_card([(market, item)], "2026-12-07", result=result)
    assert gate.verified_regular_payload(raw)
    return {str(call.args[2]) for call in labels.call_args_list}


def test_stats_btts_uses_verified_kickoff_alias_but_no_aggregate_h2h():
    tip = {**_sample(), "selection": "YES", "bookmaker": "Pinnacle",
           "_kickoff": "2026-12-07T15:15:00+00:00", "time": "16:15",
           "h2h_btts": "4/4", "h2h_avg_goals": 3, "h2h_matches": 4}
    tip.pop("commence_time")
    assert {"07.12.2026 · 16:15", "Pinnacle"} <= _visible_words("btts", tip)
    assert not any("H2H" in text or "4/4" in text for text in _visible_words("btts", tip))
    assert "07.12.2026 · 16:15" in _visible_words("btts", {
        **tip, "commence_time": "2026-12-07T16:15:00+01:00"})
    assert not any("07.12.2026" in text for text in _visible_words("btts", {
        **tip, "commence_time": "2026-12-07T16:30:00+01:00"}))
    assert not any("07.12.2026" in text for text in _visible_words("btts", {
        **tip, "_kickoff": "2026-12-07T16:15:00"}))


def test_stats_one_x_two_renders_verified_bookmaker_and_preserves_old_compact():
    tip = {**_sample(), "selection": "1", "bookmaker": "Pinnacle", "oddsYes": 1.66,
           "commence_time": "2026-12-07T17:30:00+00:00"}
    assert {"QUOTE · Pinnacle", "1.66", "07.12.2026 · 18:30"} <= _visible_words("1x2", tip)
    result = {"marks": {"0": "won"}, "ft": "2-1"}
    old = {**tip, "card_template_version": stadium.PREVIOUS_COMPACT["1x2"]}
    assert {"QUOTE", "GEWONNEN · 2:1"} <= _visible_words("1x2", old, result=result)
    assert "QUOTE · Pinnacle" not in _visible_words("1x2", old, result=result)
    assert stadium.can_edit_regular_layout("1x2", stadium.PREVIOUS_COMPACT["1x2"])
    assert not stadium.can_edit_regular_layout("btts", stadium.PREVIOUS_COMPACT["1x2"])
    with pytest.raises(ValueError, match="Unverified"):
        _visible_words("1x2", {**tip, "odds_observed": False})


@pytest.mark.parametrize("market", ["btts", "over25"])
def test_tight_single_send_and_settlement_preserve_previous_receipts(market, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace
    from zoneinfo import ZoneInfo
    from netrattler_strict_delivery import send_regular, verified_regular_payload
    import netrattler_one_x_two_card as compact
    import netrattler_stats_match_cards as stats
    from unittest.mock import Mock

    monkeypatch.setenv("NETRATTLER_BLOCK_OVERPAINTED_MASTERS", "1")
    kickoff = datetime.now(timezone.utc) + timedelta(days=1)
    target = kickoff.astimezone(ZoneInfo("Europe/Zurich")).date().isoformat()
    item = {**_sample(), "commence_time": kickoff.isoformat(), "tip_eligible": True,
            "selection": "YES"}
    # Exercise the live send and stats/card dispatcher, replacing only the
    # asset boundary and the two external side effects.
    sink = SimpleNamespace(render_card=stats.render_card, _send_photo=Mock(return_value=123),
                           save_card=Mock())
    with patch.object(stats, "_prime_exact_crest_cache"), \
         patch.object(stats, "_badge_bytes", side_effect=_crest_bytes), \
         patch.object(compact, "_text", wraps=compact._text) as labels:
        assert send_regular(sink, "offline-only", "offline-only", market, item, target) == 123
    raw = sink._send_photo.call_args.args[3]
    assert Image.open(io.BytesIO(raw)).size == stadium.TIGHT_DIMENSIONS
    entries = sink.save_card.call_args.args[2]
    version = entries[0][1]["card_template_version"]
    assert version == stadium.regular_card_version(market)
    assert stadium.can_edit_regular_layout(market, version)
    words = {str(call.args[2]): call.args[1] for call in labels.call_args_list}
    assert {"1.80", "QA_TEST_SOURCE", "64 %   /   +15.7 %", "AUSWERTUNG", "OFFEN", "@prophunter"} <= set(words)
    assert 20 <= words["AUSWERTUNG"][1] - words["64 %   /   +15.7 %"][1] <= 110
    result = {"marks": {"0": "won"}, "ft": "2-1"}
    with patch.object(stats, "_prime_exact_crest_cache"), \
         patch.object(stats, "_badge_bytes", side_effect=_crest_bytes), \
         patch.object(compact, "_text", wraps=compact._text) as labels:
        settled = stats.render_card(entries, target, result)
        previous = stats.render_card([(market, {**entries[0][1],
            "card_template_version": stadium.PREVIOUS_TALL[market]})], target, result)
    assert "GEWONNEN · 2:1" in {str(call.args[2]) for call in labels.call_args_list}
    assert stadium.can_edit_regular_layout(market, stadium.PREVIOUS_TALL[market])
    assert Image.open(io.BytesIO(previous)).size == stadium.DIMENSIONS
    assert Image.open(io.BytesIO(settled)).size == stadium.TIGHT_DIMENSIONS
    assert verified_regular_payload(settled, expected_dimensions=stadium.TIGHT_DIMENSIONS)
    assert not verified_regular_payload(previous, expected_dimensions=stadium.TIGHT_DIMENSIONS)

@pytest.mark.parametrize("market", ("btts", "over25"))
def test_new_exact_regular_names_only_and_provenance_stays_on_settlement(market, monkeypatch):
    import netrattler_one_x_two_card as compact
    import netrattler_strict_delivery as gate
    from netrattler_bright_background import load_bright_master
    monkeypatch.setenv("NETRATTLER_BLOCK_OVERPAINTED_MASTERS", "1")
    item={**_sample(), "selection":"YES", "fixture_id":"123", "home_id":"10",
          "away_id":"20", "card_template_version":stadium.regular_card_version(market)}
    def crest(team):
        return b"" if team == "QA HOME" else _crest_bytes(team)
    with patch.object(compact, "_text", wraps=compact._text) as words, \
         patch.object(compact, "_place", wraps=compact._place) as art:
        original=adapter.render([(market,item)],"2026-11-25",crest_provider=crest)
    assert art.call_count == 1
    assert {"QA HOME","QA AWAY","OFFEN"} <= {str(x.args[2]) for x in words.call_args_list}
    assert item.get("names_only_home_crest") is True
    assert "names_only_away_crest" not in item
    assert gate.verified_bright_regular_payload(original, market)
    with Image.open(io.BytesIO(original)) as im:
        assert im.convert("RGB").crop((0,0,1122,225)).tobytes() == load_bright_master().convert("RGB").crop((0,0,1122,225)).tobytes()
    # Even if an asset appears later, historical absence remains exact.
    calls=[]
    def later(team):
        calls.append(team)
        return _crest_bytes(team)
    result={"marks":{"0":"won"},"ft":"2-1"}
    with patch.object(compact, "_place", wraps=compact._place) as art:
        closed=adapter.render([(market,item)],"2026-11-25",crest_provider=later,result=result)
    assert art.call_count==1 and calls==["QA AWAY"]
    assert gate.verified_bright_regular_payload(closed, market) and original!=closed

@pytest.mark.parametrize("changes", ({"home_id":"20"}, {"home":"Other club"}))
def test_names_only_regular_cannot_invent_missing_identity(changes, monkeypatch):
    monkeypatch.setenv("NETRATTLER_BLOCK_OVERPAINTED_MASTERS", "1")
    item={**_sample(), "selection":"YES", "fixture_id":"123", "home_id":"10", "away_id":"20", **changes}
    with pytest.raises(ValueError):
        adapter.render([("btts",item)],"2026-11-25",crest_provider=lambda _:b"")
    assert "names_only_home_crest" not in item

def test_existing_regular_card_does_not_silently_become_names_only(monkeypatch):
    monkeypatch.setenv("NETRATTLER_BLOCK_OVERPAINTED_MASTERS", "1")
    item={**_sample(), "selection":"YES", "fixture_id":"123", "home_id":"10",
          "away_id":"20", "card_template_version":stadium.regular_card_version("btts")}
    with pytest.raises(ValueError):
        adapter.render([("btts",item)],"2026-11-25",crest_provider=lambda _:b"",
                       result={"marks":{"0":"won"},"ft":"2-1"})
    assert "names_only_home_crest" not in item

@pytest.mark.parametrize("error", (ValueError("provider rejected"), OSError("transport failed"), RuntimeError("upstream failure")))
def test_names_only_regular_does_not_convert_provider_exceptions(error, monkeypatch):
    monkeypatch.setenv("NETRATTLER_BLOCK_OVERPAINTED_MASTERS","1")
    item={**_sample(),"selection":"YES","fixture_id":"123","home_id":"10","away_id":"20"}
    def bad_provider(_):
        raise error
    with pytest.raises(type(error),match=str(error)):
        adapter.render([("btts",item)],"2026-11-25",crest_provider=bad_provider)
    assert "names_only_home_crest" not in item

def test_exact_regular_true_none_crests_keep_both_names(monkeypatch):
    import netrattler_strict_delivery as gate
    import netrattler_one_x_two_card as compact
    monkeypatch.setenv("NETRATTLER_BLOCK_OVERPAINTED_MASTERS","1")
    item={**_sample(),"selection":"YES","fixture_id":"123","home_id":"10","away_id":"20",
          "card_template_version":stadium.regular_card_version("btts")}
    with patch.object(compact,"_place",side_effect=AssertionError("Fake crest")), \
         patch.object(compact,"_text",wraps=compact._text) as words:
        raw=adapter.render([("btts",item)],"2026-11-25",crest_provider=lambda _:None)
    assert {"QA HOME","QA AWAY"} <= {str(x.args[2]) for x in words.call_args_list}
    assert item["names_only_home_crest"] is True and item["names_only_away_crest"] is True
    assert gate.verified_bright_regular_payload(raw,"btts")


@pytest.mark.parametrize("market", ("btts", "over25", "1x2"))
@pytest.mark.parametrize("missing", ("fixture_id", "home_id", "away_id"))
def test_missing_crest_does_not_veto_verified_regular_quote_without_native_id(market, missing, monkeypatch):
    """Media absence alone cannot discard a dated, priced regular selection."""
    from netrattler_strict_delivery import verified_bright_regular_payload
    monkeypatch.setenv("NETRATTLER_BLOCK_OVERPAINTED_MASTERS", "1")
    item={**_sample(), "selection":"1" if market == "1x2" else "YES",
          "fixture_id":"123", "home_id":"10", "away_id":"20",
          "card_template_version":stadium.regular_card_version(market)}
    item.pop(missing)
    with patch("netrattler_one_x_two_card._place", side_effect=AssertionError("Fake crest must not render")):
        payload=adapter.render([(market,item)], "2026-11-25", crest_provider=lambda _:b"")
    assert item["names_only_home_crest"] is True
    assert item["names_only_away_crest"] is True
    assert verified_bright_regular_payload(payload, market)
    # Persisted omission receipts preserve the original media layout when graded.
    closed=adapter.render([(market,item)], "2026-11-25",
                          crest_provider=lambda _:pytest.fail("No new crest lookup"),
                          result={"marks":{"0":"won"},"ft":"2-1"})
    assert verified_bright_regular_payload(closed, market)
    assert payload != closed


@pytest.mark.parametrize("changes", (
    {"fixture_id": "bogus"},
    {"home_id": "10", "away_id": "10"},
    {"home": "WRONG CLUB"},
    {"commence_time": "2026-11-26T18:00:00Z", "fixture_id": None},
    {"commence_time": "unknown", "fixture_id": None},
))
def test_missing_crest_does_not_erase_bad_fixture_evidence(changes, monkeypatch):
    monkeypatch.setenv("NETRATTLER_BLOCK_OVERPAINTED_MASTERS", "1")
    item={**_sample(), "selection":"YES", "fixture_id":"123", "home_id":"10",
          "away_id":"20", **changes}
    with pytest.raises(ValueError):
        adapter.render([("btts",item)], "2026-11-25", crest_provider=lambda _:b"")
    assert "names_only_home_crest" not in item
