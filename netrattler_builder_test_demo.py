"""Isolated, one-photo NETRATTLER PROP BUILDER transport test; no betting data."""
import argparse
import hashlib
import hmac
import json
import os
import re
from pathlib import Path
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont
import requests

from netrattler_telegram_demo import MARK, DemoError, approval_digest, build_plan, send_plan

ROOT = Path(__file__).resolve().parent
ASSET = ROOT / "assets/premium_master/netrattler_combo_stadium_20261224.png"
ASSET_SHA256 = "1246b80eeae7cfa87ada45bf0885ef7a49f4aed741687654734e2d0177dcbcd9"
ROUTE = "TELEGRAM_GROUP_BUILDER"
TITLE = "PROP BUILDER"
LABELS = (
    "PROP BUILDER", "TEST – KEIN TIPP", "NUR VERSANDTEST",
    "TEST-SPIELER A", "PLATZHALTER – KEINE AUSWAHL",
    "TEST-SPIELER B", "PLATZHALTER – KEINE AUSWAHL",
    "KEINE QUOTE · KEIN EINSATZ", "KEIN ECHTES SPIEL · KEINE PROGNOSE",
    "TEST – KEIN TIPP",
)


def render_test(asset_path=ASSET):
    raw = asset_path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != ASSET_SHA256:
        raise DemoError("Approved background digest mismatch")
    with Image.open(BytesIO(raw)) as source:
        if source.format != "PNG" or source.size != (1122, 1402):
            raise DemoError("Approved background has unexpected dimensions")
        canvas = source.convert("RGB")
    d = ImageDraw.Draw(canvas)
    gold, cyan, dark, white = "#FFD365", "#63D7FF", "#081525", "#F5FAFF"
    def panel(y0, y1, edge, fill=dark):
        points = [(105,y0), (1042,y0), (1017,y1), (80,y1)]
        d.polygon(points, fill=fill)
        d.line(points + [points[0]], fill=edge, width=5, joint="curve")
    def text(value, y, size, color=white):
        font=ImageFont.truetype("DejaVuSansCondensed-Bold.ttf", size)
        while d.textbbox((561,y),value,font=font,anchor="mm")[2] > 1005:
            size-=1
            if size < 20: raise DemoError("Test card text does not fit")
            font=ImageFont.truetype("DejaVuSansCondensed-Bold.ttf",size)
        d.text((561,y),value,font=font,anchor="mm",fill=color)
    panel(277,384,gold,gold); text(LABELS[0],330,60,dark)
    panel(409,560,gold); text(LABELS[1],460,67,gold); text(LABELS[2],519,36)
    panel(601,779,cyan); text(LABELS[3],662,52); text(LABELS[4],728,38,cyan)
    panel(815,993,cyan); text(LABELS[5],875,52); text(LABELS[6],941,38,cyan)
    panel(1035,1200,gold); text(LABELS[7],1091,42,gold); text(LABELS[8],1148,37)
    panel(1238,1355,gold,gold); text(LABELS[9],1296,54,dark)
    out=BytesIO(); canvas.save(out,format="PNG")
    return out.getvalue()


def create_preview(directory, *, asset_path=ASSET):
    # A dedicated new directory never accepts external/manually supplied cards.
    directory.mkdir(parents=True, exist_ok=False)
    (directory / "builder-test.png").write_bytes(render_test(asset_path))
    (directory / "manifest.json").write_text(
        json.dumps({"version": 1, "cards":[{"family":"builder","file":"builder-test.png"}]})+"\n",
        encoding="utf-8",
    )


def bound_digest(plan, token, env):
    # Bind the old exact route/PNG digest to the declared caption, title and
    # exact checked-out main commit; another code stand must never reuse it.
    sha=env.get("GITHUB_SHA","")
    if re.fullmatch(r"[0-9a-f]{40}", sha) is None:
        raise DemoError("Exact GitHub code stand required")
    payload=json.dumps([approval_digest(plan,token), TITLE, MARK, sha],separators=(",",":")).encode()
    return hmac.new(token.encode(),payload,hashlib.sha256).hexdigest()


class SingleBuilderTransport:
    """Additional one-shot strict validation; legacy demo send_plan remains unchanged."""
    def __init__(self, session, chat):
        self.session=session
        self.chat=chat
        self.attempted=0

    def post(self, url, **kwargs):
        method=url.rsplit("/",1)[-1]
        expected=("getChat","sendPhoto")
        if self.attempted>=len(expected) or method!=expected[self.attempted]:
            raise DemoError("Unexpected Builder transport operation")
        if method=="getChat":
            if kwargs.get("json")!={"chat_id":self.chat}:
                raise DemoError("Unexpected Builder destination")
        else:
            if kwargs.get("data")!={"chat_id":self.chat,"caption":MARK,"disable_notification":"true"}:
                raise DemoError("Unexpected Builder payload")
        self.attempted+=1
        reply=self.session.post(url,allow_redirects=False,**kwargs)
        payload=reply.json()
        if (type(reply.status_code) is not int or not 200<=reply.status_code<300
            or reply.ok is not True or not isinstance(payload,dict) or payload.get("ok") is not True
            or not isinstance(payload.get("result"),dict)):
            raise DemoError("Unconfirmed Builder transport")
        result=payload["result"]
        if method=="getChat":
            if (type(result.get("id")) is not int or result["id"]!=self.chat
                or result.get("type") not in {"group","supergroup"} or result.get("title")!=TITLE):
                raise DemoError("Builder target not verified")
        else:
            chat=result.get("chat"); photo=result.get("photo")
            if (type(result.get("message_id")) is not int or result["message_id"]<=0
                or not isinstance(chat,dict) or type(chat.get("id")) is not int or chat["id"]!=self.chat
                or ("title" in chat and chat["title"]!=TITLE)
                or ("type" in chat and chat["type"] not in {"group","supergroup"})
                or result.get("caption")!=MARK or not isinstance(photo,list) or not photo
                or any(not isinstance(p,dict) or not isinstance(p.get("file_id"),str)
                       or not p["file_id"].strip() or not isinstance(p.get("file_unique_id"),str)
                       or not p["file_unique_id"].strip() or type(p.get("width")) is not int
                       or type(p.get("height")) is not int or p["width"]<=0 or p["height"]<=0 for p in photo)):
                raise DemoError("Unconfirmed Builder image")
            largest=max(photo,key=lambda p:p["width"]*p["height"])
            w,h=largest["width"],largest["height"]
            # Telegram may preserve the source dimensions or downscale to a
            # 1280-pixel long edge, retaining aspect within one pixel. Other
            # dimensions are ambiguous and never trigger a retry.
            if (w,h)!=(1122,1402) and not (h==1280 and abs(w-1122*1280/1402)<=1):
                raise DemoError("Unconfirmed Builder image dimensions")
        return reply


def run(directory, env, *, session_factory=requests.Session, output=print, asset_path=ASSET):
    create_preview(directory, asset_path=asset_path)
    # Do not even supply other route variables to the existing demo planner.
    plan, _ = build_plan(directory, {ROUTE: env.get(ROUTE, "")})
    if len(plan)!=1 or plan[0][:2]!=("builder",ROUTE):
        raise DemoError("Kein eindeutiges Builder-Ziel; nichts gesendet.")
    token=(env.get("TELEGRAM_TOKEN") or "").strip()
    if not token: raise DemoError("Telegram-Zugang fehlt; nichts gesendet.")
    digest=bound_digest(plan,token,env)
    output("VORSCHAU: builder → "+ROUTE)
    output("VORSCHAU_SHA256="+digest)
    if env.get("NETRATTLER_DEMO_APPLY")!="true":
        output("Nur Vorschau. Nichts gesendet.")
        return
    if (env.get("GITHUB_REF")!="refs/heads/main"
        or env.get("GITHUB_EVENT_NAME")!="workflow_dispatch"
        or env.get("GITHUB_RUN_ATTEMPT")!="1"
        or env.get("GITHUB_REPOSITORY_OWNER","").casefold()!="forfexes"
        or env.get("GITHUB_ACTOR","").casefold()!="forfexes"
        or env.get("GITHUB_TRIGGERING_ACTOR","").casefold()!="forfexes"):
        raise DemoError("Nur manuelle einmalige Owner-Freigabe auf Main; nichts gesendet.")
    if not hmac.compare_digest(env.get("NETRATTLER_DEMO_DIGEST",""),digest):
        raise DemoError("Freigabe-Digest stimmt nicht mit Vorschau überein.")
    with session_factory() as session:
        # Explicit zero transport retries, in addition to the one-shot adapter.
        session.mount("https://",requests.adapters.HTTPAdapter(max_retries=0))
        session.mount("http://",requests.adapters.HTTPAdapter(max_retries=0))
        send_plan(plan,token,session=SingleBuilderTransport(session,plan[0][2]),output=output)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--directory",required=True,type=Path)
    args=parser.parse_args()
    try:
        run(args.directory,os.environ)
    except DemoError as exc:
        raise SystemExit(str(exc)) from None
    except Exception:
        raise SystemExit("Builder-Test gescheitert. Keine automatische Wiederholung.") from None


if __name__=="__main__":
    main()
