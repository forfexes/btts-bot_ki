#!/usr/bin/env python3
"""Post-run monitor: check actual GitHub conclusion, notify Telegram on failure.

Uses only GitHub's built-in workflow_run event and standard library.
Never executes downloaded artifacts or untrusted workflow code.
"""
import json
import os
import sys
import urllib.error
import urllib.request
import re
import urllib.parse


def coverage_warnings(log_text):
    """Distinguish missing builder candidates from legitimate deduplication.

    Green runs with N generated builders and N previously delivered builder IDs
    should not raise a false zero-builder alarm. Partial sends still warn.
    """
    issues = []
    generated = [int(n) for n in re.findall(r'MASTER BUILDER[^\n]*generated=(\d+)', log_text)]
    count_generated = max(generated, default=0)
    duplicate_ids = set(re.findall(
        r'MASTER BUILDER duplicate skipped: ([a-zA-Z0-9_-]+)', log_text
    ))
    # Per-match limit: every generated builder hit the daily "Spiel-Limit" because
    # earlier runs already delivered builders for those matches -> legitimate cap,
    # not a missing delivery.
    limit_hits = len(re.findall(r'MASTER BUILDER Spiel-Limit erreicht', log_text))
    limit_exhausted = count_generated > 0 and limit_hits >= count_generated
    # Mixed case: every generated builder was either a duplicate of an earlier delivery or hit
    # the per-match limit -> nothing new may be sent, which is legitimate.
    # Builders deliberately withheld by the real-odds quality gate (no verified combo quote, no text
    # fallback) are a data gap as well, not a delivery failure.
    quality_stops = len(re.findall(r'Builder-Karte Qualit[a\u00e4]tsstopp: ', log_text))
    send_failed = len(re.findall(r'MASTER BUILDER send failed/no message_id', log_text))
    # Builders held back by the fail-closed visual gate (unverified photo/crest/kickoff) are
    # intentional withholds, not delivery failures.
    deferred = len(re.findall(r'BUILDER_CARD_DEFERRED: ', log_text))
    gated_failures = send_failed if (send_failed and quality_stops + deferred >= send_failed) else 0
    mixed_exhausted = count_generated > 0 and (limit_hits + len(duplicate_ids) + gated_failures) >= count_generated
    all_already_delivered = (count_generated > 0 and len(duplicate_ids) >= count_generated) or limit_exhausted or mixed_exhausted
    # Model builders are an explicitly supported style in the same group.
    # Count only deliveries with a confirmed Telegram receipt, never attempts.
    model_delivered = any(int(n) > 0 for n in re.findall(
        r'Modell-Builder: (\d+) gesendet und mit Telegram-Receipt bestaetigt', log_text
    ))

    # Pool fully rejected by the real-odds/validation gates (e.g. only unmodelled
    # or quote-less legs available) is a data gap, not a delivery failure.
    # Also covers the case where the gates leave a single leg (no same-match
    # pair possible), so nothing can be combined: normalized=1 ... generated=0.
    pool_gated = ('MASTER BUILDER reject diagnostics' in log_text
                  and (re.search(r'MASTER BUILDER normalized=0\b', log_text) is not None
                       or re.search(r'MASTER BUILDER normalized=1\b[^\n]*same-match.2=0[^\n]*generated=0\b',
                                    log_text) is not None))
    # Weniger als zwei Beine bestehen die Karten-Pruefung (z.B. ohne Anbieter-Quittung)
    # und nichts wurde erzeugt: Datenluecke, kein Zustellfehler. Nur der letzte Engine-Lauf zaehlt.
    card_gate = re.findall(r'MASTER BUILDER card-gate passed=(\d+)', log_text)
    if card_gate and int(card_gate[-1]) < 2 and generated and count_generated == 0:
        pool_gated = True

    for line in log_text.splitlines():
        if 'Coverage:' in line and 'no_candidates' in line:
            missing = re.findall(r'([a-z0-9_]+)=no_candidates', line)
            if all_already_delivered or model_delivered or pool_gated:
                missing = [item for item in missing if item != 'builder']
            if missing:
                issues.append('No candidates: ' + ', '.join(missing))
        if 'Builder Engine: 0 Builder' in line and not all_already_delivered and not model_delivered and not pool_gated:
            issues.append('Builder Engine sent zero builders')
    if issues and re.search(r'API-Football[^\n]*account is suspended', log_text, re.I):
        issues.append('Ursache: API-Football-Konto gesperrt (Provider-Dashboard pruefen)')
    return list(dict.fromkeys(issues))


class LogRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Signed log downloads must not receive the GitHub API bearer token."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected and urllib.parse.urlsplit(req.full_url).netloc != urllib.parse.urlsplit(newurl).netloc:
            redirected.remove_header('Authorization')
        return redirected


def production_jobs_for_coverage(jobs):
    """Inspect only the Telegram production job, never the offline preflight.

    GitHub's /logs endpoint returns 404 for a skipped job. A run can be green
    because its standalone QA succeeded while production was intentionally
    withheld by the owner's original-art approval gate.
    """
    if not jobs or len(jobs) > 10:
        raise ValueError('Incomplete job state for production coverage')
    production = [job for job in jobs
                  if str(job.get('name') or '').strip() == 'run-bot']
    if len(production) != 1:
        raise ValueError('Production run-bot job not uniquely identified')
    job = production[0]
    if job.get('conclusion') == 'skipped':
        return []
    if job.get('status') == 'completed' and job.get('conclusion') == 'success':
        return [job]
    raise ValueError('Production run-bot has no successful finished delivery')


def fetch_job_logs(run):
    token = os.getenv('GITHUB_TOKEN') or ''
    repo = os.getenv('GITHUB_REPOSITORY') or ''
    run_id = run.get('id')
    if not (token and repo and run_id):
        raise ValueError('GitHub log configuration missing')
    headers = {'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.github+json'}
    url = f'https://api.github.com/repos/{repo}/actions/runs/{int(run_id)}/jobs?per_page=30'
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=20) as response:
        jobs = json.load(response).get('jobs', [])
    production = production_jobs_for_coverage(jobs)
    if not production:
        return ''  # QA-only success; NOT a telegram-publishing run.
    chunks = []
    opener = urllib.request.build_opener(LogRedirectHandler())
    for job in production:
        jid = int(job['id'])
        url = f'https://api.github.com/repos/{repo}/actions/jobs/{jid}/logs'
        with opener.open(urllib.request.Request(url, headers=headers), timeout=30) as response:
            chunk = response.read(4000001)
            if len(chunk) > 4000000:
                raise ValueError('Job log exceeds inspection limit')
            chunks.append(chunk.decode('utf-8', 'replace'))
    logs = '\n'.join(chunks)
    if not logs.strip():
        raise ValueError('Empty job logs')
    return logs


def never_started(run):
    """True if a cancelled run had no job at all: a newer run replaced it in the concurrency queue."""
    token = os.getenv('GITHUB_TOKEN') or ''
    repo = os.getenv('GITHUB_REPOSITORY') or ''
    if not (token and repo and run.get('id')):
        return False
    url = f"https://api.github.com/repos/{repo}/actions/runs/{int(run['id'])}/jobs?per_page=1"
    request = urllib.request.Request(url, headers={'Authorization': 'Bearer ' + token,
                                                   'Accept': 'application/vnd.github+json'})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.load(response).get('total_count') == 0
    except (urllib.error.URLError, ValueError, TimeoutError):
        return False  # unknown state still warns


def evaluate(run):
    name = run.get("name") or "unknown"
    status = run.get("status")
    conclusion = run.get("conclusion")
    url = run.get("html_url") or ""
    if status != "completed":
        return False, f"NETRATTLER | Run noch nicht abgeschlossen: {name}"
    if conclusion == "success":
        return True, f"NETRATTLER | OK: {name}\n{url}"
    if conclusion == "cancelled" and run.get("event") == "push":
        # A newer push replaces this verification run via Actions concurrency.
        # Cancellation is still visible in Actions, but not a production failure.
        return True, f"NETRATTLER | PUSH-TEST ABGEBROCHEN: {name}\n{url}"
    if conclusion == "skipped":
        # Job-level `if:` gate (e.g. deliberate Telegram pause during original-card QA):
        # nothing ran, nothing failed.
        return True, f"NETRATTLER | UEBERSPRUNGEN (Pause/Gate): {name}\n{url}"
    return False, f"NETRATTLER | RUN-FEHLER: {name}\nStatus: {conclusion or 'unknown'}\n{url}"


def notify(message):
    # Run status is visible in Actions only; no Telegram run alerts (user request).
    if os.getenv("NETRATTLER_RUN_ALERTS", "0") != "1":
        print(message, flush=True)
        return
    token = os.getenv("TELEGRAM_TOKEN") or ""
    chat = os.getenv("TELEGRAM_GROUP_ALERTS") or os.getenv("TELEGRAM_GROUP_STATS") or os.getenv("TELEGRAM_CHAT_ID") or ""
    if not token or not chat:
        print("Telegram not configured; status visible in Actions", flush=True)
        return
    payload = json.dumps({"chat_id": chat, "text": message[:3900]}).encode()
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=payload, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            if response.status != 200:
                print(f"Telegram HTTP {response.status}", flush=True)
    except (urllib.error.URLError, TimeoutError) as exc:
        print(f"Telegram notification failed: {type(exc).__name__}", flush=True)


def main():
    path = os.getenv("GITHUB_EVENT_PATH")
    if not path:
        raise SystemExit("GITHUB_EVENT_PATH missing")
    with open(path, encoding="utf-8") as handle:
        event = json.load(handle)
    run = event.get("workflow_run") or {}
    ok, message = evaluate(run)
    if not ok and run.get('conclusion') == 'cancelled' and never_started(run):
        ok = True
        message = ('NETRATTLER | IN DER WARTESCHLANGE ERSETZT (kein Job gestartet): '
                   + str(run.get('name') or 'unknown') + '\n' + str(run.get('html_url') or ''))
    if ok and run.get('conclusion') == 'success' and run.get('name') == 'NETRATTLER AI Tipp Bot':
        try:
            production_logs = fetch_job_logs(run)
            if not production_logs:
                # The master-image approval gate intentionally skipped
                # production. Do not falsely alarm or label the run as sent.
                message = ('NETRATTLER | OFFLINE-QA OK; TELEGRAM NICHT AUSGEFUEHRT\n'
                           + (run.get('html_url') or ''))
            else:
                warnings = coverage_warnings(production_logs)
                if warnings:
                    ok = False
                    message = ('NETRATTLER | TIP COVERAGE WARNING\n'
                               + '\n'.join(warnings) + '\n'
                               + (run.get('html_url') or ''))
        except (urllib.error.URLError, ValueError, KeyError, TimeoutError) as exc:
            ok = False
            message = 'NETRATTLER | Coverage log inspection unavailable: ' + type(exc).__name__
            print(message, flush=True)
    # Print once; Telegram only on failure (no duplicate sends/prints).
    if not ok:
        notify(message)
    else:
        print(message, flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
