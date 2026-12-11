-- Row 17: site attendance.
-- One attendance record per project, Vietnam business date, crew and member.
-- The first version is active. A correction appends a new active version with a
-- mandatory reason and marks the superseded row corrected; the original values
-- stay readable forever. Values are never updated in place and no row can be
-- deleted. The database itself refuses a second active row for the same key
-- (partial unique index plus a trigger that raises unique_violation so the API
-- can answer 409) and refuses more than 24 hours for one member on one business
-- date across crews. The runtime role only receives INSERT on these tables; the
-- state transition active -> corrected is performed by the SECURITY DEFINER
-- trigger owned by the schema owner.

CREATE TABLE site_attendance (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL,
    business_date date NOT NULL CHECK (business_date >= DATE '2000-01-01'
                                       AND business_date <= DATE '2100-12-31'),
    crew text NOT NULL CHECK (crew = btrim(crew) AND char_length(crew) BETWEEN 1 AND 100),
    member text NOT NULL CHECK (member = btrim(member) AND char_length(member) BETWEEN 1 AND 100),
    role text NOT NULL CHECK (role = btrim(role) AND char_length(role) BETWEEN 1 AND 50),
    hours numeric NOT NULL CHECK (hours >= 0 AND hours <= 24 AND scale(hours) <= 2),
    version integer NOT NULL CHECK (version > 0),
    state text NOT NULL CHECK (state IN ('active', 'corrected')),
    supersedes_id uuid,
    reason text CHECK (reason IS NULL OR char_length(reason) BETWEEN 1 AND 1000),
    actor_id uuid NOT NULL REFERENCES accounts,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, id),
    UNIQUE (workspace_id, project_id, business_date, crew, member, version),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects,
    FOREIGN KEY (workspace_id, project_id, supersedes_id)
        REFERENCES site_attendance (workspace_id, project_id, id),
    -- Version 1 is the original recording; every later version supersedes the
    -- active row and must carry a reason.
    CHECK ((version = 1 AND supersedes_id IS NULL AND reason IS NULL)
           OR (version > 1 AND supersedes_id IS NOT NULL AND reason IS NOT NULL))
);
-- At most one active version per project/date/crew/member: the duplicate rule.
CREATE UNIQUE INDEX site_attendance_active
    ON site_attendance (workspace_id, project_id, business_date, crew, member)
    WHERE state = 'active';
CREATE INDEX site_attendance_range
    ON site_attendance (workspace_id, project_id, business_date, state);
CREATE INDEX site_attendance_page
    ON site_attendance (workspace_id, project_id, id)
    WHERE state = 'active';

CREATE TABLE attendance_commands (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    actor_id uuid NOT NULL REFERENCES accounts,
    command_key uuid NOT NULL,
    action text NOT NULL CHECK (action IN ('record', 'correct')),
    fingerprint bytea NOT NULL CHECK (octet_length(fingerprint) = 32),
    result jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, actor_id, command_key),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects
);

-- Every write is made by a project member; the trigger keeps a direct write
-- from bypassing that rule on tables that carry an actor column.
CREATE FUNCTION attendance_check_writer() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    actor uuid;
    member boolean;
BEGIN
    actor := NEW.actor_id;
    EXECUTE format($query$
        SELECT EXISTS (SELECT 1 FROM %1$I.project_members m
            WHERE m.workspace_id=$1 AND m.project_id=$2 AND m.account_id=$3)
    $query$, TG_TABLE_SCHEMA) INTO member
        USING NEW.workspace_id, NEW.project_id, actor;
    IF NOT member THEN
        RAISE EXCEPTION 'Attendance writers must be project members'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION attendance_check_writer() FROM PUBLIC;

CREATE TRIGGER site_attendance_writer BEFORE INSERT ON site_attendance
    FOR EACH ROW EXECUTE FUNCTION attendance_check_writer();
CREATE TRIGGER attendance_commands_writer BEFORE INSERT ON attendance_commands
    FOR EACH ROW EXECUTE FUNCTION attendance_check_writer();

-- Append-only row check. A new row is always active. Version 1 is refused when
-- an active row already exists for the same project/date/crew/member. A later
-- version must supersede the exact active row of the same key, follow its
-- version number, and flips that row to corrected in the same statement. The
-- final check keeps one member's active total for a business date at or below
-- 24 hours across crews.
CREATE FUNCTION site_attendance_check() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    previous record;
    duplicate boolean;
    total numeric;
    today date;
BEGIN
    IF NEW.state <> 'active' THEN
        RAISE EXCEPTION 'Attendance rows are inserted active'
            USING ERRCODE = '23514';
    END IF;
    today := (clock_timestamp() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date;
    IF NEW.business_date > today THEN
        RAISE EXCEPTION 'Attendance needs a valid Vietnam business date'
            USING ERRCODE = '23514';
    END IF;

    IF NEW.version = 1 THEN
        EXECUTE format($query$
            SELECT EXISTS (SELECT 1 FROM %1$I.site_attendance
                WHERE workspace_id=$1 AND project_id=$2 AND business_date=$3
                  AND crew=$4 AND member=$5 AND state='active')
        $query$, TG_TABLE_SCHEMA) INTO duplicate
            USING NEW.workspace_id, NEW.project_id, NEW.business_date, NEW.crew, NEW.member;
        IF duplicate THEN
            RAISE EXCEPTION 'Attendance is already recorded for this crew member and date'
                USING ERRCODE = '23505';
        END IF;
    ELSE
        EXECUTE format($query$
            SELECT id, business_date, crew, member, version, state
            FROM %1$I.site_attendance
            WHERE workspace_id=$1 AND project_id=$2 AND id=$3
            FOR UPDATE
        $query$, TG_TABLE_SCHEMA) INTO previous
            USING NEW.workspace_id, NEW.project_id, NEW.supersedes_id;
        IF previous IS NULL THEN
            RAISE EXCEPTION 'Superseded attendance row is missing'
                USING ERRCODE = '23514';
        END IF;
        IF previous.state <> 'active' THEN
            RAISE EXCEPTION 'Only the active attendance version can be corrected'
                USING ERRCODE = '23514';
        END IF;
        IF (previous.business_date, previous.crew, previous.member)
           IS DISTINCT FROM (NEW.business_date, NEW.crew, NEW.member) THEN
            RAISE EXCEPTION 'A correction must keep the project, date, crew and member'
                USING ERRCODE = '23514';
        END IF;
        IF NEW.version <> previous.version + 1 THEN
            RAISE EXCEPTION 'A correction must follow the active attendance version'
                USING ERRCODE = '23514';
        END IF;
        EXECUTE format($query$
            UPDATE %1$I.site_attendance SET state='corrected'
            WHERE workspace_id=$1 AND project_id=$2 AND id=$3
        $query$, TG_TABLE_SCHEMA)
            USING NEW.workspace_id, NEW.project_id, NEW.supersedes_id;
    END IF;

    EXECUTE format($query$
        SELECT COALESCE(sum(hours), 0) FROM %1$I.site_attendance
        WHERE workspace_id=$1 AND project_id=$2 AND business_date=$3
          AND member=$4 AND state='active'
    $query$, TG_TABLE_SCHEMA) INTO total
        USING NEW.workspace_id, NEW.project_id, NEW.business_date, NEW.member;
    IF total + NEW.hours > 24 THEN
        RAISE EXCEPTION 'Attendance exceeds 24 hours for one member on one business date'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION site_attendance_check() FROM PUBLIC;

CREATE TRIGGER site_attendance_check BEFORE INSERT ON site_attendance
    FOR EACH ROW EXECUTE FUNCTION site_attendance_check();

-- The only mutation allowed on attendance history is the correction marker:
-- active -> corrected with every other value unchanged. Deletes never happen.
CREATE FUNCTION site_attendance_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Attendance history is append-only' USING ERRCODE = '23514';
    END IF;
    IF OLD.state <> 'active' OR NEW.state <> 'corrected' THEN
        RAISE EXCEPTION 'Attendance rows are immutable except state active -> corrected'
            USING ERRCODE = '23514';
    END IF;
    IF (NEW.workspace_id, NEW.project_id, NEW.id, NEW.business_date, NEW.crew, NEW.member,
        NEW.role, NEW.hours, NEW.version, NEW.supersedes_id, NEW.reason, NEW.actor_id,
        NEW.created_at)
       IS DISTINCT FROM
       (OLD.workspace_id, OLD.project_id, OLD.id, OLD.business_date, OLD.crew, OLD.member,
        OLD.role, OLD.hours, OLD.version, OLD.supersedes_id, OLD.reason, OLD.actor_id,
        OLD.created_at) THEN
        RAISE EXCEPTION 'Attendance rows are immutable except state active -> corrected'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION site_attendance_guard() FROM PUBLIC;

CREATE TRIGGER site_attendance_guard BEFORE UPDATE OR DELETE ON site_attendance
    FOR EACH ROW EXECUTE FUNCTION site_attendance_guard();

CREATE FUNCTION attendance_prevent_rewrite() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    RAISE EXCEPTION 'Attendance history is append-only' USING ERRCODE = '23514';
END;
$$;
REVOKE ALL ON FUNCTION attendance_prevent_rewrite() FROM PUBLIC;

CREATE TRIGGER attendance_commands_immutable BEFORE UPDATE OR DELETE ON attendance_commands
    FOR EACH ROW EXECUTE FUNCTION attendance_prevent_rewrite();
