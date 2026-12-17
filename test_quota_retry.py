import requests
import netrattler_quota_retry as q


def test_retries_402_on_rest_then_ok(monkeypatch):
    seq = [402, 402, 200]
    calls = []

    def fake_send(self, request, **kw):
        r = requests.Response()
        r.status_code = seq[len(calls)]
        calls.append(1)
        return r

    monkeypatch.setattr(requests.sessions.Session, "send", fake_send)
    monkeypatch.setattr(q.time, "sleep", lambda s: None)
    monkeypatch.setattr(q, "_INSTALLED", False)
    assert q.install()
    r = requests.Session().send(requests.Request("GET", "https://x.supabase.co/rest/v1/tips").prepare())
    assert r.status_code == 200 and len(calls) == 3


def test_no_retry_other_urls_and_gives_up(monkeypatch):
    calls = []

    def fake_send(self, request, **kw):
        r = requests.Response()
        r.status_code = 402
        calls.append(1)
        return r

    monkeypatch.setattr(requests.sessions.Session, "send", fake_send)
    monkeypatch.setattr(q.time, "sleep", lambda s: None)
    monkeypatch.setattr(q, "_INSTALLED", False)
    q.install()
    s = requests.Session()
    assert s.send(requests.Request("GET", "https://other.example/api").prepare()).status_code == 402
    assert len(calls) == 1
    calls.clear()
    assert s.send(requests.Request("GET", "https://x.supabase.co/rest/v1/tips").prepare()).status_code == 402
    assert len(calls) == 4


def test_circuit_breaker_stops_backoff(monkeypatch):
    calls = []

    def fake_send(self, request, **kw):
        r = requests.Response()
        r.status_code = 402
        calls.append(1)
        return r

    monkeypatch.setattr(requests.sessions.Session, "send", fake_send)
    monkeypatch.setattr(q.time, "sleep", lambda s: None)
    monkeypatch.setattr(q, "_INSTALLED", False)
    monkeypatch.setattr(q, "_FAILED_ROUNDS", 0)
    q.install()
    s = requests.Session()
    req = lambda: requests.Request("GET", "https://x.supabase.co/rest/v1/tips").prepare()
    s.send(req()); s.send(req())
    calls.clear()
    assert s.send(req()).status_code == 402
    assert len(calls) == 1


def _run(monkeypatch, method, url, headers=None, fail=1):
    calls = []

    def fake_send(self, request, **kw):
        calls.append(1)
        if len(calls) <= fail:
            raise requests.exceptions.ReadTimeout("slow")
        r = requests.Response()
        r.status_code = 200
        return r

    monkeypatch.setattr(requests.sessions.Session, "send", fake_send)
    monkeypatch.setattr(q.time, "sleep", lambda s: None)
    monkeypatch.setattr(q, "_INSTALLED", False)
    q.install()
    req = requests.Request(method, url, headers=headers or {}).prepare()
    try:
        return requests.Session().send(req).status_code, len(calls)
    except requests.exceptions.ReadTimeout:
        return "timeout", len(calls)


def test_read_timeout_retried_for_reads_and_upserts_only(monkeypatch):
    base = "https://x.supabase.co/rest/v1/"
    assert _run(monkeypatch, "GET", base + "tips") == (200, 2)
    assert _run(monkeypatch, "POST", base + "rpc/db_size_mb") == (200, 2)
    assert _run(monkeypatch, "POST", base + "t?on_conflict=a", {"Prefer": "resolution=merge-duplicates"}) == (200, 2)
    assert _run(monkeypatch, "POST", base + "netrattler_card_diag") == ("timeout", 1)
    assert _run(monkeypatch, "PATCH", base + "tips?id=eq.1") == ("timeout", 1)
    assert _run(monkeypatch, "GET", base + "tips", fail=9) == ("timeout", 3)
