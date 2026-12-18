"""Cash and benchmark-relative batting and slugging for prepared and local portfolios."""
from collections import Counter, defaultdict
from decimal import Decimal


def add_decision_stats(stats, decisions):
    benchmark = stats["benchmark"]
    add_pick_stats(stats, (
        (d["ticker"], d["original_investment"], d["actual"]["total_return_value"],
         d["original_investment"], d[benchmark]["total_return_value"])
        for d in decisions
    ))


class Scorecard:
    def __init__(self):
        self.wins = self.losses = self.ties = self.bases = 0
        self.tickers = defaultdict(Counter)

    def record(self, ticker, result, target):
        if result == target:
            self.ties += 1
        elif result < target:
            self.losses += 1
        else:
            self.wins += 1
            # A flat or falling market has no positive gain to multiply.
            multiple = int(result // target) if target > 0 else 1
            self.bases += multiple
            self.tickers[multiple][ticker] += 1

    def write(self, stats):
        at_bats = self.wins + self.losses
        stats["batting_average"] = round(self.wins / at_bats, 4) if at_bats else None
        stats["slugging_percentage"] = round(self.bases / at_bats, 4) if at_bats else None
        stats["slugging_buckets"] = [
            {"bases": n, "count": sum(tickers.values()), "tickers": dict(tickers.most_common())}
            for n, tickers in sorted(self.tickers.items())
        ]
        stats["counts"].update(transaction_wins=self.wins, transaction_losses=self.losses,
                               transaction_ties=self.ties, slugging_bases=self.bases,
                               slugging_transactions=at_bats)


def add_pick_stats(stats, picks):
    """Compare ending value to cost, and separately compare gains to the market."""
    cash, market = Scorecard(), Scorecard()
    for ticker, cost, value, market_cost, market_value in picks:
        if value is None or cost is None:
            continue
        cost, value = Decimal(str(cost)), Decimal(str(value))
        if cost <= 0:
            continue
        cash.record(ticker, value, cost)

        if market_value is None or market_cost is None:
            continue
        market_cost, market_value = Decimal(str(market_cost)), Decimal(str(market_value))
        if market_cost <= 0:
            continue
        # Compare percentage returns without rounding at an exact multiple.
        market.record(ticker, (value - cost) * market_cost, (market_value - market_cost) * cost)

    stats["cash"] = {"counts": {}}
    cash.write(stats["cash"])
    market.write(stats)
