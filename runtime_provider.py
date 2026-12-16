"""Bounded Yahoo quote/action adapter; never supplies inferred payment dates.

The response carries unresolved ex-date records as pending events. Only a matching
explicit calendar payment date can turn one into a payable dividend. Unresolved
payments remain visible to the operator and survive provider calendar changes.
"""
from datetime import date, timedelta
from zoneinfo import ZoneInfo
import math
import yfinance as yf


def fetch_current(ticker, start, now):
    today = now.astimezone(ZoneInfo('America/New_York')).date()
    # Small overlap catches weekend/holiday closes and repeat events safely.
    begin = date.fromisoformat(start) - timedelta(days=7)
    instrument = yf.Ticker(ticker)
    frame = instrument.history(start=begin.isoformat(), end=(today+timedelta(days=1)).isoformat(),
                               auto_adjust=False, back_adjust=False, actions=True, raise_errors=True)
    if frame.empty or not {'Close', 'Stock Splits', 'Dividends'}.issubset(frame.columns):
        raise ValueError('Current quote/action coverage unavailable')
    frame = frame[frame.index.date <= today]
    closes = frame['Close'].dropna()
    if closes.empty:
        raise ValueError('No current quote')
    metadata = instrument.get_history_metadata()
    if metadata.get('currency') != 'USD':
        raise ValueError('Unsupported or unknown quote currency')
    events, pending = [], []
    # Yahoo daily Close is split-adjusted retrospectively. Only use the latest
    # quote and a prior close normalized to that same basis; never export history.
    for stamp, row in frame.iterrows():
        day = stamp.date().isoformat()
        split = float(row['Stock Splits'])
        dividend = float(row['Dividends'])
        if not math.isfinite(split) or not math.isfinite(dividend):
            raise ValueError('Malformed corporate action response')
        if split:
            events.append(dict(type='split',ticker=ticker,date=day,ratio=str(split)))
        if dividend:
            pending.append(dict(type='dividend',ticker=ticker,ex_date=day,amount=str(dividend)))
    # Restore the amount to the units outstanding on the ex-date. Yahoo's
    # action series is retrospectively split-adjusted, like daily Close.
    for dividend in pending:
        factor = 1.0
        for event in events:
            if event['date'] > dividend['ex_date']:
                factor *= float(event['ratio'])
        dividend['amount'] = str(float(dividend['amount']) * factor)
    # Calendar coverage is optional; absence never means the dividend was paid.
    try:
        calendar = instrument.get_calendar() or {}
    except Exception:
        calendar = {}
    ex, paid = calendar.get('Ex-Dividend Date'), calendar.get('Dividend Date')
    payment = None
    if isinstance(ex, date) and isinstance(paid, date) and paid >= ex:
        payment = {'ex_date':ex.isoformat(),'date':paid.isoformat()}
    stamp, close = closes.index[-1], float(closes.iloc[-1])
    if not math.isfinite(close) or close <= 0:
        raise ValueError('Invalid current quote')
    quote_day = stamp.date().isoformat()
    quote = dict(value=str(close),date=quote_day,basis_date=quote_day,currency='USD',
                 source='api',kind='intraday' if quote_day==today.isoformat() else 'close',
                 received_at=now.isoformat())
    if len(closes)>1:
        quote['prior_close'] = str(float(closes.iloc[-2]))
        quote['prior_date'] = closes.index[-2].date().isoformat()
    return dict(quote=quote,events=events,pending_dividends=pending,payment=payment)
