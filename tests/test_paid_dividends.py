import pandas as pd
import pytest
from portfolio_replay import MarketBook, replay, ReplayError


def snapshot(day, split=False):
    tx=pd.DataFrame([
        ['B1','2026-01-02','BUY','XYZ',100,10,''],
        ['S1','2026-01-08','SELL','XYZ',100,10,'B1'],
        ['B2','2026-01-09','BUY','XYZ',100,2,''],
    ],columns=['TRANSACTION_ID','DATE','ACTION','TICKER','PRICE','SHARES','LOT_ID'])
    prices=pd.DataFrame({'XYZ':[100]*4,'VOO':[100]*4,'QQQ':[100]*4},index=pd.to_datetime(['2026-01-02','2026-01-07','2026-01-09','2026-01-12']))
    dividends=pd.DataFrame([['XYZ','2026-01-07','2026-01-12',2],['VOO','2026-01-07','2026-01-12',1]],columns=['TICKER','EX_DATE','PAY_DATE','AMOUNT'])
    return replay(tx,MarketBook(prices,dividends=dividends),valuation_date=day)


def test_cash_only_on_payment_and_entitled_sold_lot_receives_distribution():
    before=snapshot('2026-01-09'); after=snapshot('2026-01-12')
    assert before['actual']['cash']==800
    assert after['actual']['cash']==820
    assert before['actual']['cumulative_contributions']==after['actual']['cumulative_contributions']==1000
    closed=next(d for d in after['decisions'] if d['lot_id']=='B1')
    opened=next(d for d in after['decisions'] if d['lot_id']=='B2')
    assert closed['actual']['distributions']==20
    assert closed['actual']['income_flows']==[['2026-01-12',20]]
    assert opened['actual']['distributions']==0
    assert after['portfolio_benchmarks']['VOO']['cash']==10
    assert before['portfolio_benchmarks']['VOO']['cash']==0


def test_payment_before_entitlement_rejected():
    with pytest.raises(ReplayError,match='precedes'):
        MarketBook(pd.DataFrame(),dividends=pd.DataFrame([['XYZ','2026-01-12','2026-01-07',2]],columns=['TICKER','EX_DATE','PAY_DATE','AMOUNT']))
