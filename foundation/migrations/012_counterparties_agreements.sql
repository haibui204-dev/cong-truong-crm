-- Rows 11-12: project counterparties and revisioned owner/subcontract agreements.
-- Organizations are workspace-scoped so one organization can hold different
-- project roles (client/supplier/subcontractor) across projects; contacts, role
-- assignments and agreements stay project-scoped. Agreement lines pin the exact
-- BoQ baseline version/work item/line and the published unit. Every line version
-- is immutable and a revision appends version+1 with a reason, so earlier
-- awarded quantities and rates remain readable.

CREATE TABLE counterparty_organizations (
    workspace_id uuid NOT NULL,
    id uuid NOT NULL,
    name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 150 AND name = btrim(name)),
    tax_code text CHECK (tax_code IS NULL OR tax_code ~ '^[0-9]{10}(-[0-9]{3})?$'),
    created_by uuid NOT NULL REFERENCES accounts,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, id),
    UNIQUE (workspace_id, name)
);

CREATE TABLE project_counterparties (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL,
    organization_id uuid NOT NULL,
    role text NOT NULL CHECK (role IN ('client', 'supplier', 'subcontractor')),
    created_by uuid NOT NULL REFERENCES accounts,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, id),
    UNIQUE (workspace_id, project_id, organization_id, role),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects,
    FOREIGN KEY (workspace_id, organization_id)
        REFERENCES counterparty_organizations (workspace_id, id)
);
CREATE INDEX project_counterparties_role
    ON project_counterparties (workspace_id, project_id, role, id);

CREATE TABLE counterparty_contacts (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    counterparty_id uuid NOT NULL,
    id uuid NOT NULL,
    name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 100 AND name = btrim(name)),
    position text CHECK (position IS NULL OR char_length(position) BETWEEN 1 AND 100),
    phone text CHECK (phone IS NULL OR phone ~ '^[0-9+(). -]{3,40}$'),
    email text CHECK (email IS NULL OR email ~ '^[^@[:space:]]{1,64}@[^@[:space:]]{1,190}$'),
    created_by uuid NOT NULL REFERENCES accounts,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, counterparty_id, id),
    FOREIGN KEY (workspace_id, project_id, counterparty_id)
        REFERENCES project_counterparties (workspace_id, project_id, id)
);
CREATE INDEX counterparty_contacts_project
    ON counterparty_contacts (workspace_id, project_id, counterparty_id);

CREATE TABLE agreements (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL,
    counterparty_id uuid NOT NULL,
    kind text NOT NULL CHECK (kind IN ('owner', 'subcontract')),
    code text COLLATE "C" NOT NULL CHECK (code ~ '^[A-Z0-9][A-Z0-9._/-]{0,31}$'),
    title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 150 AND title = btrim(title)),
    created_by uuid NOT NULL REFERENCES accounts,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, id),
    UNIQUE (workspace_id, project_id, code),
    FOREIGN KEY (workspace_id, project_id, counterparty_id)
        REFERENCES project_counterparties (workspace_id, project_id, id)
);
CREATE INDEX agreements_counterparty
    ON agreements (workspace_id, project_id, counterparty_id, id);

CREATE TABLE agreement_lines (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    agreement_id uuid NOT NULL,
    id uuid NOT NULL,
    created_by uuid NOT NULL REFERENCES accounts,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, agreement_id, id),
    FOREIGN KEY (workspace_id, project_id, agreement_id)
        REFERENCES agreements (workspace_id, project_id, id)
);
CREATE INDEX agreement_lines_agreement
    ON agreement_lines (workspace_id, project_id, agreement_id, id);

CREATE TABLE agreement_line_versions (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    agreement_id uuid NOT NULL,
    line_id uuid NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    supersedes_version integer,
    boq_version integer NOT NULL CHECK (boq_version > 0),
    boq_item_id uuid NOT NULL,
    unit text NOT NULL CHECK (unit IN ('m', 'm2', 'm3', 'kg', 't', 'cai', 'bo', 'cong', 'ls')),
    quantity numeric NOT NULL CHECK (quantity > 0 AND quantity <= 999999999.999
                                    AND scale(quantity) <= 3),
    rate_vnd numeric NOT NULL CHECK (rate_vnd >= 0 AND rate_vnd <= 999999999999999
                                     AND scale(rate_vnd) = 0),
    amount_vnd numeric GENERATED ALWAYS AS (round(quantity * rate_vnd)) STORED,
    reason text CHECK (reason IS NULL OR char_length(reason) BETWEEN 1 AND 1000),
    actor_id uuid NOT NULL REFERENCES accounts,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, agreement_id, line_id, version),
    FOREIGN KEY (workspace_id, project_id, agreement_id, line_id)
        REFERENCES agreement_lines (workspace_id, project_id, agreement_id, id),
    FOREIGN KEY (workspace_id, project_id, boq_version, boq_item_id)
        REFERENCES boq_lines (workspace_id, project_id, version, work_item_id),
    CHECK ((version = 1 AND supersedes_version IS NULL AND reason IS NULL)
           OR (version > 1 AND supersedes_version = version - 1 AND reason IS NOT NULL))
);
CREATE INDEX agreement_line_versions_boq
    ON agreement_line_versions (workspace_id, project_id, boq_version, boq_item_id);

CREATE TABLE counterparty_commands (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    actor_id uuid NOT NULL REFERENCES accounts,
    command_key uuid NOT NULL,
    action text NOT NULL CHECK (action IN ('counterparty', 'agreement', 'revise')),
    fingerprint bytea NOT NULL CHECK (octet_length(fingerprint) = 32),
    result jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, actor_id, command_key),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects
);

-- Every write is made by a project manager; the app enforces the same rule and
-- this trigger keeps a direct write from bypassing it.
CREATE FUNCTION counterparty_check_writer() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    actor uuid;
    manager boolean;
BEGIN
    IF TG_TABLE_NAME = 'agreement_line_versions' THEN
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
        RAISE EXCEPTION 'Counterparty and agreement writers must be project managers'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION counterparty_check_writer() FROM PUBLIC;

CREATE TRIGGER project_counterparties_writer BEFORE INSERT ON project_counterparties
    FOR EACH ROW EXECUTE FUNCTION counterparty_check_writer();
CREATE TRIGGER counterparty_contacts_writer BEFORE INSERT ON counterparty_contacts
    FOR EACH ROW EXECUTE FUNCTION counterparty_check_writer();
CREATE TRIGGER agreements_writer BEFORE INSERT ON agreements
    FOR EACH ROW EXECUTE FUNCTION counterparty_check_writer();
CREATE TRIGGER agreement_lines_writer BEFORE INSERT ON agreement_lines
    FOR EACH ROW EXECUTE FUNCTION counterparty_check_writer();
CREATE TRIGGER agreement_line_versions_writer BEFORE INSERT ON agreement_line_versions
    FOR EACH ROW EXECUTE FUNCTION counterparty_check_writer();

-- Owner-side agreements belong to a client; subcontract-side agreements to a
-- supplier or subcontractor. The organization itself stays reusable.
CREATE FUNCTION agreement_check_kind() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    counterparty_role text;
BEGIN
    EXECUTE format($query$
        SELECT role FROM %1$I.project_counterparties
        WHERE workspace_id=$1 AND project_id=$2 AND id=$3
    $query$, TG_TABLE_SCHEMA) INTO counterparty_role
        USING NEW.workspace_id, NEW.project_id, NEW.counterparty_id;
    IF counterparty_role IS NULL THEN
        RAISE EXCEPTION 'Agreement counterparty is missing' USING ERRCODE = '23514';
    END IF;
    IF NEW.kind = 'owner' AND counterparty_role <> 'client' THEN
        RAISE EXCEPTION 'Owner agreement requires a client counterparty' USING ERRCODE = '23514';
    END IF;
    IF NEW.kind = 'subcontract' AND counterparty_role NOT IN ('supplier', 'subcontractor') THEN
        RAISE EXCEPTION 'Subcontract agreement requires a supplier or subcontractor'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION agreement_check_kind() FROM PUBLIC;

CREATE TRIGGER agreements_check_kind BEFORE INSERT ON agreements
    FOR EACH ROW EXECUTE FUNCTION agreement_check_kind();

-- Version one starts a line; every later version must supersede exactly the
-- previous version and keep the exact BoQ pin and published unit. Quantity and
-- rate may change, and the prior rows stay untouched.
CREATE FUNCTION agreement_line_check_version() RETURNS trigger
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
        RAISE EXCEPTION 'Agreement line needs a measured BoQ line' USING ERRCODE = '23514';
    END IF;
    IF line_unit <> NEW.unit THEN
        RAISE EXCEPTION 'Agreement line unit does not match the pinned BoQ line'
            USING ERRCODE = '23514';
    END IF;

    IF NEW.version = 1 THEN
        IF NEW.supersedes_version IS NOT NULL OR NEW.reason IS NOT NULL THEN
            RAISE EXCEPTION 'First agreement line version has no previous version or reason'
                USING ERRCODE = '23514';
        END IF;
        EXECUTE format($query$
            SELECT 1 FROM %1$I.agreement_line_versions
            WHERE workspace_id=$1 AND project_id=$2 AND agreement_id=$3 AND line_id=$4
            LIMIT 1
        $query$, TG_TABLE_SCHEMA) INTO previous
            USING NEW.workspace_id, NEW.project_id, NEW.agreement_id, NEW.line_id;
        IF previous IS NOT NULL THEN
            RAISE EXCEPTION 'Agreement line version one already exists' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;

    IF NEW.supersedes_version IS DISTINCT FROM NEW.version - 1 OR NEW.reason IS NULL THEN
        RAISE EXCEPTION 'Agreement line revisions must supersede the exact previous version with a reason'
            USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT boq_version, boq_item_id, unit FROM %1$I.agreement_line_versions
        WHERE workspace_id=$1 AND project_id=$2 AND agreement_id=$3 AND line_id=$4
          AND version=$5
    $query$, TG_TABLE_SCHEMA) INTO previous
        USING NEW.workspace_id, NEW.project_id, NEW.agreement_id, NEW.line_id,
              NEW.version - 1;
    IF previous IS NULL THEN
        RAISE EXCEPTION 'Previous agreement line version is missing' USING ERRCODE = '23514';
    END IF;
    IF (NEW.boq_version, NEW.boq_item_id, NEW.unit)
       IS DISTINCT FROM (previous.boq_version, previous.boq_item_id, previous.unit) THEN
        RAISE EXCEPTION 'Agreement line revision cannot change its BoQ pin or unit'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION agreement_line_check_version() FROM PUBLIC;

CREATE TRIGGER agreement_line_versions_check BEFORE INSERT ON agreement_line_versions
    FOR EACH ROW EXECUTE FUNCTION agreement_line_check_version();

CREATE FUNCTION counterparty_prevent_rewrite() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    RAISE EXCEPTION 'Counterparty and agreement history is append-only' USING ERRCODE = '23514';
END;
$$;
REVOKE ALL ON FUNCTION counterparty_prevent_rewrite() FROM PUBLIC;

CREATE TRIGGER counterparty_organizations_immutable BEFORE UPDATE OR DELETE ON counterparty_organizations
    FOR EACH ROW EXECUTE FUNCTION counterparty_prevent_rewrite();
CREATE TRIGGER project_counterparties_immutable BEFORE UPDATE OR DELETE ON project_counterparties
    FOR EACH ROW EXECUTE FUNCTION counterparty_prevent_rewrite();
CREATE TRIGGER counterparty_contacts_immutable BEFORE UPDATE OR DELETE ON counterparty_contacts
    FOR EACH ROW EXECUTE FUNCTION counterparty_prevent_rewrite();
CREATE TRIGGER agreements_immutable BEFORE UPDATE OR DELETE ON agreements
    FOR EACH ROW EXECUTE FUNCTION counterparty_prevent_rewrite();
CREATE TRIGGER agreement_lines_immutable BEFORE UPDATE OR DELETE ON agreement_lines
    FOR EACH ROW EXECUTE FUNCTION counterparty_prevent_rewrite();
CREATE TRIGGER agreement_line_versions_immutable BEFORE UPDATE OR DELETE ON agreement_line_versions
    FOR EACH ROW EXECUTE FUNCTION counterparty_prevent_rewrite();
CREATE TRIGGER counterparty_commands_immutable BEFORE UPDATE OR DELETE ON counterparty_commands
    FOR EACH ROW EXECUTE FUNCTION counterparty_prevent_rewrite();
