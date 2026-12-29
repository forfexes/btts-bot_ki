"""Strict player-market decoder; operator dictionary verified 2026-11-04.

Reference: https://v2l.traincdn.com/genfiles/cms/betstemplates/betsNames_full_en.js
Both group and outcome type are required. Unknown markets are never guessed.
"""
import math

# (group, outcome): (category, exact operator template, binary yes)
MARKETS = {
    (775, 1515): ('yellow_cards', '[] Will Get Yellow Card - Yes', True),
    (3201, 4365): ('yellow_cards', '[] Total Yellow Cards Over ()', False),
    (2651, 3174): ('shots', '[] Total Shots Over ()', False),
    (3539, 4937): ('shots', '[] - Total Shots Over ()', False),
    (3217, 4416): ('sot', '[] Total Shots On Target Over ()', False),
    (3085, 4197): ('fouls_won', 'Total Fouls Committed On [] Over ()', False),
    (3305, 4544): ('fouls', 'Total Fouls Committed By [] Over ()', False),
    # Added 2026-11-08 from operator dictionary names resolved via observed (G,T) pairs.
    (4734, 14733): ('saves', '[] Total Saves Over ()', False),
    (2907, 9290): ('tackles_committed', '[], Tackles Over ()', False),
    (1368, 4720): ('offsides', '[] Total Offsides Over ()', False),
}

# Known but incompatible with the ordinary single-player settlement contracts.
# Never remap these to the same player/stat/line until substitution settlement
# has separate official result proof.
SUBSTITUTION_MARKETS = {(5564, 16699), (5562, 16695), (5563, 16697), (5267, 15988)}

# Observed 22bet GetGameZip group IDs (2026-11-05), paired with the exact
# dictionary outcome types above. IdG in the dictionary is a presentation group,
# not always the LineFeed G. Do not generalize unobserved group/type pairs.
for observed, canonical in {
    (1175, 4197): (3085, 4197),
    (1236, 4365): (3201, 4365),
    (1250, 4416): (3217, 4416),
}.items():
    MARKETS[observed] = MARKETS[canonical]


def is_substitution_contract(group, event):
    """Known native substitution pair or explicit substitution text; exclude."""
    if not isinstance(group, dict) or not isinstance(event, dict):
        return True
    try:
        if (int(group.get('G')), int(event.get('T'))) in SUBSTITUTION_MARKETS:
            return True
    except (ValueError, TypeError, OverflowError):
        pass
    labels = " ".join(str(value or '') for value in (
        group.get('GS'), group.get('N'), event.get('label'),
        event.get('Name'), event.get('N'), event.get('GS')))
    return 'substitut' in labels.casefold()


def decode_player_props(parent, sub, source='1xbet'):
    """Decode only full-match, regular single-player, verified Over/Yes offers.

    The downstream pool keys on player/stat/line. Incompatible contracts
    sharing that key, or contradictory observations, must not silently merge.
    """
    if not isinstance(parent, dict) or not isinstance(sub, dict):
        return []
    if sub.get('TG') != "Players' stats" or str(sub.get('PN') or '').strip():
        return []
    teams = (parent.get('O1'), parent.get('O2'))
    if not all(teams) or (sub.get('O1'), sub.get('O2')) != teams:
        return []
    candidates, conflicts = {}, set()
    for group in sub.get('GE') or []:
        if not isinstance(group, dict):
            continue
        for row in group.get('E') or []:
            for event in row if isinstance(row, list) else [row]:
                if is_substitution_contract(group, event):
                    continue
                try:
                    key = (int(group.get('G')), int(event.get('T')))
                    if key in SUBSTITUTION_MARKETS:
                        continue
                    spec = MARKETS.get(key)
                    if not spec or (event.get('G') is not None and int(event['G']) != key[0]):
                        continue
                    category, label, binary = spec
                    pl = event.get('PL') or {}
                    if not isinstance(pl, dict):
                        continue
                    player, side = str(pl.get('N') or '').strip(), int(pl.get('T', 0))
                    if isinstance(event.get('C'), bool):
                        continue
                    odds = float(event.get('C', 0))
                    raw_line = event.get('P')
                    if isinstance(raw_line, bool) or (raw_line is None and not binary):
                        continue
                    if binary and raw_line is not None and float(raw_line) != .5:
                        continue
                    line = .5 if binary else float(raw_line)
                    if not player or side not in (1, 2) or '/' in player or ' & ' in player:
                        continue
                    if not math.isfinite(odds) or odds <= 1.20 or not math.isfinite(line) or line < .5:
                        continue
                    if line % 1 != .5:
                        continue
                except (TypeError, ValueError, OverflowError):
                    continue
                identity = (player, side, category, line)
                if identity in conflicts:
                    continue
                contract = 'regular_binary_yes' if binary else 'regular_count_over'
                candidate = dict(player=player, team=teams[side-1],
                    match=f'{teams[0]} vs {teams[1]}', league=parent.get('L', ''),
                    category=category, market=label.replace('[]', player).replace('()', str(line)),
                    line=line, odds=odds, source=source,
                    provider_contract=contract, provider_player_id=pl.get('I'),
                    provider_group=key[0], provider_type=key[1])
                previous = candidates.get(identity)
                if previous is None:
                    candidates[identity] = candidate
                    continue
                # Never let price, contract scope or conflicting player identity
                # depend on source ordering. Equivalent template aliases may
                # collapse only if every other preserved observation agrees.
                native = {'provider_group', 'provider_type'}
                if any(previous[k] != candidate[k] for k in candidate if k not in native):
                    candidates.pop(identity)
                    conflicts.add(identity)
                elif key < (previous['provider_group'], previous['provider_type']):
                    candidates[identity] = candidate
    return [candidates[k] for k in sorted(candidates)]

def player_prop_observation_counts(listed, parent, selected_subgame, sub, decoded, *, limit=2000):
    """Bounded aggregate-only provenance audit. Never grants or creates a receipt."""
    from collections import Counter
    counts = Counter(subgame_observation_attempts=1)
    counts['subgame_payload_present' if isinstance(sub, dict) and sub else 'subgame_payload_absent'] += 1
    listed, parent, selected_subgame, sub = (
        x if isinstance(x, dict) else {} for x in (listed, parent, selected_subgame, sub))

    def native(value):
        if type(value) is int:
            return str(value) if value > 0 else None
        if isinstance(value, str) and value.isascii() and value.isdecimal() and value[0:1] not in ("", "0"):
            return value
        return None

    def epoch(value):
        if type(value) is str:
            if not value.isascii() or not value.isdecimal() or not 1 <= len(value) <= 12:
                return None
            value = int(value)
        if type(value) is int:
            return value if 0 < value < 253402300800 else None
        if type(value) is float and math.isfinite(value) and value.is_integer() and 0 < value < 253402300800:
            return int(value)
        return None

    def check_pair(label, a, b):
        if a is None or b is None:
            counts[label + "_missing_or_invalid"] += 1
        elif a != b:
            counts[label + "_conflict"] += 1
        else:
            counts[label + "_agrees"] += 1
    check_pair("parent_id", native(listed.get("I")), native(parent.get("I")))
    check_pair("parent_kickoff", epoch(listed.get("S")), epoch(parent.get("S")))
    check_pair("subgame_id", native(selected_subgame.get("I")), native(sub.get("I")))
    check_pair("subgame_kickoff", epoch(parent.get("S")), epoch(sub.get("S")))
    if "S" in selected_subgame:
        check_pair("descriptor_kickoff", epoch(parent.get("S")), epoch(selected_subgame.get("S")))
    if native(parent.get("I")) is not None and native(parent.get("I")) == native(sub.get("I")):
        counts["parent_subgame_id_collision"] += 1
    for label, a, b in (("parent_teams", listed, parent), ("subgame_teams", parent, sub)):
        pair_a, pair_b = (a.get("O1"), a.get("O2")), (b.get("O1"), b.get("O2"))
        check_pair(label, pair_a if all(isinstance(v, str) and v.strip() for v in pair_a) else None,
                   pair_b if all(isinstance(v, str) and v.strip() for v in pair_b) else None)

    def number(value):
        if isinstance(value, bool):
            return None
        try:
            n = float(value)
            return n if math.isfinite(n) else None
        except (TypeError, ValueError, OverflowError):
            return None

    # Match only a decoded selection's exact source-local terms. This does not
    # establish an official fixture, athlete or outcome identity.
    def key(g, t, pid, name, team, price, line):
        return (native(g), native(t), native(pid), name, team, number(price), number(line))

    wanted = {}
    for i, row in enumerate(decoded):
        if i >= limit:
            counts["decoded_cap_reached"] += 1
            break
        counts["decoded_rows"] += 1
        if not isinstance(row, dict):
            counts["decoded_invalid_shape"] += 1
            continue
        g, t, pid = row.get("provider_group"), row.get("provider_type"), row.get("provider_player_id")
        # The native outcome *type* (T) is not the unique event/outcome I.
        for label, value in (("group", g), ("outcome_type", t), ("player_id", pid)):
            counts["decoded_" + label + ("_present" if native(value) else "_missing_or_invalid")] += 1
        price = number(row.get("odds"))
        counts["decoded_price_" + ("present" if price is not None and price > 1 else "missing_or_invalid")] += 1
        line = number(row.get("line"))
        counts["decoded_line_" + ("present" if line is not None else "missing_or_invalid")] += 1
        name, team = row.get("player"), row.get("team")
        if not isinstance(name, str) or not isinstance(team, str) or not native(pid):
            counts["decoded_event_id_unverifiable"] += 1
            continue
        wanted.setdefault(key(g, t, pid, name, team, price, line), [])
    seen = 0
    capped = False
    # Record only presence/ambiguity, never native IDs in returned aggregates.
    cells = 0
    for group in sub.get("GE") or []:
        cells += 1
        if cells > limit:
            capped = True
            break
        if not isinstance(group, dict):
            continue
        for item in group.get("E") or []:
            cells += 1
            if cells > limit:
                capped = True
                break
            for event in item if isinstance(item, list) else [item]:
                if seen >= limit:
                    capped = True
                    break
                seen += 1
                if not isinstance(event, dict):
                    continue
                pl = event.get("PL")
                if not isinstance(pl, dict):
                    continue
                name = pl.get("N")
                if not isinstance(name, str):
                    continue
                side = native(pl.get("T"))
                team = parent.get("O1") if side == "1" else parent.get("O2") if side == "2" else None
                if not isinstance(team, str):
                    continue
                g, t = native(group.get("G")), native(event.get("T"))
                if event.get("G") is not None and native(event.get("G")) != g:
                    continue
                try:
                    spec = MARKETS.get((int(g), int(t))) if g and t else None
                except (TypeError, ValueError, OverflowError):
                    spec = None
                line = event.get("P")
                if line is None and spec and spec[2]:
                    line = .5
                candidate = key(g, t, pl.get("I"), name.strip(), team, event.get("C"), line)
                if candidate in wanted:
                    wanted[candidate].append(native(event.get("I")))
            if capped:
                break
        if capped:
            break
    if capped:
        counts["raw_event_cap_reached"] += 1
    counts["raw_events_scanned"] = seen
    for outcomes in wanted.values():
        ids = {x for x in outcomes if x is not None}
        if capped or not outcomes:
            counts["decoded_event_id_unverifiable"] += 1
        elif len(ids) > 1:
            counts["decoded_event_id_conflict"] += 1
        elif len(ids) == 1 and all(x is not None for x in outcomes):
            counts["decoded_event_id_present"] += 1
        else:
            counts["decoded_event_id_missing_or_invalid"] += 1
    return dict(counts)
