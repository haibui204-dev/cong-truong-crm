-- Row 18: QS measured acceptance / certification over released physical measurements.
-- Four ledgers stay separate (ADR-28 §4): this migration never touches claim or
-- payment rows. A capacity ledger row per (workspace, project, measurement, party,
-- direction, uom) survives measurement versions; allocation links pin an exact
-- contract-line revision and the exact released measurement version; certificates
-- are immutable snapshots of the accepted decision.

CREATE TABLE certification_bases (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    measurement_id uuid NOT NULL,
    party_type text NOT NULL CHECK (party_type IN ('owner', 'subcontract')),
    party_id uuid NOT NULL,
    direction text NOT NULL CHECK (direction = 'installed'),
    uom text NOT NULL CHECK (uom IN ('m', 'm2', 'm3', 'kg', 't', 'cai', 'bo', 'cong', 'ls')),
    held boolean NOT NULL DEFAULT false,
    hold_reason text CHECK (hold_reason IS NULL OR char_length(hold_reason) BETWEEN 1 AND 200),
    held_source_version integer CHECK (held_source_version IS NULL OR held_source_version > 0),
    held_at timestamptz,
    created_by uuid NOT NULL REFERENCES accounts,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, measurement_id, party_type, party_id, direction, uom),
    FOREIGN KEY (workspace_id, project_id, party_id)
        REFERENCES project_counterparties (workspace_id, project_id, id),
    CHECK ((held AND hold_reason IS NOT NULL AND held_source_version IS NOT NULL AND held_at IS NOT NULL)
           OR (NOT held AND hold_reason IS NULL AND held_source_version IS NULL AND held_at IS NULL))
);
CREATE INDEX certification_bases_measurement
    ON certification_bases (workspace_id, project_id, measurement_id);

-- Owner bases belong to the client counterparty, subcontract bases to a supplier
-- or subcontractor counterparty. Party capacity is never pooled.
CREATE FUNCTION certification_check_party() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    role text;
BEGIN
    EXECUTE format($query$
        SELECT p.role FROM %1$I.project_counterparties p
        WHERE p.workspace_id = $1 AND p.project_id = $2 AND p.id = $3
    $query$, TG_TABLE_SCHEMA) INTO role
        USING NEW.workspace_id, NEW.project_id, NEW.party_id;
    IF role IS NULL THEN
        RAISE EXCEPTION 'Certification party is missing' USING ERRCODE = '23514';
    END IF;
    IF NEW.party_type = 'owner' AND role <> 'client' THEN
        RAISE EXCEPTION 'Owner certification basis requires a client counterparty'
            USING ERRCODE = '23514';
    END IF;
    IF NEW.party_type = 'subcontract' AND role NOT IN ('supplier', 'subcontractor') THEN
        RAISE EXCEPTION 'Subcontract certification basis requires a supplier or subcontractor'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION certification_check_party() FROM PUBLIC;
CREATE TRIGGER certification_bases_party BEFORE INSERT ON certification_bases
    FOR EACH ROW EXECUTE FUNCTION certification_check_party();

CREATE TABLE certification_allocations (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    measurement_id uuid NOT NULL,
    measurement_version integer NOT NULL CHECK (measurement_version > 0),
    party_type text NOT NULL CHECK (party_type IN ('owner', 'subcontract')),
    party_id uuid NOT NULL,
    direction text NOT NULL CHECK (direction = 'installed'),
    uom text NOT NULL CHECK (uom IN ('m', 'm2', 'm3', 'kg', 't', 'cai', 'bo', 'cong', 'ls')),
    agreement_id uuid NOT NULL,
    line_id uuid NOT NULL,
    contract_version integer NOT NULL CHECK (contract_version > 0),
    quantity numeric NOT NULL CHECK (quantity >= 0 AND quantity <= 999999999.999
                                    AND scale(quantity) <= 3),
    state text NOT NULL CHECK (state IN ('active', 'retired')),
    supersedes_version integer,
    reason text CHECK (reason IS NULL OR char_length(reason) BETWEEN 1 AND 1000),
    actor_id uuid NOT NULL REFERENCES accounts,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    retired_at timestamptz,
    PRIMARY KEY (workspace_id, project_id, id, version),
    FOREIGN KEY (workspace_id, project_id, measurement_id, party_type, party_id, direction, uom)
        REFERENCES certification_bases
                   (workspace_id, project_id, measurement_id, party_type, party_id, direction, uom),
    FOREIGN KEY (workspace_id, project_id, agreement_id, line_id, contract_version)
        REFERENCES agreement_line_versions (workspace_id, project_id, agreement_id, line_id, version),
    FOREIGN KEY (workspace_id, project_id, agreement_id, line_id)
        REFERENCES agreement_lines (workspace_id, project_id, agreement_id, id),
    CHECK ((version = 1 AND supersedes_version IS NULL AND reason IS NULL)
           OR (version > 1 AND supersedes_version = version - 1 AND reason IS NOT NULL)),
    CHECK ((state = 'active' AND retired_at IS NULL)
           OR (state = 'retired' AND retired_at IS NOT NULL))
);
CREATE UNIQUE INDEX certification_allocations_one_active
    ON certification_allocations (workspace_id, project_id, id) WHERE state = 'active';
CREATE INDEX certification_allocations_basis
    ON certification_allocations (workspace_id, project_id, measurement_id, party_type,
                                  party_id, direction, uom, state);

CREATE FUNCTION certification_allocation_check() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    previous record;
    exists_earlier boolean;
BEGIN
    IF NEW.state <> 'active' OR NEW.retired_at IS NOT NULL THEN
        RAISE EXCEPTION 'New allocation versions must start active' USING ERRCODE = '23514';
    END IF;
    IF NEW.version = 1 THEN
        IF NEW.supersedes_version IS NOT NULL OR NEW.reason IS NOT NULL THEN
            RAISE EXCEPTION 'First allocation version has no predecessor or reason'
                USING ERRCODE = '23514';
        END IF;
        EXECUTE format($query$
            SELECT EXISTS (SELECT 1 FROM %1$I.certification_allocations a
                WHERE a.workspace_id = $1 AND a.project_id = $2 AND a.id = $3)
        $query$, TG_TABLE_SCHEMA) INTO exists_earlier
            USING NEW.workspace_id, NEW.project_id, NEW.id;
        IF exists_earlier THEN
            RAISE EXCEPTION 'Allocation version one already exists' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.supersedes_version IS DISTINCT FROM NEW.version - 1 OR NEW.reason IS NULL THEN
        RAISE EXCEPTION 'Allocation remaps must supersede the exact previous version with a reason'
            USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT measurement_id, party_type, party_id, direction, uom, state
        FROM %1$I.certification_allocations
        WHERE workspace_id = $1 AND project_id = $2 AND id = $3 AND version = $4
    $query$, TG_TABLE_SCHEMA) INTO previous
        USING NEW.workspace_id, NEW.project_id, NEW.id, NEW.version - 1;
    IF previous IS NULL THEN
        RAISE EXCEPTION 'Previous allocation version is missing' USING ERRCODE = '23514';
    END IF;
    IF previous.state <> 'retired' THEN
        RAISE EXCEPTION 'Predecessor allocation must be retired in the same remap'
            USING ERRCODE = '23514';
    END IF;
    IF (NEW.measurement_id, NEW.party_type, NEW.party_id, NEW.direction, NEW.uom)
       IS DISTINCT FROM (previous.measurement_id, previous.party_type, previous.party_id,
                         previous.direction, previous.uom) THEN
        RAISE EXCEPTION 'Allocation remap cannot change its capacity basis' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION certification_allocation_check() FROM PUBLIC;
CREATE TRIGGER certification_allocations_check BEFORE INSERT ON certification_allocations
    FOR EACH ROW EXECUTE FUNCTION certification_allocation_check();

CREATE FUNCTION certification_allocation_protect() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Allocation history is append-only' USING ERRCODE = '23514';
    END IF;
    IF (NEW.workspace_id, NEW.project_id, NEW.id, NEW.version, NEW.measurement_id,
        NEW.measurement_version, NEW.party_type, NEW.party_id, NEW.direction, NEW.uom,
        NEW.agreement_id, NEW.line_id, NEW.contract_version, NEW.quantity,
        NEW.supersedes_version, NEW.reason, NEW.actor_id, NEW.created_at)
       IS DISTINCT FROM
       (OLD.workspace_id, OLD.project_id, OLD.id, OLD.version, OLD.measurement_id,
        OLD.measurement_version, OLD.party_type, OLD.party_id, OLD.direction, OLD.uom,
        OLD.agreement_id, OLD.line_id, OLD.contract_version, OLD.quantity,
        OLD.supersedes_version, OLD.reason, OLD.actor_id, OLD.created_at) THEN
        RAISE EXCEPTION 'Allocation content is immutable' USING ERRCODE = '23514';
    END IF;
    IF OLD.state = 'active' AND NEW.state = 'retired' THEN
        IF NEW.retired_at IS NULL THEN
            RAISE EXCEPTION 'Retirement requires a time' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'Invalid allocation state transition' USING ERRCODE = '23514';
END;
$$;
REVOKE ALL ON FUNCTION certification_allocation_protect() FROM PUBLIC;
CREATE TRIGGER certification_allocations_protect BEFORE UPDATE OR DELETE
    ON certification_allocations FOR EACH ROW EXECUTE FUNCTION certification_allocation_protect();

CREATE TABLE certification_certificates (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL,
    allocation_id uuid NOT NULL,
    allocation_version integer NOT NULL CHECK (allocation_version > 0),
    measurement_id uuid NOT NULL,
    measurement_version integer NOT NULL CHECK (measurement_version > 0),
    agreement_id uuid NOT NULL,
    line_id uuid NOT NULL,
    contract_version integer NOT NULL CHECK (contract_version > 0),
    party_type text NOT NULL CHECK (party_type IN ('owner', 'subcontract')),
    party_id uuid NOT NULL,
    direction text NOT NULL CHECK (direction = 'installed'),
    uom text NOT NULL CHECK (uom IN ('m', 'm2', 'm3', 'kg', 't', 'cai', 'bo', 'cong', 'ls')),
    quantity numeric NOT NULL CHECK (quantity > 0 AND quantity <= 999999999.999
                                    AND scale(quantity) <= 3),
    decision text NOT NULL CHECK (decision = 'accepted'),
    actor_id uuid NOT NULL REFERENCES accounts,
    decided_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    evidence text[] NOT NULL CHECK (cardinality(evidence) BETWEEN 1 AND 20
                                    AND array_position(evidence, NULL) IS NULL),
    note text CHECK (note IS NULL OR char_length(note) BETWEEN 1 AND 1000),
    command_key uuid NOT NULL,
    fingerprint bytea NOT NULL CHECK (octet_length(fingerprint) = 32),
    PRIMARY KEY (workspace_id, project_id, id),
    UNIQUE (workspace_id, project_id, actor_id, command_key),
    FOREIGN KEY (workspace_id, project_id, allocation_id, allocation_version)
        REFERENCES certification_allocations (workspace_id, project_id, id, version),
    FOREIGN KEY (workspace_id, project_id, measurement_id, measurement_version)
        REFERENCES quantity_measurements (workspace_id, project_id, id, version),
    FOREIGN KEY (workspace_id, project_id, agreement_id, line_id, contract_version)
        REFERENCES agreement_line_versions (workspace_id, project_id, agreement_id, line_id, version),
    FOREIGN KEY (workspace_id, project_id, measurement_id, party_type, party_id, direction, uom)
        REFERENCES certification_bases
                   (workspace_id, project_id, measurement_id, party_type, party_id, direction, uom)
);
CREATE INDEX certification_certificates_basis
    ON certification_certificates (workspace_id, project_id, measurement_id, party_type,
                                   party_id, direction, uom);
CREATE INDEX certification_certificates_allocation
    ON certification_certificates (workspace_id, project_id, allocation_id, allocation_version);

CREATE FUNCTION certification_certificate_check() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    manager boolean;
BEGIN
    EXECUTE format($query$
        SELECT EXISTS (SELECT 1 FROM %1$I.project_members m
            WHERE m.workspace_id = $1 AND m.project_id = $2
              AND m.account_id = $3 AND m.role = 'manager')
    $query$, TG_TABLE_SCHEMA) INTO manager
        USING NEW.workspace_id, NEW.project_id, NEW.actor_id;
    IF NOT manager THEN
        RAISE EXCEPTION 'Certificate decision requires a project manager' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION certification_certificate_check() FROM PUBLIC;
CREATE TRIGGER certification_certificates_check BEFORE INSERT ON certification_certificates
    FOR EACH ROW EXECUTE FUNCTION certification_certificate_check();

CREATE TABLE certification_exceptions (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL,
    measurement_id uuid NOT NULL,
    party_type text NOT NULL CHECK (party_type IN ('owner', 'subcontract')),
    party_id uuid NOT NULL,
    direction text NOT NULL CHECK (direction = 'installed'),
    uom text NOT NULL CHECK (uom IN ('m', 'm2', 'm3', 'kg', 't', 'cai', 'bo', 'cong', 'ls')),
    allocation_id uuid NOT NULL,
    accepted_quantity numeric NOT NULL CHECK (accepted_quantity >= 0 AND scale(accepted_quantity) <= 3),
    eligible_quantity numeric NOT NULL CHECK (eligible_quantity >= 0 AND scale(eligible_quantity) <= 3),
    excess numeric GENERATED ALWAYS AS (accepted_quantity - eligible_quantity) STORED,
    state text NOT NULL CHECK (state IN ('open', 'resolved')),
    reason text NOT NULL CHECK (char_length(reason) BETWEEN 1 AND 1000),
    actor_id uuid NOT NULL REFERENCES accounts,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    resolved_at timestamptz,
    PRIMARY KEY (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, measurement_id, party_type, party_id, direction, uom)
        REFERENCES certification_bases
                   (workspace_id, project_id, measurement_id, party_type, party_id, direction, uom),
    CHECK (excess > 0),
    CHECK ((state = 'open' AND resolved_at IS NULL)
           OR (state = 'resolved' AND resolved_at IS NOT NULL))
);
CREATE UNIQUE INDEX certification_exceptions_open
    ON certification_exceptions (workspace_id, project_id, measurement_id, party_type,
                                 party_id, direction, uom)
    WHERE state = 'open';

CREATE TABLE certification_commands (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    actor_id uuid NOT NULL REFERENCES accounts,
    command_key uuid NOT NULL,
    action text NOT NULL CHECK (action IN ('allocate', 'remap', 'certify')),
    fingerprint bytea NOT NULL CHECK (octet_length(fingerprint) = 32),
    result jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, actor_id, command_key),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects
);

-- Append-only history: certificates and exceptions are never rewritten; accepted
-- decisions cannot be silently overwritten. Exception resolution is append-only:
-- an open exception is closed only by recorded QS resolution state, never deleted.
CREATE FUNCTION certification_prevent_rewrite() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    RAISE EXCEPTION 'Certification history is append-only' USING ERRCODE = '23514';
END;
$$;
REVOKE ALL ON FUNCTION certification_prevent_rewrite() FROM PUBLIC;
CREATE TRIGGER certification_certificates_immutable BEFORE UPDATE OR DELETE
    ON certification_certificates FOR EACH ROW EXECUTE FUNCTION certification_prevent_rewrite();
CREATE TRIGGER certification_commands_immutable BEFORE UPDATE OR DELETE
    ON certification_commands FOR EACH ROW EXECUTE FUNCTION certification_prevent_rewrite();

CREATE FUNCTION certification_exception_protect() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Certification exceptions are append-only' USING ERRCODE = '23514';
    END IF;
    IF (NEW.workspace_id, NEW.project_id, NEW.id, NEW.measurement_id, NEW.party_type,
        NEW.party_id, NEW.direction, NEW.uom, NEW.allocation_id, NEW.accepted_quantity,
        NEW.eligible_quantity, NEW.reason, NEW.actor_id, NEW.created_at)
       IS DISTINCT FROM
       (OLD.workspace_id, OLD.project_id, OLD.id, OLD.measurement_id, OLD.party_type,
        OLD.party_id, OLD.direction, OLD.uom, OLD.allocation_id, OLD.accepted_quantity,
        OLD.eligible_quantity, OLD.reason, OLD.actor_id, OLD.created_at) THEN
        RAISE EXCEPTION 'Certification exception content is immutable' USING ERRCODE = '23514';
    END IF;
    IF OLD.state = 'open' AND NEW.state = 'resolved' AND NEW.resolved_at IS NOT NULL THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'Invalid certification exception transition' USING ERRCODE = '23514';
END;
$$;
REVOKE ALL ON FUNCTION certification_exception_protect() FROM PUBLIC;
CREATE TRIGGER certification_exceptions_protect BEFORE UPDATE OR DELETE
    ON certification_exceptions FOR EACH ROW EXECUTE FUNCTION certification_exception_protect();

-- A newly released measurement version (first release or correction) puts every
-- existing basis on that measurement on hold inside the release transaction: no
-- new allocation, carry-forward or certification while held. Accepted
-- certificates and prior links are not modified here.
CREATE FUNCTION certification_hold_source() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    EXECUTE format($query$
        UPDATE %1$I.certification_bases
        SET held = true,
            hold_reason = 'released measurement version ' || $3::text || ' awaits QS remap',
            held_source_version = $3,
            held_at = clock_timestamp()
        WHERE workspace_id = $1 AND project_id = $2 AND measurement_id = $4
    $query$, TG_TABLE_SCHEMA)
        USING NEW.workspace_id, NEW.project_id, NEW.version, NEW.id;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION certification_hold_source() FROM PUBLIC;
CREATE TRIGGER quantity_measurements_certification_hold
    AFTER UPDATE OF state ON quantity_measurements
    FOR EACH ROW WHEN (OLD.state = 'draft' AND NEW.state = 'released')
    EXECUTE FUNCTION certification_hold_source();
