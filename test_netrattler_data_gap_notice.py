import os
os.environ["SETTLEMENT_TG_TEXT_SUMMARY"]="1"
import netrattler_settlement_v16_final as s


def row():
    return dict(status='void', reason='void: kein Ergebnis nach 3 Tagen verfuegbar (Liga ohne Datenquelle)',
                market_group='builder', profit=0, tip_date='2026-10-28', settled_at=s.TODAY.isoformat(),
                settlement_id='test',tip_id='test',raw={},
                tip_payload={'telegram_msg_id':123,'telegram_chat_id':'test-chat','message_text':'Original pick'})


def test_data_gap_is_a_notice_not_sporting_void_or_profit():
    r=row()
    assert s._data_gap_notice(r) and not s._original_update_allowed(r)
    assert not s._writes_to_source(r)
    assert not s._confirmed_all_void(r)
    text=s.format_direct_summary(r)
    assert 'Daten fehlen' in text and 'Nicht in Trefferquote oder ROI' in text
    assert 'VOID' not in text and 'Units' not in text and 'Miss' not in text
    assert not s._original_update_allowed({'status':'pending'})
    assert not s._original_update_allowed({'status':'void','reason':'unknown'})


def test_data_gap_never_edits_published_tip_or_changes_profit(monkeypatch):
    edits=[];receipts=[]
    monkeypatch.setattr(s,'telegram_edit',lambda chat,mid,text:edits.append((chat,mid,text)) or True)
    monkeypatch.setattr(s,'sb_patch',lambda *args:receipts.append(args) or True)
    monkeypatch.setattr(s,'BUILDER_RESULT_IN_TIP',True)
    r=row()
    assert s.retry_unedited_originals([r],[])==(0,0)
    assert not edits and not receipts
    assert r['raw'].get('telegram_edit_ok') is not True


def test_scorer_void_without_legs_reason_only_blocks_original_telegram_post(monkeypatch):
    # The historic reason string was not an affirmative native DNP receipt.
    # Preserve the old status, but do not edit or write the source from it.
    r = dict(status="void",
             reason="void: Spieler ohne Einsatz (Spiel in Spielerdaten, Spieler nicht gelistet)",
             market_group="scorer", legs_payload=[], tip_date=s.TODAY.isoformat(),
             settled_at=s.NOW.isoformat(), settlement_id="scorer-no-play",
             tip_id="scorer-no-play", profit=0, raw={},
             tip_payload={"telegram_msg_id":789,
                          "telegram_chat_id":"test-chat",
                          "message_text":"Original Goal Hunter Tipp",
                          "match":"Cardiff vs Millwall",
                          "player_name":"Jack Moylan"},
             result_home=0,result_away=1)
    assert not s._confirmed_scorer_no_appearance(r)
    assert not s._original_update_allowed(r) and not s._writes_to_source(r)
    edits = []; receipts=[]; image_edits=[]
    monkeypatch.setattr(s, "telegram_edit", lambda *args: edits.append(args) or True)
    monkeypatch.setattr(s, "sb_patch", lambda *args, **kwargs: receipts.append(args) or True)
    assert s.retry_unedited_originals([r], []) == (0, 0)
    import netrattler_stats_match_cards as cards
    monkeypatch.setattr(cards,"update_cards_with_results",lambda *a,**k:image_edits.append(a) or 1)
    assert s.send_result_cards([r])==0
    assert not edits and not receipts and not image_edits
    assert r["status"]=="void" and r["raw"].get("telegram_edit_ok") is not True
    # Administrative data-gap notices remain unknown, not "nicht eingesetzt".
    admin=dict(r,reason="void: kein Ergebnis nach 3 Tagen verfuegbar")
    assert s.send_result_cards([admin])==1
    assert image_edits[0][1][0]["status"]=="pending"
    assert "ohne Einsatz" not in str(image_edits[0][1][0].get("caption"))


def test_only_exact_scorer_nonappearance_is_eligible_for_void_edit():
    assert not s._confirmed_scorer_no_appearance({
        "status":"void","market_group":"scorer","reason":"void: Player-Stats fehlen"})
    assert not s._confirmed_scorer_no_appearance({
        "status":"void","market_group":"scorer",
        "reason":"void: Spieler ohne Einsatz (Spiel in Spielerdaten, Spieler nicht gelistet)",
        "legs_payload":[{"status":"pending"}]})
    assert not s._confirmed_scorer_no_appearance({
        "status":"pending","market_group":"scorer",
        "reason":"void: Spieler ohne Einsatz (Spiel in Spielerdaten, Spieler nicht gelistet)"})


def test_historical_scorer_void_transport_receipt_survives_only_identical_settlement():
    row = dict(status="void", market_group="scorer",
               reason="void: Spieler ohne Einsatz (Spiel in Spielerdaten, Spieler nicht gelistet)",
               settlement_id="s-void", tip_id="t-void", telegram_chat_id="chat",
               telegram_msg_id=123, legs_payload=[], profit=0, reason_code="no_play",
               result_home=1, result_away=0, raw={},
               source_table="tips",tip_payload={"id":12345})
    older = dict(row, raw={"telegram_edit_ok":True,
                           "telegram_edit_attempts":1,
                           "telegram_edited_at":"2026-11-18T10:00:00+00:00"})
    assert s.preserve_telegram_edit_receipts([row],[older]) == 1
    assert row["raw"]["telegram_edit_ok"] is True
    assert not s._original_update_allowed(row) and not s._writes_to_source(row)
    for change in ({"source_table":"other"},{"tip_payload":{"id":12346}},
                   {"tip_payload":{}},{"telegram_msg_id":124},{"telegram_chat_id":"other"},
                   {"result_home":2},{"reason":"void: other"},{"status":"loss"},
                   {"raw":{"result_fixture_id":"changed"}}):
        altered=dict(row,raw={})
        altered.update(change)
        assert s.preserve_telegram_edit_receipts([altered],[older])==0
        assert altered["raw"].get("telegram_edit_ok") is not True


def test_pending_scorer_image_can_revert_bad_old_result():
    import inspect
    code=inspect.getsource(s.send_result_cards)
    assert 'st not in {"void", "pending"}' in code


def test_candidate_ledger_unavailable_never_falls_back_to_legacy_caption(monkeypatch):
    import netrattler_candidate_dispatch as dispatch
    def unavailable(*args):
        raise RuntimeError("ledger unavailable")
    monkeypatch.setattr(dispatch,"candidate_state",unavailable)
    edits=[]
    monkeypatch.setattr(s,"telegram_edit",lambda *args:edits.append(args) or True)
    r=dict(status="win",market_group="scorer",tip_payload={
        "telegram_msg_id":123,"telegram_chat_id":"-123","message_text":"Original pick"})
    assert s.edit_original_tip(r) is False
    assert not edits
    assert s._LAST_EDIT_ERROR["last"]=="candidate original image update deferred"
