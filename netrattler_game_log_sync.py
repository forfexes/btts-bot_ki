"""fplci_player_match (ESPN + FPL-Core-Insights) -> player_game_log (Quelle der Builder-Spielerwahrscheinlichkeiten).
Eine Zeile pro Spieler und Spieltag (Schluessel player_key + 'datum:player_key'). FPL liefert Kurznamen ('Haaland'),
ESPN volle Namen ('Erling Haaland'): FPL-Zeilen werden dem ESPN-Namen zugeordnet und mit ihm zu einer Zeile verschmolzen
(FPL liefert Tackles/Minuten/xG, ESPN den Rest). Alte Zeilen im frueheren Format (event_id ohne ':') werden nach
erfolgreichem Schreiben entfernt (abgeleitete Tabelle, jederzeit aus fplci_player_match neu aufbaubar)."""
import os, re, sys, unicodedata, requests, math, time
from datetime import datetime, timezone
from collections import defaultdict

SB = (os.getenv("SUPABASE_URL") or "").rstrip("/")
SK = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY") or ""
H = {"apikey": SK, "Authorization": f"Bearer {SK}"}
SELECT = ("match_id,player_id,player_name,team,league,match_date,minutes,shots,shots_on,goals,assists,"
          "fouls_committed,fouls_drawn,tackles,yellow,red,saves,xg,source,opponent,is_home")


def norm_name(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z ]", " ", s).split()


def key_of(name):
    return " ".join(norm_name(name))


def name_covers(short, full):
    """Kurzname (auch 'B Fernandes', Initialen) passt in den vollen Namen; gleicher Nachname Pflicht."""
    if not short or not full or short[-1] != full[-1]:
        return False
    for t in short:
        if len(t) == 1:
            if not any(f.startswith(t) for f in full[:-1]):
                return False
        elif t not in full:
            return False
    return True


_TEAM_ALIAS = {"utd": "united", "spurs": "tottenham", "wolves": "wolverhampton", "forest": "nottingham",
               "brighton": "brighton", "newcastle": "newcastle", "villa": "aston"}


def _team_tokens(x):
    toks = set()
    for t in norm_name(x):
        toks.add(_TEAM_ALIAS.get(t, t))
    return toks - {"fc", "afc", "cf", "and", "hove", "albion", "hotspur"}


def team_sim(a, b):
    ta, tb = _team_tokens(a), _team_tokens(b)
    if not ta or not tb:
        return False
    short, long_ = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    return all(any(l.startswith(t[:3]) for l in long_) for t in short)


def season_of(day):
    y, m = int(str(day)[:4]), int(str(day)[5:7])
    return y if m >= 7 else y - 1


def to_log_row(r):
    """Einzelne Zeile (ohne Zusammenfuehrung) im Zielformat; None wenn kein Einsatz belegt."""
    name = str(r.get("player_name") or "").strip()
    if not name or not r.get("match_date") or not r.get("match_id"):
        return None
    # Reject future-dated 'finished' source rows, including legacy rows already in Supabase.
    if str(r["match_date"])[:10] > datetime.now(timezone.utc).date().isoformat():
        return None
    if r.get("source") != "espn":  # ESPN liefert nur eingesetzte Spieler, aber keine Minuten
        try:
            if float(r.get("minutes") or 0) <= 0:
                return None
        except (TypeError, ValueError):
            return None
    sides = {}
    if r.get("is_home") in (True, False) and r.get("team") and r.get("opponent"):
        # Only a measured side (ESPN home/away flag) is written; unknown stays absent, never NULL-overwritten.
        sides = {"home_team": r["team"] if r["is_home"] else r["opponent"],
                 "away_team": r["opponent"] if r["is_home"] else r["team"]}
    return {**sides,
        "player_key": key_of(name), "event_id": f"{r['match_date']}:{key_of(name)}", "source": r.get("source") or "fplci",
        "player_id": str(r.get("player_id") or ""), "player_name": name, "team": r.get("team"),
        "league": r.get("league"), "match_date": r["match_date"], "minutes": r.get("minutes"),
        "shots": r.get("shots"), "sot": r.get("shots_on"), "goals": r.get("goals"), "assists": r.get("assists"),
        "fouls_committed": r.get("fouls_committed"), "fouls_won": r.get("fouls_drawn"), "tackles": r.get("tackles"),
        "yellow_cards": r.get("yellow"), "red_cards": r.get("red"), "saves": r.get("saves"), "xg": r.get("xg"),
    }


def _espn_surname_index(rows):
    """Preserve source row order and multiplicity; name_covers requires equal surname."""
    index = defaultdict(list)
    for r in rows:
        if r.get("source") == "espn" and r.get("player_name"):
            day = r["match_date"]
            tokens = norm_name(r["player_name"])
            if tokens:
                index[(day, tokens[-1])].append((r, tokens))
    return index


def _native_provider(row):
    # FPLCI's omitted source is its existing default, not an APIF/ESPN alias.
    source = row.get("source")
    if source is None or source == "" or source == "fplci":
        return "fplci"
    if type(source) is str and source in ("apif", "espn"):
        return source
    return None


def _native_provider_identity(row):
    source = _native_provider(row)
    if source is None:
        return None

    def component(value):
        # Native numeric values may arrive as JSON numbers or strings.
        if type(value) is int and 0 < value < 10**32:
            return str(value)
        if (type(value) is str and 0 < len(value) <= 128 and value == value.strip()
                and value.isascii() and not any(ch.isspace() for ch in value)):
            return value
        return None

    fixture = component(row.get("match_id"))
    player = component(row.get("player_id"))
    if not fixture or not player or not re.fullmatch(r"[1-9][0-9]{0,18}", player):
        return None
    # Existing native provider import formats. Legacy ambiguous IDs may be
    # retained as single observations, but cannot prove a duplicate identity.
    if source == "apif" and not re.fullmatch(r"apif:[1-9][0-9]{0,18}", fixture):
        return None
    if source == "espn" and not re.fullmatch(r"espn-[1-9][0-9]{0,18}", fixture):
        return None
    if source == "fplci":
        # Mirror the existing importer tournament-slug prefix, not an inferred
        # numeric FPL/ESPN crosswalk. The raw date supplies the season scope.
        try:
            season = season_of(row.get("match_date"))
        except (TypeError, ValueError):
            return None
        prefix = f"{season % 100:02d}-{(season + 1) % 100:02d}-"
        body = fixture[len(prefix):] if fixture.startswith(prefix) else ""
        if not re.fullmatch(r"(?:prem|champions-league|europa-league|conference-league|efl-cup|fa-cup)-.+-vs-.+", body):
            return None
    return source, fixture, player


def _merge_native_observations(first, next_row, metadata=None):
    """Prove one source-native identity, not a fuzzy cross-provider match."""
    first_provider, next_provider = _native_provider(first), _native_provider(next_row)
    if first_provider and next_provider and first_provider != next_provider:
        return None, "cross_provider_unbound"
    identity, next_identity = _native_provider_identity(first), _native_provider_identity(next_row)
    if identity is None or next_identity is None:
        return None, "native_identity_missing"
    if identity[1] != next_identity[1]:
        return None, "native_fixture_conflict"
    if identity[2] != next_identity[2]:
        return None, "native_player_conflict"
    # Native IDs prove the entity, but conflicting observed context blocks
    # the whole synthetic key. Missing context never implies the opposite side.
    known = {} if metadata is None else dict(metadata)
    for raw in (first, next_row):
        for field in ("team", "opponent", "league", "is_home"):
            value = raw.get(field)
            if value is None or (type(value) is str and not value.strip()):
                continue
            if field == "is_home":
                if type(value) is not bool:
                    return None, "context_conflict"
            else:
                if type(value) is not str:
                    return None, "context_conflict"
                value = value.strip().casefold()
            if field in known and known[field] != value:
                return None, "context_conflict"
            known[field] = value
    return known, None


def _standalone_cross_provider_observation(key, raw_candidates):
    """Choose a standalone raw projection, never assert a provider crosswalk."""
    identities = [_native_provider_identity(r) for r in raw_candidates]
    if (len(identities) < 2 or any(i is None for i in identities)
            or len({i[0] for i in identities}) != len(identities)):
        return None, None
    # Different provider-native namespaces and club labels are not comparable.
    # Each observation must have its own complete context. Same day, league and
    # side are exclusion guards only, not positive evidence of a shared fixture.
    # The surviving row stands independently; discarded club labels are not used.
    def context(raw):
        values = tuple(raw.get(field) for field in ("team", "league", "opponent"))
        if not all(type(v) is str and v.strip() and v == v.strip() for v in values):
            return None
        side = raw.get("is_home")
        if type(side) is not bool or values[0].casefold() == values[2].casefold():
            return None
        return (values[1], side, raw.get("match_date"))

    contexts = [context(r) for r in raw_candidates]
    if contexts[0] is None or any(c != contexts[0] for c in contexts):
        return None, None
    if not all(type(r.get("player_name")) is str and r["player_name"].strip() for r in raw_candidates):
        return None, None
    original = [to_log_row(r) for r in raw_candidates]
    if any(r is None or not r["player_key"] for r in original):
        return None, None
    native_named = [r for r in original if (r["player_key"], r["match_date"]) == key]
    if len(native_named) == 1:
        # Only the other candidates' legacy name rewrites made this a collision.
        # Retain the exact original native-named observation. Its fields, source,
        # and display name are not filled from any discarded raw observation.
        # Thus complementary minutes, xG, tackles, shots/SOT, goals, assists,
        # fouls/cards, saves or side evidence from those rows may be lost.
        # Own complete context and same day/league/side only exclude obvious conflicts; no crosswalk.
        return native_named[0], "rewrite_only_single"
    # Two or more independently named rows may be different people despite
    # identical displayed context/measurements. No dominant-row guess.
    return None, None

_NATIVE_MEASURED_FIELDS = ("minutes", "shots", "sot", "goals", "assists", "fouls_committed", "fouls_won",
                           "tackles", "yellow_cards", "red_cards", "saves", "xg")


def _native_measurement_conflict(a, b):
    """A non-NULL native measurement has no safe winner if observations disagree."""
    if a is None or b is None:
        return False

    def numeric(value):
        return type(value) is int or (type(value) is float and math.isfinite(value))

    if numeric(a) and numeric(b):
        # Python compares int/float exactly without coercing a huge int to float.
        return a != b
    # Invalid inputs do not gain numeric equivalence (bool is not a measured count).
    # Preserve identical legacy malformed values; NaN never compares equal.
    return type(a) is not type(b) or a != b


def build_canonical(rows, diagnostics=None):
    """rows: Rohzeilen aus fplci_player_match -> Liste verschmolzener Log-Zeilen."""
    espn_by_surname = _espn_surname_index(rows)
    # FPL-Spieler-ID ist nur pro Saison gueltig -> Schluessel (Saison, ID); zusaetzlich Kurzname+Verein
    name_of, short_to = {}, defaultdict(set)
    for r in rows:
        if r.get("source") == "espn" or not r.get("player_name"):
            continue
        toks = norm_name(r["player_name"])
        if not toks:
            continue
        cands = []
        for e, et in espn_by_surname.get((r["match_date"], toks[-1]), []):
            if name_covers(toks, et) and team_sim(r.get("team"), e.get("team")):
                cands.append(e)
        if len(cands) == 1:
            name_of.setdefault((r.get("source"), season_of(r["match_date"]), str(r.get("player_id"))), cands[0]["player_name"])
            short_to[key_of(r["player_name"])].add((cands[0]["player_name"], cands[0].get("team")))
    merged = {}
    quarantined = {}
    cross_provider_groups = {}
    measurement_conflicts = set()
    for r in rows:
        rr = dict(r)
        if r.get("source") != "espn":
            canon = name_of.get((r.get("source"), season_of(r["match_date"]), str(r.get("player_id"))))
            if not canon:  # Vorsaison: Kurzname eindeutig und gleicher Verein
                opts = short_to.get(key_of(r["player_name"]), set())
                names = {n for n, _ in opts}
                if len(names) == 1 and any(team_sim(r.get("team"), t) for _, t in opts):
                    canon = next(iter(names))
            if canon:
                rr["player_name"] = canon
        row = to_log_row(rr)
        if not row:
            continue
        k = (row["player_key"], row["match_date"])
        if k in quarantined:
            if k in cross_provider_groups:
                raw_candidates = cross_provider_groups[k]
                provider = _native_provider(r)
                if provider is None or any(_native_provider(x) == provider for x in raw_candidates):
                    # A repeated provider cannot be rescued by cross-source
                    # fallback: retain the existing sticky quarantine.
                    del cross_provider_groups[k]
                else:
                    raw_candidates.append(r)
            continue
        previous = merged.get(k)
        if previous is None:
            # Retain a raw reference only; never attach proof or other fields to output.
            merged[k] = (row, r, None)
        else:
            old, first_raw, prior_evidence = previous
            evidence, reason = _merge_native_observations(first_raw, r, prior_evidence)
            if reason is not None:
                # The same synthetic key cannot represent two unbound entities.
                # Keep neither; a later third candidate cannot resurrect it.
                del merged[k]
                quarantined[k] = reason
                if reason == "cross_provider_unbound" and prior_evidence is None:
                    cross_provider_groups[k] = [first_raw, r]
                continue
            # Only observations with proven identical native identity/context reach this point.
            if any(_native_measurement_conflict(old.get(f), row.get(f)) for f in _NATIVE_MEASURED_FIELDS):
                measurement_conflicts.add(k)
            # Existing measured-value priority within the proven native identity.
            fpl_first = row if row["source"] != "espn" else old
            other = old if fpl_first is row else row
            out = dict(other)
            for f, v in fpl_first.items():
                if v is not None and (f in ("minutes", "tackles", "xg") or out.get(f) is None):
                    out[f] = v
            out["source"] = row["source"]  # same provider; never invent blended provenance
            merged[k] = (out, first_raw, evidence)
    # Structural identity/context quarantine takes precedence over measured conflicts.
    # A later matching duplicate cannot resurrect a measurement-conflicted key.
    for k in measurement_conflicts:
        if k in merged:
            del merged[k]
            quarantined[k] = "native_measurement_conflict"
    salvaged = defaultdict(int)
    for k, raw_candidates in cross_provider_groups.items():
        standalone, reason = _standalone_cross_provider_observation(k, raw_candidates)
        if standalone is not None:
            merged[k] = (standalone, None, None)
            del quarantined[k]
            salvaged[reason] += 1
    if salvaged:
        print("CANONICAL_STANDALONE_FALLBACK: " +
              ", ".join(f"{key}={salvaged[key]}" for key in sorted(salvaged)))
    if quarantined:
        counts = defaultdict(int)
        for reason in quarantined.values():
            counts[reason] += 1
        print(f"CANONICAL_IDENTITY_QUARANTINE: {len(quarantined)} synthetic keys withheld; first_observed_reason "
              + ", ".join(f"{key}={counts[key]}" for key in sorted(counts)))
    if diagnostics is not None:
        # Private local observer for offline audit only; do not log keys or alter writer output.
        diagnostics["quarantined_key_reasons"] = dict(quarantined)
    return [row for row, _, _ in merged.values()]


def trim_rows(rows, max_games=25, active_days=60, today=None):
    """Speicher sparen: je Spieler nur die letzten max_games Spiele, Spieler ohne Einsatz seit active_days entfallen."""
    from datetime import date, timedelta
    ref = today or date.today()
    cutoff = (ref - timedelta(days=active_days)).isoformat()
    by = defaultdict(list)
    today_s = ref.isoformat()
    for r in rows:
        if str(r.get("match_date") or "")[:10] > today_s:
            continue
        by[r["player_key"]].append(r)
    out = []
    for lst in by.values():
        lst.sort(key=lambda x: x["match_date"], reverse=True)
        if lst[0]["match_date"] < cutoff:
            continue
        out.extend(lst[:max_games])
    return out


class QuotaPaused(RuntimeError):
    pass


class RawInventoryError(RuntimeError):
    """An incomplete or inconsistent raw inventory must never reach the writer."""


def _raw_pk(row):
    # Match the PostgreSQL primary-key types, not inferred provider IDs.
    # Legacy text/negative IDs are retained for the existing identity audit.
    if not isinstance(row, dict) or type(row.get("match_id")) is not str:
        raise RawInventoryError("invalid raw primary key")
    pid = row.get("player_id")
    if type(pid) is str and re.fullmatch(r"-?(?:0|[1-9][0-9]{0,18})", pid):
        pid = int(pid)
    if type(pid) is not int or not -(2**63) <= pid < 2**63:
        raise RawInventoryError("invalid raw primary key")
    return row["match_id"], pid


def fetch_all():
    """Observed complete-count window; separate REST pages are not transactional."""
    from datetime import timedelta
    days = int(os.getenv("GAME_LOG_FETCH_DAYS", "540"))
    since = (datetime.now(timezone.utc) - timedelta(days=days)).date().isoformat()
    rows, off, total, last_size = [], 0, None, None
    closed_matches, last_match, last_pid = set(), None, None
    while True:
        # Count exactly at the first and predicted final page, not every
        # page of the large table. Intermediate pages cannot reach the known
        # total even if the server-side page cap increases mid-run.
        exact = total is None or total - off <= last_size
        limit = 1000 if total is None else min(1000, total - off - (not exact))
        headers = {**H, "Prefer": "count=exact"} if exact else H
        r = requests.get(f"{SB}/rest/v1/fplci_player_match", headers=headers, timeout=60, params={
            "select": SELECT, "order": "match_id.asc,player_id.asc", "limit": str(limit), "offset": str(off),
            "match_date": f"gte.{since}"})
        if r.status_code == 402:
            raise QuotaPaused("Supabase-Quota (402)")
        if r.status_code not in (200, 206):
            raise RawInventoryError(f"raw inventory HTTP {r.status_code}")
        try:
            part = r.json()
            cr = r.headers.get("Content-Range")
        except (ValueError, AttributeError, TypeError):
            raise RawInventoryError("malformed raw inventory response") from None
        if not isinstance(part, list) or len(part) > limit or type(cr) is not str:
            raise RawInventoryError("malformed raw inventory page")
        if not part:
            if off == 0 and cr == "*/0":
                return rows
            raise RawInventoryError("raw inventory ended before exact count")
        match = re.fullmatch(r"([0-9]{1,12})-([0-9]{1,12})/([0-9]{1,12}|\*)", cr)
        if match is None:
            raise RawInventoryError("raw inventory Content-Range required")
        first, last = map(int, match.groups()[:2])
        page_total = int(match.group(3)) if match.group(3) != "*" else None
        if exact and page_total is None:
            raise RawInventoryError("raw inventory exact count required")
        if total is None:
            total = page_total
        if (first != off or last != off + len(part) - 1 or last >= total
                or (page_total is not None and page_total != total)):
            raise RawInventoryError("raw inventory range or total inconsistent")
        for row in part:
            match_id, pid = _raw_pk(row)
            # PostgreSQL text ordering uses its locale; do not compare Python
            # lexical text order. The ordered query must keep each match group
            # contiguous and bigint athlete IDs strictly increasing within it.
            if match_id != last_match:
                if match_id in closed_matches:
                    raise RawInventoryError("raw inventory match group reopened")
                if last_match is not None:
                    closed_matches.add(last_match)
                last_match, last_pid = match_id, pid
            else:
                if pid <= last_pid:
                    raise RawInventoryError("raw inventory primary key order or duplicate")
                last_pid = pid
        rows.extend(part)
        last_size = len(part)
        off += last_size
        if off == total:
            if not exact or page_total != total:
                raise RawInventoryError("raw inventory final exact count missing")
            # Exact reported count reached, so no additional empty sentinel GET.
            return rows


def fetch_existing_keys(out, today, refresh_days):
    """Inventory only old canonical target keys; recent rows are insert-attempted anyway.

    Bounds follow the date prefix of the event_id itself, NOT the stored
    match_date column. A legacy row with a wrong/null match_date must still
    be recognised by its exact (player_key,event_id) conflict identity.
    No pruning; unexpected input or unusable inventory fails closed.
    """
    from datetime import date, timedelta
    cutoff = (today - timedelta(days=refresh_days)).isoformat()
    wanted, days = {}, []
    for row in out:
        key, event, day = row.get("player_key"), row.get("event_id"), row.get("match_date")
        if not isinstance(key, str) or not key or not isinstance(day, str):
            return None
        try:
            if date.fromisoformat(day).isoformat() != day or event != f"{day}:{key}":
                return None
        except ValueError:
            return None
        if day < cutoff:
            wanted[event] = key
            days.append(day)
    if not wanted:
        return {}
    lower = min(days)
    upper = (date.fromisoformat(max(days)) + timedelta(days=1)).isoformat()
    inventory, off = {}, 0
    while True:
        r = requests.get(f"{SB}/rest/v1/player_game_log", headers=H, timeout=60, params={
            "select": "player_key,event_id", "order": "event_id.asc,player_key.asc",
            "limit": "1000", "offset": str(off),
            "and": f"(event_id.gte.{lower},event_id.lt.{upper})"})
        if not r.ok:
            return None
        try:
            part = r.json()
        except ValueError:
            return None
        if not isinstance(part, list):
            return None
        if not part:
            return inventory
        for item in part:
            if not isinstance(item, dict):
                return None
            key, event = item.get("player_key"), item.get("event_id")
            if not isinstance(key, str) or not isinstance(event, str):
                return None
            if event in wanted:
                if key != wanted[event] or event in inventory:
                    return None  # conflicting identity or duplicate/unstable page
                inventory[event] = (key, event[:10])
        off += len(part)


def plan_writes(out, existing, today=None, refresh_days=None):
    """Delta statt Vollschreiben: nur neue Schluessel und juengste Spiele zum Insert versuchen.
    Bereits bestehende synthetische Schluessel bleiben unveraendert (siehe sync_update).
    Rueckgabe: (insert_versuche, veraltete_event_ids)."""
    from datetime import date as _date, timedelta
    if existing is None:
        return list(out), []
    refresh_days = int(os.getenv("GAME_LOG_REFRESH_DAYS", "7")) if refresh_days is None else refresh_days
    today = today or datetime.now(timezone.utc).date()
    if isinstance(today, str):
        today = _date.fromisoformat(today)
    cutoff = (today - timedelta(days=refresh_days)).isoformat()
    wanted = {o["event_id"] for o in out}
    if any(o["event_id"] in existing and existing[o["event_id"]][0] != o.get("player_key")
           for o in out):
        raise ValueError("conflicting game-log identity")
    write = [o for o in out if o["event_id"] not in existing
             or str(o.get("match_date") or "")[:10] >= cutoff]
    stale = sorted(e for e in existing if e not in wanted)
    return write, stale


def sync_update(write):
    # The synthetic name/day PK is not a source-native fixture identity.
    # A recent refresh may represent another fixture/player or omit measured stats.
    # Insert only; keep every existing row untouched until native identity can
    # be proven transactionally. The return value counts acknowledged input rows,
    # not actual inserts (return=minimal supplies no per-row receipt).
    acknowledged = 0
    # PostgREST fills missing keys with NULL per batch: group by key set so rows without a known
    # home/away side never overwrite a value that was patched earlier.
    groups = {}
    for row in write:
        # Keep previous sparse payload contract for new rows: NULL shots/passes
        # mean unobserved. Preserve measured 0 and group homogeneous keys.
        payload = {k: v for k, v in row.items() if not (k in ("shots", "passes") and v is None)}
        groups.setdefault(tuple(sorted(payload)), []).append(payload)
    batches = [g[i:i + 800] for g in groups.values() for i in range(0, len(g), 800)]
    for part in batches:
        try:
            w = requests.post(f"{SB}/rest/v1/player_game_log?on_conflict=player_key,event_id",
                              timeout=60, json=part,
                              headers={**H, "Content-Type": "application/json",
                                       "Prefer": "resolution=ignore-duplicates,return=minimal"})
        except requests.RequestException:
            print(f"WRITE_FAILED: {acknowledged}/{len(write)} acknowledged input rows; request failed")
            return acknowledged, 1
        if not w.ok:
            try:
                payload = w.json()
                code = payload.get("code") if isinstance(payload, dict) else None
            except ValueError:
                code = None
            if code == "53100" or w.status_code == 402:
                print(f"::warning::CAPACITY_PAUSED: {acknowledged}/{len(write)} acknowledged; no retries or prune")
                return acknowledged, 75
            print(f"WRITE_FAILED: {acknowledged}/{len(write)} acknowledged; HTTP {w.status_code}")
            return acknowledged, 1
        acknowledged += len(part)
    return acknowledged, 0

# fplci_player_match lacks a passes column (V1 schema); never add an
# unsupported SELECT or synthesize it from another statistic.  The daily
# APIF table contains measured passes with native fixture/player keys.
PASS_REPAIR_SCAN=150
PASS_REPAIR_FIXTURES=5
PASS_REPAIR_PATCHES=50
PASS_REPAIR_SECONDS=90
PASS_TARGET_FIELDS="player_key,event_id,player_id,player_name,source,match_date,team,league,minutes,passes"
PASS_SOURCE_FIELDS="fixture_id,player_id,player_name,match_date,team,minutes,passes"
PASS_FPL_FIELDS="match_id,player_id,player_name,source,match_date,team,league,minutes"


class PassRepairStop(RuntimeError):
    pass


def _pass_timeout(deadline):
    left=deadline-time.monotonic()
    if left<=0:
        raise PassRepairStop("time cap")
    return min(20,left)


def _pass_id(value):
    if type(value) is int and value>0:
        return value
    if isinstance(value,str) and re.fullmatch(r"[1-9][0-9]{0,18}",value):
        return int(value)
    return None


def _pass_minutes(value):
    if type(value) not in (int,float):
        return None
    return int(value) if 0 < value <= 180 and math.isfinite(value) and int(value)==value else None


def _pass_day(value):
    from datetime import date
    if not isinstance(value,str):
        return None
    try:
        return value if date.fromisoformat(value).isoformat()==value else None
    except ValueError:
        return None


def _pass_target_identity(row, require_null=True):
    if not isinstance(row,dict) or row.get("source")!="apif":
        return None
    day=_pass_day(row.get("match_date")); pid=_pass_id(row.get("player_id"))
    name,team,league=(row.get(k) for k in ("player_name","team","league"))
    if not all(isinstance(v,str) and v.strip() for v in (name,team,league)):
        return None
    key=key_of(name); minutes=_pass_minutes(row.get("minutes"))
    if (not key or not day or not pid or not minutes or str(pid)!=row.get("player_id")
            or row.get("player_key")!=key or row.get("event_id")!=f"{day}:{key}"):
        return None
    if require_null and ("passes" not in row or row["passes"] is not None):
        return None
    return day,pid,name,team,league,minutes,key


def _pass_windows(today):
    from datetime import timedelta
    lower=today-timedelta(days=14); upper=today-timedelta(days=1)
    pivot=lower+timedelta(days=today.toordinal()%14)
    yield pivot.isoformat(),upper.isoformat()
    if pivot>lower:
        yield lower.isoformat(),(pivot-timedelta(days=1)).isoformat()


def _pass_rows(response,limit,stage,complete=False):
    status=response.status_code
    if status not in (200,206):
        raise PassRepairStop(f"{stage} HTTP {status}" if type(status) is int and 100<=status<=599 else stage+" invalid status")
    data=response.json()
    if not isinstance(data,list) or len(data)>limit:
        raise PassRepairStop(stage+" malformed page")
    if complete:
        if len(data)>=limit:
            raise PassRepairStop(stage+" page cap")
        # The exact-day lookup must prove no second fixture was hidden by a cap.
        cr=response.headers.get("Content-Range")
        expected=f"0-{len(data)-1}/{len(data)}" if data else "*/0"
        if cr!=expected:
            raise PassRepairStop(stage+" incomplete or unproven page")
    return data


def _pass_exact_candidates(targets, raw, canonical):
    """Find source-native identities without any fuzzy/alias matching.
    
    The target key omits fixture ID; prove uniqueness through both the
    complete already-fetched raw inventory and current canonical output.
    """
    by_key={}; target_days=set(); target_ids=set()
    for row in targets:
        ident=_pass_target_identity(row)
        if ident is None:
            continue
        day,pid,_,_,_,_,key=ident
        candidate=(day,key)
        if candidate in by_key:
            by_key[candidate]=None  # ambiguous target
        else:
            by_key[candidate]=(row,ident)
        target_days.add(day); target_ids.add((day,pid))
    raw_key=defaultdict(list); raw_id=defaultdict(list); current=defaultdict(list)
    for row in raw:
        day=row.get("match_date")
        if day not in target_days:
            continue
        k=(day,key_of(row.get("player_name")))
        if k in by_key:
            raw_key[k].append(row)
        if row.get("source")=="apif":
            pid=_pass_id(row.get("player_id"))
            if (day,pid) in target_ids:
                raw_id[day,pid].append(row)
    for row in canonical:
        k=(row.get("match_date"),row.get("player_key"))
        if k in by_key:
            current[k].append(row)
    out=[]
    for k,item in by_key.items():
        if item is None or len(raw_key[k])!=1 or len(current[k])!=1:
            continue
        row,ident=item
        day,pid,name,team,league,minutes,key=ident
        if len(raw_id[day,pid])!=1 or raw_key[k][0] is not raw_id[day,pid][0]:
            continue
        if _pass_target_identity(current[k][0],require_null=False)!=ident:
            continue
        source=raw_id[day,pid][0]
        mid=source.get("match_id")
        if not isinstance(mid,str) or not re.fullmatch(r"apif:[1-9][0-9]{0,18}",mid):
            continue
        if (source.get("player_name")!=name or source.get("team")!=team or source.get("league")!=league
                or _pass_minutes(source.get("minutes"))!=minutes):
            continue
        out.append((row,ident,int(mid[5:])))
    return out


def repair_recent_passes(raw,canonical,today):
    """Disable hidden transport retries only while repairing exact cells."""
    from netrattler_quota_retry import without_retries
    with without_retries():
        return _repair_recent_passes(raw,canonical,today)


def _repair_recent_passes(raw,canonical,today):
    """NULL-only measured bridge; no provider calls or bulk history writes.

    Candidate keys are strictly APIF-only, never a cross-provider merge.
    """
    deadline=time.monotonic()+PASS_REPAIR_SECONDS
    target_url=f"{SB}/rest/v1/player_game_log"
    source_url=f"{SB}/rest/v1/apif_player_match"
    fpl_url=f"{SB}/rest/v1/fplci_player_match"
    updated=attempted=0
    try:
        targets=[]
        for lo,hi in _pass_windows(today):
            left=PASS_REPAIR_SCAN-len(targets)
            if left<=0:
                break
            resp=requests.get(target_url,headers=H,timeout=_pass_timeout(deadline),params={
                "select":PASS_TARGET_FIELDS,"source":"eq.apif","passes":"is.null","minutes":"gt.0",
                "and":f"(match_date.gte.{lo},match_date.lte.{hi})",
                "order":"match_date.asc,player_key.asc,event_id.asc","limit":left})
            part=_pass_rows(resp,left,"target")
            for row in part:
                day=_pass_day(row.get("match_date")) if isinstance(row,dict) else None
                if (not day or not lo<=day<=hi or row.get("source")!="apif"
                        or "passes" not in row or row["passes"] is not None
                        or type(row.get("minutes")) not in (int,float) or not row["minutes"]>0):
                    raise PassRepairStop("invalid target query response")
                # Missing identity metadata itself is an unresolved gap, not proof; skip locally.
            targets.extend(part)
        eligible=_pass_exact_candidates(targets,raw,canonical)
        # Count distinct native fixture IDs, not candidate rows.
        selected=[]; fixtures=set()
        for item in eligible:
            fid=item[2]
            if fid not in fixtures and len(fixtures)>=PASS_REPAIR_FIXTURES:
                continue
            fixtures.add(fid); selected.append(item)
        by_day=defaultdict(list)
        for item in selected:
            by_day[item[1][0]].append(item)
        for day, items in by_day.items():
            if attempted>=PASS_REPAIR_PATCHES:
                break
            ids=sorted({item[1][1] for item in items})
            # The existing 540-day sync read is not a transactionally stable
            # proof of absence. Reconfirm source-native uniqueness with a
            # bounded exact-day/ID read before touching the daily APIF table.
            fpl=requests.get(fpl_url,headers={**H,"Prefer":"count=exact"},timeout=_pass_timeout(deadline),params={
                "select":PASS_FPL_FIELDS,"source":"eq.apif","match_date":f"eq.{day}",
                "player_id":"in.("+",".join(map(str,ids))+")","order":"player_id.asc,match_id.asc","limit":200})
            native=defaultdict(list)
            for source in _pass_rows(fpl,200,"native history",complete=True):
                pid=_pass_id(source.get("player_id")) if isinstance(source,dict) else None
                mid=source.get("match_id") if isinstance(source,dict) else None
                if (pid not in ids or source.get("source")!="apif" or source.get("match_date")!=day
                        or not isinstance(mid,str) or not re.fullmatch(r"apif:[1-9][0-9]{0,18}",mid)):
                    raise PassRepairStop("invalid native history identity")
                native[pid].append(source)
            verified_items=[]
            for item in items:
                _,ident,fid=item
                _,pid,name,team,league,minutes,_=ident
                candidates=native.get(pid,[])
                if len(candidates)!=1:
                    continue
                source=candidates[0]
                if (source["match_id"]==f"apif:{fid}" and source.get("player_name")==name
                        and source.get("team")==team and source.get("league")==league
                        and _pass_minutes(source.get("minutes"))==minutes):
                    verified_items.append(item)
            items=verified_items
            if not items:
                continue
            ids=sorted({item[1][1] for item in items})
            # Exact day + bounded player IDs, not just fixture filter: a
            # second fixture on the same day would make a synthetic key ambiguous.
            resp=requests.get(source_url,headers={**H,"Prefer":"count=exact"},timeout=_pass_timeout(deadline),params={
                "select":PASS_SOURCE_FIELDS,"match_date":f"eq.{day}",
                "player_id":"in.("+",".join(map(str,ids))+")",
                "order":"player_id.asc,fixture_id.asc","limit":200})
            observations=defaultdict(list)
            for source in _pass_rows(resp,200,"daily source",complete=True):
                pid=_pass_id(source.get("player_id")) if isinstance(source,dict) else None
                if pid not in ids or source.get("match_date")!=day or not _pass_id(source.get("fixture_id")):
                    raise PassRepairStop("invalid daily source identity")
                observations[pid].append(source)
            for row,ident,fid in items:
                if attempted>=PASS_REPAIR_PATCHES:
                    break
                _,pid,name,team,league,minutes,key=ident
                candidates=observations.get(pid,[])
                if len(candidates)!=1:
                    continue  # missing or ambiguous same-day native source
                source=candidates[0]; value=source.get("passes")
                if (_pass_id(source.get("fixture_id"))!=fid or source.get("player_name")!=name
                        or source.get("team")!=team or _pass_minutes(source.get("minutes"))!=minutes
                        or type(value) is not int or value<0):
                    continue
                filters={k:f"eq.{row[k]}" for k in ("player_key","event_id","player_id","player_name","source",
                                                    "match_date","team","league","minutes")}
                filters.update({"passes":"is.null","select":PASS_TARGET_FIELDS})
                timeout=_pass_timeout(deadline); attempted+=1
                result=requests.patch(target_url,headers={**H,"Content-Type":"application/json","Prefer":"return=representation"},
                                      timeout=timeout,params=filters,json={"passes":value})
                if result.status_code!=200:
                    status=result.status_code
                    raise PassRepairStop(f"PATCH HTTP {status}" if type(status) is int and 100<=status<=599 else "PATCH invalid status")
                actual=_pass_rows(result,1,"PATCH")
                if not actual:
                    continue  # concurrent measurement or target changed; never retry
                returned=actual[0]
                if (_pass_target_identity(returned,require_null=False)!=ident
                        or type(returned.get("passes")) not in (int,float) or returned["passes"]!=value):
                    raise PassRepairStop("ambiguous PATCH return")
                updated+=1
    except (PassRepairStop,TypeError,ValueError,KeyError,AttributeError,requests.RequestException) as exc:
        reason=str(exc) if isinstance(exc,PassRepairStop) else "transport or malformed response"
        print(f"::warning::passes repair stopped ({reason}); no retry")
    print(f"passes repair: confirmed={updated} attempted={attempted}; missing or ambiguous observations stay unknown")
    return updated


def _build_canonical_with_optional_audit(rows):
    if os.getenv("GAME_LOG_NATIVE_AUDIT") != "1":
        return build_canonical(rows)
    diagnostics = {}
    canonical = build_canonical(rows, diagnostics=diagnostics)
    try:
        import json
        from netrattler_native_recovery_audit import audit_observed
        # Existing fetch_all is not completeness-proven. Reuse its exact run
        # observations only; no inventory/provider reads and no model claims.
        info = audit_observed(rows, canonical, diagnostics,
                              as_of=datetime.now(timezone.utc).date(),
                              run_local_observation=True)
        print("NATIVE_RECOVERY_AUDIT: " + json.dumps(info, sort_keys=True))
    except Exception:
        try:
            print("::warning::native recovery audit unavailable; writer unchanged")
        except Exception:
            pass
    return canonical


def main():
    if not SB or not SK:
        print("SUPABASE fehlt"); return 1
    try:
        rows = fetch_all()
    except QuotaPaused as e:
        print(f"::warning::CAPACITY_PAUSED: {e}"); return 75
    except RawInventoryError as e:
        print(f"READ_FAILED: {e}; refusing bulk writes and prune"); return 1
    out = trim_rows(_build_canonical_with_optional_audit(rows), int(os.getenv('GAME_LOG_MAX_GAMES', '25')), int(os.getenv('GAME_LOG_ACTIVE_DAYS', '60')))
    if not out:
        print("NO_CANDIDATES: no player history to sync")
        return 0
    today = datetime.now(timezone.utc).date()
    refresh_days = int(os.getenv("GAME_LOG_REFRESH_DAYS", "7"))
    existing = fetch_existing_keys(out, today, refresh_days)
    if existing is None:
        print("READ_FAILED: no existing-key inventory; refusing bulk writes and prune")
        return 1
    try:
        write, _ = plan_writes(out, existing, today=today, refresh_days=refresh_days)
    except ValueError:
        print("READ_FAILED: conflicting game-log identity; refusing writes")
        return 1
    run_start = datetime.now(timezone.utc).isoformat()
    for o in write:
        o["updated_at"] = run_start
    ok, status = sync_update(write)
    print(f"player_game_log: {ok}/{len(write)} Insert-Versuche bestaetigt (Soll gesamt {len(out)}, "
          f"unveraendert uebersprungen {len(out) - len(write)}; "
          "Anzahl neuer Zeilen unbekannt; vorhandene Schluessel nicht aktualisiert)")
    if status:
        return status
    if os.getenv("GAME_LOG_REPAIR_PASSES")=="1":
        repair_recent_passes(rows,out,today)
    # Older keys are not deleted without a verified archive/restore.
    return 0


if __name__ == "__main__":
    sys.exit(main())
