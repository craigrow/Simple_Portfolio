import os
import sys
import csv
import json
import pytest
from unittest.mock import patch
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import portfolio_engine
import app as app_module
from app import app


@pytest.fixture(autouse=True)
def setup_teardown(tmp_path):
    portfolios_dir = tmp_path / "portfolios"
    test_portfolio = portfolios_dir / "test_portfolio"
    data_dir = test_portfolio / "data"
    data_dir.mkdir(parents=True)

    with open(test_portfolio / "config.json", "w") as f:
        json.dump({"name": "Test Portfolio"}, f)

    portfolio_engine.PORTFOLIOS_DIR = str(portfolios_dir)

    portfolio_engine._test_paths = {
        "root": str(test_portfolio),
        "data_dir": str(data_dir),
        "transactions": str(test_portfolio / "transactions.csv"),
        "manual_prices": str(test_portfolio / "manual_prices.csv"),
        "manual_dividends": str(test_portfolio / "dividends_received.csv"),
        "portfolio": str(data_dir / "portfolio.csv"),
        "shadow_voo": str(data_dir / "shadow_voo.csv"),
        "shadow_qqq": str(data_dir / "shadow_qqq.csv"),
        "splits": str(data_dir / "splits.csv"),
        "dividends": str(data_dir / "dividends.csv"),
        "price_history": str(data_dir / "price_history.csv"),
        "config": str(test_portfolio / "config.json"),
        "last_updated": str(data_dir / "last_updated.txt"),
        "daily_values": str(data_dir / "daily_values.csv"),
    }

    with open(portfolio_engine._test_paths["transactions"], "w", newline="") as f:
        csv.writer(f).writerow(["DATE", "TICKER", "PURCHASE_PRICE", "SHARES_PURCHASED"])

    yield

    if hasattr(portfolio_engine, "_test_paths"):
        del portfolio_engine._test_paths


def _paths():
    return portfolio_engine._test_paths


@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


def _mock_closing_price(ticker, date_str):
    prices = {
        ("VOO", "2025-01-02"): 500.0,
        ("QQQ", "2025-01-02"): 400.0,
        ("VOO", "2025-01-03"): 510.0,
        ("QQQ", "2025-01-03"): 410.0,
    }
    return prices.get((ticker, date_str))


class TestIndexRoute:
    def test_empty_portfolio(self, client):
        resp = client.get("/?portfolio=test_portfolio")
        assert resp.status_code == 200
        assert b"Not refreshed yet" in resp.data

    @patch.object(portfolio_engine, "_get_closing_price", side_effect=_mock_closing_price)
    def test_displays_transactions(self, mock_price, client):
        with open(_paths()["transactions"], "a", newline="") as f:
            csv.writer(f).writerow(["2025-01-02", "MSFT", 100.0, 10.0])
        resp = client.get("/?portfolio=test_portfolio")
        assert resp.status_code == 200
        assert b"MSFT" in resp.data
        assert b"VOO" in resp.data
        assert b"QQQ" in resp.data

    def test_page_title(self, client):
        resp = client.get("/?portfolio=test_portfolio")
        assert b"Simple Portfolio Tracker" in resp.data

    @patch.object(portfolio_engine, "_get_closing_price", side_effect=_mock_closing_price)
    def test_displays_total_invested(self, mock_price, client):
        with open(_paths()["transactions"], "a", newline="") as f:
            csv.writer(f).writerow(["2025-01-02", "MSFT", 100.0, 10.0])
        resp = client.get("/?portfolio=test_portfolio")
        assert b"Invested" in resp.data
        assert b"$1,000" in resp.data

    @patch.object(portfolio_engine, "_get_closing_price", side_effect=_mock_closing_price)
    def test_syncs_on_page_load(self, mock_price, client):
        with open(_paths()["transactions"], "a", newline="") as f:
            csv.writer(f).writerow(["2025-01-02", "MSFT", 100.0, 10.0])
        client.get("/?portfolio=test_portfolio")
        portfolio = portfolio_engine.read_csv(_paths()["portfolio"])
        assert len(portfolio) == 1

    @patch.object(portfolio_engine, "_get_closing_price", side_effect=_mock_closing_price)
    def test_all_three_tables_present(self, mock_price, client):
        with open(_paths()["transactions"], "a", newline="") as f:
            csv.writer(f).writerow(["2025-01-02", "MSFT", 100.0, 10.0])
        resp = client.get("/?portfolio=test_portfolio")
        assert b"Transactions" in resp.data
        assert b"Shadow" in resp.data
        assert b"VOO" in resp.data
        assert b"QQQ" in resp.data

    @patch.object(portfolio_engine, "_fetch_current_prices", return_value={"MSFT": 150.0, "VOO": 550.0, "QQQ": 450.0})
    @patch.object(portfolio_engine, "_get_closing_price", side_effect=_mock_closing_price)
    def test_displays_current_value(self, mock_close, mock_prices, client):
        with open(_paths()["transactions"], "a", newline="") as f:
            csv.writer(f).writerow(["2025-01-02", "MSFT", 100.0, 10.0])
        resp = client.get("/?portfolio=test_portfolio")
        assert b"Value" in resp.data
        assert b"Dividends" in resp.data

    def test_portfolio_dropdown_present(self, client):
        resp = client.get("/?portfolio=test_portfolio")
        assert b"test_portfolio" in resp.data
        assert b"Test Portfolio" in resp.data
        assert b'<select' in resp.data

    def test_defaults_to_first_portfolio(self, client):
        resp = client.get("/")
        assert resp.status_code == 200
        assert b"Test Portfolio" in resp.data

    def test_invalid_portfolio_defaults(self, client):
        resp = client.get("/?portfolio=nonexistent")
        assert resp.status_code == 200
        assert b"Test Portfolio" in resp.data


class TestRefreshRoute:
    def test_returns_json_ok(self, client):
        """Refresh with no data returns JSON ok."""
        resp = client.get("/refresh?portfolio=test_portfolio")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["status"] == "ok"

    def test_returns_json_on_error(self, client):
        """Engine exception returns JSON error, not HTML."""
        with patch.object(portfolio_engine, "refresh_data", side_effect=RuntimeError("boom")):
            resp = client.get("/refresh?portfolio=test_portfolio")
            assert resp.status_code == 200
            data = resp.get_json()
            assert data["status"] == "error"
            assert "boom" in data["message"]

    def test_defaults_to_first_portfolio(self, client):
        resp = client.get("/refresh")
        assert resp.status_code == 200
        assert resp.get_json()["status"] == "ok"

    def test_invalid_portfolio_defaults(self, client):
        resp = client.get("/refresh?portfolio=nonexistent")
        assert resp.status_code == 200
        assert resp.get_json()["status"] == "ok"

    def test_refresh_all_portfolios(self, client, tmp_path):
        second = tmp_path / "portfolios" / "second_portfolio"
        second.mkdir(parents=True)
        with open(second / "config.json", "w") as f:
            json.dump({"name": "Second Portfolio"}, f)

        with patch.object(portfolio_engine, "refresh_data", return_value={"status": "ok"}) as refresh_data:
            resp = client.get("/refresh?all=1")

        assert resp.status_code == 200
        data = resp.get_json()
        assert data["status"] == "ok"
        assert refresh_data.call_count == 2
        assert set(data["results"]) == {"test_portfolio", "second_portfolio"}


class TestStatsRoute:
    def test_stats_route_renders_selected_portfolio(self, client):
        stats = {
            "benchmark": "VOO",
            "batting_average": 1.0,
            "cash": {
                "batting_average": 0.5, "slugging_percentage": 0.5,
                "counts": {"transaction_wins": 3, "transaction_losses": 3, "transaction_ties": 0,
                           "slugging_bases": 3, "slugging_transactions": 6},
                "slugging_buckets": [{"bases": 1, "tickers": {"AMZN": 3}}],
            },
            "slugging_percentage": 3.0,
            "slugging_buckets": [
                {"bases": 1, "count": 2, "tickers": {"MSFT": 1, "AAPL": 1}},
                {"bases": 4, "count": 4, "tickers": {"NVDA": 2, "TSLA": 1, "SHOP": 1}},
            ],
            "daily_win_percentage": 0.5,
            "counts": {
                "transaction_wins": 6,
                "transaction_losses": 0,
                "transaction_ties": 0,
                "slugging_bases": 18,
                "slugging_transactions": 6,
                "daily_wins": 1,
                "daily_losses": 1,
                "daily_ties": 0,
            },
            "integrity": {"ok": True, "message": None},
        }
        with patch.object(portfolio_engine, "get_baseball_stats", return_value=stats):
            resp = client.get("/stats?portfolio=test_portfolio")

        assert resp.status_code == 200
        assert b"Portfolio Stats" in resp.data
        assert b"Test Portfolio" in resp.data
        assert b"Batting Average" in resp.data
        assert b"1.000" in resp.data
        assert b"1-baggers" in resp.data
        assert b"MSFT" in resp.data and b"AAPL" in resp.data
        assert b"4-baggers" in resp.data
        assert b"NVDA (2)" in resp.data
        assert b"TSLA" in resp.data and b"SHOP" in resp.data
        assert b"4 picks" not in resp.data

    def test_stats_route_catches_stats_errors(self, client):
        with patch.object(portfolio_engine, "get_baseball_stats", side_effect=RuntimeError("stats boom")):
            resp = client.get("/stats?portfolio=test_portfolio")

        assert resp.status_code == 200
        assert b"Baseball stats are unavailable" in resp.data
        assert b"stats boom" in resp.data

    def test_dashboard_does_not_depend_on_baseball_stats(self, client):
        with patch.object(portfolio_engine, "get_baseball_stats", side_effect=RuntimeError("stats boom")):
            resp = client.get("/?portfolio=test_portfolio")

        assert resp.status_code == 200
        assert b"Baseball Stats" not in resp.data

    def test_dashboard_does_not_crash_when_sync_fails(self, client):
        with patch.object(portfolio_engine, "sync", side_effect=RuntimeError("sync boom")):
            resp = client.get("/?portfolio=test_portfolio")

        assert resp.status_code == 200
        assert b"Simple Portfolio Tracker" in resp.data


class TestPortfolioViewRendering:
    @patch.object(portfolio_engine, "_get_closing_price", side_effect=_mock_closing_price)
    def test_portfolio_view_heading(self, mock_price, client):
        with open(_paths()["transactions"], "a", newline="") as f:
            csv.writer(f).writerow(["2025-01-02", "MSFT", 100.0, 10.0])
        # Write price history so portfolio_summary has data
        dates = pd.date_range("2025-01-02", periods=1)
        prices = pd.DataFrame({"MSFT": [150.0], "VOO": [550.0], "QQQ": [450.0]}, index=dates)
        prices.index.name = "Date"
        prices.to_csv(_paths()["price_history"])
        resp = client.get("/?portfolio=test_portfolio")
        assert b"Holdings" in resp.data

    @patch.object(portfolio_engine, "_get_closing_price", side_effect=_mock_closing_price)
    def test_portfolio_view_columns(self, mock_price, client):
        with open(_paths()["transactions"], "a", newline="") as f:
            csv.writer(f).writerow(["2025-01-02", "MSFT", 100.0, 10.0])
        dates = pd.date_range("2025-01-02", periods=1)
        prices = pd.DataFrame({"MSFT": [150.0], "VOO": [550.0], "QQQ": [450.0]}, index=dates)
        prices.index.name = "Date"
        prices.to_csv(_paths()["price_history"])
        resp = client.get("/?portfolio=test_portfolio")
        assert b'data-col="TICKER"' in resp.data
        assert b'data-col="SHARES_OWNED"' in resp.data
        assert b'data-col="COST_BASIS"' in resp.data
        assert b'data-col="CURRENT_VALUE"' in resp.data
        assert b'data-col="DIVIDENDS"' in resp.data
        assert b'data-col="GAIN_LOSS"' in resp.data

    @patch.object(portfolio_engine, "_get_closing_price", side_effect=_mock_closing_price)
    def test_portfolio_view_sortable_headers(self, mock_price, client):
        with open(_paths()["transactions"], "a", newline="") as f:
            csv.writer(f).writerow(["2025-01-02", "MSFT", 100.0, 10.0])
        dates = pd.date_range("2025-01-02", periods=1)
        prices = pd.DataFrame({"MSFT": [150.0], "VOO": [550.0], "QQQ": [450.0]}, index=dates)
        prices.index.name = "Date"
        prices.to_csv(_paths()["price_history"])
        resp = client.get("/?portfolio=test_portfolio")
        assert resp.data.count(b'id="pv-table"') == 1
        # Holdings table has 6 sortable columns
        assert b'data-col="TICKER"' in resp.data

    def test_no_portfolio_view_when_empty(self, client):
        resp = client.get("/?portfolio=test_portfolio")
        assert b"Portfolio View" not in resp.data

    @patch.object(portfolio_engine, "_get_closing_price", side_effect=_mock_closing_price)
    def test_builds_daily_values_when_cache_missing(self, mock_price, client):
        """If daily_values cache is absent but price history + holdings exist,
        page load rebuilds it so the chart isn't blank (no auto-refresh needed)."""
        with open(_paths()["transactions"], "a", newline="") as f:
            csv.writer(f).writerow(["2025-01-02", "MSFT", 100.0, 10.0])
        dates = pd.date_range("2025-01-02", periods=2)
        prices = pd.DataFrame({
            "MSFT": [100.0, 105.0], "VOO": [500.0, 505.0], "QQQ": [400.0, 405.0],
        }, index=dates)
        prices.index.name = "Date"
        prices.to_csv(_paths()["price_history"])
        # Ensure no cache exists
        assert not os.path.exists(_paths()["daily_values"])
        resp = client.get("/?portfolio=test_portfolio")
        assert resp.status_code == 200
        # Cache was built as a side effect and is now readable
        assert os.path.exists(_paths()["daily_values"])
        assert len(portfolio_engine.get_cached_daily_values(_paths())) == 2


class TestStaleDataBanner:
    def test_removes_manual_refresh_button(self, client):
        resp = client.get("/?portfolio=test_portfolio")
        assert b'id="refresh-btn"' not in resp.data
        assert b'id="refresh-status"' in resp.data

    def test_shows_freshness_message(self, client):
        from datetime import date
        portfolio_engine._set_last_updated(_paths(), date(2025, 6, 15))
        resp = client.get("/?portfolio=test_portfolio")
        assert b"Prices as of" in resp.data

    def test_auto_refresh_script_enabled_when_stale(self, client):
        with patch.object(portfolio_engine, "should_auto_refresh", return_value=True):
            resp = client.get("/?portfolio=test_portfolio")
        assert b"var autoRefresh = true" in resp.data
        assert b"Fetching latest prices" in resp.data
        assert b"/refresh/start" in resp.data

    def test_auto_refresh_script_disabled_when_fresh(self, client):
        with patch.object(portfolio_engine, "should_auto_refresh", return_value=False):
            resp = client.get("/?portfolio=test_portfolio")
        assert b"var autoRefresh = false" in resp.data


class TestCurrentPriceLookup:
    @patch.object(portfolio_engine, "_get_closing_price", side_effect=_mock_closing_price)
    def test_nan_in_last_row_uses_last_valid(self, mock_price, client):
        """OTC tickers with NaN in latest row should still get a price."""
        with open(_paths()["transactions"], "a", newline="") as f:
            csv.writer(f).writerow(["2025-01-02", "PRYMY", 50.0, 10.0])
        dates = pd.date_range("2025-01-02", periods=2)
        prices = pd.DataFrame({
            "PRYMY": [67.0, float("nan")],
            "VOO": [500.0, 510.0],
            "QQQ": [400.0, 410.0],
        }, index=dates)
        prices.index.name = "Date"
        prices.to_csv(_paths()["price_history"])
        resp = client.get("/?portfolio=test_portfolio")
        # Holdings tab present and PRYMY value in JSON data (JS-rendered table)
        assert b"Holdings" in resp.data
        assert b"670.0" in resp.data


class TestComparisonColumns:
    @patch.object(portfolio_engine, "_get_closing_price", side_effect=_mock_closing_price)
    def test_irr_and_vs_columns_present(self, mock_price, client):
        with open(_paths()["transactions"], "a", newline="") as f:
            csv.writer(f).writerow(["2025-01-02", "MSFT", 100.0, 10.0])
        dates = pd.date_range("2025-01-02", periods=1)
        prices = pd.DataFrame({"MSFT": [150.0], "VOO": [550.0], "QQQ": [450.0]}, index=dates)
        prices.index.name = "Date"
        prices.to_csv(_paths()["price_history"])
        resp = client.get("/?portfolio=test_portfolio")
        assert b"IRR" in resp.data
        assert b"vs VOO" in resp.data
        assert b"vs QQQ" in resp.data
        assert b"Total Return" in resp.data

    @patch.object(portfolio_engine, "_get_closing_price", side_effect=_mock_closing_price)
    def test_shadow_tabs_no_irr_columns(self, mock_price, client):
        with open(_paths()["transactions"], "a", newline="") as f:
            csv.writer(f).writerow(["2025-01-02", "MSFT", 100.0, 10.0])
        resp = client.get("/?portfolio=test_portfolio")
        # Shadow tabs should exist but not contain IRR/vs columns
        assert b"Shadow VOO" in resp.data
        assert b"Shadow QQQ" in resp.data


class TestAccountingReplayView:
    def test_event_ledger_renders_continuous_and_decision_benchmarks(self, client):
        with open(_paths()["transactions"], "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["TRANSACTION_ID", "DATE", "ACTION", "TICKER", "PRICE", "SHARES", "LOT_ID"])
            writer.writerow(["B000001", "2025-01-01", "BUY", "XYZ", 10, 100, ""])
            writer.writerow(["S000001", "2025-02-01", "SELL", "XYZ", 15, 100, "B000001"])
            writer.writerow(["B000002", "2025-03-01", "BUY", "ABC", 15, 100, ""])
        prices = pd.DataFrame({
            "XYZ": [10.0, 15.0, 15.0],
            "ABC": [float("nan"), float("nan"), 15.0],
            "VOO": [100.0, 120.0, 120.0],
            "QQQ": [200.0, 240.0, 240.0],
        }, index=pd.to_datetime(["2025-01-01", "2025-02-01", "2025-03-01"]))
        prices.to_csv(_paths()["price_history"])

        response = client.get("/?portfolio=test_portfolio")

        assert response.status_code == 200
        assert b"VOO Benchmark" in response.data
        assert b"QQQ Benchmark" in response.data
        assert b"Since-inception XIRR" not in response.data
        assert b"CLOSED" in response.data
        cards = response.data.split(b'<div class="cards">', 1)[1].split(
            b'<div class="chart-area">', 1
        )[0]
        assert b"Securities $" not in cards
        assert cards.count(b"Dividends $") == 3
        for card in cards.split(b'<div class="card">')[1:4]:
            assert card.find(b"Dividends $") < card.find(b"XIRR")
        transactions = response.data.split(b'id="transactions"', 1)[1].split(
            b'id="shadow-voo"', 1
        )[0]
        assert b">Lot<" not in transactions
        assert transactions.count(b">IRR<") == 1
        assert b"Actual XIRR" not in transactions
        assert b"VOO XIRR" not in transactions
        assert b"QQQ XIRR" not in transactions
        assert b"Sell Date" in transactions
        assert transactions.find(b"2025-03-01") < transactions.find(b"2025-01-01")
        assert transactions.find(b"Sell Date") < transactions.find(b"Status")
        snapshot_path = os.path.join(_paths()["data_dir"], "accounting_snapshot.json")
        assert os.path.exists(snapshot_path)

    @patch.object(portfolio_engine, "should_auto_refresh", return_value=False)
    @patch.object(portfolio_engine, "needs_refresh", return_value=True)
    def test_event_ledger_without_market_prices_uses_transaction_prices(
        self, mock_needs_refresh, mock_auto_refresh, client
    ):
        with open(_paths()["transactions"], "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow([
                "TRANSACTION_ID", "DATE", "ACTION", "TICKER", "PRICE", "SHARES", "LOT_ID",
            ])
            writer.writerow(["B000001", "2025-01-01", "BUY", "XYZ", 10, 100, ""])

        response = client.get("/?portfolio=test_portfolio")

        assert response.status_code == 200
        assert b"Accounting replay warning" not in response.data
        assert b"$1,000" in response.data
        assert b"Missing benchmark price history" in response.data


class TestDateSorting:
    @patch.object(portfolio_engine, "_get_closing_price", side_effect=_mock_closing_price)
    def test_auto_sort_uses_date_parse(self, mock_price, client):
        """Date columns should sort by timestamp, not alphabetically."""
        with open(_paths()["transactions"], "a", newline="") as f:
            csv.writer(f).writerow(["2025-01-02", "MSFT", 100.0, 10.0])
        resp = client.get("/?portfolio=test_portfolio")
        # Verify the JS sort function includes Date.parse fallback
        assert b"Date.parse" in resp.data


class TestMarketComparisonCard:
    @patch.object(portfolio_engine, "_is_market_open", return_value=False)
    @patch.object(portfolio_engine, "_get_closing_price", side_effect=_mock_closing_price)
    def test_card_renders_when_data_available(self, mock_price, mock_open, client):
        with open(_paths()["transactions"], "a", newline="") as f:
            csv.writer(f).writerow(["2025-01-02", "MSFT", 100.0, 10.0])
        portfolio_engine.sync(_paths())
        dates = pd.date_range("2025-01-02", periods=1)
        prices = pd.DataFrame({"MSFT": [150.0], "VOO": [550.0], "QQQ": [450.0]}, index=dates)
        prices.index.name = "Date"
        prices.to_csv(_paths()["price_history"])
        # Write daily values with 2 rows so card appears
        dv = pd.DataFrame([
            ["2025-01-02", 1000.0, 900.0, 800.0],
            ["2025-01-03", 1050.0, 920.0, 830.0],
        ], columns=["DATE", "MAIN", "VOO", "QQQ"])
        dv.to_csv(_paths()["daily_values"], index=False)
        resp = client.get("/?portfolio=test_portfolio")
        assert b"Today&#39;s Change" in resp.data or b"Today's Change" in resp.data

    @patch.object(portfolio_engine, "_get_closing_price", side_effect=_mock_closing_price)
    def test_card_hidden_when_no_data(self, mock_price, client):
        with open(_paths()["transactions"], "a", newline="") as f:
            csv.writer(f).writerow(["2025-01-02", "MSFT", 100.0, 10.0])
        resp = client.get("/?portfolio=test_portfolio")
        assert b"Today" not in resp.data or b"Today&#39;s Change" not in resp.data

    @patch.object(portfolio_engine, "_is_market_open", return_value=False)
    @patch.object(portfolio_engine, "_get_closing_price", side_effect=_mock_closing_price)
    def test_positive_change_has_green_class(self, mock_price, mock_open, client):
        with open(_paths()["transactions"], "a", newline="") as f:
            csv.writer(f).writerow(["2025-01-02", "MSFT", 100.0, 10.0])
        portfolio_engine.sync(_paths())
        dates = pd.date_range("2025-01-02", periods=1)
        prices = pd.DataFrame({"MSFT": [150.0], "VOO": [550.0], "QQQ": [450.0]}, index=dates)
        prices.index.name = "Date"
        prices.to_csv(_paths()["price_history"])
        dv = pd.DataFrame([
            ["2025-01-02", 1000.0, 900.0, 800.0],
            ["2025-01-03", 1050.0, 920.0, 830.0],
        ], columns=["DATE", "MAIN", "VOO", "QQQ"])
        dv.to_csv(_paths()["daily_values"], index=False)
        resp = client.get("/?portfolio=test_portfolio")
        assert b"positive" in resp.data

    @patch.object(portfolio_engine, "_is_market_open", return_value=False)
    @patch.object(portfolio_engine, "_get_closing_price", side_effect=_mock_closing_price)
    def test_negative_change_has_red_class(self, mock_price, mock_open, client):
        with open(_paths()["transactions"], "a", newline="") as f:
            csv.writer(f).writerow(["2025-01-02", "MSFT", 100.0, 10.0])
        portfolio_engine.sync(_paths())
        dates = pd.date_range("2025-01-02", periods=1)
        prices = pd.DataFrame({"MSFT": [150.0], "VOO": [550.0], "QQQ": [450.0]}, index=dates)
        prices.index.name = "Date"
        prices.to_csv(_paths()["price_history"])
        # Portfolio went DOWN
        dv = pd.DataFrame([
            ["2025-01-02", 1050.0, 920.0, 830.0],
            ["2025-01-03", 1000.0, 900.0, 800.0],
        ], columns=["DATE", "MAIN", "VOO", "QQQ"])
        dv.to_csv(_paths()["daily_values"], index=False)
        resp = client.get("/?portfolio=test_portfolio")
        assert b"negative" in resp.data


def test_refresh_all_continues_after_provider_exception():
    with patch.object(portfolio_engine, "refresh_data", side_effect=[
        RuntimeError("XYZ history unavailable"), {"status": "ok"}
    ]) as refresh:
        result = app_module._refresh_all_portfolios([("first", "First"), ("second", "Second")])
    assert refresh.call_count == 2
    assert result["results"]["first"]["status"] == "error"
    assert result["results"]["second"]["status"] == "ok"
    assert "XYZ" in result["results"]["first"]["message"]


def test_failed_refresh_warning_survives_page_reload(client, tmp_path):
    data_dir = tmp_path / "portfolios" / "test_portfolio" / "data"
    with open(data_dir / "refresh_status.json", "w") as stream:
        json.dump({"status": "incomplete", "message": "XYZ unavailable. Retained previous data."}, stream)
    response = client.get("/?portfolio=test_portfolio&auto_refreshed=1")
    assert response.status_code == 200
    assert b"XYZ unavailable. Retained previous data." in response.data


def test_background_refresh_returns_before_provider_and_deduplicates(client):
    from threading import Event
    entered, release = Event(), Event()

    def slow_refresh(paths):
        entered.set()
        assert release.wait(5)
        return {"status": "ok"}

    with patch.object(portfolio_engine, "refresh_data", side_effect=slow_refresh) as refresh:
        try:
            first = client.post("/refresh/start")
            assert first.status_code == 202
            job_id = first.json["job_id"]
            assert entered.wait(2)
            assert client.get("/refresh/status/" + job_id).status_code == 202
            assert client.post("/refresh/start").json["job_id"] == job_id
            # Normal HTTP requests can continue while the provider is blocked.
            assert client.get("/refresh/status/missing").status_code == 404
        finally:
            release.set()
            app_module._refresh_jobs[job_id].result(timeout=5)
        result = client.get("/refresh/status/" + job_id)
        assert result.json["status"] == "ok"
        assert refresh.call_count == 1


def test_background_refresh_reports_provider_failure(client):
    with patch.object(portfolio_engine, "refresh_data", side_effect=RuntimeError("provider down")):
        job_id = client.post("/refresh/start").json["job_id"]
        app_module._refresh_jobs[job_id].result(timeout=5)
    response = client.get("/refresh/status/" + job_id)
    assert response.is_json
    assert response.json["status"] == "error"
    assert "provider down" in response.json["results"]["test_portfolio"]["message"]
