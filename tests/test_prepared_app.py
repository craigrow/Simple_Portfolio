from datetime import datetime, timezone
import prepared_runtime as runtime
import prepared_views
from test_prepared_runtime import baseline, release, split, response, NOW
import pytest


@pytest.fixture
def ready(tmp_path,monkeypatch):
    monkeypatch.setenv('PORTFOLIO_DATA_DIR',str(tmp_path))
    runtime.publish(release(baseline()),now=NOW)
    import app
    def forbidden(*args,**kwargs):raise AssertionError('Runtime attempted historical work')
    for name in ['sync','sync_manual_prices','compute_daily_values','build_accounting_snapshot','get_baseball_stats','get_price_updates','get_refresh_warning']:
        monkeypatch.setattr(app.portfolio_engine,name,forbidden)
    monkeypatch.setattr(app.portfolio_engine.pricing_sources,'persist_generation',forbidden)
    monkeypatch.setattr(app.init_data,'seed_empty_derived_files',forbidden)
    return app


def test_pages_read_prepared_data_without_replay_or_historical_writes(ready):
    before=runtime.canonical(runtime.read())
    client=ready.app.test_client()
    assert client.get('/').status_code==200
    assert client.get('/stats').status_code==200
    assert 'Validated history through 2026-01-05' in client.get('/').text
    assert runtime.canonical(runtime.read())==before
    ready.init_data.main()


def test_split_banner_and_daily_comparison(ready):
    runtime.refresh(lambda t,s,n:response(t,s,n,[split()] if t=='XYZ' else [],25 if t=='XYZ' else 100),NOW)
    state=runtime.read()
    context=prepared_views.context(state,None,now=NOW)
    assert context['split_notices'][0]['message']=='XYZ split 4 for 1 on January 6, 2026'
    comparison,_=prepared_views.comparisons(state['portfolios']['fixture'])
    assert comparison['portfolio_change']==0
    assert comparison['portfolio_pct']==0
    assert ready.app.test_client().get('/').status_code==200


def test_missing_active_release_fails_without_repair(ready,monkeypatch,tmp_path):
    monkeypatch.setenv('PORTFOLIO_DATA_DIR',str(tmp_path/'missing'))
    r=ready.app.test_client().get('/')
    assert r.status_code==503
    assert 'Publish a validated release' in r.text


def test_prepared_decision_display_avoids_date_format_inference(ready,monkeypatch):
    def forbidden(*args,**kwargs):raise AssertionError('Unexpected pandas date inference')
    monkeypatch.setattr(ready.portfolio_engine.pd,'to_datetime',forbidden)
    assert ready.portfolio_engine.compute_irr(100,110,'2025-01-01','2026-01-01')==10
    assert ready.app.test_client().get('/').status_code==200
