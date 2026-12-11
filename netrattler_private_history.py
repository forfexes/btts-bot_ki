"""Optional read-only card history from the pinned, private V2 archive.

No secrets, archives, or release artefacts are written to the repo or logs.
A failed download or integrity check yields no private rows, so callers keep
their pre-existing fallbacks. Do not enable deletion on the strength of a
successful local test.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

import requests

ARCHIVE = "forfexes/btts-bot"
REF = "568ec652919f7179f80908bc7eec38de4ddc8bde"
EXPECTED = {2016: 13655, 2017: 13899, 2018: 13667, 2019: 13611,
            2020: 10796, 2021: 14702, 2022: 14065, 2024: 13339}
BASE = f"https://api.github.com/repos/{ARCHIVE}/contents/archive/sqlite/matches"


def _download(year, suffix, token, limit):
    url = f"{BASE}/matches-{year}.{suffix}"
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github.raw+json"}
    with requests.get(url, params={"ref": REF}, headers=headers, allow_redirects=False,
                      stream=True, timeout=(4, 12)) as response:
        if response.status_code != 200:
            raise ValueError(f"archive response HTTP {response.status_code}")
        data = bytearray()
        for chunk in response.iter_content(65536):
            data.extend(chunk)
            if len(data) > limit:
                raise ValueError("archive response exceeds size budget")
        return bytes(data)


def read_package(year, path, manifest):
    count = EXPECTED[year]
    if (manifest.get("verified") is not True or manifest.get("year") != year
            or manifest.get("source_table") != "public.netrattler_match_history"
            or manifest.get("source_counts") != {"V2": count}
            or manifest.get("canonical_rows") != count):
        raise ValueError("archive manifest does not describe the expected V2 package")
    if hashlib.sha256(path.read_bytes()).hexdigest() != manifest.get("sqlite_sha256"):
        raise ValueError("archive digest mismatch")
    out = []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise ValueError("SQLite integrity check failed")
        for stamp, home, away, hs, aws in db.execute(
            "SELECT match_date,home_team,away_team,ft_home,ft_away FROM matches"
        ):
            if (date.fromisoformat(stamp).year != year or not home or not away
                    or any(type(x) is not int or not 0 <= x <= 50 for x in (hs, aws))):
                raise ValueError("invalid archive match row")
            out.append(dict(match_date=stamp, home_team=home, away_team=away,
                            home_score=hs, away_score=aws))
    if len(out) != count:
        raise ValueError("archive row count mismatch")
    return out


def load_private_match_history(log=print):
    token = os.environ.get("NETRATTLER_PRIVATE_ARCHIVE_READ_TOKEN", "").strip()
    if not token:
        return []
    try:
        with TemporaryDirectory(prefix="netrattler-private-history-") as tmp:
            def load(year):
                manifest = json.loads(_download(year, "manifest.json", token, 24000))
                p = Path(tmp) / f"{year}.sqlite"
                p.write_bytes(_download(year, "sqlite", token, 4_000_000))
                return read_package(year, p, manifest)
            with ThreadPoolExecutor(max_workers=4) as workers:
                rows = [row for package in workers.map(load, EXPECTED) for row in package]
        log(f"Private card history ready: {len(rows)} verified old fixtures")
        return rows
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, requests.RequestException) as exc:
        log(f"Private card history not ready; retain existing fallbacks ({type(exc).__name__})")
        return []
