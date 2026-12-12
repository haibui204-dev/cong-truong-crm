# Fastcons production decisions — 12 December 2026 (owner-recorded)

**Status: decided by the project owner on 12 Dec 2026.** This record dispositions the
open items in `docs/Fastcons-Production-Closeout-2026-12-12.md` (B3/B4, finance/QS/Stores
definitions, Workstreams C/D/G/H inputs) and the OD register in
`docs/b3-role-matrix-proposal-2026-12-12.md`. Where a recommendation below is marked
"recommend", it is the owner's stated direction for implementation; items explicitly
left open stay open — implementation must not invent them.

## 1. Access control (B3, OD-1…OD-14)

Approved first: **the narrow Claims/Payables pilot, the absolute ban on self-approval,
and named leads** (people still to be named — see §5). Monetary thresholds, cross-project
access, and delegation wait and stay **off by default**.

| OD | Decision |
|---|---|
| OD-1 Role combinations | One person **may hold multiple roles** on a project. Roles are assigned to **named people**; existing managers are **not** automatically promoted to Finance or QS. No company-wide access by default; access is granted by project and data category. |
| OD-2 Self-approval | **Absolute ban at any amount, even through another account.** Enforcement is by person, not merely by account credential (in the synthetic pilot, distinct accounts stand in for distinct people; production person-identity arrives with Workstream C SSO — see §4). |
| OD-3 Claims | The author may **prepare, amend and submit** a claim. Whoever **returns or approves** a revision must be independent of **everyone** who prepared, amended or submitted it. |
| OD-4 Payables | For the same payable, the **evidence verifier ≠ allocator** and the **recognizer ≠ allocator**. Post-recognition adjustments require **independent approval** (adjuster ≠ approver). Verifying or allocating evidence does **not** authorize payment. |
| OD-5 QS chain | For the same measurement, release, allocation and certification are separated in the pilot. The person who **recorded or corrected** a revision **cannot release** that revision. If staffing is insufficient, leave the item **pending** rather than bypassing a step. |
| OD-6 Stores | Stores **proposes** allowances; the project manager **approves**. PO creator ≠ issuer; the receiver of goods is independent of the issuer. Stock reversals require approval by someone **other than the original actor**. |
| OD-7 Publication | BoQ, baseline schedule, budget and agreements use **separate preparation and approval** for formal publication; drafts do not require two people. Implement OD-6/OD-7 workflows **after** the Claims/Payables pilot. |
| OD-8 Sensitive reads | Read access is granted **by project and data category**. CSV export, evidence download, attendance viewing and command-receipt retrieval are each decided separately (category permissions), not inherited from project membership alone. **404** for records outside the user's visibility; **403** when the user can see the record but cannot perform the action. |
| OD-9 Thresholds | VND thresholds may **only add an approval level, never waive a control**. **Do not set amounts** until the company's approval limits are confirmed. |
| OD-10 Delegation | **Off.** No delegation in the pilot. |
| OD-11 (with OD-9) | No amount-based waivers or bypasses; threshold design waits for confirmed approval limits. |
| OD-12/13/14 | Role assignment per §1 above (named people, no automatic promotion, project+category scoping, 404/403 split). The synthetic pilot may use the current session model; **production waits for Workstream C**. |

## 2. Finance definitions

- **Reporting perspective: Company59.** Inflows positive, outflows negative.
- **Separate the stages:** forecasts (expected), recognised obligations, verified bank
  movements, and allocations are distinct measures. **Allocation does not create a
  second cash movement.**
- **Commitment relief (recommended direction):** relieve a PO commitment only for the
  accepted portion that has been recognised. The invoice reconciles or replaces the
  accrual; it must not be added a second time.
- **VAT:** TC-KT to confirm treatment from the supporting documents. Until then VAT is
  not separately modelled.
- **Retention:** shown **separately** from amounts currently due.
- **Corrections:** closed periods are corrected through **approved, traceable
  adjustments**, never by overwriting history.
- **Knowledge cutoff / restatement:** a payment made 31 Dec but verified 2 Jan must not
  appear as verified in the December close *as originally known*. It may appear in a
  separately labelled December **restatement** with the verification date visible.
  (Physical quantities already follow the analogous rule: only the latest version
  released strictly before the period cut-off counts — PR #64. Audit timestamps are
  server-owned — PR #65.)

## 3. Stores and QS / Workstream D

- **Stores:** the construction allowance basis is **released installed quantity**
  (effective measurements). Net warehouse issues after returns are shown **separately**.
  **No automatic consumption factor**; if one is ever needed, Engineering and Stores
  approve it by material, BoQ line, revision and unit.
- **Diary dates:** `diary_date` is the date the work took place; the release timestamp
  is recorded separately from the **server clock**. A late release must not silently
  change a closed period — it appears in a traceable restatement.
- **Diary grain (issue #28):** one diary record per
  **project + site area + Vietnam business date + crew + shift**, containing multiple
  work-item lines. Approve, correct and version **each crew/shift record separately**.
  The daily report is a **rollup**, not a shared record crews overwrite.

## 4. Workstream C — platform and identity (inputs still required)

- Prefer the company's **existing managed SSO/OIDC provider** if it supports MFA and
  per-device session revocation. Person-level identity (one SSO subject per person) is
  what makes the OD-2 "even through another account" ban enforceable in production.
- Still to name/confirm by the responsible leads: infrastructure owner, hosting,
  domain, TLS/proxy, secret custody and rotation, recovery arrangements.
  **Passwords, tokens and keys are never sent in chat.**

## 5. Workstreams G/H — acceptance (inputs still required)

- Name an **independent QA reviewer** and a **business signer for each of the 27
  required workflows** (issue #31). Current production acceptance: **0/30 documented** —
  that measures sign-off evidence, not implementation presence.
- Device evidence on a **physical iPhone with Safari**: sign-in recovery, cold reopen,
  network interruption.
- Peak load, latency and recovery targets to be set from **actual operating needs**,
  not from CI results. The owner makes the final **GO** decision after the responsible
  leads sign off.

## 6. Implementation order from these decisions

1. **Claims/Payables pilot**: OD-2/OD-3 (claims independence), OD-4 (payables
   verifier/recognizer vs allocator; independent adjustment approval), OD-5 QS-chain
   separation feeding acceptance. Thresholds unset; delegation off; no company-wide access.
2. Server-owned audit clocks and historical cutoffs (PRs #64/#65) land first as the
   timestamp/cutoff foundation.
3. OD-6 Stores approvals and OD-7 formal-publication two-step flows **after** the pilot.
4. Finance reporting refinements (commitment relief on recognition, retention split,
   restatement labelling) in Workstream E, against §2; VAT treatment waits for TC-KT.
5. Diary per-crew/shift grain (§3) in Workstream D, after the pilot.
