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
    html = client.get('/').text
    assert 'Validated history through' not in html
    assert 'Latest quote date: 2026-01-05' in html
    assert 'Last refresh: Not recorded' in html
    stats = client.get('/stats').text
    for page in (html, stats):
        assert 'Historical daily statistics through' not in page
        assert 'latest received prices' not in page
    for explanation in ('Picks that made money', 'Picks that beat', 'A profit earns',
                        'to earn one base', 'Days beating VOO', 'Changes in prepared portfolio'):
        assert explanation not in stats
    assert runtime.canonical(runtime.read())==before
    ready.init_data.main()


def test_header_separates_quote_date_from_refresh_and_keeps_time_on_failure(ready):
    def fetch(ticker, start, now):
        result = response(ticker, start, now)
        result['quote'].update(date='2026-01-05', basis_date='2026-01-05',
                               received_at=now.replace(minute=5, hour=17).isoformat())
        return result

    client = ready.app.test_client()
    runtime.refresh(fetch, NOW)
    html = client.get('/').text
    assert 'Validated history through' not in html
    assert 'Latest quote date: 2026-01-05' in html
    assert 'Last refresh: 2026-01-06 1:00 PM ET' in html
    assert 'Last price update: 2026-01-06 12:05 PM ET' in html

    runtime.refresh(lambda *args: {'error': 'offline'}, NOW.replace(hour=19))
    html = client.get('/').text
    assert 'Retained previous valuation' in html
    assert 'Last refresh: 2026-01-06 1:00 PM ET' in html
    assert 'Last price update: 2026-01-06 12:05 PM ET' in html


def test_latest_price_update_compares_instants_and_handles_daylight_saving():
    quotes = {
        'XYZ': {'received_at': '2026-07-03T18:00:00+00:00'},
        'VOO': {'received_at': '2026-07-03T14:15:00-04:00'},
        'QQQ': {'received_at': None},
    }
    assert prepared_views.latest_price_update(quotes) == '2026-07-03 2:15 PM ET'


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


@pytest.mark.parametrize('split_today',[False,True])
def test_daily_change_carries_previous_close_without_using_an_older_session(ready,split_today):
    def fetch(t,s,n):
        r=response(t,s,n,price=102)
        r['quote']['prior_close']='100'
        if t=='XYZ':
            if split_today:r['events']=[split()]
            r['quote'].update(value='100',date='2026-01-05',basis_date='2026-01-05',prior_date='2026-01-02',prior_close='80')
        return r
    runtime.refresh(fetch,NOW)
    comparison,_=prepared_views.comparisons(runtime.read()['portfolios']['fixture'])
    assert comparison['portfolio_change']==0
    assert comparison['voo_change']==20
    assert 'awaiting current quote: XYZ' in comparison['note']
    html=ready.app.test_client().get('/').text
    assert "Today's Change" in html
    assert 'Previous close retained' in html


def test_daily_change_keeps_static_assets_constant(ready):
    from copy import deepcopy
    state=deepcopy(runtime.read());state['portfolios']['fixture']['modes']['XYZ']='static';runtime.save(state)
    def fetch(t,s,n):
        assert t!='XYZ'
        r=response(t,s,n,price=102);r['quote']['prior_close']='100';return r
    runtime.refresh(fetch,NOW)
    comparison,_=prepared_views.comparisons(runtime.read()['portfolios']['fixture'])
    assert comparison['portfolio_change']==0
    assert comparison['voo_change']==20
    assert 'Static valuations held unchanged: XYZ' in comparison['note']


def test_daily_change_card_remains_visible_without_comparable_prices(ready):
    html=ready.app.test_client().get('/').text
    assert "Today's Change" in html
    assert 'Awaiting comparable current and previous-close prices.' in html


@pytest.mark.parametrize('field',['date','prior_date'])
def test_daily_change_rejects_stale_or_misaligned_sessions(ready,field):
    from copy import deepcopy
    runtime.refresh(response,NOW)
    state=deepcopy(runtime.read())
    state['portfolios']['fixture']['quotes']['XYZ'][field]='2026-01-02'
    runtime.save(state)
    comparison,_=prepared_views.comparisons(state['portfolios']['fixture'])
    assert comparison is None
    html=ready.app.test_client().get('/').text
    assert "Today's Change" in html
    assert 'Awaiting comparable current and previous-close prices.' in html


def test_slugging_counts_comparable_picks_and_groups_tickers_per_multiple(ready):
    import re
    from copy import deepcopy

    state = deepcopy(runtime.read())
    picks = [
        ('LOSS', 109), ('EVEN', 110), ('NVDA', 110.01), ('XYZ', 119.99),
        ('AMZN', 120), ('NVDA', 125), ('NVDA', 129.99), ('MSFT', 125),
        ('NVDA', 130), ('SHOP', 151),
    ]
    state['portfolios']['fixture']['snapshot']['decisions'] = [
        dict(ticker=ticker, original_investment=100, actual=dict(total_return_value=value),
             VOO=dict(total_return_value=110))
        for ticker, value in picks
    ]
    stats = prepared_views.stats(state, None)['stats']
    assert stats['counts']['slugging_transactions'] == 9
    assert stats['counts']['slugging_bases'] == 18
    assert stats['slugging_percentage'] == 2.0
    assert stats['batting_average'] == round(8 / 9, 4)
    runtime.save(state)
    html = ready.app.test_client().get('/stats').text
    text = ' '.join(re.sub('<[^>]+>', '', html).split())
    assert html.index('Slugging Percentage') < html.index('bagger-list"') < html.index('Daily Win Percentage')
    assert not re.search(r'\b\d+ picks?\b', text)
    assert '1-baggers (NVDA, XYZ)' in text
    assert '2-baggers (NVDA (2), AMZN, MSFT)' in text
    assert '3-baggers (NVDA)' in text
    assert '5-baggers (SHOP)' in text
    assert '0-baggers' not in text


def test_slugging_preserves_exact_decimal_multiples(ready):
    from copy import deepcopy

    state = deepcopy(runtime.read())
    # 0.30 / 0.10 falls just below three with binary float division.
    state['portfolios']['fixture']['snapshot']['decisions'][0].update(
        original_investment=1, actual=dict(total_return_value=1.30), VOO=dict(total_return_value=1.10))
    assert prepared_views.stats(state, None)['stats']['slugging_percentage'] == 3.0


@pytest.mark.parametrize('actual, market, expected', [
    (110, 100, 1), (95, 90, 1), (120, 90, 1), (85, 90, 0),
    (90, 90, None), (100, 100, None), (121, None, None),
])
def test_slugging_without_a_positive_market_return(ready, actual, market, expected):
    from copy import deepcopy

    state = deepcopy(runtime.read())
    state['portfolios']['fixture']['snapshot']['decisions'][0].update(
        original_investment=100, actual=dict(total_return_value=actual),
        VOO=dict(total_return_value=market))
    stats = prepared_views.stats(state, None)['stats']
    assert stats['slugging_percentage'] == stats['batting_average'] == expected


def test_cash_and_market_columns_score_the_same_picks_independently(ready):
    from copy import deepcopy

    state = deepcopy(runtime.read())
    state['portfolios']['fixture']['snapshot']['decisions'] = [
        dict(ticker=ticker, original_investment=100, actual=dict(total_return_value=value),
             VOO=dict(total_return_value=market))
        for ticker, value, market in [
            ('XYZ', 200, 250), ('XYZ', 299.99, 300), ('LOSS', 95, 90),
            ('EVEN', 100, 105), ('ABC', 300, None), ('DEF', 100.01, 100.01),
        ]
    ]
    stats = prepared_views.stats(state, None)['stats']
    cash = stats['cash']
    assert cash['batting_average'] == 0.8
    assert cash['counts']['transaction_ties'] == 1
    assert cash['slugging_percentage'] == 1.6
    assert stats['batting_average'] == stats['slugging_percentage'] == 0.25
    runtime.save(state)
    html = ready.app.test_client().get('/stats').text
    first, rest = html.split('Batting Average vs. VOO')
    second, _ = rest.split('Daily Win Percentage')
    assert 'Batting Average (Cash Basis)' in first and 'Slugging Percentage (Cash Basis)' in first
    assert 'XYZ (2)' in first and 'LOSS' not in first
    assert 'Slugging Percentage vs. VOO' in second and 'LOSS' in second and 'XYZ' not in second


def test_refresh_time_without_quote_receipts_includes_usable_updates(ready):
    def fetch(ticker, start, now):
        return dict(response(ticker, start, now), warnings=['Pending dividend'])

    result = runtime.refresh(fetch, NOW)
    assert result['results']['fixture']['status'] == 'incomplete'
    assert result['results']['fixture']['usable']
    html = ready.app.test_client().get('/').text
    assert 'Last refresh: 2026-01-06 1:00 PM ET' in html
    assert 'Latest quote date: 2026-01-06' in html
    assert 'Pending dividend' in html
