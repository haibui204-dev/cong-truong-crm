CREATE TABLE boq_baselines (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    previous_version integer,
    row_count smallint NOT NULL CHECK (row_count BETWEEN 1 AND 200),
    total_vnd numeric NOT NULL CHECK (scale(total_vnd) = 0 AND total_vnd >= 0
                                      AND total_vnd < 200000000000000000000000000),
    actor_id uuid NOT NULL REFERENCES accounts,
    command_key uuid NOT NULL,
    fingerprint bytea NOT NULL CHECK (octet_length(fingerprint) = 32),
    imported_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, version),
    UNIQUE (workspace_id, project_id, version, row_count),
    UNIQUE (workspace_id, project_id, actor_id, command_key),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects,
    FOREIGN KEY (workspace_id, project_id, previous_version) REFERENCES boq_baselines,
    CHECK ((version = 1 AND previous_version IS NULL) OR
           (version > 1 AND previous_version IS NOT NULL AND previous_version = version - 1))
);

CREATE TABLE boq_work_items (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL,
    code text COLLATE "C" NOT NULL CHECK (code ~ '^[A-Z0-9][A-Z0-9._-]{0,31}$'),
    unit text NOT NULL CHECK (unit IN ('', 'm', 'm2', 'm3', 'kg', 't', 'cai', 'bo', 'cong', 'ls')),
    PRIMARY KEY (workspace_id, project_id, id),
    UNIQUE (workspace_id, project_id, code),
    UNIQUE (workspace_id, project_id, id, unit),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects
);

CREATE TABLE boq_lines (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    version integer NOT NULL,
    row_count smallint NOT NULL,
    position smallint NOT NULL CHECK (position BETWEEN 1 AND row_count),
    work_item_id uuid NOT NULL,
    parent_id uuid CHECK (parent_id IS DISTINCT FROM work_item_id),
    name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 150),
    unit text NOT NULL,
    quantity numeric,
    rate_vnd numeric,
    amount_vnd numeric GENERATED ALWAYS AS (round(quantity * rate_vnd)) STORED,
    PRIMARY KEY (workspace_id, project_id, version, position),
    UNIQUE (workspace_id, project_id, version, work_item_id),
    FOREIGN KEY (workspace_id, project_id, version, row_count) REFERENCES boq_baselines
        (workspace_id, project_id, version, row_count) DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY (workspace_id, project_id, work_item_id, unit) REFERENCES boq_work_items
        (workspace_id, project_id, id, unit),
    FOREIGN KEY (workspace_id, project_id, version, parent_id) REFERENCES boq_lines
        (workspace_id, project_id, version, work_item_id) DEFERRABLE INITIALLY DEFERRED,
    CHECK ((unit = '' AND quantity IS NULL AND rate_vnd IS NULL) OR
           (unit <> '' AND quantity IS NOT NULL AND quantity > 0 AND quantity <= 999999999.999
                       AND scale(quantity) <= 3 AND rate_vnd IS NOT NULL
                       AND rate_vnd BETWEEN 0 AND 999999999999999 AND scale(rate_vnd) = 0))
);

CREATE FUNCTION boq_prevent_rewrite() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    RAISE EXCEPTION 'BoQ history is append-only' USING ERRCODE = '23514';
END;
$$;
REVOKE ALL ON FUNCTION boq_prevent_rewrite() FROM PUBLIC;

CREATE TRIGGER boq_baselines_immutable BEFORE UPDATE OR DELETE ON boq_baselines
    FOR EACH ROW EXECUTE FUNCTION boq_prevent_rewrite();
CREATE TRIGGER boq_work_items_immutable BEFORE UPDATE OR DELETE ON boq_work_items
    FOR EACH ROW EXECUTE FUNCTION boq_prevent_rewrite();
CREATE TRIGGER boq_lines_immutable BEFORE UPDATE OR DELETE ON boq_lines
    FOR EACH ROW EXECUTE FUNCTION boq_prevent_rewrite();

CREATE FUNCTION boq_check_baseline() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    actual_count bigint;
    measured_count bigint;
    actual_total numeric;
BEGIN
    -- Every position must be filled by commit. Unique, fixed positions then seal the version.
    -- Walking only from roots through groups rejects cycles, missing parents and excessive depth.
    EXECUTE format($query$
        WITH RECURSIVE lines AS MATERIALIZED (
            SELECT work_item_id, parent_id, unit, amount_vnd FROM %I.boq_lines
            WHERE workspace_id=$1 AND project_id=$2 AND version=$3
        ), hierarchy AS (
            SELECT work_item_id, unit, amount_vnd, 1 AS depth FROM lines WHERE parent_id IS NULL
            UNION ALL
            SELECT child.work_item_id, child.unit, child.amount_vnd, parent.depth + 1
            FROM lines AS child JOIN hierarchy AS parent ON child.parent_id=parent.work_item_id
            WHERE parent.unit='' AND parent.depth < 16
        )
        SELECT count(*), count(amount_vnd), coalesce(sum(amount_vnd), 0) FROM hierarchy
    $query$, TG_TABLE_SCHEMA)
    INTO actual_count, measured_count, actual_total
    USING NEW.workspace_id, NEW.project_id, NEW.version;
    IF actual_count <> NEW.row_count OR measured_count = 0 OR actual_total <> NEW.total_vnd THEN
        RAISE EXCEPTION 'Incomplete or inconsistent BoQ baseline' USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;
REVOKE ALL ON FUNCTION boq_check_baseline() FROM PUBLIC;

CREATE CONSTRAINT TRIGGER boq_baseline_complete AFTER INSERT ON boq_baselines
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION boq_check_baseline();
