-- Rows 13-14: material allowances and purchase orders.
-- An allowance pins one work item/BoQ line and its published unit; the explicit
-- limit is expressed in that unit with no conversion. Every revision appends an
-- immutable version with a reason, so the previous limit stays readable. The
-- over-limit flag is computed from released installed quantities (migration
-- 011) when the allowance is read; it is never clamped or stored.
-- A purchase order names a project supplier, pins BoQ lines and carries ordered
-- quantity plus an integer VND unit price. Lines start with zero received
-- quantity; the delivery receipts arrive in slice S4-003, so outstanding
-- delivery (ordered - received) is already exposed and reconciles later.

CREATE TABLE supply_allowances (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL,
    created_by uuid NOT NULL REFERENCES accounts,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects
);

CREATE TABLE supply_allowance_versions (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    allowance_id uuid NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    supersedes_version integer,
    boq_version integer NOT NULL CHECK (boq_version > 0),
    boq_item_id uuid NOT NULL,
    unit text NOT NULL CHECK (unit IN ('m', 'm2', 'm3', 'kg', 't', 'cai', 'bo', 'cong', 'ls')),
    limit_quantity numeric NOT NULL CHECK (limit_quantity >= 0 AND limit_quantity <= 999999999.999
                                             AND scale(limit_quantity) <= 3),
    reason text CHECK (reason IS NULL OR char_length(reason) BETWEEN 1 AND 1000),
    actor_id uuid NOT NULL REFERENCES accounts,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, allowance_id, version),
    FOREIGN KEY (workspace_id, project_id, allowance_id)
        REFERENCES supply_allowances (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, boq_version, boq_item_id)
        REFERENCES boq_lines (workspace_id, project_id, version, work_item_id),
    CHECK ((version = 1 AND supersedes_version IS NULL AND reason IS NULL)
           OR (version > 1 AND supersedes_version = version - 1 AND reason IS NOT NULL))
);
-- One allowance identity per pinned BoQ line; revisions append to that identity.
CREATE UNIQUE INDEX supply_allowance_versions_one
    ON supply_allowance_versions (workspace_id, project_id, boq_version, boq_item_id)
    WHERE version = 1;
CREATE INDEX supply_allowance_versions_boq
    ON supply_allowance_versions (workspace_id, project_id, boq_version, boq_item_id);

CREATE TABLE purchase_orders (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL,
    supplier_id uuid NOT NULL,
    code text COLLATE "C" NOT NULL CHECK (code ~ '^[A-Z0-9][A-Z0-9._/-]{0,31}$'),
    state text NOT NULL CHECK (state IN ('draft', 'issued', 'cancelled')),
    version integer NOT NULL CHECK (version > 0),
    created_by uuid NOT NULL REFERENCES accounts,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    issued_by uuid REFERENCES accounts,
    issued_at timestamptz,
    cancelled_by uuid REFERENCES accounts,
    cancelled_at timestamptz,
    cancel_reason text CHECK (cancel_reason IS NULL OR char_length(cancel_reason) BETWEEN 1 AND 1000),
    PRIMARY KEY (workspace_id, project_id, id),
    UNIQUE (workspace_id, project_id, code),
    FOREIGN KEY (workspace_id, project_id, supplier_id)
        REFERENCES project_counterparties (workspace_id, project_id, id),
    CHECK ((state = 'draft' AND issued_by IS NULL AND issued_at IS NULL
            AND cancelled_by IS NULL AND cancelled_at IS NULL AND cancel_reason IS NULL)
           OR (state = 'issued' AND issued_by IS NOT NULL AND issued_at IS NOT NULL
               AND cancelled_by IS NULL AND cancelled_at IS NULL AND cancel_reason IS NULL)
           OR (state = 'cancelled' AND ((issued_by IS NULL) = (issued_at IS NULL))
               AND cancelled_by IS NOT NULL AND cancelled_at IS NOT NULL
               AND cancel_reason IS NOT NULL))
);
CREATE INDEX purchase_orders_supplier
    ON purchase_orders (workspace_id, project_id, supplier_id, id);

CREATE TABLE purchase_order_lines (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    order_id uuid NOT NULL,
    id uuid NOT NULL,
    position integer NOT NULL CHECK (position > 0),
    boq_version integer NOT NULL CHECK (boq_version > 0),
    boq_item_id uuid NOT NULL,
    unit text NOT NULL CHECK (unit IN ('m', 'm2', 'm3', 'kg', 't', 'cai', 'bo', 'cong', 'ls')),
    ordered_quantity numeric NOT NULL CHECK (ordered_quantity > 0 AND ordered_quantity <= 999999999.999
                                              AND scale(ordered_quantity) <= 3),
    unit_price_vnd numeric NOT NULL CHECK (unit_price_vnd >= 0 AND unit_price_vnd <= 999999999999999
                                           AND scale(unit_price_vnd) = 0),
    amount_vnd numeric GENERATED ALWAYS AS (round(ordered_quantity * unit_price_vnd)) STORED,
    -- Zero until slice S4-003 records deliveries; outstanding is derived, not stored.
    received_quantity numeric NOT NULL DEFAULT 0
        CHECK (received_quantity >= 0 AND received_quantity <= ordered_quantity
               AND scale(received_quantity) <= 3),
    created_by uuid NOT NULL REFERENCES accounts,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, order_id, id),
    UNIQUE (workspace_id, project_id, order_id, position),
    FOREIGN KEY (workspace_id, project_id, order_id)
        REFERENCES purchase_orders (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, boq_version, boq_item_id)
        REFERENCES boq_lines (workspace_id, project_id, version, work_item_id)
);
CREATE INDEX purchase_order_lines_boq
    ON purchase_order_lines (workspace_id, project_id, boq_version, boq_item_id);

CREATE TABLE supply_commands (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    actor_id uuid NOT NULL REFERENCES accounts,
    command_key uuid NOT NULL,
    action text NOT NULL CHECK (action IN
        ('allowance', 'revise_allowance', 'purchase_order', 'issue', 'cancel')),
    fingerprint bytea NOT NULL CHECK (octet_length(fingerprint) = 32),
    result jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, actor_id, command_key),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects
);

-- Every write is made by a project manager; this trigger keeps a direct write
-- from bypassing the application rule on a table that has an actor column.
CREATE FUNCTION supply_check_writer() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    actor uuid;
    manager boolean;
BEGIN
    IF TG_TABLE_NAME = 'supply_commands' THEN
        actor := NEW.actor_id;
    ELSIF TG_TABLE_NAME = 'supply_allowance_versions' THEN
        actor := NEW.actor_id;
    ELSE
        actor := NEW.created_by;
    END IF;
    EXECUTE format($query$
        SELECT EXISTS (SELECT 1 FROM %1$I.project_members m
            WHERE m.workspace_id=$1 AND m.project_id=$2 AND m.account_id=$3
              AND m.role='manager')
    $query$, TG_TABLE_SCHEMA) INTO manager
        USING NEW.workspace_id, NEW.project_id, actor;
    IF NOT manager THEN
        RAISE EXCEPTION 'Supply writers must be project managers'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION supply_check_writer() FROM PUBLIC;

CREATE TRIGGER supply_allowances_writer BEFORE INSERT ON supply_allowances
    FOR EACH ROW EXECUTE FUNCTION supply_check_writer();
CREATE TRIGGER supply_allowance_versions_writer BEFORE INSERT ON supply_allowance_versions
    FOR EACH ROW EXECUTE FUNCTION supply_check_writer();
CREATE TRIGGER purchase_orders_writer BEFORE INSERT ON purchase_orders
    FOR EACH ROW EXECUTE FUNCTION supply_check_writer();
CREATE TRIGGER purchase_order_lines_writer BEFORE INSERT ON purchase_order_lines
    FOR EACH ROW EXECUTE FUNCTION supply_check_writer();
CREATE TRIGGER supply_commands_writer BEFORE INSERT ON supply_commands
    FOR EACH ROW EXECUTE FUNCTION supply_check_writer();

-- Version one starts an allowance; every later version supersedes exactly the
-- previous version with a reason and must keep the exact BoQ pin and unit.
CREATE FUNCTION supply_allowance_check_version() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    line_unit text;
    previous record;
BEGIN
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
        SELECT boq_version, boq_item_id, unit FROM %1$I.supply_allowance_versions
        WHERE workspace_id=$1 AND project_id=$2 AND allowance_id=$3 AND version=$4
    $query$, TG_TABLE_SCHEMA) INTO previous
        USING NEW.workspace_id, NEW.project_id, NEW.allowance_id, NEW.version - 1;
    IF previous IS NULL THEN
        RAISE EXCEPTION 'Previous allowance version is missing' USING ERRCODE = '23514';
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

CREATE TRIGGER supply_allowance_versions_check BEFORE INSERT ON supply_allowance_versions
    FOR EACH ROW EXECUTE FUNCTION supply_allowance_check_version();

-- A purchase order is issued only to a supplier counterparty; the draft, issued
-- and cancelled states are the only states, and content other than the review
-- decision is immutable.
CREATE FUNCTION purchase_order_check_supplier() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    supplier_role text;
BEGIN
    EXECUTE format($query$
        SELECT role FROM %1$I.project_counterparties
        WHERE workspace_id=$1 AND project_id=$2 AND id=$3
    $query$, TG_TABLE_SCHEMA) INTO supplier_role
        USING NEW.workspace_id, NEW.project_id, NEW.supplier_id;
    IF supplier_role IS NULL THEN
        RAISE EXCEPTION 'Purchase order supplier is missing' USING ERRCODE = '23514';
    END IF;
    IF supplier_role <> 'supplier' THEN
        RAISE EXCEPTION 'Purchase order requires a supplier counterparty' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION purchase_order_check_supplier() FROM PUBLIC;

CREATE TRIGGER purchase_orders_check_supplier BEFORE INSERT ON purchase_orders
    FOR EACH ROW EXECUTE FUNCTION purchase_order_check_supplier();

CREATE FUNCTION purchase_order_check_transition() RETURNS trigger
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
        RETURN NEW;
    END IF;

    RAISE EXCEPTION 'Invalid purchase order state transition' USING ERRCODE = '23514';
END;
$$;
REVOKE ALL ON FUNCTION purchase_order_check_transition() FROM PUBLIC;

CREATE TRIGGER purchase_orders_check_transition BEFORE UPDATE OR DELETE ON purchase_orders
    FOR EACH ROW EXECUTE FUNCTION purchase_order_check_transition();

CREATE FUNCTION purchase_order_line_check() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    line_unit text;
BEGIN
    EXECUTE format($query$
        SELECT unit FROM %1$I.boq_lines
        WHERE workspace_id=$1 AND project_id=$2 AND version=$3 AND work_item_id=$4
    $query$, TG_TABLE_SCHEMA) INTO line_unit
        USING NEW.workspace_id, NEW.project_id, NEW.boq_version, NEW.boq_item_id;
    IF line_unit IS NULL OR line_unit = '' THEN
        RAISE EXCEPTION 'Purchase order line needs a measured BoQ line' USING ERRCODE = '23514';
    END IF;
    IF line_unit <> NEW.unit THEN
        RAISE EXCEPTION 'Purchase order line unit does not match the pinned BoQ line'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION purchase_order_line_check() FROM PUBLIC;

CREATE TRIGGER purchase_order_lines_check BEFORE INSERT ON purchase_order_lines
    FOR EACH ROW EXECUTE FUNCTION purchase_order_line_check();

-- Slice S4-003 records deliveries by raising received_quantity; the ordered
-- content and the BoQ pin stay immutable, received never decreases or exceeds
-- the ordered quantity, and lines are never deleted.
CREATE FUNCTION purchase_order_line_protect() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Purchase order lines are append-only' USING ERRCODE = '23514';
    END IF;
    IF (NEW.workspace_id, NEW.project_id, NEW.order_id, NEW.id, NEW.position,
        NEW.boq_version, NEW.boq_item_id, NEW.unit, NEW.ordered_quantity,
        NEW.unit_price_vnd, NEW.created_by, NEW.created_at)
       IS DISTINCT FROM
       (OLD.workspace_id, OLD.project_id, OLD.order_id, OLD.id, OLD.position,
        OLD.boq_version, OLD.boq_item_id, OLD.unit, OLD.ordered_quantity,
        OLD.unit_price_vnd, OLD.created_by, OLD.created_at) THEN
        RAISE EXCEPTION 'Purchase order line content is immutable' USING ERRCODE = '23514';
    END IF;
    IF NEW.received_quantity IS DISTINCT FROM OLD.received_quantity
       AND (NEW.received_quantity < OLD.received_quantity
            OR NEW.received_quantity > NEW.ordered_quantity) THEN
        RAISE EXCEPTION 'Received quantity cannot decrease or exceed the ordered quantity'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION purchase_order_line_protect() FROM PUBLIC;

CREATE TRIGGER purchase_order_lines_protect BEFORE UPDATE OR DELETE ON purchase_order_lines
    FOR EACH ROW EXECUTE FUNCTION purchase_order_line_protect();

CREATE FUNCTION supply_prevent_rewrite() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    RAISE EXCEPTION 'Supply history is append-only' USING ERRCODE = '23514';
END;
$$;
REVOKE ALL ON FUNCTION supply_prevent_rewrite() FROM PUBLIC;

CREATE TRIGGER supply_allowances_immutable BEFORE UPDATE OR DELETE ON supply_allowances
    FOR EACH ROW EXECUTE FUNCTION supply_prevent_rewrite();
CREATE TRIGGER supply_allowance_versions_immutable BEFORE UPDATE OR DELETE ON supply_allowance_versions
    FOR EACH ROW EXECUTE FUNCTION supply_prevent_rewrite();
CREATE TRIGGER supply_commands_immutable BEFORE UPDATE OR DELETE ON supply_commands
    FOR EACH ROW EXECUTE FUNCTION supply_prevent_rewrite();
