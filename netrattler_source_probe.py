#!/usr/bin/env python3
"""Source-response health diagnostics only: no imported or measured rows claimed."""
import csv
import io
import json
import os
from pathlib import Path
import sys
import time
import requests
from datetime import date

U = (os.getenv("SUPABASE_URL") or "").rstrip("/")
K = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY") or ""
H = {"apikey": K, "Authorization": f"Bearer {K}", "Content-Type": "application/json"}
D = date.today().isoformat()
out = {"probe": "source_audit", "day": D, "sources": {}}


def first(name):
    return next((k.strip() for k in (os.getenv(name) or "").replace("\n", ",").split(",") if k.strip()), "")


def verdict(status, *, code=None, schema=None, rows=None):
    """OK specifically means a nonempty structurally checked response, not an import."""
    ok = status == "schema_valid_nonempty"
    metadata = {"status": status, "http_status": code, "http_ok": code == 200,
                "schema_valid": schema, "observed_response_rows": rows,
                "evidence_scope": "response_schema_probe" if schema is not None else "transport_probe",
                "imported_rows_verified": False, "measured_rows_verified": False}
    detail = f"status={status} http={code if code is not None else 'unobserved'}"
    if rows is not None:
        detail += f" response_rows={rows}"
    return ok, detail, metadata


def probe(name, fn):
    t = time.time()
    try:
        ok, detail, metadata = fn()
    except Exception:
        ok, detail, metadata = verdict("transport_failed")
    out["sources"][name] = {"ok": ok, "detail": detail, "s": round(time.time()-t, 1), **metadata}


def g(url, **kwargs):
    return requests.get(url, timeout=15, **kwargs)


def error_body(payload):
    if not isinstance(payload, dict):
        return False
    for key in ("error", "errors", "error_message", "errorMessage"):
        if payload.get(key) not in (None, False, 0, "", [], {}):
            return True
    if "success" in payload and payload["success"] not in (True, 1, "1"):
        return True
    status = str(payload.get("status", "")).strip().lower()
    if status in {"error", "failed", "failure", "unauthorized", "forbidden", "rate_limited"}:
        return True
    if status.isdigit() and int(status) >= 400:
        return True
    message = str(payload.get("message", "")).lower()
    return any(term in message for term in ("quota exceeded", "rate limit", "unauthorized", "forbidden", "invalid api key"))


def identity(value):
    return (type(value) is int and value > 0) or (isinstance(value, str) and value.isascii() and value.isdecimal() and int(value) > 0)


def json_probe(response, key=None, row_id=None, id_valid=identity):
    code = response.status_code
    if code != 200:
        return verdict("http_not_ok", code=code)
    try:
        payload = response.json()
    except ValueError:
        return verdict("invalid_json", code=code, schema=False)
    if error_body(payload):
        return verdict("upstream_error", code=code, schema=False)
    if row_id is None:
        # a transport-only response has no verified schema in this probe
        return verdict("schema_unverified", code=code)
    rows = payload.get(key) if key is not None and isinstance(payload, dict) else payload if key is None else None
    if not isinstance(rows, list):
        return verdict("invalid_schema", code=code, schema=False)
    if not rows:
        return verdict("schema_valid_empty", code=code, schema=True, rows=0)
    try:
        valid = all(isinstance(row, dict) and not error_body(row) and id_valid(row_id(row)) for row in rows)
    except (AttributeError, KeyError, TypeError, ValueError):
        valid = False
    if not valid:
        return verdict("invalid_rows", code=code, schema=False)
    return verdict("schema_valid_nonempty", code=code, schema=True, rows=len(rows))


def keyed(name, call):
    key = first(name)
    if not key:
        return verdict("not_configured")
    return call(key)


def apif():
    return keyed("API_FOOTBALL_KEYS", lambda key: json_probe(
        g("https://v3.football.api-sports.io/fixtures", headers={"x-apisports-key": key}, params={"date": D}),
        "response", lambda row: row.get("fixture", {}).get("id")))


def fd():
    return keyed("FOOTBALL_DATA_API_KEYS", lambda key: json_probe(
        g("https://api.football-data.org/v4/matches", headers={"X-Auth-Token": key}), "matches", lambda row: row.get("id")))


def sm():
    return keyed("SPORTMONKS_API_KEY", lambda key: json_probe(
        g(f"https://api.sportmonks.com/v3/football/fixtures/date/{D}", params={"api_token": key}),
        "data", lambda row: row.get("id")))


def fs():
    return keyed("FOOTYSTATS_API_KEY", lambda key: json_probe(
        g("https://api.football-data-api.com/todays-matches", params={"key": key, "date": D}),
        "data", lambda row: row.get("id")))


def allsp():
    return keyed("ALLSPORTS_API_KEY", lambda key: json_probe(
        g("https://apiv2.allsportsapi.com/football/", params={"met":"Fixtures","APIkey":key,"from":D,"to":D}),
        "result", lambda row: row.get("event_key")))


def sdb():
    return keyed("SPORTDB_API_KEY", lambda key: json_probe(
        g("https://api.sportdb.dev/v1/football/fixtures", headers={"X-API-Key":key}, params={"date":D})))


def tsa():
    return keyed("THESTATSAPI_KEY", lambda key: json_probe(
        g("https://api.thestatsapi.com/v1/matches", headers={"Authorization":"Bearer "+key}, params={"date":D,"per_page":5})))


def odds():
    return keyed("ODDS_API_KEYS", lambda key: json_probe(
        g("https://api.the-odds-api.com/v4/sports", params={"apiKey":key}), row_id=lambda row: row.get("key"), id_valid=lambda value: isinstance(value, str) and bool(value.strip())))


def pin():
    return json_probe(g("https://guest.api.arcadia.pinnacle.com/0.1/sports/29/matchups",
        headers={"X-API-Key":"CmX2KcMrXuFmNg6YFbmTxE0y9CIrOi0R"}), row_id=lambda row: row.get("id"))


def fm():
    return json_probe(g("https://www.fotmob.com/api/data/matches", params={"date":D.replace("-", "")},
                        headers={"User-Agent":"Mozilla/5.0"}), "leagues", lambda row: row.get("id"))


def m42():
    r = g("https://raw.githubusercontent.com/martj42/international_results/master/results.csv")
    if r.status_code != 200:
        return verdict("http_not_ok", code=r.status_code)
    try:
        reader = csv.DictReader(io.StringIO(r.text))
        required = {"date", "home_team", "away_team", "home_score", "away_score"}
        if not reader.fieldnames or not required.issubset(reader.fieldnames):
            return verdict("invalid_schema", code=200, schema=False)
        count = 0
        for row in reader:
            if (not row["home_team"].strip() or not row["away_team"].strip()
                    or not row["home_score"].strip().isdigit() or not row["away_score"].strip().isdigit()
                    or date.fromisoformat(row["date"]).isoformat() != row["date"]):
                return verdict("invalid_rows", code=200, schema=False)
            count += 1
    except (AttributeError, TypeError, ValueError, csv.Error):
        return verdict("invalid_schema", code=200, schema=False)
    return verdict("schema_valid_nonempty" if count else "schema_valid_empty", code=200, schema=True, rows=count)


def fpl():
    return json_probe(g("https://fantasy.premierleague.com/api/bootstrap-static/"),
                      "elements", lambda row: row.get("id"))


def forebet():
    r = g("https://www.forebet.com/en/football-predictions", headers={"User-Agent":"Mozilla/5.0"})
    return verdict("schema_unverified" if r.status_code == 200 else "http_not_ok", code=r.status_code)


def save_diagnostic():
    if not U or not K:
        return {"status": "not_configured", "acknowledged": False, "http_status": None}
    try:
        r = requests.post(f"{U}/rest/v1/netrattler_card_diag",
                          headers={**H, "Prefer": "return=minimal"}, json={"info":out}, timeout=20)
    except requests.RequestException:
        return {"status": "request_failed", "acknowledged": False, "http_status": None}
    ok = r.status_code in (200, 201, 204)
    return {"status": "acknowledged" if ok else "http_not_ok", "acknowledged": ok, "http_status": r.status_code}


def main():
    out["sources"] = {}
    for name, fn in (("api_football",apif),("football_data",fd),("sportmonks",sm),("footystats",fs),
                     ("allsports",allsp),("sportdb",sdb),("thestatsapi",tsa),("the_odds_api",odds),
                     ("pinnacle",pin),("fotmob",fm),("martj42",m42),("fpl",fpl),("forebet",forebet)):
        probe(name, fn)
    # Explicit artifact-only diagnostics (e.g. manual CI) need no DB credentials.
    # Never report a database write as acknowledged when intentionally skipped.
    artifact_only = os.getenv("NETRATTLER_SOURCE_PROBE_ARTIFACT_ONLY", "0") == "1"
    result = ({"status": "not_requested", "acknowledged": False, "http_status": None}
              if artifact_only else save_diagnostic())
    report = {**out, "diagnostic_write": result}
    print(json.dumps(report, ensure_ascii=False))
    try:
        Path("netrattler_source_probe.json").write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    except OSError:
        print("::warning::SOURCE_PROBE_ARTIFACT_WRITE_FAILED")
        return 1
    if artifact_only:
        return 0
    if not result["acknowledged"]:
        print(f"::warning::SOURCE_PROBE_DIAGNOSTIC_WRITE_FAILED {result['status']} HTTP={result['http_status']}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
