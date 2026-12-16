import json
import pytest
import offline_data
import prepared_runtime as runtime


def source(tmp_path):
    p=tmp_path/'source'/'fixture';(p/'data').mkdir(parents=True)
    (p/'config.json').write_text('{"name":"Fixture"}')
    (p/'transactions.csv').write_text('TRANSACTION_ID,DATE,ACTION,TICKER,PRICE,SHARES,LOT_ID\nB1,2026-01-02,BUY,XYZ,100,10,\n')
    (p/'data'/'price_history.csv').write_text('DATE,XYZ,VOO,QQQ\n2026-01-02,100,100,100\n2026-01-05,100,100,100\n')
    (p/'data'/'price_history.policy').write_text('unadjusted-close-v1')
    (p/'data'/'splits.csv').write_text('TICKER,DATE,RATIO\n')
    (p/'data'/'dividends.csv').write_text('TICKER,DATE,AMOUNT\n')
    return p


def test_build_offline_is_reproducible_and_does_not_change_source(tmp_path):
    p=source(tmp_path)
    (p/'paid_dividends.csv').write_text('TICKER,EX_DATE,PAY_DATE,AMOUNT\n')
    before={str(f):f.read_bytes() for f in p.rglob('*') if f.is_file()}
    a=offline_data.build(p.parent,'2026-01-05');b=offline_data.build(p.parent,'2026-01-05')
    assert a==b
    assert a['portfolios']['fixture']['snapshot']['actual']['total_value']==1000
    assert before=={str(f):f.read_bytes() for f in p.rglob('*') if f.is_file()}


def test_build_requires_payment_evidence_and_keeps_candidate_unpublished(tmp_path,monkeypatch):
    p=source(tmp_path);monkeypatch.setenv('PORTFOLIO_DATA_DIR',str(tmp_path/'active'))
    with pytest.raises(ValueError,match='Missing reviewed paid_dividends'):offline_data.build(p.parent,'2026-01-05')
    (p/'paid_dividends.csv').write_text('TICKER,EX_DATE,PAY_DATE,AMOUNT\n')
    (p/'data'/'dividends.csv').write_text('TICKER,DATE,AMOUNT\nXYZ,2026-01-05,2\n')
    with pytest.raises(ValueError,match='lack reviewed payment evidence'):offline_data.build(p.parent,'2026-01-05')
    assert not (tmp_path/'active').exists()


def test_preholding_dividends_need_no_payment_evidence(tmp_path):
    p=source(tmp_path)
    (p/'paid_dividends.csv').write_text('TICKER,EX_DATE,PAY_DATE,AMOUNT\n')
    (p/'data'/'dividends.csv').write_text('TICKER,DATE,AMOUNT\nXYZ,2025-12-01,2\nXYZ,2026-01-02,2\nVOO,2025-12-01,2\nOTHER,2026-01-05,2\n')
    result=offline_data.build(p.parent,'2026-01-05')
    assert result['portfolios']['fixture']['snapshot']['actual']['cash']==0


def test_date_correction_requires_explicit_evidence_and_preserves_source(tmp_path):
    p=source(tmp_path)
    legacy='TICKER,DATE,AMOUNT\nXYZ,2026-01-04,2\n'
    (p/'data'/'dividends.csv').write_text(legacy)
    header='TICKER,EX_DATE,PAY_DATE,AMOUNT,SOURCE_EX_DATE,CORRECTION_REASON,SOURCE_URL\n'
    (p/'paid_dividends.csv').write_text(header+'XYZ,2026-01-05,2026-01-08,2,2026-01-04,,\n')
    with pytest.raises(ValueError,match='correction requires'):
        offline_data.build(p.parent,'2026-01-05')
    (p/'paid_dividends.csv').write_text(header+'XYZ,2026-01-05,2026-01-08,2,2026-01-04,US listing date,https://issuer.example/dividend\n')
    result=offline_data.build(p.parent,'2026-01-05')['portfolios']['fixture']
    assert result['snapshot']['actual']['cash']==0
    assert result['scheduled_dividends'][0]['ex_date']=='2026-01-05'
    assert (p/'data'/'dividends.csv').read_text()==legacy


@pytest.mark.parametrize('cutoff',['2026-01-06','2026-01-07'])
def test_baseline_chart_includes_purchase_after_last_cached_price(tmp_path,cutoff):
    p=source(tmp_path)
    (p/'paid_dividends.csv').write_text('TICKER,EX_DATE,PAY_DATE,AMOUNT\n')
    with (p/'transactions.csv').open('a') as f:
        f.write('B2,2026-01-06,BUY,XYZ,100,1,\n')
    result=offline_data.build(p.parent,cutoff)['portfolios']['fixture']
    assert {k:result['history'][-1][k] for k in ('DATE','MAIN','VOO','QQQ')}==dict(DATE=cutoff,MAIN=1100,VOO=1100,QQQ=1100)
    assert result['snapshot']['actual']['total_value']==1100


def test_provisional_amount_is_pending_only_until_payment_date(tmp_path):
    p=source(tmp_path)
    (p/'paid_dividends.csv').write_text('TICKER,EX_DATE,PAY_DATE,AMOUNT,AMOUNT_STATUS\nXYZ,2026-01-05,2026-01-08,2,provisional\n')
    result=offline_data.build(p.parent,'2026-01-05')['portfolios']['fixture']
    assert result['scheduled_dividends'][0]['amount_confirmed'] is False
    assert result['snapshot']['actual']['cash']==0
    with pytest.raises(ValueError,match='amount remains provisional'):
        offline_data.build(p.parent,'2026-01-08')


def test_closed_holding_receives_scheduled_payment_without_a_live_quote(tmp_path,monkeypatch):
    from datetime import datetime,timezone
    p=source(tmp_path)
    with (p/'transactions.csv').open('a') as f:
        f.write('S1,2026-01-05,SELL,XYZ,110,10,B1\n')
    (p/'paid_dividends.csv').write_text('TICKER,EX_DATE,PAY_DATE,AMOUNT\nXYZ,2026-01-05,2026-01-08,2\n')
    release=offline_data.build(p.parent,'2026-01-06')
    assert 'XYZ' not in release['portfolios']['fixture']['quotes']
    monkeypatch.setenv('PORTFOLIO_DATA_DIR',str(tmp_path/'active'))
    runtime.publish(release)
    def fetch(ticker,start,now):
        assert ticker in ('VOO','QQQ')
        return dict(events=[],quote=dict(value='100',date='2026-01-08',basis_date='2026-01-08',currency='USD'))
    assert runtime.refresh(fetch,datetime(2026,1,8,18,tzinfo=timezone.utc))['status']=='ok'
    s=runtime.read()['portfolios']['fixture']['snapshot']
    assert s['actual']['cash']==1120
    assert s['actual']['lots'][0]['status']=='CLOSED'
    assert s['actual']['lots'][0]['security_value']==1100
    assert s['decisions'][0]['actual']['distributions']==20
