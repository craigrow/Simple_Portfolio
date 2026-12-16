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
