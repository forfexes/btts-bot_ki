"""Importiert Spieler-pro-Spiel-Stats (Tackles, Fouls, Schuesse, SoT, xG) aus dem offenen Datensatz
olbauday/FPL-Core-Insights (Premier League + Europacup-Spiele englischer Teams; wird 2x taeglich aktualisiert;
Wunsch des Autors: Quellenlink behalten) in Supabase `fplci_player_match`.
Nur rohe GET-Requests auf raw.githubusercontent.com, kein Key. Idempotent (Upsert auf match_id+player_id)."""
import csv, io, os, re, sys, unicodedata, requests
from datetime import date

SB = (os.getenv("SUPABASE_URL") or "").rstrip("/")
SK = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY") or ""
RAW = "https://raw.githubusercontent.com/olbauday/FPL-Core-Insights/main/data"
SEASONS = [s for s in os.getenv("FPLCI_SEASONS", "2025-2026,2026-2027").split(",") if s]
MAX_GW = int(os.getenv("FPLCI_MAX_GW", "38"))


def fetch_csv(url):
    try:
        r = requests.get(url, timeout=30)
    except Exception:
        return None
    if r.status_code != 200:
        return None
    return list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig"))))


def fnum(v):
    try:
        if v in (None, ""):
            return None
        return float(v)
    except Exception:
        return None


def inum(v):
    f = fnum(v)
    return None if f is None else int(round(f))


def league_of(match_id):
    m = str(match_id or "")
    for key, name in (("prem-", "Premier League"), ("champions-league", "Champions League"), ("europa-league", "Europa League"),
                      ("conference-league", "Conference League"), ("efl-cup", "EFL Cup"), ("fa-cup", "FA Cup")):
        if key in m:
            return name
    return "Other"


# FPL-Core-Insights README describes matches.home_team/away_team as teams.id,
# but its actual GW CSV export also contains FPL team codes. Do not blindly
# prefer either namespace: confirm both independently against the ordered
# native match-id club names. The date suffix is only a scheduling label.
# Exact alias triples below come from the same source's 2025-2026 GW16
# teams.csv (code, name, fotmob_name); later exports omit fotmob_name.
# Apply a historic alias only if the current code AND name still match.
_KNOWN_FOTMOB_NAMES = {
    (91, "Bournemouth"): "AFC Bournemouth",
    (36, "Brighton"): "Brighton & Hove Albion",
    (21, "West Ham"): "West Ham United",
    (39, "Wolves"): "Wolverhampton Wanderers",
    (2, "Leeds"): "Leeds United",
    (43, "Man City"): "Manchester City",
    (1, "Man Utd"): "Manchester United",
    (4, "Newcastle"): "Newcastle United",
    (17, "Nott'm Forest"): "Nottingham Forest",
    (6, "Spurs"): "Tottenham Hotspur",
}
_MATCH_TOURNAMENTS = ("prem", "champions-league", "europa-league",
                      "conference-league", "efl-cup", "fa-cup")


def _native_id(value):
    # Integral decimal representations occur in the CSV; never round an ID.
    raw = str(value).strip()
    if not re.fullmatch(r"[1-9][0-9]*(?:\.0+)?", raw):
        return None
    return int(raw.split(".", 1)[0])


def _unique_index(rows, field):
    out = {}
    for row in rows:
        key = _native_id(row.get(field))
        if key is not None:
            out[key] = row if key not in out else None
    return out


def _club_slug(value):
    # Exact punctuation/spacing comparison; no partial/fuzzy matches.
    return re.sub(r"[^\w]+", "-", unicodedata.normalize("NFC", str(value or "")).casefold()).strip("-")


def _ordered_slug(match_id, season):
    if not isinstance(match_id, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{4}", season):
        return None
    prefix = season[2:4] + "-" + season[7:9] + "-"
    if not match_id.startswith(prefix):
        return None
    body = match_id[len(prefix):]
    tournament = next((key for key in _MATCH_TOURNAMENTS if body.startswith(key + "-")), None)
    if not tournament:
        return None
    names = body[len(tournament) + 1:]
    names = re.sub(r"-[0-9]{4}-[0-9]{2}-[0-9]{2}$", "", names)
    parts = names.split("-vs-")
    if len(parts) != 2 or not all(parts):
        return None
    sides = tuple(_club_slug(part) for part in parts)
    return sides if all(sides) and sides[0] != sides[1] else None


def _team_aliases(team):
    name = team.get("name")
    verified_alias = team.get("fotmob_name") or _KNOWN_FOTMOB_NAMES.get((_native_id(team.get("code")), name))
    return {_club_slug(v) for v in (name, verified_alias) if v}


def _resolve_side(raw_id, slug, ids, codes):
    key = _native_id(raw_id)
    if key is None or not slug:
        return None
    if any(key in index and index[key] is None for index in (ids, codes)):
        return None
    # The native club name must also be unique across all current team rows.
    if sum(1 for team in codes.values() if team and slug in _team_aliases(team)) != 1:
        return None
    candidates = {}
    for index in (ids, codes):
        team = index.get(key)
        if not team or not team.get("name") or slug not in _team_aliases(team):
            continue
        code = _native_id(team.get("code"))
        # Require a unique identity in the source team-code namespace too.
        if code is not None and codes.get(code) is team:
            candidates[code] = team
    return next(iter(candidates)) if len(candidates) == 1 else None


def rows_for(season, gw):
    base = f"{RAW}/{season}/By%20Gameweek/GW{gw}"
    matches = fetch_csv(f"{base}/matches.csv")
    stats = fetch_csv(f"{base}/playermatchstats.csv")
    if not matches or not stats:
        return []
    teams = fetch_csv(f"{base}/teams.csv") or []
    players = fetch_csv(f"{base}/players.csv") or []
    ids, codes = _unique_index(teams, "id"), _unique_index(teams, "code")
    pinfo = {}
    for player_id, p in _unique_index(players, "player_id").items():
        if not p:
            continue
        code = _native_id(p.get("team_code"))
        team = codes.get(code)
        pinfo[player_id] = {
            "name": p.get("web_name") or " ".join(x for x in (p.get("first_name"), p.get("second_name")) if x),
            "team": team.get("name") if team else None,
            "code": code if team else None,
            "pos": p.get("position"),
        }
    mi = {}
    conflicting = set()
    today = date.today().isoformat()
    for m in matches:
        if str(m.get("finished")).lower() != "true":
            continue
        match_day = str(m.get("kickoff_time") or "")[:10]
        try:
            date.fromisoformat(match_day)
        except ValueError:
            continue
        # Some upstream rows claim 'finished' while kickoff is in the future.
        # Never import future results as observed player history.
        if not match_day or match_day > today:
            continue
        match_id = m.get("match_id")
        if not match_id:
            continue
        slug = _ordered_slug(match_id, season)
        home = _resolve_side(m.get("home_team"), slug[0], ids, codes) if slug else None
        away = _resolve_side(m.get("away_team"), slug[1], ids, codes) if slug else None
        if home == away:
            home = away = None
        verified = {"date": match_day, "home": home, "away": away}
        # A contradictory repeated native match ID must not pick the last row.
        if match_id in mi and mi[match_id] != verified:
            conflicting.add(match_id)
        mi[match_id] = verified
    out = []
    for s in stats:
        m = mi.get(s.get("match_id"))
        if not m or not m["date"] or s.get("match_id") in conflicting:
            continue
        minutes = inum(s.get("minutes_played")) or 0
        if minutes <= 0:
            continue
        player_id = _native_id(s.get("player_id"))
        pi = pinfo.get(player_id)
        if not pi or not pi["name"]:
            continue
        team = pi["team"]
        # Both ordered club identities must be verified before emitting a side.
        is_home = None
        opp = None
        if m["home"] is not None and m["away"] is not None:
            if pi["code"] in (m["home"], m["away"]):
                is_home = pi["code"] == m["home"]
                other = codes[m["away"] if is_home else m["home"]]
                opp = other["name"]
        out.append({
            "match_id": s["match_id"], "player_id": player_id, "player_name": pi["name"], "team": team,
            "opponent": opp, "is_home": is_home, "league": league_of(s["match_id"]), "match_date": m["date"], "minutes": minutes,
            "position": pi["pos"], "shots": inum(s.get("total_shots")), "shots_on": inum(s.get("shots_on_target")),
            "tackles": inum(s.get("tackles")), "tackles_won": inum(s.get("tackles_won")),
            "fouls_committed": inum(s.get("fouls_committed")), "fouls_drawn": inum(s.get("was_fouled")),
            "interceptions": inum(s.get("interceptions")), "xg": fnum(s.get("xg")),
            "goals": inum(s.get("goals")), "assists": inum(s.get("assists")),
        })
    return out


def prefer_header():
    """Standard: bestehende Zeilen NICHT neu schreiben (ignore-duplicates).
    Das Dauer-Upsert von ~324k unveraenderten Zeilen 2x taeglich erzeugte
    Tupel-Bloat (>1 Mio Updates, DB-Groesse). FPLCI_UPSERT_MODE=merge
    erzwingt das alte Verhalten (Korrekturen nachziehen)."""
    mode = os.getenv("FPLCI_UPSERT_MODE", "ignore").strip().lower()
    res = "merge-duplicates" if mode == "merge" else "ignore-duplicates"
    return f"resolution={res},return=minimal"


class ImportPaused(Exception):
    def __init__(self, reason, acknowledged):
        super().__init__(reason)
        self.acknowledged = acknowledged


class ImportFailed(ImportPaused):
    pass


def capacity_reason(response):
    if response.status_code == 402:
        return "Supabase quota (HTTP 402)"
    if response.status_code < 300:
        return ""
    try:
        body = response.json()
    except ValueError:
        return ""
    if isinstance(body, dict) and str(body.get("code")) == "53100":
        return "Supabase storage exhausted (SQLSTATE 53100)"
    return ""


STOP_MB = float(os.getenv("FPLCI_STOP_MB", "6000"))  # <=0 disables; main DB is on Pro (8 GB disk)


def db_too_full():
    """Backpressure: no new FPLCI rows once the main DB reaches STOP_MB (fail-open if unmeasurable)."""
    if STOP_MB <= 0 or not (SB and SK):
        return False
    try:
        r = requests.post(f"{SB}/rest/v1/rpc/db_size_mb", timeout=20, json={},
                          headers={"apikey": SK, "Authorization": f"Bearer {SK}", "Content-Type": "application/json"})
        d = r.json() if r.status_code < 300 else {}
        return isinstance(d, dict) and d.get("mb") is not None and float(d["mb"]) >= STOP_MB
    except Exception:
        return False


def upsert(rows):
    if not rows or not (SB and SK):
        return 0
    h = {"apikey": SK, "Authorization": f"Bearer {SK}", "Content-Type": "application/json",
         "Prefer": prefer_header()}
    n = 0
    for i in range(0, len(rows), 400):
        try:
            r = requests.post(f"{SB}/rest/v1/fplci_player_match?on_conflict=match_id,player_id", headers=h,
                              json=rows[i:i + 400], timeout=60)
        except requests.RequestException as exc:
            raise ImportFailed(f"Supabase request failed ({type(exc).__name__})", n) from exc
        reason = capacity_reason(r)
        if reason:
            raise ImportPaused(reason, n)
        if r.status_code >= 300:
            raise ImportFailed(f"Supabase import failed (HTTP {r.status_code})", n)
        n += len(rows[i:i + 400])
    return n


def main():
    total, written = 0, 0
    dry = "--dry" in sys.argv
    if not dry and not (SB and SK):
        print("::error::Missing Supabase configuration for FPLCI import")
        return 2
    for season in SEASONS:
        for gw in range(1, MAX_GW + 1):
            rows = rows_for(season, gw)
            total += len(rows)
            if rows and not dry:
                if db_too_full():
                    print(f"::warning::CAPACITY_PAUSED: main DB >= {STOP_MB:.0f} MB (FPLCI_STOP_MB)")
                    print({"probe": "fplci_import", "rows": total, "written": written, "status": "capacity_paused"})
                    return 75
                try:
                    written += upsert(rows)
                except ImportFailed as exc:
                    print(f"::error::{exc}")
                    print({"probe": "fplci_import", "rows": total, "written": written + exc.acknowledged,
                           "status": "failed"})
                    return 1
                except ImportPaused as exc:
                    print(f"::warning::CAPACITY_PAUSED: {exc}")
                    print({"probe": "fplci_import", "rows": total, "written": written + exc.acknowledged,
                           "status": "capacity_paused"})
                    return 75
    print({"probe": "fplci_import", "rows": total, "written": written})
    if SB and SK and not dry:
        try:
            diagnostic = requests.post(f"{SB}/rest/v1/netrattler_card_diag", timeout=15,
                          headers={"apikey": SK, "Authorization": f"Bearer {SK}", "Content-Type": "application/json"},
                          json={"info": {"probe": "fplci_import", "rows": total, "written": written}})
            reason = capacity_reason(diagnostic)
            if reason:
                print(f"::warning::CAPACITY_PAUSED: {reason}")
                return 75
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
