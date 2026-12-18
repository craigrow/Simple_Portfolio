"""Presentation of prepared state. No ledger, history, or provider access."""
from copy import deepcopy
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import prepared_runtime as runtime
import split_notices


def selected(state, requested):
    portfolios=sorted(((pid,p['name']) for pid,p in state['portfolios'].items()),key=lambda item:(item[0]!='foolish_portfolio',item[0]))
    pid=requested if requested in state['portfolios'] else portfolios[0][0]
    return portfolios,pid,state['portfolios'][pid]


def context(state,requested,now=None):
    _,_,p=selected(state,requested)
    return dict(split_notices=split_notices.format_active(p['notices'].values(),now),
                split_notice_warning='',split_history=None,price_updates=p['snapshot']['price_updates'],
                refresh_warning=p['warning'])


def comparisons(p):
    """Compare compatible current/prior-session quotes on one share basis."""
    s=p['snapshot']; holdings=s['actual']['holdings']
    quotes=[p['quotes'][t] for t in runtime.BENCHMARKS]
    if len({q['date'] for q in quotes})!=1 or any('prior_close' not in q for q in quotes):return None,([],[],[],[])
    day=quotes[0]['date']
    if len({q.get('prior_date') for q in quotes})!=1 or day<=p['as_of']:return None,([],[],[],[])
    prior_day=quotes[0].get('prior_date')
    if not prior_day or prior_day>=day:return None,([],[],[],[])
    changes={}; movers=[]; prior_values={}; carried=[]; static=[]
    for h in holdings:
        ticker=h['ticker'];q=p['quotes'][ticker]
        if p['modes'].get(ticker)=='static':
            previous=h['current_value'];static.append(ticker)
        elif q['date']==prior_day:
            # This quote is already the previous session's close. Its own
            # prior_close is an earlier session and must not be used here.
            previous=h['current_value'];carried.append(ticker)
        elif q['date']==day and q.get('prior_date')==prior_day and 'prior_close' in q:
            previous=float(q['prior_close'])*float(h['shares'])
        else:
            return None,([],[],[],[])
        prior_values[ticker]=previous
        change=h['current_value']-previous
        movers.append(dict(TICKER=ticker,CHANGE=round(change,2),PCT=round(change/previous*100,2) if previous else 0))
    for key,account in [('portfolio',s['actual'])]+[(t.lower(),s['portfolio_benchmarks'][t]) for t in runtime.BENCHMARKS]:
        flows=account['cash_events'] if key=='portfolio' else account['events']
        paid=sum(e['amount'] for e in flows if e['type']=='DIVIDEND' and e['date']==day)
        if key=='portfolio':previous=sum(prior_values.values())+account['cash']-paid
        else:previous=float(p['quotes'][key.upper()]['prior_close'])*float(account['shares'])+account['cash']-paid
        change=account['total_value']-previous
        changes[key+'_change']=round(change,2)
        changes[key+'_pct']=round(change/previous*100,2) if previous else 0
    changes.update(vs_voo=round(changes['portfolio_change']-changes['voo_change'],2),vs_qqq=round(changes['portfolio_change']-changes['qqq_change'],2))
    notes=[]
    if carried:notes.append('Previous close retained; awaiting current quote: '+', '.join(sorted(carried))+'.')
    if static:notes.append('Static valuations held unchanged: '+', '.join(sorted(static))+'.')
    changes['note']=' '.join(notes)
    gains=sorted((m for m in movers if m['CHANGE']>0),key=lambda m:m['CHANGE'],reverse=True)[:5]
    losses=sorted((m for m in movers if m['CHANGE']<0),key=lambda m:m['CHANGE'])[:5]
    return changes,(gains,losses,sorted(gains,key=lambda m:m['PCT'],reverse=True),sorted(losses,key=lambda m:m['PCT']))


def latest_price_update(quotes):
    """Only accepted quotes count. A failed refresh also advances state.last_refresh."""
    latest = None
    for quote in quotes.values():
        try:
            stamp = datetime.fromisoformat(quote.get('received_at') or '')
        except (ValueError, TypeError):
            continue
        if stamp.tzinfo is not None and (latest is None or stamp > latest):
            latest = stamp
    if latest is not None:
        return latest.astimezone(ZoneInfo('America/New_York')).strftime('%Y-%m-%d %-I:%M %p ET')


def home(state,requested,decision_rows,holding_rows,now=None):
    now=now or datetime.now(timezone.utc)
    portfolios,pid,p=selected(state,requested)
    s=p['snapshot']; actual=s['actual'];voo=s['portfolio_benchmarks']['VOO'];qqq=s['portfolio_benchmarks']['QQQ']
    last=state.get('last_refresh')
    due=not last or (now-datetime.fromisoformat(last)).total_seconds()>900
    market,movers=comparisons(p)
    history=deepcopy(p['history'])
    if s['valuation_date']>p['as_of']:
        history.append(dict(DATE=s['valuation_date'],MAIN=actual['total_value'],VOO=voo['total_value'],QQQ=qqq['total_value']))
    result=dict(portfolios=portfolios,portfolio_id=pid,portfolio_name=p['name'],accounting=s,
                accounting_error=None,decisions=decision_rows(s),portfolio_summary=holding_rows(s),
                history=history,market_today=market,gainers=movers[0],losers=movers[1],pct_gainers=movers[2],pct_losers=movers[3],
                latest_quote_date=max(q['date'] for q in p['quotes'].values()),
                last_updated=latest_price_update(p['quotes']),needs_refresh=due,auto_refresh=due,
                portfolio=[],shadow_voo=[],shadow_qqq=[],columns=[],shadow_columns=[],
                portfolio_value=actual['total_value'],voo_value=voo['total_value'],qqq_value=qqq['total_value'],
                portfolio_invested=actual['cumulative_contributions'],voo_invested=voo['cumulative_contributions'],qqq_invested=qqq['cumulative_contributions'],
                portfolio_divs=sum(l['distributions'] for l in actual['lots']),
                voo_divs=sum(e['amount'] for e in voo['events'] if e['type']=='DIVIDEND'),
                qqq_divs=sum(e['amount'] for e in qqq['events'] if e['type']=='DIVIDEND'))
    return result


def stats(state,requested):
    portfolios,pid,p=selected(state,requested)
    wins=losses=ties=bases=0; buckets={}
    decisions=p['snapshot']['decisions']
    for d in decisions:
        actual=d['actual']['total_return_value'];benchmark=d['VOO']['total_return_value']
        wins+=actual>benchmark;losses+=actual<benchmark;ties+=actual==benchmark
        n=max(0,int(actual/d['original_investment'])-1)
        bases+=n
        if n:
            bucket=buckets.setdefault(n,dict(bases=n,count=0,tickers=[]));bucket['count']+=1
            if d['ticker'] not in bucket['tickers']:bucket['tickers'].append(d['ticker'])
    historical=p.get('historical_stats',{})
    dw=historical.get('daily_wins',0);dl=historical.get('daily_losses',0);dt=historical.get('daily_ties',0)
    result=dict(benchmark='VOO',batting_average=round(wins/(wins+losses),4) if wins+losses else None,
                daily_method='Changes in prepared portfolio value, including cash flows.',
                slugging_percentage=round(bases/len(decisions),4) if decisions else None,
                slugging_buckets=[buckets[n] for n in sorted(buckets)],
                daily_win_percentage=round(dw/(dw+dl),4) if dw+dl else None,
                counts=dict(transaction_wins=wins,transaction_losses=losses,transaction_ties=ties,
                            slugging_bases=bases,slugging_transactions=len(decisions),daily_wins=dw,daily_losses=dl,daily_ties=dt),
                integrity=dict(ok=True,message=None),pricing_note='Historical daily statistics through '+p['as_of']+'. Current decision returns use the latest received prices.')
    return dict(portfolios=portfolios,portfolio_id=pid,portfolio_name=p['name'],stats=result,stats_error=None)
