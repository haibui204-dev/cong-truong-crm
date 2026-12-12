# Claims and Payables pilot | Payment verification close

**12 December 2026 · Synthetic testing only**

This integration implements part of the [production closeout plan](Fastcons-Production-Closeout-2026-12-12.md) and the [owner's decisions](production-decisions-2026-12-12.md). Keep [acceptance issue #31](https://github.com/haibui204-dev/cong-truong-crm/issues/31) open.

## What the reviewer should see

Use a disposable project with one VND 10,000,000 supplier payment made on 31 December 2026. The database first records verification on 2 January 2027. Use the same December period in Reports and Cash Flow.

| Check | Original December report | December restatement through 2 January |
|---|---|---|
| Verification date control | Leave blank | Select 2 January 2027 |
| Verification must precede, Vietnam time | 1 January 2027 at 00:00 | 3 January 2027 at 00:00 |
| Payment rows | None | One with payment and verification dates |
| Verified payment and gross disbursement | VND 0 | VND 10,000,000 |
| Signed cash movement | VND 0 | VND −10,000,000 |
| Reports CSV payment total | Zero with no evidence ID | VND 10,000,000 with that evidence ID |

Clear the optional date and load the period again. Confirm that the original totals return. Test retrying the same committed command and repeating the reads after a clean-cluster restore. A verification exactly at the next Vietnam midnight belongs outside the cutoff. A verification one microsecond earlier belongs inside it.

## API and export contract

Both project endpoints, `/reports` and `/cashflow`, use the inclusive payment dates `from=2026-12-01&to=2026-12-31`. To include later verification, append `&verified_through=2027-01-02`. Supply the optional parameter once as a valid calendar date strictly later than the period end. Omit it for the original view.

- `payment_view` is `original` or `restatement`. The inclusive `verified_through` date determines the exclusive `verification_cutoff` timestamp at the next Vietnam midnight.
- The evidence row retains `paid_on` and the database-owned `verified_at`. The original payment period stays fixed. Selecting a later verification date cannot pull a January payment into December.
- Only payment verification moves forward. Physical quantities, acceptance, obligations, allocations, advances and forecasts keep their existing rules. The report's `effective_at` stays at the original cutoff. A later allocation cannot create a second payment.
- Reports with `format=csv` use **reports-v3**. The original columns keep their order. The five appended columns are `paid_on`, `verified_at`, `payment_view`, `verified_through` and `verification_cutoff`. The last three are populated on every row including totals. Update positional import mappings and version checks before adopting this export.

These views reconstruct payment verification from the recorded timestamps. They do not freeze a complete accounting ledger or authorize a payment.

## Handoff and remaining gates

| Scope | Boundary and follow-up |
|---|---|
| Payables adjustments, #74 | In one synthetic activation, a pending proposal leaves the balance unchanged. A different mapped person from both the proposer and recognizer must approve. Prior adjustments remain read-only history in that fixture. Establish durable person identity and approval provenance before rollout. |
| Integration checks, #75 | Exercise the populated 021→022 upgrade, all JavaScript suites and browser syntax. Record the tested merge commit and repeat the full checks on the resulting main commit. |
| QS separation, #76 | The certifier must differ from the allocator and the releaser of the pinned measurement revision. Production person-level identity remains open. |
| Finance, #31 | Finance must reconcile the verified payment back to its source, sign the inflow and outflow treatment, and review commitment relief and separate retention. TC-KT still owns VAT treatment. |
| Release owner | Obtain independent QA and business acceptance, device evidence, infrastructure and identity decisions, and measured capacity and recovery results. Keep publication, Stores approvals and the multi-crew diary on the implementation plan. |

No database migration is introduced by this integration. A rollback to the previous reporting code would reintroduce the payment cutoff error. Withhold affected exports until the corrected version is requalified.
