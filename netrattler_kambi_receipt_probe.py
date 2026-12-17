#!/usr/bin/env python3
"""Read-only: which identity fields does Kambi really deliver per scorer quote?
Writes only the key names and one sample to netrattler_card_diag."""
import json
import os

import requests

import netrattler_prop_sources as ps

SB = (os.getenv("SUPABASE_URL") or "").rstrip("/")
KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY") or ""


def run():
    info = {"probe": "kambi_receipt_shape"}
    host = ps._KAMBI_HOSTS[0]
    listing = ps._get_json(f"{host}/offering/v2018/ub/listView/football/all/all/all/matches.json",
                           params={"lang": "en_GB", "market": "GB"}) or {}
    events = listing.get("events") or []
    info["events"] = len(events)
    major = ("champions", "premier_league", "la_liga", "serie_a", "bundesliga", "europa", "conference")
    events.sort(key=lambda x: not any(m in str((x.get("event") or x).get("path") or x.get("event", {}).get("group", "")).lower() for m in major))
    for ev in events:
        e = ev.get("event") or ev
        offer = ps._get_json(f"{host}/offering/v2018/ub/betoffer/event/{e.get('id')}.json",
                             params={"lang": "en_GB", "market": "GB"}) or {}
        for bo in offer.get("betOffers") or []:
            if ps.map_category((bo.get("criterion") or {}).get("label", "")) != "score":
                continue
            outcomes = bo.get("outcomes") or []
            if not outcomes:
                continue
            full = (offer.get("events") or [e])[0]
            info.update(event_keys=sorted(full), event=json.dumps(full)[:900],
                        list_event_keys=sorted(e), offer_keys=sorted(bo),
                        outcome_keys=sorted(outcomes[0]), outcome=json.dumps(outcomes[0])[:500])
            break
        if "outcome" in info:
            break
    print(json.dumps(info, indent=1))
    if SB and KEY:
        requests.post(f"{SB}/rest/v1/netrattler_card_diag", timeout=20, json={"info": info},
                      headers={"apikey": KEY, "Authorization": f"Bearer {KEY}"})


if __name__ == "__main__":
    run()
