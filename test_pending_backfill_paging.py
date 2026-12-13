"""PostgREST caps a response at 1000 rows: the backfill must page through all pending tips."""
import netrattler_pending_result_backfill as m


class _Resp:
    def __init__(self, data):
        self.data = data

    def json(self):
        return self.data


def test_pending_tips_reads_every_page(monkeypatch):
    rows = {"tips": [{"tip_id": f"t{i:05d}"} for i in range(2350)],
            "netrattler_builder_picks": [{"tip_id": "b1"}]}

    def fake(url, params, tries=3):
        assert params["order"] == "tip_id.asc"
        table = rows[url.rsplit("/", 1)[-1]]
        start = int(params["offset"])
        return _Resp(table[start:start + min(int(params["limit"]), 1000)])

    monkeypatch.setattr(m, "_get_retry", fake)
    got = m.pending_tips(120, 30)
    assert len(got) == 2351 and len({r["tip_id"] for r in got}) == 2351
