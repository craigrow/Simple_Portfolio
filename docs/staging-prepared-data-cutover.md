# Staging prepared-data cutover

Prepared December 16, 2026. This runbook does not authorize deployment.

## Inputs

- Feature branch: `feature/offline-data-runtime`, based on staging `6dc7e9f`.
- Candidate: the private review directory's `published-payments-candidate.json`.
- Release ID: `5fbc85850fa9e6f914d50fe800b240175bd7d89429ff91a758ec7bdf6eacc2f8`.
- Private review/backup directory: `/Users/craigrow/craigrow-code/Simple-Portfolio/portfolios/offline_archive/backup_2026-12-16`.
- Runtime destination: `/data/prepared`; set `PORTFOLIO_DATA_DIR=/data/prepared` for staging only.
- Existing 1 GB disk is sufficient after replacing the archived audit files. No capacity increase is planned.

## Local preparation

Validate the immutable candidate with `offline_data.py validate`. Create an initial runtime state in a new local directory with `offline_data.py publish`; use the resulting `active.json`, not the UAT state (which suppresses automatic refresh). Retain the immutable release locally. Verify its checksum and the source/audit archives. All reconciliation and historical replay occur locally.

## Publication sequence

1. Obtain the requested staging-deployment approval. Confirm the staging branch still matches the tested base; integrate and retest if it advanced.
2. Check remote transaction/configuration/market-source hashes against the exported source manifest. If source data changed, refresh the local export and rebuild locally before continuing. Check the exact audit files against `AUDIT_MANIFEST.json`; refresh the verified local archive if they changed.
3. Stage the small, prepared `active.json` in the service's temporary filesystem and verify its checksum. This does not need free space on `/data`.
4. During a short maintenance window, hold the existing portfolio pricing locks exclusively so the legacy runtime cannot read or regenerate the files being replaced. Only remove the five archived `prices.sqlite3` files and the captured journal after their backup has been verified. Do not remove transaction/configuration/CSV sources or unrecognized sidecars. A changed file set requires a new backup, not a broader deletion pattern.
5. Install the prepared state with an atomic same-filesystem replacement under `/data/prepared`. Verify the installed hash. The roughly 4 MB state fits in the space released by the approximately 926 MiB of obsolete audit files.
6. Deploy the tested feature code to staging with `PORTFOLIO_DATA_DIR=/data/prepared`. Coordinate the lock holder and service replacement so the old runtime cannot resume historical writes between replacement and startup. Keep the production service and environment unchanged.
7. Verify prepared-mode startup, all five dashboards and stats pages, current quote refresh, persistent split-event/reminder state, scheduled payment behavior and free disk space. Confirm no new pricing-audit database is written. Check publication/source identifiers and retain the deployment result in the implementation record.

This sequence requires a brief staging maintenance window. Do not enable prepared mode before its state exists, and do not run historical replay or download repairs on Render.

## Recovery

For a code/startup failure, retain the installed prepared state while diagnosing or reverting compatible feature code. For a prepared-release rollback, publish the prior immutable release using the publisher, preserving later runtime events and split-notice timestamps. Do not overwrite current event state with an old UAT or active-state copy.

If reverting fully to the legacy application is necessary, stop prepared writes, restore the original source/audit files from the verified local archives, remove the staging-only prepared-mode setting, and restore the prior code. Account for any runtime events recorded after cutover before reverting. The legacy audit archive occupies its former space; retain the small prepared state off the disk if required for recovery. Never overwrite newer source transactions during restoration.
