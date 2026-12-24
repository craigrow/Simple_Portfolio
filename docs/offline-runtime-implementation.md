# Offline data and runtime events — implementation record

Updated December 16, 2026. Branch: `feature/offline-data-runtime`, based on staging `6dc7e9f`.

## Implemented and locally verified

- `PORTFOLIO_DATA_DIR` enables a separate prepared-data path. Normal pages, stats, startup and refresh skip transaction sync, historical replay, historical downloads and pricing-audit database writes.
- `offline_data.py` builds immutable JSON candidates from pinned copies of local inputs. Sources remain unchanged. `validate` checks the content digest and reconciles prepared position and decision values. `publish` installs the candidate under a process-shared lock with an atomic `active.json` replacement. It retains `previous.json` and preserves applicable runtime events and original reminder timestamps when another baseline is published.
- `prepared_runtime.py` values open positions, applies new splits and paid dividends once, and publishes quotes, cash, units, event identities and notices together. A failed portfolio update retains that portfolio's complete previous valuation. A failed file replacement retains all previous bytes.
- Splits preserve original investment, cash, total basis and historical values. Forward and reverse splits normalize cached quotes and prior-session comparisons. Only successfully applied splits create the exact 72-hour message. The original recording timestamp survives retries, restarts, baseline replacement and rollback.
- Payment-date accounting uses explicit `TICKER,EX_DATE,PAY_DATE,AMOUNT` inputs. Entitled sold lots receive later payments; purchases on/after the ex-date do not. Neither runtime nor the builder substitutes an ex-date for a missing payment date.
- The Yahoo adapter requests a bounded action/quote window, with a seven-day overlap and a maximum 45-day catch-up gap. It retains scheduled/unknown dividend records. Until a matching payment date arrives, the dividend stays pending without posting cash or changing refresh status. Historical gaps and event revisions require offline review.
- Dashboard history comes from the prepared baseline with the current valuation appended for display. Historical daily statistics are calculated offline. The baseline cutoff is displayed.

The existing data path remains the default until a reviewed baseline is available. `render.yaml` has not been changed to enable migration. No deployment, source transaction update, audit-file deletion or disk expansion has occurred.

## Validation

Full Python suite: **353 passed**. JavaScript suite: **5 passed**. `git diff --check` passes.

Local browser UAT on an isolated synthetic dataset showed `XYZ split 4 for 1 on December 16, 2026`, 40 shares after an original 10-share position, unchanged $1,000 value and cost basis, and 0.00% daily change. The dashboard, chart, holdings and stats rendered through the prepared-data path. The preview server was stopped after verification.

## Staging snapshot and draft reconciliation

The approved ED25519 public key was added to Render, and a read-only staging source export was captured December 16, 2026. All 88 file hashes match its manifest. No remote source data was changed. The stale local caches are not used for this migration.

The fresh snapshot contains 354 relevant cached dividend events across 31 symbols. Public payment tables cover them after one explicit Ferrari NYSE ex-date correction. The review draft has 359 records, including five previously absent events, and schedules six payments after the December 15 cutoff. Its per-share amounts restore ex-date units using later split factors. Under the user’s final policy, published payment-table amounts replace cached estimates. Rounded older tables supply dates only where the cached provider amount has greater precision. Manual dividend receipts remain authoritative.

The offline coverage check now ignores events before ownership, retains checks for sold holdings, and accepts a corrected source ex-date only with an explicit alias, reason and evidence URL. No fuzzy date matching or source-cache modification occurs. The history includes a valuation at the published cutoff, even when market prices are carried from an earlier session. The builder exports live quotes only for open positions and benchmarks; scheduled payments for eligible closed positions still post without a current security quote.

The published-payment candidate builds and passes structural validation for all five portfolios. It remains **unpublished**, ready for the final staging deployment decision after local checks. A comparison at the same cutoff isolates dividend changes from stale saved staging totals. All four previously approved December purchases are present, including one consolidated ANT purchase; no duplicate recent same-day/security purchase groups were found.

The user resolved the dividend policy: published payment dates and amounts are assumed paid on those dates. Brokerage statements, withholding reconciliation and broker-specific net-cash confirmation are not part of this application or the offline update pipeline. The final candidate uses published per-share amounts (restored to ex-date units), including the foreign payments. All six future payments are scheduled; none are credited before payment. The earlier provisional holds on EMBJ and TSM have been removed because published information is sufficient under this policy. The generic provisional-data guard remains available for inputs explicitly marked incomplete, not as a requirement for broker confirmation.

Reviewed baseline dividends take precedence over overlapping provider observations. Repeated rounded amounts or a different provider calendar cannot change a published payment date/amount, double-credit cash, or block current-price refresh. New splits retain revision checks and exactly-once processing.

The private review packet is `/Users/craigrow/craigrow-code/Simple-Portfolio/portfolios/offline_archive/backup_2026-12-16/review/REVIEW.md`. It contains proposed rows, same-cutoff comparisons, foreign-amount sensitivity, sources and the final candidate filename. Public extracts remain in `/Users/craigrow/craigrow-code/Simple-Portfolio/portfolios/offline_archive/backup_2026-12-16/public-evidence`. Raw portfolio evidence is not committed to this branch.

Staging has zero available persistent-disk space. Its old pricing-audit databases occupy about 926 MiB. A separate read-only audit export is complete: all six file hashes match and all five databases pass SQLite integrity checks on disposable copies. The archive and manifest are saved in the git-ignored `portfolios/offline_archive/backup_2026-12-16` directory of the original checkout, alongside the source archive and private review packet. The agreed approach is to replace the obsolete Render audit files with the local dataset using this verified local archive for recovery. No extra disk capacity is needed or planned. No files have been deleted yet. Publishing needs room for the approximately 4 MB state plus atomic replacements and rollback copies.

## Final local checks

The five draft dashboards and five stats routes return HTTP 200 without historical replay. Browser UAT confirms the dashboard chart, holdings and stats. ISO-date parsing now avoids repeated pandas inference while preserving the established annualized-return formula. Local page rendering was approximately 4–64 ms in the unrestricted preview process; this is a local observation, not a staging benchmark. The prepared statistics label now accurately states that the preserved daily-value method includes cash flows.

## Operation once data is reviewed

```
python offline_data.py build --source /private/reviewed-portfolios --as-of YYYY-MM-DD --output /private/releases/candidate.json
python offline_data.py validate /private/releases/candidate.json
python offline_data.py publish /private/releases/candidate.json --runtime /data/prepared
```

Set `PORTFOLIO_DATA_DIR=/data/prepared` only after publishing the matching release. For rollback, publish the previous immutable release through the same publisher; do not copy an old `active.json` over current event state. Retain release files and evidence outside the app.

Before cutover: use the completed local comparisons and UAT, verify the backup manifest against the current remote files, replace the obsolete audit files, and publish the prepared dataset. Request the required staging-deployment approval before merging/deploying. Do not expand the disk or perform historical reconciliation on Render.

The [staging cutover runbook](staging-prepared-data-cutover.md) records the ordered local preparation, publication, maintenance-window and recovery steps.

## UAT correction: daily change with uneven quote timing

A live Foolish refresh exposed a production case the original comparison rule rejected: PRYMY still had the previous session’s close while the other holdings had current-session quotes. The shared view now anchors the comparison to matching benchmark sessions, uses current/prior-close pairs for current holdings, and holds a previous-session closing quote unchanged with an explicit pending-quote note. It never substitutes that stale quote’s own older prior close. Static valuations remain constant and are identified. Older or incompatible sessions produce a visible unavailable card instead of removing Today’s Change or inventing a return.

Regression coverage includes pending quotes, splits while a quote is pending, static holdings, missing baselines and misaligned sessions. No data patch or ticker-specific exception is used. Browser verification against the isolated live-data UAT server showed the restored card and the explicit PRYMY pending-quote note. The server remains running for user UAT; staging has not been deployed.
