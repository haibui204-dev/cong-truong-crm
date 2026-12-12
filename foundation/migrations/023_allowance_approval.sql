-- OD-6 (production decisions 2026-12-12, Stores): material allowances are
-- two-step. Any project member (Stores, in binary pilot roles) proposes an
-- allowance or a limit revision (status 'pending', proposed_by = actor_id);
-- a project *manager* other than the proposer approves it ('approved').
-- Only approved versions are effective: reads/judgement use the latest
-- approved version, a pending proposal stays visible but never counts, and
-- revising an approved allowance creates a pending version while the prior
-- approved version stays effective until approval. At most one version per
-- allowance may be pending.
--
-- Backfill semantics for rows written by the former single-step flow: they
-- are documented legacy *approved* allowances. proposed_by and approved_by
-- both take the original actor_id and approved_at takes created_at, so the
-- effective limit of pre-023 rows is unchanged by this migration. New rows
-- must start pending; only the pending -> approved transition may update a
-- version row, with every proposed field unchanged. Identity here is
-- account_id (the synthetic pilot stand-in for a person; production person
-- identity arrives with Workstream C SSO subjects, OD-2).
--
-- The same migration adds the OD-6 purchase-order/stock backstops for direct
-- SQL: a purchase order's creator cannot issue it, its issuer cannot cancel
-- it (a draft, which has no issuer yet, may still be cancelled by its
-- creator; cancelling an issued order by its creator is allowed because the
-- creator was independent of the issuer), a goods receiver cannot be the
-- purchase order's issuer, and a stock reversal actor cannot be the original
-- movement actor (executor-distinct interpretation: the reversal is performed
-- immediately by the approving second actor, preserving the single-command
-- receipt semantics; there is no pending-reversal state).

DROP TRIGGER supply_allowance_versions_immutable ON supply_allowance_versions;

ALTER TABLE supply_allowance_versions
    ADD COLUMN status text NOT NULL DEFAULT 'approved'
        CHECK (status IN ('pending', 'approved')),
    ADD COLUMN proposed_by uuid REFERENCES accounts,
    ADD COLUMN approved_by uuid REFERENCES accounts,
    ADD COLUMN approved_at timestamptz;

UPDATE supply_allowance_versions
SET proposed_by = actor_id, approved_by = actor_id, approved_at = created_at
WHERE proposed_by IS NULL;

ALTER TABLE supply_allowance_versions
    ALTER COLUMN status SET DEFAULT 'pending',
    ALTER COLUMN proposed_by SET NOT NULL,
    ADD CONSTRAINT supply_allowance_versions_proposer_actor
        CHECK (proposed_by = actor_id),
    ADD CONSTRAINT supply_allowance_versions_approval_shape CHECK (
        (status = 'pending' AND approved_by IS NULL AND approved_at IS NULL)
        OR (status = 'approved' AND approved_by IS NOT NULL AND approved_at IS NOT NULL));

CREATE UNIQUE INDEX supply_allowance_versions_one_pending
    ON supply_allowance_versions (workspace_id, project_id, allowance_id)
    WHERE status = 'pending';

-- The receipt namespace grows by the allowance approval step; the historical
-- single-step actions stay valid for rows already recorded.
ALTER TABLE supply_commands DROP CONSTRAINT supply_commands_action_check;
ALTER TABLE supply_commands ADD CONSTRAINT supply_commands_action_check
    CHECK (action IN
        ('allowance', 'revise_allowance', 'purchase_order', 'issue', 'cancel',
         'approve_allowance'));

-- Writers: allowance proposals (and their command receipts) may come from
-- any project member; purchase orders/lines stay manager-only. Approval is
-- manager-only and is enforced by the approval trigger below on UPDATE.
CREATE OR REPLACE FUNCTION supply_check_writer() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    actor uuid;
    authorised boolean;
BEGIN
    IF TG_TABLE_NAME = 'supply_commands' THEN
        actor := NEW.actor_id;
    ELSIF TG_TABLE_NAME = 'supply_allowance_versions' THEN
        actor := NEW.actor_id;
    ELSE
        actor := NEW.created_by;
    END IF;
    IF TG_TABLE_NAME IN ('purchase_orders', 'purchase_order_lines') THEN
        EXECUTE format($query$
            SELECT EXISTS (SELECT 1 FROM %1$I.project_members m
                WHERE m.workspace_id=$1 AND m.project_id=$2 AND m.account_id=$3
                  AND m.role='manager')
        $query$, TG_TABLE_SCHEMA) INTO authorised
            USING NEW.workspace_id, NEW.project_id, actor;
        IF NOT authorised THEN
            RAISE EXCEPTION 'Purchase order writers must be project managers'
                USING ERRCODE = '23514';
        END IF;
    ELSE
        EXECUTE format($query$
            SELECT EXISTS (SELECT 1 FROM %1$I.project_members m
                WHERE m.workspace_id=$1 AND m.project_id=$2 AND m.account_id=$3)
        $query$, TG_TABLE_SCHEMA) INTO authorised
            USING NEW.workspace_id, NEW.project_id, actor;
        IF NOT authorised THEN
            RAISE EXCEPTION 'Supply writers must be project members'
                USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION supply_check_writer() FROM PUBLIC;

-- A proposal is a pending row by a project member. It is never effective.
-- The previous version (for revisions) must already be approved, so a
-- revision can never stack on top of a pending proposal.
CREATE OR REPLACE FUNCTION supply_allowance_check_version() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    line_unit text;
    previous record;
    member boolean;
    pending_exists boolean;
BEGIN
    IF NEW.status IS DISTINCT FROM 'pending' OR NEW.approved_by IS NOT NULL
       OR NEW.approved_at IS NOT NULL
       OR NEW.proposed_by IS DISTINCT FROM NEW.actor_id THEN
        RAISE EXCEPTION 'New allowance versions must start pending'
            USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT EXISTS (SELECT 1 FROM %1$I.project_members m
            WHERE m.workspace_id=$1 AND m.project_id=$2 AND m.account_id=$3)
    $query$, TG_TABLE_SCHEMA) INTO member
        USING NEW.workspace_id, NEW.project_id, NEW.proposed_by;
    IF NOT member THEN
        RAISE EXCEPTION 'Allowance proposals require a project member'
            USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT EXISTS (SELECT 1 FROM %1$I.supply_allowance_versions v
            WHERE v.workspace_id=$1 AND v.project_id=$2 AND v.allowance_id=$3
              AND v.status='pending')
    $query$, TG_TABLE_SCHEMA) INTO pending_exists
        USING NEW.workspace_id, NEW.project_id, NEW.allowance_id;
    IF pending_exists THEN
        RAISE EXCEPTION 'Allowance already has a pending proposal'
            USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT unit FROM %1$I.boq_lines
        WHERE workspace_id=$1 AND project_id=$2 AND version=$3 AND work_item_id=$4
    $query$, TG_TABLE_SCHEMA) INTO line_unit
        USING NEW.workspace_id, NEW.project_id, NEW.boq_version, NEW.boq_item_id;
    IF line_unit IS NULL OR line_unit = '' THEN
        RAISE EXCEPTION 'Allowance needs a measured BoQ line' USING ERRCODE = '23514';
    END IF;
    IF line_unit <> NEW.unit THEN
        RAISE EXCEPTION 'Allowance unit does not match the pinned BoQ line'
            USING ERRCODE = '23514';
    END IF;

    IF NEW.version = 1 THEN
        IF NEW.supersedes_version IS NOT NULL OR NEW.reason IS NOT NULL THEN
            RAISE EXCEPTION 'First allowance version has no previous version or reason'
                USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;

    IF NEW.supersedes_version IS DISTINCT FROM NEW.version - 1 OR NEW.reason IS NULL THEN
        RAISE EXCEPTION 'Allowance revisions must supersede the exact previous version with a reason'
            USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT boq_version, boq_item_id, unit, status FROM %1$I.supply_allowance_versions
        WHERE workspace_id=$1 AND project_id=$2 AND allowance_id=$3 AND version=$4
    $query$, TG_TABLE_SCHEMA) INTO previous
        USING NEW.workspace_id, NEW.project_id, NEW.allowance_id, NEW.version - 1;
    IF previous IS NULL THEN
        RAISE EXCEPTION 'Previous allowance version is missing' USING ERRCODE = '23514';
    END IF;
    IF previous.status IS DISTINCT FROM 'approved' THEN
        RAISE EXCEPTION 'Allowance revisions require an approved previous version'
            USING ERRCODE = '23514';
    END IF;
    IF (NEW.boq_version, NEW.boq_item_id, NEW.unit)
       IS DISTINCT FROM (previous.boq_version, previous.boq_item_id, previous.unit) THEN
        RAISE EXCEPTION 'Allowance revision cannot change its BoQ pin or unit'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION supply_allowance_check_version() FROM PUBLIC;

-- The ONLY permitted rewrite of allowance history is pending -> approved:
-- status, approved_by and approved_at change, every proposed field is
-- identical, and the approver is a project manager different from the
-- proposer. Deletes remain refused.
CREATE FUNCTION supply_allowance_approval_check() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    manager boolean;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Allowance history is append-only' USING ERRCODE = '23514';
    END IF;
    IF OLD.status IS DISTINCT FROM 'pending' OR NEW.status IS DISTINCT FROM 'approved'
       OR NEW.approved_by IS NULL OR NEW.approved_at IS NULL
       OR (NEW.workspace_id, NEW.project_id, NEW.allowance_id, NEW.version,
           NEW.supersedes_version, NEW.boq_version, NEW.boq_item_id, NEW.unit,
           NEW.limit_quantity, NEW.reason, NEW.actor_id, NEW.created_at,
           NEW.proposed_by)
          IS DISTINCT FROM
          (OLD.workspace_id, OLD.project_id, OLD.allowance_id, OLD.version,
           OLD.supersedes_version, OLD.boq_version, OLD.boq_item_id, OLD.unit,
           OLD.limit_quantity, OLD.reason, OLD.actor_id, OLD.created_at,
           OLD.proposed_by) THEN
        RAISE EXCEPTION 'Allowance history is append-only' USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT EXISTS (SELECT 1 FROM %1$I.project_members m
            WHERE m.workspace_id=$1 AND m.project_id=$2 AND m.account_id=$3
              AND m.role='manager')
    $query$, TG_TABLE_SCHEMA) INTO manager
        USING NEW.workspace_id, NEW.project_id, NEW.approved_by;
    IF NOT manager THEN
        RAISE EXCEPTION 'Allowance approval requires a project manager'
            USING ERRCODE = '23514';
    END IF;
    IF NEW.approved_by = NEW.proposed_by THEN
        RAISE EXCEPTION 'Allowance proposer cannot approve it' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION supply_allowance_approval_check() FROM PUBLIC;
CREATE TRIGGER supply_allowance_versions_approval_check BEFORE UPDATE OR DELETE
    ON supply_allowance_versions
    FOR EACH ROW EXECUTE FUNCTION supply_allowance_approval_check();

-- OD-6 backstop: the purchase order creator cannot issue it, and the issuer
-- cannot cancel it once issued.
CREATE OR REPLACE FUNCTION purchase_order_check_transition() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    manager boolean;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Purchase orders are append-only documents' USING ERRCODE = '23514';
    END IF;
    IF (NEW.workspace_id, NEW.project_id, NEW.id, NEW.supplier_id, NEW.code, NEW.created_by,
        NEW.created_at)
       IS DISTINCT FROM
       (OLD.workspace_id, OLD.project_id, OLD.id, OLD.supplier_id, OLD.code, OLD.created_by,
        OLD.created_at) THEN
        RAISE EXCEPTION 'Purchase order content is immutable' USING ERRCODE = '23514';
    END IF;
    IF NEW.version IS DISTINCT FROM OLD.version + 1 THEN
        RAISE EXCEPTION 'Purchase order transitions advance exactly one version'
            USING ERRCODE = '23514';
    END IF;

    IF NEW.state = 'issued' AND OLD.state = 'draft' THEN
        IF NEW.issued_by IS NULL OR NEW.issued_at IS NULL
           OR NEW.cancelled_by IS NOT NULL OR NEW.cancelled_at IS NOT NULL
           OR NEW.cancel_reason IS NOT NULL THEN
            RAISE EXCEPTION 'Invalid purchase order issue decision' USING ERRCODE = '23514';
        END IF;
        EXECUTE format($query$
            SELECT EXISTS (SELECT 1 FROM %1$I.project_members m
                WHERE m.workspace_id=$1 AND m.project_id=$2 AND m.account_id=$3
                  AND m.role='manager')
        $query$, TG_TABLE_SCHEMA) INTO manager
            USING NEW.workspace_id, NEW.project_id, NEW.issued_by;
        IF NOT manager THEN
            RAISE EXCEPTION 'Purchase order issuer must be a project manager'
                USING ERRCODE = '23514';
        END IF;
        IF NEW.issued_by = NEW.created_by THEN
            RAISE EXCEPTION 'Purchase order creator cannot issue it' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;

    IF NEW.state = 'cancelled' AND OLD.state IN ('draft', 'issued') THEN
        IF NEW.cancelled_by IS NULL OR NEW.cancelled_at IS NULL
           OR NEW.cancel_reason IS NULL
           OR NEW.issued_by IS DISTINCT FROM OLD.issued_by
           OR NEW.issued_at IS DISTINCT FROM OLD.issued_at THEN
            RAISE EXCEPTION 'Invalid purchase order cancellation' USING ERRCODE = '23514';
        END IF;
        EXECUTE format($query$
            SELECT EXISTS (SELECT 1 FROM %1$I.project_members m
                WHERE m.workspace_id=$1 AND m.project_id=$2 AND m.account_id=$3
                  AND m.role='manager')
        $query$, TG_TABLE_SCHEMA) INTO manager
            USING NEW.workspace_id, NEW.project_id, NEW.cancelled_by;
        IF NOT manager THEN
            RAISE EXCEPTION 'Purchase order canceller must be a project manager'
                USING ERRCODE = '23514';
        END IF;
        IF OLD.issued_by IS NOT NULL AND NEW.cancelled_by = OLD.issued_by THEN
            RAISE EXCEPTION 'Purchase order issuer cannot cancel it' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;

    RAISE EXCEPTION 'Invalid purchase order state transition' USING ERRCODE = '23514';
END;
$$;
REVOKE ALL ON FUNCTION purchase_order_check_transition() FROM PUBLIC;

-- OD-6 backstop: the receiver of goods differs from the purchase order issuer.
CREATE OR REPLACE FUNCTION delivery_receipt_check() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    order_state text;
    issuer uuid;
BEGIN
    EXECUTE format($query$
        SELECT state, issued_by FROM %1$I.purchase_orders
        WHERE workspace_id=$1 AND project_id=$2 AND id=$3
    $query$, TG_TABLE_SCHEMA) INTO order_state, issuer
        USING NEW.workspace_id, NEW.project_id, NEW.purchase_order_id;
    IF order_state IS NULL THEN
        RAISE EXCEPTION 'Receipt purchase order is missing' USING ERRCODE = '23514';
    END IF;
    IF order_state <> 'issued' THEN
        RAISE EXCEPTION 'Receipts are posted only against an issued purchase order'
            USING ERRCODE = '23514';
    END IF;
    IF NEW.created_by = issuer THEN
        RAISE EXCEPTION 'Purchase order issuer cannot receive its goods'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION delivery_receipt_check() FROM PUBLIC;

-- OD-6 backstop: a reversal actor differs from the original movement actor.
CREATE OR REPLACE FUNCTION stock_movement_check() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    line_unit text;
    receipt record;
    original record;
    reversed numeric;
BEGIN
    EXECUTE format($query$
        SELECT unit FROM %1$I.boq_lines
        WHERE workspace_id=$1 AND project_id=$2 AND version=$3 AND work_item_id=$4
    $query$, TG_TABLE_SCHEMA) INTO line_unit
        USING NEW.workspace_id, NEW.project_id, NEW.boq_version, NEW.boq_item_id;
    IF line_unit IS NULL OR line_unit = '' OR line_unit <> NEW.unit THEN
        RAISE EXCEPTION 'Stock movement needs a measured BoQ line in its unit' USING ERRCODE = '23514';
    END IF;

    IF NEW.kind = 'receipt' THEN
        EXECUTE format($query$
            SELECT r.site_id, l.quantity, l.boq_version, l.boq_item_id, l.unit
            FROM %1$I.delivery_receipt_lines l
            JOIN %1$I.delivery_receipts r
              ON (r.workspace_id, r.project_id, r.id)
               = (l.workspace_id, l.project_id, l.receipt_id)
            WHERE l.workspace_id=$1 AND l.project_id=$2 AND l.id=$3
        $query$, TG_TABLE_SCHEMA) INTO receipt
            USING NEW.workspace_id, NEW.project_id, NEW.receipt_line_id;
        IF receipt IS NULL THEN
            RAISE EXCEPTION 'Receipt movement line is missing' USING ERRCODE = '23514';
        END IF;
        IF (NEW.site_id, NEW.quantity, NEW.boq_version, NEW.boq_item_id, NEW.unit)
           IS DISTINCT FROM (receipt.site_id, receipt.quantity, receipt.boq_version,
                             receipt.boq_item_id, receipt.unit) THEN
            RAISE EXCEPTION 'Receipt movement does not match its receipt line'
                USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;

    IF NEW.kind = 'reversal' THEN
        EXECUTE format($query$
            SELECT id, kind, direction, quantity, site_id, boq_version, boq_item_id, unit, actor_id
            FROM %1$I.stock_movements
            WHERE workspace_id=$1 AND project_id=$2 AND id=$3
        $query$, TG_TABLE_SCHEMA) INTO original
            USING NEW.workspace_id, NEW.project_id, NEW.reverses_movement_id;
        IF original IS NULL THEN
            RAISE EXCEPTION 'Reversed movement is missing' USING ERRCODE = '23514';
        END IF;
        IF NEW.actor_id = original.actor_id THEN
            RAISE EXCEPTION 'Original actor cannot reverse its movement' USING ERRCODE = '23514';
        END IF;
        IF original.kind = 'reversal' THEN
            RAISE EXCEPTION 'A reversal cannot itself be reversed' USING ERRCODE = '23514';
        END IF;
        IF NEW.direction <> -original.direction THEN
            RAISE EXCEPTION 'A reversal must move the opposite direction'
                USING ERRCODE = '23514';
        END IF;
        IF (NEW.site_id, NEW.boq_version, NEW.boq_item_id, NEW.unit)
           IS DISTINCT FROM (original.site_id, original.boq_version,
                             original.boq_item_id, original.unit) THEN
            RAISE EXCEPTION 'A reversal must stay on the original site, BoQ line and unit'
                USING ERRCODE = '23514';
        END IF;
        EXECUTE format($query$
            SELECT COALESCE(sum(quantity), 0) FROM %1$I.stock_movements
            WHERE workspace_id=$1 AND project_id=$2 AND reverses_movement_id=$3
        $query$, TG_TABLE_SCHEMA) INTO reversed
            USING NEW.workspace_id, NEW.project_id, NEW.reverses_movement_id;
        IF NEW.quantity + reversed > original.quantity THEN
            RAISE EXCEPTION 'Reversal exceeds the still-unreversed quantity'
                USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;

    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION stock_movement_check() FROM PUBLIC;
