"""Explicit, one-shot NETRATTLER demo transport. Never touches live picks."""
import argparse
import hashlib
import hmac
import json
import os
import re
from pathlib import Path
from time import sleep

import requests
from PIL import Image

# Ordered: when two approved routes resolve to the same Telegram group, the
# first listed rendered family represents it. No catch-all chat for missing
# destinations. Alias fallbacks only for the same documented group.
ROUTES = {
    "fouls_cards": ("TELEGRAM_GROUP_PLAYER_PROPS", "TELEGRAM_GROUP_PROPS"),
    "corner": ("TELEGRAM_GROUP_CORNERS", "TELEGRAM_GROUP_HZ_LIVE"),
    "goal": ("TELEGRAM_GROUP_LATE_GOALS",),
    "last_minute_goal": ("TELEGRAM_GROUP_LATE_GOALS",),
    "live_halftime": ("TELEGRAM_GROUP_HZ_LIVE",),
    "late_goals": ("TELEGRAM_GROUP_LATE_GOALS",),
    "builder": ("TELEGRAM_GROUP_BUILDER",),
    "cross_mix": ("TELEGRAM_GROUP_COMBOS",),
    "combo": ("TELEGRAM_GROUP_COMBO",),
    "btts": ("TELEGRAM_GROUP_BTTS",),
    "over": ("TELEGRAM_GROUP_OVER25",),
    "btts_halftime": ("TELEGRAM_GROUP_BTTS_HT",),
    "over_halftime": ("TELEGRAM_GROUP_OVER15_HT", "TELEGRAM_GROUP_BTTS_HT"),
    "match_result": ("TELEGRAM_CHAT_ID",),
    "player_props": ("TELEGRAM_GROUP_PLAYER_PROPS", "TELEGRAM_GROUP_PROPS"),
    # No established outward VAR-specific Telegram route.
    "var": (),
}
MARK = "TEST – KEIN TIPP"
CHAT_ID = re.compile(r"^-[1-9][0-9]{5,19}$")


class DemoError(RuntimeError):
    pass


def build_plan(directory, env):
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("version") != 1 or not isinstance(manifest.get("cards"), list):
        raise DemoError("Ungültige Demo-Dateiliste.")
    cards = {}
    for row in manifest["cards"]:
        family = row.get("family")
        name = row.get("file")
        if family not in ROUTES or family in cards or type(name) is not str:
            raise DemoError("Unbekannter oder doppelter Kartentyp.")
        if not re.fullmatch(r"[a-zA-Z0-9_-]+\.png", name):
            raise DemoError(f"Ungültiger PNG-Dateiname: {family}.")
        path = directory / name
        if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= 10_000_000:
            raise DemoError(f"PNG fehlt oder ist zu gross: {family}.")
        with Image.open(path) as image:
            w, h = image.size
            if image.format != "PNG" or min(w, h) < 100 or w + h > 10000 or max(w, h) > 20 * min(w, h):
                raise DemoError(f"Ungültiges PNG-Layout: {family}.")
            image.verify()
        cards[family] = path

    plan, skipped = [], {}
    seen = set()
    for family, aliases in ROUTES.items():
        if family not in cards:
            skipped[family] = "kein geprüftes Beispiel"
            continue
        chosen = next((name for name in aliases if (env.get(name) or "").strip()), None)
        if not chosen:
            skipped[family] = "keine bestätigte Gruppenroute"
            continue
        destination = env[chosen].strip()
        if not CHAT_ID.fullmatch(destination):
            raise DemoError(f"Ziel ist keine numerische Telegram-Gruppe: {family}.")
        if destination in seen:
            skipped[family] = "Gruppe bereits vertreten"
            continue
        seen.add(destination)
        plan.append((family, chosen, int(destination), cards[family]))
    if not plan:
        raise DemoError("Keine Karten mit bestätigter Gruppenroute; nichts gesendet.")
    return plan, skipped


def approval_digest(plan, token):
    clean = [(family, env_key, chat, hashlib.sha256(path.read_bytes()).hexdigest())
             for family, env_key, chat, path in plan]
    payload = json.dumps(clean, separators=(",", ":")).encode()
    return hmac.new(token.encode(), payload, hashlib.sha256).hexdigest()


def send_plan(plan, token, *, session, pause=sleep, output=print):
    base = f"https://api.telegram.org/bot{token}"
    # Check exact destinations before writing, without exposing any Telegram
    # response/exception that could disclose chat identifiers or token URLs.
    for family, _, chat, _ in plan:
        try:
            reply = session.post(base + "/getChat", json={"chat_id": chat}, timeout=(5, 15))
            payload = reply.json()
            result = payload.get("result", {})
            confirmed = (reply.ok and payload.get("ok") is True and
                         result.get("id") == chat and result.get("type") in {"group", "supergroup", "channel"})
        except Exception:
            confirmed = False
        if not confirmed:
            raise DemoError(f"Telegram-Ziel nicht bestätigt: {family}. Nichts gesendet.")

    count = 0
    for family, _, chat, path in plan:
        try:
            with path.open("rb") as photo:
                reply = session.post(
                    base + "/sendPhoto",
                    data={"chat_id": chat, "caption": MARK, "disable_notification": "true"},
                    files={"photo": (path.name, photo, "image/png")}, timeout=(5, 25),
                )
                payload = reply.json()
                result = payload.get("result", {})
                mid = result.get("message_id")
                confirmed = (reply.ok and payload.get("ok") is True and
                             type(mid) is int and mid > 0 and result.get("chat", {}).get("id") == chat
                             and bool(result.get("photo")) and result.get("caption") == MARK)
        except Exception:
            confirmed = False
        if not confirmed:
            raise DemoError(f"Stopp bei {family}: keine sichere Telegram-Bestätigung. Bereits bestätigt: {count}. Nicht blind wiederholen.")
        count += 1
        output(f"BESTÄTIGT: {family}")
        if count < len(plan):
            pause(1.1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", type=Path, required=True)
    args = parser.parse_args()
    try:
        plan, skipped = build_plan(args.directory, os.environ)
        for family, name, _, _ in plan:
            print(f"VORSCHAU: {family} → {name}")
        for family, reason in skipped.items():
            print(f"ÜBERSPRUNGEN: {family}: {reason}")
        token = (os.getenv("TELEGRAM_TOKEN") or "").strip()
        if not token:
            raise DemoError("Telegram-Zugang fehlt; nichts gesendet.")
        digest = approval_digest(plan, token)
        print(f"VORSCHAU_SHA256={digest}")
        if os.getenv("NETRATTLER_DEMO_APPLY") != "true":
            print("Nur Vorschau. Nichts gesendet.")
            return
        # GitHub reruns after a partial/ambiguous send are forbidden.
        if os.getenv("GITHUB_RUN_ATTEMPT") != "1":
            raise DemoError("Erneuter Workflow-Versuch gesperrt.")
        submitted = os.getenv("NETRATTLER_DEMO_DIGEST", "")
        if not hmac.compare_digest(submitted, digest):
            raise DemoError("Freigabe-Digest stimmt nicht mit dieser Vorschau überein.")
        with requests.Session() as session:
            send_plan(plan, token, session=session)
    except DemoError as exc:
        raise SystemExit(str(exc)) from None
    except Exception:
        raise SystemExit("Demo-Prüfung gescheitert. Keine automatische Wiederholung.") from None


if __name__ == "__main__":
    main()
