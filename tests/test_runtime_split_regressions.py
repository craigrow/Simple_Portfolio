"""Reproduce the split failures without a live provider or historical audit."""
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch
import pandas as pd
import pytest
import portfolio_engine as engine
import portfolio_replay as replay


@pytest.fixture
def paths(tmp_path, monkeypatch):
    monkeypatch.setattr(engine, 'PORTFOLIOS_DIR', str(tmp_path))
    p = engine.get_paths('test')
    Path(p['data_dir']).mkdir(parents=True)
    Path(p['config']).write_text('{"name":"Split regression"}')
    Path(p['transactions']).write_text('TRANSACTION_ID,DATE,ACTION,TICKER,PRICE,SHARES,LOT_ID\nB1,2025-01-02,BUY,XYZ,100,10,\n')
    engine._write_price_policy(p)
    return p


@pytest.mark.parametrize('ratio', [4, 0.1])
def test_split_preserves_values_basis_and_history_across_repeated_checks(paths, ratio):
    pd.DataFrame({'XYZ':[100,100/ratio], 'VOO':[100,100], 'QQQ':[100,100]},
                 index=['2025-01-02','2025-01-06']).to_csv(paths['price_history'])
    original = Path(paths['price_history']).read_bytes()
    def provider(ticker, start, through):
        return {'complete':True,'rows':[['XYZ','2025-01-06',ratio]] if ticker=='XYZ' else []}
    with patch.object(engine, '_is_market_open', return_value=False), \
         patch.object(engine, '_last_market_close', return_value=date(2025,1,6)), \
         patch.object(engine.split_history, 'fetch_history', side_effect=AssertionError('unexpected provider')), \
         patch.object(engine, '_fetch_splits', side_effect=lambda tickers,start,through: provider(tickers[0],start,through)):
        assert engine.sync_splits(paths)
        first = replay.build_snapshot(paths, valuation_date='2025-01-06')
        assert not engine.sync_splits(paths)
        second = replay.build_snapshot(paths, valuation_date='2025-01-06')
    assert first == second
    assert Path(paths['price_history']).read_bytes() == original
    holding = first['actual']['holdings'][0]
    assert holding['shares'] == 10*ratio
    assert holding['cost_basis'] == 1000
    assert first['actual']['total_value'] == 1000
    assert first['actual']['cumulative_contributions'] == 1000
    history = replay.build_history(paths)
    assert [r['MAIN'] for r in history] == [1000,1000]
    with patch.object(engine, '_is_market_open', return_value=False):
        gainers, _, _, _ = engine.get_gainers_losers([{'TICKER':'XYZ','SHARES_OWNED':10*ratio}], paths)
    assert gainers == [{'TICKER':'XYZ','CHANGE':0.0,'PCT':0.0}]


def test_current_session_split_is_checked_before_close(paths):
    with patch.object(engine, '_is_market_open', return_value=True), \
         patch.object(engine, 'datetime') as clock, \
         patch.object(engine.split_history, 'sync', return_value=False) as sync:
        clock.now.return_value = datetime(2026,12,16,11)
        engine.sync_splits(paths)
        assert sync.call_args.args[1] == date(2026,12,16)
