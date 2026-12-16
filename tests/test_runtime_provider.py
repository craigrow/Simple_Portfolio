from datetime import date
import pandas as pd
import pytest
import runtime_provider
from test_prepared_runtime import NOW


class Instrument:
    def history(self,**kwargs):
        assert kwargs['auto_adjust'] is False
        assert kwargs['actions'] is True
        assert kwargs['start']=='2025-12-29'
        return pd.DataFrame({'Close':[25,25],'Stock Splits':[0,4],'Dividends':[0,2]},index=pd.to_datetime(['2026-01-05','2026-01-06']))
    def get_history_metadata(self):return {'currency':'USD'}
    def get_calendar(self):return {'Ex-Dividend Date':date(2026,1,6),'Dividend Date':date(2026,1,8)}


def test_provider_uses_bounded_actions_and_explicit_payment(monkeypatch):
    monkeypatch.setattr(runtime_provider.yf,'Ticker',lambda t:Instrument())
    r=runtime_provider.fetch_current('XYZ','2026-01-05',NOW)
    assert r['quote']['value']=='25.0'
    assert r['quote']['prior_close']=='25.0'
    assert r['payment']['date']=='2026-01-08'
    assert r['pending_dividends'][0]['ex_date']=='2026-01-06'
    assert r['events']==[dict(type='split',ticker='XYZ',date='2026-01-06',ratio='4.0')]


def test_missing_calendar_never_infers_payment_date(monkeypatch):
    i=Instrument();i.get_calendar=lambda:{}
    monkeypatch.setattr(runtime_provider.yf,'Ticker',lambda t:i)
    r=runtime_provider.fetch_current('XYZ','2026-01-05',NOW)
    assert r['payment'] is None
    assert r['pending_dividends']
