"""Zentraler Retry fuer Supabase-Quota-Drosselung (HTTP 402) auf /rest/v1/.

402 bedeutet: Anfrage wurde abgelehnt, nichts wurde geschrieben -> Wiederholung ist auch
bei POST/PATCH/DELETE sicher. Kein Umgehen einer Paywall: es wird nur mit Backoff erneut
versucht; bleibt es bei 402, wird die Antwort unveraendert zurueckgegeben.
Abschaltbar mit NETRATTLER_QUOTA_RETRY=0.
"""
import os
import time

_INSTALLED = False
RETRY_STATUS = (402,)
_FAILED_ROUNDS = 0
MAX_FAILED_ROUNDS = 2  # Circuit-Breaker: danach kein Backoff mehr in diesem Prozess (sonst Hard-Watchdog-Timeout)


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

    def send(self, request, **kwargs):
        resp = orig(self, request, **kwargs)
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
