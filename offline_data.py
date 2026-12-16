"""Offline build/validation/publication CLI. Never called by Flask or refresh.

Example: python offline_data.py build --source /private/data --as-of 2026-12-15
         --output /private/releases/candidate.json
         python offline_data.py publish candidate.json --runtime /data/prepared
"""
import argparse
from copy import deepcopy
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import tempfile
import shutil
import pandas as pd
import portfolio_engine as engine
import portfolio_replay as replay
import prepared_runtime as runtime
import pricing_sources


def build(source, as_of):
    date.fromisoformat(as_of)
    portfolios, errors = {}, {}
    # Read a private copy so every output has one pinned input generation. No
    # SQLite audit copies are needed; explicit CSV source observations suffice.
    with tempfile.TemporaryDirectory(prefix='portfolio-build-') as temporary:
        for original in sorted(Path(source).glob('*/config.json')):
            pid = original.parent.name
            dest = Path(temporary)/pid
            shutil.copytree(original.parent,dest,ignore=shutil.ignore_patterns('*.sqlite3*','*.lock'))
            old_root = engine.PORTFOLIOS_DIR
            engine.PORTFOLIOS_DIR = temporary
            try:
                paths = engine.get_paths(pid)
                portfolios[pid] = build_portfolio(paths,as_of)
            except Exception as exc:
                errors[pid] = str(exc)
            finally:
                engine.PORTFOLIOS_DIR = old_root
    if errors:
        raise ValueError(json.dumps(errors,indent=2))
    release = dict(schema=1,portfolios=portfolios,release_id=runtime.digest(portfolios))
    runtime.validate_release(release)
    return release


def build_portfolio(paths,as_of):
    config = json.loads(Path(paths['config']).read_text())
    legacy = pricing_sources.read_frame(paths['dividends'])
    paid_path = Path(paths['root'])/'paid_dividends.csv'
    if not paid_path.exists():
        raise ValueError('Missing reviewed paid_dividends.csv (TICKER,EX_DATE,PAY_DATE,AMOUNT); an explicit empty file is required when there are no dividends.')
    paid = pd.read_csv(paid_path,dtype=str)
    if not {'TICKER','EX_DATE','PAY_DATE','AMOUNT'}.issubset(paid.columns):
        raise ValueError('Paid dividend source requires explicit ex and payment dates')
    # Do not silently drop existing cached events during migration.
    reviewed = {(r.TICKER,r.EX_DATE) for r in paid.itertuples()}
    missing = [(str(r.TICKER),str(r.DATE)) for r in legacy.itertuples()
               if str(r.DATE)<=as_of and (str(r.TICKER),str(r.DATE)) not in reviewed]
    if missing:
        raise ValueError(f'{len(missing)} dividend ex-date records lack reviewed payment evidence; first: {missing[:3]}')
    paths = {**paths,'dividends':str(paid_path)}
    snapshot = replay.build_snapshot(paths,as_of)
    history = [r for r in replay.build_history(paths) if r['DATE']<=as_of]
    if any(r[k] is None for r in history for k in ('MAIN','VOO','QQQ')):
        raise ValueError('Historical valuations have unavailable prices; reconcile offline before publishing')
    book = pricing_sources.load_book(paths)
    tickers = {lot['ticker'] for lot in snapshot['actual']['lots']} | set(runtime.BENCHMARKS)
    quotes = {}
    for ticker in sorted(tickers):
        result = book.resolve(ticker,date.fromisoformat(as_of))
        if result.value is None:
            raise ValueError('Missing baseline price: '+ticker)
        quotes[ticker] = dict(value=str(result.value),date=result.effective_date.isoformat(),basis_date=as_of,
                              currency='USD',source=result.source,kind=result.kind,received_at=result.received_at)
    events = [dict(type='split',ticker=r.TICKER,date=str(r.DATE),ratio=str(r.RATIO))
              for r in pricing_sources.read_frame(paths['splits']).itertuples() if str(r.DATE)<=as_of]
    events += [dict(type='dividend',ticker=r.TICKER,date=r.PAY_DATE,ex_date=r.EX_DATE,amount=r.AMOUNT)
               for r in paid.itertuples() if r.PAY_DATE<=as_of]
    pending = [dict(type='dividend',ticker=r.TICKER,date=r.PAY_DATE,ex_date=r.EX_DATE,amount=r.AMOUNT)
               for r in paid.itertuples() if r.PAY_DATE>as_of]
    inputs = {k:hashlib.sha256(Path(v).read_bytes()).hexdigest() for k,v in paths.items()
              if Path(v).is_file() and k not in {'accounting_snapshot','daily_values','split_notices','split_attempts','last_updated'}}
    package = dict(name=config.get('name',Path(paths['root']).name),as_of=as_of,snapshot=snapshot,
                   history=history,quotes=quotes,modes=book.modes,incorporated_events=events,
                   scheduled_dividends=pending,source_hashes=inputs,historical_stats=historical_stats(history))
    return package


def historical_stats(history):
    wins=losses=ties=0
    for before,after in zip(history,history[1:]):
        if not before['MAIN'] or not before['VOO']:
            continue
        actual=after['MAIN']/before['MAIN']; benchmark=after['VOO']/before['VOO']
        wins+=actual>benchmark;losses+=actual<benchmark;ties+=actual==benchmark
    return dict(daily_wins=wins,daily_losses=losses,daily_ties=ties,
                daily_win_percentage=round(wins/(wins+losses),4) if wins+losses else None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command',required=True)
    command = sub.add_parser('build')
    command.add_argument('--source',required=True)
    command.add_argument('--as-of',required=True)
    command.add_argument('--output',required=True)
    for action in ('validate','publish'):
        command = sub.add_parser(action)
        command.add_argument('release')
        if action=='publish':
            command.add_argument('--runtime',required=True)
    args = parser.parse_args()
    if args.command=='build':
        release = build(args.source,args.as_of)
        # Existing candidates are immutable; select a new output name.
        with Path(args.output).open('x') as out:
            out.write(runtime.canonical(release)+'\n')
    else:
        release = json.loads(Path(args.release).read_text())
        runtime.validate_release(release)
        if args.command=='publish':
            os.environ['PORTFOLIO_DATA_DIR'] = args.runtime
            runtime.publish(release)
    print('Validated release '+release['release_id'])


if __name__=='__main__':
    main()
