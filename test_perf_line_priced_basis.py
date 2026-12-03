import re, ast
src = open('btts_bot.py', encoding='utf-8').read()
tree = ast.parse(src)
fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == '_ntr_perf_line')
ns = {'_ntr_float': lambda x, d=0.0: float(x) if x is not None else d, 'NTR_MIN_ROI_BASE': 10}
exec(compile(ast.Module([fn], []), 'x', 'exec'), ns)
f = ns['_ntr_perf_line']

def test_unpriced_shows_na():
    assert 'n/a' in f({'bets': 40, 'priced': 0, 'wins': 10, 'losses': 30, 'roi': 0, 'profit': 0}, '7 Tage')

def test_partial_basis_shown():
    assert 'Basis 10/40' in f({'bets': 40, 'priced': 10, 'wins': 10, 'losses': 30, 'roi': 5.0, 'profit': 1.0}, 'Monat')

def test_full_basis_plain():
    assert 'Basis' not in f({'bets': 10, 'priced': 10, 'wins': 5, 'losses': 5, 'roi': 5.0, 'profit': 1.0}, 'Monat')


def test_small_priced_base_is_na_like_settlement_report():
    # Gleiche Mindestbasis (10) wie netrattler_settlement_v16_final.roi_text
    assert 'n/a' in f({'bets': 9, 'priced': 9, 'wins': 5, 'losses': 4, 'roi': 30.0, 'profit': 2.7}, '7 Tage')


def _calc():
    names = {'_ntr_calc_stats_from_rows', '_ntr_real_odds', '_ntr_profit_units'}
    nodes = [n for n in tree.body if (isinstance(n, ast.FunctionDef) and n.name in names)
             or (isinstance(n, ast.Assign) and any(getattr(t, 'id', '') in ('_NTR_STATUS_NORM', 'NTR_MIN_ROI_BASE') for t in n.targets))]
    g = {}
    exec(compile(ast.Module(nodes, []), 'calc', 'exec'), g)
    return g['_ntr_calc_stats_from_rows']


def test_daily_card_counts_current_win_loss_status():
    calc = _calc()
    rows = [{'status': 'win', 'odds': '2.0', 'units': 1}, {'status': 'loss', 'odds': '1.8', 'units': 1},
            {'status': 'won', 'odds': '1.5', 'units': 1}, {'status': 'void', 'odds': '1.9'}]
    st = calc(rows)
    assert (st['w'], st['l'], st['v'], st['settled'], st['priced']) == (2, 1, 1, 3, 3)
    assert st['profit'] == 0.5 and st['staked'] == 3.0


def test_unpriced_rows_never_enter_roi():
    calc = _calc()
    st = calc([{'status': 'win', 'odds': None}, {'status': 'loss', 'odds': '1.0'}, {'status': 'loss', 'odds': '2.0', 'units': 1}])
    assert (st['w'], st['l'], st['priced'], st['staked'], st['profit']) == (1, 2, 1, 1.0, -1.0)
