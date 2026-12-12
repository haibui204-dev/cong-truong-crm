-- Row 21: payables (obligation recognition), verified payment evidence and
-- exact allocation, plus authorized adjustments.
--
-- Recognition is a distinct append-only step: an approved claim revision
-- creates exactly one payable whose amount equals that approved revision. Claim
-- approval alone is not an obligation and 017 stays untouched. Verified payment
-- evidence is recorded as unallocated integer VND and moving evidence never
-- changes a payable balance by itself; only explicit allocations consume it.
-- Allocations are append-only rows bonded to one evidence record and one
-- payable of the same counterparty, never exceeding either side. A payable's
-- exact remaining balance is amount_vnd + adjustments - allocations, always
-- integer VND. Corrections are authorized adjustments with a reason, never
-- rewritten rows: every table here is immutable after insert.

CREATE TABLE payables (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL,
    claim_id uuid NOT NULL,
    claim_revision integer NOT NULL CHECK (claim_revision > 0),
    party_type text NOT NULL CHECK (party_type IN ('owner', 'subcontract')),
    party_id uuid NOT NULL,
    amount_vnd bigint NOT NULL CHECK (amount_vnd BETWEEN 1 AND 999999999999),
    recognized_by uuid NOT NULL REFERENCES accounts,
    recognized_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, id),
    -- One obligation per claim: recognition is idempotent by claim identity.
    UNIQUE (workspace_id, project_id, claim_id),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects,
    FOREIGN KEY (workspace_id, project_id, claim_id)
        REFERENCES payment_claims (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, claim_id, claim_revision)
        REFERENCES claim_revisions (workspace_id, project_id, claim_id, revision),
    FOREIGN KEY (workspace_id, project_id, party_id)
        REFERENCES project_counterparties (workspace_id, project_id, id)
);

CREATE TABLE payment_evidence (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL,
    counterparty_id uuid NOT NULL,
    amount_vnd bigint NOT NULL CHECK (amount_vnd BETWEEN 1 AND 999999999999),
    paid_on date NOT NULL,
    reference text NOT NULL CHECK (char_length(reference) BETWEEN 1 AND 200
                                   AND reference !~ '^[[:space:]]*$'),
    note text CHECK (note IS NULL OR char_length(note) BETWEEN 1 AND 1000),
    verified_by uuid NOT NULL REFERENCES accounts,
    verified_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, id),
    -- A verifiable reference can only back one evidence record per counterparty.
    UNIQUE (workspace_id, project_id, counterparty_id, reference),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects,
    FOREIGN KEY (workspace_id, project_id, counterparty_id)
        REFERENCES project_counterparties (workspace_id, project_id, id)
);
CREATE INDEX payment_evidence_counterparty
    ON payment_evidence (workspace_id, project_id, counterparty_id);

CREATE TABLE payable_allocations (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL,
    evidence_id uuid NOT NULL,
    payable_id uuid NOT NULL,
    amount_vnd bigint NOT NULL CHECK (amount_vnd BETWEEN 1 AND 999999999999),
    actor_id uuid NOT NULL REFERENCES accounts,
    allocated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, id),
    -- The same evidence row can never fund the same payable twice.
    UNIQUE (workspace_id, project_id, evidence_id, payable_id),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects,
    FOREIGN KEY (workspace_id, project_id, evidence_id)
        REFERENCES payment_evidence (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, payable_id)
        REFERENCES payables (workspace_id, project_id, id)
);
CREATE INDEX payable_allocations_payable
    ON payable_allocations (workspace_id, project_id, payable_id);
CREATE INDEX payable_allocations_evidence
    ON payable_allocations (workspace_id, project_id, evidence_id);

CREATE TABLE payable_adjustments (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL,
    payable_id uuid NOT NULL,
    delta_vnd bigint NOT NULL CHECK (delta_vnd BETWEEN -999999999999 AND 999999999999
                                      AND delta_vnd <> 0),
    reason text NOT NULL CHECK (char_length(reason) BETWEEN 1 AND 1000),
    actor_id uuid NOT NULL REFERENCES accounts,
    adjusted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects,
    FOREIGN KEY (workspace_id, project_id, payable_id)
        REFERENCES payables (workspace_id, project_id, id)
);
CREATE INDEX payable_adjustments_payable
    ON payable_adjustments (workspace_id, project_id, payable_id);

-- New commands share the existing idempotency receipt ledger.
ALTER TABLE commercial_commands DROP CONSTRAINT commercial_commands_action_check;
ALTER TABLE commercial_commands ADD CONSTRAINT commercial_commands_action_check
    CHECK (action IN ('create', 'submit', 'return', 'amend', 'approve', 'advance',
                      'settlement', 'recognize', 'evidence', 'allocate', 'adjust'));

-- Append-only history: a payable, evidence, allocation or adjustment can never
-- be rewritten or deleted; corrections are further authorized rows.
CREATE TRIGGER payables_immutable BEFORE UPDATE OR DELETE ON payables
    FOR EACH ROW EXECUTE FUNCTION commercial_prevent_rewrite();
CREATE TRIGGER payment_evidence_immutable BEFORE UPDATE OR DELETE ON payment_evidence
    FOR EACH ROW EXECUTE FUNCTION commercial_prevent_rewrite();
CREATE TRIGGER payable_allocations_immutable BEFORE UPDATE OR DELETE ON payable_allocations
    FOR EACH ROW EXECUTE FUNCTION commercial_prevent_rewrite();
CREATE TRIGGER payable_adjustments_immutable BEFORE UPDATE OR DELETE ON payable_adjustments
    FOR EACH ROW EXECUTE FUNCTION commercial_prevent_rewrite();

-- Recognition is only possible from the claim's latest revision, that revision
-- must carry an approved decision snapshot, and the obligation must equal it.
-- A project manager records recognition.
CREATE FUNCTION payable_recognition_check() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    revision_amount bigint;
    latest_revision integer;
    claim_party_type text;
    claim_party_id uuid;
    decision text;
    manager boolean;
BEGIN
    EXECUTE format($query$
        SELECT r.amount_vnd::bigint, c.party_type, c.party_id,
               (SELECT max(x.revision) FROM %1$I.claim_revisions x
                WHERE x.workspace_id = r.workspace_id AND x.project_id = r.project_id
                  AND x.claim_id = r.claim_id) AS latest
        FROM %1$I.claim_revisions r
        JOIN %1$I.payment_claims c
          ON (c.workspace_id, c.project_id, c.id) = (r.workspace_id, r.project_id, r.claim_id)
        WHERE r.workspace_id = $1 AND r.project_id = $2 AND r.claim_id = $3
          AND r.revision = $4
    $query$, TG_TABLE_SCHEMA)
        INTO revision_amount, claim_party_type, claim_party_id, latest_revision
        USING NEW.workspace_id, NEW.project_id, NEW.claim_id, NEW.claim_revision;
    IF revision_amount IS NULL OR latest_revision IS DISTINCT FROM NEW.claim_revision THEN
        RAISE EXCEPTION 'Payables recognize only the claim''s latest revision'
            USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT d.action FROM %1$I.claim_decisions d
        WHERE d.workspace_id = $1 AND d.project_id = $2 AND d.claim_id = $3
          AND d.revision = $4
        ORDER BY d.seq DESC LIMIT 1
    $query$, TG_TABLE_SCHEMA) INTO decision
        USING NEW.workspace_id, NEW.project_id, NEW.claim_id, NEW.claim_revision;
    IF decision IS DISTINCT FROM 'approve' THEN
        RAISE EXCEPTION 'Only an approved claim revision can be recognized'
            USING ERRCODE = '23514';
    END IF;
    IF NEW.amount_vnd <> revision_amount THEN
        RAISE EXCEPTION 'Payable amount must equal the approved claim amount'
            USING ERRCODE = '23514';
    END IF;
    IF (NEW.party_type, NEW.party_id)
       IS DISTINCT FROM (claim_party_type, claim_party_id) THEN
        RAISE EXCEPTION 'Payable party must match the claim party' USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT EXISTS (SELECT 1 FROM %1$I.project_members m
            WHERE m.workspace_id = $1 AND m.project_id = $2
              AND m.account_id = $3 AND m.role = 'manager')
    $query$, TG_TABLE_SCHEMA) INTO manager
        USING NEW.workspace_id, NEW.project_id, NEW.recognized_by;
    IF NOT manager THEN
        RAISE EXCEPTION 'Payable recognition requires a project manager'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION payable_recognition_check() FROM PUBLIC;
CREATE TRIGGER payables_recognition_check BEFORE INSERT ON payables
    FOR EACH ROW EXECUTE FUNCTION payable_recognition_check();

-- An allocation consumes one evidence record against one payable of the same
-- counterparty and may never exceed either the evidence value or the payable's
-- adjusted balance. This is the last-line backstop for direct SQL writes; the
-- service serializes on the evidence/payable rows.
CREATE FUNCTION payable_allocation_check() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    evidence_party uuid;
    evidence_amount bigint;
    evidence_used bigint;
    payable_party uuid;
    payable_amount bigint;
    payable_used bigint;
    adjustment_total bigint;
BEGIN
    EXECUTE format($query$
        SELECT counterparty_id, amount_vnd::bigint FROM %1$I.payment_evidence
        WHERE workspace_id = $1 AND project_id = $2 AND id = $3
    $query$, TG_TABLE_SCHEMA) INTO evidence_party, evidence_amount
        USING NEW.workspace_id, NEW.project_id, NEW.evidence_id;
    EXECUTE format($query$
        SELECT party_id, amount_vnd::bigint FROM %1$I.payables
        WHERE workspace_id = $1 AND project_id = $2 AND id = $3
    $query$, TG_TABLE_SCHEMA) INTO payable_party, payable_amount
        USING NEW.workspace_id, NEW.project_id, NEW.payable_id;
    IF evidence_party IS NULL OR payable_party IS NULL THEN
        RAISE EXCEPTION 'Allocation source is missing' USING ERRCODE = '23514';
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
CREATE TRIGGER payable_allocations_check BEFORE INSERT ON payable_allocations
    FOR EACH ROW EXECUTE FUNCTION payable_allocation_check();

-- Corrections after payment are authorized adjustments with a reason; they may
-- never take the payable balance below the value already allocated.
CREATE FUNCTION payable_adjustment_check() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    manager boolean;
    payable_amount bigint;
    adjustment_total bigint;
    allocated bigint;
BEGIN
    EXECUTE format($query$
        SELECT amount_vnd::bigint FROM %1$I.payables
        WHERE workspace_id = $1 AND project_id = $2 AND id = $3
    $query$, TG_TABLE_SCHEMA) INTO payable_amount
        USING NEW.workspace_id, NEW.project_id, NEW.payable_id;
    IF payable_amount IS NULL THEN
        RAISE EXCEPTION 'Payable adjustment target is missing' USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT EXISTS (SELECT 1 FROM %1$I.project_members m
            WHERE m.workspace_id = $1 AND m.project_id = $2
              AND m.account_id = $3 AND m.role = 'manager')
    $query$, TG_TABLE_SCHEMA) INTO manager
        USING NEW.workspace_id, NEW.project_id, NEW.actor_id;
    IF NOT manager THEN
        RAISE EXCEPTION 'Payable adjustments require a project manager'
            USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT COALESCE(sum(delta_vnd), 0)::bigint FROM %1$I.payable_adjustments
        WHERE workspace_id = $1 AND project_id = $2 AND payable_id = $3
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
REVOKE ALL ON FUNCTION payable_adjustment_check() FROM PUBLIC;
CREATE TRIGGER payable_adjustments_check BEFORE INSERT ON payable_adjustments
    FOR EACH ROW EXECUTE FUNCTION payable_adjustment_check();
