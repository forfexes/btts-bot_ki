"""Read-only: why does the Builder preflight find no confirmed kickoff? Sends nothing to Telegram."""
import datetime as dt
import json
import os

import requests

import netrattler_visual_gate as gate

SB = (os.getenv("SUPABASE_URL") or "").rstrip("/")
KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY") or ""
H = {"apikey": KEY, "Authorization": f"Bearer {KEY}", "Content-Type": "application/json"}


def main():
    r = requests.get(f"{SB}/rest/v1/netrattler_card_diag", headers=H, timeout=30,
                     params={"select": "info", "info->>probe": "eq.builder_pool", "order": "id.desc", "limit": "8"})
    r.raise_for_status()
    matches = []
    for row in r.json():
        for s in (((row.get("info") or {}).get("quoted") or {}).get("sample") or []):
            m = s.get("match")
            if m and m not in matches:
                matches.append(m)
    today = dt.datetime.now(dt.timezone.utc).date()
    days = {}
    for off in range(-1, 4):
        d = (today + dt.timedelta(days=off)).isoformat()
        rows = gate._day_fixtures(d)
        days[d] = {"n": len(rows), "source": str(((rows[0].get("fixture") or {}).get("source") or "apif")) if rows else ""}
    out = []
    for match in matches[:12]:
        home, away = gate._match_teams(match)
        hits, near = [], []
        for d in days:
            for x in gate._day_fixtures(d):
                t = x.get("teams") or {}
                h, a = (t.get("home") or {}).get("name"), (t.get("away") or {}).get("name")
                stamp = (x.get("fixture") or {}).get("date")
                if gate.club_same(home, h) and gate.club_same(away, a):
                    hits.append([d, stamp])
                elif gate.club_same(home, h) or gate.club_same(away, a):
                    near.append([d, h, a])
        out.append({"match": match, "hits": hits[:3], "near": near[:3]})
    info = {"probe": "kickoff_diag", "days": days, "matches": out}
    print(json.dumps(info, ensure_ascii=False))
    requests.post(f"{SB}/rest/v1/netrattler_card_diag", headers=H, json={"info": info}, timeout=20)


if __name__ == "__main__":
    main()
