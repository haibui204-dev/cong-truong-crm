-- Row 8: one approved field-day record per Vietnam business date, with immutable revisions.
CREATE TABLE diary_days (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    diary_date date NOT NULL CHECK (diary_date BETWEEN DATE '2000-01-01' AND DATE '2100-12-31'),
    author_id uuid NOT NULL REFERENCES accounts,
    state text NOT NULL CHECK (state IN ('draft', 'submitted', 'approved', 'reopened')),
    version integer NOT NULL CHECK (version > 0),
    revision integer NOT NULL CHECK (revision > 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, diary_date),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects
);

CREATE TABLE diary_revisions (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    diary_date date NOT NULL,
    revision integer NOT NULL CHECK (revision > 0),
    schedule_revision integer NOT NULL,
    schedule_item_id uuid NOT NULL,
    boq_version integer NOT NULL,
    boq_item_id uuid NOT NULL,
    crew text NOT NULL CHECK (char_length(crew) BETWEEN 1 AND 100),
    work_done text NOT NULL CHECK (char_length(work_done) BETWEEN 1 AND 2000),
    weather text NOT NULL CHECK (weather IN ('sunny', 'cloudy', 'rain', 'storm')),
    temperature_c smallint CHECK (temperature_c BETWEEN -10 AND 60),
    conditions_note text CHECK (conditions_note IS NULL OR char_length(conditions_note) BETWEEN 1 AND 500),
    labor_count smallint NOT NULL CHECK (labor_count BETWEEN 0 AND 10),
    material_count smallint NOT NULL CHECK (material_count BETWEEN 0 AND 20),
    author_id uuid NOT NULL REFERENCES accounts,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, diary_date, revision),
    UNIQUE (workspace_id, project_id, diary_date, revision, labor_count),
    UNIQUE (workspace_id, project_id, diary_date, revision, material_count),
    FOREIGN KEY (workspace_id, project_id, diary_date) REFERENCES diary_days,
    FOREIGN KEY (workspace_id, project_id, schedule_revision) REFERENCES schedule_revisions,
    FOREIGN KEY (workspace_id, project_id, schedule_item_id) REFERENCES schedule_items,
    FOREIGN KEY (workspace_id, project_id, boq_version, boq_item_id)
        REFERENCES boq_lines (workspace_id, project_id, version, work_item_id)
);

CREATE TABLE diary_labor (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    diary_date date NOT NULL,
    revision integer NOT NULL,
    position smallint NOT NULL CHECK (position BETWEEN 1 AND labor_count),
    labor_count smallint NOT NULL,
    trade text NOT NULL CHECK (char_length(trade) BETWEEN 1 AND 100),
    workers smallint NOT NULL CHECK (workers BETWEEN 1 AND 500),
    hours numeric(5,2) NOT NULL CHECK (hours >= 0.5 AND hours <= 24 AND scale(hours) <= 2),
    PRIMARY KEY (workspace_id, project_id, diary_date, revision, position),
    UNIQUE (workspace_id, project_id, diary_date, revision, trade),
    FOREIGN KEY (workspace_id, project_id, diary_date, revision, labor_count)
        REFERENCES diary_revisions (workspace_id, project_id, diary_date, revision, labor_count)
);

CREATE TABLE diary_materials (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    diary_date date NOT NULL,
    revision integer NOT NULL,
    position smallint NOT NULL CHECK (position BETWEEN 1 AND material_count),
    material_count smallint NOT NULL,
    name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 150),
    unit text NOT NULL CHECK (unit IN ('m', 'm2', 'm3', 'kg', 't', 'cai', 'bo', 'cong', 'ls')),
    quantity numeric NOT NULL CHECK (quantity > 0 AND quantity <= 999999999.999 AND scale(quantity) <= 3),
    PRIMARY KEY (workspace_id, project_id, diary_date, revision, position),
    UNIQUE (workspace_id, project_id, diary_date, revision, name, unit),
    FOREIGN KEY (workspace_id, project_id, diary_date, revision, material_count)
        REFERENCES diary_revisions (workspace_id, project_id, diary_date, revision, material_count)
);

CREATE TABLE diary_events (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    diary_date date NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    revision integer NOT NULL CHECK (revision > 0),
    action text NOT NULL CHECK (action IN ('save', 'submit', 'approve', 'reopen')),
    previous_state text CHECK (previous_state IS NULL OR previous_state IN ('draft', 'submitted', 'approved', 'reopened')),
    state text NOT NULL CHECK (state IN ('draft', 'submitted', 'approved', 'reopened')),
    actor_id uuid NOT NULL REFERENCES accounts,
    policy_version smallint NOT NULL DEFAULT 1 CHECK (policy_version = 1),
    reason text CHECK (reason IS NULL OR (char_length(reason) BETWEEN 1 AND 1000)),
    command_key uuid NOT NULL,
    fingerprint bytea NOT NULL CHECK (octet_length(fingerprint) = 32),
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, diary_date, version),
    UNIQUE (workspace_id, project_id, actor_id, command_key),
    FOREIGN KEY (workspace_id, project_id, diary_date) REFERENCES diary_days
);
CREATE INDEX diary_events_actor ON diary_events (workspace_id, project_id, actor_id, command_key);

CREATE FUNCTION diary_prevent_rewrite() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    RAISE EXCEPTION 'Diary history is append-only' USING ERRCODE = '23514';
END;
$$;
REVOKE ALL ON FUNCTION diary_prevent_rewrite() FROM PUBLIC;

CREATE TRIGGER diary_revisions_immutable BEFORE UPDATE OR DELETE ON diary_revisions
    FOR EACH ROW EXECUTE FUNCTION diary_prevent_rewrite();
CREATE TRIGGER diary_labor_immutable BEFORE UPDATE OR DELETE ON diary_labor
    FOR EACH ROW EXECUTE FUNCTION diary_prevent_rewrite();
CREATE TRIGGER diary_materials_immutable BEFORE UPDATE OR DELETE ON diary_materials
    FOR EACH ROW EXECUTE FUNCTION diary_prevent_rewrite();
CREATE TRIGGER diary_events_immutable BEFORE UPDATE OR DELETE ON diary_events
    FOR EACH ROW EXECUTE FUNCTION diary_prevent_rewrite();

CREATE FUNCTION diary_protect_day() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    matched boolean;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Diary days cannot be deleted' USING ERRCODE = '23514';
    END IF;
    IF (NEW.workspace_id, NEW.project_id, NEW.diary_date, NEW.author_id, NEW.created_at)
       IS DISTINCT FROM (OLD.workspace_id, OLD.project_id, OLD.diary_date, OLD.author_id, OLD.created_at) THEN
        RAISE EXCEPTION 'Diary day identity is immutable' USING ERRCODE = '23514';
    END IF;
    IF NEW.version <> OLD.version + 1 OR NEW.revision < OLD.revision THEN
        RAISE EXCEPTION 'Diary day must advance by one command' USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT EXISTS (SELECT 1 FROM %1$I.diary_events e
            WHERE e.workspace_id=$1 AND e.project_id=$2 AND e.diary_date=$3
              AND e.version=$4 AND e.revision=$5 AND e.state=$6)
    $query$, TG_TABLE_SCHEMA) INTO matched USING NEW.workspace_id, NEW.project_id, NEW.diary_date,
        NEW.version, NEW.revision, NEW.state;
    IF NOT matched THEN
        RAISE EXCEPTION 'Diary day update has no matching event' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION diary_protect_day() FROM PUBLIC;

CREATE TRIGGER diary_days_protect BEFORE UPDATE OR DELETE ON diary_days
    FOR EACH ROW EXECUTE FUNCTION diary_protect_day();

CREATE FUNCTION diary_check_event() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    day_author uuid;
    previous_version integer;
    previous_revision integer;
    previous_state text;
    member boolean;
BEGIN
    EXECUTE format($query$
        SELECT author_id FROM %1$I.diary_days
        WHERE workspace_id=$1 AND project_id=$2 AND diary_date=$3
    $query$, TG_TABLE_SCHEMA) INTO day_author USING NEW.workspace_id, NEW.project_id, NEW.diary_date;
    IF day_author IS NULL THEN
        RAISE EXCEPTION 'Diary day is missing' USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT EXISTS (SELECT 1 FROM %1$I.project_members m
            WHERE m.workspace_id=$1 AND m.project_id=$2 AND m.account_id=$3)
    $query$, TG_TABLE_SCHEMA) INTO member USING NEW.workspace_id, NEW.project_id, NEW.actor_id;
    IF NOT member THEN
        RAISE EXCEPTION 'Diary actor is not a project member' USING ERRCODE = '23514';
    END IF;

    IF NEW.version = 1 THEN
        IF NEW.action <> 'save' OR NEW.previous_state IS NOT NULL OR NEW.state <> 'draft' OR NEW.revision <> 1 THEN
            RAISE EXCEPTION 'Invalid first diary command' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;

    EXECUTE format($query$
        SELECT version, revision, state FROM %1$I.diary_events
        WHERE workspace_id=$1 AND project_id=$2 AND diary_date=$3
        ORDER BY version DESC LIMIT 1
    $query$, TG_TABLE_SCHEMA) INTO previous_version, previous_revision, previous_state
        USING NEW.workspace_id, NEW.project_id, NEW.diary_date;
    IF previous_version IS NULL OR NEW.version <> previous_version + 1
       OR NEW.previous_state IS DISTINCT FROM previous_state THEN
        RAISE EXCEPTION 'Diary command does not continue the event history' USING ERRCODE = '23514';
    END IF;

    IF NEW.action = 'save' THEN
        IF previous_state NOT IN ('draft', 'reopened') OR NEW.state IS DISTINCT FROM previous_state
           OR NEW.revision <> previous_revision + 1 THEN
            RAISE EXCEPTION 'Invalid diary save transition' USING ERRCODE = '23514';
        END IF;
    ELSIF NEW.action = 'submit' THEN
        IF previous_state NOT IN ('draft', 'reopened') OR NEW.state <> 'submitted'
           OR NEW.revision <> previous_revision THEN
            RAISE EXCEPTION 'Invalid diary submit transition' USING ERRCODE = '23514';
        END IF;
    ELSIF NEW.action = 'approve' THEN
        IF previous_state <> 'submitted' OR NEW.state <> 'approved'
           OR NEW.revision <> previous_revision OR NEW.actor_id = day_author THEN
            RAISE EXCEPTION 'Invalid diary approve transition' USING ERRCODE = '23514';
        END IF;
    ELSIF NEW.action = 'reopen' THEN
        IF previous_state <> 'approved' OR NEW.state <> 'reopened'
           OR NEW.revision <> previous_revision OR NEW.reason IS NULL THEN
            RAISE EXCEPTION 'Invalid diary reopen transition' USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION diary_check_event() FROM PUBLIC;

CREATE TRIGGER diary_events_check BEFORE INSERT ON diary_events
    FOR EACH ROW EXECUTE FUNCTION diary_check_event();

CREATE FUNCTION diary_check_revision() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    first_pins record;
    actual_labor integer;
    actual_materials integer;
    item_ok boolean;
BEGIN
    EXECUTE format($query$
        SELECT schedule_revision, schedule_item_id, boq_version, boq_item_id
        FROM %1$I.diary_revisions
        WHERE workspace_id=$1 AND project_id=$2 AND diary_date=$3 AND revision=1
    $query$, TG_TABLE_SCHEMA) INTO first_pins USING NEW.workspace_id, NEW.project_id, NEW.diary_date;
    IF first_pins IS NULL OR (NEW.schedule_revision, NEW.schedule_item_id, NEW.boq_version, NEW.boq_item_id)
       IS DISTINCT FROM (first_pins.schedule_revision, first_pins.schedule_item_id,
                         first_pins.boq_version, first_pins.boq_item_id) THEN
        RAISE EXCEPTION 'Diary work item is pinned to the first revision' USING ERRCODE = '23514';
    END IF;

    EXECUTE format($query$
        SELECT EXISTS (
            SELECT 1 FROM %1$I.schedule_items i
            JOIN %1$I.schedule_dates d
              ON (d.workspace_id,d.project_id,d.item_id)=(i.workspace_id,i.project_id,i.id)
            WHERE i.workspace_id=$1 AND i.project_id=$2 AND i.id=$3 AND i.kind='task'
              AND i.boq_version=$4 AND i.boq_item_id=$5 AND d.revision=$6
              AND $7 BETWEEN d.start_on AND d.finish_on)
    $query$, TG_TABLE_SCHEMA) INTO item_ok USING NEW.workspace_id, NEW.project_id, NEW.schedule_item_id,
        NEW.boq_version, NEW.boq_item_id, NEW.schedule_revision, NEW.diary_date;
    IF NOT item_ok THEN
        RAISE EXCEPTION 'Diary date or work item does not match the pinned schedule' USING ERRCODE = '23514';
    END IF;

    EXECUTE format($query$
        SELECT count(*) FROM %1$I.diary_labor
        WHERE workspace_id=$1 AND project_id=$2 AND diary_date=$3 AND revision=$4
    $query$, TG_TABLE_SCHEMA) INTO actual_labor USING NEW.workspace_id, NEW.project_id, NEW.diary_date, NEW.revision;
    IF actual_labor <> NEW.labor_count THEN
        RAISE EXCEPTION 'Incomplete diary labor rows' USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT count(*) FROM %1$I.diary_materials
        WHERE workspace_id=$1 AND project_id=$2 AND diary_date=$3 AND revision=$4
    $query$, TG_TABLE_SCHEMA) INTO actual_materials USING NEW.workspace_id, NEW.project_id,
        NEW.diary_date, NEW.revision;
    IF actual_materials <> NEW.material_count THEN
        RAISE EXCEPTION 'Incomplete diary material rows' USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;
REVOKE ALL ON FUNCTION diary_check_revision() FROM PUBLIC;

CREATE CONSTRAINT TRIGGER diary_revision_complete AFTER INSERT ON diary_revisions
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION diary_check_revision();

CREATE FUNCTION diary_check_day() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    latest_version integer;
    latest_revision integer;
    latest_state text;
    revision_count integer;
BEGIN
    EXECUTE format($query$
        SELECT version, revision, state FROM %1$I.diary_events
        WHERE workspace_id=$1 AND project_id=$2 AND diary_date=$3
        ORDER BY version DESC LIMIT 1
    $query$, TG_TABLE_SCHEMA) INTO latest_version, latest_revision, latest_state
        USING NEW.workspace_id, NEW.project_id, NEW.diary_date;
    EXECUTE format($query$
        SELECT count(*) FROM %1$I.diary_revisions
        WHERE workspace_id=$1 AND project_id=$2 AND diary_date=$3
    $query$, TG_TABLE_SCHEMA) INTO revision_count USING NEW.workspace_id, NEW.project_id, NEW.diary_date;
    IF latest_version IS DISTINCT FROM NEW.version OR latest_revision IS DISTINCT FROM NEW.revision
       OR latest_state IS DISTINCT FROM NEW.state OR revision_count <> NEW.revision THEN
        RAISE EXCEPTION 'Diary day is inconsistent with its history' USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;
REVOKE ALL ON FUNCTION diary_check_day() FROM PUBLIC;

CREATE CONSTRAINT TRIGGER diary_day_complete AFTER INSERT OR UPDATE ON diary_days
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION diary_check_day();
