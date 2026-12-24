# Offline portfolio data validation and lightweight runtime processing

**Status:** Design agreed; implementation and dividend reconciliation in progress.
**Updated:** December 16, 2026.
**Scope:** Data preparation, publication, runtime valuation, and migration. No application changes, deployments, data cleanup, or disk expansion are authorized by this document.

## Implementation checkpoint — December 16, 2026

Work is isolated on `feature/offline-data-runtime`, based on staging `6dc7e9f`. The feature includes current-session split checks and persistent 72-hour reminders, plus an opt-in prepared-data reader, offline builder/publisher, atomic runtime quote/event state, and explicit payment-date dividend accounting. The existing path remains the default pending data reconciliation and migration. No feature code has been merged or deployed.

Validation: 353 Python tests and 5 JavaScript tests pass. Local browser UAT confirms split-adjusted units, unchanged value and cost basis, a correct 0.00% daily comparison, and the exact reminder. Live-data UAT also confirms the daily-change card with a delayed holding quote. See [the implementation record](docs/offline-runtime-implementation.md) for concrete interfaces, coverage and limits.

The user has now requested dividend-history reconciliation before migration. A verified read-only staging export now supplies the source data. The user clarified that published dividend payments are authoritative: no brokerage-statement confirmation or withholding reconciliation is required. The local candidate uses published amounts restored to ex-date share units and assumes payment on each published payment date. Future payments stay scheduled until that date. See the implementation record for the completed local validation and staging cutover procedure. No daily offline job is required.

## Current design decisions — December 16, 2026

This document incorporates the agreed separation between offline historical validation and normal runtime processing. The sections below use the same boundary; daily offline certification is not required.

- Keep data quality, historical auditing and reconciliation offline. Run that work when adding transactions or on demand, and publish validated data afterward.
- Keep the app light: fetch current prices, calculate values from cached data, and display results. Monitor only splits and dividends; account for dividends when paid. Broader corporate-action monitoring is outside the current scope.
- Process new splits at runtime before using quotes on the new share basis. Apply each event exactly once to affected open positions and benchmark units. Adjust per-share basis and comparison baselines consistently while preserving total basis, invested capital, cash, original transactions and closed decisions.
- Commit split adjustments and the event record atomically. Preserve existing historical prices and historical portfolio values; do not clear history or initiate a full historical download when a split occurs. Retain the last complete valuation if processing fails.
- Published offline data must identify incorporated events so replacing a baseline cannot apply a split or paid dividend twice.

### Split reminder

After a split is successfully recorded and applied, display an informational message on the affected portfolio page:

> XYZ split X for Y on [DATE]

Use the security's display symbol, the new-share count for **X**, the old-share count for **Y**, and the split's effective date for **[DATE]**. For example, a forward split reads “XYZ split 4 for 1 on December 16, 2026”; a reverse split reads “XYZ split 1 for 10 on December 16, 2026”. Preserve a provider-supplied ratio when available; never reverse its meaning.

Show the message for **72 elapsed hours from the first successful recording/application**, not from the effective date or the user's first visit. This gives late-detected events the full reminder period. Persist the event's recording time in UTC and derive expiry from it. Refreshes, retries, restarts, and offline baseline publication must not reset the timer or discard an unexpired reminder. Do not generate new reminders merely by importing historical splits already incorporated into a validated baseline.

Place the notice near the portfolio summary. Show separate notices when multiple splits are active, including a benchmark split affecting that portfolio. Deduplicate by event identity within each page. At expiry, stop displaying the notice; retain the event record needed to prevent duplicate processing. If a page remains open, remove the notice when its expiry is reached.

The notice is a reminder that the user may request an offline audit if concerned about pricing. It does not trigger an audit, block use of the app, or claim an audit has been performed. An event that fails to apply must produce an update-pending warning rather than this successful-recording notice.

Acceptance checks: exact message content for forward/reverse splits; effective date distinct from recording time; full 72-hour duration for delayed detection; visibility just before expiry and absence at/after expiry; no timer reset on retries/restarts or baseline replacement; multiple-event handling; and no success notice following a failed atomic update.

## 1. Recommendation

Keep data and the application separate. Validate and audit historical transactions, prices, splits and paid dividends offline when adding transactions or on demand. Publish validated data as the application baseline. At runtime, the app fetches latest prices, processes new splits and paid dividends, calculates values from cached data, and displays results. It does not audit or repair history during a refresh.

“Offline” means outside the web service and its request/background-refresh lifecycle. Acquisition steps may use the internet. Once evidence is captured, validation and calculation must run reproducibly without network access. An operator runs this process as part of transaction updates or when an audit is requested. A scheduled offline runner is optional future work, not a prerequisite for current valuations.

Publish a complete, versioned data bundle and retain a previous release for rollback. Keep data promotion independent of application-code promotion. Start with a simple private file publication mechanism; a dedicated artifact service is optional. Keep source evidence and historical audit storage outside the app. The app retains only its small operational event journal, current state and bounded caches.

Preserve the cash and benchmark rules in [Sell_Transactions_Design.md](Sell_Transactions_Design.md), with the explicitly agreed payment-date treatment for dividends: credit cash when paid, not on declaration or ex-date. Reconcile any existing date-policy differences offline before publication. This proposal would supersede the runtime recomputation and database-first recommendations in [Data_Architecture_Plan.md](Data_Architecture_Plan.md) if accepted. It does not require Postgres, a transaction editor in the website, or a new financial model.

## 2. Why change the boundary?

The deployed implementation does work on page loads and refreshes that belongs in data preparation:

| Existing area | Current responsibility | Proposed destination |
|---|---|---|
| `app.py:index` | Sync inputs, replay accounting, persist snapshots, potentially rebuild charts | Read a prepared release and an optional current valuation overlay |
| `portfolio_engine.py:_refresh_data_staged` | Sync transactions, splits and dividends; persist pricing generations; recompute history and accounting | Move historical work offline; retain incremental splits, paid dividends and current quotes at runtime |
| `pricing_sources.py:persist_generation` | Append observations for each source generation to `prices.sqlite3` | Offline evidence store |
| `portfolio_replay.py` | Reconstruct cash, lots, benchmark positions, and histories | Pure offline calculation library |
| `init_data.py` | Copy ledgers, seed caches, sync and sometimes fetch initial history | Validate and activate a compatible prepared bundle |
| Current-price acquisition | Retrieve quotes | Small runtime quote adapter |

Evidence examined: production commit `a930065` and staging commit `6dc7e9f`, plus the existing design documents and local working tree. These code lines differ across branches; implementation must start from a fresh inventory rather than replacing local work wholesale.

On December 15, staging's `/data` filesystem reported 100% usage with about 324 KB available. Pricing databases occupied approximately 925 MB, including about 736 MB for Foolish. SQLite reported no free pages in these databases. This supports moving audit storage out of the service; it does not establish that every recorded observation is redundant or safe to delete.

The observed split-related failures motivating the runtime requirements were mismatched price/share bases causing chart spikes, a false 75% daily loss around a reported 4-for-1 EMBJ split, deletion of usable historical prices followed by an incomplete provider backfill, and one historical rebuild failure preventing successful portfolio refreshes from displaying. The deletion mechanism was reproduced locally; the exact original production history-loss sequence was not established. See [Bug_Log.md](Bug_Log.md). These findings do not establish a separate paid-dividend accounting error. Runtime split tests must reproduce these cases without requiring a comprehensive historical audit first.

## 3. Responsibilities and ownership

| Concern | Offline process | Running application |
|---|---|---|
| Broker records and screenshot interpretation | Capture evidence; propose changes for review | None |
| Duplicate detection and same-day consolidation | Reconcile complete source records | None |
| Historical prices and adjustment basis | Acquire, reconcile, approve exceptions | Read prepared chart values only |
| Historical splits, paid dividends, cash and contributions | Validate and reconcile into the baseline | Read prepared state |
| New splits and paid dividends | Reconcile applied events at the next offline update | Monitor and apply once to the operational state |
| Actual and benchmark histories | Build and validate | Display |
| Current positions and open-decision units | Derive the baseline as of an explicit cutoff | Apply new splits, then multiply current units by compatible quotes |
| Current returns and XIRR | Export baseline components and dated cash flows | Incorporate new paid dividends and evaluate current terminal values |
| Current quote failures | No historical repair triggered | Retain last compatible quote and show its date |
| Audit evidence and historical revisions | Retain outside the app; explain release differences | Display a short release/freshness label |
| Runtime integrity | Produce trusted inputs | Check bundle integrity, compatibility and quote shape |

“Assume correct” removes business-data reconciliation from the app. It does not remove basic file-integrity, version, or malformed-quote checks.

## 4. Source records and the transaction SOP

Keep the current editable source ledgers during the first migration. Do not combine this project with a source-database migration. Every source revision has a stable identity and a digest. Broker evidence and account mappings remain private; screenshots and account identifiers do not belong in served bundles.

The proposed workflow is:

1. Read the complete relevant ledgers and available source evidence. Identify the authoritative source revision; a stale local branch is not the duplicate-check baseline.
2. Prepare an in-memory or temporary proposal. Compare broker execution IDs when available and otherwise use account, security, action, trade date, shares and amount. A visually repeated amount alone is not sufficient evidence of duplication.
3. Consolidate same-security, same-day purchases within the same portfolio/account. Preserve underlying executions and their IDs in the offline evidence mapping. Never combine different accounts, a buy with a sell, or sells belonging to different lot references.
4. Present proposed additions, updates, skipped duplicates, inferred dates, shares and total amounts **before changing tracked ledgers, committing, pushing, or publishing**.
5. After approval, apply the exact proposal, build the candidate dataset, and validate it. If reconciliation changes the approved facts or economic interpretation, return the changed proposal for review.
6. Publish the validated bundle to staging; check its display and release ID; then promote the same bytes to production and verify the display.

For consolidation, use summed quantity and summed authoritative cash amount. Derive effective unit price as amount divided by quantity using decimal arithmetic. Preserve broker rounded display prices as evidence, not as a way to reconstruct cash inaccurately. The canonical model should carry cash amount explicitly; the current CSV price/share schema remains an import adapter until a separately reviewed schema migration.

Example approved in this chat: December 8 ANT purchases of 8.000 shares for $913.12 and 0.891 shares for $101.72 become **one buy: 8.891 shares for $1,014.84**, effective price approximately $114.142391182094252615.

If a later import adds a previously unseen execution to an existing same-day purchase, propose an update to the existing consolidated transaction, preserving its ID and rebuilding downstream results. Do not append a second consolidated row. Preserve original execution order separately: changing same-day order can change which purchase uses available cash and how decision benchmarks are allocated. Flag cases involving intervening sells or ambiguous sequencing for review instead of silently changing economic behavior. Existing historical lots and sell references must not be renumbered by a bulk consolidation.

## 5. Offline acquisition, validation and calculation

### Acquisition and evidence

Capture broker transactions, approved manual valuations, official historical closes, splits, distributions and instrument mappings as source records with acquisition timestamps, effective dates and provider identifiers. Instrument identity must distinguish symbol changes, exchanges, currencies, and pre-listing versus listed units. Reuse market data across portfolios rather than fetching and storing identical histories repeatedly.

Historical prices must have an explicit adjustment basis. Continue using unadjusted closes with separately applied splits and dividends under the existing accounting policy. Never silently substitute adjusted closes or treat an execution price as an official close. Manual/private assets and VCX's pre-listing acquisition-cost valuation require explicit dated policies; acquisition cost is labeled as such, not presented as independently observed market value.

Store raw evidence once by content digest, with small manifests referencing it. Store normalized observations once per instrument/date/type/revision. A revision references the prior record and explains the correction. Avoid copying the complete historical universe for every refresh or build. Maintain at least one verified backup outside the build machine; storage location, access and retention must be selected before migration cleanup.

### Build stages

1. Pin source, price-policy, accounting-policy and builder versions.
2. Validate source schemas, stable IDs, account mappings, dates, positive finite quantities/prices, cash amounts, and sell-lot references.
3. Reconcile sources and corporate actions. Produce explicit exceptions for missing evidence, incompatible prices, duplicate events, unsupported transactions or unexplained balance differences.
4. Resolve required historical prices under a versioned policy. Never use future prices. Preserve the existing prior-close rule for weekend/holiday benchmark events: most recent settled close within seven calendar days. Intraday quotes do not satisfy a required settled close.
5. Replay actual cash and positions, continuous VOO/QQQ benchmarks, and purchase-level decision benchmarks. Preserve the existing event ordering and entitlement rules; post dividends on payment dates. Report any difference caused by correcting a prior dividend-date policy.
6. Calculate finalized historical values, returns, closed-decision results and daily statistics. Derive live valuation inputs for open positions and decisions.
7. Reconcile outputs internally and against broker balances where supplied. Lack of a broker balance is an explicit coverage limitation, not a claim of completed broker reconciliation.
8. Emit a review report, validation result, and immutable runtime bundle. Never overwrite the active bundle during a build.

Required invariants include nonnegative actual cash within the established posting tolerance; valid sell quantities; identical external-contribution streams for actual/VOO/QQQ; no decision assets counted in portfolio totals; and no distribution counted both in cash and again in terminal portfolio value. Closed sale quantities and proceeds remain frozen; eligible dividends paid afterward are credited and attributed on payment as described in section 8. Preserve complete-lot-sale and unsupported-withdrawal constraints until separately redesigned.

Historical corrections rebuild every affected downstream value. The report separates new transactions, corrected prices/actions, policy changes, and resulting financial differences. No unexplained difference is accepted as a migration side effect.

## 6. Runtime bundle contract

Start with UTF-8 JSON metadata and typed decimal-string monetary fields, plus CSV daily series. This is easy to inspect locally and requires no new database service. The contract can later use a different encoding without moving calculations back online.

```text
release/<release_id>/
  manifest.json
  instruments.json
  incorporated_events.json
  portfolios/<portfolio_id>/
    summary.json
    positions.json
    decisions.json
    cash_flows.json
    transactions.json
    daily_values.csv
    historical_stats.json
```

| File | Required contents |
|---|---|
| Manifest | Schema version, minimum compatible app version, release ID, parent release, source digest, builder/policy versions, build time, validation result, per-file digests and sizes |
| Instruments | Stable IDs, quote-provider symbols, currency, market calendar, manual/market mode and baseline share basis |
| Incorporated events | Stable identities and revisions of splits and paid dividends already reflected in the bundle |
| Summary | Cash, net external capital, realized results, distributions, baseline values and dates, finalized total and status |
| Positions | Baseline units, cost basis, baseline valuation, ownership scope and share-basis identifier |
| Decisions | Stable purchase/lot IDs, open quantities, paired benchmark units, attributed distributions, entitlement information for payments after a sale, and closed-decision results |
| Cash flows | Prepared portfolio contribution streams and decision distribution streams; no replay instructions |
| Transactions | Approved consolidated display rows and IDs, excluding raw broker evidence |
| Daily values | Finalized, aligned actual/benchmark series with date-specific completeness flags |
| Historical statistics | Completed-session daily-win counts and other history-dependent results |

The bundle explicitly distinguishes `transactions_through`, `accounting_through`, `history_through`, and incorporated event identities. Runtime state separately records successful split/dividend checks and quote times. A single “last updated” timestamp is insufficient. Include the latest certified valuation for every position so the website starts without a network call. Do not ship `prices.sqlite3`, full market-price evidence, reconciliation work files, or raw screenshots.

Content identity is a hash of the canonical payload and input/policy versions; volatile build timestamps live in release metadata and do not defeat reproducibility checks. The release manifest is published through an authenticated channel. File hashes detect corruption but do not themselves establish who authorized a release.

## 7. What the running app calculates

On a page load, read the active bundle, applied runtime events and the latest compatible quote snapshot. Do not fetch historical price series, run full accounting replay, or scan source ledgers. Refresh checks new splits and paid dividends before publishing current valuations, and obtains latest quotes for held instruments, open decision benchmark instruments and portfolio benchmarks, deduplicated across portfolios. Closed-only instruments need no current quote, but may still have an eligible dividend payment to receive.

For the baseline plus successfully applied runtime events:

```text
market value = current split-adjusted units × compatible quote
portfolio value = sum(position market values) + current cash
portfolio gain = portfolio value − prepared net external contributions
```

Use prepared decision inputs for decision total return, batting average and slugging. Current cash includes baseline cash plus newly paid eligible dividends; do not add lifetime dividends again to portfolio value. Closed sale proceeds and quantities do not change because of subsequent splits. A dividend paid after sale may still be owed based on the recorded entitlement; update its distribution attribution without reopening the position. Daily-win history remains at the published historical cutoff. Solve current XIRR using baseline flows, applicable newly paid decision distributions and the live terminal value; use the existing solver's undefined/multiple-root policy rather than manufacturing a result. Paid dividends are internal cash flows, not new portfolio contributions.

Published historical chart points are immutable during runtime event processing. A separately labeled latest estimate may be displayed beside it or as a distinct provisional point, never saved as a finalized close. Period returns and “today” comparisons require aligned, certified baselines and comparable quote dates. If these are unavailable, show the last validated metric with its date or mark the live metric unavailable. Do not equate a cash-flow-driven change in value with investment return.

Quote snapshots contain instrument ID, price, currency, quote time, receipt time, session type and share-basis compatibility. Keep one current and one previous valid snapshot with bounded operational logs. Coalesce refresh requests and use a process-independent lock if multiple workers are enabled. Event state and compatible valuations publish atomically; each response uses one release ID, one event-state version and one quote snapshot ID. A data-release switch invalidates incompatible cached quotes. Split processing may write the small event journal and current state; it must not rewrite the historical dataset.

Provider errors retain the last compatible price with its true timestamp. Display “Quotes as of …” separately from “Portfolio data through …”. A total composed of differently dated prices is an estimate and must not look like a synchronized current valuation. Manual assets remain at their certified valuation until a new data release.

## 8. Runtime splits and paid dividends

Monitor only splits and dividends for relevant portfolio securities and VOO/QQQ. Do not add monitoring for mergers, spin-offs, rights or other uncommon actions in this scope. Handle unusual situations offline when identified.

### Splits

1. Check events before accepting a new quote basis. Track the last successful check and overlap queries so an outage or a late report cannot silently skip an event. Distinguish a failed check from a successful check with no events.
2. Identify each split by stable instrument identity, effective date and provider event identity where available, recording ratio and revision. Apply on the effective date, not merely when announced. Retries and restarts must not reapply it; a conflicting revision requires offline review.
3. Multiply affected open quantities by the new/old share ratio and divide per-share cost basis by that ratio. Preserve total basis, invested capital, cash, original purchases and closed sale records. Apply the same rule to affected benchmark positions and open decision benchmark units.
4. Normalize comparison baselines to the same share basis as the new quote. Never mix a post-split quantity with an incompatible pre-split price. Preserve cached historical prices and calculated historical portfolio values; no column deletion or full-history redownload is triggered by a split.
5. Commit all affected current state and the processed-event record atomically, with the first successful recording time for the 72-hour notice. If any part fails, keep the last complete valuation and indicate that the update is pending.
6. Flag invalid or conflicting ratios and fractional-share settlements for review. Do not invent broker cash-in-lieu amounts or silently round away holdings. Late-detected events that cannot be safely applied to the cached baseline also require offline review.

The invariant is that a split alone changes units and per-unit prices, not total value or return. Test forward/reverse splits, consecutive events, delayed detection, retries, restarts and interrupted writes. Show the exact split reminder specified at the beginning of this document after successful processing.

### Paid dividends

Treat a published dividend amount and payment date as authoritative and assume it was paid when that date arrives. Do not require brokerage statements, account receipt confirmation, or adjustments for broker-specific withholding or fees. Before the published payment date, keep the dividend scheduled and do not credit cash. Use eligibility and entitled quantity from the relevant historical holding dates, not simply the holdings on the day cash arrives. The baseline and small runtime state must retain the entitlement facts needed for payments received after a sale or across a split. Ex-date and record-date facts may support eligibility, but they do not create spendable cash or a pending-dividend valuation in this design.

Credit actual or benchmark cash once, retain the payment date and amount, and update eligible decision distributions. Benchmark cash follows the existing reinvestment rule at the next actual buy; do not automatically buy more shares on payment. Actual broker reinvestment purchases remain explicit transaction imports. Keep dividends with unknown payment dates pending silently and retry on refresh. Missing entitlement evidence still requires review; do not treat the provider's ex-date as payment confirmation.

A payment associated with a closed decision can update its paid distributions and return without changing its frozen sale proceeds. This payment-date consequence must be covered by the accounting tests. Use the published per-share payment amount consistently for this model. Broker-specific withholding, rounding, fees and receipt reconciliation are outside scope. Missing public payment information still requires resolution from public sources; never invent a payment date. Reviewed baseline payment terms take precedence over overlapping runtime observations from a different provider.

### Small operational journal

Persist event identity, effective/payment date, ratio or amount, source/revision, application status, affected accounts/lots, first successful recording time and resulting state version. Keep one global event identity with application state per affected portfolio. This is the minimum state needed for correct retries and baseline replacement, not a full historical-pricing audit database.

An incoming baseline declares which events it incorporates. Under the update lock, retain/apply only the event effects not already incorporated, preserve unexpired split notices, and switch baseline plus reconciled operational state together. A rollback uses the same rule. Reject ambiguous overlap rather than double-applying events. Offline publication must reconcile a consistent event snapshot; events arriving afterward remain in the runtime overlay.

Runtime checks can run on a lightweight periodic task or refresh with catch-up, without rebuilding history. The exact interval is an implementation choice. No daily offline run, broad corporate-action monitoring or automatic offline audit is required. The historical chart remains complete through its displayed publication cutoff; fresh current valuation does not imply newly audited historical chart points.

## 9. Publication, storage and rollback

Use a simple private publisher to install a validated bundle and update an environment-specific active-release pointer. A separate artifact store is optional if useful for storage and rollback; it is not a prerequisite. The application reads baseline files and writes only its operational event state and bounded current caches. Keep audit evidence and publication credentials outside the public application surface.

Data publication must not merge staging application code into main. Staging and production can run different compatible app versions while using the exact same approved data bundle. Record the app commit, data release ID and displayed totals during verification.

An external deployment step or narrowly scoped loader downloads the candidate, verifies checksums/schema/compatibility and available disk capacity, then atomically switches the active directory pointer. A request pins its release until completion. Reject partial or incompatible bundles and continue serving the prior valid one. On a fresh instance with no valid bundle, show an explicit unavailable state; never rebuild history as a fallback.

Retain active and previous bundles locally, plus at most one bounded incoming candidate. Keep durable release archives and evidence off the web disk. Preflight capacity must account for all three bundles and quote writes; do not rely on the app deleting audit history to make room. Measure actual bundle sizes before setting the storage budget. A first target is under 100 MB for the complete current universe, subject to measurement, with no growth proportional to refresh count.

Rollback atomically selects a retained compatible baseline with the appropriate event overlay, preserves event deduplication and unexpired notices, and invalidates incompatible quotes. Source ledgers and evidence are never rolled back destructively; record which release is being served and why. If a code rollback requires an older schema, select a matching bundle as part of the same operation.

A lower-infrastructure pilot may package the validated bundle with an app image, but that couples every data update to deployment. Do not make that coupling the final architecture. The private file transport and backup location remain implementation choices; no paid service is required or provisioned by this proposal.

## 10. Validation, approvals and release cadence

**Transaction update:** human review of proposed consolidated changes is mandatory before source mutation. Automated offline checks run on the approved candidate. Pure data updates do not require the full application-code test workflow.

**Runtime updates:** fetch latest quotes and process new splits and paid dividends incrementally. These operations do not run a historical audit or publish a new baseline.

**Offline audit:** run when transactions are added or on demand. Missing required evidence blocks a replacement baseline while the app continues using its existing data and runtime event state. Corrections to approved facts, accounting policies or historical results are shown for review before publication. There is no mandatory daily offline release.

**Code or policy change:** follow the repository's full feature/staging/main workflow, including tests and UAT. A policy change is not disguised as a data-only update merely because its outputs are CSV files.

Proposed operator commands, not existing interfaces:

```text
portfolio-data propose <evidence> --base <source-revision>
portfolio-data acquire --through <date>
portfolio-data build --sources <revision> --policy <version> --offline
portfolio-data validate <candidate>
portfolio-data report <candidate> --compare <active-release>
portfolio-data publish <candidate> --environment staging
portfolio-data promote <release-id> --environment production
```

The review report includes approved source changes, duplicate/consolidation decisions, unresolved exceptions, acquisition coverage, accounting differences, totals by portfolio, policy versions, artifact sizes and digests. Publication requires the validated candidate digest, so a post-review edit cannot silently bypass review.

## 11. Migration plan

1. **Inventory and preserve.** Record deployed revisions and source hashes. Export staging/production source data, manual/pre-listing histories, audit databases and manifests to verified offline backups. Include data present only on persistent disks. Verify backup readability and hashes before any deletion. Do not assume generated audit evidence is disposable.
2. **Build offline alongside the app.** Extract existing pure accounting logic; isolate file/provider adapters. Reproduce current results from pinned evidence without network calls. Produce explained diffs against both environments; neither is automatically a financial ground truth.
3. **Introduce the bundle reader and runtime event processor.** Add an explicit application mode on a feature branch. Retain rollback capability while ensuring bundle mode cannot invoke full historical replay/import functions. Keep baseline files separate from the small event journal and quote cache. Implement split processing, paid-dividend posting and the 72-hour split notices together with their deduplication and atomic-update tests.
4. **Verify staging.** Run the full code-change checks. Test every portfolio, quote outages, manual assets, failed event checks, split boundaries, paid dividends, notice expiry, failed publication, and rollback. Confirm all four December additions and the single consolidated ANT record. Replace the obsolete Render audit files with the locally prepared dataset after verifying the local backup. This frees ample capacity within the existing 1 GB disk; no disk expansion is planned.
5. **Cut over production.** Promote tested application code with a compatible, validated bundle. Capture before/after totals and explain differences. Verify transaction displays, cash, open/closed decisions, benchmarks, charts and freshness labels.
6. **Retire runtime auditing.** After successful restore/rollback testing and an agreed retention period, remove historical network acquisition, audit-generation writes and startup replay from the deployed path. Remove old disk copies only after confirming the external archive and obtaining approval for irreversible deletion. Keep the offline audit capability.
7. **Establish operation.** Verify lightweight runtime event checks and recovery. Document the offline transaction-update/on-demand audit procedure and private backup location. Do not introduce a required daily offline runner or broad event monitoring.

No disk-size change has been saved as part of this work. This design is not an immediate repair of the already-full disk; migration needs a separately agreed space-recovery step.

## 12. Acceptance criteria

| Area | Evidence required before cutover |
|---|---|
| Deterministic build | Identical pinned sources/policies produce identical canonical payload hashes without network access |
| Accounting fidelity | Golden cases cover cash-funded buys, dividends, full-lot sells, splits, benchmark reinvestment, manual assets, and closed decisions; differences from the approved model are zero or explicitly approved |
| Review and consolidation | Importing the same evidence twice is a no-op; the ANT example produces one row; late same-day executions propose an update; distinct accounts and sell lots remain separate |
| Historical correctness | No future prices, no mixed adjustment bases, no double-counted distributions, explicit missing-data status, and reproducible corrected histories |
| Runtime separation | Tests make historical acquisition and replay functions raise if called; page loads, refreshes, startup and stats still work in bundle mode |
| Quote safety | Wrong currency, invalid quotes and incompatible split-era prices never contaminate current valuations or finalized history |
| Split processing | Forward/reverse splits preserve total value and basis, normalize daily comparisons, apply once across retries/restarts, and never delete historical prices |
| Paid dividends | Cash changes on payment only, uses entitled units, posts once, handles eligible payments after sale, and creates no invented reinvestment purchase |
| Split reminders | Exact message, effective date, full 72 hours from successful recording, persistent timer, multiple events, and automatic expiry |
| Baseline/event overlap | Publication and rollback preserve unapplied effects, deduplicate incorporated events and retain unexpired notices atomically |
| Metrics | Live terminal-value calculations reconcile to offline reference valuations for fixed test quotes; undefined XIRRs and incomplete comparisons remain explicit |
| Publication | Interrupted download, bad checksum, wrong schema and concurrent requests preserve a complete prior release; rollback restores matching totals |
| Bounded storage | Repeated refreshes do not add historical observations or grow audit files; quote/log/cache retention stays within configured limits |
| Availability | With quote provider unavailable, all pages render certified data with truthful timestamps; historical charts do not rebuild |
| Performance | Benchmark warm pages and quote refresh separately on the deployed instance; initial target is sub-second cached pages, with quote latency excluded and no historical replay work |
| Recovery | Restore source evidence and a release from independent backups; verify hashes and reproduce the release before retiring live audit copies |

## 13. Agreed direction and remaining implementation choices

The agreed direction is a light app that fetches latest prices, processes new splits and paid dividends, calculates values from cached data, and displays results. Historical audit and reconciliation run offline during transaction updates or on demand. The transaction SOP requires duplicate checks, same-day purchase consolidation and review before changes. Successful splits produce the exact 72-hour reminder specified above.

Remaining implementation choices are the simple private data-publishing mechanism, evidence backup/retention location, runtime event-check interval, and a source that supplies usable split ratios and dividend payment information. Measure storage and performance budgets rather than adding infrastructure preemptively. These choices do not reopen the agreed responsibility boundary.

The first implementation should prove the runtime split invariants and reminder behavior against the reproduced failures, alongside paid-dividend processing. A comprehensive historical audit can wait until the next transaction update or an explicit request. Before migrating to the new bundle format, verify that a reproducible offline build preserves the current approved data and accounting model. No code change or deployment is performed by documenting this design.

### Daily-change quote coverage clarification

The Today’s Change card remains visible in prepared mode. Current-session quote/prior-close pairs must refer to the common benchmark sessions. A holding whose latest quote is that previous session’s close is carried unchanged for today’s comparison, with a pending-quote note; its older prior-close field is not used. Static valuations are held unchanged and identified. Quotes older than the comparison baseline or incompatible session pairs produce an unavailable state. Split-adjusted quantities and price bases remain consistent under these rules.
