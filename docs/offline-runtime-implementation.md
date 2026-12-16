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

Full Python suite: **346 passed**. JavaScript suite: **5 passed**. `git diff --check` passes.

Local browser UAT on an isolated synthetic dataset showed `XYZ split 4 for 1 on December 16, 2026`, 40 shares after an original 10-share position, unchanged $1,000 value and cost basis, and 0.00% daily change. The dashboard, chart, holdings and stats rendered through the prepared-data path. The preview server was stopped after verification.

## Staging snapshot and draft reconciliation

The approved ED25519 public key was added to Render, and a read-only staging source export was captured December 16, 2026. All 88 file hashes match its manifest. No remote source data was changed. The stale local caches are not used for this migration.

The fresh snapshot contains 354 relevant cached dividend events across 31 symbols. Public payment tables cover them after one explicit Ferrari NYSE ex-date correction. The review draft has 359 records, including five previously absent events, and schedules six payments after the December 15 cutoff. Its per-share amounts restore ex-date units using later split factors. Existing amounts retain their numerical precision and provider convention; rounded older tables supply dates only. Manual dividend receipts remain authoritative.

The offline coverage check now ignores events before ownership, retains checks for sold holdings, and accepts a corrected source ex-date only with an explicit alias, reason and evidence URL. No fuzzy date matching or source-cache modification occurs. The history includes a valuation at the published cutoff, even when market prices are carried from an earlier session. The builder exports live quotes only for open positions and benchmarks; scheduled payments for eligible closed positions still post without a current security quote.

The draft builds and passes structural validation for all five portfolios. It remains **unapproved and unpublished**. A comparison at the same cutoff isolates dividend changes from stale saved staging totals. All four previously approved December purchases are present, including one consolidated ANT purchase; no duplicate recent same-day/security purchase groups were found.

Foreign dividend sources disagree about gross, withholding and FX conventions. The review asks whether to retain the existing provider/gross amount convention or require actual brokerage cash records before migration. Public tables cannot prove account-specific net cash. Provisional future EMBJ and TSM USD amounts are explicitly held: reaching the reported payment date will not credit cash; runtime displays an offline-confirmation warning if still unresolved. A later reviewed release must confirm the amount.

The private review packet is `/Users/craigrow/craigrow-code/Simple-Portfolio/portfolios/offline_archive/backup_2026-12-16/review/REVIEW.md`. It contains proposed rows, same-cutoff comparisons, foreign-amount sensitivity, sources and the final candidate filename. Public extracts remain in `/Users/craigrow/craigrow-code/Simple-Portfolio/portfolios/offline_archive/backup_2026-12-16/public-evidence`. Raw portfolio evidence is not committed to this branch.

Staging has zero available persistent-disk space. Its old pricing-audit databases occupy about 926 MiB. A separate read-only audit export is complete: all six file hashes match and all five databases pass SQLite integrity checks on disposable copies. The archive and manifest are saved in the git-ignored `portfolios/offline_archive/backup_2026-12-16` directory of the original checkout, alongside the source archive and private review packet. Cleanup requires a verified archive and explicit approval; no files have been deleted and no disk expansion has been made. Publishing needs room for the approximately 4 MB state plus atomic replacements and rollback copies.

## Final local checks

The five draft dashboards and five stats routes return HTTP 200 without historical replay. Browser UAT confirms the dashboard chart, holdings and stats. ISO-date parsing now avoids repeated pandas inference while preserving the established annualized-return formula. Local page rendering was approximately 4–64 ms in the unrestricted preview process; this is a local observation, not a staging benchmark. The prepared statistics label now accurately states that the preserved daily-value method includes cash flows.

## Operation once data is reviewed

```
python offline_data.py build --source /private/reviewed-portfolios --as-of YYYY-MM-DD --output /private/releases/candidate.json
python offline_data.py validate /private/releases/candidate.json
python offline_data.py publish /private/releases/candidate.json --runtime /data/prepared
```

Set `PORTFOLIO_DATA_DIR=/data/prepared` only after publishing the matching release. For rollback, publish the previous immutable release through the same publisher; do not copy an old `active.json` over current event state. Retain release files and evidence outside the app.

Before cutover: resolve dividend exceptions, compare all five portfolios against staging, obtain review of material data corrections, verify sufficient persistent disk space, repeat local UAT against the candidate, and request the required staging-deployment approval. Historical audit databases must be archived and verified before any separately approved cleanup.
