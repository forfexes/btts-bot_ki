"""Test actual owner/clean-candidate artwork through the real photo HTTP adapter.

No live Telegram, no database, no predictions. Candidate art remains SANDBOX.
"""
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import json
import os

import pytest
from PIL import Image, ImageChops
import netrattler_stats_match_cards as cards
import netrattler_stadium_portrait as stadium
import netrattler_premium_telegram_adapter as adapter
from netrattler_premium_verified_cards import CATEGORIES
from netrattler_strict_delivery import verified_regular_payload
from netrattler_telegram_safe_zone import append_safe_margin, assert_safe_margin
from netrattler_five_owner_dynamic_qa import render_owner_reference_qa
from netrattler_clean_card_renderer import render_qa_card, render_cross_mix_qa
from netrattler_clean_master_builder import render_clean_master
from test_netrattler_stadium_portrait import _sample, _crest_bytes
from test_netrattler_five_owner_dynamic_qa import one, ticket, NOW as FIVE_NOW
from test_netrattler_clean_card_renderer import _for_category, _cross_ticket, NOW as TEN_NOW
from last_minute_owner_20261122.live_data_bridge import make_live, make_settled
from last_minute_owner_20261122.test_live_data_bridge import FIXTURE, METRICS, authentic_qa_image

REGULAR = {"btts":"btts","over":"over25","btts_halftime":"btts_ht",
           "over_halftime":"over15_ht","match_result":"1x2","var":"var"}

def formula(record):
    row=dict(record)
    for name in ("combined_quote_id","combined_odds","bookmaker"):
        row.pop(name,None)
    row.update(formula_only=True,combined_odds_observed=False)
    return row

def render_family(family):
    if family in REGULAR:
        market=REGULAR[family]
        row={**_sample(),"selection":"1" if market=="1x2" else "YES",
             "tip_eligible":True,"settlement_rule_verified":True,
             "card_template_version":stadium.regular_card_version(market)}
        args=([(market,row)],"2026-11-25")
        raw=adapter.render(*args,crest_provider=_crest_bytes)
        done=adapter.render(*args,crest_provider=_crest_bytes,
                            result={"marks":{"0":"won"},"ft":"2-1"})
        assert verified_regular_payload(raw) and verified_regular_payload(done)
        return raw,done,"pinned_owner_stadium"
    if family=="last_minute_goal":
        raw=make_live(FIXTURE,METRICS,crest_provider=authentic_qa_image,preview_only=True)
        done=make_settled(FIXTURE,final_score="2:1",won=True,
                          crest_provider=authentic_qa_image,preview_only=True)
        return raw,done,"clean_last_minute_candidate"
    if family in ("builder","combo"):
        row=formula(ticket(family,3))
        render=lambda settlement=None:render_owner_reference_qa(family,row,now=FIVE_NOW,settlement=settlement)
    elif family in ("goal","corner"):
        row=one()
        row.update(market="GOALS OVER 2.5" if family=="goal" else "CORNERS OVER 9.5",
                   selection="OVER 2.5" if family=="goal" else "OVER 9.5")
        render=lambda settlement=None:render_owner_reference_qa(family,row,now=FIVE_NOW,settlement=settlement)
    elif family=="cross_mix":
        row=formula(_cross_ticket(3))
        render=lambda settlement=None:render_cross_mix_qa(row,now=TEN_NOW,settlement=settlement)
    else:
        row=_for_category(family)
        plate,meta=render_clean_master(family)
        render=lambda settlement=None:render_qa_card(plate,meta,row,now=TEN_NOW,settlement=settlement)
    raw=render()
    settlement={"verified":True,"legs":[{"fixture_id":leg["fixture_id"],"quote_id":leg["quote_id"],
          "source":"OFFLINE_QA_RESULT","status":"lost" if i%2 else "won"}
          for i,leg in enumerate(row.get("legs") or [row])]}
    done=render(settlement)
    assert done!=raw
    with pytest.raises(ValueError):
        render({**settlement,"verified":False})
    wrong={**settlement,"legs":[{**settlement["legs"][0],"quote_id":"WRONG"},
                                 *settlement["legs"][1:]]}
    with pytest.raises(ValueError):
        render(wrong)
    return raw,done,"owner_derived_candidate"


def test_all_sixteen_actual_pngs_reach_mocked_transport(monkeypatch):
    monkeypatch.setenv("NETRATTLER_ORIGINAL_ONLY","1")
    monkeypatch.setenv("NETRATTLER_BLOCK_OVERPAINTED_MASTERS","1")
    monkeypatch.setenv("STATS_MATCH_CARDS_RETRIES","1")
    out=Path(os.getenv("NETRATTLER_FULL_TRANSPORT_QA","output/full-transport-qa"))
    out.mkdir(parents=True,exist_ok=True)
    report={}
    def network_forbidden(*args,**kwargs):
        pytest.fail("Unexpected real HTTP request")
    monkeypatch.setattr(cards.requests.sessions.Session,"request",network_forbidden)
    for i,family in enumerate(CATEGORIES,1):
        raw,done,source=render_family(family)
        with Image.open(BytesIO(raw)) as im:
            assert im.format=="PNG"
            im.verify()
        mid=1000+i
        calls=[]
        def endpoint(url,**kw):
            calls.append((url,kw))
            assert url.startswith("https://api.telegram.org/botOFFLINE_ONLY/")
            assert kw["data"]["chat_id"]=="OFFLINE_ONLY"
            return SimpleNamespace(ok=True,status_code=200,
                json=lambda:{"ok":True,"result":{"message_id":mid,
                     "chat":{"id":"OFFLINE_ONLY"}}})
        with patch.object(cards.requests,"post",side_effect=endpoint):
            assert cards._send_photo("OFFLINE_ONLY","OFFLINE_ONLY",
                       "SANDBOX - KEIN TIPP",raw,print)==mid
            sent=calls[0][1]["files"]["photo"][1]
            assert calls[0][0].endswith("/sendPhoto")
            assert sent==append_safe_margin(raw)
            assert_safe_margin(raw,sent)
            (out/(family+"_SANDBOX.png")).write_bytes(sent)
            if done is not None:
                assert cards._edit_photo("OFFLINE_ONLY","OFFLINE_ONLY",mid,done,print,
                           caption="SANDBOX - KEIN TIPP")
                assert calls[1][0].endswith("/editMessageMedia")
                assert calls[1][1]["data"]["message_id"]==mid
                assert_safe_margin(done,calls[1][1]["files"]["card"][1])
                (out/(family+"_SETTLED_SANDBOX.png")).write_bytes(calls[1][1]["files"]["card"][1])
            assert len(calls)==(2 if done is not None else 1)
        report[family]={"source":source,"send_photo_mock":"PASS",
                        "edit_original_mock":"PASS" if done is not None else "NOT_IMPLEMENTED",
                        "production_eligible":family in REGULAR,
                        "real_telegram_sent":False}
    assert len(report)==16
    assert all(r['edit_original_mock']=='PASS' for r in report.values())
    (out/"transport_report.json").write_text(json.dumps(report,indent=2)+"\n")
    print("ALL_16_ACTUAL_PNG_TRANSPORT_QA_PASS",len(report))


def test_candidate_settlement_never_infers_or_reuses_wrong_grade():
    from netrattler_candidate_settlement import grades,footer
    row=formula(ticket("combo",3))
    evidence={"verified":True,"legs":[dict(fixture_id=leg["fixture_id"],quote_id=leg["quote_id"],
        source="OFFLINE",status="void") for leg in row["legs"]]}
    assert grades(row,evidence)==["void","void","void"]
    assert "3 VOID" in footer(row,evidence)
    assert "GEWINN" not in footer(row,evidence)
    for bad in (
        {**evidence,"legs":evidence["legs"][:2]},
        {**evidence,"legs":[evidence["legs"][0]]*3},
        {**evidence,"legs":[{**evidence["legs"][0],"source":""},*evidence["legs"][1:]]},
        {**evidence,"legs":[{**evidence["legs"][0],"status":"pending"},*evidence["legs"][1:]]},
    ):
        with pytest.raises(ValueError):
            grades(row,bad)


def test_builder_normalization_retains_actual_provider_evidence():
    from netrattler_builder_engine import normalize_prop
    row={"player":"QA Player","team":"QA Home","match":"QA Home vs QA Away",
         "market":"Shots 2+","category":"shots","odds":1.8,"source":"Pinnacle",
         "probability":0.8,"ko":"2099-11-25T18:00:00Z",
         "fixture_id":"fixture-123","home_id":"home-2","away_id":"away-9",
         "player_id":"player-10","quote_id":"receipt-19",
         "quote_observed_at":"2099-11-25T17:59:00Z","odds_observed":True}
    leg=normalize_prop(row)
    assert leg is not None
    for key in ("fixture_id","home_id","away_id","player_id","quote_id",
                "quote_observed_at","odds_observed"):
        assert getattr(leg,key)==row[key]
    without={k:v for k,v in row.items() if k not in ("quote_id","quote_observed_at","odds_observed")}
    leg=normalize_prop(without)
    assert leg is not None and leg.quote_id=="" and leg.quote_observed_at=="" and leg.odds_observed is None
    for bad in ({"odds_observed":False},{"quote_observed":False},{"price_calculated":True},
                {"synthetic":True},{"price_type":"calculated_from_leg_odds"}):
        assert normalize_prop(dict(row,**bad)) is None


def test_actual_builder_source_receipts_reach_existing_candidate_renderer(monkeypatch):
    from datetime import timedelta
    from types import SimpleNamespace as Pick
    from netrattler_premium_live_bridge import builder_candidate_record, render_builder_candidate_qa
    from netrattler_builder_engine import normalize_prop
    from test_netrattler_five_owner_dynamic_qa import NOW,crest
    def raw(i):
        return dict(player="QA Player "+str(i),team="QA HOME",match="QA HOME vs QA AWAY",
            market="Shots 2+",category="shots",line=2,odds=1.875 if i == 1 else 1.425,source="Pinnacle",
            probability=0.8,ko=(NOW+timedelta(minutes=30)).isoformat(),
            fixture_id="fixture-123",home_id="home-2",away_id="away-9",
            player_id="p"+str(i),quote_id="receipt-"+str(i),
            quote_observed_at=(NOW-timedelta(seconds=30)).isoformat(),odds_observed=True)
    def png(color):
        b=BytesIO();crest(color).save(b,"PNG");return b.getvalue()
    def badge(team):
        return png((255,30,50,255) if team=="QA HOME" else (10,160,240,255))
    def player(*args):
        return png((20,210,150,255))
    rows=[raw(1),raw(2)]
    pick=Pick(builder_id="QA-original",match_date=NOW.date().isoformat(),
              legs=[normalize_prop(row) for row in rows],total_odds=99)
    record=builder_candidate_record(pick,crest_provider=badge,player_provider=player,now=NOW)
    from premium_joint_formula import SOURCE_DECIMAL_FORMAT
    assert record["individual_quote_format"] == SOURCE_DECIMAL_FORMAT
    assert record["formula_only"] is True and "combined_odds" not in record
    assert [x["quote_id"] for x in record["legs"]]==["receipt-1","receipt-2"]
    assert [x["bookmaker_odds"] for x in record["legs"]]==[1.875,1.425]
    from netrattler_builder_engine import BuilderPick, total_odds
    persisted = BuilderPick(builder_id="QA-original", style="PAIR", variant="2L",
                            legs=pick.legs,total_odds=total_odds(pick.legs),stake=0.25,
                            estimated_odds=False,match_date=pick.match_date).to_row()
    assert [x["odds"] for x in persisted["legs"]] == [1.875,1.425]
    assert persisted["total_odds"] == round(1.875*1.425,2)
    from premium_joint_formula import format_observed_leg_odds
    assert format_observed_leg_odds(1.8) == "1.80"
    assert format_observed_leg_odds(1.875) == "1.875"
    import netrattler_five_owner_dynamic_qa as visual
    texts=[]
    original_text=visual._text
    def capture(draw,text,*a,**kw):
        texts.append(str(text))
        return original_text(draw,text,*a,**kw)
    monkeypatch.setattr(visual,"_text",capture)
    assert record["category"]=="builder"
    image=render_builder_candidate_qa(pick,crest_provider=badge,player_provider=player,now=NOW)
    with Image.open(BytesIO(image)) as im:
        assert im.format=="PNG"
        im.verify()
    assert "@1.875" in texts and "@1.425" in texts
    # The production Cross-Mix row renderer has a separate formatting path.
    import netrattler_master_cards as master
    cross_texts=[]
    original_master_text=master._text
    def capture_cross(draw,position,text,*a,**kw):
        cross_texts.append(str(text))
        return original_master_text(draw,position,text,*a,**kw)
    monkeypatch.setattr(master,"_text",capture_cross)
    cross_rows=[dict(match=f'Example fixture {i}',market="Shots 2+",
                     odds=r["bookmaker_odds"],home_img=r["home_crest"],away_img=r["away_crest"])
                for i,r in enumerate(record["legs"])]
    cross_image=master.render_combo(cross_rows,"cross_mix",formula_total=persisted["total_odds"],
                                    total_label=visual.FORMULA_QUOTE_LABEL,
                                    individual_quote_format=SOURCE_DECIMAL_FORMAT)
    with Image.open(BytesIO(cross_image)) as im:
        im.verify()
    assert "1.875" in cross_texts and "1.425" in cross_texts
    def unexpected(*args):
        pytest.fail("Invalid original source fetched an image")
    for edit in ({"quote_id":""},{"odds_observed":None},{"player_id":""},
                 {"quote_observed_at":(NOW-timedelta(minutes=721)).isoformat()},
                 {"fixture_id":"fixture-123","away_id":"wrong"},
                 {"quote_id":"receipt-1"}):
        bad=Pick(**{**vars(pick),"legs":[normalize_prop(rows[0]),normalize_prop(dict(rows[1],**edit))]})
        with pytest.raises(ValueError):
            builder_candidate_record(bad,crest_provider=unexpected,player_provider=unexpected,now=NOW)
    with pytest.raises(ValueError,match="Identical"):
        builder_candidate_record(pick,crest_provider=lambda _:badge("QA HOME"),player_provider=player,now=NOW)



@pytest.mark.parametrize("family", ["builder", "cross_mix"])
@pytest.mark.parametrize("precise", [False, True])
def test_builder_price_layout_marker_preserves_old_pending_and_settled_receipt(monkeypatch,family,precise):
    from premium_joint_formula import SOURCE_DECIMAL_FORMAT
    from netrattler_candidate_production import send, edit
    from netrattler_candidate_dispatch import restore_record
    from test_netrattler_five_owner_dynamic_qa import crest
    from unittest.mock import Mock
    import netrattler_five_owner_dynamic_qa as visual
    import netrattler_master_cards as master

    now = FIVE_NOW if family == "builder" else TEN_NOW
    row=formula(ticket("builder",2,same_game=True) if family == "builder" else _cross_ticket(2))
    row["ticket_id"] = f"OFFLINE-price-{family}-{precise}"
    if precise:
        row["individual_quote_format"]=SOURCE_DECIMAL_FORMAT
    else:
        row.pop("individual_quote_format",None)
    prices=[1.875,1.425]
    for i,leg in enumerate(row["legs"]):
        leg.update(quote_id=f"price-test-{i}",bookmaker="Pinnacle",quote_observed=True,
                   price_estimated=False,bookmaker_odds=prices[i],
                   home_crest=crest(),away_crest=crest((10,100,230,255)))
    evidence={"verified":True,"legs":[dict(fixture_id=l["fixture_id"],quote_id=l["quote_id"],
              source="OFFLINE-RESULT-MOCK",status="won") for l in row["legs"]]}
    texts=[]
    if family=="builder":
        original=visual._text
        def capture(draw,text,*args,**kw):
            texts.append(str(text))
            return original(draw,text,*args,**kw)
        monkeypatch.setattr(visual,"_text",capture)
        prefix="@"
    else:
        original=master._text
        def capture(draw,position,text,*args,**kw):
            texts.append(str(text))
            return original(draw,position,text,*args,**kw)
        monkeypatch.setattr(master,"_text",capture)
        prefix=""
    expected=[prefix+(str(v) if precise else f"{v:.2f}") for v in prices]
    unexpected=[prefix+(f"{v:.2f}" if precise else str(v)) for v in prices]
    fake=Mock()
    fake._send_photo.return_value=12345
    fake._edit_photo.return_value=True
    states=[]
    def reserve(state):
        states.append(state)
        return True
    def confirm(state):
        states[0]=state
        return True
    assert send(fake,"OFFLINE","OFFLINE",family,row,reserve=reserve,confirm=confirm,now=now)==12345
    assert all(x in texts for x in expected) and not any(x in texts for x in unexpected)
    state=states[0]
    assert state["original"].get("individual_quote_format") == (SOURCE_DECIMAL_FORMAT if precise else None)
    assert [l["bookmaker_odds"] for l in state["original"]["legs"]] == prices

    def png_bytes(image):
        out=BytesIO();image.save(out,format="PNG");return out.getvalue()
    crests={leg[side]:png_bytes(leg[side+"_crest"])
            for leg in row["legs"] for side in ("home","away")}
    photos={(leg["player_name"],leg["player_team"]):png_bytes(leg["player_photo"])
            for leg in row["legs"] if "player_photo" in leg}
    fake._badge_bytes.side_effect=crests.__getitem__
    fake._player_photo.side_effect=lambda name,team: photos[(name,team)]
    restored=restore_record(fake,state)
    texts.clear()
    assert edit(fake,"OFFLINE",state,restored,evidence)
    assert all(x in texts for x in expected) and not any(x in texts for x in unexpected)
    changed=dict(restored)
    if precise:
        changed.pop("individual_quote_format")
    else:
        changed["individual_quote_format"]=SOURCE_DECIMAL_FORMAT
    with pytest.raises(ValueError,match="Original source/asset snapshot differs"):
        edit(fake,"OFFLINE",state,changed,evidence)

def test_last_minute_accepts_real_fixture_ids_and_rejects_naive_quote_time():
    from netrattler_last_minute_goal import fixture_info,_utc_time
    row={"fixture":{"id":1934567,"status":{"short":"2H","elapsed":72}},
         "teams":{"home":{"id":100,"name":"QA Home"},"away":{"id":200,"name":"QA Away"}},
         "goals":{"home":1,"away":1},"league":{"name":"QA League"}}
    assert fixture_info(row)["fixture_id"]==1934567
    for bad in (0,True,-1,"1.5",""):
        assert fixture_info(dict(row,fixture={**row["fixture"],"id":bad})) is None
    assert _utc_time("2026-11-26T17:00:00") is None
    assert _utc_time("2026-11-26T17:00:00Z") is not None


def test_last_minute_master_scope_and_pinned_pixels(monkeypatch,tmp_path):
    import netrattler_lmg_owner_release as release
    assert release.check_release()
    changed=tmp_path/"changed.png"
    changed.write_bytes(release.PLATE.read_bytes()+b"changed")
    monkeypatch.setattr(release,"PLATE",changed)
    assert not release.check_release()
    import netrattler_lmg_free as free
    monkeypatch.setenv("LMG_OWNER_CLEAN_RELEASED","1")
    with pytest.raises(RuntimeError,match="visual_release_required"):
        free.reserve_alert({}, {})
    with pytest.raises(RuntimeError,match="visual_release_required"):
        free.send_alert({}, {})


def test_nine_authorized_production_adapters_send_and_edit_exact_receipt(monkeypatch):
    from datetime import timedelta
    from netrattler_candidate_production import FAMILIES,send,edit
    import netrattler_bright_background as B
    from netrattler_candidate_dispatch import restore_record
    from test_netrattler_five_owner_dynamic_qa import crest
    from unittest.mock import Mock
    for family in sorted(FAMILIES):
        now=FIVE_NOW if family in ("goal","corner","builder","combo") else TEN_NOW
        if family in ("builder","combo"):
            row=formula(ticket(family,3,same_game=family=="builder"))
            for i,leg in enumerate(row["legs"]):
                leg["quote_id"]="qa-receipt-"+str(i)
        elif family=="cross_mix":
            row=formula(_cross_ticket(3))
        elif family in ("goal","corner"):
            row=one()
            row.update(market="GOAL SCORER" if family=="goal" else "CORNERS OVER 9.5",
                       selection="PLAYER TO SCORE" if family=="goal" else "OVER 9.5")
        else:
            row=_for_category(family)
        row["ticket_id"]="OFFLINE-ONLY-"+family
        legs=row.get("legs") or [row]
        for leg in legs:
            leg.update(bookmaker="Pinnacle",quote_observed=True,price_estimated=False,
                       home_crest=crest(),away_crest=crest((10,100,230,255)))
            if family in ("goal","player_props"):
                leg.update(player_id="p10",player_name="QA Player",
                     confirmed_starter=True,player_team_id=leg["home_id"],player_team=leg["home"],
                     player_photo_source="OFFLINE-MOCK-ASSET",player_photo=crest((100,200,20,255)))
            if family in ("late_goals","live_halftime"):
                leg["live_event_id"]=leg["fixture_id"]
        evidence={"verified":True,"legs":[dict(fixture_id=l["fixture_id"],quote_id=l["quote_id"],
                  source="OFFLINE-RESULT-MOCK",status="won") for l in legs]}
        fake=Mock()
        fake._send_photo.return_value=12345
        fake._edit_photo.return_value=True
        states=[]
        def reserve(state):
            if states:
                return False
            states.append(state)
            return True
        def confirm(state):
            states[0]=state
            return True
        assert send(fake,"OFFLINE","OFFLINE",family,row,reserve=reserve,confirm=confirm,now=now)==12345
        assert states[0]["message_id"]==12345
        raw=fake._send_photo.call_args.args[3]
        source=B.load_bright_master().convert("RGB")
        im=Image.open(BytesIO(raw)).convert("RGB")
        assert im.width==1122
        assert not ImageChops.difference(im.crop(B.HEADER),source.crop(B.HEADER)).getbbox()
        assert states[0]["original"].get("card_background_version")==(None if family in ("combo","corner") else B.VERSION)
        # Restore via the actual receipt path rather than copying selected fields.
        def png_bytes(image):
            out = BytesIO()
            image.save(out, format="PNG")
            return out.getvalue()

        crests = {leg[side]: png_bytes(leg[side + "_crest"])
                  for leg in legs for side in ("home", "away")}
        photos = {(leg["player_name"], leg["player_team"]): png_bytes(leg["player_photo"])
                  for leg in legs if "player_photo" in leg}
        fake._badge_bytes.side_effect = crests.__getitem__
        fake._player_photo.side_effect = lambda name, team: photos[(name, team)]
        restored = restore_record(fake, states[0])
        if family == "combo":
            from netrattler_combo_scalable_card import LAYOUT_V2
            assert restored["combo_layout"] == LAYOUT_V2
            with pytest.raises(ValueError, match="Original source/asset snapshot differs"):
                edit(fake,"OFFLINE",states[0],row,evidence)
            fake._edit_photo.assert_not_called()
        if family=="corner":
            from netrattler_corner_owner_card import LAYOUT_V4
            assert restored["corner_layout"]==LAYOUT_V4
        assert edit(fake,"OFFLINE",states[0],restored,evidence)
        graded=fake._edit_photo.call_args.args[3]
        im=Image.open(BytesIO(graded)).convert("RGB")
        assert not ImageChops.difference(im.crop(B.HEADER),source.crop(B.HEADER)).getbbox()
        if os.environ.get("NETRATTLER_BRIGHT_QA"):
            directory=Path(os.environ["NETRATTLER_BRIGHT_QA"])
            directory.mkdir(parents=True,exist_ok=True)
            (directory/f"{family}-TEST.png").write_bytes(raw)
            (directory/f"{family}-SETTLED-TEST.png").write_bytes(graded)
        assert fake._edit_photo.call_args.args[2]==12345
        assert fake._send_photo.call_count==1
        assert send(fake,"OFFLINE","OFFLINE",family,row,reserve=reserve,confirm=confirm,now=now) is None
        assert fake._send_photo.call_count==1
        with pytest.raises(ValueError):
            edit(fake,"OFFLINE",states[0],dict(row,ticket_id="other"),evidence)
        with pytest.raises(ValueError):
            send(fake,"OFFLINE","OFFLINE",family,dict(row,synthetic=True),reserve=reserve,confirm=confirm,now=now)
        assert fake._edit_photo.call_count==1


def test_candidate_existing_db_atomic_reservation_and_receipt(monkeypatch):
    from netrattler_candidate_dispatch import Ledger,_card_id,ExactTransport
    from unittest.mock import Mock
    fake=Mock()
    fake._sb.return_value=("https://offline.invalid/rest/v1/netrattler_match_cards",{})
    with pytest.raises(ValueError):
        Ledger(fake)
    fake._sb.return_value=("https://offline.invalid/rest/v1/netrattler_match_cards",{"Prefer":"return=minimal"})
    ledger=Ledger(fake)
    state={"family":"corner","chat_id":"-123","ticket_id":"one",
           "original":{"home":"QA Home","away":"QA Away","kickoff":FIVE_NOW.isoformat()}}
    cid=_card_id(state)
    def response(rows):
        return SimpleNamespace(ok=True,json=lambda:rows)
    with patch("netrattler_candidate_dispatch.requests.post",side_effect=[
         response([{"card_id":cid,"message_id":0}]),response([])]) as post:
        assert ledger.reserve(state)
        assert not ledger.reserve(state)
        assert post.call_args.kwargs["params"]=={"on_conflict":"card_id"}
        assert post.call_args.kwargs["json"]["match_key"]==cid
    with patch("netrattler_candidate_dispatch.requests.patch",return_value=response(
         [{"card_id":cid,"message_id":99}])) as patcher:
        assert ledger.confirm(dict(state,message_id=99))
        assert patcher.call_args.kwargs["params"]["message_id"]=="eq.0"
    transport=ExactTransport(cards)
    raw,_,_=render_family("corner")
    with patch("netrattler_candidate_dispatch.requests.post",return_value=SimpleNamespace(ok=True,
         json=lambda:{"ok":True,"result":{"message_id":88,"chat":{"id":-999}}})) as post:
        assert transport._send_photo("OFFLINE","-123","",raw,print) is None
        assert post.call_count==1
    with patch("netrattler_candidate_dispatch.requests.post",side_effect=__import__("requests").Timeout) as post:
        assert transport._send_photo("OFFLINE","-123","",raw,print) is None
        assert post.call_count==1


def test_candidate_settlement_exact_provider_grade_and_receipt():
    from netrattler_candidate_dispatch import settlement_evidence
    state={"original":{"fixture_id":"123","quote_id":"Q-1"}}
    settled={"tip_payload":{"fixture_id":"123","quote_id":"Q-1"},
             "raw":{"strict_match":True,"result_source":"provider","result_fixture_id":"123"},
             "status":"win"}
    assert settlement_evidence(state,settled)=={"verified":True,"legs":[
        {"fixture_id":"123","quote_id":"Q-1","source":"provider","status":"won"}]}
    for bad in (
         {**settled,"raw":{**settled["raw"],"result_fixture_id":"456"}},
         {**settled,"tip_payload":{"fixture_id":"123","quote_id":"Q-2"}},
         {**settled,"raw":{**settled["raw"],"result_source":""}},
         {**settled,"status":"pending"},
         {**settled,"status":"void","reason":"missing data"}):
        with pytest.raises(ValueError):
            settlement_evidence(state,bad)


def test_builder_normalization_retains_explicit_starting_xi_and_photo_source():
    from netrattler_builder_engine import normalize_prop
    row=dict(player="QA Player",team="QA Home",match="QA Home vs QA Away",
         market="Shots 2+",category="shots",odds=1.8,source="Pinnacle",
         probability=0.8,confirmed_starter=True,player_photo_source="provider-image-id")
    leg=normalize_prop(row)
    assert leg.confirmed_starter is True and leg.player_photo_source=="provider-image-id"
    leg=normalize_prop(dict(row,confirmed_starter="true",player_photo_source=""))
    assert leg.confirmed_starter is None and not leg.player_photo_source


def test_combo_preserves_source_receipts_and_never_fakes_combined_price():
    from netrattler_candidate_dispatch import combo_record,receipt_fields
    from test_netrattler_five_owner_dynamic_qa import crest
    from unittest.mock import Mock
    def img(team):
        buf=BytesIO()
        crest((20,80,230,255) if "AWAY" in team else (230,20,80,255)).save(buf,"PNG")
        return buf.getvalue()
    fake=Mock()
    fake._badge_bytes.side_effect=img
    rows=[]
    for i in range(3):
        row=one("provider-"+str(i),i+1)
        row.update(match=row["home"]+" vs "+row["away"],bookmaker="Pinnacle",
                   market="btts",selection="YES")
        rows.append(row)
    combo={"tips":rows,"total_odds":9999}
    result=combo_record(fake,combo,"original-combo",FIVE_NOW.date().isoformat(),now=FIVE_NOW)
    assert result["formula_only"] is True and "combined_odds" not in result
    assert [r["quote_id"] for r in result["legs"]]==[r["quote_id"] for r in rows]
    assert receipt_fields(rows[0])["quote_observed"] is True
    bad=dict(combo,tips=[dict(rows[0],quote_id=""),*rows[1:]])
    with pytest.raises(ValueError):
        combo_record(fake,bad,"original-combo",FIVE_NOW.date().isoformat(),now=FIVE_NOW)


def test_legacy_model_live_tip_cannot_send_without_exact_observed_quote():
    from netrattler_candidate_dispatch import send_live
    from unittest.mock import Mock
    fake=Mock()
    match={"match_id":"one","minute":75}
    tip={"match":"QA Home vs QA Away","score":"1:1","fair_odds":1.4}
    assert send_live(fake,"OFFLINE","-1",match,tip,"late_goals") is None
    fake._send_photo.assert_not_called()


def test_corner_provider_receipt_keeps_exact_fixture_book_and_timestamp(monkeypatch):
    from datetime import timedelta
    import netrattler_apif_corner_quotes as apif
    now=FIVE_NOW
    day=now.date().isoformat()
    fixture={"fixture":{"id":1234567,"date":(now+timedelta(minutes=30)).isoformat(),"status":{"short":"NS"}},
             "teams":{"home":{"id":11,"name":"QA Home"},"away":{"id":22,"name":"QA Away"}}}
    offered={"fixture":{"id":1234567},"update":(now-timedelta(minutes=1)).isoformat(),
             "bookmakers":[{"id":5,"name":"Bet365","bets":[{"id":45,"name":"Corners Over Under",
               "values":[{"value":"Over 9.5","odd":"1.85"},{"value":"Under 9.5","odd":"2.00"}]}]}]}
    monkeypatch.setattr(apif,"_fixtures",lambda _: [fixture])
    monkeypatch.setattr(apif,"_ODDS_CACHE",{1234567:[offered]})
    record=apif.observed_corner_receipts("QA Home","QA Away",day,now=now)[9.5]
    assert record["fixture_id"]=="1234567" and record["quote_id"]=="1234567:5:45:over:9.5"
    assert record["quote_observed_at"]==offered["update"] and record["bookmaker_odds"]==1.85
    assert record["quote_observed"] is True and record["price_estimated"] is False
    assert not apif.observed_corner_receipts("QA Away","QA Home",day,now=now)
    monkeypatch.setattr(apif,"_ODDS_CACHE",{1234567:[dict(offered,update=(now-timedelta(minutes=721)).isoformat())]})
    assert not apif.observed_corner_receipts("QA Home","QA Away",day,now=now)
    monkeypatch.setattr(apif,"_ODDS_CACHE",{1234567:[dict(offered,fixture={"id":999})]})
    assert not apif.observed_corner_receipts("QA Home","QA Away",day,now=now)

@pytest.mark.parametrize("payload", [None, b"not a PNG", b"\x89PNG\r\n\x1a\n"])
def test_candidate_rejects_invalid_outgoing_image_before_reservation(monkeypatch,payload):
    from unittest.mock import Mock
    import netrattler_candidate_production as production
    monkeypatch.setattr(production,"render",lambda *a,**k:payload)
    fake,reserve,confirm=Mock(),Mock(),Mock()
    with pytest.raises(ValueError,match="PNG"):
        production.send(fake,"OFFLINE","OFFLINE","corner",one(),
                        reserve=reserve,confirm=confirm,now=FIVE_NOW)
    for op in (reserve,confirm,fake._send_photo):
        op.assert_not_called()


@pytest.mark.parametrize("phase", ["render", "reservation"])
def test_candidate_rechecks_prematch_clock_before_upload(monkeypatch,phase):
    from datetime import datetime,timedelta,timezone
    from unittest.mock import Mock
    import netrattler_candidate_production as production
    start=datetime(2026,12,20,12,tzinfo=timezone.utc)
    elapsed=start+timedelta(seconds=2)
    calls=iter((start,elapsed) if phase=="render" else (start,start,elapsed))
    monkeypatch.setattr(production,"datetime",SimpleNamespace(now=lambda _:next(calls)))
    out=BytesIO()
    Image.new("RGB",(40,60),"blue").save(out,format="PNG")
    monkeypatch.setattr(production,"render",lambda *a,**k:out.getvalue())
    monkeypatch.setattr(production,"snapshot",lambda *a,**k:{})
    row=one()
    row.update(bookmaker="Pinnacle",quote_observed=True,price_estimated=False,
               quote_observed_at=(start-timedelta(minutes=1)).isoformat(),
               kickoff=(start+timedelta(seconds=1)).isoformat())
    fake,reserve,confirm=Mock(),Mock(return_value=True),Mock()
    if phase=="render":
        with pytest.raises(ValueError,match="pre-match"):
            production.send(fake,"OFFLINE","OFFLINE","corner",row,reserve=reserve,confirm=confirm)
        reserve.assert_not_called()
    else:
        assert production.send(fake,"OFFLINE","OFFLINE","corner",row,
                               reserve=reserve,confirm=confirm,log=lambda _:None) is None
        reserve.assert_called_once()
    confirm.assert_not_called()
    fake._send_photo.assert_not_called()


@pytest.mark.parametrize("message_date,chat_id,message_id,expect_issue,expect_message", [
    (1577836801,-123,99,True,99),   # actual Telegram date; not render time
    (1577836800,-123,99,True,99),   # same second as render, no false mismatch
    (1577836799,-123,99,False,99),  # older than this reservation
    (None,-123,99,False,99),
    ("1577836801",-123,99,False,99),
    (True,-123,99,False,99),
    (10**100,-123,99,False,99),
    (4102444800,-123,99,False,99),  # future date
    (1577836801,-999,99,False,None),
    (1577836801,-123,0,False,None),
])
def test_candidate_issue_receipt_uses_only_original_telegram_message_time(
        monkeypatch,message_date,chat_id,message_id,expect_issue,expect_message):
    import netrattler_candidate_dispatch as dispatch
    import netrattler_candidate_production as production
    from datetime import datetime,timezone
    from unittest.mock import Mock

    now=datetime(2020,1,1,0,0,0,123456,tzinfo=timezone.utc)
    record={"ticket_id":"qa","original_marker":"keep",
            "quote_observed":True,"price_estimated":False,"bookmaker_odds":1.81}
    state={"version":production.VERSION,"ticket_id":"qa","family":"builder",
           "chat_id":"-123","rendered_at":now.isoformat(),"original":record}
    sink=Mock()
    sink._sb.return_value=("https://offline.invalid/netrattler_match_cards",{"Authorization":"qa"})
    sink._telegram_card_caption.return_value=""
    out=BytesIO()
    Image.new("RGB",(600,600),"blue").save(out,format="PNG")
    monkeypatch.setattr(production,"render",lambda *a,**k:out.getvalue())
    monkeypatch.setattr(production,"snapshot",lambda *a,**k:dict(state))
    monkeypatch.setattr(production,"_verify_prematch_at_send",lambda *a,**k:None)
    # Use the real send -> ExactTransport -> Ledger.confirm; only I/O mocked.
    # The original asset and quote record remains unmodified.
    state["original"].update(home="QA A",away="QA B",kickoff=now.isoformat())
    cid=dispatch._card_id(state)
    sent={"message_id":message_id,"chat":{"id":chat_id},"date":message_date}
    reserve=SimpleNamespace(ok=True,json=lambda:[{"card_id":cid,"message_id":0}])
    response=SimpleNamespace(ok=True,json=lambda:{"ok":True,"result":sent})
    confirm=SimpleNamespace(ok=True,json=lambda:[{"card_id":cid,"message_id":99}])
    with patch.object(dispatch.requests,"post",side_effect=[reserve,response]) as post, \
         patch.object(dispatch.requests,"patch",return_value=confirm) as patcher:
        assert dispatch.dispatch(sink,"OFFLINE","-123","builder",record,now=now)==expect_message
        assert post.call_count==2
        pending=post.call_args_list[0].kwargs["json"]["entries"][0][1]["state"]
        assert "telegram_issue_receipt" not in pending
        if expect_message is None:
            patcher.assert_not_called()
            return
        patcher.assert_called_once()
        payload=patcher.call_args.kwargs["json"]
        assert patcher.call_args.kwargs["params"]["message_id"]=="eq.0"
        saved=payload["entries"][0][1]["state"]
        assert saved["message_id"]==99 and saved["original"]==record
        if expect_issue:
            assert saved["telegram_issue_receipt"]=={
                "issued_at":datetime.fromtimestamp(message_date,timezone.utc).isoformat(),
                "source":"telegram.sendPhoto","chat_id":"-123","message_id":99}
        else:
            assert "telegram_issue_receipt" not in saved


def test_candidate_issue_receipt_does_not_survive_a_second_attempt():
    from netrattler_candidate_dispatch import ExactTransport
    from unittest.mock import Mock
    sink=Mock()
    sink._telegram_card_caption.return_value=""
    transport=ExactTransport(sink)
    out=BytesIO()
    Image.new("RGB",(600,600),"blue").save(out,format="PNG")
    replies=[
        SimpleNamespace(ok=True,json=lambda:{"ok":True,"result":{"message_id":99,"chat":{"id":-123},"date":1577836800}}),
        SimpleNamespace(ok=True,json=lambda:{"ok":True,"result":{"message_id":100,"chat":{"id":-123}}}),
        SimpleNamespace(ok=True,json=lambda:{"ok":True,"result":{"message_id":101,"chat":{"id":-999},"date":1577836801}}),
    ]
    with patch("netrattler_candidate_dispatch.requests.post",side_effect=replies) as post:
        assert transport._send_photo("OFFLINE","-123","",out.getvalue(),print)==99
        assert transport.issue_receipt["message_id"]==99
        assert transport._send_photo("OFFLINE","-123","",out.getvalue(),print)==100
        assert transport.issue_receipt is None
        assert transport._send_photo("OFFLINE","-123","",out.getvalue(),print) is None
        assert transport.issue_receipt is None
        assert post.call_count==3


# The original dispatch should report the exact rejected asset, not merely a
# fixture and generic missing/tiny/opaque message. These tests exercise the
# original-mode public Goal Hunter and Corner Sniper entrypoints with all
# external operations mocked; no asset recovery, receipt or eligibility bypass.
def _asset_diag_png(valid=True):
    from PIL import Image
    image = Image.new("RGBA", (96, 96))
    image.putdata([(x % 256, (x * 7) % 256, (x * 13) % 256,
                    (0 if x < 96 else 255) if valid else 255)
                   for x in range(96 * 96)])
    out = BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def _asset_diag_tip(**updates):
    row = dict(match="QA Home vs QA Away", player="É. O’Neil", team="QA Home",
               league="QA League", market="scorer", odds=2.2, probability=60,
               bookmaker="Pinnacle", fixture_id=1001, home_id="101", away_id="102",
               quote_id="PRIVATE-QUOTE-NOT-FOR-LOGS",
               quote_observed_at="2099-03-01T17:00:00Z",
               quote_observed=True, price_estimated=False,
               kickoff="2099-03-01T18:00:00Z")
    row.update(updates)
    return row


def _asset_diag_rows(logs):
    prefix = "CANDIDATE_ASSET_IDENTITY_DEFERRED "
    return [json.loads(line[len(prefix):]) for line in logs if line.startswith(prefix)]


@pytest.mark.parametrize("source_id,lookup_id,expected_origin", [
    ("7001", None, "source_candidate"),
    (None, "7002", "squad_identity"),
    (None, None, None),
])
def test_goal_asset_failure_omits_only_exact_player_identity_or_logs_rejection(
        monkeypatch, source_id, lookup_id, expected_origin):
    from unittest.mock import Mock
    import netrattler_candidate_dispatch as cd
    monkeypatch.setenv("NETRATTLER_ORIGINAL_ONLY", "1")
    monkeypatch.setattr(cd, "require_release", Mock())
    dispatch = Mock(return_value=123)
    monkeypatch.setattr(cd, "dispatch", dispatch)
    badge = Mock(return_value=_asset_diag_png())
    photo = Mock(return_value=_asset_diag_png(False))
    monkeypatch.setattr(cards, "_badge_bytes", badge)
    monkeypatch.setattr(cards, "_player_photo", photo)
    squad = Mock(return_value={"player_id": lookup_id, "player_team_id": "101"} if lookup_id else {})
    monkeypatch.setattr("netrattler_scorer_squad.squad_identity", squad)
    tip = _asset_diag_tip(**({"player_id": source_id, "player_team_id":"101"} if source_id else {}))
    before = dict(tip)
    logs = []
    outcome = cards.send_scorer_card("OFFLINE", "-1", tip, "2099-03-01",
                                     log=logs.append, return_id=True)
    if source_id or lookup_id:
        assert outcome == 123
        dispatch.assert_called_once()
        record = dispatch.call_args.args[4]
        assert record["names_only_player_photo"] is True and record["player_photo"] is None
        assert record["player_id"] == (source_id or lookup_id)
        assert record["player_team_id"] == "101" and record["player_name"] == tip["player"]
        assert logs == ["CANDIDATE_ASSET_NAMES_ONLY goal player"]
    else:
        assert outcome is None
        event, = _asset_diag_rows(logs)
        assert event == dict(family="goal", asset="player", home="QA Home",
            away="QA Away", fixture_id="1001", player_name="É. O’Neil", player_team="QA Home")
        assert len(logs) == 2 and "opaque or tiny asset: player" in logs[1]
        dispatch.assert_not_called()
    assert not any("PRIVATE-QUOTE-NOT-FOR-LOGS" in line for line in logs)
    assert badge.call_count == 2
    photo.assert_called_once_with("É. O’Neil", "QA Home")
    if source_id:
        squad.assert_not_called()
    else:
        squad.assert_called_once()
    assert tip == before


@pytest.mark.parametrize("label", ["home", "away"])
def test_corner_asset_failure_omits_exact_crest_and_preserves_club_and_fixture(monkeypatch, label):
    from unittest.mock import Mock
    import netrattler_candidate_dispatch as cd
    from netrattler_corner_cards import send_corner_card
    monkeypatch.setenv("NETRATTLER_ORIGINAL_ONLY", "1")
    monkeypatch.setattr(cd, "require_release", Mock())
    dispatch = Mock(return_value=123)
    monkeypatch.setattr(cd, "dispatch", dispatch)
    badge = Mock(side_effect=[b"", _asset_diag_png()] if label == "home" else [_asset_diag_png(), b""])
    monkeypatch.setattr(cards, "_badge_bytes", badge)
    tip = _asset_diag_tip(market="corners", selection="OVER 9.5",
                          home_avg_corners=6, away_avg_corners=5,
                          home_avg_corners_against=4, away_avg_corners_against=5,
                          expected_corners=10, corner_history_home_games=15,
                          corner_history_away_games=15)
    tip.pop("player")
    tip.pop("team")
    logs = []
    assert send_corner_card("OFFLINE", "-1", tip, "2099-03-01", log=logs.append) == 123
    assert logs == ["CANDIDATE_ASSET_NAMES_ONLY corner "+label]
    assert badge.call_count == 2
    dispatch.assert_called_once()
    record = dispatch.call_args.args[4]
    assert record["names_only_"+label+"_crest"] is True and record[label+"_crest"] is None
    assert record["fixture_id"] == tip["fixture_id"]
    assert record["home_id"] == tip["home_id"] and record["away_id"] == tip["away_id"]
    # Missing native identity still blocks and reports exact rejected artwork.
    badge.reset_mock()
    badge.side_effect=[b""] if label == "home" else [_asset_diag_png(), b""]
    dispatch.reset_mock()
    logs.clear()
    assert send_corner_card("OFFLINE", "-1", dict(tip,fixture_id="non-native"),
                            "2099-03-01", log=logs.append) is None
    event, = _asset_diag_rows(logs)
    assert event == dict(family="corner", asset=label, home="QA Home", away="QA Away",
                         club="QA Home" if label=="home" else "QA Away",
                         club_id="101" if label=="home" else "102")
    assert len(logs)==2 and "Missing authentic image bytes: "+label in logs[1]
    dispatch.assert_not_called()


def test_asset_identity_diagnostic_isolated_from_other_failures_or_success(monkeypatch):
    from unittest.mock import Mock
    import netrattler_candidate_dispatch as cd
    monkeypatch.setenv("NETRATTLER_ORIGINAL_ONLY", "1")
    monkeypatch.setattr(cd, "require_release", Mock())
    dispatch = Mock(return_value=123)
    monkeypatch.setattr(cd, "dispatch", dispatch)
    badge = Mock(return_value=_asset_diag_png())
    photo = Mock(return_value=_asset_diag_png())
    monkeypatch.setattr(cards, "_badge_bytes", badge)
    monkeypatch.setattr(cards, "_player_photo", photo)
    tip = _asset_diag_tip(player_id="7001", player_team_id="101",
                          player_photo_source="mock-source")
    logs = []
    assert cards.send_scorer_card("OFFLINE", "-1", dict(tip,quote_observed=False),
                                  "2099-03-01", log=logs.append, return_id=True) is None
    assert not _asset_diag_rows(logs)
    badge.assert_not_called()
    photo.assert_not_called()
    dispatch.assert_not_called()
    logs.clear()
    assert cards.send_scorer_card("OFFLINE", "-1", tip, "2099-03-01",
                                  log=logs.append, return_id=True) == 123
    assert not logs
    assert badge.call_count == 2 and photo.call_count == 1
    dispatch.assert_called_once()
    record = dispatch.call_args.args[4]
    assert record["player_id"] == tip["player_id"] and record["player_name"] == tip["player"]
    assert record["quote_id"] == tip["quote_id"] and record["player_photo"].size == (96,96)


def test_asset_identity_redacts_malformed_values_and_logging_cannot_change_gate(monkeypatch):
    from unittest.mock import Mock
    import netrattler_candidate_dispatch as cd
    monkeypatch.setenv("NETRATTLER_ORIGINAL_ONLY", "1")
    monkeypatch.setattr(cd, "require_release", Mock())
    dispatch = Mock()
    monkeypatch.setattr(cd, "dispatch", dispatch)
    monkeypatch.setattr(cards, "_badge_bytes", Mock(return_value=_asset_diag_png()))
    monkeypatch.setattr(cards, "_player_photo", Mock(return_value=b""))
    tip = _asset_diag_tip(player="https://example.invalid/?secret=DO-NOT-LOG",
                          player_id="token:DO-NOT-LOG", fixture_id="secret:value",
                          player_team_id="x"*121)
    logs = []
    assert cards.send_scorer_card("OFFLINE", "-1", tip, "2099-03-01",
                                  log=logs.append, return_id=True) is None
    event, = _asset_diag_rows(logs)
    assert event == dict(family="goal", asset="player", home="QA Home",
                         away="QA Away", player_team="QA Home")
    assert not any("DO-NOT-LOG" in line for line in logs)
    def fail_diagnostic(line):
        if line.startswith("CANDIDATE_ASSET_IDENTITY_DEFERRED "):
            raise RuntimeError("diagnostic unavailable")
        logs.append(line)
    assert cards.send_scorer_card("OFFLINE", "-1", tip, "2099-03-01",
                                  log=fail_diagnostic, return_id=True) is None
    assert "Missing authentic image bytes: player" in logs[-1]
    dispatch.assert_not_called()


def _multi_diag_pick(cross=False):
    from datetime import datetime, timezone, timedelta
    from zoneinfo import ZoneInfo
    now=datetime.now(timezone.utc)
    kickoff=now+timedelta(minutes=30)
    common=dict(category="shots", line=2, market="Shots 2+", odds=1.8,
                source="Pinnacle", odds_observed=True, estimated=False,
                kickoff=kickoff.isoformat(), quote_observed_at=(now-timedelta(seconds=5)).isoformat())
    legs=[]
    for i in (1,2):
        away="QA Away Two" if cross and i==2 else "QA Away"
        legs.append(SimpleNamespace(**common, player="QA Player "+str(i), team="QA Home",
            match="QA Home vs "+away, fixture_id="1002" if cross and i==2 else "1001",
            home_id="101", away_id="103" if cross and i==2 else "102",
            player_id=str(7000+i), player_team_id="101",
            quote_id="PRIVATE-QUOTE-NOT-FOR-LOGS-"+str(i)))
    return SimpleNamespace(builder_id="QA original",match_date=kickoff.astimezone(
        ZoneInfo("Europe/Zurich")).date().isoformat(),legs=legs)


def _distinct_badge(team):
    raw=_asset_diag_png()
    with Image.open(BytesIO(raw)) as im:
        im=im.convert("RGBA")
        from PIL import ImageDraw
        ImageDraw.Draw(im).rectangle((10,10,45,45),fill=((sum(map(ord,team))%255),150,200,255))
        out=BytesIO();im.save(out,format="PNG");return out.getvalue()


@pytest.mark.parametrize("cross", [False, True])
def test_builder_multi_asset_exact_second_leg_and_no_send(monkeypatch,cross):
    from unittest.mock import Mock
    from netrattler_builder_cards import send_builder_card
    import netrattler_candidate_dispatch as cd
    monkeypatch.setenv("NETRATTLER_ORIGINAL_ONLY","1")
    pick=_multi_diag_pick(cross)
    monkeypatch.setattr("netrattler_visual_gate.validate_builder",lambda p:(p,[]))
    badge=Mock(side_effect=_distinct_badge)
    photo=Mock(side_effect=[_asset_diag_png(),_asset_diag_png(False)])
    monkeypatch.setattr(cards,"_badge_bytes",badge)
    monkeypatch.setattr(cards,"_player_photo",photo)
    dispatch=Mock(return_value=123)
    monkeypatch.setattr(cd,"dispatch",dispatch)
    logs=[]
    assert send_builder_card("OFFLINE","-1",pick,logs.append,cross_chat="-2",with_receipt=True) is None
    assert _asset_diag_rows(logs)==[dict(family="cross_mix" if cross else "builder",
        asset="player",failure_class="opaque_or_tiny",fixture_id="1002" if cross else "1001",
        home="QA Home",away="QA Away Two" if cross else "QA Away",player_name="QA Player 2",
        player_team="QA Home",player_id="7002",player_team_id="101")]
    assert len(logs)==2 and "opaque or tiny asset: player:7002" in logs[-1]
    assert not any("PRIVATE-QUOTE" in s for s in logs)
    assert badge.call_count==(3 if cross else 2) and photo.call_count==2
    dispatch.assert_not_called()
    assert not hasattr(pick,"estimated_odds")
    # A functioning image takes the unmodified actual dispatch path.
    photo.side_effect=None;photo.return_value=_asset_diag_png();logs.clear()
    result=send_builder_card("OFFLINE","-1",pick,logs.append,cross_chat="-2",with_receipt=True)
    assert result["result"]["message_id"]==123 and logs==[]
    dispatch.assert_called_once()
    assert dispatch.call_args.args[2]==("-2" if cross else "-1")


def test_combo_multileg_away_failure_binds_exact_second_fixture(monkeypatch):
    from unittest.mock import Mock
    import netrattler_candidate_dispatch as cd
    monkeypatch.setattr(cd,"require_release",Mock())
    badge=Mock(side_effect=[_asset_diag_png(),_asset_diag_png(),_asset_diag_png(),b""])
    monkeypatch.setattr(cards,"_badge_bytes",badge)
    photo=Mock()
    monkeypatch.setattr(cards,"_player_photo",photo)
    dispatch=Mock(return_value=123)
    monkeypatch.setattr(cd,"dispatch",dispatch)
    first=_asset_diag_tip(market="over25",selection="YES")
    first.pop("player");first.pop("team")
    second=dict(first,match="QA Club Three vs QA Club Four",fixture_id=1002,home_id="103",away_id="104")
    combo={"tips":[first,second]}
    logs=[]
    # Owner-approved media relaxation: an exact quoted combo still dispatches
    # with the second fixture's missing artwork omitted, never fabricated.
    assert cd.send_combo(cards,"OFFLINE","-1",combo,"QA ticket","2099-03-01",logs.append)==123
    assert _asset_diag_rows(logs)==[]
    assert logs==["CANDIDATE_ASSET_NAMES_ONLY combo away"]
    assert badge.call_count==4 and not any("PRIVATE-QUOTE" in s for s in logs)
    photo.assert_not_called()
    assert dispatch.call_count==1
    missing=dispatch.call_args.args[4]["legs"]
    assert "names_only_away_crest" not in missing[0]
    assert missing[1]["names_only_away_crest"] is True
    assert missing[1]["away_crest"] is None
    assert str(missing[1]["fixture_id"])=="1002"
    badge.side_effect=None;badge.return_value=_asset_diag_png();logs.clear()
    assert cd.send_combo(cards,"OFFLINE","-1",combo,"QA ticket","2099-03-01",logs.append)==123
    assert logs==[]
    assert dispatch.call_count==2
    assert all("names_only_away_crest" not in leg
               for leg in dispatch.call_args.args[4]["legs"])


def test_multi_asset_safe_diagnostic_failure_classes_and_redaction():
    import netrattler_candidate_dispatch as cd
    row=dict(home="QA Home",away="QA Away",fixture_id="bad:DO-NOT-LOG",
             player_name="https://example.invalid/?secret=DO-NOT-LOG",player_id="token:DO-NOT-LOG",
             player_team="QA Home",player_team_id="101",quote_id="PRIVATE-QUOTE")
    for message,reason in [
        ("Missing authentic image bytes: player:123","missing_or_size_bytes"),
        ("Provider asset must have real transparency","unsupported_transparency_format"),
        ("Undecodable authentic image: player:123","undecodable"),
        ("Provider supplied opaque or tiny asset: player:123","opaque_or_tiny"),
        ("Empty transparent provider asset: player:123","empty_transparent"),
        ("Opaque rectangular sticker masquerading as cutout: player:123","opaque_rectangle"),
        ("private provider DO-NOT-LOG","asset_loader_error")]:
        logs=[]
        cd.log_multi_asset_failure("builder",row,"player",ValueError(message),logs.append)
        assert _asset_diag_rows(logs)==[dict(family="builder",asset="player",failure_class=reason,
            home="QA Home",away="QA Away",player_team="QA Home",player_team_id="101")]
        assert not any("DO-NOT-LOG" in s or "PRIVATE-QUOTE" in s for s in logs)
    def fails(line):
        raise RuntimeError("sink unavailable")
    cd.log_multi_asset_failure("combo",row,"home",ValueError("asset"),fails)


def test_builder_optional_diagnostic_import_and_callback_failure_never_change_route(monkeypatch):
    from unittest.mock import Mock
    from netrattler_builder_cards import send_builder_card
    import netrattler_candidate_dispatch as cd
    monkeypatch.setenv("NETRATTLER_ORIGINAL_ONLY","1")
    pick=_multi_diag_pick()
    monkeypatch.setattr("netrattler_visual_gate.validate_builder",lambda p:(p,[]))
    badge=Mock(side_effect=_distinct_badge)
    photo=Mock(return_value=_asset_diag_png())
    monkeypatch.setattr(cards,"_badge_bytes",badge)
    monkeypatch.setattr(cards,"_player_photo",photo)
    dispatch=Mock(return_value=123)
    monkeypatch.setattr(cd,"dispatch",dispatch)
    monkeypatch.delattr(cd,"log_multi_asset_failure")
    logs=[]
    assert send_builder_card("OFFLINE","-1",pick,logs.append)==123
    assert logs==[]
    dispatch.assert_called_once()
    # If the optional sink is absent, or raises, the original image failure still blocks.
    photo.return_value=_asset_diag_png(False)
    assert send_builder_card("OFFLINE","-1",pick,logs.append) is None
    assert len(logs)==1 and "opaque or tiny asset: player:7001" in logs[-1]
    def broken(*args):
        raise RuntimeError("diagnostic unavailable")
    monkeypatch.setattr(cd,"log_multi_asset_failure",broken,raising=False)
    logs.clear()
    assert send_builder_card("OFFLINE","-1",pick,logs.append) is None
    assert len(logs)==1 and "opaque or tiny asset: player:7001" in logs[-1]
    dispatch.assert_called_once()

@pytest.mark.parametrize("error", [ValueError("provider rejected"), OSError("transport failed"), RuntimeError("upstream failure"), ValueError("Missing authentic image bytes: home")])
def test_goal_corner_names_only_never_converts_provider_exception(monkeypatch,error):
    from unittest.mock import Mock
    import netrattler_candidate_dispatch as cd
    from netrattler_corner_cards import send_corner_card
    monkeypatch.setenv("NETRATTLER_ORIGINAL_ONLY","1")
    monkeypatch.setattr(cd,"require_release",Mock())
    dispatch=Mock(return_value=123)
    monkeypatch.setattr(cd,"dispatch",dispatch)
    monkeypatch.setattr(cards,"_badge_bytes",Mock(side_effect=error))
    goal=_asset_diag_tip(player_id="7001",player_team_id="101")
    corner=_asset_diag_tip(market="corners",selection="OVER 9.5",home_avg_corners=6,
        away_avg_corners=5,home_avg_corners_against=4,away_avg_corners_against=5,
        expected_corners=10,corner_history_home_games=15,corner_history_away_games=15)
    corner.pop("player");corner.pop("team")
    logs=[]
    assert cards.send_scorer_card("OFFLINE","-1",goal,"2099-03-01",log=logs.append,return_id=True) is None
    assert send_corner_card("OFFLINE","-1",corner,"2099-03-01",log=logs.append) is None
    assert not any("NAMES_ONLY" in line for line in logs)
    dispatch.assert_not_called()
