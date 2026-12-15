"""Offline NETRATTLER examples. No secrets, network, bot sends or current picks."""
import argparse
import json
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
           "over_halftime": "over15_ht", "match_result": "1x2", "var": "var"}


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


def build(rows):
    # Reuse isolated historical fixtures from the repository's transport QA.
    # No tester fixtures or their synthetic art leave this function untouched.
    from test_netrattler_full_transport_qa import formula
    from test_netrattler_five_owner_dynamic_qa import one, ticket, NOW as FIVE
    from test_netrattler_clean_card_renderer import _for_category, _cross_ticket, NOW as TEN
    from last_minute_owner_20261122.test_live_data_bridge import FIXTURE, METRICS
    home, away = CLUBS[0][0], CLUBS[1][0]
    for family in rows:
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
    args=p.parse_args()
    os.environ["NETRATTLER_BLOCK_OVERPAINTED_MASTERS"]="1"
    names=(*REGULAR, "last_minute_goal","corner","builder","combo","cross_mix",
           "fouls_cards","late_goals","live_halftime")
    args.output_dir.mkdir(parents=True,exist_ok=True)
    manifest={"version":1,"cards":[]}
    for family in names:
        try:
            [(kind,payload)]=build([family])
            file=f"{kind}.png"
            (args.output_dir/file).write_bytes(watermark(payload))
            manifest["cards"].append({"family":kind,"file":file})
        except (FileNotFoundError, ValueError, RuntimeError) as error:
            print(f"{family}: not rendered ({error})")
    if not manifest["cards"]:
        raise RuntimeError("No offline preview images generated")
    (args.output_dir/"manifest.json").write_text(json.dumps(manifest,indent=2)+"\n")
    print(f"Rendered {len(manifest['cards'])}/{len(names)} non-player examples")


if __name__=="__main__":
    main()
