import netrattler_storage_guard as g

def test_decide():
    assert g.decide(455) == "ok"  # Pro-Tarif: 455 MB sind unkritisch
    assert g.decide(530) == "warn"  # DB-Sperre greift bei 550 MiB
    assert g.decide(5500) == "trim"
    assert g.decide(7000) == "trim"


def test_trim_keep_days_tiers():
    assert g.trim_keep_days(5500) == g.TRIM_KEEP_DAYS == 2
    assert g.trim_keep_days(5600) == 1
    assert g.trim_keep_days(7000) == 1


def test_measurement_error_fails_closed(monkeypatch):
    import pytest
    from unittest.mock import Mock
    monkeypatch.setattr(g, "SB", "https://example.invalid")
    monkeypatch.setattr(g, "KEY", "fake")
    monkeypatch.setattr("time.sleep", lambda *_: None)
    post = Mock(return_value=Mock(ok=False, status_code=500))
    monkeypatch.setattr(g.requests, "post", post)
    with pytest.raises(RuntimeError, match="measurement failed"):
        g.run()
    assert post.call_count == 3


def test_missing_size_is_not_zero(monkeypatch):
    import pytest
    from unittest.mock import Mock
    monkeypatch.setattr(g, "SB", "https://example.invalid")
    monkeypatch.setattr(g, "KEY", "fake")
    r = Mock(ok=True)
    r.json.return_value = {}
    monkeypatch.setattr(g.requests, "post", lambda *a, **k: r)
    with pytest.raises(RuntimeError, match="missing mb"):
        g.run()


def test_quota_402_pauses_without_error(monkeypatch):
    from unittest.mock import Mock
    monkeypatch.setattr(g, "SB", "https://example.invalid")
    monkeypatch.setattr(g, "KEY", "fake")
    monkeypatch.setattr("time.sleep", lambda *_: None)
    for status in (402, 429):
        post = Mock(return_value=Mock(ok=False, status_code=status))
        sleep = Mock(side_effect=AssertionError("denials must not sleep or retry"))
        monkeypatch.setattr("time.sleep", sleep)
        monkeypatch.setattr(g.requests, "post", post)
        assert g.run() == {"probe": "storage_guard", "quota_paused": True, "http": status}
        assert post.call_count == 1
        sleep.assert_not_called()
