-- Row 18 completion: ADR-28 §4 A28-04/A28-05 cross-ID replacement and
-- successor debit continuity. Additive only: migrations 016-019 are untouched.
--
-- A28-04: an explicit QS replacement declares one predecessor measurement
-- (v1 BoQ identity) and one successor measurement (v2 BoQ identity). While the
-- successor is pending the predecessor stays current; releasing the successor
-- commits the transition atomically (the release transaction stamps
-- committed_at), and current/as-of physical projections follow that committed
-- sequence. Original measurement releases and certificate references stay
-- immutable.
--
-- A28-05: every accepted certificate creates one immutable debit lot and one
-- active attribution row. Attributions move only by superseding the active row
-- and inserting successor rows whose quantities sum to the same lot, so a debit
-- is assigned exactly once to an explicit successor link or held as an
-- unassigned balance (allocation_id IS NULL). A deferred constraint trigger
-- proves the sum per lot at commit.

CREATE TABLE measurement_replacements (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    predecessor_measurement_id uuid NOT NULL,
    successor_measurement_id uuid NOT NULL,
    reason text NOT NULL CHECK (char_length(reason) BETWEEN 1 AND 1000),
    declared_by uuid NOT NULL REFERENCES accounts,
    declared_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    committed_at timestamptz,
    PRIMARY KEY (workspace_id, project_id, predecessor_measurement_id),
    UNIQUE (workspace_id, project_id, successor_measurement_id),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects,
    CHECK (predecessor_measurement_id <> successor_measurement_id)
);
CREATE INDEX measurement_replacements_successor
    ON measurement_replacements (workspace_id, project_id, successor_measurement_id);

-- Append-only history: a declaration can only move pending -> committed once and
-- can never be rewritten or deleted.
CREATE FUNCTION measurement_replacements_protect() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Measurement replacement history is append-only'
            USING ERRCODE = '23514';
    END IF;
    IF (NEW.workspace_id, NEW.project_id, NEW.predecessor_measurement_id,
        NEW.successor_measurement_id, NEW.reason, NEW.declared_by, NEW.declared_at)
       IS DISTINCT FROM
       (OLD.workspace_id, OLD.project_id, OLD.predecessor_measurement_id,
        OLD.successor_measurement_id, OLD.reason, OLD.declared_by, OLD.declared_at) THEN
        RAISE EXCEPTION 'Measurement replacement declaration is immutable'
            USING ERRCODE = '23514';
    END IF;
    IF OLD.committed_at IS NULL AND NEW.committed_at IS NOT NULL THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'Invalid measurement replacement transition' USING ERRCODE = '23514';
END;
$$;
REVOKE ALL ON FUNCTION measurement_replacements_protect() FROM PUBLIC;
CREATE TRIGGER measurement_replacements_protect BEFORE UPDATE OR DELETE
    ON measurement_replacements FOR EACH ROW EXECUTE FUNCTION measurement_replacements_protect();

-- Durable per-party/unit/direction accepted debit lot, distinct from the
-- immutable certificate's own source/link/BoQ references.
CREATE TABLE certification_debits (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL,
    certificate_id uuid NOT NULL,
    party_type text NOT NULL CHECK (party_type IN ('owner', 'subcontract')),
    party_id uuid NOT NULL,
    direction text NOT NULL CHECK (direction = 'installed'),
    uom text NOT NULL CHECK (uom IN ('m', 'm2', 'm3', 'kg', 't', 'cai', 'bo', 'cong', 'ls')),
    quantity numeric NOT NULL CHECK (quantity > 0 AND quantity <= 999999999.999
                                    AND scale(quantity) <= 3),
    origin_measurement_id uuid NOT NULL,
    origin_allocation_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, id),
    UNIQUE (workspace_id, project_id, certificate_id),
    FOREIGN KEY (workspace_id, project_id, certificate_id)
        REFERENCES certification_certificates (workspace_id, project_id, id)
);
CREATE INDEX certification_debits_basis
    ON certification_debits (workspace_id, project_id, party_type, party_id, direction, uom);

CREATE FUNCTION certification_debits_immutable() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    RAISE EXCEPTION 'Certification debit history is append-only' USING ERRCODE = '23514';
END;
$$;
REVOKE ALL ON FUNCTION certification_debits_immutable() FROM PUBLIC;
CREATE TRIGGER certification_debits_immutable BEFORE UPDATE OR DELETE
    ON certification_debits FOR EACH ROW EXECUTE FUNCTION certification_debits_immutable();

-- One active attribution row per debit share. Moved shares are superseded (never
-- deleted) and replaced by explicitly quantified successor rows; an unassigned
-- share has allocation_id NULL and holds the whole affected basis.
CREATE TABLE certification_debit_assignments (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL,
    debit_id uuid NOT NULL,
    allocation_id uuid,
    measurement_id uuid NOT NULL,
    party_type text NOT NULL CHECK (party_type IN ('owner', 'subcontract')),
    party_id uuid NOT NULL,
    direction text NOT NULL CHECK (direction = 'installed'),
    uom text NOT NULL CHECK (uom IN ('m', 'm2', 'm3', 'kg', 't', 'cai', 'bo', 'cong', 'ls')),
    quantity numeric NOT NULL CHECK (quantity > 0 AND quantity <= 999999999.999
                                    AND scale(quantity) <= 3),
    state text NOT NULL CHECK (state IN ('active', 'superseded')),
    superseded_at timestamptz,
    actor_id uuid NOT NULL REFERENCES accounts,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, debit_id)
        REFERENCES certification_debits (workspace_id, project_id, id),
    CHECK ((state = 'active' AND superseded_at IS NULL)
           OR (state = 'superseded' AND superseded_at IS NOT NULL))
);
-- Allocation identities are stable across their own versions; a debit attribution
-- pins the identity, never a mutable head version.
CREATE UNIQUE INDEX certification_allocations_identity
    ON certification_allocations (workspace_id, project_id, id);
CREATE INDEX certification_debit_assignments_basis
    ON certification_debit_assignments (workspace_id, project_id, measurement_id, party_type,
                                        party_id, direction, uom, state);
CREATE INDEX certification_debit_assignments_allocation
    ON certification_debit_assignments (workspace_id, project_id, allocation_id, state);
CREATE INDEX certification_debit_assignments_debit
    ON certification_debit_assignments (workspace_id, project_id, debit_id, state);

-- A non-null attribution must match its allocation identity's immutable basis,
-- so a debit can never transfer across party, unit, direction or measurement.
CREATE FUNCTION certification_debit_assignment_check() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    link record;
BEGIN
    IF NEW.allocation_id IS NULL THEN
        RETURN NEW;
    END IF;
    EXECUTE format($query$
        SELECT measurement_id, party_type, party_id, direction, uom
        FROM %1$I.certification_allocations
        WHERE workspace_id = $1 AND project_id = $2 AND id = $3
        ORDER BY version DESC LIMIT 1
    $query$, TG_TABLE_SCHEMA) INTO link
        USING NEW.workspace_id, NEW.project_id, NEW.allocation_id;
    IF link IS NULL THEN
        RAISE EXCEPTION 'Debit attribution needs an allocation identity'
            USING ERRCODE = '23514';
    END IF;
    IF (NEW.measurement_id, NEW.party_type, NEW.party_id, NEW.direction, NEW.uom)
       IS DISTINCT FROM (link.measurement_id, link.party_type, link.party_id,
                         link.direction, link.uom) THEN
        RAISE EXCEPTION 'Debit attribution cannot cross its basis' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION certification_debit_assignment_check() FROM PUBLIC;
CREATE TRIGGER certification_debit_assignments_check BEFORE INSERT
    ON certification_debit_assignments FOR EACH ROW
    EXECUTE FUNCTION certification_debit_assignment_check();

-- Exact-once conservation: the active shares of one debit lot always sum to the
-- original accepted certificate quantity. Deferred so a move can supersede the
-- predecessor rows and insert successor rows inside one transaction.
CREATE FUNCTION certification_debit_conservation() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    original numeric;
    active numeric;
BEGIN
    EXECUTE format($query$
        SELECT d.quantity, COALESCE(sum(a.quantity) FILTER (WHERE a.state = 'active'), 0)
        FROM %1$I.certification_debits d
        LEFT JOIN %1$I.certification_debit_assignments a
          ON (a.workspace_id, a.project_id, a.debit_id) = (d.workspace_id, d.project_id, d.id)
        WHERE d.workspace_id = $1 AND d.project_id = $2 AND d.id = $3
        GROUP BY d.quantity
    $query$, TG_TABLE_SCHEMA) INTO original, active
        USING NEW.workspace_id, NEW.project_id, NEW.debit_id;
    IF original IS NULL OR active <> original THEN
        RAISE EXCEPTION 'Debit shares must sum to the accepted certificate quantity'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION certification_debit_conservation() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER certification_debit_conservation
    AFTER INSERT OR UPDATE ON certification_debit_assignments
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION certification_debit_conservation();

-- Existing accepted certificates from 016-019 become durable debit lots with one
-- active attribution to their allocation identity so no accepted quantity is lost.
INSERT INTO certification_debits (workspace_id, project_id, id, certificate_id, party_type,
    party_id, direction, uom, quantity, origin_measurement_id, origin_allocation_id, created_at)
SELECT c.workspace_id, c.project_id, gen_random_uuid(), c.id, c.party_type, c.party_id,
       c.direction, c.uom, c.quantity, c.measurement_id, c.allocation_id, c.decided_at
FROM certification_certificates c;

INSERT INTO certification_debit_assignments (workspace_id, project_id, id, debit_id,
    allocation_id, measurement_id, party_type, party_id, direction, uom, quantity, state,
    actor_id, created_at)
SELECT d.workspace_id, d.project_id, gen_random_uuid(), d.id, d.origin_allocation_id,
       d.origin_measurement_id, d.party_type, d.party_id, d.direction, d.uom, d.quantity,
       'active', c.actor_id, d.created_at
FROM certification_debits d
JOIN certification_certificates c
  ON (c.workspace_id, c.project_id, c.id) = (d.workspace_id, d.project_id, d.certificate_id);

-- The command receipt namespace grows by the successor commands; 016's action
-- check is widened, not restructured.
ALTER TABLE certification_commands DROP CONSTRAINT certification_commands_action_check;
ALTER TABLE certification_commands ADD CONSTRAINT certification_commands_action_check
    CHECK (action IN ('allocate', 'remap', 'certify', 'replace', 'cross', 'split', 'merge'));
