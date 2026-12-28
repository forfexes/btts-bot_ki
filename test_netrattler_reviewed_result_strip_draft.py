from copy import deepcopy
from hashlib import sha256
from io import BytesIO
from PIL import Image, ImageDraw, ImageFont, ImageChops
from netrattler_reviewed_result_strip_draft import (render_reviewed_result_strip, proposal_digest,
    outside_digest, SIZE, ROI, OLD_STATUS, TEMPLATES)
from netrattler_reviewed_basic_original_offline import review_basic_original

def fixture(template,score=(0,2),size=SIZE):
    tip={"tip_id":"synthetic-preview-only","telegram_chat_id":"-1001234567890","telegram_msg_id":123,
         "market":"btts","tip":"YES","status":"pending","date":"2026-01-15","time":"15:00",
         "league":"Synthetic test league","match":"Test Home vs Test Away","odds":"1.742"}
    entry={k:tip[k] for k in ("market","tip","date","time","league","match","odds")}
    entry.update(oddsYes="1.742", _kickoff="2026-01-15T14:00:00Z",
                 commence_time="2026-01-15T23:00:00+09:00", card_template_version=template)
    card={"chat_id":tip["telegram_chat_id"],"message_id":tip["telegram_msg_id"],"match":tip["match"],
          "card_date":tip["date"],"entries":[["btts",entry]],"result":None}
    visual={"reviewed":True,"chat_id":card["chat_id"],"message_id":card["message_id"],"tip_id":tip["tip_id"],
            "date":tip["date"],"time":tip["time"],"league":tip["league"],"match":tip["match"],
            "market":"btts","selection":"YES","status":"pending","caption":"@prophunter","display_odds":"1.74"}
    official={"reviewed":True,"status":"FT","league":tip["league"],"home":"Test Home","away":"Test Away",
              "kickoff":"2026-01-15T14:00:00Z","home_score":score[0],"away_score":score[1],
              "url":"https://example.invalid/synthetic-only"}
    proposal=review_basic_original(tip,card,visual,official)
    assert proposal
    # Synthetic artwork explicitly not a production card.
    im=Image.new("RGB",size,(20,36,56)); d=ImageDraw.Draw(im)
    font=ImageFont.truetype("DejaVuSans-Bold.ttf",19)
    d.text((40,60),"SYNTHETIC OFFLINE TEST – NO REAL TIP",font=font,fill="#F4F9FF")
    d.rounded_rectangle((38,617,689,665),radius=10,fill=(5,17,34),outline="#268CEC",width=1)
    d.text((58,640),"AUSWERTUNG",font=font,fill="#65DDFF",anchor="lm")
    d.text((670,640),"OFFEN",font=font,fill="#F4F9FF",anchor="rm",stroke_width=1,stroke_fill="#06101C")
    raw=BytesIO();im.save(raw,format="JPEG",quality=95)
    value=raw.getvalue()
    source=Image.open(BytesIO(value)).convert("RGB")
    review={"reviewed":True,"original_photo_verified":True,"roi_reviewed":True,"source_status":"pending",
            "template":template,"chat_id":proposal["chat_id"],"message_id":proposal["message_id"],
            "tip_id":proposal["tip_id"],"caption":proposal["original_caption"],"source_sha256":sha256(value).hexdigest(),
            "source_size":list(SIZE),"roi":list(ROI),"old_status_bounds":list(OLD_STATUS),
            "proposal_sha256":proposal_digest(proposal)}
    if source.size==SIZE:
        review.update(outside_rgb_sha256=outside_digest(source),roi_rgb_sha256=sha256(source.crop(ROI).tobytes()).hexdigest())
    return value,{"tip":tip,"card":card,"visual":visual,"official":official,"alternatives":(),
                  "proposal":proposal,"media_review":review}

def reject(raw,kw):
    try:render_reviewed_result_strip(raw,**kw)
    except (ValueError,OSError):return
    raise AssertionError("invalid original accepted")

def run_tests():
    checked=0
    for template in sorted(TEMPLATES):
        for score,want in [((0,2),"VERLOREN · 0:2"),((0,0),"VERLOREN · 0:0"),((3,1),"GEWONNEN · 3:1")]:
            raw,keys=fixture(template,score)
            result=render_reviewed_result_strip(raw,**keys)
            assert result["preview_only"] is True and result["can_send"] is False
            assert result["label"]==want
            before=Image.open(BytesIO(raw)).convert("RGB")
            after=Image.open(BytesIO(result["preview_png"]))
            assert after.format=="PNG" and after.size==SIZE
            assert outside_digest(before)==outside_digest(after)
            diff=ImageChops.difference(before,after).getbbox()
            assert diff and ROI[0]<=diff[0]<diff[2]<=ROI[2] and ROI[1]<=diff[1]<diff[3]<=ROI[3]
            # Left label, strip borders, original footer and all other fields untouched.
            assert before.crop((38,617,399,665)).tobytes()==after.crop((38,617,399,665)).tobytes()
            assert before.crop((0,666,727,800)).tobytes()==after.crop((0,666,727,800)).tobytes()
            checked+=1
    raw,base=fixture(sorted(TEMPLATES)[0])
    for key in ("reviewed","original_photo_verified","roi_reviewed","source_status","template",
                "chat_id","message_id","tip_id","caption","source_sha256","source_size","roi",
                "old_status_bounds","proposal_sha256","outside_rgb_sha256","roi_rgb_sha256"):
        for val in (None,False,"wrong"):
            kw=deepcopy(base);kw["media_review"][key]=val;reject(raw,kw);checked+=1
    for inner,key,val in [
        ("tip","tip_id","changed"),("tip","odds","2.00"),("tip","status","win"),
        ("card","result",{}),("visual","status","loss"),("visual","reviewed",1),
        ("official","status","pending"),("official","kickoff","2026-01-15T13:00Z"),
        ("proposal","sporting_status","void"),("proposal","away_score",True),
        ("proposal","home_score",False),("proposal","message_id",999),
        ("proposal","original_caption","different")]:
        kw=deepcopy(base);kw[inner][key]=val;reject(raw,kw);checked+=1
    kw=deepcopy(base);kw["card"]["entries"].append(deepcopy(kw["card"]["entries"][0]));reject(raw,kw);checked+=1
    kw=deepcopy(base);kw["alternatives"]=[dict(kw["official"],away_score=3)];reject(raw,kw);checked+=1
    raw2,kw=fixture("unsupported-card");reject(raw2,kw);checked+=1
    raw2,kw=fixture(sorted(TEMPLATES)[0],size=(728,800));reject(raw2,kw);checked+=1
    reject(raw+b"extra",base);checked+=1
    assert checked==72,checked
    return render_reviewed_result_strip(raw,**base)["preview_png"]

if __name__=="__main__":
    preview=run_tests()
    print("Synthetic offline strip: 72 checks passed; no original or live operation")
