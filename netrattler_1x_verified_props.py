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
