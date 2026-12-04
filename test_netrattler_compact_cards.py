from datetime import datetime,timezone
from netrattler_compact_cards import _observed_stats

def test_live_score_is_never_duplicated_from_stats_feed():
    now=datetime(2026,12,4,19,tzinfo=timezone.utc)
    d=dict(current_score="0:0",fixture_id="one",stats={
        "stat_1":dict(value="3:1",event_id="one",source="delayed",observed_at=now),
        "stat_2":dict(value="5 · 6",event_id="one",source="scout",observed_at=now),
        "stat_3":dict(value="44% · 56%",event_id="different",source="scout",observed_at=now)})
    assert _observed_stats(d,now,"live_halftime")==[("SCHUESSE / XG","5 · 6")]


def test_telegram_paper_plane_and_handle_share_one_footer_below_result(monkeypatch):
    from PIL import Image,ImageChops
    import netrattler_compact_cards as m
    calls=[]
    real=m._text
    def track(image,xy,value,*args,**kwargs):
        calls.append((xy,value))
        return real(image,xy,value,*args,**kwargs)
    monkeypatch.setattr(m,"_text",track)
    im=Image.new("RGBA",(m.W,m.H),(5,15,28,255))
    original=im.copy()
    raw=m._finish(im,original,"OFFEN")
    assert len(raw)>100
    handle,= [(xy,value) for xy,value in calls if value=="@prophunter"]
    assert handle[0][1] > next(xy[1] for xy,value in calls if value=="AUSWERTUNG")
    px,py=handle[0]
    icon_box=(px-51,py-17,px-13,py+17)
    assert ImageChops.difference(im.crop(icon_box).convert("RGB"),original.crop(icon_box).convert("RGB")).getbbox()
    assert not ImageChops.difference(im.crop((0,1342,m.W,m.H)).convert("RGB"),original.crop((0,1342,m.W,m.H)).convert("RGB")).getbbox()
