-- Row 9: released installed-quantity measurements pinned to one diary revision and one BoQ line.
-- Measurement identity is immutable; corrections append a new version with a reason and a
-- supersession link. Only the latest released, non-superseded version counts toward totals.
CREATE TABLE quantity_measurements (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    diary_date date NOT NULL,
    diary_revision integer NOT NULL CHECK (diary_revision > 0),
    boq_version integer NOT NULL CHECK (boq_version > 0),
    boq_item_id uuid NOT NULL,
    unit text NOT NULL CHECK (unit IN ('m', 'm2', 'm3', 'kg', 't', 'cai', 'bo', 'cong', 'ls')),
    quantity numeric NOT NULL CHECK (quantity >= 0 AND quantity <= 999999999.999
                                     AND scale(quantity) <= 3),
    direction text NOT NULL CHECK (direction = 'installed'),
    crew text NOT NULL CHECK (char_length(crew) BETWEEN 1 AND 100),
    location text NOT NULL CHECK (char_length(location) BETWEEN 1 AND 150),
    evidence text[] NOT NULL CHECK (cardinality(evidence) <= 20
                                    AND (cardinality(evidence) = 0 OR array_position(evidence, NULL) IS NULL)),
    state text NOT NULL CHECK (state IN ('draft', 'released', 'superseded')),
    uom_matches boolean NOT NULL,
    author_id uuid NOT NULL REFERENCES accounts,
    recorded_by uuid NOT NULL REFERENCES accounts,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    reason text CHECK (reason IS NULL OR char_length(reason) BETWEEN 1 AND 1000),
    supersedes_version integer,
    released_by uuid REFERENCES accounts,
    released_at timestamptz,
    -- Stable diary entry identity: the 010 day row is keyed by (workspace, project, date),
    -- so its UUID is derived deterministically from that immutable identity rather than
    -- reassigned per measurement or renumbered like a revision. The expression is a
    -- UUIDv3-style value (MD5 of a fixed domain prefix plus the immutable key, version
    -- and RFC-4122 variant bits set) made only of immutable built-ins, so it is stable
    -- for the life of the diary day and cannot be supplied or rewritten by the client.
    diary_entry_id uuid GENERATED ALWAYS AS ((
        substr(md5('c59-diary-entry/v1/' || workspace_id::text || '/' || project_id::text
                   || '/' || ((diary_date - DATE '0001-01-01')::text)), 1, 12) || '3'
        || substr(md5('c59-diary-entry/v1/' || workspace_id::text || '/' || project_id::text
                      || '/' || ((diary_date - DATE '0001-01-01')::text)), 14, 3)
        || substr(translate(substr(md5('c59-diary-entry/v1/' || workspace_id::text || '/'
                      || project_id::text || '/'
                      || ((diary_date - DATE '0001-01-01')::text)), 17, 1),
                            '0123456789abcdef', '89ab89ab89ab89ab'), 1, 1)
        || substr(md5('c59-diary-entry/v1/' || workspace_id::text || '/' || project_id::text
                      || '/' || ((diary_date - DATE '0001-01-01')::text)), 18, 15)
    )::uuid) STORED,
    -- The exact approving diary event version the release relies on (null while draft).
    diary_approval_version integer,
    PRIMARY KEY (workspace_id, project_id, id, version),
    FOREIGN KEY (workspace_id, project_id, diary_date, diary_revision)
        REFERENCES diary_revisions (workspace_id, project_id, diary_date, revision),
    FOREIGN KEY (workspace_id, project_id, boq_version, boq_item_id)
        REFERENCES boq_lines (workspace_id, project_id, version, work_item_id),
    FOREIGN KEY (workspace_id, project_id, diary_date, diary_approval_version)
        REFERENCES diary_events (workspace_id, project_id, diary_date, version),
    CHECK ((version = 1 AND supersedes_version IS NULL AND reason IS NULL AND quantity > 0)
           OR (version > 1 AND supersedes_version = version - 1 AND reason IS NOT NULL)),
    CHECK ((state = 'draft' AND released_by IS NULL AND released_at IS NULL
            AND diary_approval_version IS NULL)
           OR (state IN ('released', 'superseded') AND released_by IS NOT NULL
               AND released_at IS NOT NULL AND diary_approval_version IS NOT NULL))
);
CREATE UNIQUE INDEX quantity_measurements_one_draft
    ON quantity_measurements (workspace_id, project_id, id) WHERE state = 'draft';
CREATE UNIQUE INDEX quantity_measurements_one_released
    ON quantity_measurements (workspace_id, project_id, id) WHERE state = 'released';
CREATE INDEX quantity_measurements_total
    ON quantity_measurements (workspace_id, project_id, boq_version, boq_item_id, unit, direction)
    WHERE state = 'released';
CREATE INDEX quantity_measurements_diary
    ON quantity_measurements (workspace_id, project_id, diary_date, diary_revision);

CREATE TABLE quantity_events (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    measurement_id uuid NOT NULL,
    event_version integer NOT NULL CHECK (event_version > 0),
    measurement_version integer NOT NULL CHECK (measurement_version > 0),
    action text NOT NULL CHECK (action IN ('record', 'correct', 'release')),
    previous_state text CHECK (previous_state IS NULL OR previous_state IN ('draft', 'released')),
    state text NOT NULL CHECK (state IN ('draft', 'released')),
    actor_id uuid NOT NULL REFERENCES accounts,
    reason text CHECK (reason IS NULL OR char_length(reason) BETWEEN 1 AND 1000),
    command_key uuid NOT NULL,
    fingerprint bytea NOT NULL CHECK (octet_length(fingerprint) = 32),
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, measurement_id, event_version),
    UNIQUE (workspace_id, project_id, actor_id, command_key),
    FOREIGN KEY (workspace_id, project_id, measurement_id, measurement_version)
        REFERENCES quantity_measurements (workspace_id, project_id, id, version)
);
CREATE INDEX quantity_events_actor ON quantity_events (workspace_id, project_id, actor_id, command_key);

CREATE FUNCTION quantity_check_version() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    line_unit text;
    previous record;
    member boolean;
BEGIN
    IF NEW.state <> 'draft' OR NEW.released_by IS NOT NULL OR NEW.released_at IS NOT NULL THEN
        RAISE EXCEPTION 'New measurement versions start as drafts' USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT unit FROM %1$I.boq_lines
        WHERE workspace_id=$1 AND project_id=$2 AND version=$3 AND work_item_id=$4
    $query$, TG_TABLE_SCHEMA) INTO line_unit
        USING NEW.workspace_id, NEW.project_id, NEW.boq_version, NEW.boq_item_id;
    IF line_unit IS NULL OR line_unit = '' THEN
        RAISE EXCEPTION 'Measurement needs a BoQ line with a quantity unit' USING ERRCODE = '23514';
    END IF;
    -- The measurement must target the exact BoQ line pinned by its diary revision.
    EXECUTE format($query$
        SELECT boq_version, boq_item_id FROM %1$I.diary_revisions
        WHERE workspace_id=$1 AND project_id=$2 AND diary_date=$3 AND revision=$4
    $query$, TG_TABLE_SCHEMA) INTO previous
        USING NEW.workspace_id, NEW.project_id, NEW.diary_date, NEW.diary_revision;
    IF previous IS NULL OR (NEW.boq_version, NEW.boq_item_id)
       IS DISTINCT FROM (previous.boq_version, previous.boq_item_id) THEN
        RAISE EXCEPTION 'Measurement must target the diary revision pinned BoQ line' USING ERRCODE = '23514';
    END IF;
    -- The UOM is pinned to the published line; a mismatch is stored held rather than converted.
    NEW.uom_matches := (line_unit = NEW.unit);
    EXECUTE format($query$
        SELECT EXISTS (SELECT 1 FROM %1$I.project_members m
            WHERE m.workspace_id=$1 AND m.project_id=$2 AND m.account_id=$3)
    $query$, TG_TABLE_SCHEMA) INTO member
        USING NEW.workspace_id, NEW.project_id, NEW.recorded_by;
    IF NOT member THEN
        RAISE EXCEPTION 'Measurement author is not a project member' USING ERRCODE = '23514';
    END IF;

    IF NEW.version = 1 THEN
        IF NEW.author_id IS DISTINCT FROM NEW.recorded_by THEN
            RAISE EXCEPTION 'First measurement version author must be its recorder' USING ERRCODE = '23514';
        END IF;
        EXECUTE format($query$
            SELECT 1 FROM %1$I.quantity_measurements
            WHERE workspace_id=$1 AND project_id=$2 AND id=$3 LIMIT 1
        $query$, TG_TABLE_SCHEMA) INTO previous
            USING NEW.workspace_id, NEW.project_id, NEW.id;
        IF previous IS NOT NULL THEN
            RAISE EXCEPTION 'Measurement version one already exists' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;

    IF NEW.supersedes_version IS DISTINCT FROM NEW.version - 1 OR NEW.reason IS NULL THEN
        RAISE EXCEPTION 'Corrections must supersede the exact previous version with a reason'
            USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT diary_date, diary_revision, boq_version, boq_item_id, unit, direction, crew, location, state,
               author_id
        FROM %1$I.quantity_measurements
        WHERE workspace_id=$1 AND project_id=$2 AND id=$3 AND version=$4
    $query$, TG_TABLE_SCHEMA) INTO previous
        USING NEW.workspace_id, NEW.project_id, NEW.id, NEW.version - 1;
    IF previous IS NULL THEN
        RAISE EXCEPTION 'Previous measurement version is missing' USING ERRCODE = '23514';
    END IF;
    IF previous.state <> 'released' THEN
        RAISE EXCEPTION 'Only a released measurement version can be corrected' USING ERRCODE = '23514';
    END IF;
    IF (NEW.diary_date, NEW.diary_revision, NEW.boq_version, NEW.boq_item_id, NEW.unit,
        NEW.direction, NEW.crew, NEW.location, NEW.author_id)
       IS DISTINCT FROM (previous.diary_date, previous.diary_revision, previous.boq_version,
                         previous.boq_item_id, previous.unit, previous.direction, previous.crew,
                         previous.location, previous.author_id) THEN
        RAISE EXCEPTION 'Correction cannot change measurement identity' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION quantity_check_version() FROM PUBLIC;

CREATE TRIGGER quantity_measurements_check BEFORE INSERT ON quantity_measurements
    FOR EACH ROW EXECUTE FUNCTION quantity_check_version();

CREATE FUNCTION quantity_protect_version() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    entry_author uuid;
    approval_revision integer;
    approval_action text;
    day_version integer;
    day_state text;
    manager boolean;
    approved boolean;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Measurement history is append-only' USING ERRCODE = '23514';
    END IF;
    IF (NEW.workspace_id, NEW.project_id, NEW.id, NEW.version, NEW.diary_date, NEW.diary_revision,
        NEW.boq_version, NEW.boq_item_id, NEW.unit, NEW.quantity, NEW.direction, NEW.crew,
        NEW.location, NEW.evidence, NEW.uom_matches, NEW.author_id, NEW.recorded_by,
        NEW.created_at, NEW.reason, NEW.supersedes_version)
       IS DISTINCT FROM
       (OLD.workspace_id, OLD.project_id, OLD.id, OLD.version, OLD.diary_date, OLD.diary_revision,
        OLD.boq_version, OLD.boq_item_id, OLD.unit, OLD.quantity, OLD.direction, OLD.crew,
        OLD.location, OLD.evidence, OLD.uom_matches, OLD.author_id, OLD.recorded_by,
        OLD.created_at, OLD.reason, OLD.supersedes_version) THEN
        RAISE EXCEPTION 'Measurement content is immutable' USING ERRCODE = '23514';
    END IF;

    IF OLD.state = 'draft' AND NEW.state = 'released' THEN
        IF NEW.released_by IS NULL OR NEW.released_at IS NULL THEN
            RAISE EXCEPTION 'Release decision requires actor and time' USING ERRCODE = '23514';
        END IF;
        IF OLD.diary_approval_version IS NOT NULL OR NEW.diary_approval_version IS NULL THEN
            RAISE EXCEPTION 'Release must pin exactly one diary approval' USING ERRCODE = '23514';
        END IF;
        -- Neither the original author nor the writer of this exact measurement
        -- version may release it (a correction version was written by recorded_by).
        IF NEW.released_by = NEW.author_id THEN
            RAISE EXCEPTION 'The measurement author cannot release it' USING ERRCODE = '23514';
        END IF;
        IF NEW.released_by = NEW.recorded_by THEN
            RAISE EXCEPTION 'The writer of this measurement version cannot release it' USING ERRCODE = '23514';
        END IF;
        EXECUTE format($query$
            SELECT author_id FROM %1$I.diary_days
            WHERE workspace_id=$1 AND project_id=$2 AND diary_date=$3
        $query$, TG_TABLE_SCHEMA) INTO entry_author
            USING NEW.workspace_id, NEW.project_id, NEW.diary_date;
        IF NEW.released_by = entry_author THEN
            RAISE EXCEPTION 'The diary author cannot release its measurement' USING ERRCODE = '23514';
        END IF;
        EXECUTE format($query$
            SELECT EXISTS (SELECT 1 FROM %1$I.project_members m
                WHERE m.workspace_id=$1 AND m.project_id=$2 AND m.account_id=$3 AND m.role='manager')
        $query$, TG_TABLE_SCHEMA) INTO manager
            USING NEW.workspace_id, NEW.project_id, NEW.released_by;
        IF NOT manager THEN
            RAISE EXCEPTION 'Release requires an authorized manager' USING ERRCODE = '23514';
        END IF;
        IF NOT NEW.uom_matches THEN
            RAISE EXCEPTION 'Measurement UOM does not match the pinned BoQ line' USING ERRCODE = '23514';
        END IF;
        IF cardinality(NEW.evidence) = 0 THEN
            RAISE EXCEPTION 'Release requires evidence references' USING ERRCODE = '23514';
        END IF;
        -- Pin the exact approving event of the exact pinned diary revision, and
        -- require that this decision is still the day's current decision (a later
        -- reopen has withdrawn it). Generated columns are not yet populated in
        -- NEW by BEFORE triggers, so verify the stored OLD identity value.
        IF OLD.diary_entry_id IS DISTINCT FROM ((
                substr(md5('c59-diary-entry/v1/' || NEW.workspace_id::text || '/'
                           || NEW.project_id::text || '/'
                           || ((NEW.diary_date - DATE '0001-01-01')::text)), 1, 12) || '3'
                || substr(md5('c59-diary-entry/v1/' || NEW.workspace_id::text || '/'
                              || NEW.project_id::text || '/'
                              || ((NEW.diary_date - DATE '0001-01-01')::text)), 14, 3)
                || substr(translate(substr(md5('c59-diary-entry/v1/' || NEW.workspace_id::text || '/'
                              || NEW.project_id::text || '/'
                              || ((NEW.diary_date - DATE '0001-01-01')::text)), 17, 1),
                                    '0123456789abcdef', '89ab89ab89ab89ab'), 1, 1)
                || substr(md5('c59-diary-entry/v1/' || NEW.workspace_id::text || '/'
                              || NEW.project_id::text || '/'
                              || ((NEW.diary_date - DATE '0001-01-01')::text)), 18, 15)
            )::uuid) THEN
            RAISE EXCEPTION 'Measurement diary entry identity is inconsistent' USING ERRCODE = '23514';
        END IF;
        EXECUTE format($query$
            SELECT revision, action FROM %1$I.diary_events e
            WHERE e.workspace_id=$1 AND e.project_id=$2 AND e.diary_date=$3
              AND e.version=$4
        $query$, TG_TABLE_SCHEMA) INTO approval_revision, approval_action
            USING NEW.workspace_id, NEW.project_id, NEW.diary_date, NEW.diary_approval_version;
        IF approval_action IS DISTINCT FROM 'approve'
           OR approval_revision IS DISTINCT FROM NEW.diary_revision THEN
            RAISE EXCEPTION 'Release requires the exact approved diary revision' USING ERRCODE = '23514';
        END IF;
        EXECUTE format($query$
            SELECT version, state FROM %1$I.diary_days
            WHERE workspace_id=$1 AND project_id=$2 AND diary_date=$3
        $query$, TG_TABLE_SCHEMA) INTO day_version, day_state
            USING NEW.workspace_id, NEW.project_id, NEW.diary_date;
        IF day_state IS DISTINCT FROM 'approved'
           OR day_version IS DISTINCT FROM NEW.diary_approval_version THEN
            RAISE EXCEPTION 'Pinned diary approval is no longer current' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;

    IF OLD.state = 'released' AND NEW.state = 'superseded' THEN
        IF NEW.released_by IS DISTINCT FROM OLD.released_by
           OR NEW.released_at IS DISTINCT FROM OLD.released_at
           OR NEW.diary_approval_version IS DISTINCT FROM OLD.diary_approval_version THEN
            RAISE EXCEPTION 'Supersession keeps the original release decision' USING ERRCODE = '23514';
        END IF;
        -- The successor correction must exist and be about to become the released version.
        EXECUTE format($query$
            SELECT EXISTS (SELECT 1 FROM %1$I.quantity_measurements q
                WHERE q.workspace_id=$1 AND q.project_id=$2 AND q.id=$3
                  AND q.version=$4 AND q.supersedes_version=$5 AND q.state IN ('draft','released'))
        $query$, TG_TABLE_SCHEMA) INTO approved
            USING NEW.workspace_id, NEW.project_id, NEW.id, OLD.version + 1, OLD.version;
        IF NOT approved THEN
            RAISE EXCEPTION 'Superseding measurement version is missing' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;

    RAISE EXCEPTION 'Invalid measurement state transition' USING ERRCODE = '23514';
END;
$$;
REVOKE ALL ON FUNCTION quantity_protect_version() FROM PUBLIC;

CREATE TRIGGER quantity_measurements_protect BEFORE UPDATE OR DELETE ON quantity_measurements
    FOR EACH ROW EXECUTE FUNCTION quantity_protect_version();

-- Sealed at commit: one released version, one draft at most, and every older version superseded.
CREATE FUNCTION quantity_check_aggregate() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    released_count integer;
    draft_count integer;
    released_version integer;
    stale integer;
BEGIN
    EXECUTE format($query$
        SELECT count(*) FILTER (WHERE state = 'released'),
               count(*) FILTER (WHERE state = 'draft'),
               coalesce(max(version) FILTER (WHERE state = 'released'), 0)
        FROM %1$I.quantity_measurements
        WHERE workspace_id=$1 AND project_id=$2 AND id=$3
    $query$, TG_TABLE_SCHEMA) INTO released_count, draft_count, released_version
        USING NEW.workspace_id, NEW.project_id, NEW.id;
    IF released_count > 1 OR draft_count > 1 THEN
        RAISE EXCEPTION 'Measurement has competing current versions' USING ERRCODE = '23514';
    END IF;
    IF released_count = 0 THEN
        EXECUTE format($query$
            SELECT count(*) FROM %1$I.quantity_measurements
            WHERE workspace_id=$1 AND project_id=$2 AND id=$3 AND state <> 'draft'
        $query$, TG_TABLE_SCHEMA) INTO stale
            USING NEW.workspace_id, NEW.project_id, NEW.id;
        IF stale > 0 THEN
            RAISE EXCEPTION 'Superseded measurement has no released version' USING ERRCODE = '23514';
        END IF;
        RETURN NULL;
    END IF;
    EXECUTE format($query$
        SELECT count(*) FROM %1$I.quantity_measurements
        WHERE workspace_id=$1 AND project_id=$2 AND id=$3 AND version < $4
          AND state <> 'superseded'
    $query$, TG_TABLE_SCHEMA) INTO stale
        USING NEW.workspace_id, NEW.project_id, NEW.id, released_version;
    IF stale > 0 THEN
        RAISE EXCEPTION 'Older measurement versions must be superseded' USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;
REVOKE ALL ON FUNCTION quantity_check_aggregate() FROM PUBLIC;

CREATE CONSTRAINT TRIGGER quantity_measurements_aggregate
    AFTER INSERT OR UPDATE ON quantity_measurements
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION quantity_check_aggregate();

CREATE FUNCTION quantity_check_event() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    previous_event integer;
    measured record;
    member boolean;
BEGIN
    EXECUTE format($query$
        SELECT coalesce(max(event_version), 0) AS version FROM %1$I.quantity_events
        WHERE workspace_id=$1 AND project_id=$2 AND measurement_id=$3
    $query$, TG_TABLE_SCHEMA) INTO previous_event
        USING NEW.workspace_id, NEW.project_id, NEW.measurement_id;
    IF NEW.event_version <> previous_event + 1 THEN
        RAISE EXCEPTION 'Measurement event does not continue its history' USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT version, state, author_id, recorded_by, released_by, diary_approval_version
        FROM %1$I.quantity_measurements
        WHERE workspace_id=$1 AND project_id=$2 AND id=$3 AND version=$4
    $query$, TG_TABLE_SCHEMA) INTO measured
        USING NEW.workspace_id, NEW.project_id, NEW.measurement_id, NEW.measurement_version;
    IF measured IS NULL THEN
        RAISE EXCEPTION 'Measurement event target is missing' USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT EXISTS (SELECT 1 FROM %1$I.project_members m
            WHERE m.workspace_id=$1 AND m.project_id=$2 AND m.account_id=$3)
    $query$, TG_TABLE_SCHEMA) INTO member
        USING NEW.workspace_id, NEW.project_id, NEW.actor_id;
    IF NOT member THEN
        RAISE EXCEPTION 'Measurement actor is not a project member' USING ERRCODE = '23514';
    END IF;

    IF NEW.action = 'record' THEN
        IF NEW.measurement_version <> 1 OR NEW.previous_state IS NOT NULL OR NEW.state <> 'draft'
           OR NEW.reason IS NOT NULL OR measured.state <> 'draft'
           OR measured.version <> 1 OR measured.recorded_by <> NEW.actor_id THEN
            RAISE EXCEPTION 'Invalid measurement record event' USING ERRCODE = '23514';
        END IF;
    ELSIF NEW.action = 'correct' THEN
        IF NEW.measurement_version <= 1 OR NEW.previous_state <> 'released'
           OR NEW.state <> 'draft' OR NEW.reason IS NULL OR measured.state <> 'draft'
           OR measured.recorded_by <> NEW.actor_id THEN
            RAISE EXCEPTION 'Invalid measurement correction event' USING ERRCODE = '23514';
        END IF;
    ELSIF NEW.action = 'release' THEN
        IF NEW.previous_state <> 'draft' OR NEW.state <> 'released'
           OR measured.state <> 'released' OR measured.released_by IS DISTINCT FROM NEW.actor_id
           OR measured.diary_approval_version IS NULL THEN
            RAISE EXCEPTION 'Invalid measurement release event' USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION quantity_check_event() FROM PUBLIC;

CREATE TRIGGER quantity_events_check BEFORE INSERT ON quantity_events
    FOR EACH ROW EXECUTE FUNCTION quantity_check_event();

CREATE FUNCTION quantity_prevent_rewrite() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    RAISE EXCEPTION 'Quantity history is append-only' USING ERRCODE = '23514';
END;
$$;
REVOKE ALL ON FUNCTION quantity_prevent_rewrite() FROM PUBLIC;

CREATE TRIGGER quantity_events_immutable BEFORE UPDATE OR DELETE ON quantity_events
    FOR EACH ROW EXECUTE FUNCTION quantity_prevent_rewrite();
