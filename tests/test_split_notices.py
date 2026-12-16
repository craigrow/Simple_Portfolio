from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
import json
import pandas as pd
import pytest
import split_notices as notices
import portfolio_engine as engine
from app import app

NOW = datetime(2026, 12, 16, 15, tzinfo=timezone.utc)


def frame(rows=()):
    return pd.DataFrame(rows, columns=['TICKER', 'DATE', 'RATIO'])


@pytest.fixture
def paths(tmp_path, monkeypatch):
    monkeypatch.setattr(engine, 'PORTFOLIOS_DIR', str(tmp_path))
    p = engine.get_paths('test')
    Path(p['data_dir']).mkdir(parents=True)
    Path(p['config']).write_text('{"name":"Split test"}')
    Path(p['transactions']).write_text('TRANSACTION_ID,DATE,ACTION,TICKER,PRICE,SHARES,LOT_ID\nB1,2026-01-02,BUY,XYZ,100,10,\n')
    return p


@pytest.mark.parametrize('ratio,label', [(4, '4 for 1'), (0.1, '1 for 10'), (1.5, '3 for 2')])
def test_exact_message_delayed_detection_and_expiration(paths, ratio, label):
    events = frame([['XYZ', '2026-12-08', ratio]])
    notices.discover(paths, frame(), events)
    assert notices.active(paths, NOW) == []
    notices.acknowledge(paths, events, '2026-12-16', NOW)
    expected = f'XYZ split {label} on December 8, 2026'
    assert notices.active(paths, NOW)[0]['message'] == expected
    assert notices.active(paths, NOW + timedelta(hours=72, microseconds=-1))
    assert not notices.active(paths, NOW + timedelta(hours=72))
    assert not notices.active(paths, NOW + timedelta(hours=73))
    # Reading/refreshing/restarting is not a fresh recording.
    notices.discover(paths, events, events)
    notices.acknowledge(paths, events, '2026-12-17', NOW + timedelta(days=1))
    assert notices.active(paths, NOW)[0]['recorded_at'] == NOW.isoformat()


def test_existing_baseline_and_future_events_do_not_alert(paths):
    baseline = frame([['XYZ','2025-01-03',2]])
    notices.discover(paths, baseline, baseline)
    notices.acknowledge(paths, baseline, '2026-12-16', NOW)
    assert not notices.active(paths, NOW)
    future = frame([['XYZ','2026-12-18',4]])
    notices.discover(paths, baseline, future)
    notices.acknowledge(paths, future, '2026-12-16', NOW)
    assert not notices.active(paths, NOW)


def test_conflict_never_resets_existing_notice(paths):
    event = frame([['XYZ','2026-12-08',4]])
    notices.discover(paths, frame(), event)
    notices.acknowledge(paths, event, '2026-12-16', NOW)
    original = notices.journal_path(paths).read_bytes()
    with pytest.raises(ValueError, match='offline review'):
        notices.discover(paths, event, frame([['XYZ','2026-12-08',5]]))
    assert notices.journal_path(paths).read_bytes() == original


def test_multiple_events_include_benchmarks_and_do_not_depend_on_active_csv(paths):
    events = frame([['XYZ','2026-12-08',4], ['VOO','2026-12-09',2]])
    notices.discover(paths, frame(), events)
    notices.acknowledge(paths, events, '2026-12-16', NOW)
    assert {n['ticker'] for n in notices.active(paths, NOW)} == {'XYZ', 'VOO'}
    # Importing a baseline containing these events must leave the journal intact.
    notices.discover(paths, events, events)
    assert len(notices.active(paths, NOW)) == 2


def test_corrupt_journal_is_not_silently_reset(paths):
    notices.journal_path(paths).write_text('broken')
    with pytest.raises(ValueError):
        notices.active(paths, NOW)


def test_failure_retains_pending_then_success_acknowledges(paths):
    event = frame([['XYZ','2026-12-08',4]])
    def sync_split(p):
        event.to_csv(p['splits'], index=False)
    patches = [patch.object(engine, 'sync'),
               patch.object(engine, 'sync_splits', side_effect=sync_split),
               patch.object(engine, 'sync_dividends'),
               patch.object(engine, 'update_prices', return_value={'status':'ok'}),
               patch.object(engine, 'compute_daily_values', return_value=[]),
               patch.object(engine.pricing_sources, 'persist_generation'),
               patch.object(engine.split_history, 'summary', return_value={'rows':[]})]
    from contextlib import ExitStack
    with ExitStack() as stack:
        for p in patches: stack.enter_context(p)
        with patch.object(engine, 'build_accounting_snapshot', side_effect=RuntimeError('replay failed')):
            result = engine.refresh_data(paths)
        assert result['status'] == 'error'
        assert not notices.active(paths)
        assert list(notices.read(paths).values())[0]['recorded_at'] is None
        with patch.object(engine, 'build_accounting_snapshot', return_value={'valuation_date':'2026-12-16'}):
            result = engine.refresh_data(paths)
        assert result['status'] == 'ok'
        assert notices.active(paths)[0]['message'] == 'XYZ split 4 for 1 on December 8, 2026'


def test_dashboard_renders_notice_and_escapes_provider_ticker(paths):
    events = frame([['<XYZ>','2026-12-08',4]])
    notices.discover(paths, frame(), events)
    notices.acknowledge(paths, events, '2026-12-16')
    with patch.object(engine, 'sync'), patch.object(engine, 'get_market_comparison', return_value=None):
        response = app.test_client().get('/?portfolio=test&auto_refreshed=1')
    assert response.status_code == 200
    assert b'&lt;XYZ&gt; split 4 for 1 on December 8, 2026' in response.data
    assert b'data-remaining-ms=' in response.data
    assert b'split-notices.js' in response.data
