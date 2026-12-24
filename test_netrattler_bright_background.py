from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock,patch
import os
import pytest
from PIL import Image,ImageChops
import netrattler_bright_background as B
import netrattler_stadium_portrait as S
import netrattler_premium_telegram_adapter as A
from test_netrattler_stadium_portrait import _sample,_crest_bytes
from netrattler_strict_delivery import verified_bright_regular_payload

def header(png):
    im=Image.open(BytesIO(png)).convert('RGB')
    assert not ImageChops.difference(im.crop(B.HEADER),S.load_master().crop(B.HEADER)).getbbox()
    return im

def preview(name,png):
    out=os.getenv('NETRATTLER_BRIGHT_QA')
    if out:
        p=Path(out);p.mkdir(parents=True,exist_ok=True);(p/(name+'-TEST.png')).write_bytes(png)

def test_background_scope_fail_closed_and_exception_thread_isolation():
    assert not B.active()
    with pytest.raises(RuntimeError):
        with B.background(B.VERSION):
            assert B.active()
            with ThreadPoolExecutor(max_workers=1) as pool:
                assert pool.submit(B.active).result() is False
            with B.background(None):
                assert not B.active()
            assert B.active()
            raise RuntimeError('scope test')
    assert not B.active()
    with pytest.raises(ValueError):
        with B.background('unknown'):
            pass
    assert not B.active()
    from netrattler_candidate_production import render
    with pytest.raises(ValueError):
        render('goal',{'card_background_version':'unknown'})

@pytest.mark.parametrize('market',sorted(S.REGULAR))
def test_regular_actual_bright_adapter_and_legacy_version(market):
    item=dict(_sample(),selection='1' if market=='1x2' else 'YES',tip_eligible=True,settlement_rule_verified=True,card_template_version=S.regular_card_version(market))
    result={'marks':{'0':'won'},'ft':'2-1','ht':'1-0'}
    raw=A.render([(market,item)],'2026-11-25',crest_provider=_crest_bytes)
    settled=A.render([(market,item)],'2026-11-25',crest_provider=_crest_bytes,result=result)
    bright=B.load_bright_master().convert('RGB')
    for p in (raw,settled):
        im=header(p);assert verified_bright_regular_payload(p,market)
        assert im.size==(S.TIGHT_DIMENSIONS if market in S.TIGHT_CARD_VERSIONS else S.DIMENSIONS)
        for box in ((0,350,23,900),(1099,350,1122,900)):
            assert not ImageChops.difference(im.crop(box),bright.crop(box)).getbbox()
    assert raw!=settled
    prior=dict(item,card_template_version=S._base_regular_version(market));assert S.can_edit_regular_layout(market,prior['card_template_version'])
    legacy=A.render([(market,prior)],'2026-11-25',crest_provider=_crest_bytes,result=result)
    assert header(legacy).size==header(settled).size
    assert ImageChops.difference(header(legacy).crop((0,350,23,900)),bright.crop((0,350,23,900))).getbbox()
    preview(market,raw);preview(market+'-settled',settled)

def test_lmg_actual_new_image_and_legacy_edit():
    from test_netrattler_lmg_card import GoalHunterCards,_QA_CREST
    import netrattler_lmg_free as free,netrattler_lmg_settle as settle
    case=GoalHunterCards();case.setUp()
    fx=dict(case.fx,home='QA HOME',away='QA AWAY',home_logo_id=1,away_logo_id=2)
    row=dict(home=fx['home'],away=fx['away'],minute=68,score='1:2',telegram_message_id=975,home_logo_source='1',away_logo_source='2')
    final=dict(score=(2,2),league='QA',home={'id':1},away={'id':2})
    reply=Mock();reply.json.return_value={'ok':True,'result':{'message_id':975,'chat':{'id':-1}}}
    with patch.dict(os.environ,{'LMG_OWNER_CLEAN_RELEASED':'1','TELEGRAM_TOKEN':'qa','TELEGRAM_GROUP_LATE_GOALS':'-1'}),patch('netrattler_lmg_owner_release.check_release',return_value=True),patch('netrattler_lmg_card.crest',side_effect=lambda _: _QA_CREST()),patch('requests.post',return_value=reply) as post:
        assert free.send_alert(fx,case.metrics)==975
        raw=post.call_args.kwargs['files']['photo'][1];header(raw)
        assert post.call_args.args[0].endswith('/sendPhoto');assert 'caption' not in post.call_args.kwargs['data']
        settle.edit_original(dict(row,message_kind='owner_bright_png_v2'),final,True)
        graded=post.call_args.kwargs['files']['result_photo'][1];header(graded)
        assert post.call_args.args[0].endswith('/editMessageMedia');assert post.call_args.kwargs['data']['message_id']==975
        settle.edit_original(dict(row,message_kind='owner_clean_png'),final,True)
        legacy=post.call_args.kwargs['files']['result_photo'][1]
    assert raw!=graded and legacy!=graded and not B.active()
    assert ImageChops.difference(Image.open(BytesIO(legacy)).convert('RGB').crop((0,350,20,900)),B.load_bright_master().convert('RGB').crop((0,350,20,900))).getbbox()
    preview('last_minute_goal',raw);preview('last_minute_goal-settled',graded)

def test_bright_player_props_quote_once_and_legacy_keeps_old_pixels():
    from test_netrattler_clean_card_renderer import _for_category, NOW
    from test_netrattler_five_owner_dynamic_qa import crest
    import netrattler_candidate_production as P
    import netrattler_master_cards as M
    item=_for_category('player_props')
    item.update(ticket_id='OFFLINE-ONLY-player',bookmaker='Pinnacle',quote_observed=True,price_estimated=False,
                home_crest=crest(),away_crest=crest((10,100,230,255)),
                player_id='p10',player_name='QA Player',confirmed_starter=True,
                player_team_id=item['home_id'],player_team=item['home'],
                player_photo_source='OFFLINE-MOCK-ASSET',player_photo=crest((100,200,20,255)),stats={})
    with patch.object(M,'_text',wraps=M._text) as labels:
        new=P.render('player_props',dict(item,card_background_version=B.VERSION),now=NOW)
        text=[str(c.args[2]) for c in labels.call_args_list]
    assert text.count('QUOTE')==1
    with patch.object(M,'_text',wraps=M._text) as labels:
        old=P.render('player_props',item,now=NOW)
        old_text=[str(c.args[2]) for c in labels.call_args_list]
    assert old_text.count('QUOTE')==2 and new!=old
    header(new);preview('player_props',new)

def test_bright_booking_player_uses_versioned_original_receipt():
    from test_netrattler_clean_card_renderer import _for_category, NOW
    from test_netrattler_five_owner_dynamic_qa import crest
    import netrattler_candidate_production as P
    item=_for_category('fouls_cards')
    item.update(ticket_id='OFFLINE-ONLY-booking',bookmaker='Pinnacle',quote_observed=True,price_estimated=False,
                home_crest=crest(),away_crest=crest((10,100,230,255)),
                category='yellow_cards',line=.5,market='QA Player will get yellow card - yes',
                selection='QA Player will get yellow card - yes',player_id='p10',player_name='QA Player',
                confirmed_starter=True,player_team_id=item['home_id'],player_team=item['home'],
                player_photo_source='OFFLINE-MOCK-ASSET',player_photo=crest((100,200,20,255)),stats={})
    fake=Mock();fake._send_photo.return_value=77
    saved=[]
    assert P.send(fake,'OFFLINE','OFFLINE','fouls_cards',item,now=NOW,reserve=lambda _:True,confirm=lambda state:saved.append(state) is None)==77
    assert saved[0]['original']['booking_layout']=='floating-l15-v1'
    assert saved[0]['original']['card_background_version']==B.VERSION
    raw=fake._send_photo.call_args.args[3]
    header(raw);preview('booking_player',raw)
