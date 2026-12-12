-- OD-4 (production decisions 2026-12-12): payable adjustments are two-step.
-- A manager proposes an adjustment (status 'pending', proposed_by = actor);
-- a different manager approves it (status 'approved', approved_by set). The
-- approver must also differ from the payable's recognizer. Pending rows never
-- count toward a payable balance: every balance sum (018 allocation/adjustment
-- checks, service and reports) counts approved adjustments only.
--
-- Backfill semantics for rows written by the former single-step flow: they are
-- documented legacy *approved* adjustments. proposed_by and approved_by both
-- take the original actor_id and approved_at takes adjusted_at, so their
-- balances and report cutoffs are unchanged by this migration. New rows must
-- start pending; only the pending -> approved transition may update a row,
-- with every proposed field unchanged. Identity here is account_id (the
-- synthetic pilot stand-in for a person; production person identity arrives
-- with Workstream C SSO subjects, OD-2).

DROP TRIGGER payable_adjustments_immutable ON payable_adjustments;
DROP TRIGGER payable_adjustments_check ON payable_adjustments;
DROP FUNCTION payable_adjustment_check();

ALTER TABLE payable_adjustments
    ADD COLUMN status text NOT NULL DEFAULT 'approved'
        CHECK (status IN ('pending', 'approved')),
    ADD COLUMN proposed_by uuid REFERENCES accounts,
    ADD COLUMN approved_by uuid REFERENCES accounts,
    ADD COLUMN approved_at timestamptz;

UPDATE payable_adjustments
SET proposed_by = actor_id, approved_by = actor_id, approved_at = adjusted_at
WHERE proposed_by IS NULL;

ALTER TABLE payable_adjustments
    ALTER COLUMN proposed_by SET NOT NULL,
    ADD CONSTRAINT payable_adjustments_proposer_actor
        CHECK (proposed_by = actor_id),
    ADD CONSTRAINT payable_adjustments_approval_shape CHECK (
        (status = 'pending' AND approved_by IS NULL AND approved_at IS NULL)
        OR (status = 'approved' AND approved_by IS NOT NULL AND approved_at IS NOT NULL));

-- The receipt namespace grows by the two adjustment steps; the historical
-- single-step 'adjust' action stays valid for rows already recorded. The
-- 019 budget actions must stay in the rebuilt list.
ALTER TABLE commercial_commands DROP CONSTRAINT commercial_commands_action_check;
ALTER TABLE commercial_commands ADD CONSTRAINT commercial_commands_action_check
    CHECK (action IN ('create', 'submit', 'return', 'amend', 'approve', 'advance',
                      'settlement', 'recognize', 'evidence', 'allocate', 'adjust',
                      'budget', 'revise_budget',
                      'propose_adjustment', 'approve_adjustment'));

-- Allocation backstop from 018, corrected to count approved adjustments only.
CREATE OR REPLACE FUNCTION payable_allocation_check() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    evidence_party uuid;
    evidence_amount bigint;
    evidence_used bigint;
    payable_party uuid;
    payable_amount bigint;
    payable_used bigint;
    adjustment_total bigint;
    verifier uuid;
    recognizer uuid;
BEGIN
    EXECUTE format($query$
        SELECT counterparty_id, amount_vnd::bigint, verified_by FROM %1$I.payment_evidence
        WHERE workspace_id = $1 AND project_id = $2 AND id = $3
    $query$, TG_TABLE_SCHEMA) INTO evidence_party, evidence_amount, verifier
        USING NEW.workspace_id, NEW.project_id, NEW.evidence_id;
    EXECUTE format($query$
        SELECT party_id, amount_vnd::bigint, recognized_by FROM %1$I.payables
        WHERE workspace_id = $1 AND project_id = $2 AND id = $3
    $query$, TG_TABLE_SCHEMA) INTO payable_party, payable_amount, recognizer
        USING NEW.workspace_id, NEW.project_id, NEW.payable_id;
    IF evidence_party IS NULL OR payable_party IS NULL THEN
        RAISE EXCEPTION 'Allocation source is missing' USING ERRCODE = '23514';
    END IF;
    -- OD-4 backstop for direct SQL: the allocator differs from both the
    -- evidence verifier and the payable recognizer (account identity).
    IF NEW.actor_id = verifier THEN
        RAISE EXCEPTION 'Evidence verifier cannot allocate it' USING ERRCODE = '23514';
    END IF;
    IF NEW.actor_id = recognizer THEN
        RAISE EXCEPTION 'Payable recognizer cannot allocate to it' USING ERRCODE = '23514';
    END IF;
    IF evidence_party IS DISTINCT FROM payable_party THEN
        RAISE EXCEPTION 'Payment evidence belongs to another party' USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT COALESCE(sum(amount_vnd), 0)::bigint FROM %1$I.payable_allocations
        WHERE workspace_id = $1 AND project_id = $2 AND evidence_id = $3
    $query$, TG_TABLE_SCHEMA) INTO evidence_used
        USING NEW.workspace_id, NEW.project_id, NEW.evidence_id;
    IF evidence_used + NEW.amount_vnd > evidence_amount THEN
        RAISE EXCEPTION 'Allocation exceeds the payment evidence amount'
            USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT COALESCE(sum(delta_vnd), 0)::bigint FROM %1$I.payable_adjustments
        WHERE workspace_id = $1 AND project_id = $2 AND payable_id = $3
          AND status = 'approved'
    $query$, TG_TABLE_SCHEMA) INTO adjustment_total
        USING NEW.workspace_id, NEW.project_id, NEW.payable_id;
    EXECUTE format($query$
        SELECT COALESCE(sum(amount_vnd), 0)::bigint FROM %1$I.payable_allocations
        WHERE workspace_id = $1 AND project_id = $2 AND payable_id = $3
    $query$, TG_TABLE_SCHEMA) INTO payable_used
        USING NEW.workspace_id, NEW.project_id, NEW.payable_id;
    IF payable_used + NEW.amount_vnd > payable_amount + adjustment_total THEN
        RAISE EXCEPTION 'Allocation exceeds the payable balance' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION payable_allocation_check() FROM PUBLIC;

-- A proposal is a pending row by a project manager. It changes no balance;
-- the projected check keeps obviously impossible proposals out, and approval
-- re-checks the balance under the payable lock.
CREATE FUNCTION payable_adjustment_proposal_check() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    manager boolean;
    payable_amount bigint;
    adjustment_total bigint;
    allocated bigint;
BEGIN
    IF NEW.status IS DISTINCT FROM 'pending' OR NEW.approved_by IS NOT NULL
       OR NEW.approved_at IS NOT NULL THEN
        RAISE EXCEPTION 'New payable adjustments must start pending'
            USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT EXISTS (SELECT 1 FROM %1$I.project_members m
            WHERE m.workspace_id = $1 AND m.project_id = $2
              AND m.account_id = $3 AND m.role = 'manager')
    $query$, TG_TABLE_SCHEMA) INTO manager
        USING NEW.workspace_id, NEW.project_id, NEW.proposed_by;
    IF NOT manager THEN
        RAISE EXCEPTION 'Payable adjustment proposals require a project manager'
            USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT amount_vnd::bigint FROM %1$I.payables
        WHERE workspace_id = $1 AND project_id = $2 AND id = $3
    $query$, TG_TABLE_SCHEMA) INTO payable_amount
        USING NEW.workspace_id, NEW.project_id, NEW.payable_id;
    IF payable_amount IS NULL THEN
        RAISE EXCEPTION 'Payable adjustment target is missing' USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT COALESCE(sum(delta_vnd), 0)::bigint FROM %1$I.payable_adjustments
        WHERE workspace_id = $1 AND project_id = $2 AND payable_id = $3
          AND status = 'approved'
    $query$, TG_TABLE_SCHEMA) INTO adjustment_total
        USING NEW.workspace_id, NEW.project_id, NEW.payable_id;
    EXECUTE format($query$
        SELECT COALESCE(sum(amount_vnd), 0)::bigint FROM %1$I.payable_allocations
        WHERE workspace_id = $1 AND project_id = $2 AND payable_id = $3
    $query$, TG_TABLE_SCHEMA) INTO allocated
        USING NEW.workspace_id, NEW.project_id, NEW.payable_id;
    IF payable_amount + adjustment_total + NEW.delta_vnd < allocated THEN
        RAISE EXCEPTION 'Adjustment would make the payable balance negative'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION payable_adjustment_proposal_check() FROM PUBLIC;
CREATE TRIGGER payable_adjustments_proposal_check BEFORE INSERT ON payable_adjustments
    FOR EACH ROW EXECUTE FUNCTION payable_adjustment_proposal_check();

-- The ONLY permitted rewrite of adjustment history is pending -> approved:
-- status, approved_by and approved_at change, every proposed field is
-- identical, the approver is a project manager different from the proposer
-- and from the payable recognizer, and the approved balance stays covered.
CREATE FUNCTION payable_adjustment_approval_check() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    manager boolean;
    recognizer uuid;
    payable_amount bigint;
    adjustment_total bigint;
    allocated bigint;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Payable adjustment history is append-only' USING ERRCODE = '23514';
    END IF;
    IF OLD.status IS DISTINCT FROM 'pending' OR NEW.status IS DISTINCT FROM 'approved'
       OR NEW.approved_by IS NULL OR NEW.approved_at IS NULL
       OR (NEW.workspace_id, NEW.project_id, NEW.id, NEW.payable_id, NEW.delta_vnd,
           NEW.reason, NEW.actor_id, NEW.adjusted_at, NEW.proposed_by)
          IS DISTINCT FROM
          (OLD.workspace_id, OLD.project_id, OLD.id, OLD.payable_id, OLD.delta_vnd,
           OLD.reason, OLD.actor_id, OLD.adjusted_at, OLD.proposed_by) THEN
        RAISE EXCEPTION 'Payable adjustment history is append-only' USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT EXISTS (SELECT 1 FROM %1$I.project_members m
            WHERE m.workspace_id = $1 AND m.project_id = $2
              AND m.account_id = $3 AND m.role = 'manager')
    $query$, TG_TABLE_SCHEMA) INTO manager
        USING NEW.workspace_id, NEW.project_id, NEW.approved_by;
    IF NOT manager THEN
        RAISE EXCEPTION 'Payable adjustment approval requires a project manager'
            USING ERRCODE = '23514';
    END IF;
    IF NEW.approved_by = NEW.proposed_by THEN
        RAISE EXCEPTION 'Adjustment proposer cannot approve it' USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT recognized_by FROM %1$I.payables
        WHERE workspace_id = $1 AND project_id = $2 AND id = $3
    $query$, TG_TABLE_SCHEMA) INTO recognizer
        USING NEW.workspace_id, NEW.project_id, NEW.payable_id;
    IF recognizer IS NULL THEN
        RAISE EXCEPTION 'Payable adjustment target is missing' USING ERRCODE = '23514';
    END IF;
    IF NEW.approved_by = recognizer THEN
        RAISE EXCEPTION 'Payable recognizer cannot approve its adjustment'
            USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT amount_vnd::bigint FROM %1$I.payables
        WHERE workspace_id = $1 AND project_id = $2 AND id = $3
    $query$, TG_TABLE_SCHEMA) INTO payable_amount
        USING NEW.workspace_id, NEW.project_id, NEW.payable_id;
    EXECUTE format($query$
        SELECT COALESCE(sum(delta_vnd), 0)::bigint FROM %1$I.payable_adjustments
        WHERE workspace_id = $1 AND project_id = $2 AND payable_id = $3
          AND status = 'approved'
    $query$, TG_TABLE_SCHEMA) INTO adjustment_total
        USING NEW.workspace_id, NEW.project_id, NEW.payable_id;
    EXECUTE format($query$
        SELECT COALESCE(sum(amount_vnd), 0)::bigint FROM %1$I.payable_allocations
        WHERE workspace_id = $1 AND project_id = $2 AND payable_id = $3
    $query$, TG_TABLE_SCHEMA) INTO allocated
        USING NEW.workspace_id, NEW.project_id, NEW.payable_id;
    IF payable_amount + adjustment_total + NEW.delta_vnd < allocated THEN
        RAISE EXCEPTION 'Adjustment would make the payable balance negative'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION payable_adjustment_approval_check() FROM PUBLIC;
CREATE TRIGGER payable_adjustments_approval_check BEFORE UPDATE OR DELETE
    ON payable_adjustments
    FOR EACH ROW EXECUTE FUNCTION payable_adjustment_approval_check();
