from flask import Flask, render_template, request, jsonify, g
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from uuid import uuid4
import pandas as pd
import portfolio_engine
import prepared_runtime
import prepared_views

app = Flask(__name__)

# Seed the directory the app actually uses, including local/no-disk hosts.
import init_data
if not prepared_runtime.enabled():
    init_data.seed_empty_derived_files(init_data.SEED_SRC, portfolio_engine.PORTFOLIOS_DIR)


@app.before_request
def lock_price_generation():
    if prepared_runtime.enabled():
        if request.endpoint in {'index', 'stats'}:
            try:
                g.prepared_state = prepared_runtime.read()
            except (OSError, ValueError, KeyError):
                return 'Prepared portfolio data is unavailable. Publish a validated release before starting this service.', 503
        return
    if request.endpoint not in {"index", "stats"}:
        return
    portfolios = portfolio_engine.list_portfolios()
    if not portfolios:
        return
    pid = request.args.get("portfolio")
    if pid not in dict(portfolios):
        pid = portfolios[0][0]
    g.price_lock = portfolio_engine.pricing_sources.data_lock(portfolio_engine.get_paths(pid))
    g.price_lock.__enter__()


@app.teardown_request
def unlock_price_generation(error=None):
    lock = g.pop("price_lock", None)
    if lock:
        lock.__exit__(None, None, None)


@app.context_processor
def refresh_warning_context():
    if prepared_runtime.enabled():
        return prepared_views.context(g.prepared_state, request.args.get('portfolio'))
    portfolios = portfolio_engine.list_portfolios()
    pid = request.args.get("portfolio")
    if pid not in [p[0] for p in portfolios]:
        pid = portfolios[0][0] if portfolios else None
    notices = []
    notice_warning = ""
    if pid:
        try:
            notices = portfolio_engine.split_notices.active(portfolio_engine.get_paths(pid))
        except (ValueError, OSError, KeyError, TypeError):
            notice_warning = "Split reminder history could not be read; review required."
    prices = portfolio_engine.get_price_updates(portfolio_engine.get_paths(pid)) if pid else []
    return {"split_notices": notices, "split_notice_warning": notice_warning,
            "split_history": portfolio_engine.split_history.summary(portfolio_engine.get_paths(pid), portfolio_engine._last_market_close()) if pid else None,
            "price_updates": prices, "updated_at": prepared_views.latest_update(prices),
            "refresh_warning": portfolio_engine.get_refresh_warning(
        portfolio_engine.get_paths(pid)) if pid else ""}


def _decision_rows(snapshot):
    rows = []
    for decision in snapshot["decisions"]:
        investment_irr = portfolio_engine.compute_irr(
            decision["original_investment"],
            decision["actual"]["total_return_value"],
            decision["buy_date"],
            decision["terminal_date"],
        )
        rows.append({
            "STATUS": decision["status"],
            "BUY_DATE": decision["buy_date"],
            "SELL_DATE": (
                decision["terminal_date"] if decision["status"] == "CLOSED" else None
            ),
            "TICKER": decision["ticker"],
            "ORIGINAL_INVESTMENT": decision["original_investment"],
            "ACTUAL_VALUE": decision["actual"]["total_return_value"],
            "ACTUAL_GAIN": decision["actual"]["gain_loss"],
            "IRR": investment_irr,
            "VOO_VALUE": decision["VOO"]["total_return_value"],
            "VS_VOO": decision["vs_voo"],
            "QQQ_VALUE": decision["QQQ"]["total_return_value"],
            "VS_QQQ": decision["vs_qqq"],
        })
    return sorted(rows, key=lambda row: row["BUY_DATE"], reverse=True)


def _holding_rows(snapshot):
    return [{
        "TICKER": holding["ticker"],
        "SHARES_OWNED": holding["shares"],
        "COST_BASIS": holding["cost_basis"],
        "CURRENT_VALUE": holding["current_value"],
        "DIVIDENDS": holding["distributions"],
        "GAIN_LOSS": holding["gain_loss"],
    } for holding in snapshot["actual"]["holdings"]]


def _refresh_all_portfolios(portfolios, force=False):
    if prepared_runtime.enabled():
        return prepared_runtime.refresh()
    results = {}
    failed = []
    incomplete = []
    for pid, _ in portfolios:
        try:
            paths = portfolio_engine.get_paths(pid)
            result = (portfolio_engine.refresh_data(paths, force=True) if force
                      else portfolio_engine.refresh_data(paths))
        except Exception as exc:
            result = {"status": "error", "message": str(exc)}
        results[pid] = result
        status = result.get("status")
        if status == "error":
            failed.append(pid)
        elif status != "ok":
            incomplete.append(pid)

    if failed:
        return {
            "status": "error",
            "message": "Refresh failed for: " + ", ".join(failed),
            "results": results,
        }
    if incomplete:
        return {
            "status": "incomplete",
            "message": "Refresh incomplete for: " + ", ".join(incomplete),
            "results": results,
        }
    return {"status": "ok", "message": "All portfolios refreshed", "results": results}


@app.route("/")
def index():
    if prepared_runtime.enabled():
        return render_template('index.html', **prepared_views.home(g.prepared_state, request.args.get('portfolio'), _decision_rows, _holding_rows))
    portfolios = portfolio_engine.list_portfolios()
    portfolio_id = request.args.get("portfolio")
    if not portfolios:
        return render_template("index.html", portfolios=[], portfolio_id=None,
                               portfolio_name=None, portfolio=[], shadow_voo=[],
                               shadow_qqq=[], columns=[], shadow_columns=[], portfolio_value=0,
                               voo_value=0, qqq_value=0, portfolio_divs=0,
                               voo_divs=0, qqq_divs=0, portfolio_invested=0,
                               voo_invested=0, qqq_invested=0, history=[],
                               auto_refresh=False, accounting=None,
                               accounting_error=None, decisions=[])
    if not portfolio_id or portfolio_id not in [p[0] for p in portfolios]:
        portfolio_id = portfolios[0][0]

    paths = portfolio_engine.get_paths(portfolio_id)
    portfolio_name = next(n for pid, n in portfolios if pid == portfolio_id)

    # Sync any new transactions, then load cached data. If sync cannot repair
    # derived data, keep the dashboard available with the last readable cache.
    try:
        portfolio_engine.sync(paths)
        source_kind = pd.read_csv(paths["transactions"], nrows=0)
        if "ACTION" not in source_kind.columns:
            portfolio_engine.sync_manual_prices(paths)
    except Exception:
        pass
    port_df, shadow_voo_df, shadow_qqq_df = portfolio_engine.load_all(paths)
    splits_df = portfolio_engine._read_splits(paths)
    dividends_df = portfolio_engine._read_dividends(paths)

    prices_path = paths["price_history"]
    if os.path.exists(prices_path):
        prices_df = pd.read_csv(prices_path, index_col=0, parse_dates=True)
    else:
        prices_df = pd.DataFrame()

    current_prices = {}
    if not prices_df.empty:
        for col in prices_df.columns:
            last_idx = prices_df[col].last_valid_index()
            if last_idx is not None:
                current_prices[col] = round(float(prices_df[col].loc[last_idx]), 2)

    source_df = pd.read_csv(paths["transactions"])
    if not source_df.empty and "ACTION" in source_df.columns:
        accounting_error = None
        try:
            accounting = portfolio_engine.build_accounting_snapshot(paths, persist=True)
        except Exception as exc:
            accounting = portfolio_engine.get_cached_accounting_snapshot(paths)
            accounting_error = str(exc)
            if accounting:
                accounting_error = "Showing previous ledger snapshot as of " + str(accounting.get("valuation_date")) + ": " + accounting_error
        if accounting is not None:
            history = portfolio_engine.get_cached_daily_values(paths)
            chart_stale = (portfolio_engine._cached_accounting_fingerprint(paths)
                           != portfolio_engine._accounting_input_fingerprint(paths))
            if not history or chart_stale:
                try:
                    history = portfolio_engine.compute_daily_values(paths)
                except Exception as exc:
                    accounting_error = f"Using previous chart: {exc}"
            portfolio_summary = _holding_rows(accounting)
            actual = accounting["actual"]
            voo = accounting["portfolio_benchmarks"]["VOO"]
            qqq = accounting["portfolio_benchmarks"]["QQQ"]
            portfolio_divs = sum(lot["distributions"] for lot in actual["lots"])
            voo_divs = sum(
                event["amount"] for event in voo["events"]
                if event["type"] == "DIVIDEND"
            )
            qqq_divs = sum(
                event["amount"] for event in qqq["events"]
                if event["type"] == "DIVIDEND"
            )
            market_today = portfolio_engine.get_market_comparison(
                actual["total_value"], voo["total_value"], qqq["total_value"], paths,
            )
            gainers, losers, pct_gainers, pct_losers = portfolio_engine.get_gainers_losers(
                portfolio_summary, paths
            )
            return render_template(
                "index.html",
                portfolios=portfolios,
                portfolio_id=portfolio_id,
                portfolio_name=portfolio_name,
                accounting=accounting,
                price_updates=accounting.get("price_updates", []),
                accounting_error=accounting_error,
                decisions=_decision_rows(accounting),
                portfolio_summary=portfolio_summary,
                history=history,
                market_today=market_today,
                gainers=gainers,
                losers=losers,
                pct_gainers=pct_gainers,
                pct_losers=pct_losers,
                last_updated=portfolio_engine.get_snapshot_price_label(accounting),
                needs_refresh=portfolio_engine.needs_refresh(paths),
                auto_refresh=portfolio_engine.should_auto_refresh(paths),
                portfolio=[], shadow_voo=[], shadow_qqq=[], columns=[], shadow_columns=[],
                portfolio_value=actual["total_value"], voo_value=voo["total_value"],
                qqq_value=qqq["total_value"], portfolio_divs=portfolio_divs,
                voo_divs=voo_divs, qqq_divs=qqq_divs,
                portfolio_invested=actual["cumulative_contributions"],
                voo_invested=voo["cumulative_contributions"],
                qqq_invested=qqq["cumulative_contributions"],
            )
        # Never fall through to the legacy shadow calculation for an event
        # ledger. Without a last-known-good snapshot, show an explicit empty
        # state and the replay error until the data is corrected/refreshed.
        return render_template(
            "index.html",
            portfolios=portfolios, portfolio_id=portfolio_id,
            portfolio_name=portfolio_name, accounting=None,
            accounting_error=accounting_error, decisions=[],
            portfolio_summary=[], history=[], market_today=None,
            gainers=[], losers=[], pct_gainers=[], pct_losers=[],
            last_updated=portfolio_engine.get_last_updated(paths),
            needs_refresh=portfolio_engine.needs_refresh(paths),
            auto_refresh=portfolio_engine.should_auto_refresh(paths),
            portfolio=[], shadow_voo=[], shadow_qqq=[], columns=[], shadow_columns=[],
            portfolio_value=0, voo_value=0, qqq_value=0,
            portfolio_divs=0, voo_divs=0, qqq_divs=0,
            portfolio_invested=0, voo_invested=0, qqq_invested=0,
        )

    manual_divs = portfolio_engine.manual_dividends_by_ticker(paths)
    port_df, portfolio_value, portfolio_divs = portfolio_engine.enrich_portfolio(
        port_df, splits_df, dividends_df, current_prices, manual_dividends=manual_divs)
    shadow_voo_df, voo_value, voo_divs = portfolio_engine.enrich_portfolio(
        shadow_voo_df, splits_df, dividends_df, current_prices)
    shadow_qqq_df, qqq_value, qqq_divs = portfolio_engine.enrich_portfolio(
        shadow_qqq_df, splits_df, dividends_df, current_prices)

    # Chart from cached daily values (no computation on the fast path). If the
    # cache is empty but we have price history and holdings — e.g. a new
    # portfolio, or just after caches were cleared while prices are still fresh
    # (so no auto-refresh fires) — rebuild it once so the chart isn't blank.
    history = portfolio_engine.get_cached_daily_values(paths)
    if not history and not port_df.empty and os.path.exists(prices_path):
        try:
            history = portfolio_engine.compute_daily_values(paths)
        except Exception:
            history = []
    columns = portfolio_engine.COLUMNS + ["CURRENT_SHARES", "CURRENT_VALUE", "TOTAL_DIVIDENDS", "TOTAL_RETURN", "GAIN_LOSS", "VS_VOO", "VS_QQQ", "IRR"]
    shadow_columns = portfolio_engine.COLUMNS + ["CURRENT_SHARES", "CURRENT_VALUE", "TOTAL_DIVIDENDS", "TOTAL_RETURN", "GAIN_LOSS"]
    port_df = portfolio_engine.add_comparison_columns(port_df, shadow_voo_df, shadow_qqq_df)
    portfolio_summary = portfolio_engine.portfolio_summary(port_df)
    market_today = portfolio_engine.get_market_comparison(
        portfolio_value + portfolio_divs,
        voo_value + voo_divs,
        qqq_value + qqq_divs,
        paths,
    )
    gainers, losers, pct_gainers, pct_losers = portfolio_engine.get_gainers_losers(portfolio_summary, paths)
    return render_template(
        "index.html",
        portfolios=portfolios,
        portfolio_id=portfolio_id,
        portfolio_name=portfolio_name,
        portfolio=port_df.to_dict("records") if not port_df.empty else [],
        portfolio_summary=portfolio_summary,
        shadow_voo=shadow_voo_df.to_dict("records") if not shadow_voo_df.empty else [],
        shadow_qqq=shadow_qqq_df.to_dict("records") if not shadow_qqq_df.empty else [],
        columns=columns,
        shadow_columns=shadow_columns,
        portfolio_value=portfolio_value,
        voo_value=voo_value,
        qqq_value=qqq_value,
        portfolio_divs=portfolio_divs,
        voo_divs=voo_divs,
        qqq_divs=qqq_divs,
        portfolio_invested=port_df["TOTAL_VALUE"].sum() if not port_df.empty else 0.0,
        voo_invested=shadow_voo_df["TOTAL_VALUE"].sum() if not shadow_voo_df.empty else 0.0,
        qqq_invested=shadow_qqq_df["TOTAL_VALUE"].sum() if not shadow_qqq_df.empty else 0.0,
        history=history,
        market_today=market_today,
        gainers=gainers,
        losers=losers,
        pct_gainers=pct_gainers,
        pct_losers=pct_losers,
        last_updated=portfolio_engine.get_last_updated(paths),
        needs_refresh=portfolio_engine.needs_refresh(paths),
        auto_refresh=portfolio_engine.should_auto_refresh(paths),
        accounting=None,
        accounting_error=None,
        decisions=[],
    )


@app.route("/stats")
def stats():
    if prepared_runtime.enabled():
        return render_template('stats.html', **prepared_views.stats(g.prepared_state, request.args.get('portfolio')))
    portfolios = portfolio_engine.list_portfolios()
    portfolio_id = request.args.get("portfolio")
    if portfolios and (not portfolio_id or portfolio_id not in [p[0] for p in portfolios]):
        portfolio_id = portfolios[0][0]

    portfolio_name = None
    stats_result = None
    stats_error = None
    if portfolios:
        portfolio_name = next(n for pid, n in portfolios if pid == portfolio_id)
        try:
            stats_result = portfolio_engine.get_baseball_stats(portfolio_engine.get_paths(portfolio_id), benchmark="VOO")
        except Exception as e:
            stats_error = str(e)

    return render_template(
        "stats.html",
        portfolios=portfolios,
        portfolio_id=portfolio_id,
        portfolio_name=portfolio_name,
        stats=stats_result,
        stats_error=stats_error,
    )


# One worker keeps refresh writes serialized; HTTP requests only start/poll work.
# The deployment explicitly uses one Gunicorn worker so job state is shared.
_refresh_executor = ThreadPoolExecutor(max_workers=1)
_refresh_lock = Lock()
_refresh_jobs = {}


@app.post("/refresh/start")
def start_refresh():
    with _refresh_lock:
        for job_id, future in _refresh_jobs.items():
            if not future.done():
                return jsonify(status="running", job_id=job_id), 202
        portfolios = portfolio_engine.list_portfolios()
        job_id = uuid4().hex
        # Retain recent completed results for clients still polling.
        while len(_refresh_jobs) >= 32:
            del _refresh_jobs[next(iter(_refresh_jobs))]
        _refresh_jobs[job_id] = _refresh_executor.submit(
            _refresh_all_portfolios, portfolios)
    return jsonify(status="running", job_id=job_id), 202


@app.get("/refresh/status/<job_id>")
def refresh_status(job_id):
    with _refresh_lock:
        future = _refresh_jobs.get(job_id)
    if future is None:
        return jsonify(status="error", message=(
            "Refresh interrupted by a server restart or expired. Reload to try again.")), 404
    if not future.done():
        return jsonify(status="running", job_id=job_id), 202
    try:
        return jsonify(future.result())
    except Exception:
        app.logger.exception("Background portfolio refresh failed")
        return jsonify(status="error", message="Unable to refresh prices. Reload to try again."), 500


@app.route("/refresh")
def refresh():
    """Trigger data refresh — called by the Refresh button."""
    try:
        portfolio_id = request.args.get("portfolio")
        portfolios = portfolio_engine.list_portfolios()
        if not portfolios:
            return jsonify({"status": "ok", "message": "No portfolios"})
        force = request.args.get("force") == "1"
        if request.args.get("all") == "1":
            return jsonify(_refresh_all_portfolios(portfolios, force=force))
        if not portfolio_id or portfolio_id not in [p[0] for p in portfolios]:
            portfolio_id = portfolios[0][0]
        paths = portfolio_engine.get_paths(portfolio_id)
        result = (portfolio_engine.refresh_data(paths, force=True) if force
                  else portfolio_engine.refresh_data(paths))
        return jsonify(result)
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)})


if __name__ == "__main__":
    app.run(debug=True, port=5001)
