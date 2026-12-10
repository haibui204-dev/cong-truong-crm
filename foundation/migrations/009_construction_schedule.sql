CREATE TABLE schedule_revisions (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    revision integer NOT NULL CHECK (revision > 0),
    previous_revision integer,
    boq_version integer NOT NULL,
    item_count smallint NOT NULL CHECK (item_count BETWEEN 1 AND 100),
    actor_id uuid NOT NULL REFERENCES accounts,
    command_key uuid NOT NULL,
    fingerprint bytea NOT NULL CHECK (octet_length(fingerprint) = 32),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, revision),
    UNIQUE (workspace_id, project_id, revision, boq_version, item_count),
    UNIQUE (workspace_id, project_id, actor_id, command_key),
    FOREIGN KEY (workspace_id, project_id, boq_version) REFERENCES boq_baselines,
    FOREIGN KEY (workspace_id, project_id, previous_revision, boq_version, item_count)
        REFERENCES schedule_revisions (workspace_id, project_id, revision, boq_version, item_count),
    CHECK ((revision = 1 AND previous_revision IS NULL) OR
           (revision > 1 AND previous_revision IS NOT NULL AND previous_revision = revision - 1))
);

CREATE TABLE schedule_items (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL,
    position smallint NOT NULL CHECK (position BETWEEN 1 AND item_count),
    boq_version integer NOT NULL,
    item_count smallint NOT NULL,
    title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 150),
    kind text NOT NULL CHECK (kind IN ('task', 'milestone')),
    boq_item_id uuid,
    predecessor_count smallint NOT NULL CHECK (predecessor_count BETWEEN 0 AND 10),
    baseline_revision integer GENERATED ALWAYS AS (1) STORED,
    PRIMARY KEY (workspace_id, project_id, id),
    UNIQUE (workspace_id, project_id, position),
    UNIQUE (workspace_id, project_id, id, predecessor_count),
    FOREIGN KEY (workspace_id, project_id, baseline_revision, boq_version, item_count)
        REFERENCES schedule_revisions (workspace_id, project_id, revision, boq_version, item_count),
    FOREIGN KEY (workspace_id, project_id, boq_version, boq_item_id)
        REFERENCES boq_lines (workspace_id, project_id, version, work_item_id)
);

CREATE TABLE schedule_dates (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    revision integer NOT NULL,
    item_id uuid NOT NULL,
    start_on date NOT NULL,
    finish_on date NOT NULL,
    PRIMARY KEY (workspace_id, project_id, revision, item_id),
    FOREIGN KEY (workspace_id, project_id, revision) REFERENCES schedule_revisions,
    FOREIGN KEY (workspace_id, project_id, item_id) REFERENCES schedule_items,
    CHECK (start_on >= DATE '0001-01-01' AND start_on <= finish_on AND finish_on <= DATE '9999-12-31')
);

CREATE TABLE schedule_dependencies (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    item_id uuid NOT NULL,
    position smallint NOT NULL CHECK (position BETWEEN 1 AND predecessor_count),
    predecessor_count smallint NOT NULL,
    predecessor_id uuid NOT NULL CHECK (predecessor_id <> item_id),
    PRIMARY KEY (workspace_id, project_id, item_id, position),
    UNIQUE (workspace_id, project_id, item_id, predecessor_id),
    FOREIGN KEY (workspace_id, project_id, item_id, predecessor_count)
        REFERENCES schedule_items (workspace_id, project_id, id, predecessor_count),
    FOREIGN KEY (workspace_id, project_id, predecessor_id) REFERENCES schedule_items
);

CREATE FUNCTION schedule_prevent_rewrite() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    RAISE EXCEPTION 'Schedule history is append-only' USING ERRCODE = '23514';
END;
$$;
REVOKE ALL ON FUNCTION schedule_prevent_rewrite() FROM PUBLIC;

CREATE TRIGGER schedule_revisions_immutable BEFORE UPDATE OR DELETE ON schedule_revisions
    FOR EACH ROW EXECUTE FUNCTION schedule_prevent_rewrite();
CREATE TRIGGER schedule_items_immutable BEFORE UPDATE OR DELETE ON schedule_items
    FOR EACH ROW EXECUTE FUNCTION schedule_prevent_rewrite();
CREATE TRIGGER schedule_dates_immutable BEFORE UPDATE OR DELETE ON schedule_dates
    FOR EACH ROW EXECUTE FUNCTION schedule_prevent_rewrite();
CREATE TRIGGER schedule_dependencies_immutable BEFORE UPDATE OR DELETE ON schedule_dependencies
    FOR EACH ROW EXECUTE FUNCTION schedule_prevent_rewrite();

CREATE FUNCTION schedule_check_revision() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    invalid boolean;
BEGIN
    IF NEW.revision = 1 THEN
        -- Filling every item and edge position seals the graph at the first commit.
        -- Distinct ancestor pairs keep the cycle check bounded even for dense graphs.
        EXECUTE format($query$
            WITH RECURSIVE items AS MATERIALIZED (
                SELECT id, predecessor_count FROM %1$I.schedule_items WHERE workspace_id=$1 AND project_id=$2
            ), edges AS MATERIALIZED (
                SELECT item_id, predecessor_id FROM %1$I.schedule_dependencies WHERE workspace_id=$1 AND project_id=$2
            ), ancestors (item_id, predecessor_id) AS (
                SELECT item_id, predecessor_id FROM edges
                UNION
                SELECT a.item_id, e.predecessor_id FROM ancestors a JOIN edges e ON e.item_id=a.predecessor_id
            )
            SELECT (SELECT count(*) FROM items) <> $3
                OR (SELECT count(*) FROM edges) <> (SELECT sum(predecessor_count) FROM items)
                OR EXISTS (SELECT 1 FROM ancestors WHERE item_id=predecessor_id)
        $query$, TG_TABLE_SCHEMA) INTO invalid USING NEW.workspace_id, NEW.project_id, NEW.item_count;
        IF invalid THEN
            RAISE EXCEPTION 'Incomplete or cyclic schedule graph' USING ERRCODE = '23514';
        END IF;
    END IF;

    EXECUTE format($query$
        WITH dates AS MATERIALIZED (
            SELECT item_id, start_on, finish_on FROM %1$I.schedule_dates
            WHERE workspace_id=$1 AND project_id=$2 AND revision=$3
        )
        SELECT (SELECT count(*) FROM dates) <> $4
            OR EXISTS (
                SELECT 1 FROM dates d JOIN %1$I.schedule_items i ON i.id=d.item_id
                WHERE i.workspace_id=$1 AND i.project_id=$2 AND i.kind='milestone' AND d.start_on<>d.finish_on
            )
            OR EXISTS (
                SELECT 1 FROM %1$I.schedule_dependencies e
                JOIN dates item ON item.item_id=e.item_id JOIN dates predecessor ON predecessor.item_id=e.predecessor_id
                WHERE e.workspace_id=$1 AND e.project_id=$2 AND item.start_on<predecessor.finish_on
            )
    $query$, TG_TABLE_SCHEMA) INTO invalid USING NEW.workspace_id, NEW.project_id, NEW.revision, NEW.item_count;
    IF invalid THEN
        RAISE EXCEPTION 'Incomplete or inconsistent schedule dates' USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;
REVOKE ALL ON FUNCTION schedule_check_revision() FROM PUBLIC;

CREATE CONSTRAINT TRIGGER schedule_revision_complete AFTER INSERT ON schedule_revisions
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION schedule_check_revision();
