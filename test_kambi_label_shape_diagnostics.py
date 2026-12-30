"""Synthetic offline: fixed privacy-safe shape buckets for unsupported Kambi labels."""
import copy
from datetime import datetime, timedelta, timezone
from netrattler_builder_engine import select_player_enrichment_candidates

PREFIX = "translation_kambi_unsupported_"


def receipt(player, crit, line, category, n):
    now = datetime.now(timezone.utc)
    # Same text rule as btts_bot._convert_extra_prop.
    market = crit if crit.lower().startswith(player.lower()) else f"{player} {crit}"
    return dict(player=player, team="Arsenal", match="Arsenal vs Chelsea",
                market=f"{market} Over {line:g}", category=category, line=int(line) + 1,
                odds=1.9, source="kambi_ub", fixture_provider="apifootball", fixture_id="100",
                home_id="10", away_id="11", player_id=str(30 + n), player_team_id="10",
                quote_id=f"kambi:ub:40:41:{60 + n}:{80 + n}", quote_observed=True,
                odds_observed=True, price_estimated=False,
                quote_observed_at=(now - timedelta(minutes=1)).isoformat(),
                kickoff=(now + timedelta(hours=2)).isoformat(), games=0)


def coverage(rows):
    old = copy.deepcopy(rows); stats, lines = {}, {}
    select_player_enrichment_candidates(rows, len(rows), str.lower, stats=stats, model_lines=lines)
    assert rows == old
    return stats["native_model_coverage"], lines


def buckets(cov):
    return {k[len(PREFIX):]: v for k, v in cov.items() if k.startswith(PREFIX)}


def test_each_unsupported_row_gets_one_name_and_one_contract_bucket():
    rows = [
        receipt("Sepp Berg", "van den Berg, Sepp fouls committed (Settled using Opta data)", .5, "fouls", 1),
        receipt("Ana Ruiz", "Ruiz,Ana shots", .5, "shots", 2),
        receipt("Tom Ray", "Player's fouls conceded", .5, "fouls", 3),
        receipt("Leo Kai", "Leo Kai shots on target", .5, "shots", 4),
        receipt("Ivo Lim", "Player’s shots on target (Settled using Opta data)", .5, "sot", 5),
        receipt("Max Orr", "Orr, Max shots outside the box", .5, "shots", 6),
    ]
    cov, lines = coverage(rows)
    assert lines == {}
    assert cov["translation_kambi_label_not_supported"] == 6
    b = buckets(cov)
    names = sum(v for k, v in b.items() if k.startswith("name_"))
    contracts = sum(v for k, v in b.items() if k.startswith("contract_"))
    assert names == contracts == 6
    assert b["opta_suffix"] == 2
    assert b["name_token_residual"] == 1         # multi-token surname residual
    assert b["name_comma_residual"] == 1         # comma without space
    assert b["name_prefixed"] == 3               # name removed, contract wording differs
    assert b["name_surname_first"] == 1          # exact reversal removed, still unsupported
    assert b["contract_other_category"] == 1     # "shots on target" under category shots
    assert b["contract_with_extra_words"] == 4
    assert b["contract_other_form"] == 1         # "fouls conceded": not invented as a contract


def test_supported_rows_unchanged_and_nothing_private_logged():
    rows = [receipt("Leo Kai", "Player's shots on target (Settled using Opta data)", .5, "sot", 7),
            receipt("Jan Oblak", "Oblak, Jan fouls committed", 1.5, "fouls", 8)]
    cov, lines = coverage(rows)
    assert len(lines) == 2 and cov["translated_exact_native_line"] == 2
    assert not buckets(cov) and "translation_kambi_label_not_supported" not in cov
    bad = [receipt("Leo Kai", "Kai, Leo tackles won (Settled using Opta data)", .5, "tackles_committed", 9)]
    text = str(coverage(bad)[0]).casefold()
    assert all(x not in text for x in ("leo", "kai", "tackles won", "kambi:", "100"))
