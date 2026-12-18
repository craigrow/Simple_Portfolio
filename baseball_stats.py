"""Benchmark-relative batting and slugging for prepared and local portfolios."""
from collections import Counter, defaultdict
from decimal import Decimal


def add_decision_stats(stats, decisions):
    benchmark = stats["benchmark"]
    add_pick_stats(stats, (
        (d["ticker"], d["original_investment"], d["actual"]["total_return_value"],
         d["original_investment"], d[benchmark]["total_return_value"])
        for d in decisions
    ))


def add_pick_stats(stats, picks):
    """Score the same comparable, non-tied purchases for both statistics."""
    counts = defaultdict(Counter)
    wins = losses = ties = bases = 0
    for ticker, cost, value, market_cost, market_value in picks:
        if value is None or market_value is None:
            continue
        cost, value, market_cost, market_value = (
            Decimal(str(x)) for x in (cost, value, market_cost, market_value)
        )
        if cost <= 0 or market_cost <= 0:
            continue
        # Put both percentage returns over the same denominator without
        # rounding either return at an exact multiple.
        gain = (value - cost) * market_cost
        market_gain = (market_value - market_cost) * cost
        if gain == market_gain:
            ties += 1
        elif gain < market_gain:
            losses += 1
        else:
            wins += 1
            # A flat or falling market has no positive gain to multiply.
            multiple = int(gain // market_gain) if market_gain > 0 else 1
            bases += multiple
            counts[multiple][ticker] += 1

    transactions = wins + losses
    stats["batting_average"] = round(wins / transactions, 4) if transactions else None
    stats["slugging_percentage"] = round(bases / transactions, 4) if transactions else None
    stats["slugging_buckets"] = [
        {"bases": n, "count": sum(tickers.values()), "tickers": dict(tickers.most_common())}
        for n, tickers in sorted(counts.items())
    ]
    stats["counts"].update(transaction_wins=wins, transaction_losses=losses,
                           transaction_ties=ties, slugging_bases=bases,
                           slugging_transactions=transactions)
