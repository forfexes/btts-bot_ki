"""Read-only plan/audit for NETRATTLER historical synthetic-key quarantine.

No network, database, file or writer calls. Inputs must be complete reviewed
snapshots in the actual sync iteration order; output is aggregate only.
Native cohorts are independent observed histories, NOT a crosswalk or a
permission to create cards, backfill legacy keys, or pool model inputs.
"""
from collections import defaultdict, Counter
from contextlib import redirect_stdout
from datetime import date, datetime, timezone
from io import StringIO

from netrattler_game_log_sync import (
    _native_provider, _native_provider_identity, build_canonical, season_of, key_of,
)


def _day(raw):
    if type(raw) is not str:
        return None
    try:
        d=date.fromisoformat(raw)
        return d if d.isoformat()==raw else None
    except ValueError:
        return None


def _synthetic_key(row):
    key,day=row["player_key"],row["match_date"]
    return key,day+":"+key


def _measured(v):
    return type(v) in (int,float) and 0<=v<=1000 and int(v)==v


def _fixture_context(r):
    team,opp,league=(r.get(k) for k in ("team","opponent","league"))
    if not (all(type(x) is str and x.strip() and x==x.strip() for x in (team,opp,league))
            and team.casefold()!=opp.casefold() and type(r.get("is_home")) is bool):
        return None
    return (r["match_date"], league, team if r["is_home"] else opp, opp if r["is_home"] else team)


def _participation(r):
    return _measured(r.get("minutes")) and 0<r["minutes"]<=180


def _contradictory_shots(r):
    s,t=r.get("shots"),r.get("shots_on")
    return _measured(s) and _measured(t) and t>s


def _native_audit(rows, as_of, *, coverage_verified):
    by_identity=defaultdict(list)
    fixture_contexts=defaultdict(set)
    invalid_fixture_context=set()
    unknown=0
    unproven_cohorts=set()
    unproven_names=set()
    for r in rows:
        ident=_native_provider_identity(r)
        if ident is None:
            unknown+=1
            p=_native_provider(r)
            pid=str(r.get("player_id",""))
            if p is not None:
                season=season_of(r["match_date"]) if p=="fplci" else None
                if pid.isascii() and pid.isdigit() and not pid.startswith("0"):
                    unproven_cohorts.add((p,season,pid))
                # Name is used exclusively to withhold ambiguous history, never join it.
                name=key_of(r.get("player_name"))
                if name:
                    unproven_names.add((p,season,name))
                # Validate just the native fixture namespace for exclusion of
                # other records; never treat this sentinel as player evidence.
                fixture_only=_native_provider_identity({**r,"player_id":"1"})
                if fixture_only is not None:
                    invalid_fixture_context.add((p,season,fixture_only[1]))
            continue
        provider,fixture,player=ident
        # APIF/ESPN native namespace, FPLCI scoped to season.
        season=season_of(r["match_date"]) if provider=="fplci" else None
        by_identity[(provider,season,fixture,player)].append(r)
        fixture_key=(provider,season,fixture)
        context=_fixture_context(r)
        if context is None:
            invalid_fixture_context.add(fixture_key)
        else:
            fixture_contexts[fixture_key].add(context)
    # Counts reflect only provider-native identities observed in this snapshot.
    native_fixtures=defaultdict(set)
    native_players=defaultdict(set)
    native_player_days=defaultdict(set)
    for (provider,season,fixture,player),obs in by_identity.items():
        native_fixtures[provider].add((season,fixture))
        native_players[provider].add((season,player))
        for raw in obs:
            native_player_days[(provider,season,player,raw["match_date"])].add(fixture)
    cohorts=defaultdict(list)
    conflicted_cohorts=set()
    summary=defaultdict(Counter)
    for provider in native_fixtures:
        summary[provider]["observed_distinct_native_fixtures"]=len(native_fixtures[provider])
        summary[provider]["observed_distinct_native_players"]=len(native_players[provider])
        summary[provider]["observed_native_player_day_collisions"]=0
    for (provider,_,_,_), fixtures in native_player_days.items():
        if len(fixtures)>1:
            summary[provider]["observed_native_player_day_collisions"]+=1
    bad_fixtures=invalid_fixture_context | {k for k,v in fixture_contexts.items() if len(v)!=1}
    for provider,_,_ in bad_fixtures:
        summary[provider]["conflicted_or_incomplete_native_fixtures"]+=1
    for (provider,season,fixture,player),obs in by_identity.items():
        c=(provider,season,player)
        report=summary[provider]
        report["native_fixture_player_identities"]+=1
        # Duplicate identical complete snapshots may not increase sample size.
        if any(x!=obs[0] for x in obs[1:]):
            report["conflicting_native_duplicate_identities"]+=1
            conflicted_cohorts.add(c)
            continue
        if len(obs)>1:
            report["identical_duplicate_rows_discarded"]+=len(obs)-1
        r=obs[0]
        if (provider,season,fixture) in bad_fixtures or not _participation(r) or _contradictory_shots(r):
            report["unproven_context_or_participation_or_shots_conflict"]+=1
            unproven_cohorts.add(c)
            continue
        cohorts[c].append(r)
    metrics=("shots","shots_on","fouls_committed","fouls_drawn","tackles","goals","assists","yellow","red","saves")
    for (provider,season,player), games in cohorts.items():
        report=summary[provider]
        report["source_player_cohorts"]+=1
        if (provider,season,player) in conflicted_cohorts or len({r["match_date"] for r in games})!=len(games):
            report["conflicted_source_player_cohorts"]+=1
            continue
        # Unlinked providers remain separate. Day conflicts never counted.
        latest=sorted(games,key=lambda r:r["match_date"],reverse=True)
        report["unique_observed_games"]+=len(latest)
        if ((provider,season,player) in unproven_cohorts
                or any((provider,season,key_of(r.get("player_name"))) in unproven_names for r in latest)):
            report["blocked_unproven_source_player_cohorts"]+=1
            continue
        if coverage_verified and len(latest)>=15:
            report["native_observed_L15_cohorts"]+=1
            for metric in metrics:
                if all(_measured(r.get(metric)) for r in latest[:15]):
                    if metric=="shots" and any(_measured(r.get("shots_on")) and r["shots"]<r["shots_on"] for r in latest[:15]):
                        continue
                    report["latest15_measured_"+metric]+=1
    if not coverage_verified:
        for report in summary.values():
            report["native_observed_L15_cohorts"]=None
            for metric in metrics:
                report["latest15_measured_"+metric]=None
    return {"unknown_native_identity_rows":unknown,"by_source":{k:dict(v) for k,v in sorted(summary.items())}}


def _past_snapshot(raw_snapshot, as_of, complete_snapshot, *, run_local_observation=False):
    if (complete_snapshot is not True and run_local_observation is not True) or type(as_of) is not date or as_of>datetime.now(timezone.utc).date():
        raise ValueError("complete reviewed snapshot and non-future date required")
    if not isinstance(raw_snapshot,(list,tuple)):
        raise ValueError("snapshot shape")
    rows=[]
    for r in raw_snapshot:
        if not isinstance(r,dict) or _day(r.get("match_date")) is None:
            raise ValueError("snapshot row date invalid")
        if _day(r["match_date"])<as_of:
            rows.append(r)
    return rows


def _inventory(existing_canonical_keys, canonical_inventory_complete):
    # Inventory from accepted-old keys only is NOT proof of all quarantined
    # keys. Unknown stays unknown unless complete coverage is explicitly proven.
    if canonical_inventory_complete is not True:
        return None
    if existing_canonical_keys is None:
        raise ValueError("complete canonical inventory missing")
    existing=set()
    for k in existing_canonical_keys:
        if not isinstance(k,(tuple,list)) or len(k)!=2 or not all(type(v) is str and v for v in k):
            raise ValueError("canonical key shape")
        if tuple(k) in existing:
            raise ValueError("duplicate canonical key")
        existing.add(tuple(k))
    return existing


def audit_observed(raw_snapshot, accepted_rows, diagnostics, *, as_of,
                   complete_snapshot=False, existing_canonical_keys=None,
                   canonical_inventory_complete=False, run_local_observation=False):
    """Aggregate from the existing writer's already-executed pure projection.

    No recomputation of writer logic or database query. The same complete
    raw snapshot and exact local diagnostics must be supplied. Native-only
    statistics exclude the target day even if the writer processed today's rows.
    """
    past=_past_snapshot(raw_snapshot,as_of,complete_snapshot,run_local_observation=run_local_observation)
    existing=_inventory(existing_canonical_keys,canonical_inventory_complete)
    accepted={_synthetic_key(r) for r in accepted_rows}
    if len(accepted)!=len(accepted_rows):
        raise ValueError("duplicate writer keys")
    # These are the writer's *first observed* reasons after salvage and overrides,
    # not an order-independent enumeration of all underlying conflicts.
    withheld_reasons={(key,day+":"+key):reason for (key,day),reason in diagnostics["quarantined_key_reasons"].items()}
    withheld=set(withheld_reasons)
    if accepted & withheld:
        raise ValueError("writer diagnostics inconsistent")
    cross={k for k,reason in withheld_reasons.items() if reason=="cross_provider_unbound"}
    by_reason=defaultdict(Counter)
    for key,reason in withheld_reasons.items():
        by_reason[reason]["total"]+=1
        if existing is not None:
            by_reason[reason]["existing" if key in existing else "missing"]+=1
    for counts in by_reason.values():
        if existing is None:
            counts["existing"]=None
            counts["missing"]=None
        else:
            counts.setdefault("existing",0)
            counts.setdefault("missing",0)
    def present(keys):
        return len(keys&existing) if existing is not None else None
    def missing(keys):
        return len(keys-existing) if existing is not None else None
    return {
        "writer_snapshot_rows":len(raw_snapshot),"native_snapshot_rows":len(past),
        "raw_snapshot_complete":complete_snapshot is True,
        "target_day_or_future_rows_excluded":len(raw_snapshot)-len(past),
        "projected_keys":len(accepted|withheld),"current_writer_accepted_keys":len(accepted),
        "canonical_presence_verified":existing is not None,
        "accepted_existing":present(accepted),"accepted_missing":missing(accepted),
        "withheld_keys":len(withheld),"withheld_existing":present(withheld),
        "withheld_missing":missing(withheld),
        "withheld_cross_provider_keys":len(cross),"cross_provider_existing":present(cross),
        "cross_provider_missing":missing(cross),
        "withheld_by_first_observed_writer_reason":{k:dict(v) for k,v in sorted(by_reason.items())},
        "other_withheld_keys":len(withheld-cross),
        "native_observation_scope":"independent source only; no final/quote/crosswalk proof",
        "native_only":_native_audit(past,as_of,coverage_verified=complete_snapshot is True),
    }


def audit(raw_snapshot, existing_canonical_keys=None, *, as_of,
          complete_snapshot=False, canonical_inventory_complete=False):
    """Standalone offline audit: run the exact writer on pre-target-day rows."""
    rows=_past_snapshot(raw_snapshot,as_of,complete_snapshot)
    diagnostics={}
    with redirect_stdout(StringIO()):
        accepted=build_canonical(rows,diagnostics=diagnostics)
    out=audit_observed(rows,accepted,diagnostics,as_of=as_of,complete_snapshot=True,
                       existing_canonical_keys=existing_canonical_keys,
                       canonical_inventory_complete=canonical_inventory_complete)
    out["target_day_or_future_rows_excluded"]=len(raw_snapshot)-len(rows)
    return out
