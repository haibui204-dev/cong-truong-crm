-- Rows 15-16: deliveries, receipts and site stock.
-- A delivery receipt is posted against an issued purchase order; each receipt
-- line pins an exact order line, raises that line's received quantity (so
-- outstanding = ordered - received is derived and the existing check keeps it
-- non-negative), and appends one positive stock movement at the receiving site.
-- The stock ledger is append-only: receipt, issue and transfer rows carry a
-- signed direction, transfers are a linked pair of legs, and a reversal is an
-- explicit opposite movement that references the original row (partial reversal
-- keeps the reference; nothing is netted silently).
-- stock_balances is derived state maintained by trigger per site/work item/BoQ
-- line: closing_quantity = opening_quantity + movement_quantity and
-- movement_quantity always equals the ledger sum, so opening + movements =
-- closing holds by construction and can be re-derived at any time.

CREATE TABLE stock_sites (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL,
    code text COLLATE "C" NOT NULL CHECK (code ~ '^[A-Z0-9][A-Z0-9._/-]{0,31}$'),
    name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 150),
    created_by uuid NOT NULL REFERENCES accounts,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, id),
    UNIQUE (workspace_id, project_id, code),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects
);

CREATE TABLE delivery_receipts (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL,
    purchase_order_id uuid NOT NULL,
    site_id uuid NOT NULL,
    code text COLLATE "C" NOT NULL CHECK (code ~ '^[A-Z0-9][A-Z0-9._/-]{0,31}$'),
    received_on date NOT NULL,
    created_by uuid NOT NULL REFERENCES accounts,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, id),
    UNIQUE (workspace_id, project_id, code),
    FOREIGN KEY (workspace_id, project_id, purchase_order_id)
        REFERENCES purchase_orders (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, site_id)
        REFERENCES stock_sites (workspace_id, project_id, id)
);
CREATE INDEX delivery_receipts_order
    ON delivery_receipts (workspace_id, project_id, purchase_order_id, id);

CREATE TABLE delivery_receipt_lines (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    receipt_id uuid NOT NULL,
    id uuid NOT NULL,
    position integer NOT NULL CHECK (position > 0),
    order_id uuid NOT NULL,
    order_line_id uuid NOT NULL,
    boq_version integer NOT NULL CHECK (boq_version > 0),
    boq_item_id uuid NOT NULL,
    unit text NOT NULL CHECK (unit IN ('m', 'm2', 'm3', 'kg', 't', 'cai', 'bo', 'cong', 'ls')),
    quantity numeric NOT NULL CHECK (quantity > 0 AND quantity <= 999999999.999
                                    AND scale(quantity) <= 3),
    created_by uuid NOT NULL REFERENCES accounts,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, receipt_id, id),
    -- Stable identity for the stock movement that posts this receipt line.
    UNIQUE (workspace_id, project_id, id),
    UNIQUE (workspace_id, project_id, receipt_id, position),
    UNIQUE (workspace_id, project_id, receipt_id, order_line_id),
    FOREIGN KEY (workspace_id, project_id, receipt_id)
        REFERENCES delivery_receipts (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, order_id, order_line_id)
        REFERENCES purchase_order_lines (workspace_id, project_id, order_id, id),
    FOREIGN KEY (workspace_id, project_id, boq_version, boq_item_id)
        REFERENCES boq_lines (workspace_id, project_id, version, work_item_id)
);

CREATE TABLE stock_movements (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL,
    kind text NOT NULL CHECK (kind IN ('receipt', 'issue', 'transfer', 'reversal')),
    direction smallint NOT NULL CHECK (direction IN (-1, 1)),
    quantity numeric NOT NULL CHECK (quantity > 0 AND quantity <= 999999999.999
                                     AND scale(quantity) <= 3),
    site_id uuid NOT NULL,
    boq_version integer NOT NULL CHECK (boq_version > 0),
    boq_item_id uuid NOT NULL,
    unit text NOT NULL CHECK (unit IN ('m', 'm2', 'm3', 'kg', 't', 'cai', 'bo', 'cong', 'ls')),
    receipt_line_id uuid,
    transfer_id uuid,
    reverses_movement_id uuid,
    reason text CHECK (reason IS NULL OR char_length(reason) BETWEEN 1 AND 1000),
    occurred_on date NOT NULL,
    actor_id uuid NOT NULL REFERENCES accounts,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, site_id)
        REFERENCES stock_sites (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, boq_version, boq_item_id)
        REFERENCES boq_lines (workspace_id, project_id, version, work_item_id),
    FOREIGN KEY (workspace_id, project_id, receipt_line_id)
        REFERENCES delivery_receipt_lines (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, reverses_movement_id)
        REFERENCES stock_movements (workspace_id, project_id, id),
    -- A receipt line is posted to stock exactly once, and every kind keeps its
    -- own source references so a movement can never be read as another kind.
    CHECK ((kind = 'receipt' AND direction = 1 AND receipt_line_id IS NOT NULL
            AND transfer_id IS NULL AND reverses_movement_id IS NULL AND reason IS NULL)
           OR (kind = 'issue' AND direction = -1 AND receipt_line_id IS NULL
               AND transfer_id IS NULL AND reverses_movement_id IS NULL AND reason IS NULL)
           OR (kind = 'transfer' AND receipt_line_id IS NULL AND transfer_id IS NOT NULL
               AND reverses_movement_id IS NULL AND reason IS NULL)
           OR (kind = 'reversal' AND receipt_line_id IS NULL AND transfer_id IS NULL
               AND reverses_movement_id IS NOT NULL AND reason IS NOT NULL))
);
CREATE UNIQUE INDEX stock_movements_receipt_line
    ON stock_movements (workspace_id, project_id, receipt_line_id)
    WHERE receipt_line_id IS NOT NULL;
CREATE UNIQUE INDEX stock_movements_transfer_leg
    ON stock_movements (workspace_id, project_id, transfer_id, direction)
    WHERE transfer_id IS NOT NULL;
CREATE INDEX stock_movements_balance
    ON stock_movements (workspace_id, project_id, site_id, boq_version, boq_item_id);
CREATE INDEX stock_movements_reverses
    ON stock_movements (workspace_id, project_id, reverses_movement_id)
    WHERE reverses_movement_id IS NOT NULL;

CREATE TABLE stock_balances (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    site_id uuid NOT NULL,
    boq_version integer NOT NULL CHECK (boq_version > 0),
    boq_item_id uuid NOT NULL,
    unit text NOT NULL CHECK (unit IN ('m', 'm2', 'm3', 'kg', 't', 'cai', 'bo', 'cong', 'ls')),
    -- Opening is zero by construction for this slice; the column keeps the
    -- documented invariant explicit and leaves a future opening balance possible.
    opening_quantity numeric NOT NULL DEFAULT 0
        CHECK (opening_quantity >= 0 AND opening_quantity <= 999999999.999
               AND scale(opening_quantity) <= 3),
    movement_quantity numeric NOT NULL DEFAULT 0
        CHECK (movement_quantity >= -999999999.999 AND movement_quantity <= 999999999.999
               AND scale(movement_quantity) <= 3),
    closing_quantity numeric GENERATED ALWAYS AS (opening_quantity + movement_quantity) STORED,
    PRIMARY KEY (workspace_id, project_id, site_id, boq_version, boq_item_id),
    FOREIGN KEY (workspace_id, project_id, site_id)
        REFERENCES stock_sites (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, boq_version, boq_item_id)
        REFERENCES boq_lines (workspace_id, project_id, version, work_item_id)
);
CREATE INDEX stock_balances_boq
    ON stock_balances (workspace_id, project_id, boq_version, boq_item_id);

CREATE TABLE stock_commands (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    actor_id uuid NOT NULL REFERENCES accounts,
    command_key uuid NOT NULL,
    action text NOT NULL CHECK (action IN ('site', 'receipt', 'issue', 'transfer', 'reverse')),
    fingerprint bytea NOT NULL CHECK (octet_length(fingerprint) = 32),
    result jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, actor_id, command_key),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects
);

-- Every write is made by a project manager; the trigger keeps a direct write
-- from bypassing that rule on a table that carries an actor column.
CREATE FUNCTION stock_check_writer() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    actor uuid;
    manager boolean;
BEGIN
    IF TG_TABLE_NAME IN ('stock_movements', 'stock_commands') THEN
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
        RAISE EXCEPTION 'Stock writers must be project managers'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION stock_check_writer() FROM PUBLIC;

CREATE TRIGGER stock_sites_writer BEFORE INSERT ON stock_sites
    FOR EACH ROW EXECUTE FUNCTION stock_check_writer();
CREATE TRIGGER delivery_receipts_writer BEFORE INSERT ON delivery_receipts
    FOR EACH ROW EXECUTE FUNCTION stock_check_writer();
CREATE TRIGGER delivery_receipt_lines_writer BEFORE INSERT ON delivery_receipt_lines
    FOR EACH ROW EXECUTE FUNCTION stock_check_writer();
CREATE TRIGGER stock_movements_writer BEFORE INSERT ON stock_movements
    FOR EACH ROW EXECUTE FUNCTION stock_check_writer();
CREATE TRIGGER stock_commands_writer BEFORE INSERT ON stock_commands
    FOR EACH ROW EXECUTE FUNCTION stock_check_writer();

-- Receipts exist only against an issued purchase order.
CREATE FUNCTION delivery_receipt_check() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    order_state text;
BEGIN
    EXECUTE format($query$
        SELECT state FROM %1$I.purchase_orders
        WHERE workspace_id=$1 AND project_id=$2 AND id=$3
    $query$, TG_TABLE_SCHEMA) INTO order_state
        USING NEW.workspace_id, NEW.project_id, NEW.purchase_order_id;
    IF order_state IS NULL THEN
        RAISE EXCEPTION 'Receipt purchase order is missing' USING ERRCODE = '23514';
    END IF;
    IF order_state <> 'issued' THEN
        RAISE EXCEPTION 'Receipts are posted only against an issued purchase order'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION delivery_receipt_check() FROM PUBLIC;

CREATE TRIGGER delivery_receipts_check BEFORE INSERT ON delivery_receipts
    FOR EACH ROW EXECUTE FUNCTION delivery_receipt_check();

-- A receipt line must pin an order line of the same order and the same exact
-- BoQ line/unit; it raises received_quantity as part of the same statement, so
-- outstanding = ordered - received reconciles and can never go negative (the
-- append-only line guard from migration 013 enforces the upper bound).
CREATE FUNCTION delivery_receipt_line_check() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    parent_order uuid;
    line record;
    line_unit text;
    updated_line uuid;
BEGIN
    EXECUTE format($query$
        SELECT purchase_order_id FROM %1$I.delivery_receipts
        WHERE workspace_id=$1 AND project_id=$2 AND id=$3
    $query$, TG_TABLE_SCHEMA) INTO parent_order
        USING NEW.workspace_id, NEW.project_id, NEW.receipt_id;
    IF parent_order IS NULL OR parent_order <> NEW.order_id THEN
        RAISE EXCEPTION 'Receipt line does not belong to the receipt purchase order'
            USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT boq_version, boq_item_id, unit FROM %1$I.purchase_order_lines
        WHERE workspace_id=$1 AND project_id=$2 AND order_id=$3 AND id=$4
    $query$, TG_TABLE_SCHEMA) INTO line
        USING NEW.workspace_id, NEW.project_id, NEW.order_id, NEW.order_line_id;
    IF line IS NULL THEN
        RAISE EXCEPTION 'Receipt line purchase order line is missing'
            USING ERRCODE = '23514';
    END IF;
    IF (NEW.boq_version, NEW.boq_item_id, NEW.unit)
       IS DISTINCT FROM (line.boq_version, line.boq_item_id, line.unit) THEN
        RAISE EXCEPTION 'Receipt line cannot change its order line BoQ pin or unit'
            USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT unit FROM %1$I.boq_lines
        WHERE workspace_id=$1 AND project_id=$2 AND version=$3 AND work_item_id=$4
    $query$, TG_TABLE_SCHEMA) INTO line_unit
        USING NEW.workspace_id, NEW.project_id, NEW.boq_version, NEW.boq_item_id;
    IF line_unit IS NULL OR line_unit = '' OR line_unit <> NEW.unit THEN
        RAISE EXCEPTION 'Receipt line needs a measured BoQ line in its unit'
            USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        UPDATE %1$I.purchase_order_lines
        SET received_quantity = received_quantity + $5
        WHERE workspace_id=$1 AND project_id=$2 AND order_id=$3 AND id=$4
        RETURNING id
    $query$, TG_TABLE_SCHEMA) INTO updated_line
        USING NEW.workspace_id, NEW.project_id, NEW.order_id, NEW.order_line_id, NEW.quantity;
    IF updated_line IS NULL THEN
        RAISE EXCEPTION 'Receipt line could not raise the order received quantity'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION delivery_receipt_line_check() FROM PUBLIC;

CREATE TRIGGER delivery_receipt_lines_check BEFORE INSERT ON delivery_receipt_lines
    FOR EACH ROW EXECUTE FUNCTION delivery_receipt_line_check();

-- A movement must stay on one site and one measured BoQ line. A receipt leg
-- must mirror its receipt line; a reversal must point at the exact original,
-- opposite direction, same site/pin/unit, and never exceed the still-unreversed
-- quantity of that original. Reversing a reversal is refused.
CREATE FUNCTION stock_movement_check() RETURNS trigger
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
        RAISE EXCEPTION 'Stock movement needs a measured BoQ line in its unit'
            USING ERRCODE = '23514';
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
            SELECT id, kind, direction, quantity, site_id, boq_version, boq_item_id, unit
            FROM %1$I.stock_movements
            WHERE workspace_id=$1 AND project_id=$2 AND id=$3
        $query$, TG_TABLE_SCHEMA) INTO original
            USING NEW.workspace_id, NEW.project_id, NEW.reverses_movement_id;
        IF original IS NULL THEN
            RAISE EXCEPTION 'Reversed movement is missing' USING ERRCODE = '23514';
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

CREATE TRIGGER stock_movements_check BEFORE INSERT ON stock_movements
    FOR EACH ROW EXECUTE FUNCTION stock_movement_check();

-- Balance state is derived solely from the ledger: each inserted movement
-- recomputes the exact signed sum for its site/work item/BoQ line, so
-- movement_quantity always equals the ledger sum and
-- opening_quantity + movement_quantity = closing_quantity by construction.
CREATE FUNCTION stock_apply_movement() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    total numeric;
BEGIN
    EXECUTE format($query$
        SELECT COALESCE(sum(direction * quantity), 0) FROM %1$I.stock_movements
        WHERE workspace_id=$1 AND project_id=$2 AND site_id=$3
          AND boq_version=$4 AND boq_item_id=$5
    $query$, TG_TABLE_SCHEMA) INTO total
        USING NEW.workspace_id, NEW.project_id, NEW.site_id, NEW.boq_version, NEW.boq_item_id;
    EXECUTE format($query$
        INSERT INTO %1$I.stock_balances
            (workspace_id, project_id, site_id, boq_version, boq_item_id, unit,
             opening_quantity, movement_quantity)
        VALUES ($1,$2,$3,$4,$5,$6,0,$7)
        ON CONFLICT (workspace_id, project_id, site_id, boq_version, boq_item_id)
        DO UPDATE SET movement_quantity = EXCLUDED.movement_quantity
    $query$, TG_TABLE_SCHEMA)
        USING NEW.workspace_id, NEW.project_id, NEW.site_id, NEW.boq_version,
              NEW.boq_item_id, NEW.unit, total;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION stock_apply_movement() FROM PUBLIC;

CREATE TRIGGER stock_movements_balance AFTER INSERT ON stock_movements
    FOR EACH ROW EXECUTE FUNCTION stock_apply_movement();

-- A transfer is exactly two legs in one INSERT statement (AFTER row triggers
-- fire at statement end): opposite directions, same transfer identity, quantity,
-- pin and unit, on two different sites. A lone leg is refused immediately.
CREATE FUNCTION stock_check_transfer() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    legs integer;
    shapes integer;
    balanced integer;
    distinct_sites integer;
BEGIN
    IF NEW.kind <> 'transfer' THEN
        RETURN NEW;
    END IF;
    EXECUTE format($query$
        SELECT count(*), count(DISTINCT (quantity, boq_version, boq_item_id, unit)),
               count(*) FILTER (WHERE direction = 1) - count(*) FILTER (WHERE direction = -1),
               count(DISTINCT site_id)
        FROM %1$I.stock_movements
        WHERE workspace_id=$1 AND project_id=$2 AND transfer_id=$3
    $query$, TG_TABLE_SCHEMA) INTO legs, shapes, balanced, distinct_sites
        USING NEW.workspace_id, NEW.project_id, NEW.transfer_id;
    IF legs <> 2 OR shapes <> 1 OR balanced <> 0 OR distinct_sites <> 2 THEN
        RAISE EXCEPTION 'A transfer needs exactly two opposite legs on two sites'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION stock_check_transfer() FROM PUBLIC;

CREATE CONSTRAINT TRIGGER stock_movements_transfer AFTER INSERT ON stock_movements
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION stock_check_transfer();

-- The balance row cannot be edited away from the ledger: its key, opening and
-- unit are immutable, an update must land exactly on the signed ledger sum and
-- deletes are refused. Runtime writes never touch this table (trigger-owned).
CREATE FUNCTION stock_balance_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    total numeric;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Stock balances are derived from the ledger' USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'UPDATE' THEN
        IF (NEW.workspace_id, NEW.project_id, NEW.site_id, NEW.boq_version,
            NEW.boq_item_id, NEW.unit, NEW.opening_quantity)
           IS DISTINCT FROM
           (OLD.workspace_id, OLD.project_id, OLD.site_id, OLD.boq_version,
            OLD.boq_item_id, OLD.unit, OLD.opening_quantity) THEN
            RAISE EXCEPTION 'Stock balance identity and opening are immutable'
                USING ERRCODE = '23514';
        END IF;
    END IF;
    EXECUTE format($query$
        SELECT COALESCE(sum(direction * quantity), 0) FROM %1$I.stock_movements
        WHERE workspace_id=$1 AND project_id=$2 AND site_id=$3
          AND boq_version=$4 AND boq_item_id=$5
    $query$, TG_TABLE_SCHEMA) INTO total
        USING NEW.workspace_id, NEW.project_id, NEW.site_id, NEW.boq_version, NEW.boq_item_id;
    IF NEW.movement_quantity IS DISTINCT FROM total THEN
        RAISE EXCEPTION 'Stock balance must equal the signed ledger sum'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION stock_balance_guard() FROM PUBLIC;

CREATE TRIGGER stock_balances_guard BEFORE INSERT OR UPDATE OR DELETE ON stock_balances
    FOR EACH ROW EXECUTE FUNCTION stock_balance_guard();

CREATE FUNCTION stock_prevent_rewrite() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    RAISE EXCEPTION 'Stock history is append-only' USING ERRCODE = '23514';
END;
$$;
REVOKE ALL ON FUNCTION stock_prevent_rewrite() FROM PUBLIC;

CREATE TRIGGER stock_sites_immutable BEFORE UPDATE OR DELETE ON stock_sites
    FOR EACH ROW EXECUTE FUNCTION stock_prevent_rewrite();
CREATE TRIGGER delivery_receipts_immutable BEFORE UPDATE OR DELETE ON delivery_receipts
    FOR EACH ROW EXECUTE FUNCTION stock_prevent_rewrite();
CREATE TRIGGER delivery_receipt_lines_immutable BEFORE UPDATE OR DELETE ON delivery_receipt_lines
    FOR EACH ROW EXECUTE FUNCTION stock_prevent_rewrite();
CREATE TRIGGER stock_movements_immutable BEFORE UPDATE OR DELETE ON stock_movements
    FOR EACH ROW EXECUTE FUNCTION stock_prevent_rewrite();
CREATE TRIGGER stock_commands_immutable BEFORE UPDATE OR DELETE ON stock_commands
    FOR EACH ROW EXECUTE FUNCTION stock_prevent_rewrite();
