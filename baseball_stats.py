"""Slugging for both prepared portfolios and local accounting reports."""
from collections import Counter, defaultdict
from decimal import Decimal


def add_decision_slugging(stats, decisions):
    add_slugging(stats, (
        (d["ticker"], d["original_investment"], d["actual"]["total_return_value"])
        for d in decisions
    ))


def add_slugging(stats, picks):
    """Score each purchase once, including zero-base picks in the denominator."""
    counts = defaultdict(Counter)
    bases = transactions = 0
    for ticker, invested, total in picks:
        transactions += 1
        # Keep exact multiples at the boundary even for decimal dollar amounts.
        cost, value = Decimal(str(invested)), Decimal(str(total))
        if cost <= 0 or value <= cost:
            continue
        multiple = int(value // cost)
        bases += multiple
        counts[multiple][ticker] += 1

    stats["slugging_percentage"] = round(bases / transactions, 4) if transactions else None
    stats["slugging_buckets"] = [
        {"bases": n, "count": sum(tickers.values()), "tickers": dict(tickers.most_common())}
        for n, tickers in sorted(counts.items())
    ]
    stats["counts"].update(slugging_bases=bases, slugging_transactions=transactions)
