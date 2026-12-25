"""Zentraler Retry fuer Supabase-Quota-Drosselung (HTTP 402) auf /rest/v1/.

402 bedeutet: Anfrage wurde abgelehnt, nichts wurde geschrieben -> Wiederholung ist auch
bei POST/PATCH/DELETE sicher. Kein Umgehen einer Paywall: es wird nur mit Backoff erneut
versucht; bleibt es bei 402, wird die Antwort unveraendert zurueckgegeben.
Ausserdem: Lese-Timeout/Verbindungsabbruch und 5xx werden bei GET/HEAD, der reinen
Lese-RPC db_size_mb und Upserts (POST mit on_conflict) zweimal wiederholt. Andere
Schreibzugriffe nie (koennten doppelt schreiben).

Abschaltbar mit NETRATTLER_QUOTA_RETRY=0.
"""
import os
import time
from contextlib import contextmanager
from contextvars import ContextVar

# Scoped opt-out for exact NULL-only repairs; default behavior unchanged.
_NO_RETRIES = ContextVar("netrattler_no_retries", default=False)


@contextmanager
def without_retries():
    token = _NO_RETRIES.set(True)
    try:
        yield
    finally:
        _NO_RETRIES.reset(token)


_INSTALLED = False
RETRY_STATUS = (402,)
_FAILED_ROUNDS = 0
MAX_FAILED_ROUNDS = 2  # Circuit-Breaker: danach kein Backoff mehr in diesem Prozess (sonst Hard-Watchdog-Timeout)
TRANSIENT_STATUS = (500, 502, 503, 504, 520, 522, 524)
TRANSIENT_DELAYS = (5, 20)


def _repeatable(request) -> bool:
    method = str(getattr(request, "method", "") or "").upper()
    url = str(getattr(request, "url", "") or "")
    if "/rest/v1/" not in url:
        return False
    if method in ("GET", "HEAD"):
        return True
    if method != "POST":
        return False
    if url.split("?")[0].endswith("/rpc/db_size_mb"):
        return True
    headers = getattr(request, "headers", None) or {}
    prefer = str(headers.get("Prefer") or "")
    return "on_conflict=" in url and "resolution=" in prefer


def _delays():
    try:
        n = int(os.getenv("NETRATTLER_QUOTA_RETRIES", "3"))
    except ValueError:
        n = 3
    return [3 * (i + 1) for i in range(max(0, min(n, 5)))]


def install() -> bool:
    global _INSTALLED
    if _INSTALLED or os.getenv("NETRATTLER_QUOTA_RETRY", "1") == "0":
        return False
    import requests

    orig = requests.sessions.Session.send

    def transient(self, request, **kwargs):
        if not _repeatable(request):
            return orig(self, request, **kwargs)
        for d in TRANSIENT_DELAYS:
            try:
                resp = orig(self, request, **kwargs)
                if resp.status_code not in TRANSIENT_STATUS:
                    return resp
            except (requests.exceptions.ReadTimeout, requests.exceptions.ConnectionError):
                pass
            time.sleep(d)
        return orig(self, request, **kwargs)

    def send(self, request, **kwargs):
        if _NO_RETRIES.get():
            return orig(self, request, **kwargs)
        resp = transient(self, request, **kwargs)
        url = str(getattr(request, "url", "") or "")
        global _FAILED_ROUNDS
        if (resp.status_code in RETRY_STATUS and "/rest/v1/" in url
                and _FAILED_ROUNDS < MAX_FAILED_ROUNDS):
            for d in _delays():
                time.sleep(d)
                resp = orig(self, request, **kwargs)
                if resp.status_code not in RETRY_STATUS:
                    _FAILED_ROUNDS = 0
                    break
            else:
                _FAILED_ROUNDS += 1
        return resp

    requests.sessions.Session.send = send
    _INSTALLED = True
    return True
