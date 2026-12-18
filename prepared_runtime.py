"""Runtime for validated releases: current quotes, splits and paid dividends only.

One atomically replaced state file is the commit boundary for all portfolios,
quotes, event deduplication and notices. Historical data is read-only. This
module never imports provider history/replay/audit adapters.
"""
from collections import defaultdict
from contextlib import contextmanager
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from decimal import Decimal, ROUND_HALF_UP
from functools import lru_cache
import fcntl
import hashlib
import json
import os
from pathlib import Path
import tempfile

from portfolio_replay import _xirr  # pure cash-flow calculation, no replay

BENCHMARKS = ('VOO', 'QQQ')
SCHEMA = 1


def enabled():
    return bool(os.environ.get('PORTFOLIO_DATA_DIR'))


def root():
    return Path(os.environ['PORTFOLIO_DATA_DIR'])


def number(value):
    result = Decimal(str(value))
    if not result.is_finite():
        raise ValueError('Non-finite value')
    return result


def money(value):
    return float(number(value).quantize(Decimal('.01'), rounding=ROUND_HALF_UP))


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


@contextmanager
def lock():
    root().mkdir(parents=True, exist_ok=True)
    with (root() / '.runtime.lock').open('a') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


def atomic_write(path, value):
    path = Path(path)
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            stream.write(canonical(value))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


@lru_cache(maxsize=2)
def _read(path, stamp, size):
    return json.loads(Path(path).read_text())


def read():
    path = root() / 'active.json'
    stat = path.stat()
    state = _read(str(path), stat.st_mtime_ns, stat.st_size)
    if state['schema'] != SCHEMA:
        raise ValueError('Unsupported runtime schema')
    return state


def save(state):
    atomic_write(root() / 'active.json', state)
    _read.cache_clear()


def event_key(event):
    # Ratio/amount are revisions of the same economic event, not new events.
    return canonical([event['type'], event['ticker'],
                      event['date'] if event['type'] == 'split' else event['ex_date']])


def validate_event(event):
    if event['ticker'] != event['ticker'].strip():
        raise ValueError('Invalid event ticker')
    if event['type'] not in {'split', 'dividend'} or not event['ticker']:
        raise ValueError('Unsupported event')
    date.fromisoformat(event['date'])
    if event['type'] == 'split':
        ratio = number(event['ratio'])
        if ratio <= 0 or ratio == 1:
            raise ValueError('Invalid split ratio')
    else:
        if date.fromisoformat(event['ex_date']) > date.fromisoformat(event['date']):
            raise ValueError('Payment precedes entitlement')
        if number(event['amount']) <= 0:
            raise ValueError('Invalid paid dividend')


def event_terms(event):
    return (event['type'], event['ticker'], event['date'],
            str(number(event['ratio'] if event['type'] == 'split' else event['amount']).normalize()),
            event.get('ex_date'))


def shares_at(package, ticker, shares, bought, through):
    value = number(shares)
    for event in package['incorporated_events'] + list(package['events'].values()):
        if event['type'] == 'split' and event['ticker'] == ticker and bought < event['date'] <= through:
            value *= number(event['ratio'])
    return value


def apply_split(package, event):
    ticker, day, ratio = event['ticker'], event['date'], number(event['ratio'])
    snapshot = package['snapshot']
    for lot in snapshot['actual']['lots']:
        if lot['ticker'] == ticker and lot['status'] == 'OPEN' and lot['buy_date'] < day:
            lot['current_shares'] = float(number(lot['current_shares']) * ratio)
    if ticker in BENCHMARKS:
        benchmark = snapshot['portfolio_benchmarks'][ticker]
        benchmark['shares'] = float(number(benchmark['shares']) * ratio)
        for decision in snapshot['decisions']:
            if decision['status'] == 'OPEN' and decision['buy_date'] < day:
                leg = decision[ticker]
                leg['current_shares'] = float(number(leg['current_shares']) * ratio)
    quote = package['quotes'].get(ticker)
    if quote and quote['basis_date'] < day:
        quote['value'] = str(number(quote['value']) / ratio)
        if 'prior_close' in quote:
            quote['prior_close'] = str(number(quote['prior_close']) / ratio)
        quote['basis_date'] = day
    # Previously calculated portfolio totals and historical prices never change.


def apply_dividend(package, event):
    snapshot = package['snapshot']
    ticker, ex, paid, per_share = event['ticker'], event['ex_date'], event['date'], number(event['amount'])
    actual = snapshot['actual']
    decision_by_lot = {d['lot_id']: d for d in snapshot['decisions']}
    for lot in actual['lots']:
        if (lot['ticker'] != ticker or lot['buy_date'] >= ex
                or (lot['sell_date'] and lot['sell_date'] < ex)):
            continue
        amount = money(shares_at(package, ticker, lot['original_shares'], lot['buy_date'], ex) * per_share)
        actual['cash'] = money(number(actual['cash']) + number(amount))
        lot['distributions'] = money(number(lot['distributions']) + number(amount))
        actual['cash_events'].append({'event_id':event_key(event)+':'+lot['lot_id'], 'date':paid,
                                     'type':'DIVIDEND', 'amount':amount, 'lot_id':lot['lot_id']})
        decision_by_lot[lot['lot_id']]['actual']['income_flows'].append([paid, amount])
    if ticker in BENCHMARKS:
        benchmark = snapshot['portfolio_benchmarks'][ticker]
        shares = sum((shares_at(package, ticker, lot['shares'], lot['date'], ex)
                      for lot in benchmark['lots'] if lot['date'] < ex), Decimal(0))
        amount = money(shares * per_share)
        benchmark['cash'] = money(number(benchmark['cash']) + number(amount))
        benchmark['events'].append({'event_id':event_key(event), 'date':paid, 'type':'DIVIDEND', 'amount':amount})
        for decision in snapshot['decisions']:
            if decision['buy_date'] < ex and (decision['status'] == 'OPEN' or decision['terminal_date'] >= ex):
                leg = decision[ticker]
                units = shares_at(package, ticker, leg['starting_shares'], decision['buy_date'], ex)
                leg['income_flows'].append([paid, money(units * per_share)])


def apply_event(package, event, now):
    validate_event(event)
    key = event_key(event)
    existing = {event_key(e): e for e in package['incorporated_events']}
    previous = package['events'].get(key) or existing.get(key)
    if previous:
        if event_terms(previous) != event_terms(event):
            raise ValueError('Event revision requires offline review: ' + key)
        return
    if event['date'] > now.astimezone(ZoneInfo('America/New_York')).date().isoformat():
        return  # An announcement is not an applied event.
    if event['date'] <= package['as_of']:
        raise ValueError('Previously unrecorded historical event requires offline review: ' + key)
    # Prevent a late split from changing the entitlement of a dividend already posted.
    if event['type'] == 'split' and any(e['ticker'] == event['ticker'] and
            e['type'] == 'dividend' and e['ex_date'] >= event['date'] for e in package['events'].values()):
        raise ValueError('Late split overlaps a posted dividend; offline review required')
    if event['type'] == 'split':
        apply_split(package, event)
        package['notices'].setdefault(key, {**event, 'recorded_at':now.isoformat()})
    else:
        apply_dividend(package, event)
    package['events'][key] = deepcopy(event)


def return_leg(leg, investment, buy_date, terminal_date, value):
    distributions = sum((number(v) for _, v in leg['income_flows']), Decimal(0))
    leg.update(security_value=money(value), distributions=money(distributions),
               total_return_value=money(number(value)+distributions),
               gain_loss=money(number(value)+distributions-number(investment)))
    flows = [(date.fromisoformat(buy_date), -number(investment))]
    flows += [(date.fromisoformat(d), number(v)) for d,v in leg['income_flows']]
    flows.append((date.fromisoformat(terminal_date), number(value)))
    leg['xirr'] = _xirr(flows)


def value(package, through):
    """Revalue open positions only. No historical ledger replay or price lookup."""
    snapshot = package['snapshot']
    actual = snapshot['actual']
    holdings = defaultdict(lambda:dict(shares=0, cost_basis=0, current_value=0, distributions=0))
    lots = {lot['lot_id']: lot for lot in actual['lots']}
    total = Decimal(0)
    for lot in lots.values():
        if lot['status'] == 'OPEN':
            quote = package['quotes'][lot['ticker']]
            v = money(number(lot['current_shares'])*number(quote['value']))
            lot['cost_per_share'] = float(number(lot['original_investment'])/number(lot['current_shares']))
            lot['security_value'] = v
            lot['price_date'] = quote['date']
            total += number(v)
            h = holdings[lot['ticker']]
            for key, x in [('shares',lot['current_shares']),('cost_basis',lot['original_investment']),
                           ('current_value',v),('distributions',lot['distributions'])]:
                h[key] = float(number(h[key])+number(x))
        lot['total_return_value'] = money(number(lot['security_value'])+number(lot['distributions']))
        lot['gain_loss'] = money(number(lot['total_return_value'])-number(lot['original_investment']))
    actual['security_value'] = money(total)
    actual['total_value'] = money(total+number(actual['cash']))
    actual['gain_loss'] = money(number(actual['total_value'])-number(actual['cumulative_contributions']))
    actual['holdings'] = [dict(ticker=t, **h, gain_loss=money(number(h['current_value'])+number(h['distributions'])-number(h['cost_basis']))) for t,h in sorted(holdings.items())]
    contributions = [(date.fromisoformat(e['date']), -number(e['amount'])) for e in actual['cash_events'] if e['type']=='EXTERNAL_CONTRIBUTION']
    for account in [actual]+list(snapshot['portfolio_benchmarks'].values()):
        if account is not actual:
            quote = package['quotes'][account['ticker']]
            account['price'], account['price_date'] = float(number(quote['value'])), quote['date']
            account['security_value'] = money(number(account['shares'])*number(quote['value']))
            account['total_value'] = money(number(account['security_value'])+number(account['cash']))
            account['gain_loss'] = money(number(account['total_value'])-number(account['cumulative_contributions']))
        account['xirr'] = _xirr(contributions+[(date.fromisoformat(through),number(account['total_value']))])
    for decision in snapshot['decisions']:
        lot = lots[decision['lot_id']]
        end = through if decision['status']=='OPEN' else decision['terminal_date']
        return_leg(decision['actual'], decision['original_investment'], decision['buy_date'], end, lot['security_value'])
        for ticker in BENCHMARKS:
            leg = decision[ticker]
            v = money(number(leg['current_shares'])*number(package['quotes'][ticker]['value'])) if decision['status']=='OPEN' else leg['security_value']
            return_leg(leg, decision['original_investment'],decision['buy_date'],end,v)
        decision['terminal_date'] = end
        decision['vs_voo'] = money(number(decision['actual']['total_return_value'])-number(decision['VOO']['total_return_value']))
        decision['vs_qqq'] = money(number(decision['actual']['total_return_value'])-number(decision['QQQ']['total_return_value']))
    snapshot['valuation_date'] = through
    snapshot['price_updates'] = [dict(ticker=t, value=float(number(q['value'])), effective_date=q['date'],
                                     source=q.get('source','prepared'),kind=q.get('kind','close'),
                                     received_at=q.get('received_at'),recorded_at=None,carried_forward=q['date']<through, status='Static' if package['modes'].get(t)=='static' else ('Carried' if q['date']<through else 'Current'))
                                 for t,q in sorted(package['quotes'].items())]


def fresh_package(base):
    package = deepcopy(base)
    package.update(events={}, notices={}, warning='', last_checked=None, pending_dividends={}, payments={})
    for event in package.get('scheduled_dividends',[]):
        key = canonical([event['ticker'],event['ex_date']])
        package['pending_dividends'][key] = deepcopy(event)
        package['payments'][key] = event['date']
    return package


def validate_release(release):
    if release['schema'] != SCHEMA or digest(release['portfolios']) != release['release_id']:
        raise ValueError('Release checksum/schema mismatch')
    if not release['portfolios']:
        raise ValueError('No prepared portfolios')
    for package in release['portfolios'].values():
        cutoff = date.fromisoformat(package['as_of'])
        snapshot = package['snapshot']
        if snapshot['valuation_date'] != package['as_of']:
            raise ValueError('Baseline cutoff does not match valuation')
        seen = set()
        for event in package['incorporated_events']:
            validate_event(event)
            key = event_key(event)
            if key in seen or event['date'] > package['as_of']:
                raise ValueError('Duplicate or future incorporated event')
            seen.add(key)
        for event in package.get('scheduled_dividends',[]):
            validate_event(event)
            if event['type']!='dividend' or event['date']<=package['as_of']:
                raise ValueError('Invalid scheduled dividend')
        for ticker, quote in package['quotes'].items():
            if (number(quote['value'])<=0 or quote['currency']!='USD'
                    or date.fromisoformat(quote['date'])>cutoff or quote['basis_date']!=package['as_of']):
                raise ValueError('Invalid baseline quote: '+ticker)
        actual = snapshot['actual']
        if number(actual['cash']) < 0:
            raise ValueError('Negative baseline cash')
        lots = actual['lots']
        if len({l['lot_id'] for l in lots}) != len(lots):
            raise ValueError('Duplicate lot identity')
        if {d['lot_id'] for d in snapshot['decisions']} != {l['lot_id'] for l in lots} or len(snapshot['decisions'])!=len(lots):
            raise ValueError('Decision lots do not match holdings')
        for row in package['history']:
            if row['DATE']>package['as_of']:
                raise ValueError('History after baseline cutoff')
            for column in ('MAIN','VOO','QQQ'):
                number(row[column])
        probe = fresh_package(package)
        value(probe, package['as_of'])
        accounts = [(actual,probe['snapshot']['actual'])]
        accounts += [(snapshot['portfolio_benchmarks'][t],probe['snapshot']['portfolio_benchmarks'][t]) for t in BENCHMARKS]
        for original, calculated in accounts:
            if number(original['cumulative_contributions'])!=number(actual['cumulative_contributions']):
                raise ValueError('Benchmark contributions do not reconcile')
            for field in ('cash','security_value','total_value','gain_loss'):
                if abs(number(calculated[field])-number(original[field]))>Decimal('.01'):
                    raise ValueError('Prepared positions do not reconcile: '+field)
        for original, calculated in zip(snapshot['decisions'],probe['snapshot']['decisions']):
            for leg in ('actual','VOO','QQQ'):
                for field in ('security_value','distributions','total_return_value'):
                    if abs(number(calculated[leg][field])-number(original[leg][field]))>Decimal('.01'):
                        raise ValueError('Prepared decision does not reconcile')


def publish(release, now=None):
    now = now or datetime.now(timezone.utc)
    validate_release(release)
    with lock():
        try:
            previous = read()
        except FileNotFoundError:
            previous = None
        state = {'schema':SCHEMA,'release_id':release['release_id'],'portfolios':{}}
        for pid, base in release['portfolios'].items():
            package = fresh_package(base)
            if previous and pid in previous['portfolios']:
                old = previous['portfolios'][pid]
                # All old incorporated events after this baseline matter during rollback too.
                events = old['incorporated_events'] + list(old['events'].values())
                included = {event_key(e):e for e in base['incorporated_events']}
                for event in sorted(events, key=lambda e:(e['date'], e['type']!='split')):
                    if event_key(event) in included:
                        if event_terms(event)!=event_terms(included[event_key(event)]):
                            # A reviewed offline correction owns the new baseline.
                            continue
                    else:
                        apply_event(package,event,now)
                package['notices'] = deepcopy(old['notices'])
                for key, notice in package['notices'].items():
                    if key in included:
                        package['notices'][key] = dict(included[key],recorded_at=notice['recorded_at'])
                package['pending_dividends'] = deepcopy(old.get('pending_dividends',{})) | package['pending_dividends']
                package['payments'] = deepcopy(old.get('payments',{})) | package['payments']
                # Retain newer quotes on publication; normalize their basis through
                # any newly incorporated split before valuing the new positions.
                for ticker, old_quote in old['quotes'].items():
                    if ticker not in package['quotes'] or old_quote['date'] <= package['quotes'][ticker]['date']:
                        continue
                    quote = deepcopy(old_quote)
                    for event in package['incorporated_events'] + list(package['events'].values()):
                        if event['type']=='split' and event['ticker']==ticker and quote['basis_date'] < event['date']:
                            quote['value'] = str(number(quote['value']) / number(event['ratio']))
                            if 'prior_close' in quote:
                                quote['prior_close'] = str(number(quote['prior_close']) / number(event['ratio']))
                    quote['basis_date'] = max(quote['basis_date'],package['as_of'])
                    package['quotes'][ticker] = quote
                package['last_checked'] = old['last_checked']
                package['refreshed_at'] = old.get('refreshed_at')
            value(package, max([package['as_of']]+[e['date'] for e in package['events'].values()]+[q['date'] for q in package['quotes'].values()]))
            state['portfolios'][pid] = package
        if previous:
            atomic_write(root()/'previous.json', previous)
        save(state)
    return state['release_id']


def refresh(fetch=None, now=None):
    fixed_time = now
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(ZoneInfo('America/New_York')).date()
    if fetch is None:
        from runtime_provider import fetch_current
        fetch = fetch_current
    with lock():
        state = deepcopy(read())
        requests = {}
        for package in state['portfolios'].values():
            for ticker in package['quotes']:
                if package['modes'].get(ticker) == 'static':
                    continue
                start = package['last_checked'] or package['as_of']
                requests[ticker] = min(requests.get(ticker,start), start)
        # Bound the catch-up window. Older gaps require the offline pipeline.
        responses = {}
        for ticker, start in requests.items():
            try:
                if (today-date.fromisoformat(start)).days > 45:
                    raise ValueError('More than 45 days since event check; offline update required')
                responses[ticker] = fetch(ticker, start, now)
            except Exception as exc:
                responses[ticker] = {'error':str(exc)}
        results = {}
        for pid, original in state['portfolios'].items():
            package = deepcopy(original)
            try:
                events = []
                # Reviewed offline payment terms own baseline events. A bounded
                # provider overlap is for discovering new events, not replacing
                # published history with another source's rounding/calendar.
                reviewed_dividends = {
                    canonical([e['ticker'],e['ex_date']])
                    for e in package['incorporated_events'] + package.get('scheduled_dividends',[])
                    if e['type']=='dividend'
                }
                for ticker in package['quotes']:
                    if package['modes'].get(ticker)=='static':
                        continue
                    response = responses[ticker]
                    if response.get('error'):
                        raise ValueError(ticker+': '+response['error'])
                    incoming = response.get('events', [])
                    if any(e['ticker'] != ticker for e in incoming):
                        raise ValueError('Action ticker mismatch')
                    incoming = [e for e in incoming if e['type']!='dividend'
                                or canonical([ticker,e['ex_date']]) not in reviewed_dividends]
                    events += incoming
                    for event in incoming:
                        validate_event(event)
                        if event['type']=='dividend' and event['date']>today.isoformat():
                            key = canonical([ticker,event['ex_date']])
                            package['pending_dividends'][key] = deepcopy(event)
                            package['payments'][key] = event['date']
                    # Keep scheduled/unknown dividends until explicit payment evidence arrives.
                    payment = response.get('payment')
                    if payment:
                        date.fromisoformat(payment['date'])
                        date.fromisoformat(payment['ex_date'])
                        key = canonical([ticker,payment['ex_date']])
                        if key not in reviewed_dividends:
                            package['payments'][key] = payment['date']
                    for dividend in response.get('pending_dividends', []):
                        if dividend['ticker'] != ticker or number(dividend['amount']) <= 0:
                            raise ValueError('Invalid pending dividend')
                        key = canonical([ticker,dividend['ex_date']])
                        if key in reviewed_dividends:
                            continue
                        old = package['pending_dividends'].get(key)
                        if old and number(old['amount']) != number(dividend['amount']):
                            raise ValueError('Dividend amount revision requires offline review')
                        package['pending_dividends'][key] = dict(dividend)
                        if old and old.get('amount_confirmed') is False:
                            package['pending_dividends'][key]['amount_confirmed'] = False
                for key, dividend in package['pending_dividends'].items():
                    paid = package['payments'].get(key)
                    if paid and dividend.get('amount_confirmed') is not False:
                        events.append(dict(dividend,date=paid))
                for event in sorted(events,key=lambda e:(e['date'],e['type']!='split')):
                    apply_event(package,event,now)
                for ticker, response in responses.items():
                    if ticker not in package['quotes'] or package['modes'].get(ticker)=='static':
                        continue
                    quote = response['quote']
                    if (number(quote['value'])<=0 or quote['currency']!='USD'
                            or quote['date']>today.isoformat()
                            or quote['basis_date'] != quote['date']):
                        raise ValueError('Invalid current quote: '+ticker)
                    date.fromisoformat(quote['date'])
                    previous = package['quotes'][ticker]
                    if quote['date'] >= previous['date'] and quote['basis_date'] >= previous['basis_date']:
                        package['quotes'][ticker] = quote
                value(package, today.isoformat())
                warnings = sorted({w for t in package['quotes'] if t in responses for w in responses[t].get('warnings',[])})
                applied = {event_key(e):e for e in package['incorporated_events']} | package['events']
                for key, dividend in list(package['pending_dividends'].items()):
                    if event_key(dividend) in applied:
                        del package['pending_dividends'][key]
                    elif not package['payments'].get(key):
                        warnings.append(dividend['ticker']+': dividend payment date unavailable; cash not credited.')
                    elif (dividend.get('amount_confirmed') is False
                          and package['payments'][key]<=today.isoformat()):
                        warnings.append(dividend['ticker']+': dividend amount awaiting offline confirmation; cash not credited.')
                for ticker, quote in package['quotes'].items():
                    if package['modes'].get(ticker) != 'static' and (today-date.fromisoformat(quote['date'])).days > 7:
                        warnings.append(ticker+': retained quote from '+quote['date']+'.')
                package['warning'] = ' '.join(sorted(set(warnings)))
                package['last_checked'] = today.isoformat()
                # Only committed valuations advance the portfolio's refresh time.
                package['refreshed_at'] = (fixed_time or datetime.now(timezone.utc)).isoformat()
                state['portfolios'][pid] = package
                results[pid] = {'status':'incomplete' if warnings else 'ok', 'usable':True, 'message':package['warning']}
            except Exception as exc:
                # No partially applied split/dividend/quote escapes this candidate.
                original['warning'] = 'Retained previous valuation. '+str(exc)
                results[pid] = {'status':'error','message':original['warning']}
        state['last_refresh'] = now.isoformat()
        save(state)
        status = 'error' if any(r['status']=='error' for r in results.values()) else ('incomplete' if any(r['status']=='incomplete' for r in results.values()) else 'ok')
        return {'status':status,'results':results,'release_id':state['release_id']}
