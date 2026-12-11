import hashlib
import sqlite3
from unittest.mock import Mock

import pytest

import netrattler_private_history as history


def test_verified_v2_package_only(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "EXPECTED", {2016: 1})
    p = tmp_path / "matches-2016.sqlite"
    with sqlite3.connect(p) as db:
        db.execute("create table matches(match_date,home_team,away_team,ft_home,ft_away)")
        db.execute("insert into matches values ('2016-08-07','QA Home','QA Away',1,0)")
    manifest = dict(verified=True, year=2016, source_table="public.netrattler_match_history",
                    source_counts={"V2": 1}, canonical_rows=1,
                    sqlite_sha256=hashlib.sha256(p.read_bytes()).hexdigest())
    assert history.read_package(2016, p, manifest) == [
        dict(match_date="2016-08-07", home_team="QA Home", away_team="QA Away",
             home_score=1, away_score=0)]
    with pytest.raises(ValueError, match="manifest"):
        history.read_package(2016, p, {**manifest, "source_counts": {"V3": 1}})
    with pytest.raises(ValueError, match="digest"):
        history.read_package(2016, p, {**manifest, "sqlite_sha256": "0" * 64})


def test_no_network_without_read_key(monkeypatch):
    monkeypatch.delenv("NETRATTLER_PRIVATE_ARCHIVE_READ_TOKEN", raising=False)
    request = Mock(side_effect=AssertionError("network must not be used without token"))
    monkeypatch.setattr(history.requests, "get", request)
    assert history.load_private_match_history() == []
    request.assert_not_called()


@pytest.mark.parametrize("status, chunks", [(302, []),(200, [b"too large"])])
def test_download_is_pinned_bounded_and_never_redirects(monkeypatch, status, chunks):
    response = Mock(status_code=status)
    response.iter_content.return_value = chunks
    manager = Mock()
    manager.__enter__ = Mock(return_value=response)
    manager.__exit__ = Mock(return_value=False)
    request = Mock(return_value=manager)
    monkeypatch.setattr(history.requests, "get", request)
    with pytest.raises(ValueError):
        history._download(2016, "sqlite", "test-only", limit=2)
    kwargs = request.call_args.kwargs
    assert kwargs["allow_redirects"] is False
    assert kwargs["params"] == {"ref": history.REF}
    assert request.call_args.args[0] == f"{history.BASE}/matches-2016.sqlite"
