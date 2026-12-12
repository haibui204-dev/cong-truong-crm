# B3 — Access-control evidence and proposed role matrix (owner sign-off pending)

**12 December 2026 · Fastcons production closeout, workstream B3 · OWNER DECISIONS RECORDED — see `docs/production-decisions-2026-12-12.md` (absolute self-approval ban, claims/payables independence, thresholds unset, delegation off); §2 below is the evidence proposal those decisions disposition**

- Base commit: `be67882e40b646008621089ea89d35350355fcf1` (`origin/main`, branch `docs/b3-role-matrix-20261212`)
- Source directive: `docs/Fastcons-Production-Closeout-2026-12-12.md` §1 B3 (line 39) and workstreams A/C (lines 57–59)
- Scope of this lane: docs-only evidence map of **current** enforcement plus a proposed matrix for owner sign-off. No code, test, migration or workflow file is changed by this document.
- **Reading rule:** §1 is evidence (verified at `be67882`). §2 is a proposal. Every §2 rule that needs owner input is tagged `DECISION NEEDED (OD-n)` and collected in the decision register in §2.7. Do not implement §2 from this document alone.
- All `file:line` references are to `be67882` unless a stale closeout reference is being corrected (§0).

---

## 0. Closeout references — verified, with corrections

| Closeout citation (at `7a6bc35`) | Current at `be67882` | Verdict |
|---|---|---|
| Role model `foundation/migrations/001_material_requests.sql#L15-L23` | Same file, same lines: `project_members.role CHECK (role IN ('member','manager'))` at L19, PK `(workspace_id, project_id, account_id)` at L20 | **Current, exact** |
| Claim test `tests/test_postgres_claims.py#L176-L240` uses one manager to submit+approve | `test_claim_ceiling_return_amend_approve_and_history` L176–278; manager creates L188–189, submits L196, returns L209–212, amends L217–218, resubmits L230–232, approves L235–236, all with the same `manager` token | **Current, exact** (the range now extends to L278 with replay assertions) |
| Payables manager gate `foundation/payables.py#L272-L301` | `change()` is now L259–299; the blanket gate is L280 (`_authorize(..., manager=True, ...)` for recognize/evidence/allocate/adjust) | **Stale by ~8 lines** — use L259–299 / gate L280 |
| Login `foundation/browser_app.py#L222-L248` (B4) | `login()` L222–244, `identity()` L246–252 | Current (±4 lines) |
| (Implied) session handling is only at the HTTP layer | **Slice A in-transaction revalidation is already merged at `be67882`** — see §1.1. Comments naming Slice A: `foundation/diary.py:132-147`, `foundation/boq.py:137-153`, `foundation/schedule.py:94-108`, `foundation/browser_app.py:307-410`. Do not re-plan it as missing work. | **Doc is out of date on this point; code is ahead of it** |

Two closeout statements remain accurate and are the reason this lane exists: business separation-of-duties and viewing rights are **unapproved** (B3, line 39), and only two roles exist. Everything below is the evidence for what "today" actually enforces behind that binary model.

---

## 1. Current-state evidence

### 1.1 The enforcement primitives (how every gate below is built)

1. **Single role column.** `project_members.role ∈ {member, manager}`, one row per `(workspace, project, account)` — `foundation/migrations/001_material_requests.sql:15-22`. No other role store exists. A person cannot hold QS **and** Stores on the same project today; they would need two accounts or a schema change.
2. **Membership lock.** `foundation/material_requests.py:36-42` (`_membership`) calls `material_lock_membership(...)`, defined in `foundation/migrations/003_runtime_membership_lock.sql:26-30` as `SELECT role ... FOR SHARE`. No row / revoked member → `404 Project not found`. The `FOR SHARE` lock is held to transaction end.
3. **Session lock + revalidation.** `foundation/material_requests.py:45-62` (`_session`): token hash + `expires_at > clock_timestamp()` + credential `enabled`, `FOR SHARE OF s` on the session row. It raises `401` on missing (when a hash is supplied), expired, rotated, logged-out, disabled or mismatched-account sessions.
4. **`_authorize` variants (12 definitions, same shape).** Canonical: `foundation/claims.py:88-99` — `_session` → `_membership` → `_session` (fresh clock) → enabled check → optional `manager` check (`403`). Copies: `attendance.py:95-104` and `progress.py:86-97` (no `manager` parameter — **member-only** modules), `boq.py:137-153`, `certification.py:179-190`, `counterparties.py:157-168`, `diary.py:132-147`, `quantities.py:148-161`, `schedule.py:94-108`, `stock.py:145-156`, `supply.py:143-154`. `budget.py`, `cashflow.py`, `payables.py`, `reports.py` import the claims version (`budget.py:34`, `cashflow.py:29`, `payables.py:21-22`, `reports.py:31`).
   `portfolio.py:53-61` is the exception: session + enabled only, with a dummy all-zero project scope — it never locks a membership row itself (per-project sub-reads re-authorize, §1.4).
5. **HTTP layer.** `foundation/browser_app.py:246-252` (`identity()`, before routing), `:268-271` (`require_account`, optional `X-CRM-Account` binding → `403`), body pre-read before `identity()` for POSTs (`:307-410`, so a logout during the network read is a `401`), and `session_hash=self.token_hash(env)` passed into the service layer at `:453-637` — with the dossier list/detail exception in B3/B4 below, where the hash reaches `dossier_api` but is never forwarded. Login upserts **one session per account** (`:241-243`, PK `account_id` in `002_browser_sessions.sql:13-17`) — a second login rotates/invalidates the first token; there are no per-device sessions (Workstream C dependency, §3 G-10).
6. **Database triggers repeat the binary model.** Membership-existence checks in e.g. `010_daily_diary.sql:162-167`, `011_installed_quantities.sql:126`; `role='manager'` writer checks at `011:232` (quantity release), `012_counterparties_agreements.sql:145`, `013_allowances_purchases.sql:143,276,296` (supply / PO issue / PO cancel), `014_deliveries_stock.sql:181` (stock), `016_certification.sql:236` (certificate), `017_claims_advances.sql:344-351` (claim decisions), `018_payables.sql:167-176,263-265` (recognize / adjust), `019_budget_cashflow.sql:85-87` (budget). **Consequence:** fixing only Python gates is not enough — new roles will be rejected by these triggers until a migration updates them (§3 G-11).
7. **Receipts are re-authorized.** In every `change()` the receipt lookup happens **after** `_authorize` (e.g. `claims.py:557-566`, `payables.py:280-290`), so an exact replay by a since-demoted/revoked actor is denied rather than returned. Receipts are scoped to `actor_id = scope.actor`, so another actor cannot fetch someone else's receipt (`404`).

**Revocation codes used in §1.3–§1.4**

| Code | Meaning at `be67882` |
|---|---|
| **RL** | In-transaction: `_session` FOR SHARE lock → `_membership` FOR SHARE lock → second `_session` with fresh clock → enabled check. A membership removal/demotion, logout or rotation committing during a lock wait is either seen on the fresh read (READ COMMITTED) or blocked by the held FOR SHARE lock until commit — it cannot slip between the gate and the write in the same transaction. Wall-clock expiry is rechecked at the second `_session`. |
| **RL+A** | RL **plus** an extra `_session` recheck after the advisory/record blocking lock in `change()`, before receipt replay or any business write (the Slice A pattern). Residual window: locks taken later inside action handlers (record `FOR UPDATE`, certificate/capacity locks) are covered by the held session FOR SHARE lock against logout/rotation, but not by a further wall-clock recheck (§3 G-7 note). |
| **ID-only** | Only HTTP-layer `identity()` at request start (`browser_app.py:246-252`); no in-transaction session/membership lock or recheck in the service function. |
| **—** | No session concept at all in the service function (direct callers included). |

**Caveat that applies to every RL row:** all `_authorize` variants **skip `_session` entirely when `session_hash is None`** (e.g. `claims.py:89-93`), and `material_requests.command/list_requests` do the same (`material_requests.py:90,104,169-170,185-188`). On the HTTP path this is unreachable — `identity()` would already have raised `401` for a missing/invalid cookie — but direct service callers (tests, future internal callers) can invoke any module with a bare `Scope` and only membership+enabled are checked. `Scope.actor` is trusted input at the service boundary (`material_requests.py:19-23`).

**Gate count (method: counted at `be67882`).** 12 `_authorize` definitions; **41 `_authorize` call sites** in `foundation/*.py` (attendance 2, boq 4, budget 3, cashflow 1, certification 3, claims 6, counterparties 2, diary 3, payables 4, portfolio 1, progress 1, quantities 3, reports 1, schedule 3, stock 2, supply 2); 19 `_membership` call sites (11 inside `_authorize` definitions + 8 direct: `material_requests.py:67,187`, `dossiers.py:102,282`, `tasks.py:48,52,122`, `browser_app.py:1301`); 53 `_session` call sites (excluding the definition). These cover 15 mutating entry points (`change()`/`command()` per module) and 35 service-layer read entry points (`read`/`list_*`/`detail`/`history`/`import_status`/`alert`/`revision_files`/`command_status` across `foundation/*.py`, plus `browser_app.detail` and `/api/projects` in §1.3). Plus 2 `_project` plain-select gates in dossiers that match neither pattern (`dossiers.py:179-186`, used at `:195,228`).

### 1.2 Table A — every mutating action

"Self-approval possible?" = can the **same account** author/submit a record and then perform its deciding/finalizing step (approve, issue, certify, release-equivalent, allocation, reversal) with today's gates, assuming that account holds `manager` where a manager gate applies?

| # | Action (module) | Exact gate today | Self-approval? | Revocation mid-session? |
|---|---|---|---|---|
| A1 | Material request submit / resubmit (`material_requests.command:151`, `_apply:65`) | Any member submits (`_apply:67` membership only). Resubmit: author only (`:85`); record visible to author-or-manager else `404` (`:82-83`) | n/a (authoring step) | **RL+A** (`:90-95` after membership/record lock; `:104-111` after receipt-reservation wait) |
| A2 | Material request **approve / return** | `manager` **and not author** (`material_requests.py:84-87` → `403`). Visibility gate `:82-83` | **No** — author blocked at any role (tested `tests/test_postgres_material_requests.py:94-96`) | **RL+A** (as A1) |
| A3 | Dossier submit + optional file (`dossiers.change:83`) | Any member (`:100-102` session+membership); file format validated pre-txn by `project_files.upload` (`:88`, `project_files.py:102-133` — validation only, stores nothing) | n/a | **RL+A** (`:107-112`, plus `:137-140` after quota lock, before `object_store.put:175`) |
| A4 | Dossier resubmit | Author only (`dossiers.py:77` `can_act = own if resubmit`) | n/a | **RL+A** |
| A5 | Dossier **approve / return** | `manager` **and not own** (`dossiers.py:77-79` → `403`); non-author non-manager sees `404` (`:72-75`) | **No** (tested `tests/test_postgres_dossiers.py:59-69`) | **RL+A** |
| A6 | Task create (`tasks.change:22`) | `manager` only (`tasks.py:50-51`); assignee must be enabled project member else `404` (`:52-58`). Creator may assign **to themselves** — no check | **Partial** — self-assignment allowed | **RL+A** (`:68-73` after advisory + record lock) |
| A7 | Task status update / reopen | Manager **or** assignee (`tasks.py:64` SQL predicate; neither → `404` `:66-67`); reopen from `done`: manager only (`:96-97`) | **Partial** — assignee (incl. self-assigned manager) marks own task `done`; no separate approver exists | **RL+A** |
| A8 | Diary save (create/edit) (`diary.change:228`) | Any member creates a new day as author (`:306-308`); edit = author only (`:312-313` → `403`) | n/a | **RL+A** strongest form (`:270-273` after advisory lock, `:279-284` after `_locked_day` FOR UPDATE) |
| A9 | Diary submit | Author only (`diary.py:342-343`) | n/a | **RL+A** |
| A10 | Diary **approve / reopen** | `manager` (`:267`) **and not author** (`:350-351`, `:356-357` → `403`) | **No** | **RL+A** |
| A11 | Quantity record (`quantities.change:314`) | Any member (`:333` manager only for correct/release); `author_id = recorded_by = actor` (`:208-215`) | n/a | **RL+A** (`:339-340` after advisory lock) |
| A12 | Quantity **correct** a released measurement | `manager` only (`:333`); correction branch (`:242-258`) has **no** distinct-actor check — the recorder, if a manager, can correct their own released version (`recorded_by` becomes the corrector, `:254`) | **Yes** — self-correction of own released measurement | **RL+A** (final `_head` FOR UPDATE lock at `:188-193,235` is after the last `_session`; expiry-only window, §1.1) |
| A13 | Quantity **release** a draft version | `manager` (`:333`) **and** `actor ∉ {author_id, recorded_by}` (`:270-271` → `403`); pinned diary approval must be current (`:275-284`) | **No** (tested `tests/test_postgres_quantities.py:318-350`) | **RL+A\*** (same residual window as A12) |
| A14 | BoQ preview + **import/publish baseline** (`boq.change:232`) | `manager` only for preview **and** publish (`boq.py:260`); publish is single-step (prepare+publish in one POST, `:290-294`); no draft/approver split, no creator check | **Yes (by construction)** — preparer = publisher; there is no second step to separate | **RL+A** (`:264-265` preview, `:282-283` after project advisory lock) |
| A15 | Schedule **publish revision** (`schedule.change:179`) | `manager` only (`schedule.py:203`); single-step publish, no draft state | **Yes (by construction)** — preparer = publisher | **RL+A** (`:207-210`) |
| A16 | Counterparty / agreement create, agreement-line revise (`counterparties.change:314`) | **All `manager`-only** (`counterparties.py:333`). Members cannot create even a draft. Revise creates a new version by the same manager who created the original (`:277-312` area); no distinct-actor check | **Yes** — creator = reviser, single-step | **RL+A** (`:337-338`) |
| A17 | Allowance create / revise; PO create (**draft**); PO **issue**; PO **cancel** (`supply.change:314`) | **All `manager`-only** (`supply.py:337`). `_decision:280-311` selects only `id,state,version` (`:281-283`) — **issue does not check `created_by ≠ actor`**; it stamps `issued_by=actor` (`:293-295`). Cancel likewise unchecked against creator/issuer (`:298-309`) | **Yes** — creator can issue own PO; issuer can cancel own issued PO | **RL+A** (`:341-342`) |
| A18 | Stock site create; delivery **receipt**; **issue**; **transfer**; **reverse** (`stock.change:420`) | **All `manager`-only** (`stock.py:443`). `_reverse:365-417` never selects the original movement's `actor_id` (`:371-375`) and has no distinct-actor check | **Yes** — reverser can be the original actor; receipt/issue/transfer are self-recorded by the manager in one step | **RL+A** (`:447-448`); reversal's own advisory lock (`:368-370`) is taken after the last recheck (expiry-only window) |
| A19 | Attendance record / correct (`attendance.change:203`) | **Any member** — its `_authorize` has no `manager` parameter (`attendance.py:95-104`, call `:220`). Correct (`:171-200`) has no distinct-actor or approver step | **Partial** — anyone (incl. original actor) can correct; there is no approval step to separate | **RL+A** (`:224-225`) |
| A20 | Certification: allocate, remap, **certify (accepted)**, replace, cross, split, merge (`certification.change:1017`) | **All `manager`-only** (`certification.py:1044`). `_allocate:448-492` and `_certify:564-649` contain no check against measurement author/recorded_by/releaser, allocation actor, or prior certifier. `_certify` inserts `decision='accepted'` directly (`:607-616`) | **Yes** — one manager can allocate a released measurement to an agreement line and then certify it accepted; also replace/cross/split/merge own allocations | **RL+A** (`:1048-1049`) |
| A21 | Claim create, submit, return, amend, **approve**; advance record; settlement record (`claims.change:530`) | **All `manager`-only, one blanket gate for every action** (`claims.py:557`). Handlers check only revision/state (`_submit:274-292`, `_return:295-313`, `_amend:316-336`, `_approve:339-360`); `payment_claims.created_by` is stored (`:262-264`) but never compared to the approver. `_advance:371-392` / `_settlement:395-446` stamp `created_by=actor` with no checker. DB trigger `017_claims_advances.sql:344-351` repeats manager-only, no SoD | **Yes — full loop.** One manager creates → submits → returns → amends → resubmits → **approves own claim** (exactly what `tests/test_postgres_claims.py:176-278` does), and can record + settle advances themselves | **RL+A** (`:561-562`) |
| A22 | Payable recognize; payment **evidence (verify)**; **allocate**; **adjust** (`payables.change:259`) | **All `manager`-only** (`payables.py:280`). `recognized_by` (`:116`), `verified_by` (`:135,141`), allocation `actor_id` (`:169`) and adjustment `actor_id` (`:195`) are all stored, **none are ever compared**. No check that allocator ≠ verifier, recognizer ≠ allocator, adjuster ≠ any of them | **Yes — full chain.** One manager recognizes an approved claim, records/verifies payment evidence for it, allocates that evidence to it, and adjusts the balance | **RL+A** (`:284-286`) |
| A23 | Budget create / revise (`budget.change:145`) | `manager`-only (`budget.py:163`). Create/revise stamp `approved_by` with the **same actor** in the same command (`budget.py:103-133`); there is no separate approval step | **Yes** — creator = named approver on their own budget version | **RL+A** (`:167-169`, via local `_session` import) |
| A24 | Session login / logout (`browser_app.login:222`, logout `:414-428`) | Login: enabled credential + scrypt compare (`:235-239`); one session per account, rotation by upsert (`:241-243`). Logout deletes the token row (`:425-427`) | n/a | Logout/rotation is what RL rows serialize against; **disable** (`sandbox_credentials.enabled=false`) is only point-in-time checked (`claims.py:94-96` etc.), the credentials row is never locked — a disable committing after the last recheck but before commit is not re-observed in that transaction |
| A25 | Project-member administration (grant/demote/revoke roles) | **No application endpoint exists.** Roles are changed only by direct DB writes (migration/seed/admin tooling; e.g. `seed_browser.py:21-30`, tests' `DELETE/UPDATE project_members`). Runtime role has no UPDATE grant on `project_members` (`runtime_roles.py`, helper-only access via `003`) | n/a — but today there is also **no audited admin path** for role assignment; assigning the proposed §2 roles needs one (Workstream C) | n/a |

**Self-approval cases found: 10 workflow-level "Yes" rows** (A12 quantity-correct, A14 BoQ publish, A15 schedule publish, A16 counterparty/agreement revise, A17 PO issue/cancel, A18 stock reverse, A20 certification allocate→certify, A21 claims full loop, A22 payables full chain, A23 budget self-approve), **plus 3 Partial** (A6/A7 task self-assign/self-complete, A19 attendance self-correct). **Prevented in 4 workflows** (A2 materials, A5 dossiers, A10 diary, A13 quantity release). The single-step publishes (A14/A15/A23) are counted because there is no second actor anywhere in the flow — whether they *need* one is `DECISION NEEDED (OD-7)`.

### 1.3 Table B — sensitive reads, file downloads and exports

All rows below are **project-scoped by `_membership` → `404` for non-members** unless noted. "Member-wide" means *any* project member (`member` or `manager`) may read the full content today — there is no Finance/QS/Stores/HR scoping on any read.

| # | Sensitive read / export | Exact gate today | Who can read today | Revocation mid-session? |
|---|---|---|---|---|
| B1 | Material requests list + actionable queue (`material_requests.list_requests:175`) | `_session` → `_membership` → `_session` (`:185-193`); SQL `manager OR author` (`:206`); actionable queue additionally `author+returned` / `manager+other's submitted` (`:197-199`) | Manager: all in project. Member: **own only** | **RL** (session rechecked after membership wait, before rows) |
| B2 | Material request detail/history (`browser_app.detail:1293`) | If `session_hash` given: `_session`+`_membership`+`_session` (`:1296-1306`), SQL `manager OR author` (`:1316`), action list mirrors A2 (`:1322-1323`). **If `session_hash is None`: REPEATABLE READ, no lock, no enabled check (`:1307-1308`)** — unreachable via HTTP (`:637` always passes the hash) | Manager: all. Member: own only | **RL** via HTTP; **ID-only/—** for direct service callers without a hash |
| B3 | Dossier list (`dossiers.list_dossiers:189`) | `_project` plain SELECT (`:179-186`) inside REPEATABLE READ READ ONLY (`:194`); **no `_session` parameter exists on this function**; browser calls it without a hash (`browser_app.py:1249`). Member → own only (`:214-216`); manager → all; actionable = own-returned + manager's others-submitted (`:204-212`) | Manager: all. Member: own only | **ID-only** — no recheck after the REPEATABLE READ snapshot is taken and the plain SELECT takes no membership/session lock; a revocation, demotion, logout or disable committing after that snapshot is not observed in this transaction |
| B4 | Dossier detail + revision history (`dossiers.detail:222`) | Same `_project` plain gate (`:228,234` author-or-manager), REPEATABLE READ READ ONLY (`:227`); browser passes no hash (`browser_app.py:1231`). Returns file **metadata** (incl. sha256) via `project_files.take_metadata` (`:239,266`) | Manager: all. Member: own only | **ID-only** (as B3) |
| B5 | **Dossier file download** (`dossiers.revision_files:271`, route `browser_app.dossier_file_api:1256-1270`) | `_session`→`_membership`→`_session` (`dossiers.py:280-288`); SQL author-or-manager for that revision (`:289-294`); object bytes read inside the transaction (`:304`) and returned as attachment (`browser_app.py:1267-1270`) | Author of the dossier, or **any manager** of the project — any state, any revision; no per-role/per-category file rights | **RL** |
| B6 | Task list / detail / history (`tasks.read:107`) | `_session`+`_membership`+`_session` (`:120-128`); **list returns ALL project tasks to any member** (`:137-139`, no assignee filter); detail likewise any member (`:142-145`); members roster manager-only (`:130-131`). Serialization-failure retry → `404` (`:159-165`) | Any member: everything except roster | **RL** (read-committed + membership lock; retry converts a concurrent revocation into `404`) |
| B7 | Diary list/detail/history (`diary.read:435`) | Member-only `_authorize` (`:444`); queries have **no author filter** (`:452-457,461-485`); offered actions correctly computed (`_actions:427-432`) but content is project-wide | Any member: all diary content in project | **RL** |
| B8 | Quantities (diary/baseline/measurement views) (`quantities.read:443`) | Member `_authorize` (`:471`); command-status receipts actor-scoped (`:482-487`) | Any member: all measurements incl. author/releaser identities | **RL** |
| B9 | BoQ history/detail; schedule read; progress read | Member `_authorize` (`boq.py:300,314`; `schedule.py:241`; `progress.py:277`). BoQ **import-status is manager-only** (`boq.py:336`) — inconsistent with other modules' member-level command-status | Any member (rates/amounts included in BoQ detail) | **RL** |
| B10 | Counterparties & agreements (`counterparties.read:436`) | Member `_authorize` (`:445`); views return org name/tax code/contacts and agreement lines | Any member | **RL** |
| B11 | Allowances & purchase orders (`supply.read:469`) | Member `_authorize` (`:478`) | Any member: PO lines, unit prices, amounts, supplier, issued/cancelled-by | **RL** |
| B12 | Stock balances/movements/deliveries (`stock.read:579`) | Member `_authorize` (`:588`) | Any member: full movement ledger incl. reasons/actors | **RL** |
| B13 | Attendance (`attendance.read:266`) | Member `_authorize` (`:274`); returns crew/member/role/hours + actor names (`:278-310`) | Any member — **HR-sensitive data is project-wide today** | **RL** |
| B14 | Certification measurement read (`certification.read:1073`) | Member `_authorize` (`:1078`); by `measurement_id`, returns party/direction/UoM/allocations/certificates (`:1110+`) | Any member | **RL** |
| B15 | Claims read/list, advances, settlements (`claims.read:588`, `list_claims:634`, `read_advances:690`, `read_settlements:714`) | Member `_authorize` (`:593,640,693,717`); returns amounts, revision/decision history with actor ids (`:596-631`) | Any member: claim amounts and full decision history | **RL** |
| B16 | Payables read/list incl. evidence references & notes (`payables.read:302`, `list_payables:345`) | Member `_authorize` (`:307,348`); returns recognized/adjusted/allocated/remaining amounts, evidence `reference`/`note`, `verified_by` (`:326-381`) | Any member: full payable + payment-evidence detail | **RL** |
| B17 | **Budget read** (`budget.read:264`) | Member `_authorize` (`:267`); returns budget vs actual lines with payable/PO **source amounts** (`:283-352`) | Any member | **RL** |
| B18 | **Cashflow read** (`cashflow.read:155`) | Claims `_authorize`, member (`:159`); returns expected/recorded rows per counterparty with amounts (`:167-256`) | Any member | **RL** |
| B19 | **Reports JSON + CSV export** (`reports.read:161`, `reports.csv_export:186`; route `browser_app.reports_api:1135-1154`) | Member `_authorize` (`reports.py:165`); browser calls `read()` first, then `csv_export(result)` (`browser_app.py:1149-1152`). `csv_export` itself is a pure function with **no gate** — safe only because the route always goes through `read()` | Any member: quantities, acceptance, recognized claims **and payment evidence with references**, in JSON **or downloadable CSV** | **RL** (via `read()`) |
| B20 | **Portfolio + alert drill-down** (`portfolio.read:228`, `alert:270`; route `browser_app.py:1158-1178`) | Workspace `_authorize` = session+enabled only (`portfolio.py:53-61`); project set = actor's memberships via **plain SELECT, no lock** (`:64-74`); delay alerts via `progress.read` and variance via `budget.read` re-authorize per project (`:81-83,184` — RL each); **stock alerts query stock tables directly with no per-project membership check** (`:105-122`, called `:246`) | Any member of a project sees that project's delay/stock/**cost-variance with payable & PO source amounts** (`:183-217`). Non-member projects are absent entirely (good). The `_projects` snapshot and the stock branch take no membership lock, so a revocation committing after the last per-project sub-read (`progress.read`/`budget.read`) in the loop is not re-observed before the portfolio returns | **Mixed**: RL for delay/variance sub-reads; **no membership lock/recheck for `_projects` snapshot + `_stock_alerts`** |
| B21 | Project discovery list (`GET /api/projects`, `browser_app.py:432-452`) | `identity()` + `require_account` only; plain join on `project_members` (`:448-450`), autocommit (no explicit transaction, no `_session` recheck, no membership lock) | Own projects only (incl. own role per project); low sensitivity, listed for completeness | **ID-only** |
| B22 | Static pages/assets (`browser_app.py:153-185`) | Served without authentication (HTML/JS shells only, no data) | Anyone who can reach the loopback server | n/a — not a data gate; noted so it is not mistaken for a protected read |
| B23 | Command-status receipts (all modules, e.g. `claims.py:747`, `payables.py:384`, `diary.py:488`, `quantities.py:482`, `budget.py:355`, `certification.py:1200`) | Member `_authorize`; receipt lookup scoped to `actor_id = scope.actor` → other actors get `404`. Exceptions: `boq.import_status:336` and `schedule.command_status:274` additionally require `manager` | Own receipts only | **RL** |

**What is already good (keep):** cross-project/non-member denial is uniformly `404` (existence-hiding) via `_membership`; receipts cannot be replayed after demotion; Slice A lock ordering (session → membership → fresh-clock session → advisory → session) is consistent across writers; dossier/material/diary/quantity-release SoD checks are enforced in-transaction, not just in the UI; file downloads go through the same author-or-manager SQL predicate as the metadata.

---

## 2. Proposed role matrix — FOR OWNER SIGN-OFF (DECISIONS NEEDED)

> Everything in this section is a **proposal**. Role names are the closeout's (B3 line 39). No threshold value, combination rule or viewing right below is decided. Each open item points at the decision register (§2.7).

### 2.1 Roles (proposed)

| Code | Role (proposed) | Intent | Project scope (proposed) |
|---|---|---|---|
| **REQ** | Author / requester | Creates and submits work (material requests, diary, quantity records, dossier submissions, draft claims/tasks) | Per-project assignment |
| **APR** | Reviewer / approver | Reviews and decides submitted work for a project (materials, dossiers, diary, claims) | Per-project assignment |
| **QS** | Quantity surveyor | Measurements lifecycle + certification: record/correct/release quantities, allocate, certify, remap/replace/split/merge | Per-project assignment (multi-project variant: `DECISION NEEDED (OD-11)`) |
| **STO** | Stores keeper | Allowances oversight, PO creation support, delivery receipt, stock issue/transfer/reversal | Per-project assignment |
| **FIN-V** | Finance verifier | Records/verifies payment evidence and advances/settlements evidence; recognizes payables (split proposed in OD-4) | Per-project **or** workspace-wide (`DECISION NEEDED (OD-11)`) |
| **FIN-A** | Allocator | Allocates verified evidence to payables; performs payable adjustments (split proposed in OD-4) | Per-project **or** workspace-wide (`DECISION NEEDED (OD-11)`) |
| **DEL** | Delegated approver | Time-boxed delegate of a named APR/QS/FIN holder, capped by amount/workflow/project | Exactly the delegator's project+workflow scope, capped (`DECISION NEEDED (OD-10)`) |

`DECISION NEEDED (OD-1)`: may one account hold several of these roles on the same project (e.g. QS+APR, FIN-V+FIN-A, STO+REQ)? The SoD rules in §2.4 are meaningless until combination rules are signed. Proposed default to confirm or amend: **an account may hold multiple roles, but §2.4 distinct-actor rules apply regardless of how many roles the account holds** (holding both verifier and allocator rights does not let the same *person-action* be both steps of one transaction).

`DECISION NEEDED (OD-13)`: backfill mapping for the pilot — proposed: `manager → APR (+QS/STO read rights as needed)`, `member → REQ`. Owner to confirm named individuals per pilot project before any migration runs.

### 2.2 Dimensions, computed in-transaction

Every mutating call should be authorized on **all four** dimensions inside its write transaction (extending today's Slice A pattern), not in the browser:

1. **Project scope** — role assignment rows are per `(workspace, project)`; a role valid in project A confers nothing in project B (`404`, as today).
2. **Action/workflow step** — permission is per step, not per module: e.g. `claim.create`, `claim.submit`, `claim.approve`, `claim.return`, `claim.amend`, `payable.recognize`, `payable.evidence`, `payable.allocate`, `payable.adjust`, `po.create`, `po.issue`, `stock.receipt`, `stock.reverse`, `quantity.release`, `certify`, … (today: one `manager` flag per module at best).
3. **Amount threshold** — where a money/quantity amount exists on the record (material `estimate_vnd` `material_requests.py:46`; claim revision `amount_vnd` `claims.py:455`; PO line/total `supply.py:270`; payable recognized/evidence/allocation/adjustment amounts `payables.py:223,244,253`; budget line `budget.py:44-55`), the approver's/allocator's limit is compared in-transaction. `DECISION NEEDED (OD-9)` for values, tiers and whether the basis is per-document, per-line or cumulative.
4. **Workflow step state** — permissions attach to the record's current state (draft → submitted → approved → recognized → evidenced → allocated), so e.g. `APR` cannot approve a draft and `REQ` cannot edit an approved revision. Most state checks already exist (§1.2); they stay.

### 2.3 Workflow-step matrix (proposed permissions; `●` = may perform, `—` = may not, `?` = owner must decide)

Distinct-actor column applies **in addition** to role holding (§2.4).

| Workflow step | REQ | APR | QS | STO | FIN-V | FIN-A | DEL | Distinct-actor rule (proposed) |
|---|---|---|---|---|---|---|---|---|
| Task create | — | ● | — | — | — | — | ? (OD-10) | Assignee ≠ creator? `DECISION NEEDED (OD-6)` note/task part |
| Task status → done | assignee only | ● | — | — | — | — | — | — |
| Material submit / resubmit | ● (own) | — | — | — | — | — | — | Resubmit = original author (exists) |
| Material approve / return | — | ● | — | — | — | — | ● capped | Approver ≠ author, all amounts (`DECISION NEEDED OD-2`) |
| Dossier submit / resubmit | ● (own) | — | — | — | — | — | — | Resubmit = author (exists) |
| Dossier approve / return | — | ● | — | — | — | — | ● capped | Decider ≠ author (exists); extend to DEL |
| Diary save / submit | ● (own) | — | — | — | — | — | — | Author-only edit/submit (exists) |
| Diary approve / reopen | — | ● | — | — | — | — | ● capped | Decider ≠ author (exists) |
| Quantity record | ● | — | ● | — | — | — | — | — |
| Quantity correct | — | ? (OD-5) | ● | — | — | — | — | Corrector ≠ releaser of that version (exists via `recorded_by`) |
| Quantity release | — | ? (OD-5) | ● | — | — | — | ? | Releaser ≠ author **and** ≠ recorder/corrector of the version (exists A13) |
| BoQ prepare (draft) | — | — | ● ? | — | — | — | — | **New two-step needed** — today single-step publish (A14) |
| BoQ publish baseline | — | ● ? | — | — | — | — | — | Publisher ≠ preparer? `DECISION NEEDED (OD-7)` |
| Schedule prepare / publish | REQ prepares? | ● publishes? | ? | — | — | — | — | Same OD-7 question as BoQ |
| Counterparty / agreement create | — | ● ? | — | — | — | — | — | Creator ≠ approver needs a draft state; today none (A16) — `DECISION NEEDED (OD-7)` |
| Agreement revise | — | ● ? | — | — | — | — | — | Reviser ≠ original creator? OD-7 |
| Allowance create / revise | — | ? | — | ● | — | — | — | STO proposes, APR approves? `DECISION NEEDED (OD-6)` |
| PO create (draft) | ● ? | — | — | ● | — | — | — | Creator recorded (exists) |
| PO issue | — | ● ? | — | ? | — | — | ● capped | **Issuer ≠ creator** (gap A17) — `DECISION NEEDED (OD-6)` |
| PO cancel | — | ● | — | — | — | — | — | Canceller ≠ issuer? OD-6 |
| Delivery receipt | — | — | — | ● | — | — | — | Receiver ≠ PO issuer? OD-6 |
| Stock issue / transfer | — | — | — | ● | — | — | — | — |
| Stock reverse | — | ● ? | — | ? | — | — | — | **Reverser ≠ original actor** (gap A18) — OD-6 |
| Attendance record / correct | ● (site) | ? | — | — | — | — | — | Corrector ≠ recorder? and who sees HR data (§2.5) — `DECISION NEEDED (OD-8)` |
| Certification allocate | — | — | ● | — | — | — | — | Allocator ≠ certifier of same allocation? `DECISION NEEDED (OD-5)` |
| Certification certify (accepted) | — | ? | ● | — | — | — | — | Certifier ≠ measurement recorder/releaser **and** ≠ allocator? OD-5 |
| Cert. remap / replace / cross / split / merge | — | — | ● | — | — | — | — | Actor ≠ allocation creator? OD-5 |
| Claim create / amend (draft) | ● ? | ? | — | — | — | — | — | Today manager-only (A21); opening draft creation to REQ/QS is `DECISION NEEDED (OD-3)` |
| Claim submit | author | — | — | — | — | — | — | Submitter = revision author? OD-3 |
| Claim return / approve | — | ● | — | — | — | — | ● capped | **Decider ≠ creator, ≠ submitter, ≠ amender** (gap A21) — OD-3, threshold OD-2/OD-9 |
| Advance record | — | — | — | — | FIN-V ● | — | — | Recorder ≠ settlement applier? OD-4 |
| Settlement record/apply | — | — | — | — | ? | ● ? | — | Applier ≠ advance recorder? OD-4 |
| Payable recognize | — | ? | — | — | FIN-V ● ? | — | — | Recognizer ≠ claim approver? OD-4 |
| Payment evidence (verify) | — | — | — | — | FIN-V ● | — | — | **Verifier ≠ allocator** (gap A22) — OD-4 |
| Payable allocate | — | — | — | — | — | FIN-A ● | — | Allocator ≠ verifier of that evidence (gap A22) |
| Payable adjust | — | ● ? | — | — | — | ? | — | Adjuster ≠ recognizer/verifier/allocator of that payable? OD-4 |
| Budget create / revise | — | ? | ? | — | — | — | — | **Creator ≠ approver** — needs two-step (gap A23, OD-7); QS read/prep role OD-8 |

### 2.4 Separation-of-duties rules (proposed — each needs owner sign-off)

- **S1 `DECISION NEEDED (OD-2)`:** No self-approval **at any amount**, vs. no self-approval **above threshold T** (with T per workflow, OD-9). The four workflows that already enforce S1 absolutely (materials, dossiers, diary, quantity release) are the precedent; extending S1 to claims/payables/certification/PO/stock-reversal is the main B3 change.
- **S2 `DECISION NEEDED (OD-3)`:** Claim chain: creator, submitter, amender, approver are pairwise distinct for the same revision (returner may be the approver).
- **S3 `DECISION NEEDED (OD-4)`:** Money chain: verifier ≠ allocator for the same evidence; recognizer ≠ allocator for the same payable; adjuster ≠ recognizer/verifier/allocator for the same payable; advance recorder ≠ settlement applier.
- **S4 `DECISION NEEDED (OD-5)`:** QS chain: recorder/corrector ≠ releaser (exists); releaser ≠ allocator?; allocator ≠ certifier; remap/replace/cross/split/merge actor ≠ original allocation actor.
- **S5 `DECISION NEEDED (OD-6)`:** Supply/Stores chain: PO creator ≠ issuer; issuer ≠ receiver (delivery receipt); reverser ≠ original movement actor; allowance creator ≠ allowance approver (if two-step adopted).
- **S6 `DECISION NEEDED (OD-7)`:** Single-step publishes (BoQ, schedule, budget approval, agreement creation) either gain a prepare→approve split with distinct actors, or the owner explicitly accepts single-actor publish for named workflows/projects. Silence is not acceptance.
- **Delegation `DECISION NEEDED (OD-10)`:** if DEL is adopted — delegate is a named account, per project + workflow, with amount cap ≤ delegator's cap, fixed expiry, no sub-delegation, delegate may not decide items authored by the delegator, all delegated decisions auditable as `actor=delegate, on_behalf_of=delegator`. Whether delegation exists at all is itself OD-10.

### 2.5 Viewing rights for sensitive reads (proposed — `DECISION NEEDED (OD-8)`)

Today every row in Table B is member-wide (§1.3). Proposed target (owner to sign/amend per cell; `●` full, `◐` scoped/redacted, `—` none):

| Sensitive read | REQ | APR | QS | STO | FIN-V | FIN-A | DEL |
|---|---|---|---|---|---|---|---|
| Own submissions, queue, diary/quantities task data | ● own | ● project | ● project (quantities) | ◐ stock-relevant | — | — | delegator's scope |
| Dossier files (B5) | ● own dossiers | ● project | ◐ technical categories? | — | — | — | delegator's scope |
| Counterparty tax/contacts (B10) | ◐ name only? | ● | ◐ | ◐ supplier only? | ● | ● | — |
| PO prices/amounts (B11) | — | ● | ◐ quantities | ● | ● | ◐ | — |
| Stock ledger (B12) | — | ◐ exceptions | ◐ allowances | ● | — | — | — |
| Attendance/HR (B13) | ◐ own crew? | ● ? | — | — | — | — | — |
| Certification values (B14) | — | ◐ | ● | — | ◐ amounts | ◐ | — |
| Claim amounts/history (B15) | ◐ own claims | ● | ◐ certified qty | — | ● | ● | capped scope |
| Payable amounts + evidence refs/notes (B16) | — | ◐ balances? | — | — | ● | ● | — |
| Budget (B17) | — | ● | ◐ own lines? | — | ● | ● | — |
| Cashflow (B18) | — | ◐ totals? | — | — | ● | ● | — |
| Reports JSON (B19) | ◐ quantities only? | ● | ◐ quantities/acceptance | ◐ stock sections? | ● | ● | delegator's scope |
| **Reports CSV export (B19)** | — (proposed export is finance/QS-gated) | ? | ? | — | ● | ● | — |
| Portfolio alerts (B20) | — | ● own projects | ◐ delay/stock | ◐ stock | ● cost variance | ● cost variance | — |

Cross-project/portfolio visibility beyond membership is `DECISION NEEDED (OD-11)` — today a non-member project is completely absent (B20), which the proposal keeps unless the owner explicitly creates an executive/portfolio role.

### 2.6 Denial semantics (proposed — `DECISION NEEDED (OD-12)`)

Keep today's existence-hiding `404` for non-members/cross-project IDs. For a **member** who lacks the role/amount/distinct-actor right, today the code mixes `403` (manager/author checks) and `404` (visibility predicates). Proposed: `403` for authenticated members denied by role/amount/SoD on a record they can see, `404` where visibility itself is the gate — owner to confirm, since it changes API contracts tests rely on.

### 2.7 Decision register for the owner (numbered for the PM)

1. **OD-1 Role set & combinations.** Confirm the §2.1 role set; may one account hold multiple roles per project, and which combinations are forbidden outright?
2. **OD-2 Self-approval.** Absolute ban on author=approver at all amounts, or only above a threshold? (If threshold-based: who may self-approve small items, and is that audited?)
3. **OD-3 Claims.** Who may create/amend draft claims today-manager-only (REQ? QS? APR?), and must creator/submitter/amender all differ from approver?
4. **OD-4 Payables SoD.** Must verifier ≠ allocator, recognizer ≠ allocator, adjuster ≠ recognizer/verifier/allocator, advance recorder ≠ settlement applier? May one finance person wear FIN-V and FIN-A sequentially on *different* items?
5. **OD-5 QS/certification.** Must releaser ≠ allocator and allocator ≠ certifier? Who may remap/replace/cross/split/merge, and may they do so to their own allocations?
6. **OD-6 Supply/Stores.** PO creator ≠ issuer? Issuer ≠ receiver? Reverser ≠ original actor? Allowance: STO creates, APR approves — or STO does both?
7. **OD-7 Single-step publishes.** Do BoQ, schedule, budget approval and agreement creation need a prepare→approve split with distinct actors, or is single-actor publish explicitly accepted (for which workflows/projects)?
8. **OD-8 Sensitive reads.** Sign/amend the §2.5 viewing matrix — in particular budget, cashflow, reports+CSV, payable evidence references/notes, attendance/HR data, dossier files, counterparty tax/contacts. Member-wide today.
9. **OD-9 Amount thresholds.** VND values per workflow (materials estimate, claim revision, PO total, payable recognize/evidence/allocate/adjust, budget line), per-document vs cumulative/day, and escalation (second approver? owner?) above threshold. No threshold code exists today.
10. **OD-10 Delegation.** Is DEL adopted at all? If yes: project+workflow scope, amount cap, max duration, no sub-delegation, delegate ≠ approver of delegator's own items, audit shape.
11. **OD-11 Scope of FIN/QS/STO roles.** Per-project assignments only, or workspace-wide assignments covering many projects? Any executive portfolio viewer beyond membership?
12. **OD-12 Denial semantics.** Confirm §2.6 (`404` non-member vs `403` member-lacks-permission) and author-only vs project-wide visibility for drafts/tasks/diary.
13. **OD-13 Backfill & pilot.** Confirm `manager→APR`, `member→REQ` mapping and the named pilot-project assignments before migration; who administers role grants afterwards (no endpoint exists today, A25)?
14. **OD-14 Session dependency.** B3's mid-session revocation guarantees (§1.1 RL/RL+A) rest on today's single-session-per-account model. Confirm B3 first slice proceeds on that model, with per-device sessions/MFA delivered by Workstream C, rather than blocking B3 on C.

---

## 3. Gap list — divergence from the proposal, sized

Sizes: **S** = small gate change (Python check in existing transaction, no schema change); **M** = new role column/migration (+ triggers/grants) with gate changes; **L** = new module work (new state machine/table/endpoint).

| ID | Gap (evidence → proposal) | Size | Detail |
|---|---|---|---|
| G-1 | Binary role column, one role per account/project (`001:19-20`) → multi-role assignments (§2.1) | **M** | New migration (022+): separate assignment table (account may hold several roles per project) is cleaner than widening the PK; backfill per OD-13; `material_lock_membership` must return role *set*; `runtime_roles.py` grants + seed/tests updated |
| G-2 | Claims: blanket manager gate, no SoD (A21) → S2 + thresholds | **S** for distinct-actor (compare `created_by` + decision actors in `_approve/_return`, `_amend` already loads claim header `claims.py:318`); **M** when role permissions replace `manager=True` (`claims.py:557`) | DB trigger `017:344-351` must be updated with the migration or it rejects REQ-created drafts / non-manager approvers |
| G-3 | Payables: verifier=allocator etc. all possible (A22) → S3 | **S** for distinct-actor checks (`verified_by` at `payables.py:60,135`; `recognized_by:30,116` are already stored and selected); **M** for FIN-V/FIN-A permission split at `:280` | Triggers `018:167-176,263-265` move with migration |
| G-4 | Certification: allocator=certifier possible (A20) → S4 | **S** for allocator≠certifier (`actor_id` stored on allocations `certification.py:479-483` and certificates `:610`); **M** for QS-vs-APR permission split at `:1044` | Trigger `016:236` moves with migration |
| G-5 | Supply/Stock: creator=issuer, reverser=original (A17/A18) → S5 | **S** — add `created_by`/`actor_id` to the selects at `supply.py:281-283`, `stock.py:371-375` and compare in-transaction; **M** for STO/APR split at `supply.py:337`, `stock.py:443` | Triggers `013:276,296`, `014:181` move with migration |
| G-6 | Quantity correct: self-correction allowed (A12) → S4 (corrector≠releaser already; corrector vs original recorder is OD-5) | **S** if owner requires distinct corrector (`_revise:242-258` has `head["recorded_by"]`) | No schema change |
| G-7 | Residual revocation windows (§1.1): (a) dossiers list/detail ID-only (B3/B4); (b) portfolio `_projects`+stock alerts (B20); (c) browser detail `session_hash=None` branch (B2); (d) `session_hash=None` service bypass (§1.1 caveat); (e) wall-clock expiry after last `_session` where handlers take further locks (A12/A13/A18); (f) credential-disable is point-in-time, never locked (A24) | **S** each in code: add `session_hash` to `dossiers.list_dossiers/detail` (`dossiers.py:189,222`) + browser call sites (`browser_app.py:1231,1249`) reusing the `_session→_membership→_session` pattern; lock membership in portfolio per project (or re-run `_authorize` per project before `_stock_alerts`, `portfolio.py:246`); delete/require the hash in `browser_app.detail:1296-1308`; make `session_hash` required on HTTP-facing entry points; add a final `_session` before commit-equivalent writes in quantity/stock handlers if OD-12/acceptance tests demand expiry-after-lock denial. (f) locking the credentials row needs a grant decision — fold into Workstream C | (a)–(e) are deliberately B3-sized; (f) is C (§2.7 OD-14) |
| G-8 | Sensitive reads member-wide (B7–B19) → §2.5 matrix | **S per read after G-1** (replace `_authorize(db, scope)` with permission check at the listed lines); **M** overall because it depends on the role migration | CSV export (B19) must re-check export permission, not rely on `read()` alone, once JSON and export rights diverge |
| G-9 | No amount thresholds anywhere (grep: no `threshold` in `foundation/*.py`) → §2.2(3), OD-9 | **M** | Threshold config (code constants vs DB table is itself an owner/engineering decision), amount extraction per workflow at the gate sites in §2.2(3), escalation actor rule |
| G-10 | No delegation model → DEL (§2.1) | **L** | New table (delegator, delegate, project, workflow, cap, expiry, revoked_at), enforcement inside `_authorize`, audit fields `on_behalf_of`, UI/admin endpoint (none exists, A25) |
| G-11 | DB triggers hard-code `member`/`manager` (11 manager sites, §1.1(6)) | **M (with G-1)** | Each trigger must be re-pointed at the new assignment table/permissions in the same migration, or new roles are rejected at insert time even when Python allows them |
| G-12 | Single-step publishes with no draft state: BoQ (A14), schedule (A15), budget (A23), agreements (A16) → S6/OD-7 | **L** per workflow if split adopted (new draft state, transitions, UI, receipts); **S** (documented acceptance) if owner accepts single-actor publish | Cannot be labelled "small gate change" — there is no second step to gate |
| G-13 | Attendance/tasks visibility & correction rights (A6/A7/A19, B6/B13) | **S** after G-1 (role checks at `attendance.py:220`, `tasks.py:50,64,130-131`; scoped task list/detail queries) | HR-data visibility is OD-8, not an engineering assumption |
| G-14 | No role-administration endpoint or audit (A25) | **L** (endpoint + audit) or **M** if kept as migration-run admin tooling for the pilot | Needed before G-1 assignments can be operated; can follow the first enforcement slice |
| G-15 | Session model: one session/account, no per-device revocation (`002:13-17`, `browser_app.py:241-243`) | **L — Workstream C**, not B3 | B3 matrix enforcement (§2.2) is designed to sit inside the existing RL/RL+A transaction pattern so C can swap the session store underneath it (OD-14) |

### 3.1 Minimal first implementation slice (once §2.7 is signed)

Designed to close the money-path self-approval holes and the worst read exposure without G-10/G-12/G-15:

1. **Migration 022 (G-1+G-11):** role-assignment table (multiple roles per account/project), backfill per OD-13 (`manager→APR`, `member→REQ` plus any pilot QS/STO/FIN assignments the owner names), re-point the 11 manager triggers and `material_lock_membership` at the new model. `project_members.role` kept read-only during transition or dropped per migration-owner call.
2. **One central gate (G-2–G-6, G-8):** replace the 12 local `_authorize` copies with a single in-transaction helper in `material_requests.py` — session lock → assignment lock → fresh session recheck → permission(action, project, amount) → distinct-actor predicates — preserving today's RL+A ordering. Migrate **claims + payables + materials** first (A21/A22/A2), then certification/supply/stock distinct-actor checks (G-4/G-5, small), then sensitive-read permissions for budget/cashflow/reports/payables (G-8).
3. **Fix the ID-only reads (G-7a–c)** in the same slice: dossiers list/detail and portfolio stock branch get the RL pattern; `browser_app.detail` loses its hash-less branch on the HTTP path.
4. **Tests (§4)** for exactly those paths, in the existing PG test style, before the slice is called done.

Explicitly **out** of slice 1: delegation (G-10), BoQ/schedule/budget/agreement two-step splits (G-12), thresholds beyond the values the owner signs in OD-9 (G-9 — if OD-9 is deferred, slice 1 ships S1-absolute SoD and thresholds follow as G-9), per-device sessions (G-15/Workstream C), role-admin UI (G-14).

---

## 4. Acceptance tests required for B3 completion (named, not written)

Style follows the existing suites: real PostgreSQL via `BrowserFixture`/`LoopbackProcessFixture`, `self.http(token, method, path)` and per-module helpers (`post_claim`, `post_payable`, `self.step`, `self.send`, `self.release`), denial asserted by status **and** by unchanged row counts via the fixture owner connection (pattern at `tests/test_postgres_claims.py:185-186,277-278`, `tests/test_postgres_quantities.py:329-332`). Already covered today — do **not** re-write, extend only where noted: material self-approve (`test_postgres_material_requests.py:94-96`), dossier self-decide (`test_postgres_dossiers.py:59-69`), quantity self-release incl. corrector (`test_postgres_quantities.py:318-350`), mid-session expiry/disable/revoke/demote harnesses (`test_postgres_boq.py:422-438,551`, `test_postgres_diary.py:730,778`, `test_postgres_schedule.py:278,318`), file-revocation-while-writing (`test_postgres_project_files.py:211-230`), task demotion UI/session (`test_postgres_browser_app.py:634-831`), member-cannot-write 403s (`test_postgres_claims.py:541-546`, `test_postgres_payables.py:526-535`, `test_postgres_supply.py:185,270`, `test_postgres_stock.py:370-372`).

Required new tests (name → suite → assertion):

| # | Test name (proposed) | Suite (existing style) | Must prove |
|---|---|---|---|
| T1 | `test_claim_creator_cannot_submit_return_amend_or_approve_own_revision` | `test_postgres_claims.py` (`post_claim`) | Creator=manager token: submit/return/amend by creator after submit succeeds only for distinct actors per OD-3; creator approve → `403`; **state unchanged**: `claim_decisions` + `commercial_commands` counts and revision state identical before/after (owner-connection count pattern); distinct approver then succeeds |
| T2 | `test_claim_amount_over_threshold_requires_second_approver` | `test_postgres_claims.py` | Above OD-9 threshold, single APR approve → `403/409` (per OD-12), no decision row; second distinct approver (or escalation path) approves. *Only if OD-9 sets thresholds* |
| T3 | `test_payable_verifier_cannot_allocate_own_evidence_and_recognizer_cannot_allocate` | `test_postgres_payables.py` (`post_payable`) | Same token records evidence then allocates → `403`, zero `payable_allocations` rows, evidence `unallocated_vnd` unchanged; recognizer-as-allocator likewise; FIN-A distinct actor allocates; replay of the denied key by the allocator is a fresh command, not a receipt leak |
| T4 | `test_payable_adjuster_must_differ_from_recognizer_verifier_allocator` | `test_postgres_payables.py` | Adjust by recognizer/verifier/allocator → `403`, no `payable_adjustments` row, `remaining_vnd` unchanged; distinct FIN-A/APR adjust succeeds (per OD-4) |
| T5 | `test_certifier_cannot_certify_own_allocation_and_allocator_cannot_self_certify_measurement` | `test_postgres_certification.py` | Allocator token certifies own allocation → `403`, no certificate/debit rows; measurement releaser-as-certifier likewise if OD-5 requires; distinct QS certifies |
| T6 | `test_po_creator_cannot_issue_and_issuer_cannot_cancel_own_order_stock_reverser_must_differ` | `test_postgres_supply.py` + `test_postgres_stock.py` | Creator issue → `403` + PO still `draft`, no receipt; issuer cancel → `403`; distinct issuer succeeds. Stock: original actor reverse → `403`, movement count/balances unchanged; distinct STO/APR reverse succeeds |
| T7 | `test_quantity_released_version_cannot_be_self_corrected_by_recorder` | `test_postgres_quantities.py` (`correct` helper) | Recorder-with-QS-role corrects own released measurement → `403` + event count unchanged (extends existing `:318-350` release tests to the correction step, OD-5) |
| T8 | `test_revocation_and_demotion_during_claim_and_payable_lock_wait_write_nothing` | `test_postgres_claims.py` / `test_postgres_payables.py`, reusing the paused-writer harness (`test_postgres_boq.py:422-438` scenarios; `test_postgres_project_files.py:211-230` blocked-revoker pattern) | While the writer is paused holding/blocked on locks: revoke membership → `404` and demote manager→member → `403` on resume; assert **no** decision/receipt/payable/allocation rows and balances unchanged |
| T9 | `test_dossier_list_and_detail_observe_mid_session_revocation` | `test_postgres_dossiers.py` | After `identity()`-equivalent start, revoke author membership (owner connection) then GET list/detail/file → `404`, no metadata/bytes (closes B3/B4 ID-only gap, G-7a) |
| T10 | `test_sensitive_reads_scoped_by_role_not_membership` | `test_postgres_budget.py` / cashflow / reports suites + `test_postgres_portfolio_reports.py` | REQ (member-equivalent) token: GET budget, cashflow, reports JSON → denied per OD-8/OD-12 (`403`); reports `?format=csv` → denied and **no CSV bytes**; FIN-V/FIN-A/QS tokens per signed matrix succeed; counts/totals for a hidden second project absent from portfolio |
| T11 | `test_cross_project_actions_and_reads_denied_404_with_state_unchanged` | `test_postgres_claims.py::test_isolation_across_party_project_and_tenant` pattern (`:364`), extended to payables/certification/supply/stock | Manager of project A (not member of B): approve claim / allocate payable / certify / issue PO / download dossier file in B → `404`; B row counts, balances and stock unchanged |
| T12 | `test_file_download_scoped_to_signed_file_roles` | `test_postgres_project_files.py` | Non-author non-FIN/APR member (e.g. STO/REQ per OD-8) downloads another author's dossier file → `404/403` per OD-12; derivative: motion/revision IDs from another project → `404` with object store untouched |
| T13 | `test_delegated_approver_scope_cap_and_expiry` | New/behavioural suite in claims style | Delegate within project+workflow+cap+expiry approves; delegate over cap, after expiry, in another workflow/project, on delegator-authored item, or attempting sub-delegation → denied, state unchanged; decision rows show delegate + `on_behalf_of`. *Only if OD-10 adopts DEL* |
| T14 | `test_denied_actions_leave_business_state_byte_identical` (parametrised gate-denial harness) | New shared helper reused by T1–T13 suites | For each denied call in §4: snapshot counts **and** sums (claims decisions, payables remaining, allocation totals, stock balances, budget versions, certificate counts, dossier/material events, command receipts) before/after via owner connection; all equal; the same key reused by an *authorized distinct* actor behaves as a new command, and exact replay by the original authorized actor still returns the stored receipt (existing replay tests keep passing) |
| T15 | `test_receipt_replay_after_demotion_is_denied_not_returned` | `test_postgres_payables.py` pattern from `test_postgres_boq.py:325-334` | Successful approve/allocation, then demote actor, replay exact payload+key → `403/404`, no second effect; re-promotion + replay → original receipt, still no second effect |

B3 completion additionally requires the §1.3 B-row reads to keep passing their existing suites after G-8 scoping (budget/cashflow/reports/portfolio/payables tests currently use member tokens for reads — those fixtures must be re-pointed at the signed roles, which is a test-migration cost of G-1/G-8, not a reason to keep member-wide reads).

---

## Appendix — evidence index (all at `be67882`)

- Role store: `foundation/migrations/001_material_requests.sql:15-22`; sessions: `002_browser_sessions.sql:4-19`; membership lock helper: `003_runtime_membership_lock.sql:16-34`
- Primitives: `_membership` `foundation/material_requests.py:36-42`; `_session` `:45-62`; canonical `_authorize` `foundation/claims.py:88-99`
- HTTP identity/login/logout: `foundation/browser_app.py:213-252,268-271,411-452`
- Manager-trigger sites: §1.1(6)
- Closeout directive: `docs/Fastcons-Production-Closeout-2026-12-12.md:39` (B3), `:40` (B4), `:57-59` (workstreams A/C), `:100-106,111` (rows 21–27 acceptance context)

*End of proposal. Owner decisions OD-1…OD-14 (§2.7) are required before any §2 rule is implemented; §3.1 is the agreed-shape first slice once those decisions are signed.*
