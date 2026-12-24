from netrattler_builder_engine import builder_pool_quote_counts, run_builder_engine

def model_rows():
    return [dict(player=f'p{i}',team='A',match='A vs B',market='Fouls 1+',category='fouls',line=1,odds=0,source='model_line_fouls',probability=80,hit_rate=80,games=15) for i in range(10)]

def test_ten_model_only_legs_never_reach_card_gate():
    rows=model_rows(); logs=[]; card=[]
    def send(*args):
        raise AssertionError('unexpected send')
    assert builder_pool_quote_counts(rows)==dict(model_only=10,missing_or_unverified_receipt=0,receipt_fields_present=0)
    assert run_builder_engine(rows,send,logger=logs.append,leg_filter=lambda p:card.append(p),match_date='2099-11-26')==(0,[])
    assert card==[]
    assert any('missing_quote=10' in x and 'unrecognized_bookmaker=10' in x and 'normalize_rejected=10' in x for x in logs)

def test_quote_field_counts_are_not_eligibility():
    rows=model_rows(); observed=dict(rows[0],source='pinnacle',odds=1.8,fixture_id='f1',home_id='h1',away_id='a1',player_id='p1',player_team_id='h1',quote_id='q1',quote_observed_at='2099-11-26T18:00:00Z',quote_observed=True,odds_observed=True,price_estimated=False)
    bad=[dict(observed,quote_id=''),dict(observed,price_estimated=True),dict(observed,home_id='a1'),dict(observed,source='untrusted'),dict(observed,odds=float('nan')),dict(observed,quote_observed=False),dict(observed,odds_observed=False),dict(observed,synthetic=True)]
    assert builder_pool_quote_counts(rows+[observed]+bad)==dict(model_only=10,missing_or_unverified_receipt=8,receipt_fields_present=1)
