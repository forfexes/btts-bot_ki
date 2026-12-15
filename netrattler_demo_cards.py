"""Offline NETRATTLER examples. No secrets, network, bot sends or current picks."""
import argparse
import json
from hashlib import sha256
from base64 import b64decode
from datetime import datetime, timedelta, timezone
import os
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from netrattler_candidate_production import render
from netrattler_premium_telegram_adapter import render as regular_render
from last_minute_owner_20261122.live_data_bridge import make_live

ROOT = Path(__file__).resolve().parent
CRESTS = ROOT / "assets" / "club_crests"
CLUBS = (
    ("Bristol City", "bristol_city"),
    ("West Ham United", "west_ham_united"),
    ("Beerschot", "beerschot"),
    ("RFC Seraing", "rfc_seraing"),
    ("Buriram United", "buriram_united"),
    ("Ayutthaya United", "ayutthaya_united"),
    ("Inter Kashi", "inter_kashi"),
    ("NorthEast United", "northeast_united"),
    ("Club Africain", "club_africain"),
    ("JS El Omrane", "js_el_omrane"),
)
REGULAR = {"btts": "btts", "over": "over25", "btts_halftime": "btts_ht",
           "over_halftime": "over15_ht", "match_result": "1x2", "var": "var", "combo_btts":"combo"}


def badge(name):
    return (CRESTS / (dict(CLUBS)[name] + ".png")).read_bytes()


def image(name):
    with Image.open(BytesIO(badge(name))) as im:
        return im.convert("RGBA")


def watermark(payload):
    with Image.open(BytesIO(payload)) as raw:
        w, h = raw.size
        sheet = Image.new("RGB", (w, h+84), "#101827")
        sheet.paste(raw.convert("RGB"), (0,84))
    d = ImageDraw.Draw(sheet)
    font = ImageFont.truetype("DejaVuSans-Bold.ttf", min(35, w//28))
    d.text((w//2,42), "TEST · KEIN ECHTER TIPP", anchor="mm", fill="#ffdd64", font=font)
    out = BytesIO()
    sheet.save(out, format="PNG")
    return out.getvalue()


def load_bowen(path, digest):
    """Verify the locally approved transparent edit of the CC0 Bowen photo.

    Source: https://commons.wikimedia.org/wiki/File:Jarrod_Bowen,_Paco_Jemez_and_Jean-Clair_Todibo_04032026_(1).jpg
    The editor must confirm identity and preserve the photo subject before pinning bytes.
    """
    if not path and not digest:
        return None
    if path is None or digest is None:
        raise ValueError("Both approved Bowen PNG and its SHA256 are required")
    raw = path.read_bytes()
    if path.suffix == ".b64":
        raw = b64decode(raw.strip(), validate=True)
    if sha256(raw).hexdigest() != digest.lower():
        raise ValueError("Bowen portrait SHA256 mismatch")
    with Image.open(BytesIO(raw)) as asset:
        if asset.format != "PNG" or "A" not in asset.getbands() or min(asset.size) < 80:
            raise ValueError("Bowen must be a genuine transparent PNG")
        low, high = asset.getchannel("A").getextrema()
        if low != 0 or high < 100:
            raise ValueError("Bowen portrait has no verified visible floating artwork")
        return asset.copy()


def player_record(family,bowen):
    """Official 7 Jan 2024 West Ham–Bristol example; mock quotes/forms, not historical picks."""
    from test_netrattler_five_owner_dynamic_qa import one
    now = datetime(2024,1,7,13,0,tzinfo=timezone.utc)
    home,away = "West Ham United","Bristol City"
    row = dict(one("DEMO-BOWEN-2024"),home=home,away=away,home_crest=image(home),
               away_crest=image(away),quote_id="DEMO-Q-"+family,ticket_id="OFFLINE-"+family,
               kickoff=now+timedelta(hours=1),quote_observed_at=now-timedelta(seconds=20),
               bookmaker="Pinnacle",bookmaker_odds=1.87,player_name="Jarrod Bowen",
               player_id="DEMO-BOWEN",player_team_id="H1",confirmed_starter=True,
               player_photo_source="Wikimedia CC0; edited background only",player_photo=bowen,
               probability=58,stats={})
    if family=="goal":
        row.update(market="GOAL SCORER",selection="PLAYER TO SCORE",goal_layout="floating-l15-v1")
    elif family=="player_props":
        row.update(market="PLAYER SHOTS",selection="PLAYER SHOTS OVER 2.5")
    else:
        row.update(market="Jarrod Bowen Will Get Yellow Card - Yes",
                   selection="Jarrod Bowen Will Get Yellow Card - Yes",
                   category="yellow_cards",line=.5,booking_layout="floating-l15-v1")
    return row,now


def build(rows,bowen=None):
    # Reuse isolated historical fixtures from the repository's transport QA.
    # No tester fixtures or their synthetic art leave this function untouched.
    from test_netrattler_full_transport_qa import formula
    from test_netrattler_five_owner_dynamic_qa import one, ticket, NOW as FIVE
    from test_netrattler_clean_card_renderer import _for_category, _cross_ticket, NOW as TEN
    from last_minute_owner_20261122.test_live_data_bridge import FIXTURE, METRICS
    home, away = CLUBS[0][0], CLUBS[1][0]
    for family in rows:
        if bowen is not None and family in ('goal','player_props','booking'):
            row,now=player_record(family,bowen)
            yield ('fouls_cards' if family=='booking' else family),render('fouls_cards' if family=='booking' else family,row,now=now)
            continue
        if family in REGULAR:
            market=REGULAR[family]
            item={"match":f"{home} vs {away}","league":"OFFLINE TEST",
                  "bookmaker":"QA_TEST_SOURCE","oddsYes":1.8,"odds_observed":True,
                  "probability":0.64,"commence_time":"2020-11-25T18:00:00Z",
                  "selection":"1" if market=="1x2" else "YES",
                  "tip_eligible":True,"settlement_rule_verified":True}
            yield family,regular_render([(market,item)],"2020-11-25",crest_provider=badge)
            continue
        if family=="last_minute_goal":
            yield family,make_live({**FIXTURE,"home":home,"away":away,"league":"OFFLINE TEST"},METRICS,
                  crest_provider=lambda logo:badge(home if logo==FIXTURE["home_logo_id"] else away),
                  preview_only=True)
            continue
        now=FIVE if family in ("corner","builder","combo") else TEN
        if family in ("builder","combo"):
            row=formula(ticket(family,4,same_game=family=="builder"))
        elif family=="cross_mix":
            row=formula(_cross_ticket(4))
        elif family=="corner":
            row=dict(one(),market="CORNERS OVER 9.5",selection="OVER 9.5",corner_layout="compact-v2")
        else:
            row=_for_category(family)
        row["ticket_id"]="TEST-"+family
        for i,leg in enumerate(row.get("legs") or [row]):
            j=0 if family=="builder" else i
            lh,la=CLUBS[j*2][0],CLUBS[j*2+1][0]
            leg.update(home=lh,away=la,home_crest=image(lh),away_crest=image(la),
                       quote_id=f"OFFLINE-DEMO-{i}",bookmaker="Pinnacle",quote_observed=True,
                       price_estimated=False)
            if family in ("late_goals","live_halftime"):
                leg["live_event_id"]=leg["fixture_id"]
        yield family,render(family,row,now=now)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output-dir", required=True, type=Path)
    p.add_argument('--bowen-png',type=Path)
    p.add_argument('--bowen-sha256')
    args=p.parse_args()
    bundled=ROOT / "assets/demo/bowen-cc0.png.b64"
    if args.bowen_png is None and args.bowen_sha256 is None and bundled.exists():
        args.bowen_png,args.bowen_sha256=bundled,"ad4864cd637c36920e0fc89ad64c54afebd418e9fc7a4d7f32b085ef9a2df346"
    bowen=load_bowen(args.bowen_png,args.bowen_sha256)
    os.environ["NETRATTLER_BLOCK_OVERPAINTED_MASTERS"]="1"
    names=(*REGULAR, "last_minute_goal","corner","builder","combo","cross_mix",
           "fouls_cards","late_goals","live_halftime")
    if bowen is not None:
        from netrattler_goal_hunter_card import render_goal_hunter
        from inspect import signature
        names+=("goal","player_props")
        if "booking" in signature(render_goal_hunter).parameters:
            names=tuple("booking" if name=="fouls_cards" else name for name in names)
        else:
            print("booking: draft production renderer not available; use team cards example")
    args.output_dir.mkdir(parents=True,exist_ok=True)
    manifest={"version":1,"cards":[]}
    for family in names:
        try:
            [(kind,payload)]=build([family],bowen)
            file=f"{kind}.png"
            (args.output_dir/file).write_bytes(watermark(payload))
            manifest["cards"].append({"family":kind,"file":file})
        except (FileNotFoundError, ValueError, RuntimeError) as error:
            print(f"{family}: not rendered ({error})")
    if not manifest["cards"]:
        raise RuntimeError("No offline preview images generated")
    (args.output_dir/"manifest.json").write_text(json.dumps(manifest,indent=2)+"\n")
    print(f"Rendered {len(manifest['cards'])}/{len(names)} examples")


if __name__=="__main__":
    main()
