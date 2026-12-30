"""Offline exact writer diagnostics and native-only recovery audit tests."""
import datetime as dt
import copy
import io
from itertools import permutations
from contextlib import redirect_stdout
import json
import os
from unittest.mock import patch
from netrattler_game_log_sync import build_canonical, _build_canonical_with_optional_audit
import netrattler_native_recovery_audit as a

D=dt.date(2026,12,30)
def row(src,pid,fid,day,**kw):
    r={"source":src,"player_id":pid,"match_id": ("apif:" if src=="apif" else "espn-")+str(fid),
       "player_name":"Example Player","team":"Home","opponent":"Away","league":"Same League","is_home":True,
       "match_date":day.isoformat(),"minutes":90,"shots":0,"shots_on":0,"goals":0}
    r.update(kw)
    return r


def _case():
    raw=[]
    for i in range(15):
        day=D-dt.timedelta(days=i+1)
        raw.extend([row("apif",101,1000+i,day),row("espn",987,5000+i,day)])
    keys=[("example player",(D-dt.timedelta(days=i+1)).isoformat()+":example player") for i in range(5)]
    return raw,keys


def _observed(raw):
    default,observed=io.StringIO(),io.StringIO()
    with redirect_stdout(default):
        baseline=build_canonical(copy.deepcopy(raw))
    diagnostics={}
    with redirect_stdout(observed):
        candidate=build_canonical(copy.deepcopy(raw),diagnostics=diagnostics)
    assert baseline==candidate and default.getvalue()==observed.getvalue()
    return diagnostics["quarantined_key_reasons"],candidate,observed.getvalue()


def test_exact_quarantine_and_native_separation():
    raw,keys=_case()
    reasons,kept,log=_observed(raw)
    assert not kept and len(reasons)==15 and set(reasons.values())=={"cross_provider_unbound"}
    assert "cross_provider_unbound=15" in log
    base=a.audit(raw,keys,as_of=D,complete_snapshot=True,canonical_inventory_complete=True)
    assert base["withheld_cross_provider_keys"]==15 and base["cross_provider_existing"]==5 and base["cross_provider_missing"]==10
    assert base["withheld_by_first_observed_writer_reason"]=={"cross_provider_unbound":{"total":15,"existing":5,"missing":10}}
    assert base["current_writer_accepted_keys"]==0
    unknown=a.audit(raw,keys,as_of=D,complete_snapshot=True)
    assert unknown["canonical_presence_verified"] is False and unknown["cross_provider_missing"] is None
    assert unknown["withheld_by_first_observed_writer_reason"]=={"cross_provider_unbound":{"total":15,"existing":None,"missing":None}}
    observed=a.audit_observed(raw,kept,{"quarantined_key_reasons":reasons},as_of=D,complete_snapshot=True)
    assert observed==unknown
    partial=a.audit_observed(raw,kept,{"quarantined_key_reasons":reasons},as_of=D,run_local_observation=True)
    assert partial["raw_snapshot_complete"] is False and partial["cross_provider_missing"] is None
    assert partial["withheld_cross_provider_keys"]==15
    assert all(partial["native_only"]["by_source"][p]["native_observed_L15_cohorts"] is None for p in ("apif","espn"))
    assert all(base["native_only"]["by_source"][p]["native_observed_L15_cohorts"]==1 for p in ("apif","espn"))
    assert all(base["native_only"]["by_source"][p]["latest15_measured_shots"]==1 for p in ("apif","espn"))
    assert "Example Player" not in json.dumps(base) and "apif:1000" not in json.dumps(base)
    assert a.audit(raw+[row("espn",987,8000,D)],keys,as_of=D,complete_snapshot=True)["target_day_or_future_rows_excluded"]==1
    solo=raw[::2]
    y=a.audit(solo,keys,as_of=D,complete_snapshot=True,canonical_inventory_complete=True)
    assert y["accepted_missing"]==10 and y["accepted_existing"]==5
    x=[raw[0],dict(raw[0],player_id=9099)]
    reasons,_,log=_observed(x)
    assert set(reasons.values())=={"native_player_conflict"} and "native_player_conflict=1" in log
    x=[raw[0],dict(raw[0],shots=1)]
    reasons,_,log=_observed(x)
    assert set(reasons.values())=={"native_measurement_conflict"} and "native_measurement_conflict=1" in log
    r=row("espn",987,5000,D-dt.timedelta(days=1))
    f=row(None,42,1,D-dt.timedelta(days=1),match_id="26-27-prem-home-vs-away",player_name="E Player")
    y=a.audit([r,f],[],as_of=D,complete_snapshot=True)
    assert y["projected_keys"]==1 and y["current_writer_accepted_keys"]==1 and y["withheld_keys"]==0


def test_strict_native_inputs():
    raw,keys=_case()
    x=a.audit(raw+[copy.deepcopy(raw[0])],keys,as_of=D,complete_snapshot=True)
    assert x["native_only"]["by_source"]["apif"]["unique_observed_games"]==15
    assert x["native_only"]["by_source"]["apif"]["identical_duplicate_rows_discarded"]==1
    for bad in [dict(raw[0],shots=1),dict(raw[0],match_id="apif:9999"),dict(raw[0],minutes=0,match_id="apif:9999"),
                dict(raw[0],match_id="invalid"),dict(raw[0],match_id="apif:１２３")]:
        x=a.audit(raw+[bad],keys,as_of=D,complete_snapshot=True)
        assert x["native_only"]["by_source"]["apif"].get("native_observed_L15_cohorts",0)==0
    for changed in [{"shots":None},{"shots":False},{"shots":0,"shots_on":1},{"minutes":True},{"player_id":"１２３"}]:
        x=copy.deepcopy(raw);x[0].update(changed);x.append(row("apif",101,9000,D-dt.timedelta(days=16)))
        y=a.audit(x,keys,as_of=D,complete_snapshot=True)["native_only"]["by_source"]["apif"]
        if "player_id" in changed:
            assert a.audit(x,keys,as_of=D,complete_snapshot=True)["native_only"]["unknown_native_identity_rows"]==1
            assert y.get("native_observed_L15_cohorts",0)==0
        else:
            assert y.get("latest15_measured_shots",0)==0
    x=raw+[dict(raw[0],player_id=8888,player_name="Other Player",team="Other Team")]
    y=a.audit(x,keys,as_of=D,complete_snapshot=True)["native_only"]["by_source"]["apif"]
    assert y["conflicted_or_incomplete_native_fixtures"]==1
    assert y.get("native_observed_L15_cohorts",0)==0
    for inp in [lambda:a.audit(raw,keys,as_of=D),
                lambda:a.audit(raw,keys+keys,as_of=D,complete_snapshot=True,canonical_inventory_complete=True),
                lambda:a.audit(raw+[dict(raw[0],match_date="２０２６-12-29")],keys,as_of=D,complete_snapshot=True)]:
        try:inp()
        except ValueError:pass
        else:raise AssertionError("invalid snapshot accepted")


def test_optional_runtime_observation():
    raw,_=_case()
    with patch.dict(os.environ,{"GAME_LOG_NATIVE_AUDIT":"0"}),patch.object(a,"audit_observed",side_effect=AssertionError("default must not audit")) as obs:
        with redirect_stdout(io.StringIO()):
            assert _build_canonical_with_optional_audit(raw)==build_canonical(raw)
        obs.assert_not_called()
    with patch.dict(os.environ,{"GAME_LOG_NATIVE_AUDIT":"1"}):
        log=io.StringIO()
        with redirect_stdout(log):
            out=_build_canonical_with_optional_audit(raw)
        assert out==[]
        payload=next(line.split(": ",1)[1] for line in log.getvalue().splitlines() if line.startswith("NATIVE_RECOVERY_AUDIT: "))
        report=json.loads(payload)
        assert report["raw_snapshot_complete"] is False
        assert report["canonical_presence_verified"] is False
        assert report["withheld_cross_provider_keys"]==15
        assert report["cross_provider_missing"] is None
        assert all(report["native_only"]["by_source"][p]["native_observed_L15_cohorts"] is None for p in ("apif","espn"))
        assert "Example Player" not in payload and "apif:1000" not in payload
        with patch.object(a,"audit_observed",side_effect=RuntimeError("synthetic failure")):
            log=io.StringIO()
            with redirect_stdout(log):
                assert _build_canonical_with_optional_audit(raw)==[]
            assert "writer unchanged" in log.getvalue()


def test_first_observed_reason_order_and_day_collision():
    d=D-dt.timedelta(days=1)
    raw=[row("apif",42,123,d),row("apif",43,123,d),row("apif",42,456,d)]
    first=set()
    for order in permutations(raw):
        snap=copy.deepcopy(list(order)); before=copy.deepcopy(snap)
        reasons,kept,_=_observed(snap)
        assert snap==before and not kept and len(reasons)==1
        first.update(reasons.values())
        out=a.audit(snap,as_of=D,complete_snapshot=True)
        assert out["withheld_keys"]==1
        apif=out["native_only"]["by_source"]["apif"]
        assert apif["observed_distinct_native_fixtures"]==2
        assert apif["observed_distinct_native_players"]==2
        assert apif["observed_native_player_day_collisions"]==1
    assert first=={"native_fixture_conflict","native_player_conflict"}


if __name__=="__main__":
    test_exact_quarantine_and_native_separation()
    test_strict_native_inputs()
    test_optional_runtime_observation()
    test_first_observed_reason_order_and_day_collision()
    print("PASS exact writer reasons, unchanged default output/logs, native-only validity and aggregate recovery audit")
