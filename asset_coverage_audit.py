#!/usr/bin/env python3
"""Read-only complete roster inventory + bounded, real-source image checks.

Never modifies picks, Supabase, Telegram, card templates or repository assets.
No secrets or complete private rosters are written to output.
"""
from __future__ import annotations
import argparse
import collections
from datetime import datetime, timezone
import io
import json
import os
import re
import sys
import time
import unicodedata
from pathlib import Path
from urllib.parse import urlparse
import requests
from PIL import Image

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "NETRATTLER-PropHunter-Asset-QA/1.0", "Accept": "application/json"})
OUT = Path("diagnostics/asset_coverage_audit.json")
PAGE = 1000

def norm(value):
    text = unicodedata.normalize("NFKD", str(value or "")).casefold()
    return re.sub(r"[^a-z0-9]+", "", "".join(c for c in text if not unicodedata.combining(c)))

def endpoint(url, key, table, columns):
    if not url or not key:
        raise RuntimeError("Supabase configuration absent: " + table)
    base = url.rstrip("/") + "/rest/v1/" + table
    auth = {"apikey": key, "Authorization": "Bearer " + key}
    start = 0
    while True:
        response = None
        for retry in range(3):
            try:
                response = SESSION.get(base, headers={**auth, "Range": f"{start}-{start+PAGE-1}"},
                    params={"select": columns}, timeout=45)
                if response.status_code in (429, 500, 502, 503, 504):
                    time.sleep(2 * (retry + 1))
                    continue
                response.raise_for_status()
                break
            except requests.RequestException:
                if retry == 2:
                    raise
                time.sleep(2 * (retry + 1))
        if response is None or not response.ok:
            raise RuntimeError(f"{table} returned HTTP {getattr(response, 'status_code', 'none')}")
        rows = response.json()
        if not isinstance(rows, list):
            raise RuntimeError(f"{table}: unexpected response type")
        for row in rows:
            yield row
        if len(rows) < PAGE:
            break
        start += len(rows)

_PLACEHOLDER_TOKENS = frozenset({"unknown", "none", "na", "home", "away", "null"})


def visible_alpha(im, require_transparency=False, *, coverage=None):
    alpha = im.convert("RGBA").getchannel("A")
    low, high = alpha.getextrema()
    if coverage is not None:
        # Fixed coarse buckets of nonzero-alpha coverage; no per-image values.
        pixels = im.width * im.height
        visible = pixels - alpha.histogram()[0]
        bucket = ("zero" if not visible else "le_1pct" if visible * 100 <= pixels
                  else "le_10pct" if visible * 10 <= pixels else "gt_10pct")
        coverage[bucket] += 1
    return high > 0 and (not require_transparency or low < 255)


def image_ok(url, transparent=False, *, coverage=None):
    """Actually download and decode bounded image bytes; reject HTML and tiny placeholders."""
    if not isinstance(url, str) or not url.startswith("https://"):
        return False
    if urlparse(url).hostname not in {
        "a.espncdn.com", "resources.premierleague.com", "www.thesportsdb.com",
        "www.fotmob.com", "images.fotmob.com", "upload.wikimedia.org",
        "r2.thesportsdb.com", "r1.thesportsdb.com",
        "apiv2.allsportsapi.com", "thumb.wikimedia.org",
        "commons.wikimedia.org", "flagcdn.com",
        "assets.football-logos.cc", "raw.githubusercontent.com",
        "media.api-sports.io", "img.mlbstatic.com", "assets.nhle.com",
        "cdn.nhle.com", "media.gettyimages.com", "static.www.nfl.com",
        "content.sportslogos.net"
    }:
        return False
    try:
        with SESSION.get(url, timeout=16, stream=True, headers={"Accept": "image/*"}) as r:
            if r.status_code != 200:
                return False
            blob = bytearray()
            for chunk in r.iter_content(65536):
                blob.extend(chunk)
                if len(blob) > 3_000_000:
                    return False
        im = Image.open(io.BytesIO(blob))
        im.load()
        if im.width < 48 or im.height < 48:
            return False
        return visible_alpha(im, require_transparency=transparent, coverage=coverage)
    except (requests.RequestException, OSError, ValueError):
        return False

def select_batch(items, cap, *, rotate=False, anchor=20, ordinal=None):
    """Bounded coverage: priority identities every run, then a new daily roster slice.

    This is deterministic for a given day and sorted roster. No API calls/writes.
    """
    cap = max(1, min(int(cap), 500))
    if not rotate or len(items) <= cap:
        return items[:cap], {"mode": "priority", "slice": 0, "slices": 1}
    anchors = items[:max(0, min(anchor, cap - 1))]
    rest = items[len(anchors):]
    width = max(1, cap - len(anchors))
    slices = (len(rest) + width - 1) // width
    day = int(ordinal if ordinal is not None else datetime.now(timezone.utc).date().toordinal())
    index = day % slices
    batch = anchors + rest[index*width:(index+1)*width]
    return batch, {"mode": "daily_rotation", "slice": index+1, "slices": slices,
                   "priority_count": len(anchors), "rotation_capacity": width}


def full_chain_budget(sample, batch_size):
    """Explicit all mode checks the current bounded batch, not the entire roster."""
    if str(sample).strip().lower() == "all":
        return batch_size
    return max(0, min(batch_size, 30, int(sample)))


def fallback_club(person):
    """Prefer an unambiguous tip club over conflicting historical affiliations.

    This is a renderer probe, not a certification of current player identity.
    Never choose arbitrarily among multiple clubs in the tip data.
    """
    priority = {norm(t): t for t in person.get("tip_teams", ()) if norm(t)}
    if len(priority) == 1:
        return next(iter(priority.values()))
    if priority:
        return None
    clubs = {norm(t): t for t in person.get("teams", ()) if norm(t)}
    return next(iter(clubs.values())) if len(clubs) == 1 else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bot", choices=("netrattler", "prop"), required=True)
    ap.add_argument("--max-photos", type=int, default=int(os.getenv("ASSET_MAX_PHOTOS", "80")))
    ap.add_argument("--max-teams", type=int, default=int(os.getenv("ASSET_MAX_TEAMS", "100")))
    ap.add_argument("--rotate", action="store_true",
                    help="Keep high-priority identities and cover a new historical roster slice each UTC day")
    args = ap.parse_args()
    root = os.getenv("SUPABASE_URL", "").rstrip("/")
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY") or ""
    secondary = os.getenv("SUPABASE_SECONDARY_URL", "").rstrip("/")
    secondary_key = os.getenv("SUPABASE_SECONDARY_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_SECONDARY_KEY") or ""
    people, teams = {}, {}
    counts, blank = collections.Counter(), collections.Counter()
    # Closed role/reason labels only; no names, values, or inferred market roles.
    quality_by_role = collections.defaultdict(collections.Counter)
    alpha_coverage = collections.defaultdict(collections.Counter)
    priority = collections.Counter()
    existing_crests = {}

    def person(name, team="", sport="", boost=0, provider_id=None, provider_kind="apif", *, role="unspecified.player"):
        raw = str(name or "").strip()
        if not raw:
            quality_by_role[role]["missing"] += 1
        elif norm(raw) in _PLACEHOLDER_TOKENS:
            quality_by_role[role]["explicit_placeholder"] += 1
        if re.search(r"\s+Player['’]s$", raw, flags=re.I):
            raw = re.sub(r"\s+Player['’]s$", "", raw, flags=re.I)
            blank["trimmed_player_possessive_suffix"] += 1
            quality_by_role[role]["trimmed_possessive_suffix"] += 1
        if re.search(r"(?i)\b(btts|over|under|both teams|either team|to score|shots|corners|fouls|settled using|same amount|first half|1st half)\b", raw):
            blank["malformed_market_in_player_field"] += 1
            quality_by_role[role]["market_text_pattern"] += 1
            return
        n = norm(raw)
        if not n or len(n) < 4:
            blank["invalid_player"] += 1
            if raw and n not in _PLACEHOLDER_TOKENS:
                quality_by_role[role]["short_nonempty" if n else "nonempty_no_normalized_text"] += 1
            return
        k = (str(sport or "").upper(), n)
        if k not in people:
            people[k] = {"name": raw, "sport": str(sport or "").upper(),
                         "teams": set(), "tip_teams": set(), "api_football_ids": set(), "espn_ids": set(), "count": 0}
        p = people[k]
        p["count"] += 1
        if team and norm(team):
            p["teams"].add(str(team).strip())
            if boost:
                p["tip_teams"].add(str(team).strip())
        if provider_id is not None and str(provider_id).isdigit() and int(provider_id) > 0:
            if provider_kind == "espn":
                p["espn_ids"].add(int(provider_id))
            elif provider_kind == "apif":
                p["api_football_ids"].add(int(provider_id))
        if boost:
            priority[k] += boost

    def club(name, sport="", boost=0, *, role="unspecified.team"):
        n = norm(name)
        raw = str(name or "").strip()
        if not raw:
            quality_by_role[role]["missing"] += 1
        elif n in _PLACEHOLDER_TOKENS:
            quality_by_role[role]["explicit_placeholder"] += 1
        elif not n:
            quality_by_role[role]["nonempty_no_normalized_text"] += 1
        if not n or n in {"unknown", "none", "na", "home", "away"}:
            blank["invalid_team"] += 1
            return
        k = (str(sport or "").upper(), n)
        if k not in teams:
            teams[k] = {"name": str(name).strip(), "sport": str(sport or "").upper(), "count": 0}
        teams[k]["count"] += 1
        if boost:
            priority[("team",) + k] += boost

    def load(table, cols, handler, u=root, secret=key):
        for row in endpoint(u, secret, table, cols):
            counts[table] += 1
            handler(row)

    if args.bot == "netrattler":
        load("netrattler_crest_cache", "team,url", lambda r: existing_crests.update(
            {norm(r.get("team")): r.get("url")} if norm(r.get("team")) else {}))
        for table in ("player_game_log", "fplci_player_match", "apif_player_match"):
            def add(r):
                name, team = r.get("player_name"), r.get("team")
                provider = "apif" if table == "apif_player_match" or str(r.get("source") or "").startswith("apif") else "espn" if r.get("source") == "espn" else "other"
                person(name, team, "SOCCER", provider_id=r.get("player_id"), provider_kind=provider, role=table + ".player_name")
                club(team, "SOCCER", role=table + ".team")
            columns = "player_name,team,player_id,source" if table != "apif_player_match" else "player_name,team,player_id"
            load(table, columns, add)
        def tip(r):
            person(r.get("player_name"), r.get("player_team"), "SOCCER", 15, role="tips.player_name")
            club(r.get("player_team"), "SOCCER", 15, role="tips.player_team")
        load("tips", "player_name,player_team", tip)
        def builder(r):
            for leg in r.get("legs") or []:
                if not isinstance(leg, dict):
                    continue
                person(leg.get("player"), leg.get("team"), "SOCCER", 60, role="netrattler_builder_picks.legs.player")
                club(leg.get("team"), "SOCCER", 60, role="netrattler_builder_picks.legs.team")
                match = str(leg.get("match") or "")
                sides = re.split(r"\s+(?:vs\.?|v\.?|@)\s+", match, maxsplit=1, flags=re.I)
                if len(sides) == 2:
                    for side in sides:
                        club(side, "SOCCER", 30, role="netrattler_builder_picks.legs.match_side")
        load("netrattler_builder_picks", "legs", builder)
    else:
        def add(r, boost):
            sport = (r.get("sport") or r.get("league") or "").upper()
            p = r.get("player_name") or r.get("player")
            team = r.get("team") or ""
            person(p, team, sport, boost)
            club(team, sport, boost)
            club(r.get("opponent"), sport, boost)
        load("prop_hunter_player_gamelogs", "sport,player_name,team,opponent", lambda r: add(r, 0))
        load("prop_hunter_player_features", "sport,player_name", lambda r: add(r, 0))
        load("prop_hunter_picks", "sport,player_name,player,team,opponent", lambda r: add(r, 80))
        load("prop_picks", "sport,player_name,player,team", lambda r: add(r, 40))
        if secondary and secondary_key:
            def snap(r):
                add(r, 1)
                sport = str(r.get("sport") or "").upper()
                club(r.get("home_team"), sport, 1)
                club(r.get("away_team"), sport, 1)
            load("prop_hunter_prop_snapshots",
                "sport,player_name,team,opponent,home_team,away_team", snap,
                secondary, secondary_key)
        else:
            blank["secondary_not_configured"] += 1

    report = {"bot": args.bot, "data_counts": dict(counts), "unique_players": len(people),
              "unique_team_variants": len(teams), "quality_flags": dict(blank),
              "verified_photos": 0, "missing_or_unverified_photos": 0,
              "verified_crests": 0, "missing_or_unverified_crests": 0,
              "photo_checked": 0, "crest_checked": 0, "not_probed_photo": 0,
              "not_probed_crest": 0, "missing_photo_samples": [],
              "missing_crest_samples": [], "telegram": "DISABLED", "writes": "NONE"}
    if args.bot == "netrattler":
        report["field_quality_occurrences"] = {role: dict(sorted(values.items()))
                                                for role, values in sorted(quality_by_role.items())}
        # These are stored references only. HTTP and alpha check performed below.
        report["cached_crest_urls"] = len(existing_crests)
        report["player_names_with_api_football_id"] = sum(bool(p["api_football_ids"]) for p in people.values())
        report["player_names_with_espn_id"] = sum(bool(p["espn_ids"]) for p in people.values())
        report["teams_without_exact_cached_url"] = sum(
            1 for (_, name) in teams if name not in existing_crests)
        import netrattler_stats_match_cards as card
        import netrattler_player_photos as portraits
    else:
        import prop_hunter_image_cards as card

    def photo_test(p):
        if args.bot == "netrattler":
            # Never certify surname-only matches. Verify full name AND team against source.
            valid_teams = {norm(t) for t in p["teams"]}
            if not valid_teams:
                return False, "team_identity_missing"
            try:
                # IDs are source-specific. Never substitute an ESPN ID into API-Football.
                for source, ids, template in (
                    ("api_football", p["api_football_ids"],
                        "https://media.api-sports.io/football/players/{}.png"),
                    ("espn", p["espn_ids"],
                        "https://a.espncdn.com/i/headshots/soccer/players/full/{}.png"),
                ):
                    if len(ids) == 1:
                        pid = next(iter(ids))
                        if image_ok(template.format(pid), coverage=alpha_coverage["photo_verifier"]):
                            return True, source + "_verified_id"
                url = "https://www.thesportsdb.com/api/v1/json/3/searchplayers.php"
                response = SESSION.get(url, params={"p": p["name"]}, timeout=12)
                if response.ok:
                    for item in (response.json().get("player") or []):
                        if norm(item.get("strPlayer")) != norm(p["name"]):
                            continue
                        if norm(item.get("strTeam")) not in valid_teams:
                            continue
                        if str(item.get("strSport") or "").lower() != "soccer":
                            continue
                        for field in ("strCutout", "strThumb", "strRender"):
                            candidate = item.get(field)
                            if candidate and image_ok(candidate, coverage=alpha_coverage["photo_verifier"]):
                                return True, "verified_team_and_name"
                # Existing lookup may find a candidate, but without club identity it is unverified.
                candidate = portraits.photo_url(p["name"])
                return False, "unverified_candidate" if candidate else "not_found"
            except Exception:
                return False, "provider_error"
        league = card.league_of(p["sport"])
        if not league:
            lookup = {"BASKETBALL": "nba", "AMERICAN_FOOTBALL": "nfl",
                      "BASEBALL": "mlb", "ICE_HOCKEY": "nhl"}
            league = card.LEAGUES.get(lookup.get(p["sport"]))
        try:
            if not league:
                return False, "league_unclear"
            img = card.player_photo(p["name"], league)
            if img is None:
                return False, "not_found"
            # Real premium layouts require genuinely transparent portraits.
            a = img.convert("RGBA").getchannel("A")
            return a.getextrema()[0] < 255 and min(img.size) >= 48, "provider_match"
        except Exception:
            return False, "provider_error"

    def crest_test(t):
        if args.bot == "netrattler":
            url = existing_crests.get(norm(t["name"]))
            from netrattler_crest_identity import named_crest_url_matches_club
            url_identity = named_crest_url_matches_club(t["name"], url)
            if url_identity is False:
                blank["cached_wrong_club_crest"] += 1
            if url and url_identity is True and image_ok(url, transparent=True, coverage=alpha_coverage["crest_verifier"]):
                return True, "named_crest_identity_and_pixels_verified"
            try:
                payload = card._badge_bytes(t["name"])
                if not payload:
                    return False, "not_found"
                im = Image.open(io.BytesIO(payload)).convert("RGBA")
                im.load()
                return min(im.size) >= 48 and visible_alpha(im, require_transparency=True, coverage=alpha_coverage["crest_fallback"]), "provider_fallback"
            except Exception:
                return False, "provider_error"
        league = card.league_of(t["sport"])
        if not league:
            league = card.LEAGUES.get({"BASKETBALL": "nba",
                "AMERICAN_FOOTBALL": "nfl", "BASEBALL": "mlb",
                "ICE_HOCKEY": "nhl"}.get(t["sport"]))
        try:
            if not league:
                return False, "league_unclear"
            img = card.team_logo(t["name"], league)
            if img is None:
                return False, "not_found"
            return min(img.size) >= 48 and img.convert("RGBA").getchannel("A").getextrema()[0] < 255, "provider_match"
        except Exception:
            return False, "provider_error"

    plist = sorted(people.items(), key=lambda kv: (-priority[kv[0]], -kv[1]["count"], kv[0]))
    tlist = sorted(teams.items(), key=lambda kv: (-priority[("team",) + kv[0]], -kv[1]["count"], kv[0]))
    photo_batch, photo_plan = select_batch(plist, args.max_photos, rotate=args.rotate)
    team_batch, team_plan = select_batch(tlist, args.max_teams, rotate=args.rotate)
    report["coverage_plan"] = {"photos": photo_plan, "crests": team_plan}
    report["not_probed_photo"] = max(0, len(plist)-len(photo_batch))
    report["not_probed_crest"] = max(0, len(tlist)-len(team_batch))
    # This lightweight ID-based verifier intentionally differs from the
    # production card renderer. On missing images, also exercise the ACTUAL
    # renderer fallback chain (FotMob, ESPN, API-Football, FPL, TheSportsDB,
    # Wikimedia, SoccerWiki) for a bounded sample, without sending cards.
    full_chain_max = full_chain_budget(os.getenv("ASSET_FULL_CHAIN_SAMPLE", "8"), len(photo_batch))
    report["production_photo_fallback_budget"] = full_chain_max
    report["production_photo_fallback_checked"] = 0
    report["production_photo_renderable_candidates"] = 0
    report["production_photo_fallback_missing"] = 0
    report["production_photo_fallback_skipped_ambiguous_team"] = 0
    report["production_photo_candidate_samples"] = []
    report["production_photo_fallback_not_probed_budget"] = 0
    for _, p in photo_batch:
        ok, evidence = photo_test(p)
        report["photo_checked"] += 1
        report["verified_photos" if ok else "missing_or_unverified_photos"] += 1
        if not ok and len(report["missing_photo_samples"]) < 50:
            report["missing_photo_samples"].append({"name": p["name"], "sport": p["sport"], "status": evidence})
        if args.bot == "netrattler" and not ok:
            club_name = fallback_club(p)
            if club_name is None:
                report["production_photo_fallback_skipped_ambiguous_team"] += 1
                continue
            if report["production_photo_fallback_checked"] >= full_chain_max:
                report["production_photo_fallback_not_probed_budget"] += 1
                continue
            report["production_photo_fallback_checked"] += 1
            try:
                payload = card._player_photo(p["name"], club_name)
                candidate_ok = False
                if payload:
                    with Image.open(io.BytesIO(payload)) as im:
                        im.load()
                        candidate_ok = min(im.size) >= 80 and visible_alpha(im, coverage=alpha_coverage["renderer_sample"])
                if candidate_ok:
                    report["production_photo_renderable_candidates"] += 1
                    if len(report["production_photo_candidate_samples"]) < 12:
                        report["production_photo_candidate_samples"].append(p["name"])
                else:
                    report["production_photo_fallback_missing"] += 1
            except Exception:
                report["production_photo_fallback_missing"] += 1
    if args.bot == "netrattler":
        report["production_fallback_source_stats"] = {
            k: v for k, v in card.STATS.items()
            if (k.startswith("player_") or k.startswith("espn_")) and isinstance(v, (int, float))
        }
    for _, t in team_batch:
        ok, evidence = crest_test(t)
        report["crest_checked"] += 1
        report["verified_crests" if ok else "missing_or_unverified_crests"] += 1
        if not ok and len(report["missing_crest_samples"]) < 50:
            report["missing_crest_samples"].append({"team": t["name"], "sport": t["sport"], "status": evidence})
    if args.bot == "netrattler":
        report["visible_alpha_coverage"] = {stage: dict(sorted(values.items()))
                                            for stage, values in sorted(alpha_coverage.items())}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    # Report only counts to log; report artifact contains limited sample names, never credentials.
    print("ASSET_AUDIT", json.dumps({k:v for k,v in report.items() if not k.endswith("_samples")}, ensure_ascii=False))
    return 0

if __name__ == "__main__":
    sys.exit(main())
