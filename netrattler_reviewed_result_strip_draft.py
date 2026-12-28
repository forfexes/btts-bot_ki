"""Proposed offline-only exact BTTS original-image result strip.

Not a production route. Requires independently reviewed exact original photo
and existing review_basic_original proof. The input JPEG is never modified.
Only a narrow status-region crop is replaced in a new lossless RGB PNG.
"""
from __future__ import annotations
from hashlib import sha256
from io import BytesIO
import json
from PIL import Image, ImageDraw, ImageFont
from netrattler_reviewed_basic_original_offline import review_basic_original

SIZE = (727, 800)
ROI = (400, 625, 680, 657)  # reviewed half-open right-hand result area only
OLD_STATUS = (595, 628, 674, 653)  # independently reviewed OFFEN bounds + padding
ANCHOR = (670, 640)
TEMPLATES = {
    "compact-btts-20261220-tight", "compact-btts-20261220-tight-bright-20261224",
}
# Existing compact card renderer: #7DE8AE/#FF909D, bold DejaVuSans,
# #06101C stroke and the existing deep-blue result-box palette.
COLORS = {"win": "#7DE8AE", "loss": "#FF909D"}
BG = (5, 17, 34)


def proposal_digest(proposal):
    return sha256(json.dumps(proposal, sort_keys=True, separators=(",", ":"),
                             ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def outside_digest(im):
    if im.mode != "RGB" or im.size != SIZE:
        raise ValueError("original RGB geometry mismatch")
    l,t,r,b=ROI
    w,h=SIZE
    parts=[im.crop(box).tobytes() for box in
           ((0,0,w,t),(0,t,l,b),(r,t,w,b),(0,b,w,h))]
    return sha256(b"".join(len(x).to_bytes(8,"big")+x for x in parts)).hexdigest()


def _matches(actual, expected):
    return isinstance(actual,dict) and all(
        type(actual.get(k)) is type(v) and actual[k] == v for k,v in expected.items())


def _inside(rect, bounds):
    l,t,r,b=rect
    a,c,d,e=bounds
    return a<=l<r<=d and c<=t<b<=e


def render_reviewed_result_strip(raw, *, tip, card, visual, official,
                                 alternatives, proposal, media_review):
    """Return a preview only; no persistence, Telegram, source or DB calls."""
    if not isinstance(proposal,dict) or not isinstance(raw,bytes) or len(raw)>5_000_000:
        raise ValueError("invalid exact input")
    exact=review_basic_original(tip,card,visual,official,alternatives)
    if exact is None or set(exact) != set(proposal) or not _matches(proposal,exact):
        raise ValueError("exact original-review proposal mismatch")
    if proposal["market"] != "btts" or proposal["template"] not in TEMPLATES:
        raise ValueError("unsupported historical layout")
    if proposal["sporting_status"] not in COLORS:
        raise ValueError("unsupported verified status")
    if proposal["original_caption"] != "@prophunter":
        raise ValueError("original caption mismatch")
    source_sha=sha256(raw).hexdigest()
    expected={"reviewed":True,"original_photo_verified":True,"roi_reviewed":True,
              "source_status":"pending","template":proposal["template"],
              "chat_id":proposal["chat_id"],"message_id":proposal["message_id"],
              "tip_id":proposal["tip_id"],"caption":proposal["original_caption"],
              "source_sha256":source_sha,"source_size":list(SIZE),
              "roi":list(ROI),"old_status_bounds":list(OLD_STATUS),
              "proposal_sha256":proposal_digest(proposal)}
    if not _matches(media_review,expected):
        raise ValueError("missing exact original-media review")
    with Image.open(BytesIO(raw)) as opened:
        if opened.format!="JPEG" or opened.size!=SIZE or opened.mode!="RGB":
            raise ValueError("unsupported original photo geometry")
        # Do not rotate/crop: the review coordinates are literal decoded pixels.
        if opened.getexif().get(274,1)!=1:
            raise ValueError("unsupported original orientation")
        original=opened.copy()
    if media_review.get("outside_rgb_sha256")!=outside_digest(original):
        raise ValueError("original outside-ROI digest mismatch")
    old_region=original.crop(ROI)
    if media_review.get("roi_rgb_sha256")!=sha256(old_region.tobytes()).hexdigest():
        raise ValueError("original result region digest mismatch")

    hs,away=proposal["home_score"],proposal["away_score"]
    if any(type(v) is not int or not 0<=v<=99 for v in (hs,away)):
        raise ValueError("unsupported final score")
    sporting="win" if hs>0 and away>0 else "loss"
    if sporting!=proposal["sporting_status"]:
        raise ValueError("contradictory sporting result")
    label=("GEWONNEN" if sporting=="win" else "VERLOREN")+f" · {hs}:{away}"
    font=ImageFont.truetype("DejaVuSans-Bold.ttf",19)
    d=ImageDraw.Draw(old_region)
    local_anchor=(ANCHOR[0]-ROI[0],ANCHOR[1]-ROI[1])
    # Bound old text and new stroke to the reviewed status slot.
    text_box=d.textbbox(local_anchor,label,font=font,anchor="rm",stroke_width=1)
    global_box=(text_box[0]+ROI[0]-2,text_box[1]+ROI[1]-2,
                text_box[2]+ROI[0]+2,text_box[3]+ROI[1]+2)
    patch=(min(global_box[0],OLD_STATUS[0]),min(global_box[1],OLD_STATUS[1]),
           max(global_box[2],OLD_STATUS[2]),max(global_box[3],OLD_STATUS[3]))
    if not _inside(patch,ROI):
        raise ValueError("result text would leave reviewed status strip")
    local=(patch[0]-ROI[0],patch[1]-ROI[1],patch[2]-ROI[0],patch[3]-ROI[1])
    # Use the approved result-box palette only within the reviewed region.
    # No sampled/cloned artwork or invented crest.
    old_region.paste(BG,local)
    d.text(local_anchor,label,anchor="rm",font=font,fill=COLORS[sporting],
           stroke_width=1,stroke_fill="#06101C")
    candidate=original.copy()
    candidate.paste(old_region,(ROI[0],ROI[1]))
    if outside_digest(candidate)!=outside_digest(original):
        raise ValueError("outside result region changed")
    output=BytesIO()
    candidate.save(output,format="PNG")
    payload=output.getvalue()
    with Image.open(BytesIO(payload)) as decoded:
        if decoded.format!="PNG" or outside_digest(decoded)!=outside_digest(original):
            raise ValueError("lossless output outside result strip mismatch")
    return {"preview_png":payload,"label":label,"source_sha256":source_sha,
            "outside_rgb_sha256":outside_digest(original),
            "preview_sha256":sha256(payload).hexdigest(),"changed_box":patch,
            "preview_only":True,"can_send":False}
