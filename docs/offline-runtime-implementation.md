# Offline data and runtime events — implementation record

Updated December 16, 2026. Branch: `feature/offline-data-runtime`, based on staging `6dc7e9f`.

## Implemented and locally verified

- `PORTFOLIO_DATA_DIR` enables a separate prepared-data path. Normal pages, stats, startup and refresh skip transaction sync, historical replay, historical downloads and pricing-audit database writes.
- `offline_data.py` builds immutable JSON candidates from pinned copies of local inputs. Sources remain unchanged. `validate` checks the content digest and reconciles prepared position and decision values. `publish` installs the candidate under a process-shared lock with an atomic `active.json` replacement. It retains `previous.json` and preserves applicable runtime events and original reminder timestamps when another baseline is published.
- `prepared_runtime.py` values open positions, applies new splits and paid dividends once, and publishes quotes, cash, units, event identities and notices together. A failed portfolio update retains that portfolio's complete previous valuation. A failed file replacement retains all previous bytes.
- Splits preserve original investment, cash, total basis and historical values. Forward and reverse splits normalize cached quotes and prior-session comparisons. Only successfully applied splits create the exact 72-hour message. The original recording timestamp survives retries, restarts, baseline replacement and rollback.
- Payment-date accounting uses explicit `TICKER,EX_DATE,PAY_DATE,AMOUNT` inputs. Entitled sold lots receive later payments; purchases on/after the ex-date do not. Neither runtime nor the builder substitutes an ex-date for a missing payment date.
- The Yahoo adapter requests a bounded action/quote window, with a seven-day overlap and a maximum 45-day catch-up gap. It retains scheduled/unknown dividend records. Missing payment metadata displays a warning and does not post cash. Historical gaps and event revisions require offline review.
- Dashboard history comes from the prepared baseline with the current valuation appended for display. Historical daily statistics are calculated offline. The baseline cutoff is displayed.

The existing data path remains the default until a reviewed baseline is available. `render.yaml` has not been changed to enable migration. No deployment, source transaction update, audit-file deletion or disk expansion has occurred.

## Validation

Full Python suite: **338 passed**. JavaScript suite: **5 passed**. `git diff --check` passes.

Local browser UAT on an isolated synthetic dataset showed `XYZ split 4 for 1 on December 16, 2026`, 40 shares after an original 10-share position, unchanged $1,000 value and cost basis, and 0.00% daily change. The dashboard, chart, holdings and stats rendered through the prepared-data path. The preview server was stopped after verification.

## Data reconciliation in progress

The user chose to reconcile dividend history before migration. All five local caches have only `TICKER,DATE,AMOUNT` dividend records. Those dates are ex-dates. A trial build correctly refused publication; no candidate was activated.

The user explicitly approved querying Stock Analysis with the 22 relevant ticker symbols, without quantities, balances, account identifiers or transactions. Direct downloads returned HTTP 403; public indexed table extracts were retrieved instead. Normalized factual extracts with URLs and acquisition timestamps are in `/private/tmp/dividend-reconciliation-2026-12-16`. These are evidence candidates, not approved cash records.

Initial findings:

- Many cached amounts are rounded to three decimals; current tables have greater precision. These differences must not be confused with a different dividend.
- Several 2026 payments are absent from the older local caches.
- Ferrari's cached April 20, 2026 ex-date is the Milan date. Its NYSE ex-date is April 21; payment is May 5. Confirmed by [Ferrari's SEC-filed announcement](https://www.sec.gov/Archives/edgar/data/1648416/000164841626000050/fnv150426prpostagmex.htm).
- Embraer's July 2, 2026 NYSE ex-date belongs to a distribution payable in 2027, not cash received in July 2026. The [issuer's SEC filing](https://www.sec.gov/Archives/edgar/data/1355444/000129281426003542/embj20260618_6k.htm) specifies May 24, 2027 for Brazilian shares, with ADS payment governed by the depositary. The exact ADS date and final dollar amount must use depositary evidence.
- Foreign/ADR amounts need explicit adjustment-basis and gross/net/FX checks. Stock Analysis labels historical amounts as adjusted for subsequent splits; these cannot be multiplied directly by historical pre-split units.

The local caches are stale: four price histories end September 9, 2026 and VC Money ends October 7. A read-only inspection of staging showed newer histories: Crypto December 16, Foolish December 11, and Fundrise/TQQQ/VC Money December 14. Reconciliation and comparison must use a fresh staging export before any migration is approved. Render currently offers a browser shell but has no SSH public key configured; permission to add the user's existing public key and download a read-only export has been requested.

## Operation once data is reviewed

```
python offline_data.py build --source /private/reviewed-portfolios --as-of YYYY-MM-DD --output /private/releases/candidate.json
python offline_data.py validate /private/releases/candidate.json
python offline_data.py publish /private/releases/candidate.json --runtime /data/prepared
```

Set `PORTFOLIO_DATA_DIR=/data/prepared` only after publishing the matching release. For rollback, publish the previous immutable release through the same publisher; do not copy an old `active.json` over current event state. Retain release files and evidence outside the app.

Before cutover: resolve dividend exceptions, compare all five portfolios against staging, obtain review of material data corrections, verify sufficient persistent disk space, repeat local UAT against the candidate, and request the required staging-deployment approval. Historical audit databases must be archived and verified before any separately approved cleanup.
