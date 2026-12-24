from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import pandas as pd
import pytest
import prepared_runtime as runtime
from portfolio_replay import MarketBook, replay

NOW = datetime(2026,1,6,18,tzinfo=timezone.utc)


def baseline(day='2026-01-05'):
    tx = pd.DataFrame([['B1','2026-01-02','BUY','XYZ',100,10,'']],columns=['TRANSACTION_ID','DATE','ACTION','TICKER','PRICE','SHARES','LOT_ID'])
    prices = pd.DataFrame({'XYZ':[100,100],'VOO':[100,100],'QQQ':[100,100]},index=pd.to_datetime(['2026-01-02',day]))
    snapshot = replay(tx,MarketBook(prices),valuation_date=day)
    return dict(name='Fixture',as_of=day,snapshot=snapshot,incorporated_events=[],modes={},
                history=[dict(DATE=day,MAIN=1000,VOO=1000,QQQ=1000)],
                quotes={t:dict(value='100',date=day,basis_date=day,currency='USD',kind='close',source='api') for t in ['XYZ','VOO','QQQ']})


def release(package):
    portfolios={'fixture':package}
    return dict(schema=1,release_id=runtime.digest(portfolios),portfolios=portfolios)


@pytest.fixture
def active(tmp_path,monkeypatch):
    monkeypatch.setenv('PORTFOLIO_DATA_DIR',str(tmp_path))
    runtime.publish(release(baseline()),now=NOW)
    return tmp_path


def response(ticker,start,now,events=None,price=100):
    day=now.date().isoformat()
    return dict(events=events or [],quote=dict(value=str(price),date=day,basis_date=day,currency='USD',source='api',kind='intraday',prior_close=str(price),prior_date='2026-01-05'))


def split(ratio='4',ticker='XYZ',day='2026-01-06'):
    return dict(type='split',ticker=ticker,date=day,ratio=ratio)


def dividend(ticker='XYZ',paid='2026-01-06',ex='2026-01-06',amount='2'):
    return dict(type='dividend',ticker=ticker,date=paid,ex_date=ex,amount=amount)


def package():
    return runtime.read()['portfolios']['fixture']


@pytest.mark.parametrize('ratio,units,price',[('4',40,25),('0.1',1,1000)])
def test_forward_reverse_split_atomic_retry_and_restart(active,ratio,units,price):
    old=deepcopy(package())
    def fetch(t,s,n):
        return response(t,s,n,[split(ratio)] if t=='XYZ' else [],price if t=='XYZ' else 100)
    assert runtime.refresh(fetch,NOW)['status']=='ok'
    result=deepcopy(package())
    assert result['snapshot']['actual']['lots'][0]['current_shares']==units
    assert result['snapshot']['actual']['total_value']==1000
    assert result['snapshot']['actual']['cash']==0
    assert result['snapshot']['actual']['cumulative_contributions']==1000
    assert result['history']==old['history']
    assert result['snapshot']['actual']['holdings'][0]['cost_basis']==1000
    runtime._read.cache_clear()
    runtime.refresh(fetch,NOW+timedelta(hours=1))
    assert package()['notices']==result['notices']
    assert package()['snapshot']['actual']['total_value']==1000


def test_failed_quote_rolls_back_event_units_cash_and_notice(active):
    old=deepcopy(package())
    def fetch(t,s,n):
        result=response(t,s,n,[split()] if t=='XYZ' else [],25 if t=='XYZ' else 100)
        if t=='QQQ':result['quote']['value']='NaN'
        return result
    assert runtime.refresh(fetch,NOW)['status']=='error'
    result=package()
    assert result['snapshot']==old['snapshot']
    assert result['events']==result['notices']=={}
    assert 'Retained previous valuation' in result['warning']


def test_failed_atomic_replace_keeps_all_old_bytes(active,monkeypatch):
    before=(active/'active.json').read_bytes()
    def fail(*args): raise OSError('disk full')
    monkeypatch.setattr(runtime.os,'replace',fail)
    with pytest.raises(OSError,match='disk full'):
        runtime.refresh(lambda t,s,n:response(t,s,n,[split()] if t=='XYZ' else [],25 if t=='XYZ' else 100),NOW)
    assert (active/'active.json').read_bytes()==before


def test_new_baseline_incorporates_event_without_reapplying_or_resetting_notice(active):
    runtime.refresh(lambda t,s,n:response(t,s,n,[split()] if t=='XYZ' else [],25 if t=='XYZ' else 100),NOW)
    previous=deepcopy(package())
    new=deepcopy(previous)
    new['as_of']='2026-01-06'
    new['incorporated_events']=[split()]
    runtime.publish(release(new),now=NOW+timedelta(hours=2))
    assert package()['snapshot']['actual']['lots'][0]['current_shares']==40
    assert package()['snapshot']['actual']['total_value']==1000
    assert package()['notices']==previous['notices']
    assert package()['events']=={}
    # Rollback to the original approved baseline retains the new split overlay.
    runtime.publish(release(baseline()),now=NOW+timedelta(hours=3))
    assert package()['snapshot']['actual']['total_value']==1000
    assert package()['snapshot']['actual']['lots'][0]['current_shares']==40
    assert package()['notices']==previous['notices']


def test_paid_dividend_once_and_future_payment_stays_pending(active):
    upcoming=dividend(paid='2026-01-08')
    def fetch(t,s,n):
        return response(t,s,n,[upcoming] if t=='XYZ' else [])
    runtime.refresh(fetch,NOW)
    assert package()['snapshot']['actual']['cash']==0
    runtime.refresh(fetch,NOW+timedelta(days=2))
    assert package()['snapshot']['actual']['cash']==20
    assert package()['snapshot']['actual']['total_value']==1020
    runtime.refresh(fetch,NOW+timedelta(days=3))
    assert package()['snapshot']['actual']['cash']==20


def test_payment_metadata_survives_calendar_advancing(active):
    def fetch(t,s,n):
        r=response(t,s,n)
        if t=='XYZ':
            r['pending_dividends']=[dict(type='dividend',ticker=t,ex_date='2026-01-06',amount='2')]
            r['payment']={'ex_date':'2026-01-06','date':'2026-01-08'}
        return r
    runtime.refresh(fetch,NOW)
    assert package()['snapshot']['actual']['cash']==0
    runtime.refresh(response,NOW+timedelta(days=2))
    assert package()['snapshot']['actual']['cash']==20


def test_unknown_payment_date_does_not_credit_cash(active):
    def fetch(t,s,n):
        r=response(t,s,n)
        if t=='XYZ':r['pending_dividends']=[dict(type='dividend',ticker=t,ex_date='2026-01-06',amount='2')]
        return r
    for day, provider in enumerate((fetch, response)):
        assert runtime.refresh(provider,NOW+timedelta(days=day))['status']=='ok'
        assert package()['warning']==''
        assert len(package()['pending_dividends'])==1
        assert package()['snapshot']['actual']['cash']==0

    def calendar(t,s,n):
        r=response(t,s,n)
        if t=='XYZ':
            r['payment']={'ex_date':'2026-01-06','date':'2026-01-08'}
        return r

    for day in (2,3):
        assert runtime.refresh(calendar,NOW+timedelta(days=day))['status']=='ok'
        assert not package()['pending_dividends']
        assert package()['snapshot']['actual']['cash']==20


def test_provisional_future_amount_does_not_become_cash_when_date_arrives(active):
    base=baseline()
    base['scheduled_dividends']=[dict(dividend(paid='2026-01-08'),amount_confirmed=False)]
    runtime.publish(release(base),now=NOW)
    def fetch(t,s,n):
        r=response(t,s,n)
        if t=='XYZ':
            r['pending_dividends']=[dict(type='dividend',ticker=t,ex_date='2026-01-06',amount='2')]
        return r
    assert runtime.refresh(fetch,NOW)['status']=='ok'
    assert runtime.refresh(fetch,NOW+timedelta(days=2))['status']=='incomplete'
    assert package()['snapshot']['actual']['cash']==0
    assert 'amount awaiting offline confirmation' in package()['warning']


def test_published_baseline_payment_terms_survive_provider_overlap(active):
    base=baseline()
    base['scheduled_dividends']=[dict(dividend(paid='2026-01-08',ex='2026-01-05',amount='2.01'),amount_confirmed=True)]
    runtime.publish(release(base),now=NOW)
    def fetch(t,s,n):
        r=response(t,s,n)
        if t=='XYZ':
            r['pending_dividends']=[dict(type='dividend',ticker=t,ex_date='2026-01-05',amount='2')]
            r['payment']=dict(ex_date='2026-01-05',date='2026-01-09')
        return r
    assert runtime.refresh(fetch,NOW)['status']=='ok'
    assert package()['snapshot']['actual']['cash']==0
    assert runtime.refresh(fetch,NOW+timedelta(days=2))['status']=='ok'
    assert package()['snapshot']['actual']['cash']==20.10
    assert runtime.refresh(fetch,NOW+timedelta(days=3))['status']=='ok'
    assert package()['snapshot']['actual']['cash']==20.10


def test_split_and_dividend_same_day_uses_correct_entitlement(active):
    events=[dividend(),split()]
    runtime.refresh(lambda t,s,n:response(t,s,n,events if t=='XYZ' else [],25 if t=='XYZ' else 100),NOW)
    assert package()['snapshot']['actual']['cash']==80
    assert package()['snapshot']['actual']['total_value']==1080


def test_event_revision_or_long_gap_retains_previous_state(active):
    runtime.refresh(lambda t,s,n:response(t,s,n,[split()] if t=='XYZ' else [],25 if t=='XYZ' else 100),NOW)
    snapshot=deepcopy(package()['snapshot'])
    result=runtime.refresh(lambda t,s,n:response(t,s,n,[split('5')] if t=='XYZ' else [],20 if t=='XYZ' else 100),NOW)
    assert result['status']=='error'
    assert package()['snapshot']==snapshot
    assert runtime.refresh(response,NOW+timedelta(days=46))['status']=='error'


def test_invalid_release_never_replaces_active(active):
    before=(active/'active.json').read_bytes()
    bad=baseline();bad['snapshot']['portfolio_benchmarks']['VOO']['total_value']=99
    with pytest.raises(ValueError,match='reconcile'):runtime.publish(release(bad))
    assert (active/'active.json').read_bytes()==before


def test_benchmark_split_preserves_decision_and_portfolio_values(active):
    runtime.refresh(lambda t,s,n:response(t,s,n,[split(ticker='VOO')] if t=='VOO' else [],25 if t=='VOO' else 100),NOW)
    s=package()['snapshot']
    assert s['portfolio_benchmarks']['VOO']['shares']==40
    assert s['portfolio_benchmarks']['VOO']['total_value']==1000
    assert s['decisions'][0]['VOO']['current_shares']==40
    assert s['decisions'][0]['VOO']['total_return_value']==1000
