"""Spieler-pro-Spiel-Stats aus der oeffentlichen ESPN-Site-API (ohne Key) -> fplci_player_match (source='espn').
Liefert Schuesse, Schuesse aufs Tor, Tore, Assists, Fouls (begangen/erlitten), Gelb/Rot, Paraden fuer MLS,
Champions League und weitere Wettbewerbe sowie ABGELEITETE Spielminuten (Startelf/Einwechslung/Auswechslung/Rot).
Live-Probe 2026-12-07 (eng.1, usa.1, arg.1, ger.2): Roster-Eintraege tragen starter/subbedIn/subbedOut und plays mit
Spielminute; das Boxscore enthaelt nur Teamwerte. ESPN liefert KEINE Tackles/Interceptions pro Spieler.
Nur abgeschlossene Spiele, nur Spieler mit Einsatz.
Wenige Requests (ESPN_DAYS Tage zurueck), Pause zwischen Aufrufen, bei 403/429 Abbruch ohne Umgehung."""
import os, sys, time, requests
from datetime import date, timedelta
from collections import Counter
import math

SB = (os.getenv("SUPABASE_URL") or "").rstrip("/")
SK = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY") or ""
BASE = "https://site.api.espn.com/apis/site/v2/sports/soccer"
LEAGUES = {
    "usa.1": "MLS", "eng.1": "Premier League", "ger.1": "Bundesliga", "esp.1": "La Liga", "ita.1": "Serie A",
    "fra.1": "Ligue 1", "uefa.champions": "Champions League", "uefa.europa": "Europa League",
    "uefa.europa.conf": "Conference League", "mex.1": "Liga MX", "bra.1": "Brasileirao Serie A",
    "arg.1": "Liga Argentinien", "aus.1": "A-League", "jpn.1": "J1 League Japan", "kor.1": "K League 1",
    "sau.1": "Saudi Pro League", "eng.2": "Championship", "ned.1": "Eredivisie", "por.1": "Primeira Liga",
    "tur.1": "Super Lig", "bel.1": "Pro League Belgien", "sco.1": "Scottish Premiership",
    # Pokale und Wettbewerbe mit Kambi-Spieler-Props (unbekannte Slugs liefern leer, kein Fehler)
    "conmebol.libertadores": "Copa Libertadores", "conmebol.sudamericana": "Copa Sudamericana",
    "eng.league_cup": "EFL Cup", "eng.fa": "FA Cup", "ger.dfb_pokal": "DFB-Pokal", "esp.copa_del_rey": "Copa del Rey",
    "ita.coppa_italia": "Coppa Italia", "fra.coupe_de_france": "Coupe de France", "club.friendly": "Club Friendlies",
    "rsa.1": "South Africa PSL", "uefa.champions_qual": "CL Qualifikation", "fifa.world": "FIFA World Cup",
    "ger.2": "2. Bundesliga", "esp.2": "Segunda Division", "ita.2": "Serie B", "fra.2": "Ligue 2", "eng.3": "League One",
    "swe.1": "Allsvenskan", "nor.1": "Eliteserien", "den.1": "Superliga Daenemark", "sui.1": "Super League Schweiz",
    "aut.1": "Bundesliga Oesterreich", "gre.1": "Super League Griechenland", "chi.1": "Primera Chile",
    "col.1": "Primera Colombia", "ecu.1": "LigaPro Ecuador", "uru.1": "Primera Uruguay", "par.1": "Primera Paraguay",
    "per.1": "Liga 1 Peru", "chn.1": "Chinese Super League", "bra.2": "Brasileirao Serie B",
}
DAYS = int(os.getenv("ESPN_DAYS", "3"))
START = int(os.getenv("ESPN_START_OFFSET", "0"))  # Tage ab heute rueckwaerts, ab denen geholt wird
PAUSE = float(os.getenv("ESPN_PAUSE_SEC", "0.4"))
STAT_MAP = {"totalShots": "shots", "shotsOnTarget": "shots_on", "totalGoals": "goals", "goalAssists": "assists",
            "foulsCommitted": "fouls_committed", "foulsSuffered": "fouls_drawn", "yellowCards": "yellow",
            "redCards": "red", "saves": "saves"}


class Blocked(Exception):
    pass


def _clock_minute(value):
    """'61\'' -> 61, '90\'+3\'' -> 93; None if unreadable."""
    import re
    text = str(value or "")
    m = re.match(r"\s*(\d+)'?(?:\s*\+\s*(\d+))?", text)
    if not m:
        return None
    return int(m.group(1)) + int(m.group(2) or 0)


def match_end_minute(js):
    """Final whistle minute: at least 90, extended by the latest event clock (stoppage time)."""
    end = 90
    for ev in (js or {}).get("keyEvents") or []:
        clock = ev.get("clock") or {}
        mins = None
        if clock.get("value") is not None:
            try:
                mins = int(float(clock["value"]) // 60) + (1 if float(clock["value"]) % 60 else 0)
            except (TypeError, ValueError):
                mins = None
        if mins is None:
            mins = _clock_minute(clock.get("displayValue"))
        if mins and mins <= 130:
            end = max(end, mins)
    return end


def minutes_from_entry(entry, end_minute):
    """Minutes played from ESPN roster flags/plays; None when it cannot be derived exactly."""
    starter = bool(entry.get("starter"))
    sub_in, sub_out = bool(entry.get("subbedIn")), bool(entry.get("subbedOut"))
    plays = entry.get("plays") or []
    sub_minutes = [_clock_minute((p.get("clock") or {}).get("displayValue")) for p in plays if p.get("substitution")]
    sub_minutes = [m for m in sub_minutes if m is not None]
    red_minutes = [_clock_minute((p.get("clock") or {}).get("displayValue")) for p in plays if p.get("redCard")]
    red_minutes = [m for m in red_minutes if m is not None]
    if starter:
        start = 0
    elif sub_in:
        if not sub_minutes:
            return None
        start = min(sub_minutes)
    else:
        return None
    stop = end_minute
    if sub_out:
        if starter and sub_minutes:
            stop = max(sub_minutes)
        elif sub_in and len(sub_minutes) >= 2:
            stop = max(sub_minutes)
        else:
            return None
    if red_minutes:
        stop = min(stop, min(red_minutes))
    return max(0, min(stop, end_minute) - start)


def get_json(url, params=None):
    r = None
    for _ in range(2):  # ein Timeout/Verbindungsfehler bricht nicht den ganzen Lauf ab
        try:
            r = requests.get(url, params=params, headers={"Accept": "application/json"}, timeout=20)
            break
        except requests.exceptions.RequestException:
            time.sleep(2)
    if r is None:
        return None
    if r.status_code in (403, 429):
        raise Blocked(f"{r.status_code} {url}")
    if r.status_code != 200:
        return None
    try:
        return r.json()
    except Exception:
        return None



def _native_id(value):
    """Strict ESPN numeric identity, never coerce bool/float or unbounded input."""
    if type(value) is int:
        return str(value) if 0 < value < 10**20 else None
    if type(value) is str and 0 < len(value) <= 20 and value.isascii() and value.isdigit():
        return value if value[0] != "0" else None
    return None


def _explicit_minute_candidate(value):
    """Shape-only candidate: never a verified provider measurement or output value."""
    if type(value) is int:
        return value if 0 <= value <= 130 else None
    if type(value) is float:
        return int(value) if math.isfinite(value) and 0 <= value <= 130 and value.is_integer() else None
    if type(value) is str and 0 < len(value) <= 3 and value.isascii() and value.isdigit():
        n = int(value)
        return n if n <= 130 else None
    return None


class ExplicitMinuteDiagnostic:
    """Aggregates exact named roster-stat observations; all semantics UNVERIFIED.

    Observes even non-emitted roster entries to detect duplicate native identities.
    No individual values or identities leave the diagnostic; the derived-row counter
    describes existing importer output, not these unverified observations.
    """

    def __init__(self):
        self.counts = Counter()
        self.identities = {}

    def observe(self, event_id, entry):
        self.counts["roster_entries"] += 1
        values = []
        stats = entry.get("stats")
        if isinstance(stats, list):
            for stat in stats:
                if not isinstance(stat, dict):
                    continue
                field = stat.get("name")
                if field not in ("minutesPlayed", "minutes"):
                    continue
                self.counts["observed_" + field + "_fields"] += 1
                values.append(_explicit_minute_candidate(stat.get("value")))
        player = entry.get("athlete")
        pid = _native_id(player.get("id")) if isinstance(player, dict) else None
        eid = _native_id(event_id)
        if not eid or not pid:
            self.counts["invalid_identity_roster_entries"] += 1
            if values:
                self.counts["held_invalid_identity_entries"] += 1
            return
        observation = self.identities.setdefault((eid, pid), {
            "entries": 0, "fields": 0, "malformed": False, "values": set(),
        })
        observation["entries"] += 1
        observation["fields"] += len(values)
        observation["malformed"] |= any(v is None for v in values)
        observation["values"].update(v for v in values if v is not None)

    def report(self):
        out = dict.fromkeys((
            "roster_entries", "observed_minutesPlayed_fields", "observed_minutes_fields",
            "invalid_identity_roster_entries", "held_invalid_identity_entries",
            "derived_rows", "derived_zero_rows", "derived_missing_rows",
            "unique_native_identities", "duplicate_native_identities",
            "no_explicit_field", "unverified_single_candidate", "unverified_zero_candidate",
            "held_conflicting_values", "held_duplicate_observations", "held_malformed_values",
        ), 0)
        out.update(self.counts)
        out["unique_native_identities"] = len(self.identities)
        for obs in self.identities.values():
            if obs["entries"] > 1:
                out["duplicate_native_identities"] += 1
            if obs["fields"] == 0:
                out["no_explicit_field"] += 1
            elif len(obs["values"]) > 1:
                out["held_conflicting_values"] += 1
            elif obs["entries"] > 1 or obs["fields"] > 1:
                out["held_duplicate_observations"] += 1
            elif obs["malformed"]:
                out["held_malformed_values"] += 1
            else:
                out["unverified_single_candidate"] += 1
                if obs["values"] == {0}:
                    out["unverified_zero_candidate"] += 1
        return {"probe": "espn_explicit_minutes", "semantics": "UNVERIFIED", **out}


def rows_from_summary(js, event, league_name, minutes_diagnostic=None):
    out = []
    rosters = (js or {}).get("rosters") or []
    names = [((r.get("team") or {}).get("displayName") or "") for r in rosters]
    day = str((event.get("date") or ""))[:10]
    end_minute = match_end_minute(js)
    for i, ros in enumerate(rosters):
        team = names[i]
        opp = names[1 - i] if len(names) == 2 else None
        side = ros.get("homeAway")
        if side not in ("home", "away"):
            tid = str((ros.get("team") or {}).get("id") or "")
            for c in (((js or {}).get("header") or {}).get("competitions") or [{}])[0].get("competitors") or []:
                if str((c.get("team") or {}).get("id") or "") == tid and c.get("homeAway") in ("home", "away"):
                    side = c["homeAway"]
        for p in ros.get("roster") or []:
            if minutes_diagnostic is not None:
                minutes_diagnostic.observe(event.get("id"), p)
            ath = p.get("athlete") or {}
            stats = {s.get("name"): s.get("value") for s in (p.get("stats") or []) if s.get("name")}
            if not stats or float(stats.get("appearances") or 0) < 1:
                continue
            try:
                pid = int(ath.get("id"))
            except (TypeError, ValueError):
                continue
            row = {"match_id": f"espn-{event.get('id')}", "player_id": pid, "player_name": ath.get("displayName"),
                   "team": team, "opponent": opp, "league": league_name, "match_date": day,
                   "position": (p.get("position") or {}).get("abbreviation"), "source": "espn"}
            if side in ("home", "away"):
                row["is_home"] = side == "home"
            for k, col in STAT_MAP.items():
                if k in stats and stats[k] is not None:
                    row[col] = int(round(float(stats[k])))
            minutes = minutes_from_entry(p, end_minute)
            if minutes is not None:
                row["minutes"] = minutes
            if minutes_diagnostic is not None:
                if minutes is None:
                    minutes_diagnostic.counts["derived_missing_rows"] += 1
                else:
                    minutes_diagnostic.counts["derived_rows"] += 1
                    if minutes == 0:
                        minutes_diagnostic.counts["derived_zero_rows"] += 1
            out.append(row)
    return out


def upsert(rows):
    if not rows or not (SB and SK):
        return 0
    h = {"apikey": SK, "Authorization": f"Bearer {SK}", "Content-Type": "application/json",
         "Prefer": "resolution=merge-duplicates,return=minimal"}
    n = 0
    for i in range(0, len(rows), 400):
        part = rows[i:i + 400]
        # PostgREST verlangt gleiche Schluessel je Zeile; nach Schluesselmenge gruppieren, damit fehlende Spalten
        # (z. B. minutes) nie als NULL ueber vorhandene Werte geschrieben werden.
        groups = {}
        for row in part:
            groups.setdefault(tuple(sorted(row.keys())), []).append(row)
        for batch in groups.values():
            r = requests.post(f"{SB}/rest/v1/fplci_player_match?on_conflict=match_id,player_id", headers=h, json=batch, timeout=60)
            if r.status_code >= 300:
                print("upsert fehler", r.status_code, r.text[:200])
                continue
            n += len(batch)
    return n


def main():
    dry = "--dry" in sys.argv
    total, events_n, blocked = 0, 0, None
    rows_all = []
    written = 0
    minutes_diagnostic = ExplicitMinuteDiagnostic()
    try:
        for back in range(START, START + DAYS):
            day_rows = []
            d = (date.today() - timedelta(days=back)).strftime("%Y%m%d")
            for slug, name in LEAGUES.items():
                sbd = get_json(f"{BASE}/{slug}/scoreboard", {"dates": d})
                time.sleep(PAUSE)
                for ev in (sbd or {}).get("events") or []:
                    if not ((ev.get("status") or {}).get("type") or {}).get("completed"):
                        continue
                    events_n += 1
                    js = get_json(f"{BASE}/{slug}/summary", {"event": ev.get("id")})
                    time.sleep(PAUSE)
                    day_rows.extend(rows_from_summary(js, ev, name, minutes_diagnostic))
            rows_all.extend(day_rows)
            if not dry:
                written += upsert(day_rows)  # tageweise speichern, damit ein Abbruch nichts verliert
    except Blocked as exc:
        blocked = str(exc)[:120]
        print("ESPN blockiert, Abbruch ohne Umgehung:", blocked)
    total = len(rows_all)
    info = {"probe": "espn_player_import", "events": events_n, "rows": total, "written": written, "blocked": blocked}
    print(info)
    # Log only: do not change existing persisted/imported data or the control receipt.
    print({**minutes_diagnostic.report(), "scope": "fetched_completed_event_rosters",
           "blocked": blocked is not None, "events_requested": events_n})
    if SB and SK and not dry:
        try:
            requests.post(f"{SB}/rest/v1/netrattler_card_diag", timeout=15,
                          headers={"apikey": SK, "Authorization": f"Bearer {SK}", "Content-Type": "application/json"},
                          json={"info": info})
        except Exception:
            pass


if __name__ == "__main__":
    main()
