-- Rows 22-23: project budget (with approved revision history) and the
-- cash-flow read model.
--
-- A budget line is one immutable identity per BoQ work item; the work item id
-- is the immutable UoM-bearing identity from migration 008, and the pin to one
-- published BoQ version records the context the budget was approved against.
-- Every amount is an approved version row: version 1 is the original approval,
-- a replacement appends version N+1 with a mandatory reason and its own
-- approver/time, and no version is ever rewritten. Money is integer VND.
--
-- Cash flow (row 23) deliberately adds no ledger: expected amounts derive from
-- approved claim revisions and issued purchase orders, recorded amounts from
-- verified advances (receipts) and payment evidence (disbursements). Every
-- figure is grouped by counterparty id and a business date, never by name or
-- UoM, so the same rows always reproduce the same totals.

CREATE TABLE budget_lines (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL,
    work_item_id uuid NOT NULL,
    -- Published BoQ version whose line first defined this work item budget.
    boq_version integer NOT NULL CHECK (boq_version > 0),
    created_by uuid NOT NULL REFERENCES accounts,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, id),
    -- One budget identity per work item; amounts live in its versions.
    UNIQUE (workspace_id, project_id, work_item_id),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects,
    FOREIGN KEY (workspace_id, project_id, work_item_id)
        REFERENCES boq_work_items (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, boq_version, work_item_id)
        REFERENCES boq_lines (workspace_id, project_id, version, work_item_id)
);

CREATE TABLE budget_line_versions (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    budget_line_id uuid NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    supersedes_version integer,
    amount_vnd bigint NOT NULL CHECK (amount_vnd BETWEEN 0 AND 999999999999),
    reason text CHECK (reason IS NULL OR char_length(reason) BETWEEN 1 AND 1000),
    approved_by uuid NOT NULL REFERENCES accounts,
    approved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, budget_line_id, version),
    FOREIGN KEY (workspace_id, project_id, budget_line_id)
        REFERENCES budget_lines (workspace_id, project_id, id),
    -- Revisions append: version 1 has no predecessor, every later version names
    -- exactly its immediate predecessor and carries a reason.
    CHECK ((version = 1 AND supersedes_version IS NULL AND reason IS NULL)
           OR (version > 1 AND supersedes_version = version - 1 AND reason IS NOT NULL))
);
CREATE INDEX budget_line_versions_line
    ON budget_line_versions (workspace_id, project_id, budget_line_id);
CREATE INDEX budget_line_versions_boq
    ON budget_line_versions (workspace_id, project_id, budget_line_id, version DESC);

-- Budget commands share the existing idempotency receipt ledger.
ALTER TABLE commercial_commands DROP CONSTRAINT commercial_commands_action_check;
ALTER TABLE commercial_commands ADD CONSTRAINT commercial_commands_action_check
    CHECK (action IN ('create', 'submit', 'return', 'amend', 'approve', 'advance',
                      'settlement', 'recognize', 'evidence', 'allocate', 'adjust',
                      'budget', 'revise_budget'));

-- Append-only history: a budget identity and every approved amount are created
-- once; replacements append a version and never touch earlier ones.
CREATE TRIGGER budget_lines_immutable BEFORE UPDATE OR DELETE ON budget_lines
    FOR EACH ROW EXECUTE FUNCTION commercial_prevent_rewrite();
CREATE TRIGGER budget_line_versions_immutable BEFORE UPDATE OR DELETE ON budget_line_versions
    FOR EACH ROW EXECUTE FUNCTION commercial_prevent_rewrite();

-- A budget amount is only approved by a project manager, version 1 is only
-- inserted into an empty identity, and a revision must directly follow the
-- current head. This is the direct-SQL backstop; the service serializes on the
-- budget line before inserting.
CREATE FUNCTION budget_version_check() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    manager boolean;
    head integer;
    versions integer;
BEGIN
    EXECUTE format($query$
        SELECT EXISTS (SELECT 1 FROM %1$I.project_members m
            WHERE m.workspace_id = $1 AND m.project_id = $2
              AND m.account_id = $3 AND m.role = 'manager')
    $query$, TG_TABLE_SCHEMA) INTO manager
        USING NEW.workspace_id, NEW.project_id, NEW.approved_by;
    IF NOT manager THEN
        RAISE EXCEPTION 'Budget approval requires a project manager'
            USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT count(*)::integer, COALESCE(max(version), 0)
        FROM %1$I.budget_line_versions
        WHERE workspace_id = $1 AND project_id = $2 AND budget_line_id = $3
    $query$, TG_TABLE_SCHEMA) INTO versions, head
        USING NEW.workspace_id, NEW.project_id, NEW.budget_line_id;
    IF NEW.version = 1 THEN
        IF versions <> 0 THEN
            RAISE EXCEPTION 'First budget version requires an empty budget line'
                USING ERRCODE = '23514';
        END IF;
    ELSE
        IF versions = 0 OR NEW.supersedes_version IS DISTINCT FROM head
           OR NEW.version <> head + 1 THEN
            RAISE EXCEPTION 'Budget revision must follow the current head'
                USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION budget_version_check() FROM PUBLIC;
CREATE TRIGGER budget_line_versions_check BEFORE INSERT ON budget_line_versions
    FOR EACH ROW EXECUTE FUNCTION budget_version_check();

-- Read-model support: date-bounded cash-flow scans stay index-backed.
CREATE INDEX payment_evidence_paid_on
    ON payment_evidence (workspace_id, project_id, paid_on);
CREATE INDEX advances_received_on
    ON advances (workspace_id, project_id, received_on);
CREATE INDEX purchase_orders_issued_at
    ON purchase_orders (workspace_id, project_id, issued_at)
    WHERE state = 'issued';
CREATE INDEX claim_decisions_decided_at
    ON claim_decisions (workspace_id, project_id, decided_at);
