"""Small split reminder journal; no prices, provider calls, or historical audit.

Discovery is staged with refresh inputs. Application is acknowledged only after
accounting succeeds; a failed refresh can retain pending discoveries for retry.
The caller holds the portfolio data lock while writing.
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path

from split_history import atomic_text

DURATION = timedelta(hours=72)


def journal_path(paths):
    return Path(paths.get('split_notices') or Path(paths['data_dir']) / 'split_notices.json')


def read(paths):
    path = journal_path(paths)
    if not path.exists():
        return {}
    # Corruption is not an empty journal: silently resetting would restart timers.
    value = json.loads(path.read_text())
    if value.get('version') != 1 or not isinstance(value.get('events'), dict):
        raise ValueError('Invalid split reminder journal')
    return value['events']


def write(paths, events):
    atomic_text(journal_path(paths), json.dumps({'version': 1, 'events': events}, sort_keys=True))


def identities(frame):
    """Ratios are revisions of an event, not distinct event identities."""
    result = {}
    for row in frame.itertuples():
        day = date.fromisoformat(str(row.DATE))
        ratio = Decimal(str(row.RATIO))
        if not ratio.is_finite() or ratio <= 0 or ratio == 1:
            raise ValueError('Invalid split ratio')
        key = json.dumps([str(row.TICKER), day.isoformat()], separators=(',', ':'))
        if key in result and Decimal(result[key]['ratio']) != ratio:
            raise ValueError('Conflicting split ratio')
        result[key] = {'ticker': str(row.TICKER), 'date': day.isoformat(), 'ratio': str(ratio)}
    return result


def discover(paths, before, after):
    """Existing baseline events are not new notices, even on first deployment."""
    old, current = identities(before), identities(after)
    events = read(paths)
    for key, event in current.items():
        previous = events.get(key) or old.get(key)
        if previous and Decimal(previous['ratio']) != Decimal(event['ratio']):
            raise ValueError('Split ratio changed; offline review required')
        if key not in old and key not in events:
            events[key] = {**event, 'recorded_at': None}
    if events:
        write(paths, events)


def acknowledge(paths, splits, applied_through, now=None):
    """Acknowledge only events included in a successfully built valuation."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError('An aware recording timestamp is required')
    applied_through = date.fromisoformat(str(applied_through))
    events = read(paths)
    current = identities(splits)
    changed = False
    for key, event in events.items():
        if (event['recorded_at'] is None and key in current
                and Decimal(event['ratio']) == Decimal(current[key]['ratio'])
                and event['date'] <= str(applied_through)):
            event['recorded_at'] = now.astimezone(timezone.utc).isoformat()
            changed = True
    if changed:
        write(paths, events)


def active(paths, now=None):
    return format_active(read(paths).values(), now)


def format_active(events, now=None):
    now = now or datetime.now(timezone.utc)
    notices = []
    for event in events:
        if not event['recorded_at']:
            continue
        recorded = datetime.fromisoformat(event['recorded_at'])
        expires = recorded + DURATION
        if recorded <= now < expires:
            ratio = Fraction(Decimal(event['ratio'])).limit_denominator(1000000)
            day = date.fromisoformat(event['date'])
            label = f'{day:%B} {day.day}, {day.year}'
            notices.append({**event, 'expires_at': expires.isoformat(),
                            'remaining_ms': int((expires - now).total_seconds() * 1000),
                            'message': f"{event['ticker']} split {ratio.numerator} for {ratio.denominator} on {label}"})
    return sorted(notices, key=lambda n: (n['recorded_at'], n['ticker']), reverse=True)
