-- Technical dossiers (renumbered 005->006; 005 reserves the task no-op receipt guard).
-- Disposable rebuild note: 006 never persisted on main (git show main:foundation/migrations/006_technical_dossiers.sql
-- fails; git ls-tree -r main has no foundation/; HEAD 0682560 has no 006). All changes are staged, not committed,
-- so the in-place authority fix below (membership-lock helper) is a disposable rebuild, not a preserved migration.
-- If 006 had been persisted with an old checksum, migrate.py would reject the edit ("Applied migration was edited")
-- and the fix would require a new 008 migration instead.
CREATE TABLE technical_dossiers (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL,
    author_id uuid NOT NULL REFERENCES accounts,
    title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 150),
    category text NOT NULL CHECK (category IN ('drawing','inspection','acceptance','handover')),
    due date NOT NULL,
    state text NOT NULL CHECK (state IN ('submitted','returned','approved')),
    version integer NOT NULL,
    revision integer NOT NULL CHECK (revision > 0),
    policy_version smallint NOT NULL DEFAULT 1 CHECK (policy_version = 1),
    PRIMARY KEY (workspace_id,project_id,id),
    UNIQUE (workspace_id,project_id,id,author_id,policy_version),
    FOREIGN KEY (workspace_id,project_id) REFERENCES projects,
    CHECK (version = 2::bigint * revision - (state = 'submitted')::integer)
);

CREATE INDEX technical_dossiers_author ON technical_dossiers (workspace_id,project_id,author_id,id);
CREATE INDEX technical_dossiers_submitted ON technical_dossiers (workspace_id,project_id,id)
    WHERE state = 'submitted';
CREATE INDEX technical_dossiers_returned ON technical_dossiers (workspace_id,project_id,author_id,id)
    WHERE state = 'returned';

CREATE TABLE technical_revisions (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    dossier_id uuid NOT NULL,
    revision integer NOT NULL CHECK (revision > 0),
    reference text NOT NULL CHECK (reference ~ '^MAU-[A-Z0-9_-]{2,44}$'),
    scope text NOT NULL CHECK (char_length(scope) BETWEEN 1 AND 1500),
    evidence text NOT NULL CHECK (char_length(evidence) BETWEEN 1 AND 1500),
    submitted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id,project_id,dossier_id,revision),
    FOREIGN KEY (workspace_id,project_id,dossier_id) REFERENCES technical_dossiers
);

CREATE TABLE technical_events (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    dossier_id uuid NOT NULL,
    version integer NOT NULL,
    revision integer NOT NULL,
    author_id uuid NOT NULL,
    actor_id uuid NOT NULL REFERENCES accounts,
    previous_state text,
    state text NOT NULL,
    policy_version smallint NOT NULL,
    reason text,
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    command_key uuid NOT NULL,
    fingerprint bytea NOT NULL CHECK (octet_length(fingerprint) = 32),
    PRIMARY KEY (workspace_id,project_id,dossier_id,version),
    UNIQUE (workspace_id,project_id,actor_id,command_key),
    UNIQUE (workspace_id,project_id,dossier_id,version,revision,state,policy_version),
    FOREIGN KEY (workspace_id,project_id,dossier_id,revision) REFERENCES technical_revisions,
    FOREIGN KEY (workspace_id,project_id,dossier_id,author_id,policy_version)
        REFERENCES technical_dossiers (workspace_id,project_id,id,author_id,policy_version),
    CHECK (version = 2::bigint * revision - (state = 'submitted')::integer),
    CHECK ((state = 'submitted' AND actor_id = author_id AND reason IS NULL AND
               ((version = 1 AND previous_state IS NULL) OR
                (version > 1 AND previous_state IS NOT DISTINCT FROM 'returned')))
           OR (state IN ('returned','approved') AND actor_id <> author_id
               AND previous_state IS NOT DISTINCT FROM 'submitted' AND reason IS NOT NULL
               AND char_length(reason) BETWEEN 1 AND 1000))
);

ALTER TABLE technical_dossiers ADD CONSTRAINT technical_current_event
    FOREIGN KEY (workspace_id,project_id,id,version,revision,state,policy_version)
    REFERENCES technical_events (workspace_id,project_id,dossier_id,version,revision,state,policy_version)
    DEFERRABLE INITIALLY DEFERRED;

CREATE FUNCTION technical_validate_transition() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    previous_recorded boolean;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF (NEW.state,NEW.version,NEW.revision) IS DISTINCT FROM ('submitted'::text,1,1) THEN
            RAISE EXCEPTION 'technical dossier must start at its first submission' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;

    IF NEW.version IS DISTINCT FROM OLD.version::bigint + 1 OR NOT (
        (OLD.state = 'submitted' AND NEW.state IN ('returned','approved')) OR
        (OLD.state = 'returned' AND NEW.state = 'submitted')
    ) THEN
        RAISE EXCEPTION 'invalid technical dossier transition' USING ERRCODE = '23514';
    END IF;

    EXECUTE format('SELECT EXISTS (SELECT 1 FROM %I.technical_events
        WHERE workspace_id=$1 AND project_id=$2 AND dossier_id=$3 AND version=$4 AND state=$5)', TG_TABLE_SCHEMA)
        INTO previous_recorded USING OLD.workspace_id, OLD.project_id, OLD.id, OLD.version, OLD.state;
    IF NOT previous_recorded THEN
        RAISE EXCEPTION 'previous technical dossier event must be recorded' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION technical_validate_transition() FROM PUBLIC;

CREATE FUNCTION technical_require_current_history() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    current_version integer;
    current_revision integer;
    current_state text;
BEGIN
    EXECUTE format('SELECT version,revision,state FROM %I.technical_dossiers
        WHERE workspace_id=$1 AND project_id=$2 AND id=$3', TG_TABLE_SCHEMA)
        INTO current_version, current_revision, current_state USING NEW.workspace_id, NEW.project_id, NEW.dossier_id;
    IF current_revision IS DISTINCT FROM NEW.revision THEN
        RAISE EXCEPTION 'technical dossier history must match its current revision' USING ERRCODE = '23514';
    END IF;
    IF TG_TABLE_NAME = 'technical_revisions' THEN
        IF current_state IS DISTINCT FROM 'submitted' THEN
            RAISE EXCEPTION 'technical revision must be recorded on submission' USING ERRCODE = '23514';
        END IF;
    ELSIF (current_version,current_state) IS DISTINCT FROM (NEW.version,NEW.state) THEN
        RAISE EXCEPTION 'technical event must match the current dossier state' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION technical_require_current_history() FROM PUBLIC;

CREATE FUNCTION technical_prevent_rewrite() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'technical dossier history is append-only' USING ERRCODE = '23514';
END;
$$;
REVOKE ALL ON FUNCTION technical_prevent_rewrite() FROM PUBLIC;

CREATE TRIGGER technical_dossier_transition
    BEFORE INSERT OR UPDATE OF state,version,revision ON technical_dossiers
    FOR EACH ROW EXECUTE FUNCTION technical_validate_transition();
CREATE TRIGGER technical_dossier_identity_immutable
    BEFORE UPDATE OF workspace_id,project_id,id,author_id,title,category,due,policy_version ON technical_dossiers
    FOR EACH ROW EXECUTE FUNCTION technical_prevent_rewrite();
CREATE TRIGGER technical_revisions_current BEFORE INSERT ON technical_revisions
    FOR EACH ROW EXECUTE FUNCTION technical_require_current_history();
CREATE TRIGGER technical_events_current BEFORE INSERT ON technical_events
    FOR EACH ROW EXECUTE FUNCTION technical_require_current_history();
CREATE TRIGGER technical_revisions_immutable BEFORE UPDATE OR DELETE ON technical_revisions
    FOR EACH ROW EXECUTE FUNCTION technical_prevent_rewrite();
CREATE TRIGGER technical_events_immutable BEFORE UPDATE OR DELETE ON technical_events
    FOR EACH ROW EXECUTE FUNCTION technical_prevent_rewrite();

-- Database boundary for current project membership and manager-only decisions.
-- The HTTP layer also checks these, but direct runtime DML must fail closed.
-- Event authority uses the membership-lock helper (not a plain read) so direct
-- decisions serialize against concurrent revocation/demotion via the SHARE row lock.
CREATE FUNCTION technical_require_authority() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    actor_role text;
BEGIN
    EXECUTE format('SELECT %I.material_lock_membership($1,$2,$3)', TG_TABLE_SCHEMA)
        INTO actor_role USING NEW.workspace_id, NEW.project_id, NEW.actor_id;
    IF actor_role IS NULL THEN
        RAISE EXCEPTION 'technical dossier actor is not a project member' USING ERRCODE = '23514';
    END IF;
    IF NEW.state IN ('returned','approved') THEN
        IF actor_role <> 'manager' THEN
            RAISE EXCEPTION 'technical dossier decision requires a project manager' USING ERRCODE = '23514';
        END IF;
    ELSIF NEW.actor_id IS DISTINCT FROM NEW.author_id THEN
        RAISE EXCEPTION 'technical dossier submission must be by its author' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION technical_require_authority() FROM PUBLIC;

CREATE FUNCTION technical_require_dossier_author() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    author_member boolean;
BEGIN
    EXECUTE format('SELECT EXISTS (SELECT 1 FROM %I.project_members
        WHERE workspace_id=$1 AND project_id=$2 AND account_id=$3)', TG_TABLE_SCHEMA)
        INTO author_member USING NEW.workspace_id, NEW.project_id, NEW.author_id;
    IF NOT author_member THEN
        RAISE EXCEPTION 'technical dossier author is not a project member' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION technical_require_dossier_author() FROM PUBLIC;

CREATE TRIGGER technical_events_authority BEFORE INSERT ON technical_events
    FOR EACH ROW EXECUTE FUNCTION technical_require_authority();
CREATE TRIGGER technical_dossier_author BEFORE INSERT ON technical_dossiers
    FOR EACH ROW EXECUTE FUNCTION technical_require_dossier_author();
